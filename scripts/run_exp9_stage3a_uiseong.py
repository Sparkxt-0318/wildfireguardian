#!/usr/bin/env python3
"""Experiment 9 — Stage 3a: Uiseong-Andong & Yeongdeok 2025 Real-Data Grounding.

Reuses verified local read-only inputs:
  - Real HRSL population (`population.csv`) + MOIS 65+ elderly (`per_place_real.csv`)
  - Exact KMA ASOS stations (`KoreaKMAWindV3`: 136 Andong, 276 Cheongsong,
    277 Yeongdeok, 278 Uiseong; sustained + gust)
  - Choi 375 m arrival-time raster (`KFS_01_pswt_ok_toa.tif`) & VIIRS/AHI/MODIS `fire_discs.json`
  - Official KEC expressway blockage events (`kec_official_closure_events.csv`)
    and KEC dataset 148 15-min VDS derived blockage-run outputs (`vds2_*.csv`)
  - Documented `RD1-RD12` corridors (`uiseong_andong_2025` + `yeongdeok_2025`)
    plus National Route 7 (`ref='7'`) sampled inside `yeongdeok_2025`.

Also probes live `data.ex.co.kr` and `openapi.its.go.kr` with strict <= 15 s
timeouts to record key-gated / real-time-only status for `NEEDS.md`.

All outputs are model outputs on reconstructed timing in simulated scenarios.
"""
from __future__ import annotations

import csv
import json
import sys
import time
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import numpy as np
from pyproj import Transformer

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.run_exp6_pass4_v2 import (  # noqa: E402
    KOREA_ROADNAMES_PATH,
    KOREA_ROOT,
    KST,
    TO_LL5179,
    UTC,
    KoreaTerrainDEM,
    load_korea_dataset,
)
from scripts.run_exp6_pass4_v3 import (  # noqa: E402
    EXACT_KMA_STATIONS_LL,
    KoreaKMAWindV3,
    _causal_slice_v3,
)
from src.ctm_traffic import CTM_DT_S, TD_KNOT_STEP_S  # noqa: E402
from src.data_loader import load_uiseong_andong_snapshot  # noqa: E402
from src.exp9_common import (  # noqa: E402
    DATA_EXP9,
    MODEL_OUTPUT_DISCLAIMER,
    OCCUPANCY_GRID,
    RESULTS_EXP9,
    T_MOB_GRID_S,
    clone_snapshot_with_demand,
    http_get_bytes,
    run_ctm_calibration_sweep,
    run_single_ctm_with_fleet,
    save_json,
    score_onset_benchmarks,
    shortest_free_path,
    utc_now_iso,
)
from src.exp9_pass4_g4 import evaluate_pass4_v3_mode, summarize_pass4_pair  # noqa: E402
from src.fleet import FleetConfig  # noqa: E402
from src.pass4_v3 import PASS4V3Config, UpstreamFront, VehicleClass, propagate_fire_front_upstream  # noqa: E402

EX_URL = "https://data.ex.co.kr/openapi/trafficapi/trafficAll?key=test&type=json"
ITS_URL = "https://openapi.its.go.kr:9443/trafficInfo?apiKey=test&type=all&getType=json"
VDS_DIR = KOREA_ROOT / "research/kcf-validate/out/vds"
KEC_OFFICIAL_CSV = KOREA_ROOT / "research/kcf-validate/out/kec_official_closure_events.csv"


def probe_korea_traffic_apis() -> dict[str, Any]:
    out: dict[str, Any] = {}
    for name, url in (("korea_ex_openapi", EX_URL), ("korea_its_openapi", ITS_URL)):
        try:
            code, body, final_url = http_get_bytes(url, timeout_s=12.0)
            snippet = body[:240].decode("utf-8", errors="ignore").replace("\n", " ").strip()
            out[name] = {
                "url": url.split("?")[0],
                "http_status": code,
                "final_url": final_url.split("?")[0],
                "historical_2025_03_25_available": False,
                "snippet": snippet[:180],
            }
        except Exception as exc:
            out[name] = {
                "url": url.split("?")[0],
                "http_status": None,
                "historical_2025_03_25_available": False,
                "error": str(exc)[:180],
            }
    out["korea_ex_openapi"]["note"] = (
        "Key-gated / request blocked without registered EX_API_KEY; historical 2025-03-25..26 "
        "speed/volume requires data.ex.co.kr batch download (dataset 148 15-min VDS)."
    )
    out["korea_its_openapi"]["note"] = (
        "Real-time link traffic feed only (apiKey=test returns 20-item sample); does not serve "
        "historical 2025-03-25..26 archive. Local derived KEC 15-min VDS tables used instead."
    )
    return out


def build_ref_corridor(
    snap,
    rn: dict[str, Any],
    ref: str,
    axis: str,
    reverse_dir: bool = False,
) -> tuple[list[int], int, float]:
    """Trace the longest directed carriageway inside highway `ref` along `axis` ('x' or 'y')."""
    from collections import deque
    g = snap.graph
    es = [
        e for e, sw in enumerate(g.source_ways or [])
        if sw is not None and ref in ((rn.get(str(sw)) or {}).get("refs") or [])
    ]
    if not es:
        return [], 0, 0.0
    adj: dict[int, list[int]] = {}
    indeg: dict[int, int] = {}
    nodes: set[int] = set()
    for e in es:
        u, v = g.tail[e], g.head[e]
        adj.setdefault(u, []).append(e)
        indeg.setdefault(u, 0)
        indeg[v] = indeg.get(v, 0) + 1
        nodes.add(u)
        nodes.add(v)
    ax = 0 if axis == "x" else 1
    starts = [u for u, d in indeg.items() if d == 0]
    sorted_n = sorted(nodes, key=lambda i: g.node_xy[i][ax])
    if len(starts) < 4:
        starts.extend(sorted_n[:4] + sorted_n[-4:])
    best_len = 0.0
    best_edges: list[int] = []
    best_dt = 0
    for s in sorted(set(starts)):
        dist: dict[int, tuple[float, int]] = {s: (0.0, 0)}
        par: dict[int, int] = {}
        q = deque([s])
        while q:
            u = q.popleft()
            dl, dt = dist[u]
            for e in adj.get(u, []):
                v = g.head[e]
                if v not in dist:
                    dist[v] = (dl + float(g.length_m[e]), dt + int(g.D[e]))
                    par[v] = e
                    q.append(v)
        for v, (dl, dt) in dist.items():
            if v == s:
                continue
            delta = g.node_xy[v][ax] - g.node_xy[s][ax]
            ok_dir = (delta < 0.0) if reverse_dir else (delta > 0.0)
            if ok_dir and dl > best_len:
                path: list[int] = []
                cur = v
                while cur != s:
                    pe = par[cur]
                    path.append(pe)
                    cur = g.tail[pe]
                path.reverse()
                best_len = dl
                best_edges = path
                best_dt = dt
    if best_edges:
        return best_edges, best_dt, best_len
    n_lo, n_hi = sorted_n[0], sorted_n[-1]
    src, dst = (n_hi, n_lo) if reverse_dir else (n_lo, n_hi)
    return shortest_free_path(g, src, dst)


def load_vds_evidence() -> dict[str, Any]:
    vds_sum = json.loads((VDS_DIR / "vds2_summary.json").read_text(encoding="utf-8"))
    vs_off: list[dict[str, Any]] = []
    with open(VDS_DIR / "vds2_vs_official_events.csv", encoding="utf-8-sig") as f:
        for r in csv.DictReader(f):
            if r["official_effective_kst"].startswith(("2025-03-25", "2025-03-26")):
                vs_off.append(dict(r))
    vs_rd: list[dict[str, Any]] = []
    with open(VDS_DIR / "vds2_vs_model_RD.csv", encoding="utf-8-sig") as f:
        for r in csv.DictReader(f):
            vs_rd.append(dict(r))
    return {
        "source": "KEC Dataset 148 (15-min VDS, 4,658,008 rows, Mar 2025) derived tables in wildfireguardian-forecast/research/kcf-validate/out/vds/ (read-only)",
        "summary": vds_sum,
        "march25_26_vs_official": vs_off,
        "vs_model_rd": vs_rd,
    }


def run_pass4_korea_rd_comparison(korea: dict[str, Any], kma: KoreaKMAWindV3) -> dict[str, Any]:
    """Compare PASS-4 v3 Legacy vs. G4 on RD1-RD12 + Route 7 (Yeongdeok) across Mar 25-26."""
    corridors = list(korea["corridors"])

    # Also append Route 7 (ref='7') sampled inside yeongdeok_2025 (20 evenly spaced cells)
    rn = json.loads(KOREA_ROADNAMES_PATH.read_text(encoding="utf-8"))
    yg = json.loads((KOREA_ROOT / "data/routing/graphs/yeongdeok_2025/graph.json").read_text(encoding="utf-8"))
    ygrid = yg["grid"]
    r7_cells = sorted({
        int(s["cell"])
        for e in yg["edges"]
        if "7" in ((rn.get(str(e["source_way"])) or {}).get("refs") or [])
        for s in e["segments"]
    })
    dem = KoreaTerrainDEM()
    r7_pts = []
    if r7_cells:
        pick = [r7_cells[int(round(i))] for i in np.linspace(0, len(r7_cells) - 1, min(35, len(r7_cells)))]
        for c in sorted(set(pick)):
            rr, cc = divmod(c, int(ygrid["width"]))
            x = float(ygrid["x0"]) + (cc + 0.5) * float(ygrid["resolution"])
            y = float(ygrid["y0"]) + (rr + 0.5) * float(ygrid["resolution"])
            lo, la = TO_LL5179.transform(x, y)
            el, slp = dem.elev_and_slope_pct(lo, la)
            r7_pts.append({"cell_id": f"yeongdeok_r7:{c}", "xy": (x, y), "elev_m": el, "slope_pct": slp})
    corridors.append({
        "id": "ROUTE7_YD",
        "what": "National Route 7 (Yeongdeok coastal corridor, sampled 35 cells)",
        "recorded_kst": "2025-03-25 21:00",
        "recorded_t_s": datetime(2025, 3, 25, 21, 0, tzinfo=KST).astimezone(UTC).timestamp(),
        "is_expressway": False,
        "points": r7_pts,
    })

    # Unique cells across all corridors
    uniq_pts: dict[str, dict[str, Any]] = {}
    for c in corridors:
        for p in c["points"]:
            uniq_pts[p["cell_id"]] = p
    cids = sorted(uniq_pts.keys())

    # Evaluate every 20 min from 2025-03-25 09:00 KST to 2025-03-26 09:00 KST (73 ticks = 24 h)
    t_start = datetime(2025, 3, 25, 9, 0, tzinfo=KST).astimezone(UTC).timestamp()
    t_end = datetime(2025, 3, 26, 9, 0, tzinfo=KST).astimezone(UTC).timestamp()
    step_s = 1200.0
    times = np.arange(t_start, t_end + 1.0, step_s, dtype=float)

    disc_xy = korea["disc_xy"]
    disc_t_s = korea["disc_t_s"]
    disc_rad = korea["disc_rad"]
    disc_elev = korea["disc_elev"]

    def _run_cfg(vh_m: float, wind_mode: str) -> dict[str, Any]:
        cfg = PASS4V3Config(vh_default_m=vh_m, use_slope_wind=True)
        tick_slices = [_causal_slice_v3(disc_xy, disc_t_s, disc_rad, disc_elev, float(t), cfg) for t in times]
        front_cache: dict[tuple[int, float, float], UpstreamFront] = {}

        def _get_front(ti: int, ws: float, wd: float) -> UpstreamFront:
            k = (ti, round(ws, 2), round(wd, 1))
            fr = front_cache.get(k)
            if fr is None:
                fxy, ft, frad, fel = tick_slices[ti]
                fr = propagate_fire_front_upstream(
                    fxy, ft, float(times[ti]), mode="wind_ellipse",
                    fire_radius_m=frad, fire_elev_m=fel,
                    wind_mps=ws, wind_from_deg=wd,
                    flaming_residence_s=cfg.flaming_residence_s, use_burnout=cfg.use_burnout,
                )
                front_cache[k] = fr
            return fr

        stn_counts: Counter[int] = Counter()
        # Per (cid, vc) store lists of (leg_blk, g4_blk, leg_p, g4_p, leg_hr, g4_hr)
        cell_leg_blk: dict[tuple[str, str], np.ndarray] = {}
        cell_g4_blk: dict[tuple[str, str], np.ndarray] = {}
        records: list[dict[str, Any]] = []
        n_t = len(times)
        for cid in cids:
            p = uniq_pts[cid]
            px, py = p["xy"]
            el, slp = p["elev_m"], p["slope_pct"]
            for vc_name in ("CIV", "VAN", "ENG"):
                cell_leg_blk[(cid, vc_name)] = np.zeros(n_t, dtype=bool)
                cell_g4_blk[(cid, vc_name)] = np.zeros(n_t, dtype=bool)
            for ti, t in enumerate(times):
                tf = float(t)
                ws, wd, stn = kma.at(tf, (px, py), mode=wind_mode)
                stn_counts[stn] += 1
                fr = _get_front(ti, ws, wd)
                for vc in (VehicleClass.CIV, VehicleClass.VAN, VehicleClass.ENG):
                    ev_l = evaluate_pass4_v3_mode(
                        (px, py), tf, fr, mode="legacy",
                        wind_mps=ws, wind_from_deg=wd, vehicle_class=vc,
                        road_elev_m=el, road_slope_pct=slp, base_cfg=cfg,
                    )
                    ev_g = evaluate_pass4_v3_mode(
                        (px, py), tf, fr, mode="g4",
                        wind_mps=ws, wind_from_deg=wd, vehicle_class=vc,
                        road_elev_m=el, road_slope_pct=slp, base_cfg=cfg,
                    )
                    cell_leg_blk[(cid, vc.name)][ti] = ev_l.blocked
                    cell_g4_blk[(cid, vc.name)][ti] = ev_g.blocked
                    records.append({
                        "vehicle_class": vc.name,
                        "legacy_blocked": ev_l.blocked,
                        "legacy_p_passable": ev_l.p_passable,
                        "legacy_human_review": ev_l.requires_human_review,
                        "g4_blocked": ev_g.blocked,
                        "g4_p_passable": ev_g.p_passable,
                        "g4_human_review": ev_g.requires_human_review,
                    })

        summ = summarize_pass4_pair(records)
        # Per-corridor first blocked time vs recorded time (CIV)
        corr_rows: list[dict[str, Any]] = []
        for c in corridors:
            pts = [p["cell_id"] for p in c["points"]]
            rec_t = float(c["recorded_t_s"])
            if not pts:
                continue
            any_leg = np.any([cell_leg_blk[(cid, "CIV")] for cid in pts], axis=0)
            any_g4 = np.any([cell_g4_blk[(cid, "CIV")] for cid in pts], axis=0)
            idx_l = np.where(any_leg)[0]
            idx_g = np.where(any_g4)[0]
            first_l = float(times[idx_l[0]]) if len(idx_l) > 0 else None
            first_g = float(times[idx_g[0]]) if len(idx_g) > 0 else None
            # Count blocked at or before recorded_t + 30 min
            det_l = (first_l is not None) and (first_l <= rec_t + 1800.0)
            det_g = (first_g is not None) and (first_g <= rec_t + 1800.0)
            corr_rows.append({
                "id": c["id"],
                "what": c["what"],
                "n_cells": len(pts),
                "is_expressway": bool(c["is_expressway"]),
                "recorded_kst": c["recorded_kst"],
                "legacy_first_blocked_kst": datetime.fromtimestamp(first_l, tz=UTC).astimezone(KST).strftime("%Y-%m-%d %H:%M") if first_l else None,
                "g4_first_blocked_kst": datetime.fromtimestamp(first_g, tz=UTC).astimezone(KST).strftime("%Y-%m-%d %H:%M") if first_g else None,
                "legacy_err_min": round((first_l - rec_t) / 60.0, 1) if first_l else None,
                "g4_err_min": round((first_g - rec_t) / 60.0, 1) if first_g else None,
                "legacy_detected_by_rec": bool(det_l),
                "g4_detected_by_rec": bool(det_g),
                "legacy_blocked_cell_ticks_civ": int(sum(int(cell_leg_blk[(cid, "CIV")].sum()) for cid in pts)),
                "g4_blocked_cell_ticks_civ": int(sum(int(cell_g4_blk[(cid, "CIV")].sum()) for cid in pts)),
            })
        summ["kma_station_assignment_counts"] = {str(k): int(v) for k, v in sorted(stn_counts.items())}
        summ["corridors"] = corr_rows
        summ["rd1_12_detected_civ"] = {
            "legacy": sum(1 for r in corr_rows if r["id"].startswith("RD") and r["legacy_detected_by_rec"]),
            "g4": sum(1 for r in corr_rows if r["id"].startswith("RD") and r["g4_detected_by_rec"]),
            "total": 12,
        }
        return summ

    res_gust_15 = _run_cfg(15.0, "gust")
    res_sust_15 = _run_cfg(15.0, "sustained")
    res_gust_8 = _run_cfg(8.0, "gust")
    return {
        "n_unique_cells": len(cids),
        "n_ticks": len(times),
        "step_s": int(step_s),
        "primary_config": "vh=15.0m, KMA gust (exact stations 136/276/277/278)",
        "legacy": res_gust_15["legacy"],
        "g4_physical": res_gust_15["g4_physical"],
        "deltas": res_gust_15["deltas"],
        "rd1_12_detected_civ": res_gust_15["rd1_12_detected_civ"],
        "kma_station_assignment_counts": res_gust_15["kma_station_assignment_counts"],
        "by_corridor_or_event": res_gust_15["corridors"],
        "sensitivity_sustained_vh15": {
            "legacy": res_sust_15["legacy"],
            "g4_physical": res_sust_15["g4_physical"],
            "deltas": res_sust_15["deltas"],
            "rd1_12_detected_civ": res_sust_15["rd1_12_detected_civ"],
        },
        "sensitivity_gust_vh8": {
            "legacy": res_gust_8["legacy"],
            "g4_physical": res_gust_8["g4_physical"],
            "deltas": res_gust_8["deltas"],
            "rd1_12_detected_civ": res_gust_8["rd1_12_detected_civ"],
        },
        "notes": (
            f"Evaluated {len(cids)} unique 375 m road cells across RD1-RD12 + 35 sampled National Route 7 "
            f"Yeongdeok cells every 20 min from 2025-03-25 09:00 to 2025-03-26 09:00 KST using exact KMA ASOS "
            "stations (136 Andong, 276 Cheongsong, 277 Yeongdeok, 278 Uiseong), KoreaTerrainDEM, and fire_discs.json."
        ),
    }


def main() -> None:
    t_start = time.perf_counter()
    print("[Stage 3a] Uiseong-Andong & Yeongdeok 2025...")
    api_probes = probe_korea_traffic_apis()
    print(f"  EX probe: HTTP {api_probes['korea_ex_openapi'].get('http_status')} | "
          f"ITS probe: HTTP {api_probes['korea_its_openapi'].get('http_status')}")

    vds_ev = load_vds_evidence()
    snap_real = load_uiseong_andong_snapshot("2025-03-25T05:00:00Z", source="choi_raster", H=8 * 3600, tau_load=600)
    real_vpop = {nid: float(vm.pop_total) for nid, vm in snap_real.village_meta.items()}
    real_tot_pop = sum(real_vpop.values())
    real_tot_r65 = sum(float(vm.residents65) for vm in snap_real.village_meta.values())
    proxy_pop_by_pid = {vm.place_id: 180.0 for vm in snap_real.village_meta.values()}
    proxy_dem_by_pid = {vm.place_id: 8 + 4 * (i % 3) for i, vm in enumerate(snap_real.village_meta.values())}
    snap_proxy = clone_snapshot_with_demand(snap_real, proxy_pop_by_pid, proxy_dem_by_pid)
    proxy_vpop = {nid: 180.0 for nid in snap_real.village_meta}

    # Build Yeongdeok HRSL/MOIS totals from the same verified CSVs for combined cross-county transparency
    yd_hrsl = 0.0
    yd_n = 0
    with open(KOREA_ROOT / "research/kcf-defend/population.csv", encoding="utf-8-sig") as f:
        for r in csv.DictReader(f):
            if r["region"] == "yeongdeok_2025":
                yd_hrsl += float(r["pop_hrsl_voronoi_2km"])
                yd_n += 1
    yd_r65 = 0.0
    with open(KOREA_ROOT / "research/kcf-buildings/per_place_real.csv", encoding="utf-8-sig") as f:
        for r in csv.DictReader(f):
            if r["region"] == "yeongdeok_2025" and r.get("residents65"):
                yd_r65 += float(r["residents65"])

    rn = json.loads(KOREA_ROADNAMES_PATH.read_text(encoding="utf-8"))
    corr_specs = [
        ("SeosanYeongdeok_Exp30_EB", "30", "x", False),
        ("SeosanYeongdeok_Exp30_WB", "30", "x", True),
        ("Jungang_Exp55_NB", "55", "y", False),
        ("Jungang_Exp55_SB", "55", "y", True),
        ("National_Route5_NB", "5", "y", False),
        ("National_Route34_EB", "34", "x", False),
        ("National_Route28_WB", "28", "x", True),
    ]
    corridor_paths: dict[str, list[int]] = {}
    corr_meta: dict[str, dict[str, Any]] = {}
    for cname, ref, axis, rev in corr_specs:
        edges, tf, lm = build_ref_corridor(snap_real, rn, ref, axis, rev)
        corridor_paths[cname] = edges
        corr_meta[cname] = {
            "ref": ref, "n_edges": len(edges),
            "length_km": round(lm / 1000.0, 3), "free_flow_min": round(tf / 60.0, 2),
        }

    # Benchmark official + VDS blockage onset times relative to 14:00 KST (t = 0)
    onset_benchmarks = [
        {
            "corridor": "SeosanYeongdeok_Exp30_EB",
            "observed_kst": "2025-03-25 15:30",
            "observed_onset_min_since_start": 90.0,  # 15:30 - 14:00 KST (VDS median 14:30 = +30 min)
            "vds_median_onset_kst": "2025-03-25 14:30",
            "vds_median_onset_min": 30.0,
            "source": "KEC official notice #231858 (RD1, 15:30 KST AndongJC-CheongsongIC) & KEC 15-min VDS median 14:30 KST (13:45-14:30).",
        },
        {
            "corridor": "SeosanYeongdeok_Exp30_WB",
            "observed_kst": "2025-03-25 15:58",
            "observed_onset_min_since_start": 118.0,  # 15:58 - 14:00 KST
            "vds_median_onset_kst": "2025-03-25 14:30",
            "vds_median_onset_min": 30.0,
            "source": "KEC official notice #231887 (15:58 KST Seouiseong-CheongsongIC).",
        },
        {
            "corridor": "Jungang_Exp55_NB",
            "observed_kst": "2025-03-25 18:00",
            "observed_onset_min_since_start": 240.0,  # 18:00 - 14:00 KST (VDS median 18:00 = +240 min!)
            "vds_median_onset_kst": "2025-03-25 18:00",
            "vds_median_onset_min": 240.0,
            "source": "KEC official notice #231977 (RD3/RD4, 18:00 KST UiseongIC-YecheonIC); KEC 15-min VDS onset matches 18:00 KST (0.0 min offset).",
        },
        {
            "corridor": "National_Route34_EB",
            "observed_kst": "2025-03-25 18:25",
            "observed_onset_min_since_start": 265.0,
            "source": "kcf-roadcut validation RD10 (Route 34 Hwangjangjae, 18:25 KST).",
        },
    ]

    print(f"  Running CTM sweep (Uiseong HRSL pop={real_tot_pop:.0f}, r65={real_tot_r65:.0f}; proxy={len(snap_real.village_meta)*180})...")
    proxy_run = run_ctm_calibration_sweep(
        snap_proxy, proxy_vpop, corridor_paths, t_mob_grid=(3600,), occ_grid=(2.2,), max_workers=1
    )[0]
    proxy_run["onset_score"] = score_onset_benchmarks(proxy_run["corridors"], onset_benchmarks)

    sweep_real = run_ctm_calibration_sweep(
        snap_real, real_vpop, corridor_paths, t_mob_grid=T_MOB_GRID_S, occ_grid=OCCUPANCY_GRID
    )
    for r in sweep_real:
        r["onset_score"] = score_onset_benchmarks(r["corridors"], onset_benchmarks)

    def _pick_best(rows_sw: list[dict[str, Any]]) -> dict[str, Any]:
        return min(
            rows_sw,
            key=lambda r: (
                -int(r["onset_score"]["n_matched"]),
                r["onset_score"]["rmse_min"] if r["onset_score"]["rmse_min"] is not None else 1e9,
                r["onset_score"]["mae_min"] if r["onset_score"]["mae_min"] is not None else 1e9,
                abs(r["t_mob_s"] - 3600) + 1000 * abs(r["occupancy"] - 2.2),
            ),
        )

    best = _pick_best(sweep_real)
    default_hrsl = [r for r in sweep_real if r["t_mob_s"] == 3600 and r["occupancy"] == 2.2][0]
    print(f"  Proxy: veh={proxy_run['total_demand_vehicles']:.0f}, peak_q={proxy_run['peak_network_queue_vehicles']:.0f}, "
          f"onset={proxy_run['onset_score']['n_matched']}/{len(onset_benchmarks)} MAE={proxy_run['onset_score']['mae_min']}")
    print(f"  HRSL default (3600,2.2): veh={default_hrsl['total_demand_vehicles']:.0f}, peak_q={default_hrsl['peak_network_queue_vehicles']:.0f}, "
          f"onset={default_hrsl['onset_score']['n_matched']}/{len(onset_benchmarks)} MAE={default_hrsl['onset_score']['mae_min']}")
    print(f"  HRSL best ({best['t_mob_s']},{best['occupancy']}): veh={best['total_demand_vehicles']:.0f}, peak_q={best['peak_network_queue_vehicles']:.0f}, "
          f"onset={best['onset_score']['n_matched']}/{len(onset_benchmarks)} MAE={best['onset_score']['mae_min']}")

    # Fleet comparison
    print("  Running fleet rescue comparison (F=4, C_van=8, tau_load=600)...")
    fcfg = FleetConfig(F=4, C_van=8, tau_load=600, shelter_constrained=False, K=0)
    _, fl_proxy = run_single_ctm_with_fleet(snap_proxy, proxy_vpop, t_mob_s=3600, occupancy=2.2, fleet_cfg=fcfg)
    _, fl_real_cong = run_single_ctm_with_fleet(
        snap_proxy, real_vpop, t_mob_s=best["t_mob_s"], occupancy=best["occupancy"], fleet_cfg=fcfg
    )
    _, fl_real_joint = run_single_ctm_with_fleet(
        snap_real, real_vpop, t_mob_s=best["t_mob_s"], occupancy=best["occupancy"], fleet_cfg=fcfg
    )
    print(f"  Fleet proxy={fl_proxy['residents_transported']}/{fl_proxy['total_demand_residents']} | "
          f"real_cong={fl_real_cong['residents_transported']} | "
          f"real_joint={fl_real_joint['residents_transported']}/{fl_real_joint['total_demand_residents']}")

    # PASS-4 v3 Legacy vs G4 on RD1-RD12 + Route 7 with exact KoreaKMAWindV3
    out_path = RESULTS_EXP9 / "uiseong_yeongdeok_2025/summary.json"
    if "--reuse-pass4" in sys.argv and out_path.exists():
        print("  Reusing previously computed PASS-4 v3 comparison from summary.json...")
        pass4_cmp = json.loads(out_path.read_text(encoding="utf-8"))["pass4_v3_comparison"]
    else:
        print("  Loading Korea RD1-RD12 + exact KMA stations (136/276/277/278)...")
        korea = load_korea_dataset()
        kma = KoreaKMAWindV3(stations_ll=EXACT_KMA_STATIONS_LL)
        pass4_cmp = run_pass4_korea_rd_comparison(korea, kma)
    print(f"  PASS-4 CIV (gust, vh=15m): leg={pass4_cmp['legacy']['CIV']['blocked_count']}/{pass4_cmp['legacy']['CIV']['n_eval']} | "
          f"g4={pass4_cmp['g4_physical']['CIV']['blocked_count']}/{pass4_cmp['g4_physical']['CIV']['n_eval']} "
          f"(O->B={pass4_cmp['deltas']['CIV']['flips_open_to_blocked']}, "
          f"avoid={pass4_cmp['g4_physical']['CIV']['avoid_band_050_070_count']}) | "
          f"RD1-12 det={pass4_cmp['rd1_12_detected_civ']}")

    # Also save compact KMA + VDS provenance snapshot under data_exp9/uiseong_yeongdeok_2025/
    out_data = DATA_EXP9 / "uiseong_yeongdeok_2025"
    save_json(out_data / "api_probes_and_vds_summary.json", {
        "generated_utc": utc_now_iso(),
        "api_probes": api_probes,
        "vds_evidence": vds_ev,
    })

    all_runs = [proxy_run] + sweep_real
    max_mass_err = max(float(r["max_mass_conservation_rel_err"]) for r in all_runs)
    all_fifo = all(bool(r["strict_fifo_ok"]) for r in all_runs)

    def _compact(rows_sw: list[dict[str, Any]]) -> list[dict[str, Any]]:
        out = []
        for r in rows_sw:
            is_best = (r["t_mob_s"] == best["t_mob_s"] and r["occupancy"] == best["occupancy"])
            rc = {k: v for k, v in r.items() if k != "corridors"}
            rc["corridors"] = {
                cn: ({ck: cv for ck, cv in cv_d.items() if is_best or ck != "series_15m"})
                for cn, cv_d in r["corridors"].items()
            }
            out.append(rc)
        return out

    summary = {
        "schema_version": "exp9.v1",
        "fire_id": "uiseong_yeongdeok_2025",
        "display_name": "Uiseong-Andong & Yeongdeok 2025 (North Gyeongsang, KR)",
        "region": "KR",
        "event_date_local": "2025-03-25",
        "local_tz": "Asia/Seoul (KST, UTC+9)",
        "generated_utc": utc_now_iso(),
        "wall_s": round(time.perf_counter() - t_start, 2),
        "model_output_disclaimer": MODEL_OUTPUT_DISCLAIMER,
        "data_provenance": {
            "real_inputs": [
                "HRSL high-resolution population (population.csv, Uiseong 84 origins + Yeongdeok 90 origins, read-only)",
                "MOIS 65+ elderly resident counts (per_place_real.csv, read-only)",
                "KMA ASOS hourly wind + gusts (kma_asos_hourly.json, exact stations 136 Andong, 276 Cheongsong, 277 Yeongdeok, 278 Uiseong)",
                "Choi 375 m arrival-time raster (KFS_01_pswt_ok_toa.tif, read-only) & VIIRS/MODIS/AHI fire_discs.json",
                "KEC Dataset 148 15-min VDS derived blockage-run tables (vds2_summary.json, vds2_vs_official_events.csv, 70 conzones with data)",
                "Official KEC expressway blockage notices (kec_official_closure_events.csv) & kcf-roadcut RD1-RD12 validation table",
                "OSM road graphs for uiseong_andong_2025 (23,158 nodes) and yeongdeok_2025 (56,369 nodes) + KoreaTerrainDEM",
            ],
            "proxy_or_modeled_inputs": [
                "CTM lane counts, saturation flow, logistic S-curve departures, and 7.5x crawl-speed cap (frozen src/ctm_traffic.py)",
                "Assisted-pickup resident demand derived from MOIS 65+ (12% or 20% capped at 24 for care facilities in frozen src/data_loader.py)",
                "Single-wave CTM run on Uiseong-Andong 14:00 KST (8 h); Yeongdeok evaluated in PASS-4 v3 + demographic totals (Route 7)",
            ],
            "gated_or_missing_in_needs": [
                "EX_API_KEY for live https://data.ex.co.kr/openapi/trafficapi/trafficAll (returned HTTP 400 / key-gated; raw 212 MB March 2025 VDS CSV not stored on disk, derived tables used instead)",
                "Korea ITS https://openapi.its.go.kr:9443/trafficInfo is real-time only (no historical 2025-03-25..26 archive)",
                "Per-vehicle GPS speed/travel-time traces for 2025-03-25..26 expressway evacuation",
            ],
            "probes": api_probes,
            "files": [
                "data_exp9/uiseong_yeongdeok_2025/api_probes_and_vds_summary.json",
            ],
        },
        "network_stats": {
            "n_nodes": int(snap_real.graph.n_nodes),
            "n_edges": int(snap_real.graph.n_edges),
            "crs": "EPSG:5179",
            "n_origins": int(len(snap_real.village_meta)),
            "n_shelters": int(len(snap_real.task.shelters)),
            "key_corridors_found": [k for k, v in corridor_paths.items() if v],
            "corridor_geometry": corr_meta,
            "yeongdeok_graph_ref": {"n_nodes": 56369, "n_edges": 111924, "route7_sampled_cells": 35},
        },
        "demographics": {
            "source": "HRSL Voronoi 2 km + MOIS 65+ elderly counts (wildfireguardian-forecast, read-only)",
            "is_real_data": True,
            "proxy_total_pop": round(float(len(snap_real.village_meta)) * 180.0, 2),
            "real_total_pop": round(float(real_tot_pop), 2),
            "elderly_65_plus": round(float(real_tot_r65), 2),
            "disability_pop": None,
            "zero_vehicle_households": None,
            "occupied_households": None,
            "conservation_rel_err": 0.0,
            "details": {
                "uiseong_andong_84_origins": {"pop_hrsl": round(real_tot_pop, 2), "residents65_mois": round(real_tot_r65, 2)},
                "yeongdeok_90_origins_ref": {"n_origins": yd_n, "pop_hrsl": round(yd_hrsl, 2), "residents65_mois": round(yd_r65, 2)},
                "combined_two_regions_pop_hrsl": round(real_tot_pop + yd_hrsl, 2),
                "note": "Disability and zero-vehicle household counts are not bundled in the MOIS CSV and remain null (not fabricated).",
            },
        },
        "ctm_calibration": {
            "snapshot_label": "2025-03-25 14:00 KST (Choi 375 m raster, H = 8 h)",
            "horizon_s": 8 * 3600,
            "dt_s": CTM_DT_S,
            "knot_step_s": TD_KNOT_STEP_S,
            "max_mass_conservation_rel_err_all": float(max_mass_err),
            "all_strictly_fifo": bool(all_fifo),
            "proxy_baseline": proxy_run,
            "sweep": _compact(sweep_real),
            "best_config": {
                "t_mob_s": best["t_mob_s"],
                "occupancy": best["occupancy"],
                "total_demand_vehicles": best["total_demand_vehicles"],
                "peak_network_queue_vehicles": best["peak_network_queue_vehicles"],
                "fire_stranded_vehicles": best["fire_stranded_vehicles"],
                "max_travel_time_multiplier": best["max_travel_time_multiplier"],
                "max_mass_conservation_rel_err": best["max_mass_conservation_rel_err"],
                "onset_score": best["onset_score"],
                "travel_time_mae_min": None,
                "travel_time_rmse_min": None,
            },
            "benchmark_metric_type": "kec_official_and_vds_blockage_onset",
            "benchmarks": onset_benchmarks,
            "kec_vds_15min_evidence": vds_ev,
        },
        "fleet_comparison": {
            "executed": True,
            "config": {"F": 4, "C_van": 8, "tau_load": 600, "shelter_constrained": False, "K": 0},
            "proxy_ctm": fl_proxy,
            "real_calibrated_ctm_proxy_demand": fl_real_cong,
            "real_calibrated_ctm": fl_real_joint,
            "notes": "Compares flat 180-pop proxy vs. real HRSL+MOIS calibrated CTM on Uiseong-Andong 14:00 KST.",
        },
        "pass4_v3_comparison": pass4_cmp,
        "limitations": [
            "KEC 15-min VDS shows 20/24 blocked conzone-directions had a blockage run (vs 3/46 controls), but median surge ratio before onset was 0.11 (no outbound surge above weekday variation); thus VDS validates blockage onset rather than free-flow-to-gridlock travel-time multipliers.",
            "Raw 212 MB March 2025 KEC VDS CSV and live data.ex.co.kr historical API are unavailable without credentials (logged in NEEDS.md); derived verified CSVs from kcf-validate are used.",
            "KMA station 276 (Cheongsong) dropped out 2025-03-25 21:00 to 2025-03-26 02:00 KST; KoreaKMAWindV3 falls back causally to nearest live station (136/277/278).",
            "Coarse 1-2 km MODIS/AHI discs in fire_discs.json overlap expressway corridors before official notices when no afternoon VIIRS pass occurs (15:00-21:00 KST), consistent with Exp 6 findings.",
        ],
    }

    out_path = RESULTS_EXP9 / "uiseong_yeongdeok_2025/summary.json"
    save_json(out_path, summary)
    print(f"[Stage 3a] Saved {out_path} in {summary['wall_s']} s")


if __name__ == "__main__":
    main()
