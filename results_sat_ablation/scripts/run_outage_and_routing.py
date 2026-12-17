#!/usr/bin/env python3
"""Outage-resilience (L3 SAR vs HazardMemoryV2) & simulated closed-loop routing check.

Part A: 30 / 60 / 120 min Mode 1 (total drop) & Mode 2 (frozen buffer) optical/IR
        blackout stress tests on Camp Fire 2018 (t_out = 2018-11-09 06:30 PST,
        15 min after causal S1A des 115 pass), Uiseong-Andong 2025 (t_out =
        2025-03-25 19:00 KST, 0 mid-fire S1 passes), and Eaton 2025 supplemental
        (t_out = 2025-01-08 18:00 PST, 10 min after causal S1A asc 64 pass).
        Compares L3 OFF vs L3 ON using `HazardMemoryV2` (monotone lattice projection).

Part B: Simulated end-to-end closed-loop routing (`CausalClosedLoopControllerV2`)
        on `camp_0830`, `uiseong_1400`, and `lahaina_1500` (n_cal=20, n_oos=10 ->
        30 simulated OOS worlds per config), parameterized directly by each
        config's empirical `(recall, median_positive_lag_s)` from the 2^4 worker JSONs.

All metrics are strictly model output in retrospective replay or simulated scenarios.
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

os.environ["OMP_NUM_THREADS"] = "1"
os.environ["OPENBLAS_NUM_THREADS"] = "1"
os.environ["MKL_NUM_THREADS"] = "1"

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from scripts.run_exp6_pass4_v2 import (  # noqa: E402
    KST,
    PST,
    TO_5179,
    TO_LL5179,
    TO_UTM10,
    UTC,
    load_camp_dataset,
    load_korea_dataset,
)
from scripts.run_exp6_pass4_v3 import (  # noqa: E402
    EXACT_KMA_STATIONS_LL,
    TO_LL10,
    CampCopernicusDEM,
    KoreaKMAWindV3,
)
from src.pass4_memory_v2 import HazardMemoryV2  # noqa: E402
from src.pass4_v3 import (  # noqa: E402
    PASS4V3Config,
    PassabilityStatus,
    UpstreamFront,
    VehicleClass,
    evaluate_pass4_v3_point,
)
from src.satellite_uncertainty import GEO_R_PIX_M  # noqa: E402

from sat_layers import (  # noqa: E402
    CACHE_ROOT,
    KEEP_STD,
    L3Sentinel1Layer,
    apply_sar_burn_confirmation,
    causal_slice_fast,
    load_fire_wind_era5,
    mask_to_code,
    mask_to_flags,
    mask_to_name,
    propagate_fire_front_scaled,
)
from run_ablation_worker import (  # noqa: E402
    CAMP_EPOCH_UTC,
    CAMP_FDCC_CSV,
    CAMP_VIIRS_CSV,
    EATON_DEM_PATH,
    EATON_EVENTS_CSV,
    EATON_VIIRS_CSV,
    TO_UTM11,
    _load_viirs_csv,
    _parse_iso_utc,
    _read_s1_mid_utc,
)

ORDERED_VCS = (VehicleClass.CIV, VehicleClass.VAN, VehicleClass.ENG)


def _run_blackout_case(
    sites: list[tuple[str, tuple[float, float], tuple[float, float], float | None, float]],
    times_rel: np.ndarray,
    epoch_utc: float,
    t_out_rel: float,
    dur_min: int,
    mode_num: int,
    fire_xy: np.ndarray,
    fire_t_rel: np.ndarray,
    fire_rad: np.ndarray,
    fire_elev: np.ndarray,
    wind_fn,
    l3: L3Sentinel1Layer | None,
) -> dict[str, Any]:
    cfg = PASS4V3Config()
    mem = HazardMemoryV2(cfg)
    t_end_out = t_out_rel + dur_min * 60.0
    prev_blk: dict[tuple[str, str], bool] = {}

    prev_blk_ticks = 0
    silent_open = 0
    mono_viol = 0
    unobs_ticks = 0
    persist_ticks = 0
    sar_conf_ticks = 0
    sar_conf_sites: set[str] = set()
    stale_ticks = 0
    stale_review = 0
    civ_blocked_outage = 0
    civ_total_outage = 0

    for t in times_rel:
        tf = float(t)
        t_utc = epoch_utc + tf
        in_out = t_out_rel <= tf < t_end_out
        if in_out and mode_num == 1:
            alive = False
            last_upd = t_out_rel - 600.0
            fxy = np.zeros((0, 2), dtype=float)
            ft = np.zeros((0,), dtype=float)
            frad = np.zeros((0,), dtype=float)
            fel = np.zeros((0,), dtype=float)
        elif in_out and mode_num == 2:
            alive = True
            last_upd = t_out_rel - 600.0
            m = fire_t_rel <= last_upd
            fxy, ft, frad, fel = fire_xy[m], fire_t_rel[m], fire_rad[m], fire_elev[m]
        else:
            alive = True
            last_upd = tf
            fxy, ft, frad, fel = causal_slice_fast(fire_xy, fire_t_rel, fire_rad, fire_elev, tf, 14400.0)

        fcache: dict[tuple[float, float], UpstreamFront] = {}
        for sid, xy, (lon, lat), el, slp in sites:
            ws, wd = wind_fn(tf, xy, lon, lat)
            fk = (round(ws, 1), round(wd, 1))
            fr = fcache.get(fk)
            if fr is None:
                fr = propagate_fire_front_scaled(
                    fxy, ft, tf, fire_radius_m=frad, fire_elev_m=fel,
                    wind_mps=ws, wind_from_deg=wd, m_ros=1.0, flaming_residence_s=3600.0,
                )
                fcache[fk] = fr

            sar_b = False
            if l3 is not None:
                _nf, sar_b, _bf = l3.query(lon, lat, t_utc)

            raw_by_cls = {}
            for vc in ORDERED_VCS:
                raw = evaluate_pass4_v3_point(
                    xy, tf, fr, wind_mps=ws, wind_from_deg=wd, vehicle_class=vc,
                    road_elev_m=el, road_slope_pct=slp,
                    telemetry_last_update_s=last_upd, telemetry_alive=alive, cfg=cfg,
                )
                if sar_b:
                    raw = apply_sar_burn_confirmation(raw, True, vc)
                raw_by_cls[vc] = raw

            eff_last_upd = tf if sar_b else last_upd
            proj = mem.update_all_classes(sid, tf, raw_by_cls, telemetry_last_update_s=eff_last_upd)
            ec, ev, ee = proj[VehicleClass.CIV], proj[VehicleClass.VAN], proj[VehicleClass.ENG]
            if ec.p_passable > ev.p_passable + 1e-12 or ev.p_passable > ee.p_passable + 1e-12:
                mono_viol += 1

            if in_out:
                civ_total_outage += 1
                if ec.blocked:
                    civ_blocked_outage += 1
                if ec.status == PassabilityStatus.UNKNOWN_UNOBSERVED:
                    unobs_ticks += 1
                elif ec.status == PassabilityStatus.PERSISTENT_HAZARD:
                    persist_ticks += 1
                elif sar_b and ec.status == PassabilityStatus.POST_FRONT_DEBRIS and ec.telemetry_observed:
                    sar_conf_ticks += 1
                    sar_conf_sites.add(sid)
                for vc in ORDERED_VCS:
                    eo = proj[vc]
                    key = (sid, vc.name)
                    if prev_blk.get(key, False):
                        prev_blk_ticks += 1
                        if eo.status == PassabilityStatus.OPEN:
                            silent_open += 1
                        if (tf - last_upd) > cfg.telemetry_timeout_s:
                            stale_ticks += 1
                            if eo.requires_human_review or (sar_b and eo.telemetry_observed):
                                stale_review += 1
            else:
                for vc in ORDERED_VCS:
                    prev_blk[(sid, vc.name)] = bool(proj[vc].blocked)

    return {
        "civ_outage_site_ticks": civ_total_outage,
        "civ_blocked_outage_ticks": civ_blocked_outage,
        "prev_blocked_outage_ticks_3cls": prev_blk_ticks,
        "silent_false_open": silent_open,
        "mono_violations": mono_viol,
        "civ_unknown_unobserved_ticks": unobs_ticks,
        "civ_persistent_hazard_ticks": persist_ticks,
        "civ_sar_confirmed_ticks": sar_conf_ticks,
        "sar_confirmed_unique_sites": len(sar_conf_sites),
        "stale_ticks_3cls": stale_ticks,
        "stale_review_or_sar_3cls": stale_review,
        "projection_events": mem.projection_events,
    }


def run_outage_suite() -> dict[str, Any]:
    out: dict[str, Any] = {"scenarios": {}}

    # 1. Camp Fire 2018 (t_out = 2018-11-09 06:30 PST = 1830 min since 11-08 00:00 PST; S1A pass at 06:15:13 PST)
    camp = load_camp_dataset()
    dem = CampCopernicusDEM()
    wind_c = camp["wind"]
    bx, by, bt, br = [], [], [], []
    with open(CAMP_FDCC_CSV, encoding="utf-8-sig") as f:
        for r in csv.DictReader(f):
            if int(r["mask"]) in KEEP_STD:
                x, y = TO_UTM10.transform(float(r["lon"]), float(r["lat"]))
                bx.append(x); by.append(y)
                bt.append(_parse_iso_utc(r["scan_end_utc"]) - CAMP_EPOCH_UTC)
                br.append(GEO_R_PIX_M)
    v_xy, v_tu, v_rad = _load_viirs_csv(CAMP_VIIRS_CSV, TO_UTM10, datetime(2018, 11, 10, 0, 0, tzinfo=UTC).timestamp())
    if len(v_tu):
        bx.extend(v_xy[:, 0].tolist()); by.extend(v_xy[:, 1].tolist())
        bt.extend((v_tu - CAMP_EPOCH_UTC).tolist()); br.extend(v_rad.tolist())
    c_fxy = np.column_stack([bx, by]).astype(float)
    c_ft = np.asarray(bt, dtype=float)
    c_fr = np.asarray(br, dtype=float)
    c_fel = dem.elev_array_utm(c_fxy)

    c_sites = []
    for r in camp["placed_rows"]:
        lo, la = TO_LL10.transform(r["x"], r["y"])
        el, slp = dem.elev_and_slope_pct_utm(r["x"], r["y"])
        c_sites.append((r["obs_id"], (r["x"], r["y"]), (lo, la), el, slp))
    for bo in camp["burnovers"]:
        lo, la = TO_LL10.transform(bo["xy"][0], bo["xy"][1])
        el, slp = dem.elev_and_slope_pct_utm(bo["xy"][0], bo["xy"][1])
        c_sites.append((f"BO_{bo['bo_id']}", bo["xy"], (lo, la), el, slp))

    c_times = np.arange(1680.0, 2041.0, 10.0) * 60.0  # 11-09 04:00 to 10:00 PST
    c_tout = 1830.0 * 60.0  # 11-09 06:30 PST (15 min after 06:15 PST S1A pass)
    l3_camp = L3Sentinel1Layer(CACHE_ROOT / "camp_2018", mid_datetime_utc=_read_s1_mid_utc("camp_2018")) if (CACHE_ROOT / "camp_2018/l3_sentinel1_rtc.npz").exists() else None
    out["camp_s1_loaded"] = l3_camp is not None and l3_camp.has_mid
    out["camp_s1_mid_utc"] = _read_s1_mid_utc("camp_2018")
    out["camp_n_sites"] = len(c_sites)

    for mnum in (1, 2):
        for dur in (30, 60, 120):
            for l3_lbl, l3_obj in (("L3_OFF", None), ("L3_ON", l3_camp)):
                out["scenarios"][f"camp_2018__m{mnum}__{dur}m__{l3_lbl}"] = _run_blackout_case(
                    c_sites, c_times, CAMP_EPOCH_UTC, c_tout, dur, mnum,
                    c_fxy, c_ft, c_fr, c_fel, lambda tf, xy, lo, la: wind_c.at(tf), l3_obj,
                )

    # 2. Uiseong-Andong 2025 (t_out = 2025-03-25 19:00 KST; 0 mid-fire S1 passes)
    kor = load_korea_dataset()
    kma = KoreaKMAWindV3(stations_ll=EXACT_KMA_STATIONS_LL)
    u_pts = {p["cell_id"]: p for c in kor["corridors"] for p in c["points"]}
    k_sites = []
    for cid in sorted(u_pts):
        p = u_pts[cid]
        lo, la = TO_LL5179.transform(p["xy"][0], p["xy"][1])
        k_sites.append((cid, p["xy"], (lo, la), p["elev_m"], p["slope_pct"]))
    k_t0 = datetime(2025, 3, 25, 16, 0, tzinfo=KST).astimezone(UTC).timestamp()
    k_t1 = datetime(2025, 3, 25, 22, 0, tzinfo=KST).astimezone(UTC).timestamp()
    k_tout = datetime(2025, 3, 25, 19, 0, tzinfo=KST).astimezone(UTC).timestamp()
    k_times = np.arange(k_t0, k_t1 + 1.0, 600.0)
    l3_kor = L3Sentinel1Layer(CACHE_ROOT / "uiseong_2025", mid_datetime_utc=None) if (CACHE_ROOT / "uiseong_2025/l3_sentinel1_rtc.npz").exists() else None
    out["korea_s1_loaded"] = l3_kor is not None
    out["korea_s1_has_mid"] = False
    out["korea_n_sites"] = len(k_sites)

    for mnum in (1, 2):
        for dur in (30, 60, 120):
            for l3_lbl, l3_obj in (("L3_OFF", None), ("L3_ON", l3_kor)):
                out["scenarios"][f"uiseong_2025__m{mnum}__{dur}m__{l3_lbl}"] = _run_blackout_case(
                    k_sites, k_times, 0.0, k_tout, dur, mnum,
                    kor["disc_xy"], kor["disc_t_s"], kor["disc_rad"], kor["disc_elev"],
                    lambda tf, xy, lo, la: kma.at(tf, xy, mode="sustained")[:2], l3_obj,
                )

    # 3. Eaton 2025 supplemental (t_out = 2025-01-08 18:00 PST = 2025-01-09T02:00Z, 10 min after S1A asc 64 pass)
    if (CACHE_ROOT / "eaton_2025/l3_sentinel1_rtc.npz").exists() and (CACHE_ROOT / "eaton_2025/l2_era5_hourly.npz").exists():
        dem_e = CampCopernicusDEM(EATON_DEM_PATH)
        wind_e = load_fire_wind_era5("eaton_2025")
        e_sites = []
        with open(EATON_EVENTS_CSV, encoding="utf-8-sig") as f:
            for r in csv.DictReader(f):
                if r["t_utc"].strip() and r["lon"].strip() and r["cause_fire"].strip().lower() == "yes":
                    lo, la = float(r["lon"]), float(r["lat"])
                    x, y = TO_UTM11.transform(lo, la)
                    el, slp = dem_e.elev_and_slope_pct_ll(lo, la)
                    e_sites.append((r["event_id"], (x, y), (lo, la), el, slp))
        with np.load(CACHE_ROOT / "eaton_2025/base_goes18_fdcc.npz") as d:
            sm = np.isin(d["mask"], list(KEEP_STD))
            gx, gy = TO_UTM11.transform(d["lon"][sm], d["lat"][sm])
            ef_xy = np.column_stack([gx, gy]).astype(float)
            ef_t = np.asarray(d["t_end_utc_s"][sm], dtype=float)
            ef_r = np.full(len(ef_t), GEO_R_PIX_M, dtype=float)
            ef_ll = list(zip(d["lon"][sm].tolist(), d["lat"][sm].tolist()))
        vx, vt, vr = _load_viirs_csv(EATON_VIIRS_CSV, TO_UTM11, datetime(2025, 1, 9, 10, 0, tzinfo=UTC).timestamp())
        if len(vt):
            ef_xy = np.vstack([ef_xy, vx]); ef_t = np.concatenate([ef_t, vt]); ef_r = np.concatenate([ef_r, vr])
            with open(EATON_VIIRS_CSV, encoding="utf-8-sig") as f:
                for r in csv.DictReader(f):
                    if _parse_iso_utc(r["acq_utc"]) <= datetime(2025, 1, 9, 10, 0, tzinfo=UTC).timestamp():
                        ef_ll.append((float(r["lon"]), float(r["lat"])))
        ef_el = np.array([v if v is not None else float("nan") for v in (dem_e.elev_m(lo, la) for lo, la in ef_ll)], dtype=float)
        e_t0 = datetime(2025, 1, 8, 16, 0, tzinfo=PST).astimezone(UTC).timestamp()
        e_t1 = datetime(2025, 1, 8, 21, 0, tzinfo=PST).astimezone(UTC).timestamp()
        e_tout = datetime(2025, 1, 8, 18, 0, tzinfo=PST).astimezone(UTC).timestamp()
        e_times = np.arange(e_t0, e_t1 + 1.0, 600.0)
        l3_eat = L3Sentinel1Layer(CACHE_ROOT / "eaton_2025", mid_datetime_utc=_read_s1_mid_utc("eaton_2025"))
        out["eaton_s1_loaded"] = l3_eat.has_mid
        out["eaton_s1_mid_utc"] = _read_s1_mid_utc("eaton_2025")
        out["eaton_n_sites"] = len(e_sites)
        for mnum in (1, 2):
            for dur in (30, 60, 120):
                for l3_lbl, l3_obj in (("L3_OFF", None), ("L3_ON", l3_eat)):
                    out["scenarios"][f"eaton_2025__m{mnum}__{dur}m__{l3_lbl}"] = _run_blackout_case(
                        e_sites, e_times, 0.0, e_tout, dur, mnum,
                        ef_xy, ef_t, ef_r, ef_el, lambda tf, xy, lo, la: wind_e(tf, lo, la), l3_obj,
                    )

    tot_open = sum(v["silent_false_open"] for v in out["scenarios"].values())
    tot_mono = sum(v["mono_violations"] for v in out["scenarios"].values())
    out["total_silent_false_open"] = tot_open
    out["total_mono_violations"] = tot_mono
    out["pass"] = (tot_open == 0 and tot_mono == 0)
    return out


def run_routing_suite(worker_dir: Path, n_cal: int = 20, n_oos: int = 10) -> dict[str, Any]:
    from scripts.run_exp6_closed_loop_clean import (
        CausalFeedConfig,
        _load_clean_snapshot,
        _world_ctm_network,
        build_causal_feed_topology,
    )
    from scripts.run_exp6_closed_loop_v2 import simulate_zero_clairvoyance_world_v2
    from src.corridors import build_corridors_g3_reach_aware
    from src.ctm_traffic import (
        EscapeOracleTD,
        build_snapshot_ctm,
        eval_td_round_trip_all_villages,
        run_ctm_simulation,
        solve_fleet_schedule_td,
    )
    from src.deterministic_milp import deterministic_highs_context
    from src.fire_ensemble import (
        _crew_corridor_reach_from_dist,
        _staging_node_arrivals_td,
        build_ensemble_quantile_escape_envelope,
        generate_fire_ensemble,
        select_green_ensemble_hubs,
    )
    from src.fleet import CREW_REACH_BUFFER_S, FleetConfig, FleetContext
    from src.robust_envelope import attach_fixed_corridor_partition, compute_crew_node_arrivals
    from src.solvers import solve_p3_parametric
    from src.traffic_contraflow import (
        apply_police_contraflow,
        build_police_corridors,
        build_snapshot_congestion,
        clone_snapshot_with_graph,
    )

    snap_to_fire = [
        ("camp_0830", "camp_2018"),
        ("uiseong_1400", "uiseong_2025"),
        ("lahaina_1500", "lahaina_2023"),
    ]
    # Load empirical (recall, lag_s, L1_flag) per (fire, mask)
    emp: dict[tuple[str, int], tuple[float, int, bool]] = {}
    for _, fn in snap_to_fire:
        for m in range(16):
            wp = worker_dir / f"{fn}_{mask_to_code(m)}.json"
            d = json.loads(wp.read_text(encoding="utf-8"))
            rec = float(d["primary_civ"]["observed_detection"]["recall"] or 0.0)
            lag_s = int(d["lead_time"].get("median_positive_lag_s", 1800))
            lag_s = max(60, min(3600, lag_s))
            emp[(fn, m)] = (round(rec, 4), lag_s, bool(m & 1))

    cfg = FleetConfig(
        F=2, C_van=8, K=2, max_hold_s=3600, shelter_constrained=True,
        priority_mode="trapped_equity_first", dispatcher="milp",
        milp_grid_step_s=600, crew_reachability_filter=True,
    )
    setup_delay_s = 600
    smoke_lead_s = 900
    smoke_dist_m = 500.0
    smoke_speed_factor = 0.50

    per_snap_out: dict[str, Any] = {}
    pooled_green: dict[int, dict[str, Any]] = {
        m: {"ze": 0, "n": 0, "ent": 0, "res": 0.0, "pro_ab": 0, "rea_ab": 0, "replans": 0}
        for m in range(16)
    }
    pooled_default: dict[int, dict[str, Any]] = {
        m: {"ze": 0, "n": 0, "ent": 0, "res": 0.0, "pro_ab": 0, "rea_ab": 0, "replans": 0}
        for m in range(16)
    }
    noreplan_pooled = {"green": {"ze": 0, "n": 0, "ent": 0, "res": 0.0}, "default": {"ze": 0, "n": 0, "ent": 0, "res": 0.0}}

    for idx_s, (skey, fn) in enumerate(snap_to_fire):
        t0 = time.perf_counter()
        snap = _load_clean_snapshot(skey)
        sh_set = set(snap.task.shelters)
        snap_sev, cres_sev = build_snapshot_congestion(snap, stress_level="severe")
        prot = set(snap.task.villages) | sh_set | set(snap.staging_depots)
        crew_tn = compute_crew_node_arrivals(snap.graph, snap.staging_depots)
        g_free_c, _ = build_corridors_g3_reach_aware(snap.graph, 1000.0, crew_tn, CREW_REACH_BUFFER_S, prot)
        snap_c = clone_snapshot_with_graph(snap, g_free_c)

        g_sev_c = attach_fixed_corridor_partition(snap_sev.graph, g_free_c)
        snap_sev_c = clone_snapshot_with_graph(snap_sev, g_sev_c)
        pcorrs = build_police_corridors(g_sev_c, cres_sev.D_free, cres_sev.edge_loads, snap.staging_depots, g_approach=g_free_c)
        adm_pids = [pid for pid, p in sorted(pcorrs.items(), key=lambda kv: (-kv[1].volume_weighted_delay, kv[0])) if p.admissible]
        ctm_net_nom, _ = build_snapshot_ctm(snap_c, police_corridors=pcorrs, active_police_pids=[], setup_delay_s=setup_delay_s)

        e1_pids = adm_pids[:2]
        g_e1_pol = apply_police_contraflow(g_sev_c, cres_sev.D_free, pcorrs, e1_pids) if e1_pids else g_sev_c
        hg_e1 = solve_p3_parametric(g_e1_pol, snap.task, k=2, max_delta=3600)
        with deterministic_highs_context(node_limit=2000, random_seed=42, threads=1):
            ctx_e1 = FleetContext(clone_snapshot_with_graph(snap_sev_c, g_e1_pol), g_e1_pol, hg_e1, cfg)
        threatened_pool = list(ctx_e1.threatened_villages) or sorted(snap_c.task.villages)

        _, cal_worlds = generate_fire_ensemble(
            snap_c, n_members=n_cal, base_seed=6026000 + idx_s * 1000,
            smoke_lead_s=smoke_lead_s, smoke_dist_m=smoke_dist_m, smoke_speed_factor=smoke_speed_factor,
        )
        alpha_e3 = max(float(w.spec.wind_speed_mult) for w in cal_worlds)
        cal_dtds = []
        for w in cal_worlds:
            wn = _world_ctm_network(ctm_net_nom, w.graph)
            cr = run_ctm_simulation(w.graph, wn, police_corridors=pcorrs, active_police_pids=[], setup_delay_s=setup_delay_s)
            cal_dtds.append(cr.d_td.apply_smoke_slowdown(w.smoke_start_by_edge, speed_factor=smoke_speed_factor))

        _, oos_worlds = generate_fire_ensemble(
            snap_c, n_members=n_oos, base_seed=7026000 + idx_s * 1000,
            smoke_lead_s=smoke_lead_s, smoke_dist_m=smoke_dist_m, smoke_speed_factor=smoke_speed_factor,
        )
        g_e3_esc, d_e3_esc = build_ensemble_quantile_escape_envelope(
            cal_worlds, cal_dtds, quantile_rank_from_worst=0, base_graph_template=g_free_c,
        )
        oracle_e3 = EscapeOracleTD(g_e3_esc, sh_set, d_e3_esc)
        default_starts = [snap_c.staging_depots[f % len(snap_c.staging_depots)] for f in range(cfg.F)]
        green_starts = select_green_ensemble_hubs(snap_c, g_e3_esc, d_e3_esc, n_vans=cfg.F)

        cal_dists = [_staging_node_arrivals_td(cal_worlds[m].graph, cal_dtds[m], snap.staging_depots) for m in range(n_cal)]
        hg_nom = solve_p3_parametric(g_free_c, snap.task, k=2, max_delta=3600)
        cid_imp: dict[int, float] = {}
        for v in threatened_pool:
            dem_v = float(snap.village_meta[v].demand_residents)
            for h in hg_nom.hyperedges_by_village.get(v, ()):
                for c_id in h.corridors:
                    cid_imp[c_id] = cid_imp.get(c_id, 0.0) + dem_v
        e3_holds: dict[int, int] = {}
        for c_id in sorted(cid_imp, key=lambda c: (-cid_imp[c], c))[:24]:
            if sum(1 for m in range(n_cal) if _crew_corridor_reach_from_dist(cal_worlds[m].graph, cal_dists[m], c_id)[0]) == n_cal:
                e3_holds[c_id] = 3600
                if len(e3_holds) >= 2:
                    break
        g_e3_def = g_e3_esc.apply_defense(e3_holds) if e3_holds else g_e3_esc
        rt_e3_base = eval_td_round_trip_all_villages(g_e3_esc, snap.task, d_e3_esc)
        tr_e3 = {v for v in threatened_pool if not rt_e3_base.get(v)}

        plans = {
            "default": solve_fleet_schedule_td(
                snap_c, g_e3_def, d_e3_esc, cfg, trapped_villages=tr_e3,
                escape_oracle=oracle_e3, max_entrapment_exposure_s=0,
                start_nodes=default_starts, target_villages=threatened_pool,
            ),
            "green": solve_fleet_schedule_td(
                snap_c, g_e3_def, d_e3_esc, cfg, trapped_villages=tr_e3,
                escape_oracle=oracle_e3, max_entrapment_exposure_s=0,
                start_nodes=green_starts, target_villages=threatened_pool,
            ),
        }

        # Precompute OOS realized CTM graphs once
        oos_real = []
        for wm in oos_worlds:
            gm = wm.graph
            w_net = _world_ctm_network(ctm_net_nom, gm)
            c_w = run_ctm_simulation(gm, w_net, police_corridors=pcorrs, active_police_pids=[], setup_delay_s=setup_delay_s)
            d_real = c_w.d_td.apply_smoke_slowdown(wm.smoke_start_by_edge, speed_factor=smoke_speed_factor)
            dist_w = _staging_node_arrivals_td(gm, d_real, snap.staging_depots)
            surv_e3 = {c_id: d_h for c_id, d_h in e3_holds.items() if _crew_corridor_reach_from_dist(gm, dist_w, c_id)[0]}
            g_real_e3 = gm.apply_defense(surv_e3) if surv_e3 else gm
            oos_real.append((g_real_e3, d_real))

        def _eval_feed(rec: float, lag_s: int, dr_s: int, enable_replan: bool) -> dict[str, dict[str, Any]]:
            fc = CausalFeedConfig(
                name=f"sat_r{rec:.4f}_d{lag_s}_rp{int(enable_replan)}",
                fire_coverage_frac=rec,
                fire_delay_s=lag_s,
                speed_sensor_stride=2,
                speed_delay_s=300,
                seed=20261216,
                enable_replan=enable_replan,
            )
            topo = build_causal_feed_topology(g_free_c, e3_holds, fc)
            res_map = {}
            for stag, starts in (("default", default_starts), ("green", green_starts)):
                ze = ent = pro = rea = rep = 0
                tot_res = 0.0
                for g_r, d_r in oos_real:
                    cl = simulate_zero_clairvoyance_world_v2(
                        snap_c, delta_replan_s=dr_s, initial_trips=plans[stag].trips,
                        initial_holds=e3_holds, initial_starts=starts, g_nom=g_free_c,
                        g_esc_0=g_e3_esc, d_esc_0=d_e3_esc, g_real=g_r, d_td_real=d_r,
                        cfg=cfg, trapped_set=tr_e3, threatened_pool=threatened_pool,
                        alpha_e3=alpha_e3, feed_cfg=fc, feed_topology=topo,
                    )
                    ze += int(cl["zero_entrapment"])
                    ent += int(cl["entrapments"])
                    tot_res += float(cl["completed_residents"])
                    pro += int(cl["safe_aborts_proactive"])
                    rea += int(cl["safe_aborts_reactive"])
                    rep += int(cl["replan_triggers"])
                res_map[stag] = {
                    "ze": ze, "n": n_oos, "ent": ent, "res": tot_res,
                    "mean_residents": round(tot_res / n_oos, 2),
                    "pro_ab": pro, "rea_ab": rea, "replans": rep,
                }
            return res_map

        # Deduplicate identical feed parameter triples across the 16 configs
        nr_res = _eval_feed(0.5, 300, 300, False)
        for stag in ("default", "green"):
            for k in ("ze", "n", "ent", "res"):
                noreplan_pooled[stag][k] += nr_res[stag][k]

        feed_cache: dict[tuple[float, int, int], dict[str, dict[str, Any]]] = {}
        mask_map = {}
        for m in range(16):
            rec, lag_s, has_l1 = emp[(fn, m)]
            dr_s = 120 if (fn == "uiseong_2025" and has_l1) else 300
            fkey = (rec, lag_s, dr_s)
            if fkey not in feed_cache:
                feed_cache[fkey] = _eval_feed(rec, lag_s, dr_s, True)
            rm = feed_cache[fkey]
            mask_map[mask_to_code(m)] = {
                "mask": m, "name": mask_to_name(m),
                "feed_params": {"recall": rec, "fire_delay_s": lag_s, "delta_replan_s": dr_s},
                "default": rm["default"], "green": rm["green"],
            }
            for k in ("ze", "n", "ent", "res", "pro_ab", "rea_ab", "replans"):
                pooled_default[m][k] += rm["default"][k]
                pooled_green[m][k] += rm["green"][k]

        per_snap_out[skey] = {
            "fire": fn, "alpha_e3": round(alpha_e3, 4), "unique_feed_evals": len(feed_cache),
            "elapsed_s": round(time.perf_counter() - t0, 1),
            "no_replan": nr_res, "configs": mask_map,
        }
        print(f"[ROUTING] {skey} ({fn}): {len(feed_cache)} unique feeds in {time.perf_counter()-t0:.1f}s", flush=True)

    for m in range(16):
        pooled_default[m]["mean_residents"] = round(pooled_default[m]["res"] / max(1, pooled_default[m]["n"]), 2)
        pooled_green[m]["mean_residents"] = round(pooled_green[m]["res"] / max(1, pooled_green[m]["n"]), 2)
    for stag in ("default", "green"):
        noreplan_pooled[stag]["mean_residents"] = round(noreplan_pooled[stag]["res"] / max(1, noreplan_pooled[stag]["n"]), 2)

    return {
        "note": "Simulated closed-loop routing (CausalClosedLoopControllerV2) coupled to each config's empirical (recall, median_positive_lag_s). Strictly model output in simulated scenarios.",
        "n_cal": n_cal,
        "n_oos_per_snapshot": n_oos,
        "snapshots": [s for s, _ in snap_to_fire],
        "no_replan_pooled": noreplan_pooled,
        "pooled_by_mask": {
            mask_to_code(m): {"mask": m, "name": mask_to_name(m), "default": pooled_default[m], "green": pooled_green[m]}
            for m in range(16)
        },
        "per_snapshot": per_snap_out,
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--worker-dir", type=str, required=True)
    ap.add_argument("--out-outage", type=str, required=True)
    ap.add_argument("--out-routing", type=str, required=True)
    ap.add_argument("--skip-outage", action="store_true")
    ap.add_argument("--skip-routing", action="store_true")
    ap.add_argument("--n-cal", type=int, default=20)
    ap.add_argument("--n-oos", type=int, default=10)
    args = ap.parse_args()

    if not args.skip_outage:
        t0 = time.perf_counter()
        out_o = run_outage_suite()
        out_o["elapsed_s"] = round(time.perf_counter() - t0, 1)
        Path(args.out_outage).write_text(json.dumps(out_o, indent=2), encoding="utf-8")
        print(f"[OUTAGE] Saved {args.out_outage} (pass={out_o['pass']}, silent_open={out_o['total_silent_false_open']}, mono={out_o['total_mono_violations']}) in {out_o['elapsed_s']}s", flush=True)

    if not args.skip_routing:
        t1 = time.perf_counter()
        out_r = run_routing_suite(Path(args.worker_dir), n_cal=args.n_cal, n_oos=args.n_oos)
        out_r["elapsed_s"] = round(time.perf_counter() - t1, 1)
        Path(args.out_routing).write_text(json.dumps(out_r, indent=2), encoding="utf-8")
        print(f"[ROUTING] Saved {args.out_routing} in {out_r['elapsed_s']}s", flush=True)


if __name__ == "__main__":
    main()
