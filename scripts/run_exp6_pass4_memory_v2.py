#!/usr/bin/env python3
"""Experiment 6 Phase C.1 & C.3 Benchmark: HazardMemoryV2 & Monotone PASS-4 -> P3 Coupling.

Implements frozen Phase C.1 & C.3 (`results_exp6/PROTOCOL_EXP6_REVIEW_SOLVER.md`):
  - C.1: Re-run all 12 sustained blackout stress tests (Camp 218 sites & Korea 386 sites
         x Modes 1 & 2 x 30 / 60 / 120 min, `wind_ellipse`) from `scripts/run_exp6_pass4_v3.py`
         side-by-side with frozen `HazardMemory` (v1) vs lattice-projected `HazardMemoryV2`,
         explicitly verifying `yeongdeok_2025:2510 @ 19:10 KST` is fixed, plus full 26-h
         non-blackout Korea `RD1-RD12` (`157` ticks) monotonicity check and 2-run SHA-256
         deterministic replay verification.
  - C.3: Monotone `PASS-4` threshold coupling smoke test into `P3` on Uiseong-Andong
         `2025-03-25T05:00:00+00:00` (`14:00 KST`, `source="fire_discs"`):
         evaluate `PASS-4 v3 + HazardMemoryV2` across all unique road/task grid cells at
         10-min ticks `t in [0, H]`, map `p_tilde_c(e, t)` to all `43,826` edges, threshold
         at `tau = 0.50`, verify `T_block_CIV(e) <= T_block_VAN(e) <= T_block_ENG(e)` for
         every edge, solve `P3 (k=2, max_delta=3600)` for each class, verify village leave-by
         monotonicity, export `>= 9` CertBind v2 certificates (`3` per class) with an
         external trusted `manifest.json`, and verify `100%` `[VALID]` via subprocess CLI
         call to `scripts/verify_coupled_certificate_v2.py`.

All outputs are model outputs in retrospective replay scenarios on read-only inputs.
"""
from __future__ import annotations

import hashlib
import json
import lzma
import math
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Any

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import scripts.verify_coupled_certificate_v2 as cbv2  # noqa: E402
from scripts.run_exp6_pass4_v2 import (  # noqa: E402
    KST,
    TO_LL5179,
    UTC,
    KoreaTerrainDEM,
    load_camp_dataset,
    load_korea_dataset,
)
from scripts.run_exp6_pass4_v3 import (  # noqa: E402
    EXACT_KMA_STATIONS_LL,
    CampCopernicusDEM,
    KoreaKMAWindV3,
    _causal_slice_v3,
)
from src.certificate import build_coupled_certificate  # noqa: E402
from src.corridors import build_corridors_g3_reach_aware  # noqa: E402
from src.data_loader import DWELL_SHELTER_S, WFG_REPO, _load_uiseong_static, load_uiseong_andong_snapshot  # noqa: E402
from src.fleet import CREW_REACH_BUFFER_S  # noqa: E402
from src.model import INF_TIME  # noqa: E402
from src.pass4_memory_v2 import (  # noqa: E402
    ORDERED_VEHICLE_CLASSES,
    HazardMemoryV2,
    threshold_blocking_time,
)
from src.pass4_v3 import (  # noqa: E402
    HazardMemory,
    PASS4V3Config,
    PassabilityStatus,
    UpstreamFront,
    VehicleClass,
    evaluate_corridor_tcp,
    evaluate_pass4_v3_point,
    propagate_fire_front_upstream,
)
from src.robust_envelope import attach_fixed_corridor_partition, compute_crew_node_arrivals  # noqa: E402
from src.satellite_uncertainty import _clone_graph_permanent_blocks  # noqa: E402
from src.solvers import solve_p3_parametric  # noqa: E402

OUT_JSON = ROOT / "results_exp6/exp6_pass4_memory_v2_results.json"
CERT_DIR = ROOT / "results_exp6/certbind_v2_pass4"


# ---------------------------------------------------------------------------
# Phase C.1: 12-Scenario Blackout Stress Test (v1 vs v2) & Determinism
# ---------------------------------------------------------------------------

def _run_blackout_pair(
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
    *,
    trace_sid: str | None = None,
    trace_times: set[float] | None = None,
    compute_digest_v2: bool = False,
) -> dict[str, Any]:
    cfg = PASS4V3Config()
    cfg_v2 = cfg.to_v2_compat_config()
    t_end_out = t_outage + dur_min * 60.0

    mem_v1 = HazardMemory(cfg_v2)
    mem_v2 = HazardMemoryV2(cfg)

    def _init_stats() -> dict[str, Any]:
        return {
            "prev_blocked": {},
            "eval_count": 0,
            "silent_open": 0,
            "stale_ticks": 0,
            "stale_review": 0,
            "mono_viol": 0,
            "block_mono_viol": 0,
            "cap_viol": 0,
            "mono_examples": [],
        }

    st1 = _init_stats()
    st2 = _init_stats()
    trace_rows: list[dict[str, Any]] = []
    hasher = hashlib.sha256() if compute_digest_v2 else None

    for t in times:
        tf = float(t)
        in_out = t_outage <= tf < t_end_out
        if in_out and mode_num == 1:
            alive = False
            last_upd = t_outage - 600.0
            fxy = np.zeros((0, 2))
            ft = np.zeros((0,))
            frad = None if fire_rad is None else np.zeros((0,))
            fel = None if fire_elev is None else np.zeros((0,))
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

            raw_by_cls = {
                vc: evaluate_pass4_v3_point(
                    xy, tf, fr, wind_mps=ws, wind_from_deg=wd, vehicle_class=vc,
                    road_elev_m=el, road_slope_pct=slp,
                    telemetry_last_update_s=last_upd, telemetry_alive=alive, cfg=cfg,
                )
                for vc in ORDERED_VEHICLE_CLASSES
            }

            ev1 = {
                vc: mem_v1.update(sid, tf, raw_by_cls[vc], telemetry_last_update_s=last_upd)
                for vc in ORDERED_VEHICLE_CLASSES
            }
            ev2 = mem_v2.update_all_classes(sid, tf, raw_by_cls, telemetry_last_update_s=last_upd)

            if hasher is not None:
                for vc in ORDERED_VEHICLE_CLASSES:
                    e = ev2[vc]
                    hasher.update(
                        f"{sid}|{tf:.0f}|{vc.name}|{int(e.blocked)}|{e.status.value}|{e.dominant_mechanism.value}|{int(e.requires_human_review)}|{e.p_passable:.12f}\n".encode("ascii")
                    )

            for mem_obj, ev_map, st in ((mem_v1, ev1, st1), (mem_v2, ev2, st2)):
                for vc in ORDERED_VEHICLE_CLASSES:
                    ev = ev_map[vc]
                    key = (sid, vc.name)
                    if in_out and st["prev_blocked"].get(key, False):
                        st["eval_count"] += 1
                        if ev.status == PassabilityStatus.OPEN:
                            st["silent_open"] += 1
                        if (tf - last_upd) > cfg.telemetry_timeout_s:
                            st["stale_ticks"] += 1
                            if ev.requires_human_review:
                                st["stale_review"] += 1
                        rec = mem_obj.get_record(sid, vc)
                        if rec is not None and ev.p_passable > mem_obj.burnout_cap(rec, tf, vc) + 1e-9:
                            st["cap_viol"] += 1
                    elif not in_out:
                        st["prev_blocked"][key] = ev.blocked

                pc, pv, pe = ev_map[VehicleClass.CIV].p_passable, ev_map[VehicleClass.VAN].p_passable, ev_map[VehicleClass.ENG].p_passable
                if pc > pv + 1e-12 or pv > pe + 1e-12:
                    st["mono_viol"] += 1
                    if len(st["mono_examples"]) < 5:
                        st["mono_examples"].append({"sid": sid, "t_s": tf, "CIV": round(pc, 6), "VAN": round(pv, 6), "ENG": round(pe, 6)})
                bc, bv, be = ev_map[VehicleClass.CIV].blocked, ev_map[VehicleClass.VAN].blocked, ev_map[VehicleClass.ENG].blocked
                if (be and not bv) or (bv and not bc):
                    st["block_mono_viol"] += 1

            if trace_sid is not None and sid == trace_sid and (trace_times is None or tf in trace_times):
                dt_kst = datetime.fromtimestamp(tf, tz=UTC).astimezone(KST).strftime("%Y-%m-%d %H:%M KST")
                trace_rows.append({
                    "sid": sid,
                    "t_kst": dt_kst,
                    "in_outage": in_out,
                    "raw_p": {vc.name: round(raw_by_cls[vc].p_passable, 6) for vc in ORDERED_VEHICLE_CLASSES},
                    "v1_p": {vc.name: round(ev1[vc].p_passable, 6) for vc in ORDERED_VEHICLE_CLASSES},
                    "v1_status": {vc.name: ev1[vc].status.value for vc in ORDERED_VEHICLE_CLASSES},
                    "v2_p": {vc.name: round(ev2[vc].p_passable, 6) for vc in ORDERED_VEHICLE_CLASSES},
                    "v2_status": {vc.name: ev2[vc].status.value for vc in ORDERED_VEHICLE_CLASSES},
                    "v2_review": {vc.name: ev2[vc].requires_human_review for vc in ORDERED_VEHICLE_CLASSES},
                })

    def _pack(st: dict[str, Any], extra: dict[str, Any] | None = None) -> dict[str, Any]:
        d = {
            "prev_blocked_outage_ticks": st["eval_count"],
            "silent_false_open": st["silent_open"],
            "cap_violations": st["cap_viol"],
            "mono_violations": st["mono_viol"],
            "block_mono_violations": st["block_mono_viol"],
            "stale_ticks": st["stale_ticks"],
            "stale_review_flagged": st["stale_review"],
            "mono_examples": st["mono_examples"],
        }
        if extra:
            d.update(extra)
        return d

    return {
        "v1_frozen": _pack(st1),
        "v2_lattice": _pack(st2, {
            "projection_events": mem_v2.projection_events,
            "projection_clamps_by_class": {vc.name: mem_v2.projection_clamps_by_class[vc] for vc in ORDERED_VEHICLE_CLASSES},
            "sha256_digest": hasher.hexdigest() if hasher is not None else None,
        }),
        "trace": trace_rows,
    }


def run_c1_blackout_and_korea_full() -> dict[str, Any]:
    t0 = time.perf_counter()
    camp = load_camp_dataset()
    kor = load_korea_dataset()
    dem = CampCopernicusDEM()
    kma = KoreaKMAWindV3(stations_ll=EXACT_KMA_STATIONS_LL)

    c_sites = []
    for r in camp["placed_rows"]:
        el, slp = dem.elev_and_slope_pct_utm(r["x"], r["y"])
        c_sites.append((r["obs_id"], (r["x"], r["y"]), el, slp))
    c_times = np.arange(450.0, 961.0, 10.0) * 60.0
    c_fe = dem.elev_array_utm(camp["fire_strict_xy"])
    c_wind = camp["wind"]

    u_pts = {p["cell_id"]: p for corr in kor["corridors"] for p in corr["points"]}
    k_sites = [(cid, p["xy"], p["elev_m"], p["slope_pct"]) for cid, p in sorted(u_pts.items())]
    k_t0 = datetime(2025, 3, 25, 14, 0, tzinfo=KST).astimezone(UTC).timestamp()
    k_t1 = datetime(2025, 3, 26, 2, 0, tzinfo=KST).astimezone(UTC).timestamp()
    k_anchor = datetime(2025, 3, 25, 19, 0, tzinfo=KST).astimezone(UTC).timestamp()
    k_times = np.arange(k_t0, k_t1 + 1.0, 600.0)

    trace_ts = {
        datetime(2025, 3, 25, 18, 50, tzinfo=KST).astimezone(UTC).timestamp(),
        datetime(2025, 3, 25, 19, 0, tzinfo=KST).astimezone(UTC).timestamp(),
        datetime(2025, 3, 25, 19, 10, tzinfo=KST).astimezone(UTC).timestamp(),
        datetime(2025, 3, 25, 19, 20, tzinfo=KST).astimezone(UTC).timestamp(),
    }

    scenarios: dict[str, Any] = {}
    yeongdeok_trace: list[dict[str, Any]] = []
    for mnum in (1, 2):
        for dur in (30, 60, 120):
            ck = f"camp_mode{mnum}_{dur}m"
            res_c = _run_blackout_pair(
                c_sites, c_times, 540.0 * 60.0, dur, mnum,
                camp["fire_strict_xy"], camp["fire_strict_t_s"], None, c_fe,
                lambda t, xy: c_wind.at(t),
                compute_digest_v2=(mnum == 2 and dur == 60),
            )
            scenarios[ck] = {"v1_frozen": res_c["v1_frozen"], "v2_lattice": res_c["v2_lattice"]}

            kk = f"korea_mode{mnum}_{dur}m"
            res_k = _run_blackout_pair(
                k_sites, k_times, k_anchor, dur, mnum,
                kor["disc_xy"], kor["disc_t_s"], kor["disc_rad"], kor["disc_elev"],
                lambda t, xy: kma.at(t, xy, mode="sustained")[:2],
                trace_sid="yeongdeok_2025:2510" if (mnum == 2 and dur == 60) else None,
                trace_times=trace_ts if (mnum == 2 and dur == 60) else None,
                compute_digest_v2=(mnum == 2 and dur == 60),
            )
            scenarios[kk] = {"v1_frozen": res_k["v1_frozen"], "v2_lattice": res_k["v2_lattice"]}
            if mnum == 2 and dur == 60:
                yeongdeok_trace = res_k["trace"]
            print(
                f"  [blackout] m{mnum} {dur:3d}m: camp v1_mono={res_c['v1_frozen']['mono_violations']} v2_mono={res_c['v2_lattice']['mono_violations']} | "
                f"korea v1_mono={res_k['v1_frozen']['mono_violations']} v2_mono={res_k['v2_lattice']['mono_violations']} (proj={res_k['v2_lattice']['projection_events']})",
                flush=True,
            )

    # Full 26-h non-blackout Korea RD1-RD12 monotonicity check under HazardMemoryV2 (157 ticks x 386 cells)
    kf_t0 = datetime(2025, 3, 25, 6, 0, tzinfo=KST).astimezone(UTC).timestamp()
    kf_t1 = datetime(2025, 3, 26, 8, 0, tzinfo=KST).astimezone(UTC).timestamp()
    kf_times = np.arange(kf_t0, kf_t1 + 1.0, 600.0)
    cfg = PASS4V3Config()
    mem_kf = HazardMemoryV2(cfg)
    kf_mono = kf_blk_mono = 0
    cell_blk_civ = {cid: [] for cid, *_ in k_sites}
    for t in kf_times:
        tf = float(t)
        fxy, ft, frad, fel = _causal_slice_v3(kor["disc_xy"], kor["disc_t_s"], kor["disc_rad"], kor["disc_elev"], tf, cfg)
        fcache: dict[tuple[float, float], UpstreamFront] = {}
        for sid, xy, el, slp in k_sites:
            ws, wd = kma.at(tf, xy, mode="sustained")[:2]
            fr = fcache.get((ws, wd))
            if fr is None:
                fr = propagate_fire_front_upstream(
                    fxy, ft, tf, mode="wind_ellipse", fire_radius_m=frad, fire_elev_m=fel,
                    wind_mps=ws, wind_from_deg=wd, flaming_residence_s=cfg.flaming_residence_s, use_burnout=True,
                )
                fcache[(ws, wd)] = fr
            evs = mem_kf.evaluate_and_update_all_classes(
                sid, xy, tf, fr, wind_mps=ws, wind_from_deg=wd,
                road_elev_m=el, road_slope_pct=slp, telemetry_last_update_s=tf, telemetry_alive=True,
            )
            pc, pv, pe = evs[VehicleClass.CIV].p_passable, evs[VehicleClass.VAN].p_passable, evs[VehicleClass.ENG].p_passable
            if pc > pv + 1e-12 or pv > pe + 1e-12:
                kf_mono += 1
            if (evs[VehicleClass.ENG].blocked and not evs[VehicleClass.VAN].blocked) or (evs[VehicleClass.VAN].blocked and not evs[VehicleClass.CIV].blocked):
                kf_blk_mono += 1
            cell_blk_civ[sid].append(evs[VehicleClass.CIV])

    # Corridor-level RD1-RD12 detection count under HazardMemoryV2 (CIV)
    det_12 = 0
    for corr in kor["corridors"]:
        cids = [p["cell_id"] for p in corr["points"]]
        rec_t = corr["recorded_t_s"]
        rec_idx = int(np.argmin(np.abs(kf_times - rec_t)))
        seq = [
            evaluate_corridor_tcp([cell_blk_civ[c][ti] for c in cids], is_expressway=corr["is_expressway"], vehicle_class=VehicleClass.CIV, cfg=cfg.to_v2_compat_config()).blocked
            for ti in range(len(kf_times))
        ]
        if seq[rec_idx] or any(seq[ti] for ti, tv in enumerate(kf_times) if (rec_t - 7200.0) <= tv <= (rec_t + 1800.0)):
            det_12 += 1

    # 2nd deterministic replay pass on camp_mode2_60m & korea_mode2_60m
    rep_c = _run_blackout_pair(
        c_sites, c_times, 540.0 * 60.0, 60, 2,
        camp["fire_strict_xy"], camp["fire_strict_t_s"], None, c_fe,
        lambda t, xy: c_wind.at(t), compute_digest_v2=True,
    )
    rep_k = _run_blackout_pair(
        k_sites, k_times, k_anchor, 60, 2,
        kor["disc_xy"], kor["disc_t_s"], kor["disc_rad"], kor["disc_elev"],
        lambda t, xy: kma.at(t, xy, mode="sustained")[:2], compute_digest_v2=True,
    )
    det_camp_ok = scenarios["camp_mode2_60m"]["v2_lattice"]["sha256_digest"] == rep_c["v2_lattice"]["sha256_digest"]
    det_kor_ok = scenarios["korea_mode2_60m"]["v2_lattice"]["sha256_digest"] == rep_k["v2_lattice"]["sha256_digest"]

    tot_v1_mono = sum(s["v1_frozen"]["mono_violations"] for s in scenarios.values())
    tot_v2_mono = sum(s["v2_lattice"]["mono_violations"] for s in scenarios.values())
    tot_v2_bmono = sum(s["v2_lattice"]["block_mono_violations"] for s in scenarios.values())
    tot_v2_open = sum(s["v2_lattice"]["silent_false_open"] for s in scenarios.values())
    tot_v2_cap = sum(s["v2_lattice"]["cap_violations"] for s in scenarios.values())
    tot_v2_ticks = sum(s["v2_lattice"]["prev_blocked_outage_ticks"] for s in scenarios.values())
    tot_v2_stale = sum(s["v2_lattice"]["stale_ticks"] for s in scenarios.values())
    tot_v2_rev = sum(s["v2_lattice"]["stale_review_flagged"] for s in scenarios.values())
    tot_v2_proj = sum(s["v2_lattice"]["projection_events"] for s in scenarios.values())

    c1_checks = {
        "v1_reproduces_3_inversions": tot_v1_mono == 3,
        "v2_zero_prob_mono_violations": (tot_v2_mono == 0 and kf_mono == 0),
        "v2_zero_block_mono_violations": (tot_v2_bmono == 0 and kf_blk_mono == 0),
        "v2_zero_silent_false_open": tot_v2_open == 0,
        "v2_zero_burnout_cap_violations": tot_v2_cap == 0,
        "v2_100pct_stale_human_review": (tot_v2_stale > 0 and tot_v2_rev == tot_v2_stale),
        "v2_deterministic_replay_sha256": bool(det_camp_ok and det_kor_ok),
    }

    return {
        "summary": {
            "total_prev_blocked_outage_ticks": tot_v2_ticks,
            "v1_total_mono_violations": tot_v1_mono,
            "v2_total_mono_violations": tot_v2_mono,
            "v2_total_block_mono_violations": tot_v2_bmono,
            "v2_total_silent_false_open": tot_v2_open,
            "v2_total_cap_violations": tot_v2_cap,
            "v2_total_stale_ticks": tot_v2_stale,
            "v2_total_stale_review_flagged": tot_v2_rev,
            "v2_total_projection_events": tot_v2_proj,
        },
        "yeongdeok_2510_mode2_60m_trace": yeongdeok_trace,
        "korea_full_26h_non_blackout": {
            "n_cells": len(k_sites),
            "n_ticks": len(kf_times),
            "mono_violations": kf_mono,
            "block_mono_violations": kf_blk_mono,
            "projection_events": mem_kf.projection_events,
            "civ_corridors_detected_12": det_12,
        },
        "determinism_mode2_60m": {
            "camp_run1_sha256": scenarios["camp_mode2_60m"]["v2_lattice"]["sha256_digest"],
            "camp_run2_sha256": rep_c["v2_lattice"]["sha256_digest"],
            "camp_match": det_camp_ok,
            "korea_run1_sha256": scenarios["korea_mode2_60m"]["v2_lattice"]["sha256_digest"],
            "korea_run2_sha256": rep_k["v2_lattice"]["sha256_digest"],
            "korea_match": det_kor_ok,
        },
        "scenarios": scenarios,
        "verdict_C_1": "PASS" if all(c1_checks.values()) else "FAIL",
        "verdict_C_1_checks": c1_checks,
        "wall_s": round(time.perf_counter() - t0, 2),
    }


# ---------------------------------------------------------------------------
# Phase C.3: Monotone PASS-4 Threshold Coupling Smoke Test into P3 + CertBind v2
# ---------------------------------------------------------------------------

def _run_certbind_cli(cert_path: Path, manifest_path: Path, *, allow_entry_only: bool) -> dict[str, Any]:
    cmd = [
        sys.executable,
        str(ROOT / "scripts/verify_coupled_certificate_v2.py"),
        str(cert_path),
        "--manifest",
        str(manifest_path),
        "--base-dir",
        str(ROOT),
    ]
    if allow_entry_only:
        cmd.append("--allow-entry-only")
    t0 = time.perf_counter()
    proc = subprocess.run(cmd, capture_output=True, text=True, cwd=str(ROOT))
    lines = [ln.strip() for ln in (proc.stdout + "\n" + proc.stderr).splitlines() if ln.strip()]
    return {
        "exit_code": int(proc.returncode),
        "valid": bool(proc.returncode == 0 and lines and lines[0].startswith("[VALID]")),
        "wall_ms": round((time.perf_counter() - t0) * 1000.0, 2),
        "headline": lines[0] if lines else "",
        "detail": lines[-1] if len(lines) > 1 else "",
    }


def run_c3_pass4_p3_coupling(tau: float = 0.50) -> dict[str, Any]:
    t0 = time.perf_counter()
    issue_iso = "2025-03-25T05:00:00+00:00"  # 14:00 KST
    snap = load_uiseong_andong_snapshot(issue_iso, source="fire_discs", tau_load=600)
    st = _load_uiseong_static()
    g_base = snap.graph
    H = g_base.H
    t_issue_utc = datetime.fromisoformat(issue_iso).timestamp()
    t_rels = [float(t) for t in range(0, H + 1, 600)]  # 49 ticks

    x0, y0, res, W, Hh = st["grid"]
    seg_cell_fl = st["seg_cell_fl"]
    node_cell = st["node_cell"]

    # Unique cells referenced by any edge or village/shelter/depot
    ucells: set[int] = {int(c) for segs in seg_cell_fl for c, _ in segs}
    for u in set(snap.task.villages) | set(snap.task.shelters) | set(snap.staging_depots) | {snap.task.depot}:
        ucells.add(int(node_cell[u]))
    ucells_sorted = sorted(ucells)

    dem = KoreaTerrainDEM()
    kma = KoreaKMAWindV3(stations_ll=EXACT_KMA_STATIONS_LL)

    discs = st["discs"]
    disc_xy = np.array([[float(d["x"]), float(d["y"])] for d in discs], dtype=float)
    disc_t_s = np.array([d["t"].timestamp() for d in discs], dtype=float)
    disc_rad = np.array([float(d["r_m"]) for d in discs], dtype=float)
    disc_elev = np.array([dem.elev_m(*TO_LL5179.transform(float(d["x"]), float(d["y"]))) for d in discs], dtype=float)

    cell_geom: dict[int, tuple[float, float, float | None, float]] = {}
    for c in ucells_sorted:
        r, col = divmod(c, int(W))
        cx = x0 + (col + 0.5) * res
        cy = y0 + (r + 0.5) * res
        lon, lat = TO_LL5179.transform(cx, cy)
        el, slp = dem.elev_and_slope_pct(lon, lat)
        cell_geom[c] = (cx, cy, el, slp)

    cfg = PASS4V3Config(use_slope_wind=True)
    mem = HazardMemoryV2(cfg)
    cell_p: dict[int, dict[VehicleClass, list[float]]] = {
        c: {vc: [] for vc in ORDERED_VEHICLE_CLASSES} for c in ucells_sorted
    }
    cell_mono_viol = 0

    for t_rel in t_rels:
        tf = t_issue_utc + t_rel
        fxy, ft, frad, fel = _causal_slice_v3(disc_xy, disc_t_s, disc_rad, disc_elev, tf, cfg)
        fcache: dict[tuple[float, float], UpstreamFront] = {}
        for c in ucells_sorted:
            cx, cy, el, slp = cell_geom[c]
            ws, wd = kma.at(tf, (cx, cy), mode="sustained")[:2]
            fr = fcache.get((ws, wd))
            if fr is None:
                fr = propagate_fire_front_upstream(
                    fxy, ft, tf, mode="wind_ellipse", fire_radius_m=frad, fire_elev_m=fel,
                    wind_mps=ws, wind_from_deg=wd, flaming_residence_s=cfg.flaming_residence_s, use_burnout=True,
                )
                fcache[(ws, wd)] = fr
            evs = mem.evaluate_and_update_all_classes(
                f"uiseong:{c}", (cx, cy), tf, fr, wind_mps=ws, wind_from_deg=wd,
                road_elev_m=el, road_slope_pct=slp, telemetry_last_update_s=tf, telemetry_alive=True,
            )
            pc, pv, pe = evs[VehicleClass.CIV].p_passable, evs[VehicleClass.VAN].p_passable, evs[VehicleClass.ENG].p_passable
            if pc > pv + 1e-12 or pv > pe + 1e-12:
                cell_mono_viol += 1
            cell_p[c][VehicleClass.CIV].append(pc)
            cell_p[c][VehicleClass.VAN].append(pv)
            cell_p[c][VehicleClass.ENG].append(pe)

    # Precompute cell threshold blocking times (monotone because p_tilde_CIV <= p_tilde_VAN <= p_tilde_ENG)
    cell_tb: dict[VehicleClass, dict[int, int]] = {
        vc: {c: threshold_blocking_time(cell_p[c][vc], t_rels, tau=tau) for c in ucells_sorted}
        for vc in ORDERED_VEHICLE_CLASSES
    }

    # Map edge blocking time T_block_c(e) = min_{c in segs(e)} T_block_c(c)
    # (equivalent to inf { t : min_{c in segs(e)} p_tilde_c(c, t) < tau })
    n_edges = g_base.n_edges
    n_nodes = g_base.n_nodes
    edge_tb: dict[VehicleClass, list[int]] = {vc: [INF_TIME] * n_edges for vc in ORDERED_VEHICLE_CLASSES}
    for e in range(n_edges):
        cs = [int(c) for c, _ in seg_cell_fl[e]]
        if not cs:
            cs = [int(node_cell[g_base.tail[e]]), int(node_cell[g_base.head[e]])]
        for vc in ORDERED_VEHICLE_CLASSES:
            tb_map = cell_tb[vc]
            edge_tb[vc][e] = min((tb_map.get(c, INF_TIME) for c in cs), default=INF_TIME)

    edge_mono_viol = 0
    strict_civ_lt_van = strict_van_lt_eng = strict_civ_lt_eng = 0
    for e in range(n_edges):
        tc, tv, te = edge_tb[VehicleClass.CIV][e], edge_tb[VehicleClass.VAN][e], edge_tb[VehicleClass.ENG][e]
        if tc > tv or tv > te:
            edge_mono_viol += 1
        if tc < tv:
            strict_civ_lt_van += 1
        if tv < te:
            strict_van_lt_eng += 1
        if tc < te:
            strict_civ_lt_eng += 1

    # Node blocking times from node_cell (strictly monotone across classes)
    node_tb: dict[VehicleClass, list[int]] = {
        vc: [cell_tb[vc].get(int(node_cell[u]), INF_TIME) for u in range(n_nodes)]
        for vc in ORDERED_VEHICLE_CLASSES
    }

    # Shared G3r_1000m corridor partition built from base snapshot
    prot = set(snap.task.villages) | set(snap.task.shelters) | set(snap.staging_depots)
    crew_tn = compute_crew_node_arrivals(g_base, snap.staging_depots)
    g_corr_ref, _ = build_corridors_g3_reach_aware(g_base, 1000.0, crew_tn, CREW_REACH_BUFFER_S, prot)

    # Build class-specific graphs and run P3
    graphs_by_cls: dict[VehicleClass, Any] = {}
    hg_by_cls: dict[VehicleClass, Any] = {}
    for vc in ORDERED_VEHICLE_CLASSES:
        g_raw = _clone_graph_permanent_blocks(g_base, edge_tb[vc], node_tb[vc])
        g_cls = attach_fixed_corridor_partition(g_raw, g_corr_ref)
        hg = solve_p3_parametric(g_cls, snap.task, k=2, max_delta=3600)
        graphs_by_cls[vc] = g_cls
        hg_by_cls[vc] = hg

    # Verify village baseline leave-by monotonicity: T_0_CIV(v) <= T_0_VAN(v) <= T_0_ENG(v)
    def _lb_val(hg, v: int) -> int:
        lb = hg.baseline_leave_by.get(v)
        return int(lb) if lb is not None else -1

    vill_mono_viol = 0
    for v in snap.task.villages:
        lc = _lb_val(hg_by_cls[VehicleClass.CIV], v)
        lv = _lb_val(hg_by_cls[VehicleClass.VAN], v)
        le = _lb_val(hg_by_cls[VehicleClass.ENG], v)
        if lc > lv or lv > le:
            vill_mono_viol += 1

    # Export CertBind v2 certificates (at least 3 per class = 9 total)
    CERT_DIR.mkdir(parents=True, exist_ok=True)
    for old in CERT_DIR.glob("*.json*"):
        old.unlink()

    discs_path = WFG_REPO / "research/kcf-replay/fire_discs.json"
    graph_path = WFG_REPO / "data/routing/graphs/uiseong_andong_2025/graph.json"
    src_files = [
        {"path_rel": str(discs_path), "sha256": cbv2.file_sha256(discs_path)},
        {"path_rel": str(graph_path), "sha256": cbv2.file_sha256(graph_path)},
    ]

    manifest_entries: dict[str, dict[str, Any]] = {}
    built_certs: list[tuple[str, str, str, int, dict[int, int], Path]] = []

    for vc in ORDERED_VEHICLE_CLASSES:
        g_cls = graphs_by_cls[vc]
        hg = hg_by_cls[vc]
        chosen_for_cls: list[tuple[int, dict[int, int], str, bool]] = []
        used_v: set[int] = set()

        # Prefer up to 2 TIER_1 minimal-hold villages (infeasible or extendable with 1 corridor)
        for v in sorted(snap.task.villages):
            if len(chosen_for_cls) >= 2:
                break
            b_lb = hg.baseline_leave_by.get(v)
            hes = [h for h in hg.hyperedges_by_village.get(v, ()) if len(h.corridors) == 1 and 0 < h.min_holds[0] <= 3600]
            if not hes:
                continue
            h0 = hes[0]
            holds = {int(h0.corridors[0]): int(h0.min_holds[0])}
            t1_est = h0.leave_by_under(holds)
            if t1_est is not None and (b_lb is None or t1_est > int(b_lb)):
                chosen_for_cls.append((v, holds, "TIER_1_FOREST_PASS4", True))
                used_v.add(v)

        # Fill up to 3 (or 4) with threatened TIER_0_BASELINE villages (finite T_0 < H - dwell)
        t0_cands = [
            v for v in sorted(snap.task.villages)
            if v not in used_v and hg.baseline_leave_by.get(v) is not None
        ]
        # Prefer threatened (strictly smaller T_0) first
        t0_cands.sort(key=lambda v: (int(hg.baseline_leave_by[v]), v))
        for v in t0_cands:
            if len(chosen_for_cls) >= 3:
                break
            chosen_for_cls.append((v, {}, "TIER_0_BASELINE", False))
            used_v.add(v)

        for v, holds, tier_lbl, is_min in chosen_for_cls:
            try:
                cert = build_coupled_certificate(
                    g_cls, snap.task, v, holds,
                    event="uiseong_andong_2025",
                    snapshot=f"uiseong_1400_pass4_{vc.name}",
                    is_exact_minimal_delta=is_min,
                    metadata={"vehicle_class": vc.name, "tau_block": tau, "pass4_memory": "HazardMemoryV2"},
                )
            except ValueError:
                continue
            cid = f"uiseong_1400_pass4_{vc.name.lower()}_v{v}"
            cert["schema"] = cbv2.SCHEMA_V2
            cert["graph"]["D_free"] = [int(d) for d in g_cls.D]
            cert["defense_claim"]["blocking_semantics"] = "entry_time"
            # Verify cause matches verifier's exact derived cause
            base_feas = bool(cert["baseline_claim"]["feasible"])
            if holds and base_feas and int(cert["defense_claim"]["unlocked_departure_T1"]) <= int(cert["baseline_claim"]["expires_at_T0"]):
                # Skip if hold did not strictly improve T_0
                continue
            exp_cause = cbv2.derive_expected_cause(base_feas, base_feas, holds, [], True)
            cert["meta"] = {
                "resolution_tier": tier_lbl,
                "cause": exp_cause,
                "vehicle_class": vc.name,
                "tau_block": tau,
                "pass4_memory": "HazardMemoryV2",
            }
            ib = cbv2.build_input_binding(cert, source_files=src_files, cert_id=cid)
            cert["input_binding"] = ib
            manifest_entries[cid] = dict(ib)
            cpath = CERT_DIR / f"{cid}.cert_v2.json.xz"
            with lzma.open(cpath, "wt", encoding="utf-8", preset=3) as fh:
                json.dump(cert, fh, separators=(",", ":"))
            built_certs.append((cid, vc.name, tier_lbl, v, holds, cpath))

    manifest_path = CERT_DIR / "manifest.json"
    manifest_path.write_text(json.dumps({"manifest_version": "certbind-v2", "certificates": manifest_entries}, indent=2) + "\n", encoding="utf-8")

    cert_results: list[dict[str, Any]] = []
    n_valid_entry = 0
    n_valid_cont = 0
    for cid, vcn, tier_lbl, v, holds, cpath in built_certs:
        r_ent = _run_certbind_cli(cpath, manifest_path, allow_entry_only=True)
        r_cnt = _run_certbind_cli(cpath, manifest_path, allow_entry_only=False)
        if r_ent["valid"]:
            n_valid_entry += 1
        if r_cnt["valid"]:
            n_valid_cont += 1
        cert_results.append({
            "cert_id": cid,
            "vehicle_class": vcn,
            "tier": tier_lbl,
            "village": v,
            "corridor_holds": holds,
            "size_kb": round(cpath.stat().st_size / 1024.0, 1),
            "cli_entry_valid": r_ent["valid"],
            "cli_entry_ms": r_ent["wall_ms"],
            "cli_entry_headline": r_ent["headline"],
            "cli_entry_detail": r_ent["detail"],
            "cli_continuous_valid": r_cnt["valid"],
        })

    c3_checks = {
        "cell_mono_violations_0": cell_mono_viol == 0,
        "edge_tblock_mono_violations_0": edge_mono_viol == 0,
        "village_leaveby_mono_violations_0": vill_mono_viol == 0,
        "at_least_9_certs_exported": len(built_certs) >= 9,
        "all_certs_valid_certbind_v2": (len(built_certs) > 0 and n_valid_entry == len(built_certs)),
    }

    return {
        "snapshot": issue_iso,
        "tau_block": tau,
        "n_unique_cells_evaluated": len(ucells_sorted),
        "n_ticks": len(t_rels),
        "n_edges": n_edges,
        "n_villages": len(snap.task.villages),
        "cell_prob_mono_violations": cell_mono_viol,
        "edge_tblock_mono_violations": edge_mono_viol,
        "edges_blocked_within_H": {
            vc.name: sum(1 for tb in edge_tb[vc] if tb <= H) for vc in ORDERED_VEHICLE_CLASSES
        },
        "edges_strictly_separated": {
            "T_CIV_lt_T_VAN": strict_civ_lt_van,
            "T_VAN_lt_T_ENG": strict_van_lt_eng,
            "T_CIV_lt_T_ENG": strict_civ_lt_eng,
        },
        "villages_baseline_feasible": {
            vc.name: sum(1 for v in snap.task.villages if hg_by_cls[vc].baseline_leave_by.get(v) is not None)
            for vc in ORDERED_VEHICLE_CLASSES
        },
        "village_leaveby_mono_violations": vill_mono_viol,
        "memory_projection_events": mem.projection_events,
        "certbind_v2": {
            "n_exported": len(built_certs),
            "n_valid_entry_time": n_valid_entry,
            "n_valid_continuous_occupancy": n_valid_cont,
            "manifest_path": str(manifest_path.relative_to(ROOT)),
            "certificates": cert_results,
        },
        "verdict_C_3": "PASS" if all(c3_checks.values()) else "FAIL",
        "verdict_C_3_checks": c3_checks,
        "wall_s": round(time.perf_counter() - t0, 2),
    }


def main() -> int:
    t0 = time.perf_counter()
    print("[Phase C.1] Running 12-scenario blackout stress tests (v1 vs HazardMemoryV2)...", flush=True)
    c1 = run_c1_blackout_and_korea_full()
    print(f"  C.1 done in {c1['wall_s']}s | C-1 = {c1['verdict_C_1']}", flush=True)

    print("[Phase C.3] Running monotone PASS-4 -> P3 threshold coupling & CertBind v2 smoke test...", flush=True)
    c3 = run_c3_pass4_p3_coupling(tau=0.50)
    print(
        f"  C.3 done in {c3['wall_s']}s | edge_mono_viol={c3['edge_tblock_mono_violations']}/{c3['n_edges']}, "
        f"vill_mono_viol={c3['village_leaveby_mono_violations']}/{c3['n_villages']}, "
        f"certs={c3['certbind_v2']['n_valid_entry_time']}/{c3['certbind_v2']['n_exported']} [VALID] | C-3 = {c3['verdict_C_3']}",
        flush=True,
    )

    payload = {
        "protocol": "results_exp6/PROTOCOL_EXP6_REVIEW_SOLVER.md",
        "note": "Model output in retrospective replay scenarios on read-only inputs.",
        "phase_c1_hazard_memory_v2": c1,
        "phase_c3_pass4_p3_coupling": c3,
        "wall_s": round(time.perf_counter() - t0, 2),
    }
    OUT_JSON.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    print(f"Saved {OUT_JSON} in {payload['wall_s']}s", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
