#!/usr/bin/env python3
"""Experiment 6 Part 1B & 1C: Strictly Zero-Clairvoyance Closed-Loop Replanning + Deterministic HiGHS Check.

Closes Audit Findings #2 and #3 from `wfg-exp4-audit` and fixes the observation-scope bug:
  1. Received-Only Causal Telemetry Feed & Hidden-Future Invariance:
     - `CausalTelemetryFeed` derives its fixed sensor/report topology strictly from planning-time
       `(g_nom, initial_holds)` at `t = 0` — NEVER from `d_td_real.profiles`, `B_unheld`, `V_unheld`,
       `surv_holds`, or any ensemble generator object `wm`.
     - Delivers ONLY received-only packets with `received_t <= t_tel` (quantized to delivery ticks
       after `fire_delay_s` / `speed_delay_s`, with partial non-arterial coverage `fire_coverage_frac`,
       fixed arterial speed detectors at `speed_sensor_stride`, corridor crew reports, and completed
       van-probe traversals / local encounters with `t_arr <= t_tel`).
     - In-transit vans stay in `IN_TRANSIT` across telemetry boundaries so neither `V_true[head]`
       nor van-probe receipts are evaluated before physical arrival `transit_arr_t <= t_tel`.
     - Explicit `verify_hidden_future_invariance` verifies that mutating `g_real.B`, `g_real.VBlock`,
       and `d_td_real` (including inserting brand-new future-profiled edges) strictly for `t > T_cut`
       produces bit-exact identical observations, controller state digests, and van states up to `T_cut`.
  2. AST-Enforced Zero Clairvoyance (`verify_zero_clairvoyance_ast`):
     - Verifies `0` forbidden oracle/true-wind/true-world symbols inside `CausalClosedLoopController`,
       `CausalObservation`, and all helper functions, AND verifies `CausalTelemetryFeed` never reads
       `.profiles`, `surv_holds`, `B_unheld_arr`, or `V_unheld_arr`.
  3. Deterministic HiGHS Reproducibility (`src/deterministic_milp.py`):
     - Runs `FleetContext.certify_schedule({})` inside `deterministic_highs_context` (zero wall-clock
       `time_limit`, `node_limit=2000`, `random_seed=42`, `threads=1`, `presolve=True`) across 4
       snapshots x 2 configs (`E1` nominal severe, `E2` 2.0x abort-safe) x 5 repeats (including
       concurrent CPU stress on the final repeat), verifying identical schedule SHA-256 digests,
       objective tuples, and raw `mip_node_count` lists.
  4. Equal-Staging Fairness Comparison:
     - Evaluates `E1`, `E2`, `E3`, and `CL_E3_clean` from IDENTICAL staging depots (both default
       depots AND green-hub staging reported side-by-side) across 4 snapshots x 10 OOS worlds =
       40 simulated worlds, across multiple received-only feed regimes plus a no-replan causal
       comparator.

All numbers are model outputs in simulated scenarios on reconstructed fire timing.
"""
from __future__ import annotations

import argparse
import ast
import hashlib
import json
import math
import os
import sys
import threading
import time
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Callable

os.environ["OMP_NUM_THREADS"] = "1"
os.environ["OPENBLAS_NUM_THREADS"] = "1"
os.environ["MKL_NUM_THREADS"] = "1"

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.abort_safety import build_conservative_escape_graph, make_abort_trip_filter
from src.corridors import build_corridors_g3_reach_aware
from src.ctm_traffic import (
    CTMNetwork,
    EscapeOracleTD,
    TimeDependentTravelTimes,
    build_snapshot_ctm,
    enforce_fifo_knots,
    eval_td_round_trip_all_villages,
    run_ctm_simulation,
    solve_fleet_schedule_td,
    verify_trips_on_td_world,
)
from src.data_loader import (
    DWELL_SHELTER_S,
    RealSnapshot,
    load_camp_fire_snapshot,
    load_uiseong_andong_snapshot,
)
from src.deterministic_milp import deterministic_highs_context, serialize_trips_digest
from src.fire_ensemble import (
    _crew_corridor_reach_from_dist,
    _police_corridor_reach_from_dist,
    _staging_node_arrivals_td,
    build_ensemble_quantile_escape_envelope,
    generate_fire_ensemble,
    select_green_ensemble_hubs,
    wilson_ci95,
)
from src.fleet import CREW_REACH_BUFFER_S, CertifiedTrip, FleetConfig, FleetContext, compute_crew_reachability
from src.lahaina_loader import load_lahaina_snapshot
from src.model import INF_TIME, DynamicGraph, contains_iv
from src.robust_envelope import attach_fixed_corridor_partition, compute_crew_node_arrivals, scale_snapshot_fire_speed
from src.solvers import solve_p3_parametric
from src.traffic_contraflow import (
    POLICE_REACH_BUFFER_S,
    apply_police_contraflow,
    build_police_corridors,
    build_snapshot_congestion,
    clone_snapshot_with_graph,
)


# ---------------------------------------------------------------------------
# Automated AST / Static Zero-Clairvoyance Verifier
# ---------------------------------------------------------------------------

FORBIDDEN_CLAIRVOYANT_NAMES = frozenset({
    "esc_oracle_true",
    "B_true",
    "B_true_arr",
    "B_true_list",
    "B_unheld_arr",
    "V_true",
    "V_true_arr",
    "V_true_list",
    "V_unheld_arr",
    "W_true",
    "g_real",
    "d_td_real",
    "d_td_smoke",
    "d_real",
    "g_true_unheld",
    "d_td_true",
    "surv_holds",
    "wm",
    "world_member",
    "oos_worlds",
    "ctm_w",
    "spec",
    "spot_ignitions_s",
    "spot_xy",
    "true_wind",
    "wx",
    "wy",
})

CONTROLLER_AST_TARGETS = frozenset({
    "CausalObservation",
    "CausalClosedLoopController",
    "_clone_graph_from_causal_arrays",
    "_check_causal_outbound_pnr",
    "_check_causal_inbound_valid",
    "_causal_trip_still_valid",
})

FEED_FORBIDDEN_NAMES = frozenset({
    "profiles",
    "surv_holds",
    "B_unheld_arr",
    "V_unheld_arr",
    "esc_oracle_true",
    "wm",
    "d_td_real",
    "d_td_smoke",
})

FEED_AST_TARGETS = frozenset({
    "CausalFeedConfig",
    "CausalFeedTopology",
    "build_causal_feed_topology",
    "CausalTelemetryFeed",
})


def _scan_ast_symbols(
    tree: ast.AST,
    target_symbols: frozenset[str],
    forbidden_names: frozenset[str],
) -> tuple[list[dict], set[str]]:
    violations: list[dict] = []
    found_targets: set[str] = set()
    for node in tree.body:  # type: ignore[attr-defined]
        if isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)) and node.name in target_symbols:
            found_targets.add(node.name)
            for sub in ast.walk(node):
                if isinstance(sub, ast.Name) and sub.id in forbidden_names:
                    violations.append({"symbol": node.name, "line": getattr(sub, "lineno", -1), "kind": "Name", "identifier": sub.id})
                elif isinstance(sub, ast.Attribute) and sub.attr in forbidden_names:
                    violations.append({"symbol": node.name, "line": getattr(sub, "lineno", -1), "kind": "Attribute", "identifier": sub.attr})
                elif isinstance(sub, ast.arg) and sub.arg in forbidden_names:
                    violations.append({"symbol": node.name, "line": getattr(sub, "lineno", -1), "kind": "Arg", "identifier": sub.arg})
    return violations, found_targets


def verify_zero_clairvoyance_ast(
    source_code: str,
    *,
    target_symbols: frozenset[str] = CONTROLLER_AST_TARGETS,
    forbidden_names: frozenset[str] = FORBIDDEN_CLAIRVOYANT_NAMES,
    check_feed_boundary: bool = True,
) -> tuple[bool, list[dict]]:
    """Statically parse `source_code` and verify zero clairvoyant references inside controller (and feed) symbols."""
    tree = ast.parse(source_code)
    violations, found_targets = _scan_ast_symbols(tree, target_symbols, forbidden_names)
    missing = sorted(target_symbols - found_targets)
    if missing:
        violations.append({"symbol": "<module>", "line": 0, "kind": "MissingTarget", "identifier": ",".join(missing)})

    if check_feed_boundary:
        f_viols, f_found = _scan_ast_symbols(tree, FEED_AST_TARGETS, FEED_FORBIDDEN_NAMES)
        violations.extend(f_viols)
        f_missing = sorted(FEED_AST_TARGETS - f_found)
        if f_missing:
            violations.append({"symbol": "<feed>", "line": 0, "kind": "MissingTarget", "identifier": ",".join(f_missing)})

    return len(violations) == 0, violations


# ---------------------------------------------------------------------------
# Strictly Received-Only Causal Telemetry Feed (World-Independent Topology)
# ---------------------------------------------------------------------------

ARTERIAL_CLASSES = frozenset({
    "motorway", "trunk", "primary",
    "motorway_link", "trunk_link", "primary_link",
})


@dataclass(frozen=True)
class CausalFeedConfig:
    """Configuration for a strictly received-only causal observation feed."""
    name: str = "received_only_partial_delayed"
    fire_coverage_frac: float = 0.50   # Share of non-arterial edges emitting delayed dispatch/satellite reports
    fire_delay_s: int = 300            # Telemetry reporting lag for non-crew fire-block reports
    speed_sensor_stride: int = 2       # Keep 1 in N fixed arterial detector edges (world-independent)
    speed_delay_s: int = 300           # Telemetry lag for fixed arterial speed detectors
    seed: int = 20261216               # Deterministic sensor/packet-delivery mask seed
    enable_replan: bool = True         # Allow online replanning / proactive aborts (False = causal open-loop)


@dataclass(frozen=True)
class CausalFeedTopology:
    """Fixed sensor topology constructed purely from planning-time `(g_nom, initial_holds)`."""
    speed_sensor_edges: tuple[int, ...]
    crew_monitored_edges: frozenset[int]
    fire_report_edges: tuple[int, ...]
    fire_report_nodes: tuple[int, ...]
    edge_delay_s: dict[int, int]
    node_delay_s: dict[int, int]


def _det_keep(seed: int, salt: int, idx: int, frac: float) -> bool:
    if frac <= 0.0:
        return False
    if frac >= 1.0:
        return True
    h = hashlib.blake2b(f"{seed}:{salt}:{idx}".encode("ascii"), digest_size=8).digest()
    val = int.from_bytes(h, "big") / float(1 << 64)
    return val < frac


def build_causal_feed_topology(
    g_nom: DynamicGraph,
    initial_holds: dict[int, int],
    feed_cfg: CausalFeedConfig,
) -> CausalFeedTopology:
    """Build world-independent sensor/report sets strictly from `g_nom` and `initial_holds`."""
    classes = g_nom.edge_classes
    arterials = [
        e for e in range(g_nom.n_edges)
        if classes is not None and e < len(classes) and classes[e] in ARTERIAL_CLASSES
    ]
    if not arterials:
        # Synthetic graph without OSM highway tags: pick deterministic subset of edges
        arterials = list(range(0, g_nom.n_edges, max(1, feed_cfg.speed_sensor_stride * 2)))
    stride = max(1, int(feed_cfg.speed_sensor_stride))
    speed_edges = tuple(arterials[::stride])
    speed_set = set(speed_edges)

    crew_edges_set: set[int] = set()
    for cid in initial_holds:
        c_obj = g_nom.corridors.get(int(cid))
        if c_obj is not None:
            crew_edges_set.update(int(e) for e in c_obj.edges)

    fire_edges: list[int] = []
    edge_delay: dict[int, int] = {}
    f_delay = max(0, int(feed_cfg.fire_delay_s))
    for e in range(g_nom.n_edges):
        if e in crew_edges_set:
            fire_edges.append(e)
            edge_delay[e] = 0
        elif e in speed_set or _det_keep(feed_cfg.seed, 17, e, feed_cfg.fire_coverage_frac):
            fire_edges.append(e)
            edge_delay[e] = f_delay

    fire_nodes: list[int] = []
    node_delay: dict[int, int] = {}
    for u in range(g_nom.n_nodes):
        if _det_keep(feed_cfg.seed, 31, u, feed_cfg.fire_coverage_frac):
            fire_nodes.append(u)
            node_delay[u] = f_delay

    return CausalFeedTopology(
        speed_sensor_edges=speed_edges,
        crew_monitored_edges=frozenset(crew_edges_set),
        fire_report_edges=tuple(fire_edges),
        fire_report_nodes=tuple(fire_nodes),
        edge_delay_s=edge_delay,
        node_delay_s=node_delay,
    )


class CausalTelemetryFeed:
    """Delivers strictly received-only causal packets with `received_t <= t_tel`."""

    def __init__(
        self,
        topology: CausalFeedTopology,
        feed_cfg: CausalFeedConfig,
        *,
        cadence_s: int,
        td_step_s: int,
    ):
        self.topology = topology
        self.feed_cfg = feed_cfg
        self.cadence_s = max(1, int(cadence_s))
        self.td_step_s = max(1, int(td_step_s))
        self.van_blocked_edges: dict[int, int] = {}
        self.van_burned_nodes: dict[int, int] = {}
        self.van_speed_receipts: list[tuple[int, int, int]] = []  # (received_t, edge_id, elapsed_s)
        self._delivered_edges: set[int] = set()
        self._delivered_nodes: set[int] = set()
        self._pending_edge_ids = np.array(topology.fire_report_edges, dtype=np.int64)
        self._pending_edge_delays = np.array([topology.edge_delay_s[e] for e in topology.fire_report_edges], dtype=np.int64)
        self._pending_node_ids = np.array(topology.fire_report_nodes, dtype=np.int64)
        self._pending_node_delays = np.array([topology.node_delay_s[u] for u in topology.fire_report_nodes], dtype=np.int64)
        self._probe_cursor: int = 0
        self.n_speed_readings_total: int = 0
        self.n_fire_edge_packets_total: int = 0

    def record_van_block(self, edge_id: int | None, node_id: int | None, t_enc: int) -> None:
        if edge_id is not None:
            e = int(edge_id)
            if t_enc < self.van_blocked_edges.get(e, INF_TIME):
                self.van_blocked_edges[e] = int(t_enc)
        if node_id is not None:
            u = int(node_id)
            if t_enc < self.van_burned_nodes.get(u, INF_TIME):
                self.van_burned_nodes[u] = int(t_enc)

    def record_van_traversal(self, edge_id: int, elapsed_s: int, t_arr: int) -> None:
        self.van_speed_receipts.append((int(t_arr), int(edge_id), int(elapsed_s)))

    def _quantize_receipt(self, t_event: int, delay_s: int, t_tel: int) -> int:
        t_avail = int(t_event) + int(delay_s)
        if t_avail <= 0:
            return 0
        t_scan = int(math.ceil(t_avail / float(self.cadence_s))) * self.cadence_s
        return min(int(t_tel), t_scan)

    def build_observation(
        self,
        t_tel: int,
        edge_block_onsets: list[int],
        node_block_onsets: list[int],
        travel_time_fn: Callable[[int, int], int],
        live_holds: dict[int, int],
        g_nom: DynamicGraph,
    ) -> "CausalObservation":
        """Build a strictly received-only `CausalObservation` at `t_tel`.

        Never inspects `.profiles` or unheld/future oracle structures.
        """
        t_now = int(t_tel)
        new_e_ids: list[int] = []
        new_e_ts: list[int] = []
        new_n_ids: list[int] = []
        new_n_ts: list[int] = []

        # 1. Fixed/delayed fire-report feed (only edges/nodes whose packet arrived <= t_now)
        if self._pending_edge_ids.size > 0:
            eb_arr = np.asarray(edge_block_onsets, dtype=np.int64)
            avail_e = eb_arr[self._pending_edge_ids] + self._pending_edge_delays
            hit_e = avail_e <= t_now
            if np.any(hit_e):
                for e_val, tb_val, d_val in zip(
                    self._pending_edge_ids[hit_e].tolist(),
                    eb_arr[self._pending_edge_ids[hit_e]].tolist(),
                    self._pending_edge_delays[hit_e].tolist(),
                ):
                    if e_val in self._delivered_edges:
                        continue
                    t_rep = self._quantize_receipt(tb_val, d_val, t_now)
                    self._delivered_edges.add(e_val)
                    new_e_ids.append(e_val)
                    new_e_ts.append(t_rep)
                keep_e = ~hit_e
                self._pending_edge_ids = self._pending_edge_ids[keep_e]
                self._pending_edge_delays = self._pending_edge_delays[keep_e]

        if self._pending_node_ids.size > 0:
            vb_arr = np.asarray(node_block_onsets, dtype=np.int64)
            avail_n = vb_arr[self._pending_node_ids] + self._pending_node_delays
            hit_n = avail_n <= t_now
            if np.any(hit_n):
                for u_val, tv_val, d_val in zip(
                    self._pending_node_ids[hit_n].tolist(),
                    vb_arr[self._pending_node_ids[hit_n]].tolist(),
                    self._pending_node_delays[hit_n].tolist(),
                ):
                    if u_val in self._delivered_nodes:
                        continue
                    t_rep = self._quantize_receipt(tv_val, d_val, t_now)
                    self._delivered_nodes.add(u_val)
                    new_n_ids.append(u_val)
                    new_n_ts.append(t_rep)
                keep_n = ~hit_n
                self._pending_node_ids = self._pending_node_ids[keep_n]
                self._pending_node_delays = self._pending_node_delays[keep_n]

        # 2. Immediate van-encounter reports (only those with t_enc <= t_now)
        for e, t_enc in sorted(self.van_blocked_edges.items()):
            if t_enc <= t_now and e not in self._delivered_edges:
                self._delivered_edges.add(e)
                new_e_ids.append(e)
                new_e_ts.append(t_enc)
        for u, t_enc in sorted(self.van_burned_nodes.items()):
            if t_enc <= t_now and u not in self._delivered_nodes:
                self._delivered_nodes.add(u)
                new_n_ids.append(u)
                new_n_ts.append(t_enc)

        # 3. Fixed arterial speed detectors (snapped to knot <= t_now - speed_delay_s; zero forward interpolation)
        obs_speeds: dict[int, int] = {}
        t_meas_raw = t_now - max(0, int(self.feed_cfg.speed_delay_s))
        if t_meas_raw >= 0:
            t_meas = (t_meas_raw // self.td_step_s) * self.td_step_s
            for e in self.topology.speed_sensor_edges:
                obs_speeds[int(e)] = int(travel_time_fn(int(e), t_meas))

        # 4. Completed van-probe travel-time receipts (only those with t_arr <= t_now)
        remaining_probes: list[tuple[int, int, int]] = []
        for t_arr, e, elap in self.van_speed_receipts[self._probe_cursor:]:
            if t_arr <= t_now:
                obs_speeds[int(e)] = max(obs_speeds.get(int(e), 0), int(elap))
            else:
                remaining_probes.append((t_arr, e, elap))
        self.van_speed_receipts = remaining_probes
        self._probe_cursor = 0

        # 5. Corridor hold overruns detected strictly from RECEIVED blocked edges (never from oracle hold survival!)
        overruns: list[int] = []
        for cid in sorted(live_holds.keys()):
            c_obj = g_nom.corridors.get(int(cid))
            if c_obj is not None and any(int(e) in self._delivered_edges for e in c_obj.edges):
                overruns.append(int(cid))

        self.n_fire_edge_packets_total += len(new_e_ids)
        self.n_speed_readings_total += len(obs_speeds)

        return CausalObservation(
            t_obs=t_now,
            obs_edge_ids=np.array(new_e_ids, dtype=np.int64),
            obs_edge_times=np.array(new_e_ts, dtype=np.int64),
            obs_node_ids=np.array(new_n_ids, dtype=np.int64),
            obs_node_times=np.array(new_n_ts, dtype=np.int64),
            obs_edge_travel_s=obs_speeds,
            overrun_hold_cids=overruns,
        )


# ---------------------------------------------------------------------------
# Strictly Causal Controller Boundary (AST-Audited Zero Clairvoyance)
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class CausalObservation:
    """Strictly causal observation packet at `t_obs` containing ONLY received data with `t_received <= t_obs`."""
    t_obs: int
    obs_edge_ids: np.ndarray
    obs_edge_times: np.ndarray
    obs_node_ids: np.ndarray
    obs_node_times: np.ndarray
    obs_edge_travel_s: dict[int, int]
    overrun_hold_cids: list[int]


def _clone_graph_from_causal_arrays(
    template: DynamicGraph,
    b_arr: np.ndarray,
    v_arr: np.ndarray,
    w_arr: np.ndarray,
) -> DynamicGraph:
    horizon = template.H
    n_edges = template.n_edges
    n_nodes = template.n_nodes
    b_list = b_arr.tolist()
    v_list = v_arr.tolist()
    w_list = w_arr.tolist()
    new_b = [[(tb, horizon)] if tb <= horizon else [] for tb in b_list]
    new_v = [[(tv, horizon)] if tv <= horizon else [] for tv in v_list]
    new_w = [[(tw, horizon)] if tw <= horizon else [] for tw in w_list]
    new_a: list[list[tuple[int, int]]] = [[] for _ in range(n_edges)]
    tmpl_a = template.A
    tmpl_head = template.head
    for e in range(n_edges):
        if not tmpl_a[e]:
            continue
        hd = tmpl_head[e]
        hi = horizon - DWELL_SHELTER_S
        vh = v_list[hd]
        if vh <= horizon:
            hi = min(hi, max(vh - DWELL_SHELTER_S, 0) - 1)
        if hi >= 0:
            new_a[e] = [(0, hi)]
    new_an: dict[int, list[tuple[int, int]]] = {}
    for u, ivs in template.AN.items():
        if not ivs:
            continue
        hi = horizon - DWELL_SHELTER_S
        vu = v_list[u]
        if vu <= horizon:
            hi = min(hi, max(vu - DWELL_SHELTER_S, 0) - 1)
        if hi >= 0:
            new_an[u] = [(0, hi)]

    g = DynamicGraph.__new__(DynamicGraph)
    g.H = horizon
    g.n_nodes = n_nodes
    g.tail = template.tail
    g.head = template.head
    g.D = list(template.D)
    g.waitable = template.waitable
    g.forbidden = template.forbidden
    g.B = new_b
    g.W = new_w
    g.VBlock = new_v
    g.A = new_a
    g.AN = new_an
    g.length_m = template.length_m
    g.reverse_edge = template.reverse_edge
    g.corridor_of_edge = template.corridor_of_edge
    g.corridors = template.corridors
    g.node_xy = template.node_xy
    g.edge_names = template.edge_names
    g.edge_classes = template.edge_classes
    g.source_ways = template.source_ways
    g.out = template.out
    g.inc = template.inc
    g.pred_edges = template.pred_edges
    g.succ_edges = template.succ_edges
    return g


def _check_causal_outbound_pnr(
    node: int,
    t_cur: int,
    last_edge: int | None,
    edge_idx: int,
    trip: CertifiedTrip | None,
    g_obs_plan: DynamicGraph,
    d_obs: TimeDependentTravelTimes,
    oracle_obs: EscapeOracleTD,
    tau_load: int,
) -> bool:
    if trip is None:
        return True
    horizon = g_obs_plan.H
    t = t_cur
    le = last_edge
    if not oracle_obs.can_escape_at(node, t, last_edge=le):
        return False
    for idx in range(edge_idx, len(trip.outbound_edges)):
        e, _ = trip.outbound_edges[idx]
        if g_obs_plan.B[e] and t >= g_obs_plan.B[e][0][0]:
            return False
        nt = d_obs.arrival_time(e, t)
        if nt > horizon:
            return False
        nxt = g_obs_plan.head[e]
        if g_obs_plan.VBlock[nxt] and nt >= g_obs_plan.VBlock[nxt][0][0]:
            return False
        is_last = idx == len(trip.outbound_edges) - 1
        if not oracle_obs.can_escape_at(nxt, nt, last_edge=None if is_last else e):
            return False
        t, le = nt, e
    load_end = t + tau_load
    if load_end > horizon:
        return False
    if g_obs_plan.VBlock[trip.village] and load_end >= g_obs_plan.VBlock[trip.village][0][0]:
        return False
    return oracle_obs.can_escape_at(trip.village, load_end, last_edge=None)


def _check_causal_inbound_valid(
    t_cur: int,
    edge_idx: int,
    trip: CertifiedTrip | None,
    g_obs_plan: DynamicGraph,
    d_obs: TimeDependentTravelTimes,
) -> bool:
    if trip is None:
        return True
    horizon = g_obs_plan.H
    t = t_cur
    for idx in range(edge_idx, len(trip.inbound_edges)):
        e, _ = trip.inbound_edges[idx]
        if g_obs_plan.B[e] and t >= g_obs_plan.B[e][0][0]:
            return False
        nt = d_obs.arrival_time(e, t)
        if nt > horizon:
            return False
        nxt = g_obs_plan.head[e]
        if g_obs_plan.VBlock[nxt] and nt >= g_obs_plan.VBlock[nxt][0][0]:
            return False
        t = nt
    if t + DWELL_SHELTER_S > horizon:
        return False
    if trip.inbound_edges:
        last_e = trip.inbound_edges[-1][0]
        if not (g_obs_plan.A[last_e] and contains_iv(g_obs_plan.A[last_e], t)):
            return False
    return True


def _causal_trip_still_valid(
    trip: CertifiedTrip,
    start_node: int,
    earliest_dep: int,
    g_obs_plan: DynamicGraph,
    d_obs: TimeDependentTravelTimes,
    oracle_obs: EscapeOracleTD,
    tau_load: int,
    rem_dem: dict[int, int],
    sh_rem: dict[int, int],
) -> bool:
    if start_node != trip.start_node or rem_dem.get(trip.village, 0) <= 0 or sh_rem.get(trip.shelter, 0) <= 0:
        return False
    t = max(earliest_dep, trip.depart_t)
    horizon = g_obs_plan.H
    if t > horizon or (g_obs_plan.VBlock[start_node] and t >= g_obs_plan.VBlock[start_node][0][0]):
        return False
    if not oracle_obs.can_escape_at(start_node, t, last_edge=None):
        return False
    for idx, (e, _) in enumerate(trip.outbound_edges):
        if g_obs_plan.B[e] and t >= g_obs_plan.B[e][0][0]:
            return False
        nt = d_obs.arrival_time(e, t)
        if nt > horizon:
            return False
        nxt = g_obs_plan.head[e]
        if g_obs_plan.VBlock[nxt] and nt >= g_obs_plan.VBlock[nxt][0][0]:
            return False
        if not oracle_obs.can_escape_at(nxt, nt, last_edge=None if idx == len(trip.outbound_edges) - 1 else e):
            return False
        t = nt
    load_end = t + tau_load
    if load_end > horizon or (g_obs_plan.VBlock[trip.village] and load_end >= g_obs_plan.VBlock[trip.village][0][0]):
        return False
    if not oracle_obs.can_escape_at(trip.village, load_end, last_edge=None):
        return False
    t = load_end
    for e, _ in trip.inbound_edges:
        if g_obs_plan.B[e] and t >= g_obs_plan.B[e][0][0]:
            return False
        nt = d_obs.arrival_time(e, t)
        if nt > horizon:
            return False
        nxt = g_obs_plan.head[e]
        if g_obs_plan.VBlock[nxt] and nt >= g_obs_plan.VBlock[nxt][0][0]:
            return False
        t = nt
    if t + DWELL_SHELTER_S > horizon:
        return False
    if trip.inbound_edges and not (g_obs_plan.A[trip.inbound_edges[-1][0]] and contains_iv(g_obs_plan.A[trip.inbound_edges[-1][0]], t)):
        return False
    return True


class CausalClosedLoopController:
    """Strictly zero-clairvoyance online replanning controller (AST-audited)."""

    def __init__(
        self,
        *,
        g_nom: DynamicGraph,
        g_esc_0: DynamicGraph,
        d_esc_0: TimeDependentTravelTimes,
        initial_holds: dict[int, int],
        sh_set: set[int],
        tau_load: int,
        nom_wind_unit: tuple[float, float],
        emid: np.ndarray,
        xy: np.ndarray,
    ):
        self.g_nom = g_nom
        self.g_esc_0 = g_esc_0
        self.d_esc_0 = d_esc_0
        self.sh_set = set(sh_set)
        self.tau_load = int(tau_load)
        self.nom_wind_unit = (float(nom_wind_unit[0]), float(nom_wind_unit[1]))
        self.emid = emid
        self.xy = xy

        horizon = g_nom.H
        self.b_nom_arr = np.array([g_nom.B[e][0][0] if g_nom.B[e] else INF_TIME for e in range(g_nom.n_edges)], dtype=np.int64)
        self.v_nom_arr = np.array([g_nom.VBlock[u][0][0] if g_nom.VBlock[u] else INF_TIME for u in range(g_nom.n_nodes)], dtype=np.int64)
        self.b_esc0_arr = np.array([g_esc_0.B[e][0][0] if g_esc_0.B[e] else INF_TIME for e in range(g_esc_0.n_edges)], dtype=np.int64)
        self.v_esc0_arr = np.array([g_esc_0.VBlock[u][0][0] if g_esc_0.VBlock[u] else INF_TIME for u in range(g_esc_0.n_nodes)], dtype=np.int64)
        self.w_esc0_arr = np.array([g_esc_0.W[u][0][0] if g_esc_0.W[u] else INF_TIME for u in range(g_esc_0.n_nodes)], dtype=np.int64)
        self.horizon = horizon

        self.b_obs_arr = self.b_esc0_arr.copy()
        self.v_obs_arr = self.v_esc0_arr.copy()
        self.w_obs_arr = self.w_esc0_arr.copy()
        self.live_holds = dict(initial_holds)
        self.g_obs_esc = g_esc_0
        self.g_obs_plan = g_esc_0.apply_defense(self.live_holds) if self.live_holds else g_esc_0
        self.d_obs = d_esc_0
        self.oracle_obs = EscapeOracleTD(self.g_obs_esc, self.sh_set, self.d_obs)
        self.hat_alpha = 1.0
        self.n_anom_edges = 0
        self.known_blocked_edges: dict[int, int] = {}
        self.known_burned_nodes: dict[int, int] = {}
        self.known_edge_slowdowns: dict[int, tuple[int, int]] = {}  # edge_id -> (k_start, obs_d)
        self._cached_td_profiles: dict[int, list[int]] = {e: list(v) for e, v in d_esc_0.profiles.items()}

    def _estimate_causal_wind_unit(self, obs_e: np.ndarray, obs_t: np.ndarray) -> tuple[float, float]:
        """Estimate spread direction strictly from nominal wind + received observed burned edges."""
        ux_nom, uy_nom = self.nom_wind_unit
        if len(obs_e) < 12:
            return ux_nom, uy_nom
        order = np.argsort(obs_t, kind="mergesort")
        q = max(4, len(order) // 4)
        early_xy = self.emid[obs_e[order[:q]]].mean(axis=0)
        late_xy = self.emid[obs_e[order[-q:]]].mean(axis=0)
        dx = float(late_xy[0] - early_xy[0])
        dy = float(late_xy[1] - early_xy[1])
        norm = math.hypot(dx, dy)
        if norm < 250.0:
            return ux_nom, uy_nom
        bx = 0.5 * ux_nom + 0.5 * (dx / norm)
        by = 0.5 * uy_nom + 0.5 * (dy / norm)
        bn = math.hypot(bx, by)
        return (bx / bn, by / bn) if bn > 1e-6 else (ux_nom, uy_nom)

    def state_digest(self) -> str:
        h = hashlib.sha256()
        h.update(self.b_obs_arr.tobytes())
        h.update(self.v_obs_arr.tobytes())
        h.update(json.dumps({
            "hat_alpha": round(self.hat_alpha, 9),
            "n_anom": self.n_anom_edges,
            "live_holds": sorted(self.live_holds.items()),
            "slowdowns": sorted(self.known_edge_slowdowns.items()),
        }, sort_keys=True, separators=(",", ":")).encode("utf-8"))
        return h.hexdigest()

    def assimilate(self, obs: CausalObservation) -> dict:
        """Update live causal fire/traffic model and rebuild `oracle_obs` strictly from received `obs`."""
        t_obs = int(obs.t_obs)
        horizon = self.horizon

        fire_changed = False
        for eid, et in zip(obs.obs_edge_ids.tolist(), obs.obs_edge_times.tolist()):
            if int(et) > t_obs:
                raise ValueError(f"Causal violation: edge {eid} timestamp {et} > t_obs={t_obs}")
            prev = self.known_blocked_edges.get(int(eid), INF_TIME)
            if int(et) < prev:
                self.known_blocked_edges[int(eid)] = int(et)
                fire_changed = True
        for nid, nt in zip(obs.obs_node_ids.tolist(), obs.obs_node_times.tolist()):
            if int(nt) > t_obs:
                raise ValueError(f"Causal violation: node {nid} timestamp {nt} > t_obs={t_obs}")
            prev = self.known_burned_nodes.get(int(nid), INF_TIME)
            if int(nt) < prev:
                self.known_burned_nodes[int(nid)] = int(nt)
                fire_changed = True

        holds_changed = False
        for cid in obs.overrun_hold_cids:
            if self.live_holds.pop(int(cid), None) is not None:
                holds_changed = True

        step_s = self.d_esc_0.step_s
        n_knots = self.d_esc_0.n_knots
        k_now = min(n_knots - 1, max(0, int(math.ceil(t_obs / float(step_s)))))
        changed_speed_edges: list[int] = []
        for e, obs_d in sorted(obs.obs_edge_travel_s.items()):
            base_d = self.d_esc_0.travel_time(e, t_obs)
            if int(obs_d) > int(base_d):
                prev = self.known_edge_slowdowns.get(int(e))
                if prev is None or int(obs_d) > prev[1]:
                    self.known_edge_slowdowns[int(e)] = (k_now, int(obs_d))
                    changed_speed_edges.append(int(e))

        speed_changed = bool(changed_speed_edges)
        if not fire_changed and not holds_changed and not speed_changed:
            return {
                "hat_alpha": self.hat_alpha,
                "n_obs_edges": int(len(self.known_blocked_edges)),
                "n_anom_edges": self.n_anom_edges,
                "live_holds": len(self.live_holds),
            }

        if fire_changed:
            b_obs = self.b_esc0_arr.copy()
            v_obs = self.v_esc0_arr.copy()
            w_obs = self.w_esc0_arr.copy()

            # 1. Directly received blocked edges & burned nodes (strictly <= t_obs)
            if self.known_blocked_edges:
                items_e = sorted(self.known_blocked_edges.items())
                e_ids = np.array([k for k, _ in items_e], dtype=np.int64)
                e_ts = np.array([v for _, v in items_e], dtype=np.int64)
                b_obs[e_ids] = np.minimum(b_obs[e_ids], e_ts)
            else:
                e_ids = np.empty(0, dtype=np.int64)
                e_ts = np.empty(0, dtype=np.int64)

            if self.known_burned_nodes:
                items_n = sorted(self.known_burned_nodes.items())
                n_ids = np.array([k for k, _ in items_n], dtype=np.int64)
                n_ts = np.array([v for _, v in items_n], dtype=np.int64)
                v_obs[n_ids] = np.minimum(v_obs[n_ids], n_ts)
                w_obs[n_ids] = np.minimum(w_obs[n_ids], np.maximum(0, n_ts - 1))

            # 2. Strictly causal empirical spread-rate ratio from received blocked edges
            hat_alpha = 1.0
            if len(e_ids) > 0:
                nom_t = self.b_nom_arr[e_ids]
                valid_ratio = (e_ts >= 60) & (e_ts <= t_obs) & (nom_t >= 60) & (nom_t <= horizon)
                if np.any(valid_ratio):
                    ratios = nom_t[valid_ratio].astype(float) / np.maximum(1.0, e_ts[valid_ratio].astype(float))
                    hat_alpha = float(np.clip(np.percentile(ratios, 95), 1.0, 2.8))
                    if hat_alpha > 1.05:
                        eff_alpha = hat_alpha * 1.05
                        pos_e = (self.b_nom_arr > 0) & (self.b_nom_arr <= horizon)
                        proj_b = np.maximum(t_obs, np.floor(self.b_nom_arr[pos_e] / eff_alpha).astype(np.int64))
                        b_obs[pos_e] = np.minimum(b_obs[pos_e], proj_b)
                        pos_v = (self.v_nom_arr > 0) & (self.v_nom_arr <= horizon)
                        proj_v = np.maximum(t_obs, np.floor(self.v_nom_arr[pos_v] / eff_alpha).astype(np.int64))
                        v_obs[pos_v] = np.minimum(v_obs[pos_v], proj_v)
                        w_obs[pos_v] = np.minimum(w_obs[pos_v], np.maximum(0, proj_v - 1))

            # 3. Causal anomaly/spot-front projection from received early/unexpected burns
            ux_est, uy_est = self._estimate_causal_wind_unit(e_ids, e_ts)
            n_anom = 0
            if len(e_ids) > 0:
                nom_t = self.b_nom_arr[e_ids]
                anom_mask = (e_ts >= 30) & ((nom_t > horizon) | (e_ts < 0.70 * nom_t))
                anom_e = e_ids[anom_mask]
                anom_t = e_ts[anom_mask]
                n_anom = int(len(anom_e))
                if n_anom > 0:
                    seen_cells: dict[tuple[int, int], tuple[float, float, int]] = {}
                    for ae, at in zip(anom_e.tolist(), anom_t.tolist()):
                        cx = float(self.emid[ae, 0])
                        cy = float(self.emid[ae, 1])
                        key = (int(cx // 500.0), int(cy // 500.0))
                        if key not in seen_cells or at < seen_cells[key][2]:
                            seen_cells[key] = (cx, cy, int(at))
                    v_proj = 0.60 * max(1.25, hat_alpha)
                    r_proj = 900.0
                    for sx, sy, t_det in sorted(seen_cells.values()):
                        dx_e = self.emid[:, 0] - sx
                        dy_e = self.emid[:, 1] - sy
                        al_e = dx_e * ux_est + dy_e * uy_est
                        cr_e = -dx_e * uy_est + dy_e * ux_est
                        eff_d_e = np.hypot(np.where(al_e >= 0.0, al_e / 1.35, al_e / 0.70), cr_e)
                        hit_e = eff_d_e <= r_proj
                        if np.any(hit_e):
                            t_p_e = t_det + np.ceil(eff_d_e[hit_e] / max(0.2, v_proj)).astype(np.int64)
                            t_p_e = np.where(t_p_e <= horizon, t_p_e, INF_TIME)
                            b_obs[hit_e] = np.minimum(b_obs[hit_e], t_p_e)
                        dx_n = self.xy[:, 0] - sx
                        dy_n = self.xy[:, 1] - sy
                        al_n = dx_n * ux_est + dy_n * uy_est
                        cr_n = -dx_n * uy_est + dy_n * ux_est
                        eff_d_n = np.hypot(np.where(al_n >= 0.0, al_n / 1.35, al_n / 0.70), cr_n)
                        hit_n = eff_d_n <= r_proj
                        if np.any(hit_n):
                            t_p_n = t_det + np.ceil(eff_d_n[hit_n] / max(0.2, v_proj)).astype(np.int64)
                            t_p_n = np.where(t_p_n <= horizon, t_p_n, INF_TIME)
                            v_obs[hit_n] = np.minimum(v_obs[hit_n], t_p_n)
                            w_obs[hit_n] = np.minimum(w_obs[hit_n], np.maximum(0, t_p_n - 1))

            self.b_obs_arr = b_obs
            self.v_obs_arr = v_obs
            self.w_obs_arr = w_obs
            self.hat_alpha = hat_alpha
            self.n_anom_edges = n_anom
            self.g_obs_esc = _clone_graph_from_causal_arrays(self.g_esc_0, b_obs, v_obs, w_obs)

        if fire_changed or holds_changed:
            self.g_obs_plan = self.g_obs_esc.apply_defense(self.live_holds) if self.live_holds else self.g_obs_esc

        if speed_changed:
            for e in changed_speed_edges:
                k_start, obs_d = self.known_edge_slowdowns[e]
                prof = list(self.d_esc_0.profiles.get(e, [int(self.d_esc_0.D_base[e])] * n_knots))
                for k_i in range(k_start, n_knots):
                    if obs_d > prof[k_i]:
                        prof[k_i] = int(obs_d)
                self._cached_td_profiles[e] = enforce_fifo_knots(prof, step_s, min_val=int(self.d_esc_0.D_base[e]))
            self.d_obs = TimeDependentTravelTimes(
                D_base=list(self.d_esc_0.D_base), H=horizon, step_s=step_s, profiles=dict(self._cached_td_profiles)
            )

        if fire_changed or speed_changed:
            self.oracle_obs = EscapeOracleTD(self.g_obs_esc, self.sh_set, self.d_obs)
        return {
            "hat_alpha": self.hat_alpha,
            "n_obs_edges": int(len(self.known_blocked_edges)),
            "n_anom_edges": self.n_anom_edges,
            "live_holds": len(self.live_holds),
        }

    def ingest_local_incident(self, edge_id: int | None, node_id: int | None, t_cur: int) -> None:
        """Locally observe a single blocked edge or burning node encountered by a van at `t_cur`."""
        changed = False
        if edge_id is not None and int(t_cur) < self.known_blocked_edges.get(int(edge_id), INF_TIME):
            self.known_blocked_edges[int(edge_id)] = int(t_cur)
            self.b_obs_arr[int(edge_id)] = min(int(self.b_obs_arr[int(edge_id)]), int(t_cur))
            cid = self.g_nom.corridor_of_edge[int(edge_id)] if int(edge_id) < len(self.g_nom.corridor_of_edge) else -1
            if cid in self.live_holds:
                self.live_holds.pop(cid, None)
            changed = True
        if node_id is not None and int(t_cur) < self.known_burned_nodes.get(int(node_id), INF_TIME):
            self.known_burned_nodes[int(node_id)] = int(t_cur)
            self.v_obs_arr[int(node_id)] = min(int(self.v_obs_arr[int(node_id)]), int(t_cur))
            self.w_obs_arr[int(node_id)] = min(int(self.w_obs_arr[int(node_id)]), max(0, int(t_cur) - 1))
            changed = True
        if changed:
            self.g_obs_esc = _clone_graph_from_causal_arrays(self.g_esc_0, self.b_obs_arr, self.v_obs_arr, self.w_obs_arr)
            self.g_obs_plan = self.g_obs_esc.apply_defense(self.live_holds) if self.live_holds else self.g_obs_esc
            self.oracle_obs = EscapeOracleTD(self.g_obs_esc, self.sh_set, self.d_obs)

    def plan_causal_escape(self, node: int, t_cur: int, last_edge: int | None) -> tuple[list[int], int | None, int | None]:
        """Compute escape route EXCLUSIVELY from causal `self.oracle_obs` (zero clairvoyance)."""
        if not self.oracle_obs.can_escape_at(node, t_cur, last_edge=last_edge):
            return [], None, None
        legs, esc_sh, esc_t = self.oracle_obs.reconstruct_escape_legs(node, t_cur, last_edge=last_edge)
        edges = [int(leg[1]) for leg in legs if leg[0] == "EDGE"]
        return edges, esc_sh, esc_t

    def check_outbound_pnr(self, node: int, t_cur: int, last_edge: int | None, edge_idx: int, trip: CertifiedTrip | None) -> bool:
        return _check_causal_outbound_pnr(
            node, t_cur, last_edge, edge_idx, trip, self.g_obs_plan, self.d_obs, self.oracle_obs, self.tau_load
        )

    def check_inbound_valid(self, t_cur: int, edge_idx: int, trip: CertifiedTrip | None) -> bool:
        return _check_causal_inbound_valid(t_cur, edge_idx, trip, self.g_obs_plan, self.d_obs)

    def trip_still_valid(
        self, trip: CertifiedTrip, start_node: int, earliest_dep: int, rem_dem: dict[int, int], sh_rem: dict[int, int]
    ) -> bool:
        return _causal_trip_still_valid(
            trip, start_node, earliest_dep, self.g_obs_plan, self.d_obs, self.oracle_obs, self.tau_load, rem_dem, sh_rem
        )


# ---------------------------------------------------------------------------
# Hidden Ground-Truth Physical World Simulator (Never Accessible by Controller)
# ---------------------------------------------------------------------------

@dataclass
class _VanSimState:
    van_id: int
    state: str
    node: int
    t_cur: int
    last_edge: int | None = None
    trip: CertifiedTrip | None = None
    edge_idx: int = 0
    abort_edges: list[int] = field(default_factory=list)
    abort_idx: int = 0
    abort_carrying_residents: int = 0
    abort_village: int | None = None
    reactive_retries: int = 0
    queue: list[CertifiedTrip] = field(default_factory=list)
    # Continuous-time in-transit state (prevents peeking at V_true[head] before arrival)
    resume_state: str = ""
    transit_edge: int | None = None
    transit_dep_t: int = 0
    transit_arr_t: int = 0
    transit_carrying: int = 0
    transit_village: int | None = None
    pending_recheck: bool = False


def _obs_digest(obs: CausalObservation) -> str:
    h = hashlib.sha256()
    h.update(str(obs.t_obs).encode("ascii"))
    h.update(obs.obs_edge_ids.tobytes())
    h.update(obs.obs_edge_times.tobytes())
    h.update(obs.obs_node_ids.tobytes())
    h.update(obs.obs_node_times.tobytes())
    h.update(json.dumps({
        "speeds": sorted(obs.obs_edge_travel_s.items()),
        "overruns": sorted(obs.overrun_hold_cids),
    }, sort_keys=True, separators=(",", ":")).encode("utf-8"))
    return h.hexdigest()


def _van_snapshot(v: _VanSimState) -> tuple:
    return (
        v.van_id, v.state, v.node, v.t_cur, v.last_edge,
        v.trip.village if v.trip else None,
        v.edge_idx, tuple(v.abort_edges), v.abort_idx,
        v.abort_carrying_residents, v.reactive_retries,
        len(v.queue), v.resume_state, v.transit_edge, v.transit_arr_t, v.pending_recheck,
    )


def _nominal_wind_unit_for_event(event: str) -> tuple[float, float]:
    """Public nominal forecast wind unit vector (known at t=0, NOT true world's rotated wind)."""
    ev = (event or "").lower()
    if "uiseong" in ev:
        deg_toward = 90.0   # West wind blowing East
    elif "camp" in ev:
        deg_toward = 230.0  # NE Jarbo Gap wind blowing SW
    else:
        deg_toward = 245.0  # ENE Lahaina trade wind blowing WSW
    rad = math.radians(deg_toward)
    return (math.sin(rad), math.cos(rad))


def _world_ctm_network(ctm_net_nom: CTMNetwork, gm: DynamicGraph) -> CTMNetwork:
    w_cells = [
        type(c)(
            cell_id=c.cell_id, edges=c.edges, start_node=c.start_node, end_node=c.end_node,
            length_m=c.length_m, eff_length_m=c.eff_length_m, v_free_ms=c.v_free_ms,
            w_back_ms=c.w_back_ms, q_cap_vps=c.q_cap_vps, n_jam=c.n_jam,
            road_class=c.road_class,
            fire_block_s=min((gm.B[e][0][0] if gm.B[e] else INF_TIME) for e in c.edges),
            is_sink=c.is_sink,
        )
        for c in ctm_net_nom.cells
    ]
    return CTMNetwork(
        cells=w_cells, edge_to_cell=ctm_net_nom.edge_to_cell,
        origin_cell_demand=ctm_net_nom.origin_cell_demand,
        origin_cell_fire_s={}, adj_out=ctm_net_nom.adj_out, adj_in=ctm_net_nom.adj_in,
        dt_s=ctm_net_nom.dt_s, H=ctm_net_nom.H,
        total_demand_vehicles=ctm_net_nom.total_demand_vehicles,
    )


def simulate_zero_clairvoyance_world(
    snap_c: RealSnapshot,
    *,
    delta_replan_s: int,
    initial_trips: list[CertifiedTrip],
    initial_holds: dict[int, int],
    initial_starts: list[int],
    g_nom: DynamicGraph,
    g_esc_0: DynamicGraph,
    d_esc_0: TimeDependentTravelTimes,
    g_real: DynamicGraph,
    d_td_real: TimeDependentTravelTimes,
    cfg: FleetConfig,
    trapped_set: set[int],
    threatened_pool: list[int],
    feed_cfg: CausalFeedConfig | None = None,
    feed_topology: CausalFeedTopology | None = None,
    stop_at_t: int | None = None,
    record_trace: bool = False,
) -> dict:
    """Run strictly zero-clairvoyance closed-loop simulation on `(g_real, d_td_real)`.

    The controller NEVER receives `g_real`, `d_td_real`, `surv_holds`, `B_unheld`, or any true oracle.
    """
    H = g_real.H
    t_horizon_stop = H if stop_at_t is None else min(H, int(stop_at_t))
    tau_load = snap_c.task.tau_load
    sh_set = set(snap_c.task.shelters)
    xy = np.array(g_nom.node_xy, dtype=float)
    emid = 0.5 * (xy[np.array(g_nom.tail, dtype=np.int64)] + xy[np.array(g_nom.head, dtype=np.int64)])

    B_true_list = [g_real.B[e][0][0] if g_real.B[e] else INF_TIME for e in range(g_real.n_edges)]
    V_true_list = [g_real.VBlock[u][0][0] if g_real.VBlock[u] else INF_TIME for u in range(g_real.n_nodes)]
    fcfg = feed_cfg if feed_cfg is not None else CausalFeedConfig()
    topo = feed_topology if feed_topology is not None else build_causal_feed_topology(g_nom, initial_holds, fcfg)
    feed = CausalTelemetryFeed(topo, fcfg, cadence_s=delta_replan_s, td_step_s=d_td_real.step_s)

    controller = CausalClosedLoopController(
        g_nom=g_nom,
        g_esc_0=g_esc_0,
        d_esc_0=d_esc_0,
        initial_holds=initial_holds,
        sh_set=sh_set,
        tau_load=tau_load,
        nom_wind_unit=_nominal_wind_unit_for_event(snap_c.event),
        emid=emid,
        xy=xy,
    )

    rem_dem = {v: int(snap_c.village_meta[v].demand_residents) for v in threatened_pool}
    sh_rem = {s: int(snap_c.shelter_meta[s].capacity) for s in snap_c.task.shelters}

    by_van: dict[int, list[CertifiedTrip]] = {f: [] for f in range(cfg.F)}
    for tr in initial_trips:
        by_van.setdefault(tr.van_id, []).append(tr)
    vans: list[_VanSimState] = []
    for f in range(cfg.F):
        seq = sorted(by_van.get(f, []), key=lambda x: (x.trip_index, x.depart_t))
        start_n = seq[0].start_node if seq else initial_starts[f % len(initial_starts)]
        vans.append(_VanSimState(van_id=f, state="IDLE_SHELTER", node=start_n, t_cur=0, queue=seq))

    completed_trips = 0
    completed_residents = 0
    safe_aborts_proactive = 0
    safe_aborts_reactive = 0
    reroutes_inbound = 0
    entrapments = 0
    entrapped_details: list[dict] = []
    replan_latencies_s: list[float] = []
    replan_triggers = 0
    trace_log: list[dict] = []

    def _query_travel_time(e: int, t: int) -> int:
        return int(d_td_real.travel_time(e, t))

    def _trigger_causal_reactive_abort(
        van: _VanSimState, phase: str, edge_id: int | None, carrying: int, village_id: int | None = None
    ) -> None:
        nonlocal safe_aborts_reactive, entrapments
        node_hit = van.node if van.t_cur >= V_true_list[van.node] else None
        feed.record_van_block(edge_id, node_hit, van.t_cur)
        controller.ingest_local_incident(edge_id, node_hit, van.t_cur)
        if node_hit is not None or van.reactive_retries >= 3:
            entrapments += 1
            van.state = "INCAPACITATED"
            entrapped_details.append({"van": van.van_id, "phase": phase, "node": van.node, "edge": edge_id, "t": van.t_cur})
            return
        edges, esc_sh, esc_t = controller.plan_causal_escape(van.node, van.t_cur, van.last_edge)
        if edges or (van.node in sh_set and esc_sh == van.node):
            van.reactive_retries += 1
            safe_aborts_reactive += 1
            van.state = "ABORTING"
            van.abort_edges = edges
            van.abort_idx = 0
            van.abort_carrying_residents = carrying if (carrying > 0 and esc_t is not None and esc_t + DWELL_SHELTER_S <= H) else 0
            van.abort_village = village_id if van.abort_carrying_residents > 0 else None
            van.trip = None
            van.queue = []
            van.pending_recheck = False
        else:
            entrapments += 1
            van.state = "INCAPACITATED"
            entrapped_details.append({"van": van.van_id, "phase": phase, "node": van.node, "edge": edge_id, "t": van.t_cur})

    def _begin_edge(
        van: _VanSimState, e: int, phase_name: str, resume_state: str, t_limit: int,
        carrying: int = 0, village_id: int | None = None
    ) -> bool:
        """Start traversing edge `e` at `van.t_cur <= t_limit`. Returns True if traversal completed <= t_limit."""
        if van.t_cur >= B_true_list[e]:
            _trigger_causal_reactive_abort(van, f"{phase_name}_edge", e, carrying=carrying, village_id=village_id)
            return False
        nt = d_td_real.arrival_time(e, van.t_cur)
        if nt > H:
            van.state = "DONE"
            return False
        if nt > t_limit:
            van.resume_state = resume_state
            van.transit_edge = e
            van.transit_dep_t = van.t_cur
            van.transit_arr_t = nt
            van.transit_carrying = carrying
            van.transit_village = village_id
            van.state = "IN_TRANSIT"
            return False
        feed.record_van_traversal(e, nt - van.t_cur, nt)
        nxt_u = g_real.head[e]
        van.t_cur = nt
        van.node = nxt_u
        van.last_edge = e
        if nt >= V_true_list[nxt_u]:
            _trigger_causal_reactive_abort(van, f"{phase_name}_node", e, carrying=carrying, village_id=village_id)
            return False
        return True

    def _apply_pending_recheck(van: _VanSimState) -> bool:
        """Apply deferred proactive abort/reroute check immediately after finishing an in-transit edge."""
        nonlocal safe_aborts_proactive, reroutes_inbound, entrapments
        if not van.pending_recheck or not fcfg.enable_replan:
            van.pending_recheck = False
            return False
        van.pending_recheck = False
        if van.state == "OUTBOUND" and van.trip is not None:
            if not controller.check_outbound_pnr(van.node, van.t_cur, van.last_edge, van.edge_idx, van.trip):
                safe_aborts_proactive += 1
                edges, esc_sh, _ = controller.plan_causal_escape(van.node, van.t_cur, van.last_edge)
                van.trip = None
                van.queue = []
                if edges:
                    van.state = "ABORTING"
                    van.abort_edges = edges
                    van.abort_idx = 0
                    van.abort_carrying_residents = 0
                    van.abort_village = None
                elif van.node in sh_set and esc_sh == van.node:
                    van.state = "IDLE_SHELTER"
                else:
                    entrapments += 1
                    van.state = "INCAPACITATED"
                    entrapped_details.append({"van": van.van_id, "phase": "proactive_no_causal_escape", "node": van.node, "t": van.t_cur})
                return True
        elif van.state == "INBOUND" and van.trip is not None and van.edge_idx < len(van.trip.inbound_edges):
            if not controller.check_inbound_valid(van.t_cur, van.edge_idx, van.trip):
                edges, esc_sh, _ = controller.plan_causal_escape(van.node, van.t_cur, van.last_edge)
                if edges and esc_sh is not None:
                    reroutes_inbound += 1
                    van.trip = replace(van.trip, shelter=esc_sh, inbound_edges=[(e_id, van.t_cur) for e_id in edges])
                    van.edge_idx = 0
                    van.queue = []
                    return True
        return False

    def _advance_van_to(van: _VanSimState, t_limit: int) -> None:
        nonlocal completed_trips, completed_residents, entrapments
        while van.state not in ("INCAPACITATED", "DONE") and van.t_cur <= t_limit and van.t_cur <= H:
            if van.state == "IN_TRANSIT":
                if van.transit_arr_t > t_limit:
                    break
                e = int(van.transit_edge)  # type: ignore[arg-type]
                feed.record_van_traversal(e, van.transit_arr_t - van.transit_dep_t, van.transit_arr_t)
                nxt_u = g_real.head[e]
                van.t_cur = van.transit_arr_t
                van.node = nxt_u
                van.last_edge = e
                res_st = van.resume_state
                carrying = van.transit_carrying
                vid = van.transit_village
                van.transit_edge = None
                if van.t_cur >= V_true_list[nxt_u]:
                    _trigger_causal_reactive_abort(van, f"{res_st.lower()}_node", e, carrying=carrying, village_id=vid)
                    break
                van.state = res_st
                if res_st == "OUTBOUND":
                    van.edge_idx += 1
                    if van.trip is None or van.edge_idx >= len(van.trip.outbound_edges):
                        van.state = "LOADING"
                        van.last_edge = None
                        van.pending_recheck = False
                    else:
                        _apply_pending_recheck(van)
                elif res_st == "INBOUND":
                    van.edge_idx += 1
                    _apply_pending_recheck(van)
                elif res_st == "ABORTING":
                    van.abort_idx += 1
                    van.pending_recheck = False
                continue

            if van.state == "IDLE_SHELTER":
                if not van.queue:
                    if V_true_list[van.node] <= t_limit:
                        van.t_cur = max(van.t_cur, V_true_list[van.node])
                        entrapments += 1
                        van.state = "INCAPACITATED"
                        entrapped_details.append({"van": van.van_id, "phase": "idle_shelter_burn", "node": van.node, "t": van.t_cur})
                    else:
                        van.t_cur = max(van.t_cur, t_limit)
                    break
                nxt_tr = van.queue[0]
                if nxt_tr.start_node != van.node:
                    van.queue = []
                    van.t_cur = max(van.t_cur, t_limit)
                    break
                dep_t = max(van.t_cur, nxt_tr.depart_t)
                if dep_t > t_limit:
                    if V_true_list[van.node] <= t_limit:
                        van.t_cur = max(van.t_cur, V_true_list[van.node])
                        entrapments += 1
                        van.state = "INCAPACITATED"
                        entrapped_details.append({"van": van.van_id, "phase": "idle_shelter_burn", "node": van.node, "t": van.t_cur})
                    else:
                        van.t_cur = max(van.t_cur, t_limit)
                    break
                if dep_t > H:
                    van.state = "DONE"
                    break
                if dep_t >= V_true_list[van.node]:
                    entrapments += 1
                    van.state = "INCAPACITATED"
                    entrapped_details.append({"van": van.van_id, "phase": "depot_start", "node": van.node, "t": dep_t})
                    break
                van.queue.pop(0)
                van.t_cur = dep_t
                van.trip = nxt_tr
                van.edge_idx = 0
                van.last_edge = None
                van.reactive_retries = 0
                van.pending_recheck = False
                van.state = "OUTBOUND" if nxt_tr.outbound_edges else "LOADING"

            elif van.state == "OUTBOUND":
                tr = van.trip
                if tr is None or van.edge_idx >= len(tr.outbound_edges):
                    van.state = "LOADING"
                    van.last_edge = None
                    continue
                e, _ = tr.outbound_edges[van.edge_idx]
                if not _begin_edge(van, e, "outbound", "OUTBOUND", t_limit, carrying=0):
                    break
                van.edge_idx += 1
                if van.edge_idx >= len(tr.outbound_edges):
                    van.state = "LOADING"
                    van.last_edge = None

            elif van.state == "LOADING":
                tr = van.trip
                if tr is None:
                    van.state = "IDLE_SHELTER"
                    continue
                load_end = van.t_cur + tau_load
                if load_end > H:
                    van.state = "DONE"
                    break
                v_burn = V_true_list[tr.village]
                if v_burn <= min(load_end, t_limit):
                    van.t_cur = max(van.t_cur, v_burn)
                    _trigger_causal_reactive_abort(van, "loading_burn", None, carrying=0)
                    break
                if load_end <= t_limit:
                    van.t_cur = load_end
                    van.node = tr.village
                    van.edge_idx = 0
                    van.last_edge = None
                    van.state = "INBOUND"
                else:
                    break

            elif van.state == "INBOUND":
                tr = van.trip
                if tr is None:
                    van.state = "IDLE_SHELTER"
                    continue
                if van.edge_idx >= len(tr.inbound_edges):
                    arr_sh = van.t_cur
                    if arr_sh + DWELL_SHELTER_S <= H and arr_sh < V_true_list[van.node]:
                        picked = min(cfg.C_van, rem_dem.get(tr.village, 0), sh_rem.get(tr.shelter, 0))
                        if picked > 0:
                            rem_dem[tr.village] -= picked
                            sh_rem[tr.shelter] -= picked
                            completed_trips += 1
                            completed_residents += picked
                        van.t_cur = arr_sh + DWELL_SHELTER_S
                        van.trip = None
                        van.edge_idx = 0
                        van.last_edge = None
                        van.state = "IDLE_SHELTER"
                    else:
                        _trigger_causal_reactive_abort(
                            van, "shelter_blocked", None, carrying=tr.residents_transported, village_id=tr.village
                        )
                        break
                    continue
                e, _ = tr.inbound_edges[van.edge_idx]
                if not _begin_edge(
                    van, e, "inbound", "INBOUND", t_limit, carrying=tr.residents_transported, village_id=tr.village
                ):
                    break
                van.edge_idx += 1

            elif van.state == "ABORTING":
                if van.abort_idx >= len(van.abort_edges):
                    if van.node in sh_set and van.t_cur + DWELL_SHELTER_S <= H and van.t_cur < V_true_list[van.node]:
                        if van.abort_carrying_residents > 0:
                            vid = van.abort_village
                            avail_v = rem_dem.get(vid, van.abort_carrying_residents) if vid is not None else van.abort_carrying_residents
                            picked = min(van.abort_carrying_residents, avail_v, sh_rem.get(van.node, 0))
                            if picked > 0:
                                if vid is not None and vid in rem_dem:
                                    rem_dem[vid] -= picked
                                sh_rem[van.node] -= picked
                                completed_trips += 1
                                completed_residents += picked
                        van.t_cur = van.t_cur + DWELL_SHELTER_S
                        van.abort_edges = []
                        van.abort_idx = 0
                        van.abort_carrying_residents = 0
                        van.abort_village = None
                        van.last_edge = None
                        van.state = "IDLE_SHELTER"
                    else:
                        entrapments += 1
                        van.state = "INCAPACITATED"
                        entrapped_details.append({"van": van.van_id, "phase": "abort_end", "node": van.node, "t": van.t_cur})
                        break
                    continue
                e = van.abort_edges[van.abort_idx]
                if not _begin_edge(
                    van, e, "abort", "ABORTING", t_limit,
                    carrying=van.abort_carrying_residents, village_id=van.abort_village
                ):
                    break
                van.abort_idx += 1

    def _replan_idle_vans(t_now: int) -> None:
        eff_dem = dict(rem_dem)
        eff_sh = dict(sh_rem)
        idle_vans: list[_VanSimState] = []
        for v_st in vans:
            if v_st.state == "INCAPACITATED":
                continue
            if v_st.state in ("OUTBOUND", "LOADING", "INBOUND", "IN_TRANSIT") and v_st.trip is not None:
                eff_dem[v_st.trip.village] = max(0, eff_dem.get(v_st.trip.village, 0) - v_st.trip.residents_transported)
                eff_sh[v_st.trip.shelter] = max(0, eff_sh.get(v_st.trip.shelter, 0) - v_st.trip.residents_transported)
            elif v_st.state == "IDLE_SHELTER":
                idle_vans.append(v_st)
        if not idle_vans:
            return
        active_targets = [v for v in threatened_pool if eff_dem.get(v, 0) > 0]
        if not active_targets:
            for v_st in idle_vans:
                v_st.queue = []
                v_st.state = "DONE"
            return
        new_vmeta = {v: replace(vm_i, demand_residents=eff_dem.get(v, 0)) for v, vm_i in snap_c.village_meta.items()}
        new_smeta = {s: replace(sm_i, capacity=eff_sh.get(s, 0)) for s, sm_i in snap_c.shelter_meta.items()}
        t_start = max(t_now, min(v_st.t_cur for v_st in idle_vans))
        snap_rem = replace(snap_c, task=replace(snap_c.task, depot_ready_t=t_start), village_meta=new_vmeta, shelter_meta=new_smeta)
        cfg_rem = replace(cfg, F=len(idle_vans))
        starts = [v_st.node for v_st in idle_vans]
        sched_new = solve_fleet_schedule_td(
            snap_rem, controller.g_obs_plan, controller.d_obs, cfg_rem,
            trapped_villages=trapped_set,
            escape_oracle=controller.oracle_obs,
            max_entrapment_exposure_s=0,
            start_nodes=starts,
            target_villages=active_targets,
        )
        by_local: dict[int, list[CertifiedTrip]] = {i: [] for i in range(len(idle_vans))}
        for tr in sched_new.trips:
            by_local[tr.van_id].append(tr)
        for i, v_st in enumerate(idle_vans):
            seq = sorted(by_local[i], key=lambda x: (x.trip_index, x.depart_t))
            v_st.queue = [replace(tr, van_id=v_st.van_id, depart_t=max(v_st.t_cur, tr.depart_t)) for tr in seq]
            if not v_st.queue:
                v_st.state = "DONE"

    prev_anom = 0
    prev_alpha = 1.0
    for t_tel in range(delta_replan_s, t_horizon_stop + 1, delta_replan_s):
        for v_st in vans:
            _advance_van_to(v_st, t_tel)
        if all(v_st.state in ("INCAPACITATED", "DONE") for v_st in vans):
            if record_trace:
                trace_log.append({"t_tel": t_tel, "done": True, "vans": [_van_snapshot(v) for v in vans]})
            break
        if (
            not fcfg.enable_replan
            and not record_trace
            and stop_at_t is None
            and all(
                v_st.state in ("INCAPACITATED", "DONE") or (v_st.state == "IDLE_SHELTER" and not v_st.queue)
                for v_st in vans
            )
        ):
            break

        t0_r = time.perf_counter()
        obs = feed.build_observation(t_tel, B_true_list, V_true_list, _query_travel_time, controller.live_holds, g_nom)
        tmeta = controller.assimilate(obs)

        need_replan = False
        if fcfg.enable_replan:
            for v_st in vans:
                if v_st.state == "IN_TRANSIT":
                    if v_st.resume_state in ("OUTBOUND", "INBOUND"):
                        v_st.pending_recheck = True
                elif v_st.state == "OUTBOUND":
                    if not controller.check_outbound_pnr(v_st.node, v_st.t_cur, v_st.last_edge, v_st.edge_idx, v_st.trip):
                        safe_aborts_proactive += 1
                        edges, esc_sh, _ = controller.plan_causal_escape(v_st.node, v_st.t_cur, v_st.last_edge)
                        v_st.trip = None
                        v_st.queue = []
                        if edges:
                            v_st.state = "ABORTING"
                            v_st.abort_edges = edges
                            v_st.abort_idx = 0
                            v_st.abort_carrying_residents = 0
                            v_st.abort_village = None
                        elif v_st.node in sh_set and esc_sh == v_st.node:
                            v_st.state = "IDLE_SHELTER"
                            need_replan = True
                        else:
                            entrapments += 1
                            v_st.state = "INCAPACITATED"
                            entrapped_details.append({"van": v_st.van_id, "phase": "proactive_no_causal_escape", "node": v_st.node, "t": v_st.t_cur})
                elif v_st.state == "LOADING" and v_st.trip is not None:
                    t_le = v_st.t_cur + tau_load
                    v_burn_obs = controller.g_obs_esc.VBlock[v_st.trip.village][0][0] if controller.g_obs_esc.VBlock[v_st.trip.village] else INF_TIME
                    if t_le >= v_burn_obs or not controller.oracle_obs.can_escape_at(v_st.trip.village, t_le, last_edge=None):
                        t_abort = max(v_st.t_cur, t_tel)
                        safe_aborts_proactive += 1
                        edges, esc_sh, _ = controller.plan_causal_escape(v_st.trip.village, t_abort, None)
                        v_st.t_cur = t_abort
                        v_st.trip = None
                        v_st.queue = []
                        if edges:
                            v_st.state = "ABORTING"
                            v_st.abort_edges = edges
                            v_st.abort_idx = 0
                            v_st.abort_carrying_residents = 0
                            v_st.abort_village = None
                        elif v_st.node in sh_set and esc_sh == v_st.node:
                            v_st.state = "IDLE_SHELTER"
                            need_replan = True
                        else:
                            entrapments += 1
                            v_st.state = "INCAPACITATED"
                            entrapped_details.append({"van": v_st.van_id, "phase": "loading_no_causal_escape", "node": v_st.node, "t": t_abort})
                elif v_st.state == "INBOUND" and v_st.trip is not None and v_st.edge_idx < len(v_st.trip.inbound_edges):
                    if not controller.check_inbound_valid(v_st.t_cur, v_st.edge_idx, v_st.trip):
                        edges, esc_sh, _ = controller.plan_causal_escape(v_st.node, v_st.t_cur, v_st.last_edge)
                        if edges and esc_sh is not None:
                            reroutes_inbound += 1
                            v_st.trip = replace(
                                v_st.trip, shelter=esc_sh, inbound_edges=[(e_id, v_st.t_cur) for e_id in edges]
                            )
                            v_st.edge_idx = 0
                            v_st.queue = []
                            need_replan = True

            for v_st in vans:
                if v_st.state == "IDLE_SHELTER":
                    if not v_st.queue:
                        need_replan = True
                    elif not controller.trip_still_valid(v_st.queue[0], v_st.node, v_st.t_cur, rem_dem, sh_rem):
                        v_st.queue = []
                        need_replan = True
                    elif tmeta["n_anom_edges"] > prev_anom or tmeta["hat_alpha"] > prev_alpha + 0.10:
                        need_replan = True

            if need_replan:
                replan_triggers += 1
                _replan_idle_vans(t_tel)

        prev_anom = max(prev_anom, tmeta["n_anom_edges"])
        prev_alpha = max(prev_alpha, tmeta["hat_alpha"])
        replan_latencies_s.append(time.perf_counter() - t0_r)

        if record_trace:
            trace_log.append({
                "t_tel": t_tel,
                "obs_digest": _obs_digest(obs),
                "n_new_edges": int(len(obs.obs_edge_ids)),
                "n_speed_edges": int(len(obs.obs_edge_travel_s)),
                "ctrl_digest": controller.state_digest(),
                "vans": [_van_snapshot(v) for v in vans],
                "need_replan": need_replan,
                "entrapments": entrapments,
                "completed_residents": completed_residents,
            })

    if stop_at_t is None:
        for v_st in vans:
            _advance_van_to(v_st, H)

    # Simulator-only observation coverage audit (never passed to controller)
    n_true_blocked_h = sum(1 for tb in B_true_list if tb <= t_horizon_stop)
    n_received_blocked_h = len(feed._delivered_edges)
    out = {
        "zero_entrapment": entrapments == 0,
        "entrapments": entrapments,
        "completed_trips": completed_trips,
        "completed_residents": completed_residents,
        "safe_aborts_proactive": safe_aborts_proactive,
        "safe_aborts_reactive": safe_aborts_reactive,
        "reroutes_inbound": reroutes_inbound,
        "replan_triggers": replan_triggers,
        "replan_latencies_ms": [round(x * 1000.0, 2) for x in replan_latencies_s],
        "entrapped_details": entrapped_details,
        "feed_audit": {
            "feed_name": fcfg.name,
            "speed_sensor_edges": len(topo.speed_sensor_edges),
            "fire_report_edges_configured": len(topo.fire_report_edges),
            "total_edges": g_nom.n_edges,
            "true_blocked_edges_by_end": n_true_blocked_h,
            "received_blocked_edges_by_end": n_received_blocked_h,
            "profiled_edges_in_d_td_real": len(d_td_real.profiles),
        },
    }
    if record_trace:
        out["trace"] = trace_log
    return out


def build_future_mutated_world(
    g_real: DynamicGraph,
    d_td_real: TimeDependentTravelTimes,
    t_cut: int,
) -> tuple[DynamicGraph, TimeDependentTravelTimes]:
    """Return a copy of `(g_real, d_td_real)` identical for all `t <= t_cut` and heavily mutated for `t > t_cut`."""
    H = g_real.H
    b_mut = np.array([g_real.B[e][0][0] if g_real.B[e] else INF_TIME for e in range(g_real.n_edges)], dtype=np.int64)
    v_mut = np.array([g_real.VBlock[u][0][0] if g_real.VBlock[u] else INF_TIME for u in range(g_real.n_nodes)], dtype=np.int64)
    w_mut = np.array([g_real.W[u][0][0] if g_real.W[u] else INF_TIME for u in range(g_real.n_nodes)], dtype=np.int64)

    # Block many unblocked/future edges & nodes at t_cut + 1 (or shift future blocks later)
    for e in range(g_real.n_edges):
        if b_mut[e] > t_cut:
            if e % 3 == 0:
                b_mut[e] = min(H, t_cut + 1)
            elif e % 3 == 1:
                b_mut[e] = INF_TIME
    for u in range(g_real.n_nodes):
        if v_mut[u] > t_cut and u % 4 == 0:
            v_mut[u] = min(H, t_cut + 1)
            w_mut[u] = min(w_mut[u], t_cut)
    g_mut = _clone_graph_from_causal_arrays(g_real, b_mut, v_mut, w_mut)

    # Mutate all D_td knots with k * step_s > t_cut AND add brand-new profiled edges!
    step_s = d_td_real.step_s
    n_knots = d_td_real.n_knots
    mut_profiles = {e: list(vals) for e, vals in d_td_real.profiles.items()}
    for e, vals in list(mut_profiles.items()):
        for k in range(n_knots):
            if k * step_s > t_cut:
                vals[k] = max(vals[k], int(d_td_real.D_base[e]) * 6)
        mut_profiles[e] = vals
    # Insert 25 brand-new edges that were NOT in d_td_real.profiles, with slowdown strictly > t_cut
    added = 0
    for e in range(g_real.n_edges):
        if e not in mut_profiles:
            d0 = int(d_td_real.D_base[e])
            vals = [d0 if k * step_s <= t_cut else max(d0 + 60, d0 * 5) for k in range(n_knots)]
            mut_profiles[e] = vals
            added += 1
            if added >= 25:
                break
    d_mut = TimeDependentTravelTimes(D_base=list(d_td_real.D_base), H=H, step_s=step_s, profiles=mut_profiles)
    return g_mut, d_mut


def verify_hidden_future_invariance(
    snap_c: RealSnapshot,
    *,
    t_cut: int,
    delta_replan_s: int,
    initial_trips: list[CertifiedTrip],
    initial_holds: dict[int, int],
    initial_starts: list[int],
    g_nom: DynamicGraph,
    g_esc_0: DynamicGraph,
    d_esc_0: TimeDependentTravelTimes,
    g_real: DynamicGraph,
    d_td_real: TimeDependentTravelTimes,
    cfg: FleetConfig,
    trapped_set: set[int],
    threatened_pool: list[int],
    feed_cfg: CausalFeedConfig | None = None,
) -> tuple[bool, dict]:
    """Assert bit-exact invariance of observations, controller state, and van states up to `t_cut`."""
    g_mut, d_mut = build_future_mutated_world(g_real, d_td_real, t_cut)
    r_orig = simulate_zero_clairvoyance_world(
        snap_c, delta_replan_s=delta_replan_s, initial_trips=initial_trips, initial_holds=initial_holds,
        initial_starts=initial_starts, g_nom=g_nom, g_esc_0=g_esc_0, d_esc_0=d_esc_0,
        g_real=g_real, d_td_real=d_td_real, cfg=cfg, trapped_set=trapped_set,
        threatened_pool=threatened_pool, feed_cfg=feed_cfg, stop_at_t=t_cut, record_trace=True,
    )
    r_mut = simulate_zero_clairvoyance_world(
        snap_c, delta_replan_s=delta_replan_s, initial_trips=initial_trips, initial_holds=initial_holds,
        initial_starts=initial_starts, g_nom=g_nom, g_esc_0=g_esc_0, d_esc_0=d_esc_0,
        g_real=g_mut, d_td_real=d_mut, cfg=cfg, trapped_set=trapped_set,
        threatened_pool=threatened_pool, feed_cfg=feed_cfg, stop_at_t=t_cut, record_trace=True,
    )
    t_orig = r_orig["trace"]
    t_mut = r_mut["trace"]
    first_diff = None
    if len(t_orig) != len(t_mut):
        first_diff = {"reason": "trace_len_mismatch", "orig": len(t_orig), "mut": len(t_mut)}
    else:
        for a, b in zip(t_orig, t_mut):
            if a != b:
                first_diff = {"t_tel": a["t_tel"], "orig": a, "mut": b}
                break
    return first_diff is None, {
        "t_cut": int(t_cut),
        "ticks_checked": len(t_orig),
        "orig_profiled_edges": len(d_td_real.profiles),
        "mut_profiled_edges": len(d_mut.profiles),
        "pass": first_diff is None,
        "first_diff": first_diff,
    }


def _load_clean_snapshot(key: str) -> RealSnapshot:
    if key == "camp_0830":
        return load_camp_fire_snapshot("08:30", tau_load=600)
    if key == "uiseong_1400":
        return load_uiseong_andong_snapshot("2025-03-25T05:00:00+00:00", source="fire_discs", tau_load=600)
    if key == "lahaina_1500":
        return load_lahaina_snapshot("15:00", tau_load=600)
    if key == "lahaina_1520":
        return load_lahaina_snapshot("15:20", tau_load=600)
    raise ValueError(f"Unknown snapshot key: {key}")


def _cpu_stress_worker(stop_ev: threading.Event) -> None:
    x = 1.0001
    while not stop_ev.is_set():
        for _ in range(20000):
            x = (x * 1.0000003) % 1000.0 + 1.0


def run_deterministic_highs_verification(n_repeats: int = 5) -> dict:
    """Verify 5/5 bit-exact HiGHS MILP reproducibility across 4 snapshots x 2 configs (incl. CPU stress)."""
    snap_keys = ("camp_0830", "uiseong_1400", "lahaina_1500", "lahaina_1520")
    results = {}

    for key in snap_keys:
        snap = _load_clean_snapshot(key)
        snap_sev, _ = build_snapshot_congestion(snap, stress_level="severe")
        prot = set(snap.task.villages) | set(snap.task.shelters) | set(snap.staging_depots)
        crew_tn = compute_crew_node_arrivals(snap.graph, snap.staging_depots)
        g_free_c, _ = build_corridors_g3_reach_aware(snap.graph, 1000.0, crew_tn, CREW_REACH_BUFFER_S, prot)
        g_sev_c = attach_fixed_corridor_partition(snap_sev.graph, g_free_c)
        snap_sev_c = clone_snapshot_with_graph(snap_sev, g_sev_c)
        hg_sev = solve_p3_parametric(g_sev_c, snap.task, k=2, max_delta=3600)

        for mode_name, use_abort in (("E1_nominal", False), ("E2_abort_safe_2x", True)):
            cfg = FleetConfig(
                F=2, C_van=8, K=2, max_hold_s=3600, shelter_constrained=True,
                priority_mode="throughput_first", dispatcher="milp",
                milp_grid_step_s=600, abort_safe_filter=use_abort, max_entrapment_exposure_s=0,
            )
            custom_af = None
            if use_abort:
                g_2x = build_conservative_escape_graph(g_sev_c, accel_alpha=2.0, early_shift_s=0, t_now=0)
                tvs = [v for v in snap.task.villages if g_sev_c.VBlock[v] or not hg_sev.baseline_vdep.get(v)]
                custom_af = make_abort_trip_filter(g_2x, set(snap.task.shelters), tvs or list(snap.task.villages), max_entrapment_exposure_s=0)

            run_hashes: list[str] = []
            node_counts_runs: list[list[int]] = []
            log_digests: list[str] = []
            objectives: list[list[int]] = []
            wall_ms: list[float] = []
            for rep in range(n_repeats):
                stop_ev = threading.Event()
                workers: list[threading.Thread] = []
                if rep == n_repeats - 1:
                    for _ in range(2):
                        th = threading.Thread(target=_cpu_stress_worker, args=(stop_ev,), daemon=True)
                        th.start()
                        workers.append(th)
                try:
                    t0 = time.perf_counter()
                    with deterministic_highs_context(node_limit=2000, random_seed=42, threads=1, presolve=True) as dlog:
                        ctx = FleetContext(snap_sev_c, g_sev_c, hg_sev, cfg, custom_abort_filter=custom_af)
                        res = ctx.baseline_schedule if ctx.baseline_schedule is not None else ctx.certify_schedule({})
                    wall_ms.append(round((time.perf_counter() - t0) * 1000.0, 2))
                finally:
                    stop_ev.set()
                    for th in workers:
                        th.join(timeout=2.0)

                dig, _ = serialize_trips_digest(res.trips)
                run_hashes.append(dig)
                node_counts_runs.append(dlog.mip_node_counts)
                log_digests.append(dlog.digest())
                objectives.append([
                    int(len(res.trips)),
                    int(len({tr.village for tr in res.trips})),
                    int(res.residents_transported),
                    int(-sum(tr.arrive_shelter_t for tr in res.trips)),
                ])

            all_identical = (
                len(set(run_hashes)) == 1
                and len(set(log_digests)) == 1
                and all(nc == node_counts_runs[0] for nc in node_counts_runs)
                and all(ob == objectives[0] for ob in objectives)
            )
            results[f"{key}__{mode_name}"] = {
                "snapshot_id": snap.snapshot_id,
                "config": mode_name,
                "n_repeats": n_repeats,
                "last_repeat_cpu_stressed": True,
                "all_identical": all_identical,
                "n_milp_calls_per_run": len(node_counts_runs[0]),
                "mip_node_counts": node_counts_runs[0],
                "schedule_sha256": run_hashes[0],
                "solver_log_sha256": log_digests[0],
                "objective_tuple": objectives[0],
                "unique_schedule_hashes": len(set(run_hashes)),
                "unique_solver_logs": len(set(log_digests)),
                "median_wall_ms": round(float(np.median(wall_ms)), 2),
            }

    overall_pass = all(v["all_identical"] for v in results.values()) and any(
        v["n_milp_calls_per_run"] > 0 for v in results.values()
    )
    return {
        "pass": overall_pass,
        "verdict_P1C_1": "PASS" if overall_pass else "FAIL",
        "n_instances": len(results),
        "n_snapshots": len(snap_keys),
        "n_repeats": n_repeats,
        "solver_options": {"node_limit": 2000, "random_seed": 42, "threads": 1, "presolve": True, "time_limit": None},
        "per_instance": results,
    }


def run_clean_closed_loop_benchmark(n_cal: int = 20, n_oos: int = 10, delta_replan_s: int = 300) -> dict:
    """Run received-only zero-clairvoyance closed-loop + equal-staging benchmark (4 snaps x n_oos worlds)."""
    src_text = Path(__file__).read_text(encoding="utf-8")
    ast_ok, ast_violations = verify_zero_clairvoyance_ast(src_text)
    if not ast_ok:
        raise RuntimeError(f"Zero-clairvoyance AST check FAILED: {ast_violations}")

    snap_keys = ("camp_0830", "uiseong_1400", "lahaina_1500", "lahaina_1520")
    cfg = FleetConfig(
        F=2, C_van=8, K=2, max_hold_s=3600, shelter_constrained=True,
        priority_mode="trapped_equity_first", dispatcher="milp",
        milp_grid_step_s=600, crew_reachability_filter=True,
    )
    setup_delay_s = 600
    smoke_lead_s = 900
    smoke_dist_m = 500.0
    smoke_speed_factor = 0.50

    feed_primary = CausalFeedConfig(
        name="received_only_partial_delayed", fire_coverage_frac=0.50, fire_delay_s=300,
        speed_sensor_stride=2, speed_delay_s=300, seed=20261216, enable_replan=True,
    )
    feed_van_art = CausalFeedConfig(
        name="van_and_arterial_only", fire_coverage_frac=0.0, fire_delay_s=300,
        speed_sensor_stride=2, speed_delay_s=300, seed=20261216, enable_replan=True,
    )
    feed_full_delayed = CausalFeedConfig(
        name="received_only_full_delayed", fire_coverage_frac=1.0, fire_delay_s=300,
        speed_sensor_stride=2, speed_delay_s=300, seed=20261216, enable_replan=True,
    )
    feed_no_replan = CausalFeedConfig(
        name="causal_no_replan", fire_coverage_frac=0.50, fire_delay_s=300,
        speed_sensor_stride=2, speed_delay_s=300, seed=20261216, enable_replan=False,
    )

    policy_names = (
        "E1_default", "E2_default", "E3_default", "CL_E3_default_primary", "CL_E3_default_van_art",
        "E1_green", "E2_green", "E3_green", "E3_green_causal_noreplan",
        "CL_E3_green_primary", "CL_E3_green_van_art", "CL_E3_green_full_delayed",
    )
    agg = {
        k: {"ze": 0, "n": 0, "ent": 0, "res": 0.0, "pro_ab": 0, "rea_ab": 0, "lats_ms": []}
        for k in policy_names
    }
    per_snap = {}
    invariance_checks = {}

    for idx_s, key in enumerate(snap_keys):
        snap = _load_clean_snapshot(key)
        sh_set = set(snap.task.shelters)
        snap_sev, cres_sev = build_snapshot_congestion(snap, stress_level="severe")
        prot = set(snap.task.villages) | sh_set | set(snap.staging_depots)
        crew_tn = compute_crew_node_arrivals(snap.graph, snap.staging_depots)
        g_free_c, _ = build_corridors_g3_reach_aware(snap.graph, 1000.0, crew_tn, CREW_REACH_BUFFER_S, prot)
        snap_c = clone_snapshot_with_graph(snap, g_free_c)

        g_sev_c = attach_fixed_corridor_partition(snap_sev.graph, g_free_c)
        snap_sev_c = clone_snapshot_with_graph(snap_sev, g_sev_c)
        pcorrs = build_police_corridors(
            g_sev_c, cres_sev.D_free, cres_sev.edge_loads, snap.staging_depots, g_approach=g_free_c,
        )
        adm_pids_ranked = [
            pid for pid, p in sorted(pcorrs.items(), key=lambda kv: (-kv[1].volume_weighted_delay, kv[0]))
            if p.admissible
        ]
        ctm_net_nom, ctm_nom = build_snapshot_ctm(
            snap_c, police_corridors=pcorrs, active_police_pids=[], setup_delay_s=setup_delay_s,
        )

        # Shared threatened pool
        e1_pids = adm_pids_ranked[:2]
        g_e1_pol = apply_police_contraflow(g_sev_c, cres_sev.D_free, pcorrs, e1_pids) if e1_pids else g_sev_c
        hg_e1 = solve_p3_parametric(g_e1_pol, snap.task, k=2, max_delta=3600)
        with deterministic_highs_context(node_limit=2000, random_seed=42, threads=1):
            ctx_e1 = FleetContext(clone_snapshot_with_graph(snap_sev_c, g_e1_pol), g_e1_pol, hg_e1, cfg)
        threatened_pool = list(ctx_e1.threatened_villages) or sorted(snap_c.task.villages)

        _, cal_worlds = generate_fire_ensemble(
            snap_c, n_members=n_cal, base_seed=6026000 + idx_s * 1000,
            smoke_lead_s=smoke_lead_s, smoke_dist_m=smoke_dist_m, smoke_speed_factor=smoke_speed_factor,
        )
        cal_dtds = []
        for w in cal_worlds:
            wn = _world_ctm_network(ctm_net_nom, w.graph)
            cr = run_ctm_simulation(w.graph, wn, police_corridors=pcorrs, active_police_pids=[], setup_delay_s=setup_delay_s)
            cal_dtds.append(cr.d_td.apply_smoke_slowdown(w.smoke_start_by_edge, speed_factor=smoke_speed_factor))

        _, oos_worlds = generate_fire_ensemble(
            snap_c, n_members=n_oos, base_seed=7026000 + idx_s * 1000,
            smoke_lead_s=smoke_lead_s, smoke_dist_m=smoke_dist_m, smoke_speed_factor=smoke_speed_factor,
        )

        # Envelopes & staging
        g_e2_esc = build_conservative_escape_graph(g_sev_c, accel_alpha=2.0, early_shift_s=0, t_now=0)
        d_e2_static = TimeDependentTravelTimes(D_base=list(g_sev_c.D), H=g_sev_c.H)
        oracle_e2 = EscapeOracleTD(g_e2_esc, sh_set, d_e2_static)

        g_e3_esc, d_e3_esc = build_ensemble_quantile_escape_envelope(
            cal_worlds, cal_dtds, quantile_rank_from_worst=0, base_graph_template=g_free_c,
        )
        oracle_e3 = EscapeOracleTD(g_e3_esc, sh_set, d_e3_esc)
        default_starts = [snap_c.staging_depots[f % len(snap_c.staging_depots)] for f in range(cfg.F)]
        green_starts = select_green_ensemble_hubs(snap_c, g_e3_esc, d_e3_esc, n_vans=cfg.F)

        # Equal-staging crew holds (0 holds for clean E1/E2/E3 comparison vs E3-calibrated holds)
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
        tr_e1 = {v for v in threatened_pool if not hg_e1.baseline_vdep.get(v)}

        plans = {}
        for stag_lbl, starts_p in (("default", default_starts), ("green", green_starts)):
            plans[f"E1_{stag_lbl}"] = solve_fleet_schedule_td(
                snap_c, g_free_c, ctm_nom.d_td, cfg,
                trapped_villages=tr_e1, escape_oracle=None,
                max_entrapment_exposure_s=None, start_nodes=starts_p, target_villages=threatened_pool,
            )
            plans[f"E2_{stag_lbl}"] = solve_fleet_schedule_td(
                snap_sev_c, g_sev_c, d_e2_static, cfg,
                trapped_villages=tr_e1, escape_oracle=oracle_e2,
                max_entrapment_exposure_s=0, start_nodes=starts_p, target_villages=threatened_pool,
            )
            plans[f"E3_{stag_lbl}"] = solve_fleet_schedule_td(
                snap_c, g_e3_def, d_e3_esc, cfg,
                trapped_villages=tr_e3, escape_oracle=oracle_e3,
                max_entrapment_exposure_s=0, start_nodes=starts_p, target_villages=threatened_pool,
            )

        snap_res = {k: {"ze": 0, "n": n_oos, "ent": 0, "res": 0.0, "pro_ab": 0, "rea_ab": 0, "lats_ms": []} for k in policy_names}
        feed_audit_sample = None
        topo_by_name = {
            fc.name: build_causal_feed_topology(g_free_c, e3_holds, fc)
            for fc in (feed_primary, feed_van_art, feed_full_delayed, feed_no_replan)
        }
        t_snap_0 = time.perf_counter()

        for m_idx, wm in enumerate(oos_worlds):
            gm = wm.graph
            w_net = _world_ctm_network(ctm_net_nom, gm)
            c_w = run_ctm_simulation(gm, w_net, police_corridors=pcorrs, active_police_pids=[], setup_delay_s=setup_delay_s)
            d_real = c_w.d_td.apply_smoke_slowdown(wm.smoke_start_by_edge, speed_factor=smoke_speed_factor)
            dist_w = _staging_node_arrivals_td(gm, d_real, snap.staging_depots)
            surv_e3 = {c_id: d_h for c_id, d_h in e3_holds.items() if _crew_corridor_reach_from_dist(gm, dist_w, c_id)[0]}
            g_real_e3 = gm.apply_defense(surv_e3) if surv_e3 else gm
            or_base = EscapeOracleTD(gm, sh_set, d_real)
            or_e3 = EscapeOracleTD(g_real_e3, sh_set, d_real) if surv_e3 else or_base

            # Explicit hidden-future invariance check on first OOS world per snapshot
            if m_idx == 0:
                t_cut = min(1800, (gm.H // (2 * delta_replan_s)) * delta_replan_s)
                if t_cut >= delta_replan_s:
                    _, inv_info = verify_hidden_future_invariance(
                        snap_c, t_cut=t_cut, delta_replan_s=delta_replan_s,
                        initial_trips=plans["E3_green"].trips, initial_holds=e3_holds,
                        initial_starts=green_starts, g_nom=g_free_c, g_esc_0=g_e3_esc,
                        d_esc_0=d_e3_esc, g_real=g_real_e3, d_td_real=d_real, cfg=cfg,
                        trapped_set=tr_e3, threatened_pool=threatened_pool, feed_cfg=feed_primary,
                    )
                    invariance_checks[key] = inv_info

            for pname in ("E1_default", "E2_default", "E3_default", "E1_green", "E2_green", "E3_green"):
                is_e3 = pname.startswith("E3_")
                ver = verify_trips_on_td_world(
                    g_real_e3 if is_e3 else gm, d_real, plans[pname].trips, sh_set,
                    snap_c.task.tau_load, escape_oracle_true=(or_e3 if is_e3 else or_base),
                )
                ze = int(ver["entrapments"] == 0)
                for bucket in (snap_res[pname], agg[pname]):
                    bucket["ze"] += ze
                    bucket["ent"] += int(ver["entrapments"])
                    bucket["res"] += float(ver["completed_residents"])
                agg[pname]["n"] += 1

            cl_specs = (
                ("CL_E3_default_primary", plans["E3_default"], default_starts, feed_primary),
                ("CL_E3_default_van_art", plans["E3_default"], default_starts, feed_van_art),
                ("E3_green_causal_noreplan", plans["E3_green"], green_starts, feed_no_replan),
                ("CL_E3_green_primary", plans["E3_green"], green_starts, feed_primary),
                ("CL_E3_green_van_art", plans["E3_green"], green_starts, feed_van_art),
                ("CL_E3_green_full_delayed", plans["E3_green"], green_starts, feed_full_delayed),
            )
            for pname, sched_obj, starts_p, fcfg in cl_specs:
                cl = simulate_zero_clairvoyance_world(
                    snap_c, delta_replan_s=delta_replan_s, initial_trips=sched_obj.trips,
                    initial_holds=e3_holds, initial_starts=starts_p, g_nom=g_free_c,
                    g_esc_0=g_e3_esc, d_esc_0=d_e3_esc, g_real=g_real_e3, d_td_real=d_real,
                    cfg=cfg, trapped_set=tr_e3, threatened_pool=threatened_pool,
                    feed_cfg=fcfg, feed_topology=topo_by_name[fcfg.name],
                )
                if m_idx == 0 and pname == "CL_E3_green_primary":
                    feed_audit_sample = cl["feed_audit"]
                ze = int(cl["zero_entrapment"])
                for bucket in (snap_res[pname], agg[pname]):
                    bucket["ze"] += ze
                    bucket["ent"] += int(cl["entrapments"])
                    bucket["res"] += float(cl["completed_residents"])
                    bucket["pro_ab"] += int(cl["safe_aborts_proactive"])
                    bucket["rea_ab"] += int(cl["safe_aborts_reactive"])
                    bucket["lats_ms"].extend(cl["replan_latencies_ms"])
                agg[pname]["n"] += 1

        per_snap[key] = {
            "snapshot_id": snap.snapshot_id,
            "threatened_pool_n": len(threatened_pool),
            "default_starts": default_starts,
            "green_starts": green_starts,
            "e3_holds": e3_holds,
            "feed_audit_world0": feed_audit_sample,
            "policies": {
                pk: {
                    "ze_worlds": pv["ze"],
                    "n_worlds": pv["n"],
                    "ze_rate": round(pv["ze"] / max(1, pv["n"]), 4),
                    "entrapments": pv["ent"],
                    "mean_residents": round(pv["res"] / max(1, pv["n"]), 2),
                    "proactive_aborts": pv["pro_ab"],
                    "reactive_aborts": pv["rea_ab"],
                    "median_latency_ms": round(float(np.median(pv["lats_ms"])), 2) if pv["lats_ms"] else None,
                }
                for pk, pv in snap_res.items()
            },
        }

        print(
            f"  [closed-loop] {key}: done ({n_oos} OOS worlds, {time.perf_counter() - t_snap_0:.1f}s, "
            f"inv={'PASS' if invariance_checks.get(key, {}).get('pass') else 'FAIL'})",
            flush=True,
        )

    pooled = {}
    for pk, pv in agg.items():
        _, lo, hi = wilson_ci95(pv["ze"], pv["n"])
        pooled[pk] = {
            "ze_worlds": pv["ze"],
            "n_worlds": pv["n"],
            "ze_rate": round(pv["ze"] / max(1, pv["n"]), 4),
            "wilson_ci95": [round(lo, 4), round(hi, 4)],
            "entrapments": pv["ent"],
            "mean_residents_per_world": round(pv["res"] / max(1, pv["n"]), 2),
            "proactive_aborts": pv["pro_ab"],
            "reactive_aborts": pv["rea_ab"],
            "median_latency_ms": round(float(np.median(pv["lats_ms"])), 2) if pv["lats_ms"] else None,
            "p95_latency_ms": round(float(np.percentile(pv["lats_ms"], 95)), 2) if pv["lats_ms"] else None,
        }

    def _p1b2(entry: dict) -> str:
        return "PASS" if (entry["ze_rate"] >= 0.90 and (entry["median_latency_ms"] or 0.0) < 1000.0) else "FAIL"

    inv_all_pass = bool(invariance_checks) and all(v["pass"] for v in invariance_checks.values())
    return {
        "note": (
            "Model output in simulated scenarios on reconstructed fire timing; received-only causal feeds, "
            "AST-audited zero clairvoyance, and verified hidden-future invariance. Note: open-loop E1/E2/E3 "
            "use frozen `verify_trips_on_td_world` which supplies a true-world detour oracle on blocked edges "
            "(optimistic baseline); `E3_green_causal_noreplan` provides an apples-to-apples zero-clairvoyance comparator."
        ),
        "ast_zero_clairvoyance_pass": ast_ok,
        "ast_violations": ast_violations,
        "hidden_future_invariance_all_pass": inv_all_pass,
        "hidden_future_invariance": invariance_checks,
        "cadence_s": delta_replan_s,
        "n_cal": n_cal,
        "n_oos_per_snapshot": n_oos,
        "feed_configs": {
            "primary": feed_primary.__dict__,
            "van_and_arterial_only": feed_van_art.__dict__,
            "full_delayed": feed_full_delayed.__dict__,
        },
        "pooled": pooled,
        "per_snapshot": per_snap,
        "verdict_P1B_1_ast": "PASS" if ast_ok else "FAIL",
        "verdict_P1B_1b_hidden_future_invariance": "PASS" if inv_all_pass else "FAIL",
        "verdict_P1B_2_default_primary": _p1b2(pooled["CL_E3_default_primary"]),
        "verdict_P1B_2_green_primary": _p1b2(pooled["CL_E3_green_primary"]),
        "verdict_P1B_2_default_van_art": _p1b2(pooled["CL_E3_default_van_art"]),
        "verdict_P1B_2_green_van_art": _p1b2(pooled["CL_E3_green_van_art"]),
        "verdict_P1B_2_green_full_delayed": _p1b2(pooled["CL_E3_green_full_delayed"]),
    }


def main() -> int:
    ap = argparse.ArgumentParser(description="Exp 6 Part 1B/1C: Zero-clairvoyance closed-loop + deterministic HiGHS.")
    ap.add_argument("--out", default="results_exp6/exp6_closed_loop_and_highs.json")
    ap.add_argument("--n-cal", type=int, default=20)
    ap.add_argument("--n-oos", type=int, default=10)
    ap.add_argument("--n-repeats", type=int, default=5)
    ap.add_argument("--ast-only", action="store_true")
    ap.add_argument("--skip-highs", action="store_true")
    ap.add_argument("--skip-closed-loop", action="store_true")
    args = ap.parse_args()

    ok_ast, viols = verify_zero_clairvoyance_ast(Path(__file__).read_text(encoding="utf-8"))
    print(f"AST Zero-Clairvoyance Check: {'PASS' if ok_ast else 'FAIL'} (violations={len(viols)})", flush=True)
    if viols:
        print(json.dumps(viols, indent=2))
    if args.ast_only:
        return 0 if ok_ast else 1

    out_payload: dict = {}
    if not args.skip_highs:
        t0 = time.perf_counter()
        highs_res = run_deterministic_highs_verification(n_repeats=args.n_repeats)
        highs_res["wall_s"] = round(time.perf_counter() - t0, 2)
        out_payload["deterministic_highs"] = highs_res
        print(
            f"Deterministic HiGHS ({args.n_repeats} repeats x {highs_res['n_instances']} instances): "
            f"{highs_res['verdict_P1C_1']} ({highs_res['wall_s']}s)",
            flush=True,
        )

    if not args.skip_closed_loop:
        t0 = time.perf_counter()
        cl_res = run_clean_closed_loop_benchmark(n_cal=args.n_cal, n_oos=args.n_oos, delta_replan_s=300)
        cl_res["wall_s"] = round(time.perf_counter() - t0, 2)
        out_payload["closed_loop_clean"] = cl_res
        print(f"Hidden-Future Invariance: {'PASS' if cl_res['hidden_future_invariance_all_pass'] else 'FAIL'}")
        print("Zero-Clairvoyance Closed-Loop Pooled:", json.dumps(cl_res["pooled"], indent=2))

    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(out_payload, indent=2) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
