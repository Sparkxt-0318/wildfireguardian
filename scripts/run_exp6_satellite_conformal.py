#!/usr/bin/env python3
"""Experiment 6 Phase B Benchmark: Satellite Arrival-Time Uncertainty & Conformal Safety Buffer.

Implements the frozen Phase B protocol (`results_exp6/PROTOCOL_EXP6_REVIEW_SOLVER.md`):
  1. Extract paired early-arrival residuals r_i = T_hat_sat(e_i) - T_ground(e_i)
     (r_i > 0 = satellite arrival optimistically late = dangerous early ground arrival):
       - Camp Fire 2018: 195 NIST `ROAD_CLOSED` rows + 23 NIST TN 2252 burnovers vs
           (a) VIIRS 375 m (`detections.csv`, 375 m radius primary + 265.17 m sensitivity)
           (b) VIIRS 375 m + GOES-16 FDCC 2000 m (`goes16_fdcc_pixels_bbox.csv`, scan_end_utc)
           (c) Strict 375 m arrival field (`C_M0_strict`, `C_MR_strict` from `test1_road_state.csv`)
       - March 2025 Korea RD1-RD12: 12 official corridor road-blocking timestamps vs
           (a) VIIRS 375 m only (`fire_discs.json`, r_m <= 500 m)
           (b) Full `fire_discs.json` (VIIRS 375 m + MODIS 1000 m + AHI 2000 m)
  2. Decompose each residual against Delta_t_lag + r_pix / R_eff (with r_pix = 375 / sqrt(2) m
     for VIIRS, plus sensor-specific r_pix for MODIS/GOES/AHI).
  3. Run strictly chronological (50/50) and fire-grouped (Camp -> Korea, Korea -> Camp)
     split-conformal calibration at alpha in {0.10, 0.05} (zero test leakage).
  4. Verify Theorem 1 (1-Lipschitz leave-by propagation) on `camp_0830` and `uiseong_1400`
     real graphs across calibrated buffers (0 algebraic violations).

All outputs are model outputs in retrospective replay scenarios on read-only inputs.
"""
from __future__ import annotations

import csv
import json
import math
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Any

import numpy as np
from scipy.spatial import cKDTree

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.run_exp6_pass4_v2 import (  # noqa: E402
    CAMP_DIR,
    KST,
    PST,
    TO_5179,
    TO_UTM10,
    UTC,
    _camp_parse_closure_min,
    load_camp_dataset,
    load_korea_dataset,
)
from scripts.run_exp6_pass4_v3 import EXACT_KMA_STATIONS_LL, KoreaKMAWindV3  # noqa: E402
from src.data_loader import load_camp_fire_snapshot, load_uiseong_andong_snapshot  # noqa: E402
from src.pass4_v3 import MIN_HEAD_SPREAD_MPS, WIND_SPREAD_RULE_FRAC  # noqa: E402
from src.satellite_uncertainty import (  # noqa: E402
    GEO_R_PIX_M,
    MODIS_R_PIX_M,
    VIIRS_PIXEL_M,
    VIIRS_R_PIX_M,
    PairedArrivalResidual,
    chronological_split,
    compute_overpass_clusters,
    evaluate_split_conformal,
    lookup_preceding_gap_s,
    nonnegative_safety_buffer,
    pixel_half_diagonal_m,
    split_conformal_quantile,
    verify_theorem1_lipschitz,
)

CAMP_VIIRS_CSV = Path("/Users/jp/Desktop/wfg-road-lost-first/fires/camp_2018/inputs/detections.csv")
CAMP_GOES_CSV = Path("/Users/jp/Desktop/wfg-road-lost-first/raw/camp_2018/goes/goes16_fdcc_pixels_bbox.csv")
KOREA_DISCS_JSON = Path("/Users/jp/wildfireguardian-forecast/research/kcf-replay/fire_discs.json")
OUT_JSON = ROOT / "results_exp6/exp6_satellite_conformal_results.json"

CAMP_T0_PST = datetime(2018, 11, 8, 0, 0, tzinfo=PST)
CAMP_IGNITION_S = (6 * 60 + 15) * 60.0  # 2018-11-08 06:15 PST (NIST TN 2135)


def _load_camp_viirs() -> tuple[np.ndarray, np.ndarray, list[str]]:
    xy, ts, sensors = [], [], []
    cutoff = datetime(2018, 11, 11, 0, 0, tzinfo=UTC)
    with CAMP_VIIRS_CSV.open(encoding="utf-8") as f:
        for r in csv.DictReader(f):
            dt = datetime.fromisoformat(r["acq_utc"].replace("Z", "+00:00"))
            if dt <= cutoff:
                x, y = TO_UTM10.transform(float(r["lon"]), float(r["lat"]))
                xy.append((x, y))
                ts.append((dt - CAMP_T0_PST).total_seconds())
                sensors.append(r["sensor"])
    return np.array(xy, dtype=float), np.array(ts, dtype=float), sensors


def _load_camp_goes() -> tuple[np.ndarray, np.ndarray]:
    xy, ts = [], []
    with CAMP_GOES_CSV.open(encoding="utf-8") as f:
        for r in csv.DictReader(f):
            if r.get("kept", "0") != "1":
                continue
            dt = datetime.fromisoformat(r["scan_end_utc"].replace("Z", "+00:00"))
            x, y = TO_UTM10.transform(float(r["lon"]), float(r["lat"]))
            xy.append((x, y))
            ts.append((dt - CAMP_T0_PST).total_seconds())
    return np.array(xy, dtype=float), np.array(ts, dtype=float)


def _summarize_residuals(records: list[PairedArrivalResidual]) -> dict[str, Any]:
    matched = [r for r in records if not r.is_right_censored and r.residual_s is not None]
    n_tot = len(records)
    n_m = len(matched)
    if n_m == 0:
        return {"n_total": n_tot, "n_matched": 0, "n_right_censored": n_tot}
    rs_min = np.array([float(r.residual_s) / 60.0 for r in matched], dtype=float)
    lags_min = np.array([float(r.delta_t_lag_s) / 60.0 for r in matched if r.delta_t_lag_s is not None], dtype=float)
    pix_min = np.array([float(r.pixel_term_s) / 60.0 for r in matched if r.pixel_term_s is not None], dtype=float)
    vpix_min = np.array([float(r.viirs_pixel_term_s) / 60.0 for r in matched], dtype=float)
    bnds_min = np.array([float(r.censoring_bound_s) / 60.0 for r in matched if r.censoring_bound_s is not None], dtype=float)
    exc_min = np.array([float(r.excess_over_bound_s) / 60.0 for r in matched if r.excess_over_bound_s is not None], dtype=float)
    return {
        "n_total": n_tot,
        "n_matched": n_m,
        "n_right_censored": n_tot - n_m,
        "n_positive_late_sat": int(np.sum(rs_min > 0.0)),
        "frac_positive_late_sat": round(float(np.mean(rs_min > 0.0)), 4),
        "n_nonpositive_early_or_ontime": int(np.sum(rs_min <= 0.0)),
        "residual_min": {
            "min": round(float(np.min(rs_min)), 2),
            "p25": round(float(np.percentile(rs_min, 25)), 2),
            "median": round(float(np.median(rs_min)), 2),
            "mean": round(float(np.mean(rs_min)), 2),
            "p75": round(float(np.percentile(rs_min, 75)), 2),
            "p90": round(float(np.percentile(rs_min, 90)), 2),
            "p95": round(float(np.percentile(rs_min, 95)), 2),
            "max": round(float(np.max(rs_min)), 2),
        },
        "delta_t_lag_min": {
            "median": round(float(np.median(lags_min)), 2),
            "max": round(float(np.max(lags_min)), 2),
        } if lags_min.size else None,
        "pixel_term_min": {
            "median": round(float(np.median(pix_min)), 2),
            "max": round(float(np.max(pix_min)), 2),
        } if pix_min.size else None,
        "viirs_pixel_term_ref_min": {
            "median": round(float(np.median(vpix_min)), 2),
            "max": round(float(np.max(vpix_min)), 2),
        },
        "censoring_bound_min": {
            "median": round(float(np.median(bnds_min)), 2),
            "max": round(float(np.max(bnds_min)), 2),
        } if bnds_min.size else None,
        "within_censoring_bound_count": int(np.sum(exc_min <= 0.0)) if exc_min.size else None,
        "exceeds_censoring_bound_count": int(np.sum(exc_min > 0.0)) if exc_min.size else None,
        "excess_over_bound_min_max": round(float(np.max(exc_min)), 2) if exc_min.size else None,
        "excess_over_bound_min_median_pos": (
            round(float(np.median(exc_min[exc_min > 0.0])), 2) if np.any(exc_min > 0.0) else None
        ),
    }


def _extract_camp_residuals(
    camp: dict[str, Any],
    v_xy: np.ndarray,
    v_t: np.ndarray,
    v_sens: list[str],
    g_xy: np.ndarray,
    g_t: np.ndarray,
) -> dict[str, list[PairedArrivalResidual]]:
    wind = camp["wind"]
    v_cl_t, v_cl_gap = compute_overpass_clusters(v_t, cluster_tol_s=900.0, ignition_t_s=CAMP_IGNITION_S)
    g_cl_t, g_cl_gap = compute_overpass_clusters(g_t, cluster_tol_s=60.0, ignition_t_s=CAMP_IGNITION_S)

    v_tree = cKDTree(v_xy)
    g_tree = cKDTree(g_xy)

    rc_rows = [r for r in camp["placed_rows"] if not r["is_passable"]]
    # Also load C_M0_strict from test1_road_state.csv
    with (CAMP_DIR / "out/test1_road_state.csv").open(encoding="utf-8") as f:
        t1_map = {r["obs_id"]: r for r in csv.DictReader(f)}

    def _pair_events(events: list[tuple[str, str, float, float, float]], mode: str, viirs_rad: float = 375.0) -> list[PairedArrivalResidual]:
        out: list[PairedArrivalResidual] = []
        for eid, kind, x, y, tg_s in events:
            ws, _ = wind.at(tg_s)
            r_eff = max(MIN_HEAD_SPREAD_MPS, WIND_SPREAD_RULE_FRAC * max(0.0, ws))
            v_pix_term = VIIRS_R_PIX_M / r_eff

            t_sat: float | None = None
            sensor: str | None = None
            rad_m: float | None = None
            r_pix: float | None = None
            lag_s: float | None = None

            if mode in ("viirs", "viirs_goes"):
                idxs = v_tree.query_ball_point((x, y), viirs_rad)
                if idxs:
                    best_i = min(idxs, key=lambda i: (float(v_t[i]), i))
                    t_sat = float(v_t[best_i])
                    sensor = v_sens[best_i]
                    rad_m = float(viirs_rad)
                    r_pix = VIIRS_R_PIX_M
                    lag_s = lookup_preceding_gap_s(t_sat, v_cl_t, v_cl_gap)
            if mode == "viirs_goes":
                g_idxs = g_tree.query_ball_point((x, y), 2000.0)
                if g_idxs:
                    best_g = min(g_idxs, key=lambda i: (float(g_t[i]), i))
                    tg_det = float(g_t[best_g])
                    if t_sat is None or tg_det < t_sat:
                        t_sat = tg_det
                        sensor = "GOES-16 FDCC"
                        rad_m = 2000.0
                        r_pix = GEO_R_PIX_M
                        lag_s = lookup_preceding_gap_s(t_sat, g_cl_t, g_cl_gap)
            elif mode in ("C_M0_strict", "C_MR_strict"):
                row_raw = t1_map.get(eid)
                if row_raw is not None:
                    cm = _camp_parse_closure_min(row_raw.get(mode, ""))
                    if math.isfinite(cm):
                        t_sat = cm * 60.0
                        sensor = mode
                        rad_m = 375.0
                        r_pix = VIIRS_R_PIX_M
                        lag_s = 0.0  # Ground-report-derived arrival field (no orbital revisit gap)

            if t_sat is None:
                out.append(PairedArrivalResidual(
                    event_id=eid, fire_id="camp_2018", event_kind=kind, t_ground_s=tg_s,
                    t_sat_s=None, residual_s=None, matched_sensor=None, matched_radius_m=None,
                    r_pix_m=None, wind_mps=ws, r_eff_ms=r_eff, delta_t_lag_s=None,
                    pixel_term_s=None, viirs_pixel_term_s=v_pix_term, censoring_bound_s=None,
                    excess_over_bound_s=None, is_right_censored=True,
                ))
            else:
                res_s = t_sat - tg_s
                p_term = (r_pix / r_eff) if r_pix is not None else v_pix_term
                bnd = (lag_s + p_term) if lag_s is not None else None
                exc = (res_s - bnd) if bnd is not None else None
                out.append(PairedArrivalResidual(
                    event_id=eid, fire_id="camp_2018", event_kind=kind, t_ground_s=tg_s,
                    t_sat_s=t_sat, residual_s=res_s, matched_sensor=sensor, matched_radius_m=rad_m,
                    r_pix_m=r_pix, wind_mps=ws, r_eff_ms=r_eff, delta_t_lag_s=lag_s,
                    pixel_term_s=p_term, viirs_pixel_term_s=v_pix_term, censoring_bound_s=bnd,
                    excess_over_bound_s=exc, is_right_censored=False,
                ))
        return out

    rc_ev = [(r["obs_id"], "road_blocked", r["x"], r["y"], r["t_s"]) for r in rc_rows]
    bo_ev = [(f"BO_{b['bo_id']}", "burnover", b["xy"][0], b["xy"][1], b["t0_s"]) for b in camp["burnovers"]]

    return {
        "camp_rc_viirs_375": _pair_events(rc_ev, "viirs", 375.0),
        "camp_rc_viirs_rpix": _pair_events(rc_ev, "viirs", VIIRS_R_PIX_M),
        "camp_rc_viirs_goes": _pair_events(rc_ev, "viirs_goes", 375.0),
        "camp_rc_M0_strict": _pair_events(rc_ev, "C_M0_strict"),
        "camp_rc_MR_strict": _pair_events(rc_ev, "C_MR_strict"),
        "camp_bo_viirs_375": _pair_events(bo_ev, "viirs", 375.0),
        "camp_bo_viirs_goes": _pair_events(bo_ev, "viirs_goes", 375.0),
    }


def _extract_korea_residuals(kor: dict[str, Any]) -> dict[str, list[PairedArrivalResidual]]:
    discs_raw = json.loads(KOREA_DISCS_JSON.read_text(encoding="utf-8"))["discs"]
    d_xy = np.array([[float(d["x"]), float(d["y"])] for d in discs_raw], dtype=float)
    d_t = np.array([datetime.fromisoformat(d["t_utc"]).timestamp() for d in discs_raw], dtype=float)
    d_r = np.array([float(d["r_m"]) for d in discs_raw], dtype=float)
    d_src = [str(d.get("src", "")) for d in discs_raw]

    t_ign = float(np.min(d_t))
    v_mask = d_r <= 500.0
    m_mask = (d_r > 500.0) & (d_r <= 1200.0)
    a_mask = d_r > 1200.0

    v_cl_t, v_cl_gap = compute_overpass_clusters(d_t[v_mask], cluster_tol_s=900.0, ignition_t_s=t_ign)
    m_cl_t, m_cl_gap = compute_overpass_clusters(d_t[m_mask], cluster_tol_s=900.0, ignition_t_s=t_ign)
    a_cl_t, a_cl_gap = compute_overpass_clusters(d_t[a_mask], cluster_tol_s=60.0, ignition_t_s=t_ign)

    kma = KoreaKMAWindV3(stations_ll=EXACT_KMA_STATIONS_LL)

    def _pair_corridors(viirs_only: bool) -> list[PairedArrivalResidual]:
        mask = v_mask if viirs_only else np.ones(len(d_t), dtype=bool)
        s_xy, s_t, s_r = d_xy[mask], d_t[mask], d_r[mask]
        s_src = [src for src, keep in zip(d_src, mask) if keep]
        out: list[PairedArrivalResidual] = []
        for corr in kor["corridors"]:
            rid = corr["id"]
            rec_t = float(corr["recorded_t_s"])
            pts = np.array([p["xy"] for p in corr["points"]], dtype=float)
            cx, cy = float(pts[:, 0].mean()), float(pts[:, 1].mean())
            ws, _, _ = kma.at(rec_t, (cx, cy), mode="sustained")
            r_eff = max(MIN_HEAD_SPREAD_MPS, WIND_SPREAD_RULE_FRAC * max(0.0, ws))
            v_pix_term = VIIRS_R_PIX_M / r_eff

            best_t = math.inf
            best_idx = -1
            for px, py in pts:
                hit = np.hypot(s_xy[:, 0] - px, s_xy[:, 1] - py) <= s_r
                if np.any(hit):
                    idxs = np.flatnonzero(hit)
                    bi = int(min(idxs, key=lambda j: (float(s_t[j]), float(s_r[j]), int(j))))
                    bt = float(s_t[bi])
                    if bt < best_t or (bt == best_t and s_r[bi] < s_r[best_idx]):
                        best_t = bt
                        best_idx = bi

            if best_idx < 0:
                out.append(PairedArrivalResidual(
                    event_id=rid, fire_id="korea_2025", event_kind="corridor_rd", t_ground_s=rec_t,
                    t_sat_s=None, residual_s=None, matched_sensor=None, matched_radius_m=None,
                    r_pix_m=None, wind_mps=ws, r_eff_ms=r_eff, delta_t_lag_s=None,
                    pixel_term_s=None, viirs_pixel_term_s=v_pix_term, censoring_bound_s=None,
                    excess_over_bound_s=None, is_right_censored=True,
                ))
            else:
                rad = float(s_r[best_idx])
                src = s_src[best_idx]
                if rad <= 500.0:
                    r_pix = VIIRS_R_PIX_M
                    lag_s = lookup_preceding_gap_s(best_t, v_cl_t, v_cl_gap)
                elif rad <= 1200.0:
                    r_pix = MODIS_R_PIX_M
                    lag_s = lookup_preceding_gap_s(best_t, m_cl_t, m_cl_gap)
                else:
                    r_pix = GEO_R_PIX_M
                    lag_s = lookup_preceding_gap_s(best_t, a_cl_t, a_cl_gap)
                res_s = best_t - rec_t
                p_term = r_pix / r_eff
                bnd = (lag_s + p_term) if lag_s is not None else None
                exc = (res_s - bnd) if bnd is not None else None
                out.append(PairedArrivalResidual(
                    event_id=rid, fire_id="korea_2025", event_kind="corridor_rd", t_ground_s=rec_t,
                    t_sat_s=best_t, residual_s=res_s, matched_sensor=src, matched_radius_m=rad,
                    r_pix_m=r_pix, wind_mps=ws, r_eff_ms=r_eff, delta_t_lag_s=lag_s,
                    pixel_term_s=p_term, viirs_pixel_term_s=v_pix_term, censoring_bound_s=bnd,
                    excess_over_bound_s=exc, is_right_censored=False,
                ))
        return out

    return {
        "korea_rd_viirs_375": _pair_corridors(viirs_only=True),
        "korea_rd_full_discs": _pair_corridors(viirs_only=False),
    }


def _record_to_dict(r: PairedArrivalResidual) -> dict[str, Any]:
    return {
        "event_id": r.event_id,
        "fire_id": r.fire_id,
        "event_kind": r.event_kind,
        "t_ground_s": round(r.t_ground_s, 1),
        "t_sat_s": round(r.t_sat_s, 1) if r.t_sat_s is not None else None,
        "residual_min": round(r.residual_s / 60.0, 2) if r.residual_s is not None else None,
        "matched_sensor": r.matched_sensor,
        "matched_radius_m": r.matched_radius_m,
        "wind_mps": round(r.wind_mps, 2),
        "r_eff_ms": round(r.r_eff_ms, 3),
        "delta_t_lag_min": round(r.delta_t_lag_s / 60.0, 2) if r.delta_t_lag_s is not None else None,
        "pixel_term_min": round(r.pixel_term_s / 60.0, 2) if r.pixel_term_s is not None else None,
        "viirs_pixel_term_min": round(r.viirs_pixel_term_s / 60.0, 2),
        "censoring_bound_min": round(r.censoring_bound_s / 60.0, 2) if r.censoring_bound_s is not None else None,
        "excess_over_bound_min": round(r.excess_over_bound_s / 60.0, 2) if r.excess_over_bound_s is not None else None,
        "is_right_censored": r.is_right_censored,
    }


def main() -> int:
    t0 = time.perf_counter()
    print("[Phase B 1/4] Loading Camp Fire 2018 & Korea 2025 datasets...", flush=True)
    camp = load_camp_dataset()
    kor = load_korea_dataset()
    v_xy, v_t, v_sens = _load_camp_viirs()
    g_xy, g_t = _load_camp_goes()
    print(f"  Camp VIIRS={len(v_t)}, GOES-16={len(g_t)}, Korea discs={len(kor['disc_t_s'])}", flush=True)

    print("[Phase B 2/4] Extracting paired early-arrival residuals & bound decompositions...", flush=True)
    camp_recs = _extract_camp_residuals(camp, v_xy, v_t, v_sens, g_xy, g_t)
    kor_recs = _extract_korea_residuals(kor)
    all_recs = {**camp_recs, **kor_recs}
    summaries = {k: _summarize_residuals(v) for k, v in all_recs.items()}
    for k, s in summaries.items():
        rm = s.get("residual_min") or {}
        print(f"  {k:22s}: matched={s['n_matched']}/{s['n_total']}, pos={s.get('n_positive_late_sat')}, med={rm.get('median')} min, p90={rm.get('p90')} min, max={rm.get('max')} min", flush=True)

    print("[Phase B 3/4] Running strictly causal split-conformal evaluations...", flush=True)
    splits: dict[str, Any] = {}
    # Chronological 50/50 on Camp datasets
    for key in ("camp_rc_viirs_375", "camp_rc_viirs_goes", "camp_rc_M0_strict", "camp_rc_MR_strict", "camp_bo_viirs_375", "camp_bo_viirs_goes"):
        c_part, t_part = chronological_split(all_recs[key], frac_cal=0.5)
        splits[f"chrono50_{key}"] = evaluate_split_conformal(c_part, t_part, label=f"Chrono 50/50: {key}")

    # Fire-grouped cross-fire transfers (zero leakage)
    splits["xfire_camp_to_korea_viirs"] = evaluate_split_conformal(
        camp_recs["camp_rc_viirs_375"] + camp_recs["camp_bo_viirs_375"],
        kor_recs["korea_rd_viirs_375"],
        label="Fire-grouped: Camp VIIRS -> Korea VIIRS (matched)",
    )
    splits["xfire_camp_to_korea_viirs_cens_inf"] = evaluate_split_conformal(
        camp_recs["camp_rc_viirs_375"] + camp_recs["camp_bo_viirs_375"],
        kor_recs["korea_rd_viirs_375"],
        label="Fire-grouped: Camp VIIRS -> Korea VIIRS (censored=+inf)",
        include_right_censored_as_inf=True,
    )
    splits["xfire_camp_to_korea_multisensor"] = evaluate_split_conformal(
        camp_recs["camp_rc_viirs_goes"] + camp_recs["camp_bo_viirs_goes"],
        kor_recs["korea_rd_full_discs"],
        label="Fire-grouped: Camp VIIRS+GOES -> Korea full fire_discs",
    )
    splits["xfire_korea_to_camp_multisensor"] = evaluate_split_conformal(
        kor_recs["korea_rd_full_discs"],
        camp_recs["camp_rc_viirs_goes"] + camp_recs["camp_bo_viirs_goes"],
        label="Fire-grouped (reverse): Korea full fire_discs -> Camp VIIRS+GOES",
    )
    kc, kt = chronological_split(kor_recs["korea_rd_full_discs"], frac_cal=0.5)
    splits["chrono50_korea_rd_full_discs"] = evaluate_split_conformal(kc, kt, label="Chrono 50/50: Korea full fire_discs")

    # Zero-leakage sanity check: mutate test residuals by +1e6 and verify q identical
    leak_ok = True
    for sname, cal_r, test_r in (
        ("camp_viirs", *chronological_split(camp_recs["camp_rc_viirs_375"], 0.5)),
        ("camp_vg", *chronological_split(camp_recs["camp_rc_viirs_goes"], 0.5)),
        ("xfire_vg", camp_recs["camp_rc_viirs_goes"], kor_recs["korea_rd_full_discs"]),
    ):
        res_a = evaluate_split_conformal(cal_r, test_r, label=sname)
        mut_test = [
            PairedArrivalResidual(**{**r.__dict__, "residual_s": (r.residual_s + 1e6) if r.residual_s is not None else None})
            for r in test_r
        ]
        res_b = evaluate_split_conformal(cal_r, mut_test, label=sname + "_mut")
        for a in ("0.10", "0.05"):
            if res_a["by_alpha"][a]["q_raw_s"] != res_b["by_alpha"][a]["q_raw_s"] or res_a["by_alpha"][a]["q_buf_s"] != res_b["by_alpha"][a]["q_buf_s"]:
                leak_ok = False

    print("[Phase B 4/4] Verifying Theorem 1 (1-Lipschitz leave-by propagation) on real graphs...", flush=True)
    snap_camp = load_camp_fire_snapshot("08:30", tau_load=600)
    snap_kor = load_uiseong_andong_snapshot("2025-03-25T05:00:00+00:00", source="fire_discs", tau_load=600)

    # Buffers to verify on real graphs: calibrated Camp VIIRS+GOES (chrono50) at 0.10/0.05,
    # calibrated Camp M0_strict at 0.10/0.05, calibrated Camp VIIRS at 0.10, and calibrated xfire VIIRS+GOES at 0.10/0.05
    buf_specs = [
        ("camp_0830", snap_camp, "chrono50_camp_rc_viirs_goes", "0.10"),
        ("camp_0830", snap_camp, "chrono50_camp_rc_viirs_goes", "0.05"),
        ("camp_0830", snap_camp, "chrono50_camp_rc_M0_strict", "0.10"),
        ("camp_0830", snap_camp, "chrono50_camp_rc_viirs_375", "0.10"),
        ("uiseong_1400", snap_kor, "xfire_camp_to_korea_multisensor", "0.10"),
        ("uiseong_1400", snap_kor, "xfire_camp_to_korea_multisensor", "0.05"),
        ("uiseong_1400", snap_kor, "xfire_camp_to_korea_viirs", "0.10"),
    ]
    thm1_results: dict[str, Any] = {}
    tot_thm1_viol = 0
    for s_lbl, snap, sp_key, a_key in buf_specs:
        entry = splits[sp_key]["by_alpha"][a_key]
        q_s = math.inf if entry["q_buf_s"] is None else float(entry["q_buf_s"])
        res_t = verify_theorem1_lipschitz(snap.graph, snap.task, q_s, n_random_trials=3, rng_seed=20261217)
        thm1_results[f"{s_lbl}__{sp_key}__a{a_key}"] = res_t
        tot_thm1_viol += int(res_t["total_violations"])
        print(f"  {s_lbl} | {sp_key} a={a_key}: q={res_t['q_min']} min, ow_med_shift={res_t.get('oneway_median_shift_min')} min, rt_med_shift={res_t.get('roundtrip_median_shift_min')} min, viol={res_t['total_violations']}", flush=True)

    # Also summarize Korea per-road table & Camp burnovers per-event table
    korea_detail = {
        "viirs_375": [_record_to_dict(r) for r in kor_recs["korea_rd_viirs_375"]],
        "full_discs": [_record_to_dict(r) for r in kor_recs["korea_rd_full_discs"]],
    }
    camp_bo_detail = {
        "viirs_375": [_record_to_dict(r) for r in camp_recs["camp_bo_viirs_375"]],
        "viirs_goes": [_record_to_dict(r) for r in camp_recs["camp_bo_viirs_goes"]],
    }

    b1_checks = {
        "zero_causal_leakage": leak_ok,
        "theorem1_zero_violations": tot_thm1_viol == 0,
    }
    payload = {
        "protocol": "results_exp6/PROTOCOL_EXP6_REVIEW_SOLVER.md",
        "note": "Model output in retrospective replay scenarios on read-only inputs. Zero test residuals leak into calibration.",
        "viirs_r_pix_m": round(VIIRS_R_PIX_M, 4),
        "modis_r_pix_m": round(MODIS_R_PIX_M, 4),
        "geo_r_pix_m": round(GEO_R_PIX_M, 4),
        "residual_summaries": summaries,
        "split_conformal": splits,
        "korea_rd1_rd12_detail": korea_detail,
        "camp_burnovers_23_detail": camp_bo_detail,
        "theorem1_lipschitz": thm1_results,
        "verdict_B_1": "PASS" if all(b1_checks.values()) else "FAIL",
        "verdict_B_1_checks": b1_checks,
        "wall_s": round(time.perf_counter() - t0, 2),
    }
    OUT_JSON.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    print(f"Saved {OUT_JSON} in {payload['wall_s']}s | B-1 = {payload['verdict_B_1']}", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
