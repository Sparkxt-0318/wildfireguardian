"""Shared utilities for Experiment 9 real-data traffic & multi-fire grounding.

Strictly enforces <= 30 s HTTP timeouts, never fabricates missing observations,
reuses frozen `src/ctm_traffic.py` unmodified, verifies CTM mass conservation
and strict FIFO monotonicity, and produces schema-consistent `exp9.v1` outputs.
"""
from __future__ import annotations

import copy
import gzip
import hashlib
import heapq
import json
import math
import os
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ProcessPoolExecutor, as_completed
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

import numpy as np

from .ctm_traffic import (
    CTM_DT_S,
    PERSONS_PER_EVAC_VEHICLE,
    TD_KNOT_STEP_S,
    CTMNetwork,
    CTMSimulationResult,
    TimeDependentTravelTimes,
    build_ctm_network,
    is_strictly_fifo_knots,
    run_ctm_simulation,
    solve_fleet_schedule_td,
)
from .data_loader import DWELL_SHELTER_S, RealSnapshot, ShelterMeta, VillageMeta
from .fleet import FleetConfig
from .model import INF_TIME, DynamicGraph, RoundTripTask

ROOT = Path(__file__).resolve().parent.parent
DATA_EXP9 = ROOT / "data_exp9"
RESULTS_EXP9 = ROOT / "results_exp9"
KEYS_ENV_PATH = Path("/Users/jp/wildfireguardian-keys/keys.env")

HTTP_TIMEOUT_S = 30.0
USER_AGENT = "WildfireGuardian-Exp9-Research/1.0 (https://github.com/Sparkxt-0318/wildfireguardian)"

T_MOB_GRID_S: tuple[int, ...] = (1800, 2700, 3600, 5400)
OCCUPANCY_GRID: tuple[float, ...] = (1.8, 2.2, 2.6)

MODEL_OUTPUT_DISCLAIMER = (
    "All CTM travel times, queue metrics, PASS-4 v3 passability statuses, and fleet "
    "dispatch counts are model outputs on reconstructed fire timing in simulated scenarios. "
    "They are separated from real observed inputs and documented historical benchmarks, "
    "and are not claims about what happened to real people or counterfactual outcomes."
)

REQUIRED_SUMMARY_KEYS: tuple[str, ...] = (
    "schema_version",
    "fire_id",
    "display_name",
    "region",
    "event_date_local",
    "local_tz",
    "generated_utc",
    "model_output_disclaimer",
    "data_provenance",
    "network_stats",
    "demographics",
    "ctm_calibration",
    "fleet_comparison",
    "pass4_v3_comparison",
    "limitations",
)


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def read_key_silent(name: str, keys_path: Path = KEYS_ENV_PATH) -> str | None:
    """Read an optional API key from env or keys.env without ever logging its value."""
    val = os.environ.get(name)
    if val:
        return val.strip()
    if keys_path.exists():
        for raw in keys_path.read_text(encoding="utf-8", errors="ignore").splitlines():
            line = raw.strip()
            if not line or line.startswith("#"):
                continue
            if line.startswith("export "):
                line = line[7:].strip()
            if "=" in line:
                k, v = line.split("=", 1)
                if k.strip() == name:
                    v_clean = v.strip().strip('"').strip("'")
                    return v_clean or None
    return None


def http_get_bytes(
    url: str,
    *,
    timeout_s: float = HTTP_TIMEOUT_S,
    headers: dict[str, str] | None = None,
) -> tuple[int, bytes, str]:
    """Fetch URL with strict total wall-clock timeout <= 30 s. Returns (status_code, body, final_url)."""
    import time as _time
    t_lim = min(float(timeout_s), HTTP_TIMEOUT_S)
    deadline = _time.monotonic() + t_lim
    hdrs = {"User-Agent": USER_AGENT}
    if headers:
        hdrs.update(headers)
    req = urllib.request.Request(url, headers=hdrs, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=t_lim) as resp:
            code = int(getattr(resp, "status", 200))
            chunks: list[bytes] = []
            while True:
                if _time.monotonic() > deadline:
                    raise TimeoutError(f"HTTP total timeout ({t_lim}s) exceeded for {url[:160]}")
                chunk = resp.read(1 << 16)
                if not chunk:
                    break
                chunks.append(chunk)
            return code, b"".join(chunks), resp.geturl()
    except urllib.error.HTTPError as exc:
        body = b""
        try:
            body = exc.read(4096)
        except Exception:
            pass
        return int(exc.code), body, str(getattr(exc, "url", url))


def http_download_if_missing(
    url: str,
    dest: Path,
    *,
    timeout_s: float = HTTP_TIMEOUT_S,
    force: bool = False,
) -> dict[str, Any]:
    """Download URL to `dest` if absent (or `force=True`) with strict total timeout <= 30 s."""
    import time as _time
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.exists() and not force and dest.stat().st_size > 0:
        return {
            "url": url,
            "path": str(dest),
            "cached": True,
            "http_status": 200,
            "bytes": dest.stat().st_size,
            "sha256": sha256_file(dest),
        }
    t_lim = min(float(timeout_s), HTTP_TIMEOUT_S)
    deadline = _time.monotonic() + t_lim
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    tmp = dest.with_suffix(dest.suffix + ".tmp")
    with urllib.request.urlopen(req, timeout=t_lim) as resp:
        code = int(getattr(resp, "status", 200))
        final_url = resp.geturl()
        h = hashlib.sha256()
        n_bytes = 0
        with open(tmp, "wb") as f:
            while True:
                if _time.monotonic() > deadline:
                    f.close()
                    tmp.unlink(missing_ok=True)
                    raise TimeoutError(f"Download total timeout ({t_lim}s) exceeded for {url[:160]}")
                chunk = resp.read(1 << 17)
                if not chunk:
                    break
                f.write(chunk)
                h.update(chunk)
                n_bytes += len(chunk)
    tmp.replace(dest)
    return {
        "url": url,
        "final_url": final_url,
        "path": str(dest),
        "cached": False,
        "http_status": code,
        "bytes": n_bytes,
        "sha256": h.hexdigest(),
        "retrieved_utc": utc_now_iso(),
    }


def fetch_open_meteo_era5(
    *,
    lat: float,
    lon: float,
    start_date: str,
    end_date: str,
    cache_path: Path,
    timezone_str: str = "UTC",
) -> dict[str, Any]:
    """Fetch public keyless Open-Meteo ERA5 reanalysis hourly wind/temp/RH (timeout <= 30 s)."""
    params = urllib.parse.urlencode({
        "latitude": f"{lat:.4f}",
        "longitude": f"{lon:.4f}",
        "start_date": start_date,
        "end_date": end_date,
        "hourly": "temperature_2m,relative_humidity_2m,wind_speed_10m,wind_direction_10m,wind_gusts_10m",
        "wind_speed_unit": "ms",
        "timezone": timezone_str,
    })
    url = f"https://archive-api.open-meteo.com/v1/archive?{params}"
    prov = http_download_if_missing(url, cache_path, timeout_s=30.0)
    data = json.loads(cache_path.read_text(encoding="utf-8"))
    return {"data": data, "provenance": prov}


def verify_td_strict_fifo(d_td: TimeDependentTravelTimes, *, sample_stride_s: int = 60) -> tuple[bool, int]:
    """Verify strict FIFO (t + D_e(t) non-decreasing) across all knots and sampled seconds."""
    violations = 0
    for e, prof in d_td.profiles.items():
        if not is_strictly_fifo_knots(prof, d_td.step_s):
            violations += 1
            continue
        prev = d_td.arrival_time(e, 0)
        for t in range(sample_stride_s, d_td.H + 1, sample_stride_s):
            cur = d_td.arrival_time(e, t)
            if cur < prev:
                violations += 1
                break
            prev = cur
    return (violations == 0), violations


def nearest_node_xy(node_xy: list[tuple[float, float]], target_xy: tuple[float, float]) -> int:
    tx, ty = target_xy
    best_i = 0
    best_d2 = float("inf")
    for i, (x, y) in enumerate(node_xy):
        d2 = (x - tx) ** 2 + (y - ty) ** 2
        if d2 < best_d2:
            best_d2 = d2
            best_i = i
    return best_i


def shortest_free_path(
    g: DynamicGraph,
    src: int,
    dst: int,
    *,
    preferred_name_substrs: tuple[str, ...] = (),
    off_name_penalty: float = 1.6,
) -> tuple[list[int], int, float]:
    """Find shortest free-flow edge sequence from `src` to `dst` (with optional name affinity).

    Returns (edge_ids, free_flow_time_s, length_m). Empty if unreachable.
    """
    n = g.n_nodes
    if not (0 <= src < n and 0 <= dst < n) or src == dst:
        return [], 0, 0.0
    subs = tuple(s.lower() for s in preferred_name_substrs if s)
    names = g.edge_names or [None] * g.n_edges
    dist = [float("inf")] * n
    par_e = [-1] * n
    dist[src] = 0.0
    pq: list[tuple[float, int]] = [(0.0, src)]
    while pq:
        d, u = heapq.heappop(pq)
        if d != dist[u]:
            continue
        if u == dst:
            break
        for e in g.out[u]:
            v = g.head[e]
            w = float(max(1, g.D[e]))
            if subs:
                nm = (names[e] or "").lower()
                if not any(s in nm for s in subs):
                    w *= off_name_penalty
            nd = d + w
            if nd < dist[v]:
                dist[v] = nd
                par_e[v] = e
                heapq.heappush(pq, (nd, v))
    if par_e[dst] == -1:
        return [], 0, 0.0
    edges: list[int] = []
    cur = dst
    while cur != src:
        e = par_e[cur]
        edges.append(e)
        cur = g.tail[e]
    edges.reverse()
    t_free = sum(int(g.D[e]) for e in edges)
    len_m = sum(float(g.length_m[e]) for e in edges) if g.length_m else 0.0
    return edges, t_free, len_m


def evaluate_corridor_td_travel(
    g: DynamicGraph,
    d_td: TimeDependentTravelTimes,
    path_edges: list[int],
    *,
    knot_step_s: int = TD_KNOT_STEP_S,
    peak_window_end_s: int | None = None,
) -> dict[str, Any]:
    """Traverse `path_edges` sequentially using FIFO time-dependent edge travel times."""
    if not path_edges:
        return {
            "n_edges": 0,
            "length_km": 0.0,
            "free_flow_min": 0.0,
            "peak_min": 0.0,
            "peak_multiplier": 1.0,
            "mean_peak_interval_min": 0.0,
            "peak_dep_s": 0,
            "earliest_fire_block_s": None,
            "first_congested_1_5x_s": None,
            "first_congested_2x_s": None,
            "congested_2x_duration_min": 0.0,
        }
    t_free_s = sum(int(g.D[e]) for e in path_edges)
    len_m = sum(float(g.length_m[e]) for e in path_edges) if g.length_m else 0.0
    earliest_fb: int | None = None
    for e in path_edges:
        if g.B[e]:
            fb = int(g.B[e][0][0])
            if earliest_fb is None or fb < earliest_fb:
                earliest_fb = fb

    h_lim = int(peak_window_end_s) if peak_window_end_s is not None else d_td.H
    h_lim = min(h_lim, d_td.H)
    times_s: list[int] = []
    deps_s: list[int] = []
    peak_s = t_free_s
    peak_dep = 0
    first_15: int | None = None
    first_20: int | None = None
    n_ge_20 = 0
    prev_arr = -1
    fifo_ok = True

    for t_dep in range(0, h_lim + 1, knot_step_s):
        cur_t = t_dep
        for e in path_edges:
            cur_t += d_td.travel_time(e, min(cur_t, d_td.H))
        if cur_t < prev_arr:
            fifo_ok = False
        prev_arr = cur_t
        dur = cur_t - t_dep
        deps_s.append(t_dep)
        times_s.append(dur)
        if dur > peak_s:
            peak_s = dur
            peak_dep = t_dep
        mult = dur / max(1.0, float(t_free_s))
        if first_15 is None and mult >= 1.5:
            first_15 = t_dep
        if mult >= 2.0:
            if first_20 is None:
                first_20 = t_dep
            n_ge_20 += 1

    # Also compute edge-wise peak multiplier along the corridor (captures localized bottleneck crawl)
    edge_peak_mults = [
        d_td.peak_travel_time(e) / max(1.0, float(g.D[e]))
        for e in path_edges
        if g.D[e] > 0
    ]
    max_edge_mult = max(edge_peak_mults) if edge_peak_mults else 1.0

    # Sampled series every 15 min (900 s) for compact JSON storage
    series_15m = [
        {"dep_min": round(d / 60.0, 1), "travel_min": round(v / 60.0, 2)}
        for d, v in zip(deps_s, times_s)
        if d % 900 == 0
    ]
    return {
        "n_edges": len(path_edges),
        "length_km": round(len_m / 1000.0, 3),
        "free_flow_min": round(t_free_s / 60.0, 2),
        "peak_min": round(peak_s / 60.0, 2),
        "peak_multiplier": round(peak_s / max(1.0, float(t_free_s)), 3),
        "max_edge_multiplier": round(max_edge_mult, 3),
        "mean_interval_min": round(float(np.mean(times_s)) / 60.0, 2) if times_s else 0.0,
        "peak_dep_s": int(peak_dep),
        "earliest_fire_block_s": earliest_fb,
        "first_congested_1_5x_s": first_15,
        "first_congested_2x_s": first_20,
        "congested_2x_duration_min": round(n_ge_20 * knot_step_s / 60.0, 1),
        "path_fifo_ok": fifo_ok,
        "series_15m": series_15m,
    }


def scaled_village_pop_for_occupancy(
    village_pop: dict[int, float],
    occupancy: float,
) -> dict[int, float]:
    """Scale population so frozen `build_ctm_network` (dividing by 2.2) yields exact `pop / occupancy`."""
    if occupancy <= 0.0:
        raise ValueError(f"occupancy must be positive, got {occupancy}")
    factor = PERSONS_PER_EVAC_VEHICLE / float(occupancy)
    return {v: float(p) * factor for v, p in village_pop.items() if p > 0.0}


def _ctm_worker(
    args: tuple[
        DynamicGraph,
        CTMNetwork,
        int,
        float,
        dict[str, list[int]],
        int,
        bool,
    ],
) -> dict[str, Any]:
    g, ctm_net, t_mob_s, occ, corridor_paths, dt_s, keep_fifo_check = args
    res: CTMSimulationResult = run_ctm_simulation(
        g,
        ctm_net,
        mobilization_horizon_s=t_mob_s,
        setup_delay_s=0,
        knot_step_s=TD_KNOT_STEP_S,
    )
    fifo_ok, fifo_viol = verify_td_strict_fifo(res.d_td, sample_stride_s=120) if keep_fifo_check else (True, 0)
    corridors_out = {
        cname: evaluate_corridor_td_travel(g, res.d_td, edges, knot_step_s=TD_KNOT_STEP_S)
        for cname, edges in corridor_paths.items()
    }
    return {
        "t_mob_s": int(t_mob_s),
        "occupancy": float(occ),
        "dt_s": int(dt_s),
        "n_cells": int(res.n_cells),
        "n_steps": int(res.n_steps),
        "total_demand_vehicles": float(res.total_demand_vehicles),
        "total_injected_vehicles": float(res.total_injected_vehicles),
        "total_arrived_vehicles": float(res.total_arrived_vehicles),
        "total_remaining_vehicles": float(res.total_remaining_vehicles),
        "fire_stranded_vehicles": float(res.fire_stranded_vehicles),
        "max_mass_conservation_rel_err": float(res.max_mass_conservation_rel_err),
        "spillback_junction_steps": int(res.spillback_junction_steps),
        "spillback_cells_count": int(res.spillback_cells_count),
        "max_density_ratio": float(res.max_density_ratio),
        "peak_network_queue_vehicles": float(res.peak_network_queue_vehicles),
        "peak_queue_time_s": int(res.peak_queue_time_s),
        "mean_peak_multiplier_loaded": float(res.mean_peak_multiplier_loaded),
        "max_travel_time_multiplier": float(res.max_travel_time_multiplier),
        "strict_fifo_ok": bool(fifo_ok),
        "fifo_violations": int(fifo_viol),
        "wall_s": float(res.wall_s),
        "corridors": corridors_out,
    }


def run_ctm_calibration_sweep(
    snap: RealSnapshot,
    village_pop: dict[int, float],
    corridor_paths: dict[str, list[int]],
    *,
    t_mob_grid: tuple[int, ...] = T_MOB_GRID_S,
    occ_grid: tuple[float, ...] = OCCUPANCY_GRID,
    dt_s: int = CTM_DT_S,
    max_workers: int | None = None,
) -> list[dict[str, Any]]:
    """Run hydrodynamic CTM sweep over (t_mob, occupancy) in parallel across CPU cores."""
    g = snap.graph
    vfire = {v: vm.fire_arrival_s for v, vm in snap.village_meta.items() if vm.fire_arrival_s is not None}
    # Build one CTMNetwork per occupancy value (reused across all t_mob values for that occupancy)
    nets_by_occ: dict[float, CTMNetwork] = {}
    for occ in sorted(set(float(x) for x in occ_grid)):
        spop = scaled_village_pop_for_occupancy(village_pop, occ)
        nets_by_occ[occ] = build_ctm_network(
            g, spop, snap.task.shelters, dt_s=dt_s, village_fire_s=vfire
        )

    jobs = [
        (g, nets_by_occ[float(occ)], int(tm), float(occ), corridor_paths, dt_s, True)
        for tm in t_mob_grid
        for occ in occ_grid
    ]
    workers = max_workers or min(len(jobs), max(1, (os.cpu_count() or 4) - 2))
    results: list[dict[str, Any]] = []
    if workers <= 1 or len(jobs) == 1:
        for job in jobs:
            results.append(_ctm_worker(job))
    else:
        try:
            with ProcessPoolExecutor(max_workers=workers) as ex:
                futs = [ex.submit(_ctm_worker, job) for job in jobs]
                for fut in as_completed(futs):
                    results.append(fut.result())
        except Exception:
            results = [_ctm_worker(job) for job in jobs]
    results.sort(key=lambda r: (r["t_mob_s"], r["occupancy"]))
    return results


def run_single_ctm_with_fleet(
    snap: RealSnapshot,
    village_pop: dict[int, float],
    *,
    t_mob_s: int,
    occupancy: float,
    fleet_cfg: FleetConfig | None = None,
    dt_s: int = CTM_DT_S,
) -> tuple[CTMSimulationResult, dict[str, Any] | None]:
    """Run one CTM simulation and optionally execute time-dependent multi-trip fleet scheduling."""
    vfire = {v: vm.fire_arrival_s for v, vm in snap.village_meta.items() if vm.fire_arrival_s is not None}
    spop = scaled_village_pop_for_occupancy(village_pop, occupancy)
    ctm_net = build_ctm_network(snap.graph, spop, snap.task.shelters, dt_s=dt_s, village_fire_s=vfire)
    res = run_ctm_simulation(
        snap.graph, ctm_net, mobilization_horizon_s=int(t_mob_s), setup_delay_s=0, knot_step_s=TD_KNOT_STEP_S
    )
    if fleet_cfg is None:
        return res, None
    sched = solve_fleet_schedule_td(
        snap,
        snap.graph,
        res.d_td,
        fleet_cfg,
        start_nodes=snap.staging_depots,
    )
    tot_dem = sum(int(vm.demand_residents) for vm in snap.village_meta.values())
    fleet_summary = {
        "t_mob_s": int(t_mob_s),
        "occupancy": float(occupancy),
        "total_demand_residents": int(tot_dem),
        "residents_transported": int(sched.residents_transported),
        "demand_served_frac": round(sched.residents_transported / max(1, tot_dem), 4),
        "certified_pickups": int(sched.certified_pickups),
        "trips_completed": int(len(sched.trips)),
        "villages_served": int(len(sched.villages_served)),
        "ctm_total_demand_vehicles": float(res.total_demand_vehicles),
        "ctm_peak_queue_vehicles": float(res.peak_network_queue_vehicles),
        "ctm_fire_stranded_vehicles": float(res.fire_stranded_vehicles),
        "ctm_arrived_vehicles": float(res.total_arrived_vehicles),
        "ctm_mass_err": float(res.max_mass_conservation_rel_err),
        "fleet_wall_s": round(float(sched.wall_s), 3),
    }
    return res, fleet_summary


def clone_snapshot_with_demand(
    snap: RealSnapshot,
    pop_by_place_id: dict[str, float],
    demand_by_place_id: dict[str, int] | None = None,
    r65_by_place_id: dict[str, float] | None = None,
) -> RealSnapshot:
    """Return a shallow-copied RealSnapshot with updated VillageMeta demand (never mutates `snap`)."""
    new_vm: dict[int, VillageMeta] = {}
    for nid, vm in snap.village_meta.items():
        pid = vm.place_id
        new_pop = float(pop_by_place_id.get(pid, vm.pop_total))
        new_r65 = float(r65_by_place_id[pid]) if (r65_by_place_id and pid in r65_by_place_id) else vm.residents65
        new_dem = int(demand_by_place_id[pid]) if (demand_by_place_id and pid in demand_by_place_id) else vm.demand_residents
        new_vm[nid] = VillageMeta(
            node=vm.node,
            place_id=vm.place_id,
            name=vm.name,
            area=vm.area,
            demand_residents=new_dem,
            pop_total=round(new_pop, 4),
            residents65=round(new_r65, 4),
            vulnerable=vm.vulnerable,
            lonlat=vm.lonlat,
            xy=vm.xy,
            fire_arrival_s=vm.fire_arrival_s,
        )
    return RealSnapshot(
        event=snap.event,
        snapshot_id=snap.snapshot_id,
        issue_label=snap.issue_label,
        data_source=snap.data_source,
        graph=snap.graph,
        task=snap.task,
        staging_depots=list(snap.staging_depots),
        staging_names=dict(snap.staging_names),
        village_meta=new_vm,
        shelter_meta=snap.shelter_meta,
        fire_head_xy=snap.fire_head_xy,
        human_review_required=snap.human_review_required,
        human_review_reason=snap.human_review_reason,
        extra=dict(snap.extra),
    )


def score_travel_time_benchmarks(
    corridors_out: dict[str, dict[str, Any]],
    benchmarks: list[dict[str, Any]],
) -> dict[str, Any]:
    """Score simulated corridor peak travel times against documented travel-time benchmarks (minutes)."""
    errs: list[float] = []
    rows: list[dict[str, Any]] = []
    for bm in benchmarks:
        cname = bm["corridor"]
        obs_min = bm.get("observed_travel_min")
        if obs_min is None or cname not in corridors_out:
            continue
        obs_f = float(obs_min)
        sim_f = float(corridors_out[cname]["peak_min"])
        err = sim_f - obs_f
        errs.append(err)
        rows.append({
            "corridor": cname,
            "observed_min": round(obs_f, 2),
            "observed_range_min": bm.get("observed_range_min"),
            "simulated_peak_min": round(sim_f, 2),
            "free_flow_min": round(float(corridors_out[cname]["free_flow_min"]), 2),
            "peak_multiplier": float(corridors_out[cname]["peak_multiplier"]),
            "signed_err_min": round(err, 2),
            "abs_err_min": round(abs(err), 2),
            "source": bm.get("source", ""),
        })
    if not errs:
        return {"n_matched": 0, "mae_min": None, "rmse_min": None, "max_abs_err_min": None, "rows": []}
    arr = np.asarray(errs, dtype=float)
    return {
        "n_matched": len(errs),
        "mae_min": round(float(np.mean(np.abs(arr))), 3),
        "rmse_min": round(float(np.sqrt(np.mean(arr ** 2))), 3),
        "bias_min": round(float(np.mean(arr)), 3),
        "max_abs_err_min": round(float(np.max(np.abs(arr))), 3),
        "rows": rows,
    }


def score_onset_benchmarks(
    corridors_out: dict[str, dict[str, Any]],
    benchmarks: list[dict[str, Any]],
    *,
    sim_start_offset_s: int = 0,
) -> dict[str, Any]:
    """Score simulated corridor gridlock-onset timing (1.5x or 2.0x) against documented onset times (min)."""
    errs: list[float] = []
    rows: list[dict[str, Any]] = []
    for bm in benchmarks:
        cname = bm["corridor"]
        obs_min = bm.get("observed_onset_min_since_start")
        if obs_min is None or cname not in corridors_out:
            continue
        c = corridors_out[cname]
        sim_s = c.get("first_congested_1_5x_s")
        if sim_s is None:
            sim_s = c.get("first_congested_2x_s")
        if sim_s is None:
            rows.append({
                "corridor": cname,
                "observed_onset_min": float(obs_min),
                "simulated_onset_min": None,
                "signed_err_min": None,
                "peak_multiplier": float(c["peak_multiplier"]),
                "source": bm.get("source", ""),
            })
            continue
        sim_min = (float(sim_s) + float(sim_start_offset_s)) / 60.0
        err = sim_min - float(obs_min)
        errs.append(err)
        rows.append({
            "corridor": cname,
            "observed_onset_min": round(float(obs_min), 1),
            "simulated_onset_min": round(sim_min, 1),
            "signed_err_min": round(err, 1),
            "abs_err_min": round(abs(err), 1),
            "peak_multiplier": float(c["peak_multiplier"]),
            "source": bm.get("source", ""),
        })
    if not errs:
        return {"n_matched": 0, "mae_min": None, "rmse_min": None, "rows": rows}
    arr = np.asarray(errs, dtype=float)
    return {
        "n_matched": len(errs),
        "mae_min": round(float(np.mean(np.abs(arr))), 2),
        "rmse_min": round(float(np.sqrt(np.mean(arr ** 2))), 2),
        "bias_min": round(float(np.mean(arr)), 2),
        "rows": rows,
    }


def load_dem_npz(path: Path) -> tuple[np.ndarray, float, float, float]:
    """Load Copernicus DEM GLO-30 .npz (z, lon0, lat1, step)."""
    with np.load(path) as d:
        return np.asarray(d["z"], dtype=float), float(d["lon0"]), float(d["lat1"]), float(d["step"])


def dem_elev_slope_ll(
    dem: tuple[np.ndarray, float, float, float] | None,
    lon: float,
    lat: float,
) -> tuple[float | None, float]:
    if dem is None:
        return None, 0.0
    z, lon0, lat1, step = dem
    ny, nx = z.shape
    def _sample(lo: float, la: float) -> float | None:
        c = (lo - lon0) / step
        r = (lat1 - la) / step
        if c < 0.0 or r < 0.0 or c > nx - 1 or r > ny - 1:
            return None
        r0 = min(ny - 2, max(0, int(math.floor(r))))
        c0 = min(nx - 2, max(0, int(math.floor(c))))
        fr, fc = r - r0, c - c0
        vals = (z[r0, c0], z[r0, c0 + 1], z[r0 + 1, c0], z[r0 + 1, c0 + 1])
        if all(math.isfinite(v) for v in vals):
            return float((1 - fr) * (1 - fc) * vals[0] + (1 - fr) * fc * vals[1] + fr * (1 - fc) * vals[2] + fr * fc * vals[3])
        fin = [float(v) for v in vals if math.isfinite(v)]
        return float(np.mean(fin)) if fin else None

    h0 = _sample(lon, lat)
    if h0 is None:
        return None, 0.0
    hpx, hmx = _sample(lon + step, lat), _sample(lon - step, lat)
    hpy, hmy = _sample(lon, lat + step), _sample(lon, lat - step)
    if None not in (hpx, hmx, hpy, hmy):
        dx = 2.0 * step * 111320.0 * math.cos(math.radians(lat))
        dy = 2.0 * step * 111320.0
        slope = 100.0 * math.hypot((hpx - hmx) / dx, (hpy - hmy) / dy)  # type: ignore[operator]
        return h0, float(min(120.0, slope))
    return h0, 0.0


def build_dynamic_graph_from_json(
    raw: dict[str, Any],
    *,
    H: int,
    cell_close_s: dict[int, int] | None = None,
    origin_nodes: list[int] | None = None,
    shelter_nodes: list[int] | None = None,
) -> tuple[DynamicGraph, dict[str, int], list[tuple[float, float]], list[int]]:
    """Convert a wfgrl or wildfireguardian-forecast graph.json dict into a DynamicGraph."""
    nodes = raw["nodes"]
    nidx = {str(n["id"]): i for i, n in enumerate(nodes)}
    node_xy = [(float(n["x"]), float(n["y"])) for n in nodes]
    grid = raw.get("grid")
    if grid:
        x0, y0, res = float(grid["x0"]), float(grid["y0"]), float(grid["resolution"])
        w, hh = int(grid["width"]), int(grid["height"])
        node_cell = [
            min(max(int((y - y0) // res), 0), hh - 1) * w + min(max(int((x - x0) // res), 0), w - 1)
            for x, y in node_xy
        ]
    else:
        node_cell = [0] * len(nodes)

    edges_raw = raw["edges"]
    eidx = {str(e["id"]): i for i, e in enumerate(edges_raw)}
    tail: list[int] = []
    head: list[int] = []
    D: list[int] = []
    rev_edge: list[int | None] = []
    length_m: list[float] = []
    edge_names: list[str | None] = []
    edge_classes: list[str | None] = []
    source_ways: list[int | None] = []
    close_s = cell_close_s or {}
    B: list[list[tuple[int, int]]] = []

    for e in edges_raw:
        u = nidx[str(e["u"])]
        v = nidx[str(e["v"])]
        dt_e = max(1, int(e["travel_ticks"]))
        tail.append(u)
        head.append(v)
        D.append(dt_e)
        rv = e.get("reverse_edge")
        rev_edge.append(eidx.get(str(rv)) if rv is not None else None)
        lm = e.get("length_m")
        if lm is None:
            lm = math.hypot(node_xy[v][0] - node_xy[u][0], node_xy[v][1] - node_xy[u][1])
        length_m.append(max(1.0, float(lm)))
        nm = e.get("name") or e.get("ref")
        edge_names.append(str(nm) if nm else None)
        cls = e.get("highway") or e.get("class")
        edge_classes.append(str(cls) if cls else None)
        sw = e.get("source_way")
        source_ways.append(int(sw) if sw is not None else None)
        lo = None
        for seg in e.get("segments", ()):
            bc = close_s.get(int(seg["cell"]))
            if bc is None:
                continue
            fl = math.floor(dt_e * float(seg["end"]))
            s_val = max(bc - fl, 0)
            if lo is None or s_val < lo:
                lo = s_val
        if lo is not None and lo <= H:
            B.append([(lo, H)])
        else:
            B.append([])

    forbidden = {
        (eidx[str(a)], eidx[str(b)])
        for a, b in raw.get("forbidden_turns", [])
        if str(a) in eidx and str(b) in eidx
    }

    n_nodes = len(nodes)
    E = len(edges_raw)
    sh_set = set(shelter_nodes or [])
    orig_set = set(origin_nodes or [])
    waitable = [False] * n_nodes
    VBlock: list[list[tuple[int, int]]] = [[] for _ in range(n_nodes)]
    W: list[list[tuple[int, int]]] = [[] for _ in range(n_nodes)]
    for v in orig_set | sh_set:
        if 0 <= v < n_nodes:
            waitable[v] = True
            bv = close_s.get(node_cell[v])
            if bv is not None and bv <= H:
                VBlock[v] = [(bv, H)]
                W[v] = [(max(bv - 1, 0), H)]
    A: list[list[tuple[int, int]]] = [[] for _ in range(E)]
    for j in range(E):
        hv = head[j]
        if hv in sh_set:
            bs = close_s.get(node_cell[hv])
            hi = H - DWELL_SHELTER_S
            if bs is not None:
                hi = min(hi, max(bs - DWELL_SHELTER_S, 0) - 1)
            if hi >= 0:
                A[j] = [(0, hi)]

    g = DynamicGraph(
        H=H,
        n_nodes=n_nodes,
        tail=tail,
        head=head,
        D=D,
        waitable=waitable,
        forbidden=forbidden,
        B=B,
        W=W,
        VBlock=VBlock,
        A=A,
        length_m=length_m,
        reverse_edge=rev_edge,
        node_xy=node_xy,
        edge_names=edge_names,
        edge_classes=edge_classes,
        source_ways=source_ways,
    )
    return g, nidx, node_xy, node_cell


def load_graph_json_any(path: Path) -> dict[str, Any]:
    if path.suffix == ".gz":
        with gzip.open(path, "rt", encoding="utf-8") as f:
            return json.load(f)
    return json.loads(path.read_text(encoding="utf-8"))


def save_json(path: Path, obj: Any, *, compact: bool = False) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    if compact:
        path.write_text(json.dumps(obj, separators=(",", ":"), ensure_ascii=False) + "\n", encoding="utf-8")
    else:
        path.write_text(json.dumps(obj, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return path
