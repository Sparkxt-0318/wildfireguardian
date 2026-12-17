#!/usr/bin/env python3
"""Experiment 9 — Stage 1: Camp Fire 2018 Real-Data Traffic & Multi-Fire Grounding.

Replaces the frozen synthetic proxy (`pop_total=180.0`, hash-assigned 8-16 demand)
with official US Census Bureau ACS 5-year 2014-2018 + 2010 Decennial tract data
(plus 2020 Decennial post-fire reference only) via an opt-in overlay without
modifying `data_cache/` or frozen `src/data_loader.py` / `src/ctm_traffic.py`.

Runs:
  1. 12-point parallel hydrodynamic CTM calibration sweep:
       t_mob in {1800, 2700, 3600, 5400} s  x  occupancy in {1.8, 2.2, 2.6}
     for full 14-tract 147-origin footprint (67,967 ACS pop) and 11-tract
     Ridge/Concow sensitivity (136 origins, 51,403 ACS pop, excl. east Chico 9.xx),
     plus uncalibrated proxy baseline (26,460 pop, t_mob=3600, occ=2.2).
  2. Scoring against primary-source NIST TN 2252 & Supplement (July 2023)
     evacuation travel-time observations, speed-implied segments, and Table 18/19/20/25
     gridlock-onset milestones.
  3. PASS-4 v3 Legacy vs. G4 physical radiant-heat comparison on the 218 placed
     Camp Fire observations (195 blocked, 23 passable; strict 500 m / +/-60 min
     holdout) and 23 NIST TN 2252 burnover sites, using real Copernicus DEM GLO-30
     and cached Jarbo Gap / ERA5 wind.
  4. Time-dependent multi-trip fleet rescue comparison (proxy CTM vs. real-Census
     calibrated CTM, both on matched proxy pickup demand and real-Census pickup demand).

All outputs are written strictly under `data_exp9/camp_fire_2018/` and
`results_exp9/camp_fire_2018/summary.json`. All CTM, PASS-4, and fleet metrics are
model outputs on reconstructed timing in simulated scenarios.
"""
from __future__ import annotations

import json
import sys
import time
from collections import defaultdict
from pathlib import Path
from typing import Any

import numpy as np
from pyproj import Transformer
from scipy.spatial import cKDTree

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.run_exp6_pass4_v2 import CampWindLookup, load_camp_dataset  # noqa: E402
from scripts.run_exp6_pass4_v3 import CAMP_DEM_PATH, CampCopernicusDEM, _causal_slice_v3  # noqa: E402
from src.ctm_traffic import CTM_DT_S, TD_KNOT_STEP_S  # noqa: E402
from src.data_loader import load_camp_fire_snapshot  # noqa: E402
from src.exp9_common import (  # noqa: E402
    DATA_EXP9,
    MODEL_OUTPUT_DISCLAIMER,
    OCCUPANCY_GRID,
    RESULTS_EXP9,
    T_MOB_GRID_S,
    clone_snapshot_with_demand,
    evaluate_corridor_td_travel,
    http_get_bytes,
    nearest_node_xy,
    run_ctm_calibration_sweep,
    run_single_ctm_with_fleet,
    save_json,
    score_onset_benchmarks,
    score_travel_time_benchmarks,
    shortest_free_path,
    utc_now_iso,
)
from src.exp9_pass4_g4 import evaluate_pass4_v3_mode, summarize_pass4_pair  # noqa: E402
from src.fleet import FleetConfig  # noqa: E402
from src.pass4_v3 import PASS4V3Config, UpstreamFront, VehicleClass, propagate_fire_front_upstream  # noqa: E402
from src.real_demographics_us import (  # noqa: E402
    apply_census_overlay_to_snapshot,
    load_or_build_butte_camp_demographics,
)

TO_UTM10 = Transformer.from_crs(4326, 32610, always_xy=True)
TO_LL10 = Transformer.from_crs(32610, 4326, always_xy=True)

EAST_CHICO_TRACTS = frozenset({"06007000901", "06007000903", "06007000904"})
PEMS_D3_INDEX_URL = "https://pems.dot.ca.gov/feeds/D3/Data/5min/"


def probe_pems_d3() -> dict[str, Any]:
    """Check whether public Caltrans PeMS D3 exposes historical 2018-11-08 5-min data."""
    try:
        code, body, final_url = http_get_bytes(PEMS_D3_INDEX_URL, timeout_s=15.0)
        text = body.decode("utf-8", errors="ignore")
        has_2018 = "20181108" in text or "2018_11_08" in text
        return {
            "url": PEMS_D3_INDEX_URL,
            "final_url": final_url,
            "http_status": code,
            "historical_2018_11_08_available": has_2018,
            "note": (
                "Transitional PeMS public feed only lists rolling current-day 5-min files "
                "(e.g., 5minagg_20261217*.txt); historical 2018-11-08 SR-99/SR-70 data requires "
                "the full PeMS historical portal (https://pems.dot.ca.gov/)."
            )
            if not has_2018
            else "Historical 2018-11-08 file detected.",
        }
    except Exception as exc:
        return {
            "url": PEMS_D3_INDEX_URL,
            "http_status": None,
            "historical_2018_11_08_available": False,
            "error": str(exc)[:180],
        }


def build_camp_corridors(snap) -> tuple[dict[str, list[int]], dict[str, dict[str, Any]]]:
    """Resolve exact NIST TN 2252 egress arteries and timed segments on paradise_graph."""
    g = snap.graph
    by_name: dict[str, list[int]] = defaultdict(list)
    for e, nm in enumerate(g.edge_names or []):
        if nm:
            by_name[nm].append(g.tail[e])
            by_name[nm].append(g.head[e])
    by_name_u = {k: sorted(set(v)) for k, v in by_name.items()}

    def _jct(n1: str, n2: str) -> int:
        a = by_name_u[n1]
        b = by_name_u[n2]
        ax = np.array([g.node_xy[i] for i in a])
        bx = np.array([g.node_xy[i] for i in b])
        d, _ = cKDTree(bx).query(ax)
        return a[int(np.argmin(d))]

    def _ll(lon: float, lat: float) -> int:
        return nearest_node_xy(g.node_xy, TO_UTM10.transform(lon, lat))

    n_sky_clark = _jct("Skyway", "Clark Road")
    n_sky_neal = _jct("Skyway", "Neal Road")
    # Skyway at Chico edge / CA-99 (~39.7148, -121.8053)
    sky_nodes = [i for nm in ("Skyway", "Skyway Road") for i in by_name_u.get(nm, [])]
    n_sky_chico = min(sky_nodes, key=lambda i: g.node_xy[i][0])

    n_clark_wag = _jct("Clark Road", "Wagstaff Road")
    n_clark_dp = _jct("Clark Road", "Durham-Pentz Road")

    n_pentz_sky = _jct("Pentz Road", "Skyway")
    n_pentz_dp = _jct("Pentz Road", "Durham-Pentz Road")

    n_neal_wayland = _jct("Neal Road", "Wayland Road")
    # Neal Rd south end near CA-99 (39.6653, -121.7550)
    neal_nodes = by_name_u["Neal Road"]
    n_neal_99 = min(neal_nodes, key=lambda i: g.node_xy[i][0])

    n_bille_pentz = _jct("Bille Road", "Pentz Road")
    n_bille_clark = _jct("Bille Road", "Clark Road")
    n_bille_sky = _jct("Bille Road", "Skyway")
    n_ppd = _ll(-121.62405, 39.75379)  # Paradise Police Dept (Almond St), NIST TN 2252 sup p. 20/29

    # Butte College / Clark & Durham-Pentz area (~39.650, -121.648)
    n_butte_college = _jct("Clark Road", "Durham-Pentz Road")

    specs = [
        ("Skyway_full", n_sky_clark, n_sky_chico, ("skyway",), "Skyway/Clark Rd to Skyway at Chico (CA-99)"),
        ("Skyway_lower_Neal_to_Chico", n_sky_neal, n_sky_chico, ("skyway",), "Skyway/Neal Rd to Skyway at Chico (CA-99)"),
        ("Clark_Rd_full", n_clark_wag, n_clark_dp, ("clark",), "Clark Rd/Wagstaff Rd to Durham-Pentz Rd"),
        ("Pentz_Rd_full", n_pentz_sky, n_pentz_dp, ("pentz",), "Upper Pentz Rd/Skyway to Durham-Pentz Rd"),
        ("Pentz_to_ButteCollege", n_pentz_sky, n_butte_college, ("pentz", "durham-pentz", "clark"), "Upper Pentz Rd to Butte College / Clark-Durham-Pentz"),
        ("Neal_Rd_full", n_sky_neal, n_neal_99, ("neal",), "Skyway/Neal Rd to Neal Rd at CA-99"),
        ("Neal_Rd_Wayland_to_99", n_neal_wayland, n_neal_99, ("neal",), "Neal Rd/Wayland Rd to CA-99"),
        ("Clark_Wagstaff_to_Skyway_Neal_TD058", n_clark_wag, n_sky_neal, ("clark", "elliott", "skyway"), "B-Line Route 41 TD-058 (Clark/Wagstaff -> Elliott -> Skyway/Neal, ~6 km)"),
        ("Bille_Skyway_to_PPD_TD078", n_bille_sky, n_ppd, ("bille", "skyway", "almond"), "TD-078 (Bille/Skyway -> Almond St -> PPD)"),
        ("Bille_Pentz_to_Clark_TD042", n_bille_pentz, n_bille_clark, ("bille",), "TD-042 (Bille Rd Pentz -> Clark)"),
    ]
    paths: dict[str, list[int]] = {}
    meta: dict[str, dict[str, Any]] = {}
    for name, src, dst, prefs, desc in specs:
        edges, t_free, len_m = shortest_free_path(g, src, dst, preferred_name_substrs=prefs, off_name_penalty=2.5)
        paths[name] = edges
        meta[name] = {
            "description": desc,
            "src_node": src,
            "dst_node": dst,
            "n_edges": len(edges),
            "length_km": round(len_m / 1000.0, 3),
            "length_mi": round(len_m / 1609.344, 3),
            "free_flow_min": round(t_free / 60.0, 2),
        }
    return paths, meta


def build_nist_benchmarks(corr_meta: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """Primary-source NIST TN 2252 & Supplement (July 2023) benchmark records."""
    neal_way_mi = corr_meta["Neal_Rd_Wayland_to_99"]["length_mi"]
    # Table 25 (main PDF p. 144): 12:15-13:00 heavy traffic on Neal Rd moving ~10 mi/h to CA-99
    neal_10mph_min = round((neal_way_mi / 10.0) * 60.0, 1) if neal_way_mi > 0 else None

    travel_time_benchmarks = [
        {
            "corridor": "Clark_Wagstaff_to_Skyway_Neal_TD058",
            "observed_travel_min": 120.0,
            "observed_range_min": [120.0, 120.0],
            "kind": "direct_timed_trip",
            "time_pst": "09:00-11:00+",
            "source": "NIST TN 2252 sup (July 2023), Appendix J, PDF p. 283 (TD-058): B-Line Route 41 bus took 2 hours for 6 km (3.7 mi) from Clark/Wagstaff via Elliott to Skyway/Neal.",
        },
        {
            "corridor": "Bille_Skyway_to_PPD_TD078",
            "observed_travel_min": 60.0,
            "observed_range_min": [60.0, 60.0],
            "observed_normal_min": 5.0,
            "kind": "direct_timed_trip",
            "time_pst": "08:45",
            "source": "NIST TN 2252 sup (July 2023), Appendix A, PDF p. 29 (TD-078): Bille Rd to Skyway to Almond St to PPD; normally 5 min, took 1 hour.",
        },
        {
            "corridor": "Bille_Pentz_to_Clark_TD042",
            "observed_travel_min": 30.0,
            "observed_range_min": [30.0, 45.0],
            "kind": "direct_timed_trip",
            "time_pst": "09:15",
            "source": "NIST TN 2252 sup (July 2023), Appendix A, PDF p. 39 (TD-042): Bille Rd to Clark Rd took 30 minutes (Table 22 p. 139 also reports <= 2 mi/h 09:00-09:30).",
        },
        {
            "corridor": "Neal_Rd_Wayland_to_99",
            "observed_travel_min": neal_10mph_min,
            "observed_speed_mph": 10.0,
            "kind": "speed_implied_moving_time",
            "time_pst": "12:15-13:00",
            "source": (
                f"NIST TN 2252 (July 2023), Table 25, PDF p. 144: Neal Rd heavy traffic moving ~10 mi/h to CA-99 "
                f"(after 11:30-12:30 standstill); length {neal_way_mi:.2f} mi / 10 mi/h = {neal_10mph_min} min moving time."
            ),
        },
        {
            "corridor": "Skyway_lower_Neal_to_Chico",
            "observed_travel_min": 60.0,
            "observed_range_min": [45.0, 60.0],
            "kind": "contraflow_egress_interval",
            "time_pst": "11:30-12:30",
            "source": "NIST TN 2252 sup (July 2023), Appendix J, PDF p. 283 (TD-058): B-Line Route 41 evacuated Paradise via Skyway contraflow between 11:30 and 12:30 (~60 min time interval; note contraflow active).",
        },
    ]

    # Gridlock onset relative to 08:00 PST (t = 0)
    onset_benchmarks = [
        {
            "corridor": "Pentz_Rd_full",
            "observed_onset_pst": "08:15",
            "observed_onset_min_since_start": 15.0,
            "observed_fire_block_pst": "08:45",
            "source": "NIST TN 2252 (July 2023), Table 18, PDF p. 130: first gridlocks at Wagstaff Rd at 08:15; burnover/blocked 08:45-09:30.",
        },
        {
            "corridor": "Clark_Rd_full",
            "observed_onset_pst": "08:15",
            "observed_onset_min_since_start": 15.0,
            "observed_fire_block_pst": "10:15",
            "source": "NIST TN 2252 (July 2023), Table 19, PDF p. 133: locally gridlocked 08:15-08:45; blocked at American Way 10:15.",
        },
        {
            "corridor": "Skyway_full",
            "observed_onset_pst": "08:30",
            "observed_onset_min_since_start": 30.0,
            "observed_fire_block_pst": "08:30",
            "source": "NIST TN 2252 (July 2023), Table 20, PDF p. 135: gridlocked at Clark Rd at 08:30; extensive gridlock 09:30; lower Skyway burnover 10:15.",
        },
        {
            "corridor": "Neal_Rd_full",
            "observed_onset_pst": "11:00",
            "observed_onset_min_since_start": 180.0,
            "observed_fire_block_pst": "12:30",
            "source": "NIST TN 2252 (July 2023), Table 25, PDF p. 144: light until 09:30, building 10:00, gridlocked 11:00 (diverted from Skyway), standstill 11:30-12:30, burnover 12:30.",
        },
    ]

    free_flow_check = {
        "corridor": "Pentz_to_ButteCollege",
        "observed_normal_min": 22.0,
        "graph_free_flow_min": corr_meta["Pentz_to_ButteCollege"]["free_flow_min"],
        "source": "NIST TN 2252 (July 2023), PDF p. 103: ~22 min normal travel time from upper Pentz Rd to Butte College off Durham-Pentz Rd.",
    }

    pems_appendix_g = {
        "source": "NIST TN 2252 sup (July 2023), Appendix G, PDF pp. 163-166 (4 Caltrans PeMS VDS on CA-99 near Skyway)",
        "emergency_full_block_times_pst": {"CA-70": "07:45", "CA-191_Clark_Rd": "08:45"},
        "ca99_sb_mainline": "Normal through 08:00; occupancy rise & speed drop after 08:00; sustained surge 08:00-09:30 and 10:30-12:30; low flow 13:00-15:00.",
        "ca99_nb_mainline": "Normal through 10:00; sharp slowdown/zero-flow interval ending 14:20 (~40% typical afternoon volume after).",
        "skyway_to_ca99_nb_onramp": "Flow drop after 08:00 and 10:30; zero measured flow 12:30-14:20; resumed 14:20.",
        "ca99_sb_to_skyway_offramp": "Elevated 08:00-09:00; CHP requested block at 10:00, apparent block at 10:30.",
    }

    nist_table56_acs = {
        "source": "NIST TN 2252 (July 2023), Table 56, PDF p. 238 (ACS 2014-2018 5-year CDP totals)",
        "paradise_cdp": 26543,
        "magalia_cdp": 12671,
        "concow_cdp": 743,
        "sum_three_cdps": 39957,
    }

    return {
        "travel_time_benchmarks": travel_time_benchmarks,
        "onset_benchmarks": onset_benchmarks,
        "free_flow_check": free_flow_check,
        "pems_appendix_g_summary": pems_appendix_g,
        "nist_table56_acs_cdp_ref": nist_table56_acs,
    }


def run_pass4_camp_comparison() -> dict[str, Any]:
    """Compare PASS-4 v3 Legacy vs. G4 on 218 placed Camp Fire observations & 23 burnovers."""
    camp = load_camp_dataset()
    wind = CampWindLookup()
    dem = CampCopernicusDEM(CAMP_DEM_PATH)
    rows = camp["placed_rows"]
    fire_xy = camp["fire_strict_xy"]
    fire_t_s = camp["fire_strict_t_s"]
    fire_elev = dem.elev_array_utm(fire_xy)

    placed_elev = []
    placed_slope = []
    for r in rows:
        el, slp = dem.elev_and_slope_pct_utm(r["x"], r["y"])
        placed_elev.append(el)
        placed_slope.append(slp)

    cfg = PASS4V3Config(use_slope_wind=True)
    mode_results: dict[str, Any] = {}

    for up_mode in ("wind_ellipse", "none"):
        front_cache: dict[float, UpstreamFront] = {}

        def _get_front(t_s: float) -> UpstreamFront:
            if t_s not in front_cache:
                ws, wd = wind.at(t_s)
                fxy, ft, fr, fe = _causal_slice_v3(fire_xy, fire_t_s, None, fire_elev, t_s, cfg)
                front_cache[t_s] = propagate_fire_front_upstream(
                    fxy, ft, t_s, mode=up_mode, fire_radius_m=fr, fire_elev_m=fe,
                    wind_mps=ws, wind_from_deg=wd,
                    flaming_residence_s=cfg.flaming_residence_s, use_burnout=cfg.use_burnout,
                )
            return front_cache[t_s]

        records: list[dict[str, Any]] = []
        mono_viol_leg = 0
        mono_viol_g4 = 0
        for idx_r, r in enumerate(rows):
            t_s = r["t_s"]
            ws, wd = wind.at(t_s)
            fr = _get_front(t_s)
            p_leg = {}
            p_g4 = {}
            for vc in (VehicleClass.CIV, VehicleClass.VAN, VehicleClass.ENG):
                ev_l = evaluate_pass4_v3_mode(
                    road_xy=(r["x"], r["y"]), t_eval_s=t_s, front=fr, mode="legacy",
                    wind_mps=ws, wind_from_deg=wd, vehicle_class=vc,
                    road_elev_m=placed_elev[idx_r], road_slope_pct=placed_slope[idx_r],
                    base_cfg=cfg,
                )
                ev_g = evaluate_pass4_v3_mode(
                    road_xy=(r["x"], r["y"]), t_eval_s=t_s, front=fr, mode="g4",
                    wind_mps=ws, wind_from_deg=wd, vehicle_class=vc,
                    road_elev_m=placed_elev[idx_r], road_slope_pct=placed_slope[idx_r],
                    base_cfg=cfg,
                )
                p_leg[vc.name] = ev_l.p_passable
                p_g4[vc.name] = ev_g.p_passable
                records.append({
                    "obs_id": r["obs_id"],
                    "time": f"{r['day']} {r['time']}",
                    "vehicle_class": vc.name,
                    "label_blocked": not r["is_passable"],
                    "legacy_blocked": ev_l.blocked,
                    "legacy_p_passable": ev_l.p_passable,
                    "legacy_human_review": ev_l.requires_human_review,
                    "g4_blocked": ev_g.blocked,
                    "g4_p_passable": ev_g.p_passable,
                    "g4_human_review": ev_g.requires_human_review,
                    "legacy_q_rad": ev_l.radiant_flux_kw_m2,
                    "g4_q_rad": ev_g.radiant_flux_kw_m2,
                })
            if p_leg["CIV"] > p_leg["VAN"] + 1e-12 or p_leg["VAN"] > p_leg["ENG"] + 1e-12:
                mono_viol_leg += 1
            if p_g4["CIV"] > p_g4["VAN"] + 1e-12 or p_g4["VAN"] > p_g4["ENG"] + 1e-12:
                mono_viol_g4 += 1

        summ = summarize_pass4_pair(records)
        summ["monotonicity_violations"] = {"legacy": mono_viol_leg, "g4": mono_viol_g4}
        mode_results[up_mode] = summ

    # 23 NIST TN 2252 burnover sites (CIV)
    bo_leg_hits = 0
    bo_g4_hits = 0
    bo_g4_avoid = 0
    bo_n = len(camp["burnovers"])
    for bo in camp["burnovers"]:
        t_s = float(bo["t0_s"])
        ws, wd = wind.at(t_s)
        el, slp = dem.elev_and_slope_pct_utm(bo["xy"][0], bo["xy"][1])
        fe = dem.elev_array_utm(bo["fire_xy"])
        fxy, ft, fr_arr, fe_arr = _causal_slice_v3(bo["fire_xy"], bo["fire_t_s"], None, fe, t_s, cfg)
        front = propagate_fire_front_upstream(
            fxy, ft, t_s, mode="wind_ellipse", fire_radius_m=fr_arr, fire_elev_m=fe_arr,
            wind_mps=ws, wind_from_deg=wd,
            flaming_residence_s=cfg.flaming_residence_s, use_burnout=cfg.use_burnout,
        )
        ev_l = evaluate_pass4_v3_mode(
            road_xy=bo["xy"], t_eval_s=t_s, front=front, mode="legacy",
            wind_mps=ws, wind_from_deg=wd, vehicle_class=VehicleClass.CIV,
            road_elev_m=el, road_slope_pct=slp, base_cfg=cfg,
        )
        ev_g = evaluate_pass4_v3_mode(
            road_xy=bo["xy"], t_eval_s=t_s, front=front, mode="g4",
            wind_mps=ws, wind_from_deg=wd, vehicle_class=VehicleClass.CIV,
            road_elev_m=el, road_slope_pct=slp, base_cfg=cfg,
        )
        bo_leg_hits += int(ev_l.blocked)
        bo_g4_hits += int(ev_g.blocked)
        bo_g4_avoid += int((not ev_g.blocked) and ev_g.p_passable < 0.70)

    primary = mode_results["wind_ellipse"]
    return {
        "upstream_mode_primary": "wind_ellipse",
        "legacy": primary["legacy"],
        "g4_physical": primary["g4_physical"],
        "deltas": primary["deltas"],
        "monotonicity_violations": primary["monotonicity_violations"],
        "sensitivity_upstream_none": mode_results["none"],
        "burnovers_23_civ": {
            "n_burnovers": bo_n,
            "legacy_blocked": bo_leg_hits,
            "g4_blocked": bo_g4_hits,
            "g4_additional_avoid_band": bo_g4_avoid,
        },
        "by_corridor_or_event": [],
        "notes": (
            "Evaluated on 218 placed NIST/kcf-camp road-state observations (195 blocked, 23 passable) "
            "under strict 500 m / +/-60 min holdout with real Copernicus DEM GLO-30 (~90 m) and "
            "cached Jarbo Gap/ERA5 wind. G4 uses Q_CRIT={CIV:2.5, VAN:7.0, ENG:12.5} kW/m^2, "
            "AS 3959 tilted-wide flame flux, and [0.50, 0.70) asymmetric avoidance/human review band."
        ),
    }


def main() -> None:
    t_start = time.perf_counter()
    print("[Stage 1] Camp Fire 2018 — loading real Census demographics...")
    demo = load_or_build_butte_camp_demographics(ROOT / "data_cache/paradise_meta.json")
    mapping = demo["mapping_2018_acs"]
    totals = mapping["totals"]
    pems_probe = probe_pems_d3()
    print(f"  Census matched: {mapping['n_origins_matched']}/{mapping['n_origins_input']} origins across "
          f"{mapping['n_occupied_tracts']} tracts; ACS 2014-2018 pop={totals['pop_total']:.0f}, "
          f"65+={totals['elderly_65_plus']:.0f}, disab={totals['disability_pop']:.0f}, "
          f"zero_veh={totals['zero_vehicle_households']:.0f}/{totals['occupied_households']:.0f}, "
          f"cons_err={totals['conservation_rel_err']:.2e}")
    print(f"  PeMS D3 probe: HTTP {pems_probe.get('http_status')}, hist_2018={pems_probe.get('historical_2018_11_08_available')}")

    print("[Stage 1] Loading frozen Camp Fire 08:00 PST snapshot (read-only)...")
    snap_proxy = load_camp_fire_snapshot("08:00", H=8 * 3600, tau_load=600)
    proxy_vpop = {nid: float(vm.pop_total) for nid, vm in snap_proxy.village_meta.items()}
    proxy_total_pop = sum(proxy_vpop.values())
    proxy_total_dem = sum(int(vm.demand_residents) for vm in snap_proxy.village_meta.values())

    # Full 14-tract opt-in overlay (all 147 origins, exact conservation)
    snap_real, real_vpop = apply_census_overlay_to_snapshot(snap_proxy, mapping)

    # 11-tract Ridge+Concow sensitivity (exclude east Chico tracts 9.01, 9.03, 9.04)
    po = mapping["per_origin"]
    ridge_pop_by_pid = {
        pid: (0.0 if row["geoid"] in EAST_CHICO_TRACTS else float(row["pop_total"]))
        for pid, row in po.items()
    }
    ridge_vpop = {
        nid: float(ridge_pop_by_pid.get(vm.place_id, 0.0))
        for nid, vm in snap_proxy.village_meta.items()
    }
    ridge_total_pop = sum(ridge_vpop.values())

    # Keep only CTM shelters outside Paradise fire ridge? No: use exact frozen snap.task.shelters
    corridor_paths, corr_meta = build_camp_corridors(snap_proxy)
    benchmarks = build_nist_benchmarks(corr_meta)
    save_json(
        DATA_EXP9 / "camp_fire_2018/nist_tn2252_benchmarks.json",
        {
            "generated_utc": utc_now_iso(),
            "corridors": corr_meta,
            "benchmarks": benchmarks,
        },
    )
    print(f"  Corridors built: {len(corridor_paths)}; "
          f"Pentz->ButteCollege free-flow={corr_meta['Pentz_to_ButteCollege']['free_flow_min']} min "
          f"(NIST TN 2252 p.103 normal=22.0 min)")

    # Proxy baseline (t_mob=3600, occ=2.2)
    print("[Stage 1] Running uncalibrated proxy baseline CTM...")
    proxy_res_list = run_ctm_calibration_sweep(
        snap_proxy, proxy_vpop, corridor_paths, t_mob_grid=(3600,), occ_grid=(2.2,), max_workers=1
    )
    proxy_run = proxy_res_list[0]
    proxy_run["travel_time_score"] = score_travel_time_benchmarks(
        proxy_run["corridors"], benchmarks["travel_time_benchmarks"]
    )
    proxy_run["onset_score"] = score_onset_benchmarks(
        proxy_run["corridors"], benchmarks["onset_benchmarks"]
    )

    # 12-point real-Census calibration sweep (full 147 origins)
    print("[Stage 1] Running 12-point parallel CTM calibration sweep (real ACS 2014-2018, 14 tracts)...")
    sweep_full = run_ctm_calibration_sweep(
        snap_real, real_vpop, corridor_paths, t_mob_grid=T_MOB_GRID_S, occ_grid=OCCUPANCY_GRID
    )
    for row in sweep_full:
        row["travel_time_score"] = score_travel_time_benchmarks(
            row["corridors"], benchmarks["travel_time_benchmarks"]
        )
        row["onset_score"] = score_onset_benchmarks(
            row["corridors"], benchmarks["onset_benchmarks"]
        )

    # 12-point sensitivity sweep (11 Ridge+Concow tracts, excl. east Chico 9.xx)
    print("[Stage 1] Running 12-point parallel CTM calibration sweep (Ridge+Concow 11 tracts sensitivity)...")
    sweep_ridge = run_ctm_calibration_sweep(
        snap_real, ridge_vpop, corridor_paths, t_mob_grid=T_MOB_GRID_S, occ_grid=OCCUPANCY_GRID
    )
    for row in sweep_ridge:
        row["travel_time_score"] = score_travel_time_benchmarks(
            row["corridors"], benchmarks["travel_time_benchmarks"]
        )
        row["onset_score"] = score_onset_benchmarks(
            row["corridors"], benchmarks["onset_benchmarks"]
        )

    def _pick_best(rows_sw: list[dict[str, Any]]) -> dict[str, Any]:
        return min(
            rows_sw,
            key=lambda r: (
                r["travel_time_score"]["rmse_min"] if r["travel_time_score"]["rmse_min"] is not None else 1e9,
                r["travel_time_score"]["mae_min"] if r["travel_time_score"]["mae_min"] is not None else 1e9,
                abs(r["t_mob_s"] - 3600) + 1000 * abs(r["occupancy"] - 2.2),
            ),
        )

    best_full = _pick_best(sweep_full)
    best_ridge = _pick_best(sweep_ridge)

    print(f"  Proxy  (t_mob=3600, occ=2.2): veh={proxy_run['total_demand_vehicles']:.0f}, "
          f"peak_q={proxy_run['peak_network_queue_vehicles']:.0f}, "
          f"TT RMSE={proxy_run['travel_time_score']['rmse_min']} min, "
          f"MAE={proxy_run['travel_time_score']['mae_min']} min, "
          f"mass_err={proxy_run['max_mass_conservation_rel_err']:.2e}")
    print(f"  Real14 best (t_mob={best_full['t_mob_s']}, occ={best_full['occupancy']}): "
          f"veh={best_full['total_demand_vehicles']:.0f}, "
          f"peak_q={best_full['peak_network_queue_vehicles']:.0f}, "
          f"TT RMSE={best_full['travel_time_score']['rmse_min']} min, "
          f"MAE={best_full['travel_time_score']['mae_min']} min, "
          f"mass_err={best_full['max_mass_conservation_rel_err']:.2e}")
    print(f"  Ridge11 best (t_mob={best_ridge['t_mob_s']}, occ={best_ridge['occupancy']}): "
          f"veh={best_ridge['total_demand_vehicles']:.0f}, "
          f"peak_q={best_ridge['peak_network_queue_vehicles']:.0f}, "
          f"TT RMSE={best_ridge['travel_time_score']['rmse_min']} min, "
          f"MAE={best_ridge['travel_time_score']['mae_min']} min")

    # Fleet rescue comparison (proxy CTM vs real-calibrated CTM)
    print("[Stage 1] Running fleet rescue comparison (F=4, C_van=8, tau_load=600)...")
    fcfg = FleetConfig(F=4, C_van=8, tau_load=600, shelter_constrained=False, K=0)
    _, fl_proxy = run_single_ctm_with_fleet(snap_proxy, proxy_vpop, t_mob_s=3600, occupancy=2.2, fleet_cfg=fcfg)
    # Isolate pure traffic-congestion effect: same proxy pickup demand, routed on real-calibrated CTM
    _, fl_real_cong_only = run_single_ctm_with_fleet(
        snap_proxy, real_vpop, t_mob_s=best_full["t_mob_s"], occupancy=best_full["occupancy"], fleet_cfg=fcfg
    )
    # Joint effect: real-Census pickup demand routed on real-calibrated CTM
    _, fl_real_joint = run_single_ctm_with_fleet(
        snap_real, real_vpop, t_mob_s=best_full["t_mob_s"], occupancy=best_full["occupancy"], fleet_cfg=fcfg
    )
    # Ridge11 sensitivity
    _, fl_ridge_cong_only = run_single_ctm_with_fleet(
        snap_proxy, ridge_vpop, t_mob_s=best_ridge["t_mob_s"], occupancy=best_ridge["occupancy"], fleet_cfg=fcfg
    )
    print(f"  Fleet proxy={fl_proxy['residents_transported']}/{fl_proxy['total_demand_residents']} "
          f"({fl_proxy['trips_completed']} trips, {fl_proxy['fleet_wall_s']}s) | "
          f"real_cong_only={fl_real_cong_only['residents_transported']} | "
          f"real_joint={fl_real_joint['residents_transported']}/{fl_real_joint['total_demand_residents']}")

    # PASS-4 v3 Legacy vs G4
    print("[Stage 1] Running PASS-4 v3 Legacy vs. G4 comparison on 218 placed observations...")
    pass4_cmp = run_pass4_camp_comparison()
    print(f"  PASS-4 CIV (wind_ellipse): legacy TP={pass4_cmp['legacy']['CIV']['tp']}/195 "
          f"TN={pass4_cmp['legacy']['CIV']['tn']}/23 | "
          f"G4 TP={pass4_cmp['g4_physical']['CIV']['tp']}/195 "
          f"TN={pass4_cmp['g4_physical']['CIV']['tn']}/23 "
          f"(flips O->B={pass4_cmp['deltas']['CIV']['flips_open_to_blocked']}, "
          f"avoid_band={pass4_cmp['g4_physical']['CIV']['avoid_band_050_070_count']})")

    all_runs = [proxy_run] + sweep_full + sweep_ridge
    max_mass_err = max(float(r["max_mass_conservation_rel_err"]) for r in all_runs)
    all_fifo = all(bool(r["strict_fifo_ok"]) for r in all_runs)

    # Strip per-15m series from non-best sweep rows to keep summary.json concise & readable
    def _compact_sweep(rows_sw: list[dict[str, Any]], best_r: dict[str, Any]) -> list[dict[str, Any]]:
        out = []
        for r in rows_sw:
            is_best = (r["t_mob_s"] == best_r["t_mob_s"] and r["occupancy"] == best_r["occupancy"])
            rc = {k: v for k, v in r.items() if k != "corridors"}
            rc["corridors"] = {
                cn: ({ck: cv for ck, cv in cv_d.items() if is_best or ck != "series_15m"})
                for cn, cv_d in r["corridors"].items()
            }
            out.append(rc)
        return out

    summary = {
        "schema_version": "exp9.v1",
        "fire_id": "camp_fire_2018",
        "display_name": "Camp Fire 2018 (Paradise / Magalia / Concow, CA)",
        "region": "CA",
        "event_date_local": "2018-11-08",
        "local_tz": "America/Los_Angeles (PST, UTC-8)",
        "generated_utc": utc_now_iso(),
        "wall_s": round(time.perf_counter() - t_start, 2),
        "model_output_disclaimer": MODEL_OUTPUT_DISCLAIMER,
        "data_provenance": {
            "real_inputs": [
                "US Census Bureau ACS 5-Year 2014-2018 Summary File (www2.census.gov, Butte County FIPS 06007: B01001, B18101, B25044)",
                "US Census Bureau 2010 & 2020 Decennial POP100/HU100 (TIGERweb) + Cartographic Boundary tract polygons (cb_2018/2020_06_tract_500k.zip)",
                "NIST TN 2135 fire-progression RBF arrival field (data_cache/paradise_arrival.npz, read-only)",
                "NIST TN 2252 & Supplement (July 2023) traffic progression tables, Appendix A/J timed evacuation trips, Appendix G Caltrans PeMS CA-99 summary, and Table 56 ACS CDP totals",
                "218 placed Camp Fire road-state observations (195 blocked, 23 passable) & 23 burnovers (kcf-camp, read-only)",
                "Copernicus DEM GLO-30 (~90 m, camp_2018_dem.npz, read-only)",
                "Jarbo Gap / ERA5 wind series (rlf_camp_2018.json, read-only)",
                "Overture/OSM Paradise road graph (data_cache/paradise_graph.json, read-only)",
            ],
            "proxy_or_modeled_inputs": [
                "Equal within-tract split (1/m_t) from Census tract totals to the 147 origin clusters (exact conservation)",
                "Assisted-pickup resident demand derived parametrically from real zero-vehicle rate, 65+ count, and disability count",
                "CTM lane counts, saturation flow, logistic S-curve departure wave, and 7.5x crawl-speed cap (frozen src/ctm_traffic.py)",
                "Multi-route 75%/25% civilian assignment to unburned shelters in paradise_meta.json",
            ],
            "gated_or_missing_in_needs": [
                "CENSUS_API_KEY for api.census.gov JSON endpoint (redirected to missing_key.html; fetched via official keyless www2.census.gov bulk archive)",
                "Caltrans PeMS historical 2018-11-08 5-min raw CSV for District 3 SR-99/SR-70 (transitional public feed is rolling current-day only; Appendix G summary from NIST TN 2252 used instead)",
            ],
            "probes": {
                "api_census_gov": demo["api_census_gov_probe"],
                "caltrans_pems_d3": pems_probe,
            },
            "files": [
                "data_exp9/camp_fire_2018/butte_camp_demographics_mapped.json",
                "data_exp9/camp_fire_2018/acs2018_5yr_ca_007_tracts.json",
                "data_exp9/camp_fire_2018/butte_tracts_2010_tigerweb.geojson",
                "data_exp9/camp_fire_2018/nist_tn2252_benchmarks.json",
            ],
        },
        "network_stats": {
            "n_nodes": int(snap_proxy.graph.n_nodes),
            "n_edges": int(snap_proxy.graph.n_edges),
            "crs": "EPSG:32610",
            "n_origins": int(len(snap_proxy.village_meta)),
            "n_shelters": int(len(snap_proxy.task.shelters)),
            "key_corridors_found": list(corridor_paths.keys()),
            "corridor_geometry": corr_meta,
        },
        "demographics": {
            "source": demo["acs2018_source"],
            "is_real_data": True,
            "proxy_total_pop": round(proxy_total_pop, 2),
            "proxy_assisted_pickup_demand": int(proxy_total_dem),
            "real_total_pop": round(float(totals["pop_total"]), 2),
            "elderly_65_plus": round(float(totals["elderly_65_plus"]), 2),
            "disability_pop": round(float(totals["disability_pop"]), 2),
            "zero_vehicle_households": round(float(totals["zero_vehicle_households"]), 2),
            "occupied_households": round(float(totals["occupied_households"]), 2),
            "decennial_2010_pop100": int(totals["decennial_pop100"]),
            "postfire_2020_decennial_pop100_ref": int(demo["postfire_2020_decennial_ref"]["pop100_total"]),
            "assisted_pickup_demand_residents": int(totals["assisted_pickup_demand_residents"]),
            "conservation_rel_err": float(totals["conservation_rel_err"]),
            "details": {
                "n_origins_matched": int(mapping["n_origins_matched"]),
                "n_origins_unmatched": int(mapping["n_origins_unmatched"]),
                "n_nearest_fallbacks": int(len(mapping["nearest_fallbacks"])),
                "n_occupied_tracts_all": int(mapping["n_occupied_tracts"]),
                "butte_county_acs2018_totals": demo["acs2018_county_totals"],
                "ridge_concow_11_tracts_sensitivity": {
                    "excluded_tracts": sorted(EAST_CHICO_TRACTS),
                    "excluded_origins_count": 147 - sum(1 for v in ridge_vpop.values() if v > 0),
                    "n_origins": sum(1 for v in ridge_vpop.values() if v > 0),
                    "real_total_pop": round(ridge_total_pop, 2),
                    "note": "Excludes 3 east Chico tracts (11 origins with fire_arrival_s=None) for direct comparison with Ridge/Concow evacuation zone.",
                },
                "nist_table56_acs_cdp_ref": benchmarks["nist_table56_acs_cdp_ref"],
                "occupied_tracts": mapping["occupied_tracts"],
            },
        },
        "ctm_calibration": {
            "snapshot_label": "2018-11-08 08:00 PST (H = 8 h, through 16:00 PST)",
            "horizon_s": 8 * 3600,
            "dt_s": CTM_DT_S,
            "knot_step_s": TD_KNOT_STEP_S,
            "max_mass_conservation_rel_err_all": float(max_mass_err),
            "all_strictly_fifo": bool(all_fifo),
            "free_flow_sanity_check": benchmarks["free_flow_check"],
            "proxy_baseline": proxy_run,
            "sweep": _compact_sweep(sweep_full, best_full),
            "best_config": {
                "t_mob_s": best_full["t_mob_s"],
                "occupancy": best_full["occupancy"],
                "total_demand_vehicles": best_full["total_demand_vehicles"],
                "peak_network_queue_vehicles": best_full["peak_network_queue_vehicles"],
                "fire_stranded_vehicles": best_full["fire_stranded_vehicles"],
                "max_travel_time_multiplier": best_full["max_travel_time_multiplier"],
                "max_mass_conservation_rel_err": best_full["max_mass_conservation_rel_err"],
                "travel_time_score": best_full["travel_time_score"],
                "onset_score": best_full["onset_score"],
            },
            "ridge_11_tracts_sensitivity": {
                "best_config": {
                    "t_mob_s": best_ridge["t_mob_s"],
                    "occupancy": best_ridge["occupancy"],
                    "total_demand_vehicles": best_ridge["total_demand_vehicles"],
                    "peak_network_queue_vehicles": best_ridge["peak_network_queue_vehicles"],
                    "travel_time_score": best_ridge["travel_time_score"],
                    "onset_score": best_ridge["onset_score"],
                },
                "sweep_scores": [
                    {
                        "t_mob_s": r["t_mob_s"],
                        "occupancy": r["occupancy"],
                        "total_demand_vehicles": r["total_demand_vehicles"],
                        "peak_network_queue_vehicles": r["peak_network_queue_vehicles"],
                        "rmse_min": r["travel_time_score"]["rmse_min"],
                        "mae_min": r["travel_time_score"]["mae_min"],
                        "onset_mae_min": r["onset_score"]["mae_min"],
                    }
                    for r in sweep_ridge
                ],
            },
            "benchmark_metric_type": "nist_tn2252_travel_time_and_gridlock_onset",
            "benchmarks": benchmarks["travel_time_benchmarks"],
            "onset_benchmarks": benchmarks["onset_benchmarks"],
            "pems_appendix_g_summary": benchmarks["pems_appendix_g_summary"],
        },
        "fleet_comparison": {
            "executed": True,
            "config": {"F": 4, "C_van": 8, "tau_load": 600, "shelter_constrained": False, "K": 0},
            "proxy_ctm": fl_proxy,
            "real_calibrated_ctm_proxy_demand": fl_real_cong_only,
            "real_calibrated_ctm": fl_real_joint,
            "ridge11_calibrated_ctm_proxy_demand": fl_ridge_cong_only,
            "notes": (
                "`real_calibrated_ctm_proxy_demand` isolates the pure CTM congestion shift using "
                "identical proxy pickup demand; `real_calibrated_ctm` combines real-Census CTM "
                "congestion with real-Census assisted-pickup demand."
            ),
        },
        "pass4_v3_comparison": pass4_cmp,
        "limitations": [
            "Frozen src/ctm_traffic.py enforces MAX_CTM_SLOWDOWN_MULT = 7.5 (crawl speed v_min = v_f / 7.5), which structurally caps simulated travel times below observed standstill events of 12-15x (e.g., NIST TN 2252 TD-058 B-Line bus 120 min for 6 km and TD-078 60 min vs 5 min normal).",
            "NIST TN 2252 documents qualitative/interval progression and isolated timed trips (TDs/AVL/B-Line) rather than population-wide origin-destination GPS travel times.",
            "Static 75%/25% shortest-path assignment does not dynamically model the ad-hoc law-enforcement rerouting that shifted traffic from Pentz -> Clark -> Skyway -> Neal Rd.",
            "All 147 origins in data_cache/paradise_meta.json include 11 east Chico origins (tracts 9.01/9.03/9.04, 16,564 residents) with no fire arrival; both the exact 14-tract total (67,967) and 11-tract Ridge/Concow sensitivity (51,403) are reported.",
            "Raw 5-min Caltrans PeMS CSV files for 2018-11-08 are not exposed on the public transitional feed (logged in NEEDS.md); Appendix G of NIST TN 2252 Supplement summarizes those four CA-99 detectors.",
        ],
    }

    out_path = RESULTS_EXP9 / "camp_fire_2018/summary.json"
    save_json(out_path, summary)
    print(f"[Stage 1] Saved {out_path} in {summary['wall_s']} s")


if __name__ == "__main__":
    main()
