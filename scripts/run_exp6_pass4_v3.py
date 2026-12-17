#!/usr/bin/env python3
"""Experiment 6 PASS-4 v3 Benchmark: Decoupled Propagation, Unadvected Debris & Input Upgrade.

Executes the frozen evaluation matrix in `results_exp6/PROTOCOL_EXP6_PASS4_V3.md` (`65b0aad`):
  1. V3-1 AST decoupling & structural invariant checks.
  2. Camp Fire 2018 (real offline Copernicus DEM GLO-30 ~90 m vs flat fallback; strict
     500 m / +/-60 min holdout + close-range 100 m & distinct-source 50 m sensitivities;
     `none`, `isotropic`, `wind_ellipse` x `use_slope_wind` True/False).
  3. March 2025 Korea `RD1-RD12` (exact KMA ASOS coords restoring Cheongsong 276 vs legacy
     0.25-deg comparison; `sustained` vs `gust` + `gust_both` sensitivity; both segment-level
     cell-step metrics and corridor-TCP metrics).
  4. Korea sub-500 m VIIRS-only (`r_m <= 500 m`, 375 m discs) 2x2 slope-wind ablation.
  5. Sustained blackout smoke check (30 / 60 / 120 min, Modes 1 & 2, `HazardMemory`) and
     bit-exact SHA-256 determinism verification.

All inputs are read-only; frozen `src/pass4.py` and `results_exp6/exp6_pass4_v2_results.json`
are never modified. All reported numbers are model outputs in retrospective replay scenarios.
"""
from __future__ import annotations

import ast
import csv
import hashlib
import json
import math
import sys
import time
from collections import Counter, defaultdict
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import numpy as np
from pyproj import Transformer

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.run_exp6_pass4_v2 import (  # noqa: E402
    CAMP_DIR,
    KOREA_KMA_PATH,
    KST,
    TO_5179,
    TO_UTM10,
    UTC,
    CampWindLookup,
    KoreaKMAWind,
    _camp_minutes,
    calibration_metrics,
    load_camp_dataset,
    load_korea_dataset,
    wilson_ci,
)
from src.pass4_v3 import (  # noqa: E402
    HazardMechanism,
    HazardMemory,
    PASS4Evaluation,
    PASS4V3Config,
    PassabilityStatus,
    UpstreamFront,
    VehicleClass,
    compute_d_therm_v3,
    evaluate_corridor_tcp,
    evaluate_pass4_v3_point,
    propagate_fire_front_upstream,
)

CAMP_DEM_PATH = Path("/Users/jp/Desktop/wfg-software-max/cache/F1-Da/dem/camp_2018_dem.npz")
V2_RESULTS_PATH = ROOT / "results_exp6/exp6_pass4_v2_results.json"
OUT_JSON = ROOT / "results_exp6/exp6_pass4_v3_results.json"

TO_LL10 = Transformer.from_crs(32610, 4326, always_xy=True)

FORBIDDEN_V3_EVAL_NAMES = frozenset({
    "adv_reach",
    "use_directional_advection",
    "advect_horizon_s",
    "conv_reach",
    "CONV_REACH_MULT",
    "CONVECTIVE_ATTACH_LF_MULT",
})

EXACT_KMA_STATIONS_LL: dict[int, tuple[float, float]] = {
    136: (128.70733, 36.57293),  # Andong
    276: (129.04010, 36.43510),  # Cheongsong (drops out 2025-03-25 21:00 - 2025-03-26 02:00 KST)
    277: (129.40926, 36.53337),  # Yeongdeok
    278: (128.68864, 36.35610),  # Uiseong
}

LEGACY_KMA_STATIONS_LL: dict[int, tuple[float, float]] = dict(KoreaKMAWind.STATIONS_LL)


# ---------------------------------------------------------------------------
# 1. Offline Camp Fire Copernicus DEM GLO-30 (~90 m) Reader
# ---------------------------------------------------------------------------

class CampCopernicusDEM:
    """Offline Copernicus DEM GLO-30 reader (decimated 3x to 1/1200 deg ~90 m)."""

    def __init__(self, path: Path = CAMP_DEM_PATH) -> None:
        self.path = path
        with np.load(path) as data:
            self.z = np.asarray(data["z"], dtype=float)
            self.lon0 = float(data["lon0"])
            self.lat1 = float(data["lat1"])
            self.step = float(data["step"])
        self.ny, self.nx = self.z.shape
        self.miss_count = 0

    def elev_m(self, lon: float, lat: float) -> float | None:
        c = (float(lon) - self.lon0) / self.step
        r = (self.lat1 - float(lat)) / self.step
        if c < 0.0 or r < 0.0 or c > (self.nx - 1) or r > (self.ny - 1):
            self.miss_count += 1
            return None
        r0 = min(self.ny - 2, max(0, int(math.floor(r))))
        c0 = min(self.nx - 2, max(0, int(math.floor(c))))
        fr = min(1.0, max(0.0, r - r0))
        fc = min(1.0, max(0.0, c - c0))
        z00 = self.z[r0, c0]
        z01 = self.z[r0, c0 + 1]
        z10 = self.z[r0 + 1, c0]
        z11 = self.z[r0 + 1, c0 + 1]
        if math.isfinite(z00) and math.isfinite(z01) and math.isfinite(z10) and math.isfinite(z11):
            return float(
                (1.0 - fr) * (1.0 - fc) * z00
                + (1.0 - fr) * fc * z01
                + fr * (1.0 - fc) * z10
                + fr * fc * z11
            )
        # Nearest finite corner fallback inside 2x2 patch
        best_d = float("inf")
        best_v: float | None = None
        for dr, dc, zv in ((0, 0, z00), (0, 1, z01), (1, 0, z10), (1, 1, z11)):
            if math.isfinite(zv):
                dd = (fr - dr) ** 2 + (fc - dc) ** 2
                if dd < best_d:
                    best_d = dd
                    best_v = float(zv)
        if best_v is None:
            self.miss_count += 1
        return best_v

    def elev_and_slope_pct_ll(self, lon: float, lat: float) -> tuple[float | None, float]:
        h0 = self.elev_m(lon, lat)
        if h0 is None:
            return None, 0.0
        hp_x = self.elev_m(lon + self.step, lat)
        hm_x = self.elev_m(lon - self.step, lat)
        hp_y = self.elev_m(lon, lat + self.step)
        hm_y = self.elev_m(lon, lat - self.step)
        dx_m = 2.0 * self.step * 111320.0 * math.cos(math.radians(lat))
        dy_m = 2.0 * self.step * 111320.0
        if hp_x is not None and hm_x is not None and hp_y is not None and hm_y is not None:
            dz_dx = (hp_x - hm_x) / dx_m
            dz_dy = (hp_y - hm_y) / dy_m
            return h0, float(min(120.0, 100.0 * math.hypot(dz_dx, dz_dy)))
        return h0, 0.0

    def elev_and_slope_pct_utm(self, x: float, y: float) -> tuple[float | None, float]:
        lon, lat = TO_LL10.transform(x, y)
        return self.elev_and_slope_pct_ll(lon, lat)

    def elev_array_utm(self, xy: np.ndarray) -> np.ndarray:
        out = np.empty(len(xy), dtype=float)
        for i, (x, y) in enumerate(xy):
            lon, lat = TO_LL10.transform(float(x), float(y))
            v = self.elev_m(lon, lat)
            out[i] = float(v) if v is not None else float("nan")
        return out


# ---------------------------------------------------------------------------
# 2. Korea Exact KMA ASOS Wind Reader (Sustained + Gust)
# ---------------------------------------------------------------------------

class KoreaKMAWindV3:
    """Nearest live KMA ASOS hourly wind station with exact coordinates and gust support."""

    def __init__(
        self,
        path: Path = KOREA_KMA_PATH,
        stations_ll: dict[int, tuple[float, float]] = EXACT_KMA_STATIONS_LL,
    ) -> None:
        self.stations_ll = dict(stations_ll)
        self.stn_xy = {stn: TO_5179.transform(lon, lat) for stn, (lon, lat) in self.stations_ll.items()}
        rows = json.loads(path.read_text(encoding="utf-8"))
        # tm -> list of (stn, ws, wd_deg, gst_ws_or_neg, gst_wd_deg_or_neg)
        self.by_hour: dict[str, list[tuple[int, float, float, float, float]]] = defaultdict(list)
        for r in rows:
            stn = int(r["stn"])
            if stn not in self.stn_xy:
                continue
            ws = float(r["ws"])
            wd_raw = float(r["wd"])
            if ws < 0.0 or wd_raw < 0.0:
                continue
            wd_deg = (wd_raw * 10.0) % 360.0
            gst_ws = float(r.get("gst_ws", -9.0))
            gst_wd_raw = float(r.get("gst_wd", -9.0))
            gst_wd_deg = (gst_wd_raw * 10.0) % 360.0 if gst_wd_raw >= 0.0 else -1.0
            self.by_hour[r["tm"]].append((stn, ws, wd_deg, gst_ws, gst_wd_deg))

    def at(self, t_utc_s: float, xy_5179: tuple[float, float], mode: str = "sustained") -> tuple[float, float, int]:
        """Return strictly causal `(wind_mps, wind_from_deg, stn_id)` for `mode in ('sustained', 'gust')`."""
        if mode not in ("sustained", "gust"):
            raise ValueError(f"Unknown wind mode={mode!r}")
        dt_kst = datetime.fromtimestamp(t_utc_s, tz=UTC).astimezone(KST)
        dt_hr = dt_kst.replace(minute=0, second=0, microsecond=0)
        for back_h in range(6):
            key = (dt_hr - timedelta(hours=back_h)).strftime("%Y%m%d%H00")
            cands = self.by_hour.get(key)
            if cands:
                best = min(
                    cands,
                    key=lambda item: (
                        (self.stn_xy[item[0]][0] - xy_5179[0]) ** 2
                        + (self.stn_xy[item[0]][1] - xy_5179[1]) ** 2
                    ),
                )
                stn, ws, wd_deg, gst_ws, gst_wd_deg = best
                if mode == "gust" and gst_ws >= 0.0:
                    return gst_ws, (gst_wd_deg if gst_wd_deg >= 0.0 else wd_deg), stn
                return ws, wd_deg, stn
        return 3.0, 270.0, -1


# ---------------------------------------------------------------------------
# 3. Shared Helpers
# ---------------------------------------------------------------------------

def _causal_slice_v3(
    fire_xy: np.ndarray,
    fire_t_s: np.ndarray,
    fire_rad: np.ndarray | None,
    fire_elev: np.ndarray | None,
    t_eval_s: float,
    cfg: PASS4V3Config,
) -> tuple[np.ndarray, np.ndarray, np.ndarray | None, np.ndarray | None]:
    causal = fire_t_s <= t_eval_s
    if not np.any(causal):
        return (
            np.zeros((0, 2), dtype=float),
            np.zeros((0,), dtype=float),
            None if fire_rad is None else np.zeros((0,), dtype=float),
            None if fire_elev is None else np.zeros((0,), dtype=float),
        )
    if cfg.use_burnout:
        max_age = float(cfg.flaming_residence_s) + float(cfg.debris_clearance_s)
        recent = causal & ((t_eval_s - fire_t_s) <= max_age)
        if np.any(recent):
            mask = recent
        else:
            idx = int(np.argmax(np.where(causal, fire_t_s, -np.inf)))
            mask = np.zeros(len(fire_t_s), dtype=bool)
            mask[idx] = True
    else:
        mask = causal
    return (
        fire_xy[mask],
        fire_t_s[mask],
        None if fire_rad is None else fire_rad[mask],
        None if fire_elev is None else fire_elev[mask],
    )


def verify_v3_ast_decoupling(src_path: Path = ROOT / "src/pass4_v3.py") -> dict[str, Any]:
    tree = ast.parse(src_path.read_text(encoding="utf-8"))
    targets = {"PASS4V3Config", "evaluate_pass4_v3_point", "compute_d_therm_v3"}
    found: set[str] = set()
    violations: list[dict[str, Any]] = []
    for node in tree.body:
        if isinstance(node, (ast.ClassDef, ast.FunctionDef)) and node.name in targets:
            found.add(node.name)
            for sub in ast.walk(node):
                if isinstance(sub, ast.Name) and sub.id in FORBIDDEN_V3_EVAL_NAMES:
                    violations.append({"symbol": node.name, "line": getattr(sub, "lineno", -1), "kind": "Name", "id": sub.id})
                elif isinstance(sub, ast.Attribute) and sub.attr in FORBIDDEN_V3_EVAL_NAMES:
                    violations.append({"symbol": node.name, "line": getattr(sub, "lineno", -1), "kind": "Attr", "id": sub.attr})
                elif isinstance(sub, ast.arg) and sub.arg in FORBIDDEN_V3_EVAL_NAMES:
                    violations.append({"symbol": node.name, "line": getattr(sub, "lineno", -1), "kind": "Arg", "id": sub.arg})
    missing = sorted(targets - found)
    return {"pass": (len(violations) == 0 and len(missing) == 0), "violations": violations, "missing": missing}


def _check_v3_invariants() -> dict[str, Any]:
    ast_res = verify_v3_ast_decoupling()
    # Fixed-front distance invariance across wind_mps = 0 vs 25 m/s
    front = propagate_fire_front_upstream(
        np.array([[0.0, 0.0]]), np.array([0.0]), 1800.0,
        mode="wind_ellipse", wind_mps=10.0, wind_from_deg=270.0, fire_radius_m=np.array([100.0]),
    )
    ev0 = evaluate_pass4_v3_point((2000.0, 0.0), 1800.0, front, wind_mps=0.0, wind_from_deg=270.0)
    ev25 = evaluate_pass4_v3_point((2000.0, 0.0), 1800.0, front, wind_mps=25.0, wind_from_deg=270.0)
    dist_inv = (ev0.min_front_dist_m == ev25.min_front_dist_m) and math.isclose(ev0.min_front_dist_m, 100.0, abs_tol=0.1)

    # Advection-only reach must NEVER trigger DEBRIS_POST (raw dist = 1900 m > 30 m, ellipse reaches road)
    front_post = propagate_fire_front_upstream(
        np.array([[0.0, 0.0]]), np.array([0.0]), 4000.0,
        mode="wind_ellipse", wind_mps=20.0, wind_from_deg=270.0, fire_radius_m=np.array([100.0]),
    )
    ev_post = evaluate_pass4_v3_point((2000.0, 0.0), 4000.0, front_post, wind_mps=20.0, wind_from_deg=270.0)
    no_adv_debris = (ev_post.p_debris == 1.0) and (ev_post.status == PassabilityStatus.OPEN)

    # d_therm exact equality without conv_reach
    d_err = 0.0
    for vc, mult in ((VehicleClass.CIV, 1.0), (VehicleClass.VAN, 0.65), (VehicleClass.ENG, 0.25)):
        got = float(compute_d_therm_v3(180.0, 12.0, vc))
        exp = max(24.0, 180.0 * mult)
        d_err = max(d_err, abs(got - exp))

    # Empty / future / dead / stale -> UNKNOWN_UNOBSERVED
    f_empty = propagate_fire_front_upstream(np.zeros((0, 2)), np.zeros((0,)), 1000.0, mode="none")
    f_fut = propagate_fire_front_upstream(np.array([[0.0, 0.0]]), np.array([1001.0]), 1000.0, mode="none")
    f_live = propagate_fire_front_upstream(np.array([[0.0, 0.0]]), np.array([0.0]), 5000.0, mode="none")
    u1 = evaluate_pass4_v3_point((500.0, 0.0), 1000.0, f_empty, wind_mps=5.0, wind_from_deg=270.0)
    u2 = evaluate_pass4_v3_point((500.0, 0.0), 1000.0, f_fut, wind_mps=5.0, wind_from_deg=270.0)
    u3 = evaluate_pass4_v3_point((500.0, 0.0), 5000.0, f_live, wind_mps=5.0, wind_from_deg=270.0, telemetry_alive=False)
    u4 = evaluate_pass4_v3_point((500.0, 0.0), 5000.0, f_live, wind_mps=5.0, wind_from_deg=270.0, telemetry_last_update_s=100.0)
    unobs_ok = all(
        u.status == PassabilityStatus.UNKNOWN_UNOBSERVED and u.blocked and u.requires_human_review and (not u.telemetry_observed)
        for u in (u1, u2, u3, u4)
    )
    return {
        "ast": ast_res,
        "fixed_front_dist_invariance": dist_inv,
        "no_advection_only_debris": no_adv_debris,
        "d_therm_max_err": d_err,
        "unobserved_guard_ok": unobs_ok,
        "pass": bool(ast_res["pass"] and dist_inv and no_adv_debris and d_err <= 1e-12 and unobs_ok),
    }


def _flip_stats(
    evals_t: list[PASS4Evaluation],
    evals_f: list[PASS4Evaluation],
) -> dict[str, Any]:
    up = down = ht_up = ht_down = dp_gt_010 = 0
    band_all = band_120 = band_up = band_120_up = 0
    for et, ef in zip(evals_t, evals_f):
        if et.blocked and not ef.blocked:
            up += 1
        elif (not et.blocked) and ef.blocked:
            down += 1
        htt = et.p_thermal <= 0.50
        htf = ef.p_thermal <= 0.50
        if htt and not htf:
            ht_up += 1
        elif (not htt) and htf:
            ht_down += 1
        if abs(et.p_passable - ef.p_passable) > 0.10:
            dp_gt_010 += 1
        fd = ef.min_front_dist_m
        if 0.0 < fd <= 1200.0:
            band_all += 1
            if et.blocked and not ef.blocked:
                band_up += 1
        if 120.0 <= fd <= 1200.0:
            band_120 += 1
            if et.blocked and not ef.blocked:
                band_120_up += 1
    return {
        "n": len(evals_t),
        "blocked_flips_F_to_T": up,
        "blocked_flips_T_to_F": down,
        "hard_thermal_flips_F_to_T": ht_up,
        "hard_thermal_flips_T_to_F": ht_down,
        "delta_p_gt_010": dp_gt_010,
        "band_0_1200_n": band_all,
        "band_0_1200_blocked_flips_F_to_T": band_up,
        "band_120_1200_n": band_120,
        "band_120_1200_blocked_flips_F_to_T": band_120_up,
    }


# ---------------------------------------------------------------------------
# 4. Camp Fire 2018 Benchmark (Copernicus DEM + Strict & Close-Range)
# ---------------------------------------------------------------------------

def _load_camp_all_fire_and_sources() -> tuple[list[dict[str, Any]], dict[str, str]]:
    with open(CAMP_DIR / "data/observations_dedup.csv", encoding="utf-8") as f:
        obs_all = list(csv.DictReader(f))
    with open(CAMP_DIR / "data/classes_final.csv", encoding="utf-8") as f:
        cls_map = {r["obs_id"]: r["class_final"] for r in csv.DictReader(f)}
    fires: list[dict[str, Any]] = []
    obs_src: dict[str, str] = {}
    for r in obs_all:
        oid = r["obs_id"]
        obs_src[oid] = (r.get("source") or "").strip()
        if ":" not in r["time"]:
            continue
        if cls_map[oid] == "FIRE_ARRIVAL":
            x, y = TO_UTM10.transform(float(r["lon"]), float(r["lat"]))
            fires.append({
                "obs_id": oid,
                "source": (r.get("source") or "").strip(),
                "x": x,
                "y": y,
                "t_min": _camp_minutes(r["day"], r["time"]),
                "t_s": _camp_minutes(r["day"], r["time"]) * 60.0,
            })
    return fires, obs_src


def run_camp_v3(camp: dict[str, Any], dem: CampCopernicusDEM) -> dict[str, Any]:
    rows = camp["placed_rows"]
    blocked_rows = [r for r in rows if not r["is_passable"]]
    passable_rows = [r for r in rows if r["is_passable"]]
    wind: CampWindLookup = camp["wind"]
    hourly_min = [420.0 + 60.0 * h for h in range(41)]

    # Sample Copernicus DEM on placed_218, fire_strict_784, and burnovers_23 (track exact misses)
    dem.miss_count = 0
    placed_elev: list[float | None] = []
    placed_slope: list[float] = []
    for r in rows:
        el, slp = dem.elev_and_slope_pct_utm(r["x"], r["y"])
        placed_elev.append(el)
        placed_slope.append(slp)
    miss_placed = dem.miss_count

    dem.miss_count = 0
    fire_strict_xy = camp["fire_strict_xy"]
    fire_strict_t_s = camp["fire_strict_t_s"]
    fire_strict_elev = dem.elev_array_utm(fire_strict_xy)
    miss_fire_strict = int(np.isnan(fire_strict_elev).sum())

    dem.miss_count = 0
    bo_geom = []
    for bo in camp["burnovers"]:
        el, slp = dem.elev_and_slope_pct_utm(bo["xy"][0], bo["xy"][1])
        bo_geom.append((el, slp, dem.elev_array_utm(bo["fire_xy"])))
    miss_bo = sum(1 for el, _, fe in bo_geom if el is None or np.any(np.isnan(fe)))

    par_el = dem.elev_m(-121.6219, 39.7596)
    pulga_el = dem.elev_m(-121.4547, 39.8049)
    valid_pe = [e for e in placed_elev if e is not None]
    dem_summary = {
        "path": str(dem.path),
        "source": "Copernicus DEM GLO-30 (tile N39_00_W122_00, decimated 3x to 1/1200 deg ~90 m)",
        "shape": [dem.ny, dem.nx],
        "miss_placed_218": miss_placed,
        "miss_fire_strict_784": miss_fire_strict,
        "miss_burnovers_23": miss_bo,
        "total_misses": miss_placed + miss_fire_strict + miss_bo,
        "placed_elev_m": {
            "min": round(min(valid_pe), 1), "median": round(float(np.median(valid_pe)), 1), "max": round(max(valid_pe), 1),
        },
        "placed_slope_pct": {
            "min": round(min(placed_slope), 1),
            "median": round(float(np.median(placed_slope)), 1),
            "p95": round(float(np.percentile(placed_slope, 95)), 1),
            "max": round(max(placed_slope), 1),
            "count_gt_30": int(sum(s > 30.0 for s in placed_slope)),
        },
        "sanity_elev_m": {"paradise": round(par_el, 1) if par_el else None, "pulga": round(pulga_el, 1) if pulga_el else None},
    }

    # Build cached UpstreamFronts for strict 500m holdout (shared across sw=T/F and CIV/VAN/ENG)
    def _eval_strict(mode: str, use_sw: bool, use_dem: bool) -> tuple[dict[str, Any], dict[str, list[PASS4Evaluation]], dict[str, list[PASS4Evaluation]]]:
        cfg = PASS4V3Config(use_slope_wind=use_sw)
        f_el_in = fire_strict_elev if use_dem else None
        front_cache: dict[float, UpstreamFront] = {}

        def _get_front(t_s: float) -> UpstreamFront:
            if t_s not in front_cache:
                ws, wd = wind.at(t_s)
                fxy, ft, fr, fe = _causal_slice_v3(fire_strict_xy, fire_strict_t_s, None, f_el_in, t_s, cfg)
                front_cache[t_s] = propagate_fire_front_upstream(
                    fxy, ft, t_s, mode=mode, fire_radius_m=fr, fire_elev_m=fe,
                    wind_mps=ws, wind_from_deg=wd, flaming_residence_s=cfg.flaming_residence_s, use_burnout=cfg.use_burnout,
                )
            return front_cache[t_s]

        eval_lists: dict[str, list[PASS4Evaluation]] = {vc.name: [] for vc in VehicleClass}
        per_cls_hits: dict[str, int] = {}
        per_cls_ok: dict[str, int] = {}
        per_cls_cal: dict[str, Any] = {}
        per_cls_mech: dict[str, dict[str, int]] = {}
        per_cls_unobs: dict[str, int] = {}
        deltas_civ: list[float] = []

        for vc in VehicleClass:
            hits = ok = unobs = 0
            probs, labels = [], []
            mc: Counter[str] = Counter()
            for idx_r, r in enumerate(rows):
                t_s = r["t_s"]
                ws, wd = wind.at(t_s)
                ev = evaluate_pass4_v3_point(
                    road_xy=(r["x"], r["y"]), t_eval_s=t_s, front=_get_front(t_s),
                    wind_mps=ws, wind_from_deg=wd, vehicle_class=vc,
                    road_elev_m=placed_elev[idx_r] if use_dem else None,
                    road_slope_pct=placed_slope[idx_r] if use_dem else 0.0,
                    cfg=cfg,
                )
                eval_lists[vc.name].append(ev)
                probs.append(ev.p_passable)
                labels.append(1 if r["is_passable"] else 0)
                if not ev.telemetry_observed:
                    unobs += 1
                if not r["is_passable"]:
                    if ev.blocked:
                        hits += 1
                        mc[ev.dominant_mechanism.value] += 1
                else:
                    if not ev.blocked:
                        ok += 1
                if vc == VehicleClass.CIV and ev.active_sources_count > 0:
                    deltas_civ.append(ev.delta_cb2022)
            per_cls_hits[vc.name] = hits
            per_cls_ok[vc.name] = ok
            per_cls_cal[vc.name] = calibration_metrics(probs, labels)
            per_cls_mech[vc.name] = dict(mc)
            per_cls_unobs[vc.name] = unobs

        mono_viol = sum(
            1 for i in range(len(rows))
            if eval_lists["CIV"][i].p_passable > eval_lists["VAN"][i].p_passable + 1e-12
            or eval_lists["VAN"][i].p_passable > eval_lists["ENG"][i].p_passable + 1e-12
        )

        cm_ok = 0
        cm_probs, cm_labels = [], []
        cm_evals: list[PASS4Evaluation] = []
        for i, r in enumerate(rows):
            vc_name = r["matched_vc"].name if r["is_passable"] else "CIV"
            ev = eval_lists[vc_name][i]
            cm_evals.append(ev)
            cm_probs.append(ev.p_passable)
            cm_labels.append(1 if r["is_passable"] else 0)
            if r["is_passable"] and not ev.blocked:
                cm_ok += 1
        eval_lists["CM"] = cm_evals

        # 943 site-hours on 23 passable locations
        pass_indices = [i for i, r in enumerate(rows) if r["is_passable"]]
        fb_hours: dict[str, int] = {vc.name: 0 for vc in VehicleClass}
        fb_hours["class_matched"] = 0
        fb_debris_civ = 0
        fb_evals: dict[str, list[PASS4Evaluation]] = {vc.name: [] for vc in VehicleClass}
        fb_evals["CM"] = []
        for idx_r in pass_indices:
            r = rows[idx_r]
            for hm in hourly_min:
                t_s = hm * 60.0
                ws, wd = wind.at(t_s)
                fr = _get_front(t_s)
                for vc in VehicleClass:
                    ev = evaluate_pass4_v3_point(
                        road_xy=(r["x"], r["y"]), t_eval_s=t_s, front=fr,
                        wind_mps=ws, wind_from_deg=wd, vehicle_class=vc,
                        road_elev_m=placed_elev[idx_r] if use_dem else None,
                        road_slope_pct=placed_slope[idx_r] if use_dem else 0.0,
                        cfg=cfg,
                    )
                    fb_evals[vc.name].append(ev)
                    if ev.blocked:
                        fb_hours[vc.name] += 1
                        if vc == VehicleClass.CIV and ev.dominant_mechanism == HazardMechanism.DEBRIS_POST:
                            fb_debris_civ += 1
                        if vc == r["matched_vc"]:
                            fb_hours["class_matched"] += 1
                    if vc == r["matched_vc"]:
                        fb_evals["CM"].append(ev)

        # 23 burnovers (CIV at t and t-30)
        bo_t = bo_t30 = 0
        for bo, (b_el, b_slp, bf_el) in zip(camp["burnovers"], bo_geom):
            for dt_off, is_t0 in ((0.0, True), (-1800.0, False)):
                tq = bo["t0_s"] + dt_off
                ws, wd = wind.at(tq)
                fxy, ft, fr_r, fe = _causal_slice_v3(bo["fire_xy"], bo["fire_t_s"], None, bf_el if use_dem else None, tq, cfg)
                fr = propagate_fire_front_upstream(
                    fxy, ft, tq, mode=mode, fire_radius_m=fr_r, fire_elev_m=fe,
                    wind_mps=ws, wind_from_deg=wd, flaming_residence_s=cfg.flaming_residence_s, use_burnout=cfg.use_burnout,
                )
                ev = evaluate_pass4_v3_point(
                    road_xy=bo["xy"], t_eval_s=tq, front=fr, wind_mps=ws, wind_from_deg=wd,
                    vehicle_class=VehicleClass.CIV,
                    road_elev_m=b_el if use_dem else None, road_slope_pct=b_slp if use_dem else 0.0, cfg=cfg,
                )
                if ev.blocked:
                    if is_t0:
                        bo_t += 1
                    else:
                        bo_t30 += 1

        summary = {
            "upstream_mode": mode,
            "use_slope_wind": use_sw,
            "dem": "copernicus" if use_dem else "flat",
            "sensitivity_195": {
                vc.name: {"hits": per_cls_hits[vc.name], "n": 195, "rate": round(per_cls_hits[vc.name] / 195.0, 4), "ci95": wilson_ci(per_cls_hits[vc.name], 195)}
                for vc in VehicleClass
            },
            "specificity_23": {
                vc.name: {"ok_open": per_cls_ok[vc.name], "n": 23, "rate": round(per_cls_ok[vc.name] / 23.0, 4), "ci95": wilson_ci(per_cls_ok[vc.name], 23)}
                for vc in VehicleClass
            },
            "class_matched_specificity_23": {"ok_open": cm_ok, "n": 23, "rate": round(cm_ok / 23.0, 4), "ci95": wilson_ci(cm_ok, 23)},
            "false_block_hours_943": {**fb_hours, "civ_debris_post": fb_debris_civ},
            "calibration": {**per_cls_cal, "class_matched": calibration_metrics(cm_probs, cm_labels)},
            "burnovers_23": {"blocked_at_t": bo_t, "blocked_at_t_minus_30": bo_t30, "n": len(camp["burnovers"])},
            "dominant_mechanisms_blocked": per_cls_mech,
            "civ_delta_counts": dict(sorted(Counter(deltas_civ).items())),
            "unobserved_count_218": per_cls_unobs,
            "class_monotonicity_violations": mono_viol,
        }
        return summary, eval_lists, fb_evals

    strict_runs: dict[str, Any] = {}
    strict_evals: dict[tuple[str, str, bool], tuple[dict[str, list[PASS4Evaluation]], dict[str, list[PASS4Evaluation]]]] = {}
    for dem_lbl, use_dem in (("copernicus", True), ("flat", False)):
        for mode in ("none", "isotropic", "wind_ellipse"):
            for use_sw in (True, False):
                key = f"{mode}__{dem_lbl}__sw{'T' if use_sw else 'F'}"
                summ, ev218, ev943 = _eval_strict(mode, use_sw, use_dem)
                strict_runs[key] = summ
                strict_evals[(mode, dem_lbl, use_sw)] = (ev218, ev943)

    strict_ablations: dict[str, Any] = {}
    for dem_lbl in ("copernicus", "flat"):
        for mode in ("none", "isotropic", "wind_ellipse"):
            e218_t, e943_t = strict_evals[(mode, dem_lbl, True)]
            e218_f, e943_f = strict_evals[(mode, dem_lbl, False)]
            strict_ablations[f"{mode}__{dem_lbl}"] = {
                "placed_218": {k: _flip_stats(e218_t[k], e218_f[k]) for k in ("CIV", "VAN", "ENG", "CM")},
                "site_hours_943": {k: _flip_stats(e943_t[k], e943_f[k]) for k in ("CIV", "VAN", "ENG", "CM")},
            }

    # Close-range sensitivities (Copernicus DEM, clearly labeled NOT primary)
    fires_all, obs_src = _load_camp_all_fire_and_sources()
    f_all_xy = np.array([[f["x"], f["y"]] for f in fires_all], dtype=float)
    f_all_t = np.array([f["t_s"] for f in fires_all], dtype=float)
    f_all_tmin = np.array([f["t_min"] for f in fires_all], dtype=float)
    f_all_src = [f["source"] for f in fires_all]
    f_all_oid = [f["obs_id"] for f in fires_all]
    f_all_el = dem.elev_array_utm(f_all_xy)

    sensitivities: dict[str, Any] = {}
    for sname in ("holdout_100m_60m", "distinct_source_50m"):
        per_row_fires = []
        for r in rows:
            d = np.hypot(f_all_xy[:, 0] - r["x"], f_all_xy[:, 1] - r["y"])
            if sname == "holdout_100m_60m":
                keep = ~((d <= 100.0) & (np.abs(f_all_tmin - r["t_min"]) <= 60.0))
            else:
                rs = obs_src.get(r["obs_id"], "")
                diff_src = np.array([(fs != rs or rs == "") and (fo != r["obs_id"]) for fs, fo in zip(f_all_src, f_all_oid)], dtype=bool)
                keep = diff_src & (d > 50.0)
            per_row_fires.append((f_all_xy[keep], f_all_t[keep], f_all_el[keep]))

        s_out: dict[str, Any] = {"runs": {}, "ablations": {}}
        for mode in ("none", "isotropic", "wind_ellipse"):
            # Build shared UpstreamFront per row once
            fronts_r = []
            for idx_r, r in enumerate(rows):
                ws, wd = wind.at(r["t_s"])
                fxy, ft, fe = per_row_fires[idx_r]
                fronts_r.append(propagate_fire_front_upstream(
                    fxy, ft, r["t_s"], mode=mode, fire_elev_m=fe,
                    wind_mps=ws, wind_from_deg=wd, flaming_residence_s=3600.0, use_burnout=True,
                ))
            ev_pair = {}
            for use_sw in (True, False):
                cfg = PASS4V3Config(use_slope_wind=use_sw)
                el_map: dict[str, list[PASS4Evaluation]] = {vc.name: [] for vc in VehicleClass}
                hits_c = ok_c = ok_e = ok_cm = 0
                cm_p, cm_y = [], []
                for idx_r, r in enumerate(rows):
                    ws, wd = wind.at(r["t_s"])
                    for vc in VehicleClass:
                        ev = evaluate_pass4_v3_point(
                            (r["x"], r["y"]), r["t_s"], fronts_r[idx_r],
                            wind_mps=ws, wind_from_deg=wd, vehicle_class=vc,
                            road_elev_m=placed_elev[idx_r], road_slope_pct=placed_slope[idx_r], cfg=cfg,
                        )
                        el_map[vc.name].append(ev)
                    ev_civ = el_map["CIV"][-1]
                    ev_eng = el_map["ENG"][-1]
                    if not r["is_passable"]:
                        hits_c += int(ev_civ.blocked)
                        cm_p.append(ev_civ.p_passable)
                        cm_y.append(0)
                    else:
                        ok_c += int(not ev_civ.blocked)
                        ok_e += int(not ev_eng.blocked)
                        ev_m = el_map[r["matched_vc"].name][-1]
                        ok_cm += int(not ev_m.blocked)
                        cm_p.append(ev_m.p_passable)
                        cm_y.append(1)
                s_out["runs"][f"{mode}__sw{'T' if use_sw else 'F'}"] = {
                    "civ_hits_195": hits_c, "civ_spec_23": ok_c, "eng_spec_23": ok_e, "cm_spec_23": ok_cm,
                    "cm_brier": calibration_metrics(cm_p, cm_y)["brier"],
                }
                ev_pair[use_sw] = el_map
            s_out["ablations"][mode] = {
                vc.name: _flip_stats(ev_pair[True][vc.name], ev_pair[False][vc.name]) for vc in VehicleClass
            }
        sensitivities[sname] = s_out

    return {
        "note": "Model output on Camp Fire 2018 retrospective replay. Single-point hourly wind rlf_camp_2018.json has no gust column (max 8.77 m/s); no gusts fabricated.",
        "dem": dem_summary,
        "strict_500m_60m": strict_runs,
        "strict_ablations_sw": strict_ablations,
        "close_range_sensitivities": sensitivities,
        "placed_elev": placed_elev,
        "placed_slope": placed_slope,
    }


# ---------------------------------------------------------------------------
# 5. March 2025 Korea Benchmark (Exact KMA + Segment & Corridor + VIIRS-Only)
# ---------------------------------------------------------------------------

def _eval_korea_config(
    corridors: list[dict[str, Any]],
    unique_pts: dict[str, dict[str, Any]],
    times: np.ndarray,
    t_start: float,
    step_s: float,
    disc_xy: np.ndarray,
    disc_t_s: np.ndarray,
    disc_rad: np.ndarray,
    disc_elev: np.ndarray,
    kma: KoreaKMAWindV3,
    *,
    upstream_mode: str,
    use_slope_wind: bool,
    local_wind_mode: str,
    upstream_wind_mode: str,
) -> tuple[dict[str, Any], dict[tuple[str, str], list[PASS4Evaluation]]]:
    cfg = PASS4V3Config(use_slope_wind=use_slope_wind)
    n_t = len(times)
    cids_sorted = sorted(unique_pts.keys())

    # Precompute causal slice per tick
    tick_slices = [_causal_slice_v3(disc_xy, disc_t_s, disc_rad, disc_elev, float(t), cfg) for t in times]

    # Cache UpstreamFront per (ti, up_ws, up_wd) so all 386 cells share <= 4 station fronts per tick
    front_cache: dict[tuple[int, float, float], UpstreamFront] = {}

    def _get_front(ti: int, up_ws: float, up_wd: float) -> UpstreamFront:
        key = (ti, 0.0 if upstream_mode != "wind_ellipse" else up_ws, 0.0 if upstream_mode != "wind_ellipse" else up_wd)
        fr = front_cache.get(key)
        if fr is None:
            fxy, ft, frad, fel = tick_slices[ti]
            fr = propagate_fire_front_upstream(
                fxy, ft, float(times[ti]), mode=upstream_mode,
                fire_radius_m=frad, fire_elev_m=fel,
                wind_mps=up_ws, wind_from_deg=up_wd,
                flaming_residence_s=cfg.flaming_residence_s, use_burnout=cfg.use_burnout,
            )
            front_cache[key] = fr
        return fr

    # Evaluate each unique cell x tick x class
    cell_evals: dict[tuple[str, str], list[PASS4Evaluation]] = {}
    stn_counts_all: Counter[int] = Counter()
    active_ticks = [False] * n_t
    for ti, t in enumerate(times):
        _, ft, _, _ = tick_slices[ti]
        if ft.size > 0 and np.any((float(t) - ft) <= cfg.flaming_residence_s):
            active_ticks[ti] = True

    for cid in cids_sorted:
        p = unique_pts[cid]
        px, py = p["xy"]
        el = p["elev_m"]
        slp = p["slope_pct"]
        seq_c: list[PASS4Evaluation] = []
        seq_v: list[PASS4Evaluation] = []
        seq_e: list[PASS4Evaluation] = []
        for ti, t in enumerate(times):
            tf = float(t)
            l_ws, l_wd, stn = kma.at(tf, (px, py), mode=local_wind_mode)
            stn_counts_all[stn] += 1
            if upstream_wind_mode == local_wind_mode:
                u_ws, u_wd = l_ws, l_wd
            else:
                u_ws, u_wd, _ = kma.at(tf, (px, py), mode=upstream_wind_mode)
            fr = _get_front(ti, u_ws, u_wd)
            seq_c.append(evaluate_pass4_v3_point((px, py), tf, fr, wind_mps=l_ws, wind_from_deg=l_wd, vehicle_class=VehicleClass.CIV, road_elev_m=el, road_slope_pct=slp, cfg=cfg))
            seq_v.append(evaluate_pass4_v3_point((px, py), tf, fr, wind_mps=l_ws, wind_from_deg=l_wd, vehicle_class=VehicleClass.VAN, road_elev_m=el, road_slope_pct=slp, cfg=cfg))
            seq_e.append(evaluate_pass4_v3_point((px, py), tf, fr, wind_mps=l_ws, wind_from_deg=l_wd, vehicle_class=VehicleClass.ENG, road_elev_m=el, road_slope_pct=slp, cfg=cfg))
        cell_evals[(cid, "CIV")] = seq_c
        cell_evals[(cid, "VAN")] = seq_v
        cell_evals[(cid, "ENG")] = seq_e

    mono_viol = 0
    for cid in cids_sorted:
        sc, sv, se = cell_evals[(cid, "CIV")], cell_evals[(cid, "VAN")], cell_evals[(cid, "ENG")]
        for ti in range(n_t):
            if sc[ti].p_passable > sv[ti].p_passable + 1e-12 or sv[ti].p_passable > se[ti].p_passable + 1e-12:
                mono_viol += 1

    exp_cids = sorted({p["cell_id"] for c in corridors if c["is_expressway"] for p in c["points"]})
    loc_cids = sorted({p["cell_id"] for c in corridors if not c["is_expressway"] for p in c["points"]})

    per_cls_out: dict[str, Any] = {}
    for vc in VehicleClass:
        vcn = vc.name
        # Segment-level totals
        seg_all_blk = sum(1 for cid in cids_sorted for ev in cell_evals[(cid, vcn)] if ev.blocked)
        seg_exp_blk = sum(1 for cid in exp_cids for ev in cell_evals[(cid, vcn)] if ev.blocked)
        seg_loc_blk = sum(1 for cid in loc_cids for ev in cell_evals[(cid, vcn)] if ev.blocked)
        seg_all_deb = sum(1 for cid in cids_sorted for ev in cell_evals[(cid, vcn)] if ev.dominant_mechanism == HazardMechanism.DEBRIS_POST)
        seg_all_unobs = sum(1 for cid in cids_sorted for ev in cell_evals[(cid, vcn)] if not ev.telemetry_observed)

        per_road = {}
        det_total = det_exp = det_loc = det_loc_tight = 0
        exp_fb_all_h = exp_fb_dedup_h = loc_fb_all_h = 0.0
        exp_pre_cell_h = loc_pre_cell_h = 0.0
        rec_fracs_exp: list[float] = []
        rec_fracs_loc: list[float] = []
        mech_counts: Counter[str] = Counter()
        cal_p_buf, cal_y_buf, cal_p_all, cal_y_all = [], [], [], []

        for corr in corridors:
            rid = corr["id"]
            cids = [p["cell_id"] for p in corr["points"]]
            rec_t = corr["recorded_t_s"]
            corr_seq = [
                evaluate_corridor_tcp(
                    [cell_evals[(c, vcn)][ti] for c in cids],
                    is_expressway=corr["is_expressway"],
                    vehicle_class=vc,
                    cfg=cfg,  # type: ignore[arg-type]
                )
                for ti in range(n_t)
            ]
            blocked_seq = [ev.blocked for ev in corr_seq]
            pre_fb_h = sum(1 for ti, t in enumerate(times) if t < rec_t and blocked_seq[ti]) * (step_s / 3600.0)
            pre_cell_h = sum(
                1 for ti, t in enumerate(times) if t < rec_t for c in cids if cell_evals[(c, vcn)][ti].blocked
            ) * (step_s / 3600.0)
            if corr["is_expressway"]:
                exp_fb_all_h += pre_fb_h
                exp_pre_cell_h += pre_cell_h
                if rid in ("RD1", "RD2", "RD3"):
                    exp_fb_dedup_h += pre_fb_h
            else:
                loc_fb_all_h += pre_fb_h
                loc_pre_cell_h += pre_cell_h

            rec_idx = int(np.argmin(np.abs(times - rec_t)))
            rec_cell_frac = sum(1 for c in cids if cell_evals[(c, vcn)][rec_idx].blocked) / max(1, len(cids))
            (rec_fracs_exp if corr["is_expressway"] else rec_fracs_loc).append(rec_cell_frac)

            iv_blk = [ti for ti, t in enumerate(times) if (rec_t - 7200.0) <= t <= (rec_t + 1800.0) and blocked_seq[ti]]
            onsets = [ti for ti in range(n_t) if blocked_seq[ti] and (ti == 0 or not blocked_seq[ti - 1])]
            if onsets:
                best_on = min(onsets, key=lambda ti: abs(times[ti] - rec_t))
                err_min = round((times[best_on] - rec_t) / 60.0, 1)
            else:
                best_on = None
                err_min = None

            detected = bool(blocked_seq[rec_idx] or len(iv_blk) > 0)
            detected_tight = bool(best_on is not None and -120.0 <= (times[best_on] - rec_t) / 60.0 <= 30.0)
            if detected:
                det_total += 1
                if corr["is_expressway"]:
                    det_exp += 1
                else:
                    det_loc += 1
                ev_det = corr_seq[rec_idx] if blocked_seq[rec_idx] else corr_seq[iv_blk[0]]
                mech_counts[ev_det.dominant_mechanism.value] += 1
            if (not corr["is_expressway"]) and detected_tight:
                det_loc_tight += 1

            for ti, t in enumerate(times):
                if t > rec_t + 1.0:
                    break
                if int(round((t - t_start) / 60.0)) % 60 == 0 and t < rec_t:
                    pv = corr_seq[ti].p_passable
                    cal_p_all.append(pv)
                    cal_y_all.append(1)
                    if t < rec_t - 1800.0:
                        cal_p_buf.append(pv)
                        cal_y_buf.append(1)
            cal_p_all.append(corr_seq[rec_idx].p_passable)
            cal_y_all.append(0)
            cal_p_buf.append(corr_seq[rec_idx].p_passable)
            cal_y_buf.append(0)

            per_road[rid] = {
                "detected": detected,
                "detected_tight_m120_p30": detected_tight,
                "blocked_at_recorded": blocked_seq[rec_idx],
                "frac_cells_blocked_at_recorded": round(rec_cell_frac, 4),
                "nearest_onset_error_min": err_min,
                "pre_blocking_false_block_hours": round(pre_fb_h, 2),
                "pre_blocking_blocked_cell_hours": round(pre_cell_h, 2),
                "dom_mech_at_rec": corr_seq[rec_idx].dominant_mechanism.value,
            }

        per_cls_out[vcn] = {
            "corridor_tcp": {
                "detected_total_12": det_total,
                "detected_expressway_8": det_exp,
                "detected_local_4": det_loc,
                "detected_local_tight_4": det_loc_tight,
                "expressway_pre_blocking_false_block_hours_all8": round(exp_fb_all_h, 2),
                "expressway_pre_blocking_false_block_hours_dedup3": round(exp_fb_dedup_h, 2),
                "local_pre_blocking_false_block_hours_all4": round(loc_fb_all_h, 2),
                "calibration_buffered_30m": calibration_metrics(cal_p_buf, cal_y_buf),
                "calibration_unbuffered": calibration_metrics(cal_p_all, cal_y_all),
                "detected_mechanisms": dict(mech_counts),
                "per_road": per_road,
            },
            "segment_level": {
                "unique_cell_steps_total": len(cids_sorted) * n_t,
                "unique_cell_steps_blocked": seg_all_blk,
                "unique_cell_steps_debris_post": seg_all_deb,
                "unique_cell_steps_unobserved": seg_all_unobs,
                "expressway_cell_steps_blocked": seg_exp_blk,
                "expressway_cell_steps_total": len(exp_cids) * n_t,
                "local_cell_steps_blocked": seg_loc_blk,
                "local_cell_steps_total": len(loc_cids) * n_t,
                "expressway_pre_blocking_cell_hours": round(exp_pre_cell_h, 2),
                "local_pre_blocking_cell_hours": round(loc_pre_cell_h, 2),
                "mean_frac_cells_blocked_at_rec_exp": round(float(np.mean(rec_fracs_exp)), 4),
                "mean_frac_cells_blocked_at_rec_loc": round(float(np.mean(rec_fracs_loc)), 4),
            },
        }

    return {
        "upstream_mode": upstream_mode,
        "use_slope_wind": use_slope_wind,
        "local_wind_mode": local_wind_mode,
        "upstream_wind_mode": upstream_wind_mode,
        "active_ticks_count": int(sum(active_ticks)),
        "station_assignments_all_cell_steps": {str(k): v for k, v in sorted(stn_counts_all.items())},
        "class_monotonicity_violations": mono_viol,
        "classes": per_cls_out,
    }, cell_evals


def run_korea_v3(kor: dict[str, Any]) -> dict[str, Any]:
    corridors = kor["corridors"]
    disc_xy = kor["disc_xy"]
    disc_t_s = kor["disc_t_s"]
    disc_rad = kor["disc_rad"]
    disc_elev = kor["disc_elev"]

    t_start = datetime(2025, 3, 25, 6, 0, tzinfo=KST).astimezone(UTC).timestamp()
    t_end = datetime(2025, 3, 26, 8, 0, tzinfo=KST).astimezone(UTC).timestamp()
    step_s = 600.0
    times = np.arange(t_start, t_end + 1.0, step_s)

    unique_pts: dict[str, dict[str, Any]] = {}
    for corr in corridors:
        for p in corr["points"]:
            unique_pts[p["cell_id"]] = p
    cids_sorted = sorted(unique_pts.keys())
    exp_cids = sorted({p["cell_id"] for c in corridors if c["is_expressway"] for p in c["points"]})
    loc_cids = sorted({p["cell_id"] for c in corridors if not c["is_expressway"] for p in c["points"]})

    kma_exact = KoreaKMAWindV3(stations_ll=EXACT_KMA_STATIONS_LL)
    kma_legacy = KoreaKMAWindV3(stations_ll=LEGACY_KMA_STATIONS_LL)

    # Static station-assignment delta (at 2025-03-25 18:00 KST when all 4 stations are live)
    t_18 = datetime(2025, 3, 25, 18, 0, tzinfo=KST).astimezone(UTC).timestamp()

    def _assign_counts(kma_obj: KoreaKMAWindV3, c_list: list[str]) -> dict[str, int]:
        cnt = Counter(kma_obj.at(t_18, unique_pts[c]["xy"], mode="sustained")[2] for c in c_list)
        return {str(k): cnt[k] for k in sorted(cnt)}

    # Also corridor-cell (non-dedup) counts matching root-cause analysis (1,010 exp / 177 loc)
    def _assign_corr_cells(kma_obj: KoreaKMAWindV3, is_exp: bool) -> dict[str, int]:
        cnt = Counter(
            kma_obj.at(t_18, p["xy"], mode="sustained")[2]
            for c in corridors if c["is_expressway"] == is_exp for p in c["points"]
        )
        return {str(k): cnt[k] for k in sorted(cnt)}

    station_assignment_audit = {
        "snapshot_kst": "2025-03-25 18:00 KST (all 4 KMA stations live)",
        "legacy_025_unique_exp_279": _assign_counts(kma_legacy, exp_cids),
        "legacy_025_unique_loc_116": _assign_counts(kma_legacy, loc_cids),
        "exact_kma_unique_exp_279": _assign_counts(kma_exact, exp_cids),
        "exact_kma_unique_loc_116": _assign_counts(kma_exact, loc_cids),
        "legacy_025_corr_cells_exp_1010": _assign_corr_cells(kma_legacy, True),
        "legacy_025_corr_cells_loc_177": _assign_corr_cells(kma_legacy, False),
        "exact_kma_corr_cells_exp_1010": _assign_corr_cells(kma_exact, True),
        "exact_kma_corr_cells_loc_177": _assign_corr_cells(kma_exact, False),
    }

    def _pair_ablation(
        ce_t: dict[tuple[str, str], list[PASS4Evaluation]],
        ce_f: dict[tuple[str, str], list[PASS4Evaluation]],
        tick_mask: list[bool] | None = None,
    ) -> dict[str, Any]:
        t_idxs = [i for i in range(len(times)) if tick_mask is None or tick_mask[i]]
        out = {}
        for grp, clist in (("all_386", cids_sorted), ("exp_279", exp_cids), ("loc_116", loc_cids)):
            out[grp] = {}
            for vcn in ("CIV", "VAN", "ENG"):
                et = [ce_t[(c, vcn)][ti] for c in clist for ti in t_idxs]
                ef = [ce_f[(c, vcn)][ti] for c in clist for ti in t_idxs]
                out[grp][vcn] = _flip_stats(et, ef)
        return out

    # Full disc set runs
    full_runs: dict[str, Any] = {}
    full_ablations: dict[str, Any] = {}
    for w_lbl, l_mode, u_mode in (
        ("sustained", "sustained", "sustained"),
        ("gust_local", "gust", "sustained"),
    ):
        for mode in ("none", "isotropic", "wind_ellipse"):
            t0 = time.perf_counter()
            rt, cet = _eval_korea_config(
                corridors, unique_pts, times, t_start, step_s, disc_xy, disc_t_s, disc_rad, disc_elev, kma_exact,
                upstream_mode=mode, use_slope_wind=True, local_wind_mode=l_mode, upstream_wind_mode=u_mode,
            )
            rf, cef = _eval_korea_config(
                corridors, unique_pts, times, t_start, step_s, disc_xy, disc_t_s, disc_rad, disc_elev, kma_exact,
                upstream_mode=mode, use_slope_wind=False, local_wind_mode=l_mode, upstream_wind_mode=u_mode,
            )
            full_runs[f"{mode}__{w_lbl}__swT"] = rt
            full_runs[f"{mode}__{w_lbl}__swF"] = rf
            full_ablations[f"{mode}__{w_lbl}"] = _pair_ablation(cet, cef)
            # Count corridor-level flips (CIV)
            corr_flips_civ = 0
            cfg_t = PASS4V3Config(use_slope_wind=True)
            cfg_f = PASS4V3Config(use_slope_wind=False)
            for corr in corridors:
                cc = [p["cell_id"] for p in corr["points"]]
                for ti in range(len(times)):
                    bt = evaluate_corridor_tcp([cet[(c, "CIV")][ti] for c in cc], is_expressway=corr["is_expressway"], vehicle_class=VehicleClass.CIV, cfg=cfg_t).blocked  # type: ignore[arg-type]
                    bf = evaluate_corridor_tcp([cef[(c, "CIV")][ti] for c in cc], is_expressway=corr["is_expressway"], vehicle_class=VehicleClass.CIV, cfg=cfg_f).blocked  # type: ignore[arg-type]
                    if bt != bf:
                        corr_flips_civ += 1
            full_ablations[f"{mode}__{w_lbl}"]["corridor_civ_blocked_flips_1884"] = corr_flips_civ
            print(f"  [korea-full] {mode} / {w_lbl}: {time.perf_counter()-t0:.1f}s (civ_cell_flips={full_ablations[f'{mode}__{w_lbl}']['all_386']['CIV']['blocked_flips_F_to_T']}, corr_flips={corr_flips_civ})", flush=True)

    # Sensitivity: gust_both on wind_ellipse
    for use_sw in (True, False):
        r, _ = _eval_korea_config(
            corridors, unique_pts, times, t_start, step_s, disc_xy, disc_t_s, disc_rad, disc_elev, kma_exact,
            upstream_mode="wind_ellipse", use_slope_wind=use_sw, local_wind_mode="gust", upstream_wind_mode="gust",
        )
        full_runs[f"wind_ellipse__gust_both__sw{'T' if use_sw else 'F'}"] = r

    # Legacy 0.25-deg coordinate comparison (sustained, sw=T)
    for mode in ("none", "wind_ellipse"):
        r, _ = _eval_korea_config(
            corridors, unique_pts, times, t_start, step_s, disc_xy, disc_t_s, disc_rad, disc_elev, kma_legacy,
            upstream_mode=mode, use_slope_wind=True, local_wind_mode="sustained", upstream_wind_mode="sustained",
        )
        full_runs[f"{mode}__legacy025_sustained__swT"] = r

    # Sub-500 m VIIRS-only (r_m <= 500 m, all 375 m discs) 2x2 ablation
    viirs_mask = disc_rad <= 500.0
    v_xy, v_t, v_r, v_el = disc_xy[viirs_mask], disc_t_s[viirs_mask], disc_rad[viirs_mask], disc_elev[viirs_mask]
    v_active_ticks = [
        bool(np.any((v_t <= float(t)) & ((float(t) - v_t) <= 3600.0))) for t in times
    ]
    viirs_ablations: dict[str, Any] = {}
    viirs_summary_runs: dict[str, Any] = {}
    for w_lbl, l_mode, u_mode in (("sustained", "sustained", "sustained"), ("gust_local", "gust", "sustained")):
        for mode in ("none", "isotropic", "wind_ellipse"):
            rt, cet = _eval_korea_config(
                corridors, unique_pts, times, t_start, step_s, v_xy, v_t, v_r, v_el, kma_exact,
                upstream_mode=mode, use_slope_wind=True, local_wind_mode=l_mode, upstream_wind_mode=u_mode,
            )
            rf, cef = _eval_korea_config(
                corridors, unique_pts, times, t_start, step_s, v_xy, v_t, v_r, v_el, kma_exact,
                upstream_mode=mode, use_slope_wind=False, local_wind_mode=l_mode, upstream_wind_mode=u_mode,
            )
            viirs_summary_runs[f"{mode}__{w_lbl}__swT"] = {
                "civ_seg_blocked": rt["classes"]["CIV"]["segment_level"]["unique_cell_steps_blocked"],
                "van_seg_blocked": rt["classes"]["VAN"]["segment_level"]["unique_cell_steps_blocked"],
                "eng_seg_blocked": rt["classes"]["ENG"]["segment_level"]["unique_cell_steps_blocked"],
                "civ_unobs": rt["classes"]["CIV"]["segment_level"]["unique_cell_steps_unobserved"],
                "mono_viol": rt["class_monotonicity_violations"],
            }
            viirs_summary_runs[f"{mode}__{w_lbl}__swF"] = {
                "civ_seg_blocked": rf["classes"]["CIV"]["segment_level"]["unique_cell_steps_blocked"],
                "van_seg_blocked": rf["classes"]["VAN"]["segment_level"]["unique_cell_steps_blocked"],
                "eng_seg_blocked": rf["classes"]["ENG"]["segment_level"]["unique_cell_steps_blocked"],
                "civ_unobs": rf["classes"]["CIV"]["segment_level"]["unique_cell_steps_unobserved"],
                "mono_viol": rf["class_monotonicity_violations"],
            }
            viirs_ablations[f"{mode}__{w_lbl}"] = _pair_ablation(cet, cef, tick_mask=v_active_ticks)
            print(f"  [korea-viirs] {mode} / {w_lbl}: civ_flips={viirs_ablations[f'{mode}__{w_lbl}']['all_386']['CIV']['blocked_flips_F_to_T']} van_flips={viirs_ablations[f'{mode}__{w_lbl}']['all_386']['VAN']['blocked_flips_F_to_T']}", flush=True)

    return {
        "station_assignment_audit": station_assignment_audit,
        "full_disc_runs": full_runs,
        "full_disc_ablations_sw": full_ablations,
        "viirs_sub500": {
            "note": "Filtered strictly to r_m <= 500 m (all 375 m VIIRS detections). 0 VIIRS passes occurred during 2025-03-25 15:00-21:00 KST; active ticks fall during 25 Mar 12-14 KST and 26 Mar 01-02 KST.",
            "n_discs": int(np.sum(viirs_mask)),
            "n_active_ticks": int(sum(v_active_ticks)),
            "active_cell_steps_all_386": int(sum(v_active_ticks)) * len(cids_sorted),
            "runs": viirs_summary_runs,
            "ablations_sw": viirs_ablations,
        },
    }


# ---------------------------------------------------------------------------
# 6. Sustained Blackout Smoke Check (HazardMemory) & Determinism
# ---------------------------------------------------------------------------

def run_blackout_smoke_check(
    camp: dict[str, Any],
    camp_res: dict[str, Any],
    kor: dict[str, Any],
) -> dict[str, Any]:
    cfg = PASS4V3Config()
    cfg_v2 = cfg.to_v2_compat_config()
    kma = KoreaKMAWindV3(stations_ll=EXACT_KMA_STATIONS_LL)

    results = {}

    def _run_one(
        label: str,
        sites: list[tuple[str, tuple[float, float], float | None, float]],
        times: np.ndarray,
        t_outage: float,
        dur_min: int,
        mode_num: int,
        fire_xy: np.ndarray,
        fire_t_s: np.ndarray,
        fire_rad: np.ndarray | None,
        fire_elev: np.ndarray | None,
        wind_fn,
    ) -> dict[str, Any]:
        t_end_out = t_outage + dur_min * 60.0
        mem = HazardMemory(cfg_v2)
        prev_blocked: dict[tuple[str, str], bool] = {}
        prev_p: dict[tuple[str, str], float] = {}
        eval_count = silent_open = stale_ticks = stale_review = mono_viol = cap_viol = 0
        for t in times:
            tf = float(t)
            in_out = t_outage <= tf < t_end_out
            if in_out and mode_num == 1:
                alive = False
                last_upd = t_outage - 600.0
                fxy, ft, frad, fel = np.zeros((0, 2)), np.zeros((0,)), None if fire_rad is None else np.zeros((0,)), None if fire_elev is None else np.zeros((0,))
            elif in_out and mode_num == 2:
                alive = True
                last_upd = t_outage - 600.0
                mask = fire_t_s <= last_upd
                fxy, ft = fire_xy[mask], fire_t_s[mask]
                frad = None if fire_rad is None else fire_rad[mask]
                fel = None if fire_elev is None else fire_elev[mask]
            else:
                alive = True
                last_upd = tf
                fxy, ft, frad, fel = _causal_slice_v3(fire_xy, fire_t_s, fire_rad, fire_elev, tf, cfg)

            front_cache: dict[tuple[float, float], UpstreamFront] = {}
            for sid, xy, el, slp in sites:
                ws, wd = wind_fn(tf, xy)
                fk = (ws, wd)
                fr = front_cache.get(fk)
                if fr is None:
                    fr = propagate_fire_front_upstream(
                        fxy, ft, tf, mode="wind_ellipse", fire_radius_m=frad, fire_elev_m=fel,
                        wind_mps=ws, wind_from_deg=wd, flaming_residence_s=cfg.flaming_residence_s, use_burnout=True,
                    )
                    front_cache[fk] = fr
                evs = {}
                for vc in VehicleClass:
                    raw = evaluate_pass4_v3_point(
                        xy, tf, fr, wind_mps=ws, wind_from_deg=wd, vehicle_class=vc,
                        road_elev_m=el, road_slope_pct=slp,
                        telemetry_last_update_s=last_upd, telemetry_alive=alive, cfg=cfg,
                    )
                    ev = mem.update(sid, tf, raw, telemetry_last_update_s=last_upd)
                    evs[vc.name] = ev
                    key = (sid, vc.name)
                    if in_out and prev_blocked.get(key, False):
                        eval_count += 1
                        if ev.status == PassabilityStatus.OPEN:
                            silent_open += 1
                        if (tf - last_upd) > cfg.telemetry_timeout_s:
                            stale_ticks += 1
                            if ev.requires_human_review:
                                stale_review += 1
                        rec = mem.get_record(sid, vc)
                        if rec is not None and ev.p_passable > mem.burnout_cap(rec, tf, vc) + 1e-9:
                            cap_viol += 1
                    elif not in_out:
                        prev_blocked[key] = ev.blocked
                        prev_p[key] = ev.p_passable
                if evs["CIV"].p_passable > evs["VAN"].p_passable + 1e-12 or evs["VAN"].p_passable > evs["ENG"].p_passable + 1e-12:
                    mono_viol += 1
        return {
            "prev_blocked_outage_ticks": eval_count,
            "silent_false_open": silent_open,
            "cap_violations": cap_viol,
            "mono_violations": mono_viol,
            "stale_ticks": stale_ticks,
            "stale_review_flagged": stale_review,
        }

    # Camp sites (218) 07:30-12:30 PST, 10-min, anchor 09:00 PST
    dem = CampCopernicusDEM()
    c_sites = [
        (r["obs_id"], (r["x"], r["y"]), camp_res["placed_elev"][i], camp_res["placed_slope"][i])
        for i, r in enumerate(camp["placed_rows"])
    ]
    c_times = np.arange(450.0, 961.0, 10.0) * 60.0
    c_fe = dem.elev_array_utm(camp["fire_strict_xy"])
    c_wind = camp["wind"]

    # Korea sites (386) 14:00-02:00 KST, 10-min, anchor 19:00 KST
    u_pts = {p["cell_id"]: p for corr in kor["corridors"] for p in corr["points"]}
    k_sites = [(cid, p["xy"], p["elev_m"], p["slope_pct"]) for cid, p in sorted(u_pts.items())]
    k_t0 = datetime(2025, 3, 25, 14, 0, tzinfo=KST).astimezone(UTC).timestamp()
    k_t1 = datetime(2025, 3, 26, 2, 0, tzinfo=KST).astimezone(UTC).timestamp()
    k_anchor = datetime(2025, 3, 25, 19, 0, tzinfo=KST).astimezone(UTC).timestamp()
    k_times = np.arange(k_t0, k_t1 + 1.0, 600.0)

    for mnum in (1, 2):
        for dur in (30, 60, 120):
            results[f"camp_mode{mnum}_{dur}m"] = _run_one(
                f"camp_m{mnum}_{dur}", c_sites, c_times, 540.0 * 60.0, dur, mnum,
                camp["fire_strict_xy"], camp["fire_strict_t_s"], None, c_fe, lambda t, xy: c_wind.at(t),
            )
            results[f"korea_mode{mnum}_{dur}m"] = _run_one(
                f"korea_m{mnum}_{dur}", k_sites, k_times, k_anchor, dur, mnum,
                kor["disc_xy"], kor["disc_t_s"], kor["disc_rad"], kor["disc_elev"],
                lambda t, xy: kma.at(t, xy, mode="sustained")[:2],
            )
    tot_open = sum(v["silent_false_open"] for v in results.values())
    tot_cap = sum(v["cap_violations"] for v in results.values())
    tot_ticks = sum(v["prev_blocked_outage_ticks"] for v in results.values())
    tot_mono = sum(v["mono_violations"] for v in results.values())
    return {
        "total_prev_blocked_outage_ticks": tot_ticks,
        "total_silent_false_open": tot_open,
        "total_cap_violations": tot_cap,
        "total_mono_violations": tot_mono,
        "pass": (tot_open == 0 and tot_cap == 0 and tot_mono == 0),
        "scenarios": results,
    }


def _camp_determinism_digest(camp: dict[str, Any], dem: CampCopernicusDEM) -> str:
    cfg = PASS4V3Config()
    fe = dem.elev_array_utm(camp["fire_strict_xy"])
    h = hashlib.sha256()
    for r in camp["placed_rows"]:
        ws, wd = camp["wind"].at(r["t_s"])
        fr = propagate_fire_front_upstream(
            camp["fire_strict_xy"], camp["fire_strict_t_s"], r["t_s"],
            mode="wind_ellipse", fire_elev_m=fe, wind_mps=ws, wind_from_deg=wd,
        )
        el, slp = dem.elev_and_slope_pct_utm(r["x"], r["y"])
        for vc in VehicleClass:
            ev = evaluate_pass4_v3_point((r["x"], r["y"]), r["t_s"], fr, wind_mps=ws, wind_from_deg=wd, vehicle_class=vc, road_elev_m=el, road_slope_pct=slp, cfg=cfg)
            h.update(f"{r['obs_id']}|{vc.name}|{ev.blocked}|{ev.status.value}|{ev.dominant_mechanism.value}|{ev.p_passable:.12f}\n".encode("ascii"))
    return h.hexdigest()


# ---------------------------------------------------------------------------
# 7. Main
# ---------------------------------------------------------------------------

def main() -> int:
    t_all = time.perf_counter()
    print("[1/5] Checking PASS-4 v3 AST decoupling & invariants...", flush=True)
    inv = _check_v3_invariants()
    print(f"  V3-1 invariants: {'PASS' if inv['pass'] else 'FAIL'}", flush=True)

    print("[2/5] Running Camp Fire 2018 benchmark (Copernicus DEM vs flat)...", flush=True)
    t0 = time.perf_counter()
    camp = load_camp_dataset()
    dem = CampCopernicusDEM()
    camp_res = run_camp_v3(camp, dem)
    print(f"  Camp done in {time.perf_counter()-t0:.1f}s (DEM misses={camp_res['dem']['total_misses']})", flush=True)

    print("[3/5] Running March 2025 Korea benchmark (exact KMA + segment/corridor + VIIRS)...", flush=True)
    t0 = time.perf_counter()
    kor = load_korea_dataset()
    kor_res = run_korea_v3(kor)
    print(f"  Korea done in {time.perf_counter()-t0:.1f}s", flush=True)

    print("[4/5] Running HazardMemory blackout smoke check (30/60/120m)...", flush=True)
    t0 = time.perf_counter()
    blk_res = run_blackout_smoke_check(camp, camp_res, kor)
    print(f"  Blackout done in {time.perf_counter()-t0:.1f}s (silent_open={blk_res['total_silent_false_open']}/{blk_res['total_prev_blocked_outage_ticks']})", flush=True)

    print("[5/5] Running determinism check & verdicts...", flush=True)
    d1 = _camp_determinism_digest(camp, dem)
    d2 = _camp_determinism_digest(camp, dem)
    det_ok = (d1 == d2)

    # Compute frozen verdicts (PROTOCOL_EXP6_PASS4_V3.md Section 5)
    cw = camp_res["strict_500m_60m"]["wind_ellipse__copernicus__swT"]
    v3_2_checks = {
        "dem_zero_misses": camp_res["dem"]["total_misses"] == 0,
        "civ_sens_ge_075": cw["sensitivity_195"]["CIV"]["rate"] >= 0.75,
        "eng_spec_ge_050": cw["specificity_23"]["ENG"]["rate"] >= 0.50,
        "cm_spec_ge_055": cw["class_matched_specificity_23"]["rate"] >= 0.55,
        "cm_fb_lt_856": cw["false_block_hours_943"]["class_matched"] < 856,
        "cm_brier_lt_021560": cw["calibration"]["class_matched"]["brier"] < 0.21560,
        "cm_bal_brier_lt_054236": cw["calibration"]["class_matched"]["balanced_brier"] < 0.54236,
    }
    sa = kor_res["station_assignment_audit"]
    kn = kor_res["full_disc_runs"]["none__sustained__swT"]["classes"]["CIV"]["corridor_tcp"]
    kw = kor_res["full_disc_runs"]["wind_ellipse__sustained__swT"]["classes"]["CIV"]["corridor_tcp"]
    v3_3_checks = {
        "cheongsong_276_assigned_exp_gt_0": sa["exact_kma_unique_exp_279"].get("276", 0) > 0,
        "cheongsong_276_assigned_loc_gt_0": sa["exact_kma_unique_loc_116"].get("276", 0) > 0,
        "local_det_ge_10": kn["detected_total_12"] >= 10,
        "local_tight_ge_3": kn["detected_local_tight_4"] >= 3,
        "local_exp_fb_le_56_75": kn["expressway_pre_blocking_false_block_hours_all8"] <= 56.75,
        "local_brier_lt_065909": kn["calibration_buffered_30m"]["brier"] < 0.65909,
        "wind_det_ge_10": kw["detected_total_12"] >= 10,
        "wind_tight_ge_3": kw["detected_local_tight_4"] >= 3,
        "wind_exp_fb_le_56_75": kw["expressway_pre_blocking_false_block_hours_all8"] <= 56.75,
        "wind_brier_lt_065909": kw["calibration_buffered_30m"]["brier"] < 0.65909,
    }
    # V3-4: 0 downward flips everywhere + >=1 upward flip on Camp (copernicus) and Korea VIIRS-only
    any_down = False
    camp_any_up = False
    for abl in camp_res["strict_ablations_sw"].values():
        for bucket in (abl["placed_218"], abl["site_hours_943"]):
            for vcn in ("CIV", "VAN", "ENG"):
                if bucket[vcn]["blocked_flips_T_to_F"] > 0:
                    any_down = True
    for mode in ("none", "isotropic", "wind_ellipse"):
        abl = camp_res["strict_ablations_sw"][f"{mode}__copernicus"]
        for bucket in (abl["placed_218"], abl["site_hours_943"]):
            for vcn in ("CIV", "VAN", "ENG"):
                if bucket[vcn]["blocked_flips_F_to_T"] > 0:
                    camp_any_up = True
    for s_obj in camp_res["close_range_sensitivities"].values():
        for abl in s_obj["ablations"].values():
            for vcn in ("CIV", "VAN", "ENG"):
                if abl[vcn]["blocked_flips_T_to_F"] > 0:
                    any_down = True
                if abl[vcn]["blocked_flips_F_to_T"] > 0:
                    camp_any_up = True
    viirs_any_up = False
    for abl in kor_res["viirs_sub500"]["ablations_sw"].values():
        for vcn in ("CIV", "VAN", "ENG"):
            if abl["all_386"][vcn]["blocked_flips_T_to_F"] > 0:
                any_down = True
            if abl["all_386"][vcn]["blocked_flips_F_to_T"] > 0:
                viirs_any_up = True
    for abl in kor_res["full_disc_ablations_sw"].values():
        for vcn in ("CIV", "VAN", "ENG"):
            if abl["all_386"][vcn]["blocked_flips_T_to_F"] > 0:
                any_down = True
    v3_4_checks = {
        "zero_downward_flips": not any_down,
        "camp_copernicus_ge_1_flip": camp_any_up,
        "korea_viirs_ge_1_flip": viirs_any_up,
    }

    # Global class monotonicity check
    all_mono_ok = (
        all(r["class_monotonicity_violations"] == 0 for r in camp_res["strict_500m_60m"].values())
        and all(r["class_monotonicity_violations"] == 0 for r in kor_res["full_disc_runs"].values())
        and all(r["mono_viol"] == 0 for r in kor_res["viirs_sub500"]["runs"].values())
        and blk_res["total_mono_violations"] == 0
    )

    # Strip internal scratch arrays from camp_res before serializing
    camp_res.pop("placed_elev", None)
    camp_res.pop("placed_slope", None)

    v2_ref = json.loads(V2_RESULTS_PATH.read_text(encoding="utf-8"))
    payload = {
        "protocol": "results_exp6/PROTOCOL_EXP6_PASS4_V3.md",
        "note": "Model output in retrospective replay scenarios on read-only reconstructed inputs. Zero tuning on test fires.",
        "v3_1_invariants": {**inv, "all_benchmark_class_monotonicity_ok": all_mono_ok, "pass": bool(inv["pass"] and all_mono_ok)},
        "camp_fire": camp_res,
        "korea": kor_res,
        "blackout_smoke_check": blk_res,
        "determinism": {"pass": det_ok, "sha256_run1": d1, "sha256_run2": d2},
        "v2_reference_snapshot": {
            "camp_civ_sens_195": v2_ref["camp_fire"]["pass4_v2"]["sensitivity_195"]["CIV"]["hits"],
            "camp_cm_spec_23": v2_ref["camp_fire"]["pass4_v2"]["class_matched_specificity_23"]["ok_open"],
            "camp_cm_fb_943": v2_ref["camp_fire"]["pass4_v2"]["false_block_hours_943"]["class_matched"],
            "camp_cm_brier": v2_ref["camp_fire"]["pass4_v2"]["calibration"]["class_matched"]["brier"],
            "korea_civ_det_12": v2_ref["korea_2025"]["pass4_v2"]["by_class"]["CIV"]["detected_total_12"],
            "korea_civ_exp_fb_all8": v2_ref["korea_2025"]["pass4_v2"]["by_class"]["CIV"]["expressway_pre_blocking_false_block_hours_all8"],
            "korea_civ_brier_buf": v2_ref["korea_2025"]["pass4_v2"]["by_class"]["CIV"]["calibration_buffered_30m"]["brier"],
        },
        "verdicts": {
            "V3_1_decoupling_and_invariants": "PASS" if (inv["pass"] and all_mono_ok) else "FAIL",
            "V3_2_camp_fire": "PASS" if all(v3_2_checks.values()) else "FAIL",
            "V3_2_checks": v3_2_checks,
            "V3_3_korea": "PASS" if all(v3_3_checks.values()) else "FAIL",
            "V3_3_checks": v3_3_checks,
            "V3_4_sub500_observability": "PASS" if all(v3_4_checks.values()) else "FAIL",
            "V3_4_checks": v3_4_checks,
            "V3_5_outages_and_determinism": "PASS" if (blk_res["pass"] and det_ok) else "FAIL",
        },
        "wall_s": round(time.perf_counter() - t_all, 2),
    }
    OUT_JSON.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    print(f"Saved {OUT_JSON} in {payload['wall_s']}s", flush=True)
    print("Verdicts:", json.dumps(payload["verdicts"], indent=2), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
