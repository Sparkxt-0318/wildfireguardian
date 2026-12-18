#!/usr/bin/env python3
"""Experiment 10 — Phase 1 Pilot: Decoupled Dispersed Router on Camp Fire 2018.

Evaluates the frozen 4-strategy comparison (S1, S2, S3, S4) on Camp Fire 2018
(2018-11-08 08:00 PST, H = 8 h) using Exp 9's official US Census ACS 2014-2018
demographics (`data_exp9/camp_fire_2018/butte_camp_demographics_mapped.json`,
67,967 pop, 147 origins, 16,162 age 65+, 13,268 disability, 1,704 zero-vehicle HH,
2,187 assisted-pickup residents) across BOTH decoupled Layer 2 backends:
  1. `HistoricalOracleAdapter` (NIST TN 2135/2252 RBF reconstructed arrival field)
  2. `PASS4G4SpottingAdapter` (PASS-4 v3 G4 + calibrated Exp 8 spotting + M03 [L1*+L2*]
     with `causal_slice_dedup`, Copernicus DEM GLO-30, and Jarbo Gap / ERA5 wind)

Also benchmarks 1-core routing-update latency on the FULL unpruned 32,722-edge
Camp Fire road graph (Gate G2), checks all Gate (G1) invariants (0 FIFO violations,
mass error < 1e-12, 0 CIV <= VAN <= ENG monotonicity violations, 0 false last-exit
lockouts), checks Gate (G3) routing gains, and saves structured results to
`results_exp10/camp_fire_2018/summary.json`.

All traffic, routing, passability, queue, entrapment-exposure, and assisted-rescue
metrics are strictly model outputs on reconstructed timing in simulated scenarios.
"""
from __future__ import annotations

import os

# Enforce single-core execution for Gate (G2) runtime honesty
for _env in (
    "OMP_NUM_THREADS",
    "OPENBLAS_NUM_THREADS",
    "MKL_NUM_THREADS",
    "VECLIB_MAXIMUM_THREADS",
    "NUMEXPR_NUM_THREADS",
):
    os.environ.setdefault(_env, "1")

import csv
import importlib.util
import json
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import numpy as np
from pyproj import Transformer

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.run_exp6_pass4_v2 import CampWindLookup  # noqa: E402
from scripts.run_exp6_pass4_v3 import CAMP_DEM_PATH, CampCopernicusDEM  # noqa: E402
from scripts.run_exp9_stage1_camp import build_camp_corridors  # noqa: E402
from src.data_loader import load_camp_fire_snapshot  # noqa: E402
from src.dynamic_router import (  # noqa: E402
    DynamicEvacuationRouter,
    RouterConfig,
    StrategySimulationResult,
    build_shared_dynamic_ctm_network,
    build_van_passable_graph,
    enumerate_exit_corridors,
    run_strategy_simulation,
    solve_deadline_aware_rescue,
)
from src.exp9_common import evaluate_corridor_td_travel, save_json, utc_now_iso  # noqa: E402
from src.fleet import FleetConfig  # noqa: E402
from src.hazard_interface import (  # noqa: E402
    EXP8_CALIBRATED_SPOTTING_CFG,
    HistoricalOracleAdapter,
    PASS4G4SpottingAdapter,
    WRFSFIREAdapter,
    count_monotonicity_violations,
)
from src.real_demographics_us import apply_census_overlay_to_snapshot  # noqa: E402
from src.satellite_uncertainty import GEO_R_PIX_M  # noqa: E402

UTC = timezone.utc
PST = timezone(timedelta(hours=-8))
TO_UTM10 = Transformer.from_crs(4326, 32610, always_xy=True)
TO_LL10 = Transformer.from_crs(32610, 4326, always_xy=True)

CAMP_DEMO_PATH = ROOT / "data_exp9" / "camp_fire_2018" / "butte_camp_demographics_mapped.json"
OUT_JSON = ROOT / "results_exp10" / "camp_fire_2018" / "summary.json"

RLF_ROOT = Path("/Users/jp/Desktop/wfg-road-lost-first")
CAMP_FDCC_CSV = RLF_ROOT / "raw/camp_2018/goes/goes16_fdcc_pixels_bbox.csv"
CAMP_VIIRS_CSV = RLF_ROOT / "fires/camp_2018/inputs/detections.csv"
CAMP_FIRE_BBOX = [-121.74, 39.65, -121.38, 39.88]

# Read-only search order for cached M03 [L1*+L2*] .npz files (gitignored in sat_cache)
SAT_CACHE_CANDIDATES = (
    ROOT / "results_sat_ablation" / "sat_cache" / "camp_2018",
    Path("/Users/jp/.gemini/antigravity/brain/25191d7c-353b-4786-bf30-5d5cf958a008/scratch/wt-sat-ablation/results_sat_ablation/sat_cache/camp_2018"),
)

# 2018-11-08 08:00 PST = 2018-11-08 16:00 UTC (matches snapshot t = 0)
ISSUE_UTC_S = datetime(2018, 11, 8, 16, 0, tzinfo=UTC).timestamp()
ISSUE_PST_OFFSET_S = 8.0 * 3600.0  # 08:00 PST offset from 2018-11-08 00:00 PST

MODEL_OUTPUT_DISCLAIMER = (
    "All traffic, routing, passability, queue, entrapment-exposure, and assisted-rescue "
    "metrics reported here are strictly model outputs on reconstructed fire timing in "
    "simulated scenarios. They are not claims about real-world outcomes for real people."
)


def _load_sat_layers():
    path = ROOT / "results_sat_ablation" / "scripts" / "sat_layers.py"
    spec = importlib.util.spec_from_file_location("exp10_pilot_sat_layers", path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _find_camp_sat_cache_dir() -> Path | None:
    for p in SAT_CACHE_CANDIDATES:
        if p.exists() and (p / "l1_goes16_radc_5min.npz").exists():
            return p
    return None


def _parse_iso_utc(s: str) -> float:
    return datetime.fromisoformat(s.strip().replace("Z", "+00:00")).timestamp()


def load_camp_m03_satellite_inputs() -> dict[str, Any]:
    """Load real read-only Camp Fire M03 [L1*+L2*] detections, L2* moisture, DEM, and wind."""
    sat = _load_sat_layers()
    wind = CampWindLookup()
    dem = CampCopernicusDEM(CAMP_DEM_PATH)
    sat_dir = _find_camp_sat_cache_dir()

    xs: list[float] = []
    ys: list[float] = []
    ts_rel: list[float] = []
    rads: list[float] = []
    n_fdcc_std = 0
    n_fdcc_low = 0
    n_viirs = 0
    n_l1_radc = 0

    t_min_utc = ISSUE_UTC_S - 6.0 * 3600.0  # include pre-08:00 ignition detections
    t_max_utc = ISSUE_UTC_S + 9.0 * 3600.0

    # 1. GOES-16 ABI-L2-FDCC (standard + low-conf under M03 L1)
    with open(CAMP_FDCC_CSV, encoding="utf-8-sig") as f:
        for r in csv.DictReader(f):
            tu = _parse_iso_utc(r["scan_end_utc"])
            if tu < t_min_utc or tu > t_max_utc:
                continue
            mk = int(r["mask"])
            if mk in sat.KEEP_STD or mk in sat.KEEP_LOW:
                x, y = TO_UTM10.transform(float(r["lon"]), float(r["lat"]))
                xs.append(x)
                ys.append(y)
                ts_rel.append(tu - ISSUE_UTC_S)
                rads.append(float(GEO_R_PIX_M))
                if mk in sat.KEEP_STD:
                    n_fdcc_std += 1
                else:
                    n_fdcc_low += 1

    # 2. Polar VIIRS 375 m detections
    with open(CAMP_VIIRS_CSV, encoding="utf-8-sig") as f:
        for r in csv.DictReader(f):
            tu = _parse_iso_utc(r["acq_utc"])
            if tu < t_min_utc or tu > t_max_utc:
                continue
            x, y = TO_UTM10.transform(float(r["lon"]), float(r["lat"]))
            xs.append(x)
            ys.append(y)
            ts_rel.append(tu - ISSUE_UTC_S)
            rads.append(375.0)
            n_viirs += 1

    # 3. M03 L1* raw 5-min GOES-16 CMI MIR-TIR anomaly detector
    l1_stats: dict[str, Any] = {"loaded": False}
    l2_layer = None
    l2_loaded = False
    if sat_dir is not None:
        p_radc = sat_dir / "l1_goes16_radc_5min.npz"
        if p_radc.exists():
            alo, ala, atu, st = sat.detect_l1_mir_tir_anomalies(
                p_radc, tz_offset_hours=-8.0, inner_bbox=CAMP_FIRE_BBOX
            )
            l1_stats = {"loaded": True, "source_dir": str(sat_dir), **st}
            if len(atu) > 0:
                ax, ay = TO_UTM10.transform(alo, ala)
                for xi, yi, tui in zip(np.asarray(ax).tolist(), np.asarray(ay).tolist(), atu.tolist()):
                    if t_min_utc <= tui <= t_max_utc:
                        xs.append(float(xi))
                        ys.append(float(yi))
                        ts_rel.append(float(tui - ISSUE_UTC_S))
                        rads.append(float(GEO_R_PIX_M))
                        n_l1_radc += 1
        if (sat_dir / "l2_era5_hourly.npz").exists():
            l2_layer = sat.L2MoistureLayer(sat_dir)
            l2_loaded = True

    fire_xy = np.column_stack([xs, ys]).astype(float)
    fire_t_s = np.asarray(ts_rel, dtype=float)
    fire_rad = np.asarray(rads, dtype=float)
    fire_elev = dem.elev_array_utm(fire_xy)

    return {
        "fire_xy": fire_xy,
        "fire_t_s": fire_t_s,
        "fire_radius_m": fire_rad,
        "fire_elev_m": fire_elev,
        "wind": wind,
        "dem": dem,
        "l2_layer": l2_layer,
        "provenance": {
            "sat_stack": sat.mask_to_code(sat.DEFAULT_PRODUCTION_SAT_MASK),
            "n_fdcc_std": n_fdcc_std,
            "n_fdcc_low": n_fdcc_low,
            "n_viirs_375m": n_viirs,
            "n_l1_goes16_cmi_5min": n_l1_radc,
            "n_total_raw_detections": int(len(fire_t_s)),
            "l1_loaded": bool(l1_stats.get("loaded", False)),
            "l2_loaded": bool(l2_loaded),
            "l2_has_modis_ndii": bool(l2_layer is not None and l2_layer.ndii is not None),
            "dem_path": str(CAMP_DEM_PATH),
        },
    }


def _strategy_to_dict(
    res: StrategySimulationResult,
    g,
    nist_corridor_paths: dict[str, list[int]],
) -> dict[str, Any]:
    key_corridors = (
        "Skyway_full",
        "Clark_Rd_full",
        "Pentz_Rd_full",
        "Neal_Rd_full",
        "Clark_Wagstaff_to_Skyway_Neal_TD058",
        "Bille_Skyway_to_PPD_TD078",
        "Bille_Pentz_to_Clark_TD042",
    )
    corr_civ = {}
    corr_van = {}
    for cn in key_corridors:
        edges = nist_corridor_paths.get(cn, [])
        ev_c = evaluate_corridor_td_travel(g, res.d_td_civ, edges)
        ev_v = evaluate_corridor_td_travel(g, res.d_td_van, edges)
        corr_civ[cn] = {k: v for k, v in ev_c.items() if k != "series_15m"}
        corr_van[cn] = {k: v for k, v in ev_v.items() if k != "series_15m"}

    rescue_dict = None
    if res.rescue is not None:
        r = res.rescue
        rescue_dict = {
            "residents_transported": r.residents_transported,
            "total_demand_residents": r.total_demand_residents,
            "trips_completed": r.trips_completed,
            "vulnerable_origins_served": r.vulnerable_origins_served,
            "total_origins_with_demand": r.total_origins_with_demand,
            "elderly_65_plus_covered": r.elderly_65_plus_covered,
            "disability_pop_covered": r.disability_pop_covered,
            "zero_veh_hh_covered": r.zero_veh_hh_covered,
            "mean_rescue_margin_s": r.mean_rescue_margin_s,
            "min_rescue_margin_s": r.min_rescue_margin_s,
            "van_entrapments": r.van_entrapments,
            "fleet_wall_s": r.fleet_wall_s,
        }

    return {
        "strategy": res.strategy,
        "adapter_name": res.adapter_name,
        "civilian_ctm": {
            "total_demand_vehicles": res.total_demand_vehicles,
            "total_injected_vehicles": res.total_injected_vehicles,
            "total_arrived_vehicles": res.total_arrived_vehicles,
            "arrival_rate": res.arrival_rate,
            "total_remaining_vehicles": res.total_remaining_vehicles,
            "fire_stranded_in_cells_vehicles": res.fire_stranded_in_cells_vehicles,
            "origin_buf_stranded_vehicles": res.origin_buf_stranded_vehicles,
            "total_simulated_entrapped_vehicles": res.total_simulated_entrapped_vehicles,
            "uninjected_burned_demand_vehicles": res.uninjected_burned_demand_vehicles,
            "hazard_exposure_veh_s": res.hazard_exposure_veh_s,
            "high_risk_exposure_veh_s": res.high_risk_exposure_veh_s,
            "peak_network_queue_vehicles": res.peak_network_queue_vehicles,
            "peak_queue_time_s": res.peak_queue_time_s,
            "mean_peak_multiplier_loaded": res.mean_peak_multiplier_loaded,
            "max_travel_time_multiplier": res.max_travel_time_multiplier,
            "spillback_junction_steps": res.spillback_junction_steps,
            "spillback_cells_count": res.spillback_cells_count,
        },
        "dispersion_and_hysteresis": {
            "corridor_entropy_bits": res.corridor_entropy_bits,
            "corridor_flow_shares": res.corridor_flow_shares,
            "route_switches_total": res.route_switches_total,
            "mean_switches_per_cohort": res.mean_switches_per_cohort,
            "last_exit_protection_activations": res.last_exit_protection_activations,
            "false_last_exit_lockouts": res.false_last_exit_lockouts,
            "human_review_ticks": res.human_review_ticks,
        },
        "emergency_corridor_gate": {
            "gate_pass_ticks": res.gate_pass_ticks,
            "gate_fail_ticks": res.gate_fail_ticks,
            "reservation_releases": res.reservation_releases,
            "min_clearance_prob_when_reserved": res.min_clearance_prob_when_reserved,
            "fallback_contraflow_active_ticks": res.fallback_contraflow_active_ticks,
            "fallback_thermal_emg_active_ticks": res.fallback_thermal_emg_active_ticks,
            "gate_trace_sample": res.gate_trace[:16],
        },
        "invariants_and_runtime": {
            "max_mass_conservation_rel_err": res.max_mass_conservation_rel_err,
            "fifo_violations_civ": res.fifo_violations_civ,
            "fifo_violations_van": res.fifo_violations_van,
            "monotonicity_violations": res.monotonicity_violations,
            "false_last_exit_lockouts": res.false_last_exit_lockouts,
            "routing_update_median_s": res.routing_update_median_s,
            "routing_update_p95_s": res.routing_update_p95_s,
            "routing_update_max_s": res.routing_update_max_s,
            "sim_wall_s": res.sim_wall_s,
        },
        "nist_corridor_travel_times_civ": corr_civ,
        "nist_corridor_travel_times_van": corr_van,
        "assisted_rescue_F4_C8_tau600": rescue_dict,
    }


def main() -> None:
    t_start = time.perf_counter()
    print("[Exp 10 Pilot — Camp Fire 2018] Loading snapshot & Exp 9 real ACS 2014-2018 demographics...")
    snap_base = load_camp_fire_snapshot("08:00", H=8 * 3600, tau_load=600)
    demo = json.loads(CAMP_DEMO_PATH.read_text(encoding="utf-8"))
    mapping = demo["mapping_2018_acs"]
    snap_real, vpop = apply_census_overlay_to_snapshot(snap_base, mapping)
    g = snap_real.graph

    # Build Exp 9 vulnerability overlay keyed by graph node id
    po = mapping["per_origin"]
    vuln_by_node: dict[int, dict[str, float]] = {}
    for nid, vm in snap_real.village_meta.items():
        row = po.get(vm.place_id, {})
        vuln_by_node[nid] = {
            "elderly_65_plus": float(row.get("elderly_65_plus", vm.residents65)),
            "disability_pop": float(row.get("disability_pop", 0.0)),
            "zero_vehicle_households": float(row.get("zero_vehicle_households", 0.0)),
            "zero_vehicle_rate": float(row.get("zero_vehicle_rate", 0.0)),
        }

    cfg = RouterConfig(
        update_interval_s=300,
        dt_s=15,
        knot_step_s=300,
        mobilization_horizon_s=3600,
        occupancy=1.8,  # Exp 9 best-fit Camp Fire occupancy
        gate_prob_threshold=0.90,
        min_dwell_s=600,
        switch_threshold_frac=0.15,
        evac_clearance_horizon_s=7200,
    )
    fleet_cfg = FleetConfig(F=4, C_van=8, tau_load=600, shelter_constrained=False, K=0)
    origin_veh = {v: pop / cfg.occupancy for v, pop in vpop.items() if pop > 0.0}
    origin_fire_s = {
        nid: vm.fire_arrival_s
        for nid, vm in snap_real.village_meta.items()
        if vm.fire_arrival_s is not None
    }

    # Enumerate spatially distinct / edge-disjoint exit corridors BEFORE routing
    t_c0 = time.perf_counter()
    corridors = enumerate_exit_corridors(
        g, list(origin_veh.keys()), snap_real.task.shelters, max_corridors=cfg.max_corridors
    )
    corr_wall = time.perf_counter() - t_c0
    print(f"  Enumerated {len(corridors)} exit corridors in {corr_wall:.3f} s:")
    for c in corridors:
        print(f"    C{c.corridor_id}: {c.name:<28s} len={c.length_m/1000:5.2f} km  ff={c.free_flow_s/60:4.1f} min  cap={c.bottleneck_cap_vps:.2f} veh/s")

    # Shared dynamic CTM cell network (identical across all 4 strategies & both adapters)
    sctm = build_shared_dynamic_ctm_network(
        g, origin_veh, snap_real.task.shelters, corridors, dt_s=cfg.dt_s, target_cell_len_m=cfg.target_cell_len_m
    )
    nist_corridor_paths, nist_corr_meta = build_camp_corridors(snap_real)
    print(f"  Shared Dynamic CTM: {len(sctm.cells)} cells covering {sctm.n_candidate_edges} candidate edges")

    # Build edge union needed across CTM routing, corridors, reverse lanes, and VAN rescue
    eval_edge_set: set[int] = set(sctm.allowed_edges)
    for c in corridors:
        eval_edge_set.update(c.edges)
        eval_edge_set.update(c.reverse_edges)
    for e in range(g.n_edges):
        if g.B[e]:
            eval_edge_set.add(e)
    for e in list(eval_edge_set):
        rv = g.reverse_edge[e]
        if rv is not None and 0 <= rv < g.n_edges:
            eval_edge_set.add(rv)
    eval_edges = sorted(eval_edge_set)

    # ------------------------------------------------------------------
    # Build BOTH Layer 2 Adapters & Run Full-Graph 1-Core Runtime Benchmark (G2)
    # ------------------------------------------------------------------
    print("\n[Exp 10 Pilot] Initializing HistoricalOracleAdapter & PASS4G4SpottingAdapter (M03 [L1*+L2*])...")
    oracle_adapter = HistoricalOracleAdapter.from_dynamic_graph(
        g, source_label="nist_tn2135_2252_rbf_camp_0800pst", use_burnout=True
    )

    m03 = load_camp_m03_satellite_inputs()
    print(f"  M03 sat inputs loaded: {m03['provenance']}")
    pass4_adapter = PASS4G4SpottingAdapter(
        fire_xy=m03["fire_xy"],
        fire_t_s=m03["fire_t_s"],
        fire_radius_m=m03["fire_radius_m"],
        fire_elev_m=m03["fire_elev_m"],
        wind_fn=lambda t_s: m03["wind"].at(ISSUE_PST_OFFSET_S + t_s),
        dem=m03["dem"],
        l2_layer=m03["l2_layer"],
        xy_to_lonlat=lambda x, y: TO_LL10.transform(x, y),
        epoch_utc_s=ISSUE_UTC_S,
        upstream_mode="wind_ellipse",
        spotting_cfg=EXP8_CALIBRATED_SPOTTING_CFG,
        spotting_dt_s=1800.0,
        fuel_class="chaparral_shrub",
        spatial_cell_m=250.0,
        max_hazard_range_m=12000.0,
        horizon_s=float(g.H),
    )

    # Gate (G2): Explicit 1-core single-update runtime benchmark on FULL UNPRUNED 32,722 edges
    print("\n[Gate G2] Benchmarking 1-core full-graph (32,722 edges) single-update latency...")
    bench_ticks = (0.0, 1800.0, 3600.0, 7200.0)
    full_bench: dict[str, Any] = {
        "n_nodes": int(g.n_nodes),
        "n_edges": int(g.n_edges),
        "single_core_env": {k: os.environ.get(k) for k in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS")},
        "adapters": {},
        "router_s4_full_graph": {},
    }
    for ad_name, ad in (("historical_oracle", oracle_adapter), ("pass4_g4_spotting_m03", pass4_adapter)):
        ad_walls = []
        rt_walls = []
        ad_mono = 0
        r_full = DynamicEvacuationRouter(
            g, origin_veh, snap_real.task.shelters, strategy="S4", corridors=corridors, cfg=cfg
        )
        for tb in bench_ticks:
            ta0 = time.perf_counter()
            hz_full = ad.evaluate_tick(g, tb)
            ad_walls.append(time.perf_counter() - ta0)
            ad_mono += count_monotonicity_violations(hz_full)
            upd_full = r_full.compute_routing_update(tb, hz_full)
            rt_walls.append(upd_full.wall_s)
        full_bench["adapters"][ad_name] = {
            "median_s": round(float(np.median(ad_walls)), 4),
            "max_s": round(float(np.max(ad_walls)), 4),
            "monotonicity_violations": int(ad_mono),
            "per_tick_s": [round(x, 4) for x in ad_walls],
        }
        full_bench["router_s4_full_graph"][ad_name] = {
            "median_s": round(float(np.median(rt_walls)), 4),
            "max_s": round(float(np.max(rt_walls)), 4),
            "per_tick_s": [round(x, 4) for x in rt_walls],
        }
        print(
            f"  Full-graph (E={g.n_edges}) {ad_name}: "
            f"adapter med={full_bench['adapters'][ad_name]['median_s']:.3f}s max={full_bench['adapters'][ad_name]['max_s']:.3f}s | "
            f"S4 router med={full_bench['router_s4_full_graph'][ad_name]['median_s']:.3f}s max={full_bench['router_s4_full_graph'][ad_name]['max_s']:.3f}s"
        )

    # ------------------------------------------------------------------
    # Run 4-Strategy Comparison (S1, S2, S3, S4) on BOTH Fixed Hazard Streams
    # ------------------------------------------------------------------
    ticks = [float(t) for t in range(0, g.H + 1, cfg.update_interval_s)]
    adapter_runs: dict[str, Any] = {}

    for ad_key, adapter in (
        ("historical_oracle", oracle_adapter),
        ("pass4_g4_spotting_m03", pass4_adapter),
    ):
        print(f"\n[Adapter: {ad_key}] Pre-evaluating fixed hazard stream across {len(ticks)} ticks ({len(eval_edges)} edges)...")
        ts0 = time.perf_counter()
        stream = adapter.evaluate_stream(g, ticks, edge_ids=eval_edges)
        stream_wall = time.perf_counter() - ts0
        stream_mono = sum(count_monotonicity_violations(st_map) for st_map in stream.values())
        print(f"  Stream ready in {stream_wall:.2f} s (monotonicity violations = {stream_mono})")

        # Build VAN graphs: S1-S3 obey CIV threshold; S4 unlocks thermally CIV-blocked / VAN-passable roads
        g_van_civ = build_van_passable_graph(g, stream, allow_thermal_van_corridors=False)
        g_van_s4 = build_van_passable_graph(g, stream, allow_thermal_van_corridors=True)

        strat_results: dict[str, StrategySimulationResult] = {}
        strat_dicts: dict[str, Any] = {}

        for s in ("S1", "S2", "S3", "S4"):
            res = run_strategy_simulation(
                g,
                vpop,
                snap_real.task.shelters,
                stream,
                strategy=s,
                adapter_name=ad_key,
                corridors=corridors,
                shared_ctm=sctm,
                origin_fire_s=origin_fire_s,
                cfg=cfg,
            )
            g_van_use = g_van_s4 if s == "S4" else g_van_civ
            res.rescue = solve_deadline_aware_rescue(
                snap_real,
                g_van_use,
                res.d_td_van,
                fleet_cfg=fleet_cfg,
                vulnerability_by_node=vuln_by_node,
            )
            strat_results[s] = res
            strat_dicts[s] = _strategy_to_dict(res, g, nist_corridor_paths)
            print(
                f"  {s}: arr={res.total_arrived_vehicles:7.1f}/{res.total_demand_vehicles:.0f} ({res.arrival_rate:.3f}) | "
                f"peak_q={res.peak_network_queue_vehicles:7.1f} | mult={res.mean_peak_multiplier_loaded:.3f} | "
                f"ent={res.total_simulated_entrapped_vehicles:6.1f} | haz_exp={res.hazard_exposure_veh_s/1e6:6.2f}M | "
                f"H={res.corridor_entropy_bits:.3f}b | sw={res.route_switches_total:4d} | "
                f"gate_on={res.gate_pass_ticks}/{res.gate_pass_ticks+res.gate_fail_ticks} | "
                f"rescue={res.rescue.residents_transported}/{res.rescue.total_demand_residents} ({res.rescue.trips_completed} trips, ent={res.rescue.van_entrapments}) | "
                f"mass={res.max_mass_conservation_rel_err:.2e} fifo={res.fifo_violations_civ}/{res.fifo_violations_van}"
            )

        # Pairwise comparison deltas: S3/S4 vs S1 and S2
        r1, r2, r3, r4 = strat_results["S1"], strat_results["S2"], strat_results["S3"], strat_results["S4"]
        def _rel_pct(new: float, old: float) -> float:
            return round(100.0 * (new - old) / max(1.0e-9, old), 2)

        cmp = {
            "S3_vs_S1": {
                "peak_queue_delta_pct": _rel_pct(r3.peak_network_queue_vehicles, r1.peak_network_queue_vehicles),
                "mean_congestion_mult_delta_pct": _rel_pct(r3.mean_peak_multiplier_loaded, r1.mean_peak_multiplier_loaded),
                "entrapped_vehicles_delta_pct": _rel_pct(r3.total_simulated_entrapped_vehicles, r1.total_simulated_entrapped_vehicles),
                "hazard_exposure_delta_pct": _rel_pct(r3.hazard_exposure_veh_s, r1.hazard_exposure_veh_s),
                "arrived_vehicles_delta": round(r3.total_arrived_vehicles - r1.total_arrived_vehicles, 1),
                "corridor_entropy_delta_bits": round(r3.corridor_entropy_bits - r1.corridor_entropy_bits, 4),
            },
            "S3_vs_S2": {
                "peak_queue_delta_pct": _rel_pct(r3.peak_network_queue_vehicles, r2.peak_network_queue_vehicles),
                "mean_congestion_mult_delta_pct": _rel_pct(r3.mean_peak_multiplier_loaded, r2.mean_peak_multiplier_loaded),
                "entrapped_vehicles_delta_pct": _rel_pct(r3.total_simulated_entrapped_vehicles, r2.total_simulated_entrapped_vehicles),
                "hazard_exposure_delta_pct": _rel_pct(r3.hazard_exposure_veh_s, r2.hazard_exposure_veh_s),
                "arrived_vehicles_delta": round(r3.total_arrived_vehicles - r2.total_arrived_vehicles, 1),
                "corridor_entropy_delta_bits": round(r3.corridor_entropy_bits - r2.corridor_entropy_bits, 4),
            },
            "S4_vs_S3": {
                "entrapped_vehicles_delta": round(r4.total_simulated_entrapped_vehicles - r3.total_simulated_entrapped_vehicles, 2),
                "peak_queue_delta": round(r4.peak_network_queue_vehicles - r3.peak_network_queue_vehicles, 2),
                "rescue_residents_delta": int(r4.rescue.residents_transported - r3.rescue.residents_transported),
                "rescue_trips_delta": int(r4.rescue.trips_completed - r3.rescue.trips_completed),
                "gate_triggered_ticks": int(r4.gate_pass_ticks),
                "gate_no_civ_entrapment_increase": bool(
                    r4.total_simulated_entrapped_vehicles <= r3.total_simulated_entrapped_vehicles + 1.0e-6
                ),
            },
        }

        adapter_runs[ad_key] = {
            "stream_eval_wall_s": round(stream_wall, 3),
            "stream_ticks": len(ticks),
            "stream_edges_evaluated": len(eval_edges),
            "stream_monotonicity_violations": int(stream_mono),
            "strategies": strat_dicts,
            "comparisons": cmp,
        }

    # ------------------------------------------------------------------
    # Evaluate Hard Verification Gates (G1, G2, G3) Honestly
    # ------------------------------------------------------------------
    all_strats = [
        adapter_runs[ad]["strategies"][s]
        for ad in adapter_runs
        for s in ("S1", "S2", "S3", "S4")
    ]
    max_mass_err = max(x["invariants_and_runtime"]["max_mass_conservation_rel_err"] for x in all_strats)
    tot_fifo_viol = sum(
        x["invariants_and_runtime"]["fifo_violations_civ"] + x["invariants_and_runtime"]["fifo_violations_van"]
        for x in all_strats
    )
    tot_mono_viol = (
        sum(x["invariants_and_runtime"]["monotonicity_violations"] for x in all_strats)
        + sum(adapter_runs[ad]["stream_monotonicity_violations"] for ad in adapter_runs)
        + sum(full_bench["adapters"][ad]["monotonicity_violations"] for ad in full_bench["adapters"])
    )
    tot_false_lockouts = sum(x["invariants_and_runtime"]["false_last_exit_lockouts"] for x in all_strats)
    tot_van_entrap = sum(x["assisted_rescue_F4_C8_tau600"]["van_entrapments"] for x in all_strats)
    max_inj_diff_across_strategies = max(
        max(adapter_runs[ad]["strategies"][s]["civilian_ctm"]["total_injected_vehicles"] for s in ("S1", "S2", "S3", "S4"))
        - min(adapter_runs[ad]["strategies"][s]["civilian_ctm"]["total_injected_vehicles"] for s in ("S1", "S2", "S3", "S4"))
        for ad in adapter_runs
    )

    g1_pass = (
        tot_fifo_viol == 0
        and max_mass_err < 1.0e-12
        and tot_mono_viol == 0
        and tot_false_lockouts == 0
        and tot_van_entrap == 0
        and max_inj_diff_across_strategies <= 1.0e-6
    )

    max_routing_upd_s = max(
        [full_bench["router_s4_full_graph"][ad]["max_s"] for ad in full_bench["router_s4_full_graph"]]
        + [x["invariants_and_runtime"]["routing_update_max_s"] for x in all_strats]
    )
    max_adapter_upd_s = max(full_bench["adapters"][ad]["max_s"] for ad in full_bench["adapters"])
    g2_pass = (max_routing_upd_s <= 10.0) and (max_adapter_upd_s <= 10.0)

    def _adapter_g3_check(ad_key: str) -> dict[str, Any]:
        c = adapter_runs[ad_key]["comparisons"]
        s3_beats_s1 = (
            c["S3_vs_S1"]["peak_queue_delta_pct"] < 0.0
            or c["S3_vs_S1"]["mean_congestion_mult_delta_pct"] < 0.0
            or c["S3_vs_S1"]["entrapped_vehicles_delta_pct"] < 0.0
            or c["S3_vs_S1"]["hazard_exposure_delta_pct"] < 0.0
        )
        s3_beats_s2 = (
            c["S3_vs_S2"]["peak_queue_delta_pct"] < 0.0
            or c["S3_vs_S2"]["mean_congestion_mult_delta_pct"] < 0.0
            or c["S3_vs_S2"]["entrapped_vehicles_delta_pct"] < 0.0
            or c["S3_vs_S2"]["hazard_exposure_delta_pct"] < 0.0
        )
        s4_safe = c["S4_vs_S3"]["gate_no_civ_entrapment_increase"]
        return {
            "s3_improves_vs_s1": s3_beats_s1,
            "s3_improves_vs_s2": s3_beats_s2,
            "s4_no_civ_entrapment_increase_on_gate": s4_safe,
            "pass": bool(s3_beats_s1 and s3_beats_s2 and s4_safe),
        }

    g3_by_adapter = {ad: _adapter_g3_check(ad) for ad in adapter_runs}
    g3_pass = all(v["pass"] for v in g3_by_adapter.values())

    gates = {
        "G1_invariants": {
            "pass": g1_pass,
            "fifo_violations_total": int(tot_fifo_viol),
            "max_mass_conservation_rel_err": float(max_mass_err),
            "monotonicity_violations_total": int(tot_mono_viol),
            "false_last_exit_lockouts_total": int(tot_false_lockouts),
            "van_entrapments_total": int(tot_van_entrap),
            "max_injected_demand_diff_across_strategies": round(float(max_inj_diff_across_strategies), 6),
        },
        "G2_runtime_1core": {
            "pass": g2_pass,
            "threshold_s": 10.0,
            "max_full_graph_routing_update_s": round(float(max_routing_upd_s), 4),
            "max_full_graph_adapter_eval_s": round(float(max_adapter_upd_s), 4),
            "note": "Tested on Camp Fire (14,440 nodes, 32,722 edges) on 1 CPU core here; Uiseong 43,826 edges scheduled for Phase 2.",
        },
        "G3_routing_gain": {
            "pass": g3_pass,
            "by_adapter": g3_by_adapter,
        },
    }

    summary = {
        "schema_version": "exp10.phase1.v1",
        "protocol_path": "results_exp10/PROTOCOL_EXP10_DECOUPLED_ROUTER.md",
        "fire_id": "camp_fire_2018",
        "display_name": "Camp Fire 2018 (Paradise / Magalia / Concow, CA)",
        "snapshot_label": "2018-11-08 08:00 PST (H = 8 h, through 16:00 PST)",
        "generated_utc": utc_now_iso(),
        "total_wall_s": round(time.perf_counter() - t_start, 2),
        "model_output_disclaimer": MODEL_OUTPUT_DISCLAIMER,
        "demographics_overlay": {
            "source": demo["acs2018_source"],
            "file": "data_exp9/camp_fire_2018/butte_camp_demographics_mapped.json",
            "n_origins": len(snap_real.village_meta),
            "n_shelters": len(snap_real.task.shelters),
            "pop_total": round(float(mapping["totals"]["pop_total"]), 2),
            "elderly_65_plus": round(float(mapping["totals"]["elderly_65_plus"]), 2),
            "disability_pop": round(float(mapping["totals"]["disability_pop"]), 2),
            "zero_vehicle_households": round(float(mapping["totals"]["zero_vehicle_households"]), 2),
            "occupied_households": round(float(mapping["totals"]["occupied_households"]), 2),
            "assisted_pickup_demand_residents": int(mapping["totals"]["assisted_pickup_demand_residents"]),
        },
        "router_config": {
            "update_interval_s": cfg.update_interval_s,
            "dt_s": cfg.dt_s,
            "knot_step_s": cfg.knot_step_s,
            "mobilization_horizon_s": cfg.mobilization_horizon_s,
            "occupancy": cfg.occupancy,
            "n_dispersion_batches": cfg.n_dispersion_batches,
            "min_dwell_s": cfg.min_dwell_s,
            "switch_threshold_frac": cfg.switch_threshold_frac,
            "gate_prob_threshold": cfg.gate_prob_threshold,
            "fleet_config": {"F": fleet_cfg.F, "C_van": fleet_cfg.C_van, "tau_load": fleet_cfg.tau_load},
        },
        "enumerated_exit_corridors": [
            {
                "corridor_id": c.corridor_id,
                "name": c.name,
                "n_edges": len(c.edges),
                "n_reverse_edges": len(c.reverse_edges),
                "length_km": round(c.length_m / 1000.0, 3),
                "free_flow_min": round(c.free_flow_s / 60.0, 2),
                "bottleneck_cap_vps": c.bottleneck_cap_vps,
            }
            for c in corridors
        ],
        "shared_ctm_network": {
            "n_cells": len(sctm.cells),
            "n_candidate_edges": sctm.n_candidate_edges,
            "dt_s": sctm.dt_s,
            "H": sctm.H,
        },
        "m03_satellite_provenance": m03["provenance"],
        "wrf_sfire_interface_contract": WRFSFIREAdapter.schema_spec(),
        "full_graph_1core_benchmark": full_bench,
        "adapter_evaluations": adapter_runs,
        "verification_gates": gates,
        "limitations": [
            "All CTM traffic, queue, entrapment-exposure, passability, and rescue numbers are model outputs on reconstructed timing in simulated scenarios, not claims about real-world outcomes for people.",
            "Frozen CTM crawl cap (MAX_CTM_SLOWDOWN_MULT = 7.5) and single-wave logistic departure S-curve (t_mob = 3600 s, occupancy = 1.8) simplify multi-wave evacuation alerts and standstill road obstructions.",
            "On Camp Fire, coarse 2 km GOES-16 footprints under PASS4G4SpottingAdapter produce broader pre-blocking alerts than sub-km perimeters; last-exit protection prevents false lockouts and escalates uncertain exits to human review.",
            "WRFSFIREAdapter is an interface stub awaiting authorized SJSU WIRC NetCDF files (`TIGN_G`, `U10`, `V10`, `FGRNHFX`) and per-cell timing-error bounds.",
            "Uiseong-Andong 2025 (43,826 edges) scaling and multi-biome verification are scheduled for Exp 10 Phase 2.",
        ],
    }

    save_json(OUT_JSON, summary)
    print(f"\n[Exp 10 Pilot] Saved {OUT_JSON} in {summary['total_wall_s']} s")
    print(f"  GATES: G1={gates['G1_invariants']['pass']} | G2={gates['G2_runtime_1core']['pass']} | G3={gates['G3_routing_gain']['pass']}")


if __name__ == "__main__":
    main()
