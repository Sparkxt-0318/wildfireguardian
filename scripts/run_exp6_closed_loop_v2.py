#!/usr/bin/env python3
"""Experiment 6 Phase C.2: De-Duplicated Zero-Clairvoyance Closed-Loop Replanning (v2).

Implements the frozen Phase C.2 protocol (`results_exp6/PROTOCOL_EXP6_REVIEW_SOLVER.md`)
without modifying frozen `scripts/run_exp6_closed_loop_clean.py`:
  1. Residual Innovation Bound replacing stacked/double-counted global scaling:
       - Planning-time `alpha_e3 = max_m wind_speed_mult` from the `n_cal` calibration ensemble.
       - Robust causal observed spread ratio `hat_alpha_obs(t)` = median of `b_nom[e] / e_ts[e]`
         over non-spot received blocked edges (`e_ts >= 0.5 * b_esc0[e]`), clipped to [1.0, 2.8].
       - `alpha_eff(t) = max(alpha_e3, hat_alpha_obs(t))` (no extra *1.05 stacking; no global
         compression when `hat_alpha_obs(t) <= alpha_e3`).
       - Anomaly/spot-front projection (`900 m` cone) triggered strictly on `E3`-envelope
         residual innovations (`e_ts < b_esc0[e]` or `b_esc0[e] > H`), rather than `< 0.70 * b_nom[e]`.
  2. Downstream-corridor-reach gating for proactive aborts on `OUTBOUND` and `LOADING` vans.
  3. Bit-exact skip of redundant `DynamicGraph` / `EscapeOracleTD` rebuilds when `(b_obs, v_obs, w_obs)`
     are unchanged after assimilation.

Preserves strict AST zero-clairvoyance (`0` violations) and bit-exact hidden-future invariance
(`4/4` snapshots) across the exact same 40 held-out OOS worlds (`primary`, `van_art`, `full_delayed`,
both `default` and `green`). All outputs are model outputs in simulated scenarios on reconstructed
fire timing.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import sys
import time
from dataclasses import replace
from pathlib import Path

os.environ["OMP_NUM_THREADS"] = "1"
os.environ["OPENBLAS_NUM_THREADS"] = "1"
os.environ["MKL_NUM_THREADS"] = "1"

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.run_exp6_closed_loop_clean import (  # noqa: E402
    FORBIDDEN_CLAIRVOYANT_NAMES,
    CausalFeedConfig,
    CausalFeedTopology,
    CausalObservation,
    CausalTelemetryFeed,
    _causal_trip_still_valid,
    _check_causal_inbound_valid,
    _check_causal_outbound_pnr,
    _clone_graph_from_causal_arrays,
    _load_clean_snapshot,
    _nominal_wind_unit_for_event,
    _obs_digest,
    _van_snapshot,
    _VanSimState,
    _world_ctm_network,
    build_causal_feed_topology,
    build_future_mutated_world,
    verify_zero_clairvoyance_ast,
)
from src.abort_safety import build_conservative_escape_graph  # noqa: E402
from src.corridors import build_corridors_g3_reach_aware  # noqa: E402
from src.ctm_traffic import (  # noqa: E402
    EscapeOracleTD,
    TimeDependentTravelTimes,
    build_snapshot_ctm,
    enforce_fifo_knots,
    eval_td_round_trip_all_villages,
    run_ctm_simulation,
    solve_fleet_schedule_td,
    verify_trips_on_td_world,
)
from src.data_loader import DWELL_SHELTER_S, RealSnapshot  # noqa: E402
from src.deterministic_milp import deterministic_highs_context  # noqa: E402
from src.fire_ensemble import (  # noqa: E402
    _crew_corridor_reach_from_dist,
    _staging_node_arrivals_td,
    build_ensemble_quantile_escape_envelope,
    generate_fire_ensemble,
    select_green_ensemble_hubs,
    wilson_ci95,
)
from src.fleet import CREW_REACH_BUFFER_S, CertifiedTrip, FleetConfig, FleetContext  # noqa: E402
from src.model import INF_TIME, DynamicGraph  # noqa: E402
from src.robust_envelope import attach_fixed_corridor_partition, compute_crew_node_arrivals  # noqa: E402
from src.solvers import solve_p3_parametric  # noqa: E402
from src.traffic_contraflow import (  # noqa: E402
    apply_police_contraflow,
    build_police_corridors,
    build_snapshot_congestion,
    clone_snapshot_with_graph,
)

CONTROLLER_V2_AST_TARGETS = frozenset({
    "CausalClosedLoopControllerV2",
    "compute_residual_innovation_alpha",
})

CLEAN_SCRIPT_PATH = ROOT / "scripts/run_exp6_closed_loop_clean.py"
OUT_JSON = ROOT / "results_exp6/exp6_closed_loop_v2_results.json"


# ---------------------------------------------------------------------------
# Strictly Causal De-Duplicated Controller Boundary (AST-Audited)
# ---------------------------------------------------------------------------

def compute_residual_innovation_alpha(
    alpha_e3: float,
    b_nom_arr: np.ndarray,
    b_esc0_arr: np.ndarray,
    e_ids: np.ndarray,
    e_ts: np.ndarray,
    t_obs: int,
    horizon: int,
) -> tuple[float, float, int]:
    """Compute `(hat_alpha_obs, alpha_eff, n_valid)` using the Residual Innovation Bound:
        alpha_eff(t) = max(alpha_e3, hat_alpha_obs(t)).

    Excludes isolated far-ahead spot ignitions (`e_ts < 0.5 * b_esc0[e]`) from inflating the
    global front-speed scalar; spots are handled separately by the `E3`-residual anomaly cone.
    """
    hat_alpha_obs = 1.0
    n_valid = 0
    if len(e_ids) > 0:
        nom_t = b_nom_arr[e_ids]
        esc0_t = b_esc0_arr[e_ids]
        not_spot = (esc0_t <= horizon) & (e_ts.astype(float) >= 0.5 * esc0_t.astype(float))
        valid_ratio = (
            (e_ts >= 60)
            & (e_ts <= t_obs)
            & (nom_t >= 60)
            & (nom_t <= horizon)
            & not_spot
        )
        n_valid = int(np.sum(valid_ratio))
        if n_valid > 0:
            ratios = nom_t[valid_ratio].astype(float) / np.maximum(1.0, e_ts[valid_ratio].astype(float))
            hat_alpha_obs = float(np.clip(np.median(ratios), 1.0, 2.8))
    alpha_floor = max(1.0, float(alpha_e3))
    alpha_eff = max(alpha_floor, hat_alpha_obs)
    return hat_alpha_obs, alpha_eff, n_valid


class CausalClosedLoopControllerV2:
    """Strictly zero-clairvoyance de-duplicated online replanning controller (AST-audited)."""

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
        alpha_e3: float = 1.0,
    ) -> None:
        self.g_nom = g_nom
        self.g_esc_0 = g_esc_0
        self.d_esc_0 = d_esc_0
        self.sh_set = set(sh_set)
        self.tau_load = int(tau_load)
        self.nom_wind_unit = (float(nom_wind_unit[0]), float(nom_wind_unit[1]))
        self.emid = emid
        self.xy = xy
        self.alpha_e3 = max(1.0, float(alpha_e3))

        horizon = g_nom.H
        self.b_nom_arr = np.array([g_nom.B[e][0][0] if g_nom.B[e] else INF_TIME for e in range(g_nom.n_edges)], dtype=np.int64)
        self.v_nom_arr = np.array([g_nom.VBlock[u][0][0] if g_nom.VBlock[u] else INF_TIME for u in range(g_nom.n_nodes)], dtype=np.int64)
        self.b_esc0_arr = np.array([g_esc_0.B[e][0][0] if g_esc_0.B[e] else INF_TIME for e in range(g_esc_0.n_edges)], dtype=np.int64)
        self.v_esc0_arr = np.array([g_esc_0.VBlock[u][0][0] if g_esc_0.VBlock[u] else INF_TIME for u in range(g_esc_0.n_nodes)], dtype=np.int64)
        self.w_esc0_arr = np.array([g_esc_0.W[u][0][0] if g_esc_0.W[u] else INF_TIME for u in range(g_esc_0.n_nodes)], dtype=np.int64)
        self.horizon = horizon
        self.corr_of_edge = g_nom.corridor_of_edge

        self.b_obs_arr = self.b_esc0_arr.copy()
        self.v_obs_arr = self.v_esc0_arr.copy()
        self.w_obs_arr = self.w_esc0_arr.copy()
        self.live_holds = dict(initial_holds)
        self.overrun_cids_seen: set[int] = set()
        self.innov_corridors: set[int] = set()
        self.g_obs_esc = g_esc_0
        self.g_obs_plan = g_esc_0.apply_defense(self.live_holds) if self.live_holds else g_esc_0
        self.d_obs = d_esc_0
        self.oracle_obs = EscapeOracleTD(self.g_obs_esc, self.sh_set, self.d_obs)
        self.hat_alpha = 1.0
        self.alpha_eff = self.alpha_e3
        self.n_anom_edges = 0
        self.known_blocked_edges: dict[int, int] = {}
        self.known_burned_nodes: dict[int, int] = {}
        self.known_edge_slowdowns: dict[int, tuple[int, int]] = {}
        self._cached_td_profiles: dict[int, list[int]] = {e: list(v) for e, v in d_esc_0.profiles.items()}

    def _estimate_causal_wind_unit(self, obs_e: np.ndarray, obs_t: np.ndarray) -> tuple[float, float]:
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

    def _refresh_innov_corridors(self) -> None:
        cset: set[int] = set()
        diff_e = np.flatnonzero(self.b_obs_arr < self.b_esc0_arr)
        coe = self.corr_of_edge
        n_coe = len(coe)
        for e_val in diff_e.tolist():
            if e_val < n_coe:
                raw_cid = coe[e_val]
                if raw_cid is not None and int(raw_cid) >= 0:
                    cset.add(int(raw_cid))
        self.innov_corridors = cset

    def state_digest(self) -> str:
        h = hashlib.sha256()
        h.update(self.b_obs_arr.tobytes())
        h.update(self.v_obs_arr.tobytes())
        h.update(json.dumps({
            "alpha_e3": round(self.alpha_e3, 9),
            "hat_alpha": round(self.hat_alpha, 9),
            "alpha_eff": round(self.alpha_eff, 9),
            "n_anom": self.n_anom_edges,
            "live_holds": sorted(self.live_holds.items()),
            "overrun_cids": sorted(self.overrun_cids_seen),
            "slowdowns": sorted(self.known_edge_slowdowns.items()),
        }, sort_keys=True, separators=(",", ":")).encode("utf-8"))
        return h.hexdigest()

    def assimilate(self, obs: CausalObservation) -> dict:
        """Update live causal fire/traffic model using Residual Innovation Bound (strictly causal)."""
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
            ic = int(cid)
            self.overrun_cids_seen.add(ic)
            if self.live_holds.pop(ic, None) is not None:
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
                "alpha_eff": self.alpha_eff,
                "n_obs_edges": int(len(self.known_blocked_edges)),
                "n_anom_edges": self.n_anom_edges,
                "live_holds": len(self.live_holds),
            }

        arrays_changed = False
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

            # 2. Residual Innovation Bound: alpha_eff(t) = max(alpha_E3, hat_alpha_obs(t))
            hat_alpha_obs, alpha_eff, _ = compute_residual_innovation_alpha(
                self.alpha_e3, self.b_nom_arr, self.b_esc0_arr, e_ids, e_ts, t_obs, horizon
            )
            if alpha_eff > self.alpha_e3 + 1e-9:
                pos_e = (self.b_nom_arr > 0) & (self.b_nom_arr <= horizon)
                proj_b = np.maximum(t_obs, np.floor(self.b_nom_arr[pos_e] / alpha_eff).astype(np.int64))
                b_obs[pos_e] = np.minimum(b_obs[pos_e], proj_b)
                pos_v = (self.v_nom_arr > 0) & (self.v_nom_arr <= horizon)
                proj_v = np.maximum(t_obs, np.floor(self.v_nom_arr[pos_v] / alpha_eff).astype(np.int64))
                v_obs[pos_v] = np.minimum(v_obs[pos_v], proj_v)
                w_obs[pos_v] = np.minimum(w_obs[pos_v], np.maximum(0, proj_v - 1))

            # 3. E3-envelope residual anomaly/spot-front projection (only beats g_esc_0!)
            n_anom = 0
            if len(e_ids) > 0:
                esc0_t = self.b_esc0_arr[e_ids]
                anom_mask = (e_ts >= 30) & ((esc0_t > horizon) | (e_ts < esc0_t))
                anom_e = e_ids[anom_mask]
                anom_t = e_ts[anom_mask]
                n_anom = int(len(anom_e))
                if n_anom > 0:
                    ux_est, uy_est = self._estimate_causal_wind_unit(e_ids, e_ts)
                    seen_cells: dict[tuple[int, int], tuple[float, float, int]] = {}
                    for ae, at in zip(anom_e.tolist(), anom_t.tolist()):
                        cx = float(self.emid[ae, 0])
                        cy = float(self.emid[ae, 1])
                        key = (int(cx // 500.0), int(cy // 500.0))
                        if key not in seen_cells or at < seen_cells[key][2]:
                            seen_cells[key] = (cx, cy, int(at))
                    v_proj = 0.60 * max(1.25, hat_alpha_obs)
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

            self.hat_alpha = hat_alpha_obs
            self.alpha_eff = alpha_eff
            self.n_anom_edges = n_anom
            arrays_changed = not (
                np.array_equal(b_obs, self.b_obs_arr)
                and np.array_equal(v_obs, self.v_obs_arr)
                and np.array_equal(w_obs, self.w_obs_arr)
            )
            if arrays_changed:
                self.b_obs_arr = b_obs
                self.v_obs_arr = v_obs
                self.w_obs_arr = w_obs
                self._refresh_innov_corridors()
                self.g_obs_esc = _clone_graph_from_causal_arrays(self.g_esc_0, b_obs, v_obs, w_obs)

        if arrays_changed or holds_changed:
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

        if arrays_changed or speed_changed:
            self.oracle_obs = EscapeOracleTD(self.g_obs_esc, self.sh_set, self.d_obs)

        return {
            "hat_alpha": self.hat_alpha,
            "alpha_eff": self.alpha_eff,
            "n_obs_edges": int(len(self.known_blocked_edges)),
            "n_anom_edges": self.n_anom_edges,
            "live_holds": len(self.live_holds),
        }

    def ingest_local_incident(self, edge_id: int | None, node_id: int | None, t_cur: int) -> None:
        changed = False
        if edge_id is not None and int(t_cur) < self.known_blocked_edges.get(int(edge_id), INF_TIME):
            ei = int(edge_id)
            self.known_blocked_edges[ei] = int(t_cur)
            if int(t_cur) < int(self.b_obs_arr[ei]):
                self.b_obs_arr[ei] = int(t_cur)
                changed = True
            raw_cid = self.corr_of_edge[ei] if ei < len(self.corr_of_edge) else None
            cid = int(raw_cid) if raw_cid is not None else -1
            if cid >= 0 and cid in self.live_holds:
                self.live_holds.pop(cid, None)
                self.overrun_cids_seen.add(cid)
                changed = True
        if node_id is not None and int(t_cur) < self.known_burned_nodes.get(int(node_id), INF_TIME):
            ui = int(node_id)
            self.known_burned_nodes[ui] = int(t_cur)
            if int(t_cur) < int(self.v_obs_arr[ui]):
                self.v_obs_arr[ui] = int(t_cur)
                self.w_obs_arr[ui] = min(int(self.w_obs_arr[ui]), max(0, int(t_cur) - 1))
                changed = True
        if changed:
            self._refresh_innov_corridors()
            self.g_obs_esc = _clone_graph_from_causal_arrays(self.g_esc_0, self.b_obs_arr, self.v_obs_arr, self.w_obs_arr)
            self.g_obs_plan = self.g_obs_esc.apply_defense(self.live_holds) if self.live_holds else self.g_obs_esc
            self.oracle_obs = EscapeOracleTD(self.g_obs_esc, self.sh_set, self.d_obs)

    def is_downstream_corridor_reached(
        self,
        trip: CertifiedTrip | None,
        edge_idx: int,
        state: str,
    ) -> bool:
        """Gate proactive aborts on downstream route/corridor reach (not unrelated distant nodes)."""
        if trip is None:
            return False
        rem_edges: list[int] = []
        check_nodes: list[int] = [int(trip.shelter)]
        if state in ("OUTBOUND", "IN_TRANSIT"):
            rem_edges.extend(int(e) for e, _ in trip.outbound_edges[edge_idx:])
            rem_edges.extend(int(e) for e, _ in trip.inbound_edges)
            check_nodes.append(int(trip.village))
        elif state == "LOADING":
            rem_edges.extend(int(e) for e, _ in trip.inbound_edges)
            check_nodes.append(int(trip.village))
        elif state == "INBOUND":
            rem_edges.extend(int(e) for e, _ in trip.inbound_edges[edge_idx:])

        for u in check_nodes:
            if u in self.known_burned_nodes or int(self.v_obs_arr[u]) < int(self.v_esc0_arr[u]):
                return True
        coe = self.corr_of_edge
        n_coe = len(coe)
        heads = self.g_nom.head
        tails = self.g_nom.tail
        for e in rem_edges:
            if (
                e in self.known_blocked_edges
                or e in self.known_edge_slowdowns
                or int(self.b_obs_arr[e]) < int(self.b_esc0_arr[e])
            ):
                return True
            hd = int(heads[e])
            tl = int(tails[e])
            if (
                hd in self.known_burned_nodes
                or tl in self.known_burned_nodes
                or int(self.v_obs_arr[hd]) < int(self.v_esc0_arr[hd])
                or int(self.v_obs_arr[tl]) < int(self.v_esc0_arr[tl])
            ):
                return True
            if e < n_coe:
                raw_cid = coe[e]
                if raw_cid is not None:
                    cid = int(raw_cid)
                    if cid >= 0 and (cid in self.overrun_cids_seen or cid in self.innov_corridors):
                        return True
        return False

    def plan_causal_escape(self, node: int, t_cur: int, last_edge: int | None) -> tuple[list[int], int | None, int | None]:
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
# Zero-Clairvoyance Simulator (Identical Physics to Clean Runner, V2 Controller)
# ---------------------------------------------------------------------------

def simulate_zero_clairvoyance_world_v2(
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
    alpha_e3: float = 1.0,
    feed_cfg: CausalFeedConfig | None = None,
    feed_topology: CausalFeedTopology | None = None,
    stop_at_t: int | None = None,
    record_trace: bool = False,
) -> dict:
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

    controller = CausalClosedLoopControllerV2(
        g_nom=g_nom,
        g_esc_0=g_esc_0,
        d_esc_0=d_esc_0,
        initial_holds=initial_holds,
        sh_set=sh_set,
        tau_load=tau_load,
        nom_wind_unit=_nominal_wind_unit_for_event(snap_c.event),
        emid=emid,
        xy=xy,
        alpha_e3=alpha_e3,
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

    def _record_entrapment(van: _VanSimState, phase: str, edge_id: int | None = None, t_val: int | None = None) -> None:
        nonlocal entrapments
        te = van.t_cur if t_val is None else int(t_val)
        entrapments += 1
        van.state = "INCAPACITATED"
        entrapped_details.append({
            "van": van.van_id,
            "phase": phase,
            "node": van.node,
            "edge": edge_id,
            "t": te,
            "true_V_burned": bool(te >= V_true_list[van.node]),
        })

    def _trigger_causal_reactive_abort(
        van: _VanSimState, phase: str, edge_id: int | None, carrying: int, village_id: int | None = None
    ) -> None:
        nonlocal safe_aborts_reactive
        node_hit = van.node if van.t_cur >= V_true_list[van.node] else None
        feed.record_van_block(edge_id, node_hit, van.t_cur)
        controller.ingest_local_incident(edge_id, node_hit, van.t_cur)
        if node_hit is not None or van.reactive_retries >= 3:
            _record_entrapment(van, phase, edge_id)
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
            _record_entrapment(van, phase, edge_id)

    def _begin_edge(
        van: _VanSimState, e: int, phase_name: str, resume_state: str, t_limit: int,
        carrying: int = 0, village_id: int | None = None
    ) -> bool:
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
        nonlocal safe_aborts_proactive, reroutes_inbound
        if not van.pending_recheck or not fcfg.enable_replan:
            van.pending_recheck = False
            return False
        van.pending_recheck = False
        if van.state == "OUTBOUND" and van.trip is not None:
            if controller.is_downstream_corridor_reached(van.trip, van.edge_idx, "OUTBOUND"):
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
                        _record_entrapment(van, "proactive_no_causal_escape")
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
        nonlocal completed_trips, completed_residents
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
                        _record_entrapment(van, "idle_shelter_burn")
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
                        _record_entrapment(van, "idle_shelter_burn")
                    else:
                        van.t_cur = max(van.t_cur, t_limit)
                    break
                if dep_t > H:
                    van.state = "DONE"
                    break
                if dep_t >= V_true_list[van.node]:
                    _record_entrapment(van, "depot_start", t_val=dep_t)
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
                        _record_entrapment(van, "abort_end")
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
    prev_alpha_eff = controller.alpha_e3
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
                    if controller.is_downstream_corridor_reached(v_st.trip, v_st.edge_idx, "OUTBOUND"):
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
                                _record_entrapment(v_st, "proactive_no_causal_escape")
                elif v_st.state == "LOADING" and v_st.trip is not None:
                    if controller.is_downstream_corridor_reached(v_st.trip, v_st.edge_idx, "LOADING"):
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
                                _record_entrapment(v_st, "loading_no_causal_escape", t_val=t_abort)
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
                    elif tmeta["n_anom_edges"] > prev_anom or tmeta["alpha_eff"] > prev_alpha_eff + 0.10:
                        need_replan = True

            if need_replan:
                replan_triggers += 1
                _replan_idle_vans(t_tel)

        prev_anom = max(prev_anom, tmeta["n_anom_edges"])
        prev_alpha_eff = max(prev_alpha_eff, tmeta["alpha_eff"])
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

    out = {
        "zero_entrapment": entrapments == 0,
        "entrapments": entrapments,
        "unburned_self_aborts": sum(
            1 for d in entrapped_details
            if (not d["true_V_burned"]) and d["phase"] in ("proactive_no_causal_escape", "loading_no_causal_escape")
        ),
        "completed_trips": completed_trips,
        "completed_residents": completed_residents,
        "safe_aborts_proactive": safe_aborts_proactive,
        "safe_aborts_reactive": safe_aborts_reactive,
        "reroutes_inbound": reroutes_inbound,
        "replan_triggers": replan_triggers,
        "max_alpha_eff": round(float(prev_alpha_eff), 4),
        "max_n_anom_edges": int(prev_anom),
        "replan_latencies_ms": [round(x * 1000.0, 2) for x in replan_latencies_s],
        "entrapped_details": entrapped_details,
    }
    if record_trace:
        out["trace"] = trace_log
    return out


def verify_hidden_future_invariance_v2(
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
    alpha_e3: float,
    feed_cfg: CausalFeedConfig | None = None,
) -> tuple[bool, dict]:
    g_mut, d_mut = build_future_mutated_world(g_real, d_td_real, t_cut)
    r_orig = simulate_zero_clairvoyance_world_v2(
        snap_c, delta_replan_s=delta_replan_s, initial_trips=initial_trips, initial_holds=initial_holds,
        initial_starts=initial_starts, g_nom=g_nom, g_esc_0=g_esc_0, d_esc_0=d_esc_0,
        g_real=g_real, d_td_real=d_td_real, cfg=cfg, trapped_set=trapped_set,
        threatened_pool=threatened_pool, alpha_e3=alpha_e3, feed_cfg=feed_cfg,
        stop_at_t=t_cut, record_trace=True,
    )
    r_mut = simulate_zero_clairvoyance_world_v2(
        snap_c, delta_replan_s=delta_replan_s, initial_trips=initial_trips, initial_holds=initial_holds,
        initial_starts=initial_starts, g_nom=g_nom, g_esc_0=g_esc_0, d_esc_0=d_esc_0,
        g_real=g_mut, d_td_real=d_mut, cfg=cfg, trapped_set=trapped_set,
        threatened_pool=threatened_pool, alpha_e3=alpha_e3, feed_cfg=feed_cfg,
        stop_at_t=t_cut, record_trace=True,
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


def audit_v2_ast() -> tuple[bool, list[dict]]:
    ok_v2, viol_v2 = verify_zero_clairvoyance_ast(
        Path(__file__).read_text(encoding="utf-8"),
        target_symbols=CONTROLLER_V2_AST_TARGETS,
        forbidden_names=FORBIDDEN_CLAIRVOYANT_NAMES,
        check_feed_boundary=False,
    )
    ok_clean, viol_clean = verify_zero_clairvoyance_ast(CLEAN_SCRIPT_PATH.read_text(encoding="utf-8"))
    return bool(ok_v2 and ok_clean), viol_v2 + viol_clean


def run_closed_loop_v2_benchmark(n_cal: int = 20, n_oos: int = 10, delta_replan_s: int = 300) -> dict:
    t_all = time.perf_counter()
    ast_ok, ast_viols = audit_v2_ast()
    if not ast_ok:
        raise RuntimeError(f"Zero-clairvoyance AST check FAILED: {ast_viols}")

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
        "E3_default_causal_noreplan",
        "CL_E3_default_primary",
        "CL_E3_default_van_art",
        "CL_E3_default_full_delayed",
        "E3_green_causal_noreplan",
        "CL_E3_green_primary",
        "CL_E3_green_van_art",
        "CL_E3_green_full_delayed",
    )
    agg = {
        k: {"ze": 0, "n": 0, "ent": 0, "unburned_self": 0, "res": 0.0, "pro_ab": 0, "rea_ab": 0, "lats_ms": [], "details": []}
        for k in policy_names
    }
    per_snap = {}
    invariance_checks = {}

    for idx_s, key in enumerate(snap_keys):
        t_snap_0 = time.perf_counter()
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
        ctm_net_nom, _ = build_snapshot_ctm(
            snap_c, police_corridors=pcorrs, active_police_pids=[], setup_delay_s=setup_delay_s,
        )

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
        # Strictly planning-time E3 envelope peak speed multiplier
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

        plans = {}
        for stag_lbl, starts_p in (("default", default_starts), ("green", green_starts)):
            plans[f"E3_{stag_lbl}"] = solve_fleet_schedule_td(
                snap_c, g_e3_def, d_e3_esc, cfg,
                trapped_villages=tr_e3, escape_oracle=oracle_e3,
                max_entrapment_exposure_s=0, start_nodes=starts_p, target_villages=threatened_pool,
            )

        topo_by_name = {
            fc.name: build_causal_feed_topology(g_free_c, e3_holds, fc)
            for fc in (feed_primary, feed_van_art, feed_full_delayed, feed_no_replan)
        }
        snap_res = {
            k: {"ze": 0, "n": n_oos, "ent": 0, "unburned_self": 0, "res": 0.0, "pro_ab": 0, "rea_ab": 0, "lats_ms": [], "details": []}
            for k in policy_names
        }

        for m_idx, wm in enumerate(oos_worlds):
            gm = wm.graph
            w_net = _world_ctm_network(ctm_net_nom, gm)
            c_w = run_ctm_simulation(gm, w_net, police_corridors=pcorrs, active_police_pids=[], setup_delay_s=setup_delay_s)
            d_real = c_w.d_td.apply_smoke_slowdown(wm.smoke_start_by_edge, speed_factor=smoke_speed_factor)
            dist_w = _staging_node_arrivals_td(gm, d_real, snap.staging_depots)
            surv_e3 = {c_id: d_h for c_id, d_h in e3_holds.items() if _crew_corridor_reach_from_dist(gm, dist_w, c_id)[0]}
            g_real_e3 = gm.apply_defense(surv_e3) if surv_e3 else gm

            if m_idx == 0:
                t_cut = min(1800, (gm.H // (2 * delta_replan_s)) * delta_replan_s)
                if t_cut >= delta_replan_s:
                    _, inv_info = verify_hidden_future_invariance_v2(
                        snap_c, t_cut=t_cut, delta_replan_s=delta_replan_s,
                        initial_trips=plans["E3_green"].trips, initial_holds=e3_holds,
                        initial_starts=green_starts, g_nom=g_free_c, g_esc_0=g_e3_esc,
                        d_esc_0=d_e3_esc, g_real=g_real_e3, d_td_real=d_real, cfg=cfg,
                        trapped_set=tr_e3, threatened_pool=threatened_pool, alpha_e3=alpha_e3,
                        feed_cfg=feed_primary,
                    )
                    invariance_checks[key] = inv_info

            cl_specs = (
                ("E3_default_causal_noreplan", plans["E3_default"], default_starts, feed_no_replan),
                ("CL_E3_default_primary", plans["E3_default"], default_starts, feed_primary),
                ("CL_E3_default_van_art", plans["E3_default"], default_starts, feed_van_art),
                ("CL_E3_default_full_delayed", plans["E3_default"], default_starts, feed_full_delayed),
                ("E3_green_causal_noreplan", plans["E3_green"], green_starts, feed_no_replan),
                ("CL_E3_green_primary", plans["E3_green"], green_starts, feed_primary),
                ("CL_E3_green_van_art", plans["E3_green"], green_starts, feed_van_art),
                ("CL_E3_green_full_delayed", plans["E3_green"], green_starts, feed_full_delayed),
            )
            for pname, sched_obj, starts_p, fcfg in cl_specs:
                cl = simulate_zero_clairvoyance_world_v2(
                    snap_c, delta_replan_s=delta_replan_s, initial_trips=sched_obj.trips,
                    initial_holds=e3_holds, initial_starts=starts_p, g_nom=g_free_c,
                    g_esc_0=g_e3_esc, d_esc_0=d_e3_esc, g_real=g_real_e3, d_td_real=d_real,
                    cfg=cfg, trapped_set=tr_e3, threatened_pool=threatened_pool,
                    alpha_e3=alpha_e3, feed_cfg=fcfg, feed_topology=topo_by_name[fcfg.name],
                )
                ze = int(cl["zero_entrapment"])
                dets = [{"world": m_idx, "snapshot": key, **d} for d in cl["entrapped_details"]]
                for bucket in (snap_res[pname], agg[pname]):
                    bucket["ze"] += ze
                    bucket["ent"] += int(cl["entrapments"])
                    bucket["unburned_self"] += int(cl["unburned_self_aborts"])
                    bucket["res"] += float(cl["completed_residents"])
                    bucket["pro_ab"] += int(cl["safe_aborts_proactive"])
                    bucket["rea_ab"] += int(cl["safe_aborts_reactive"])
                    bucket["lats_ms"].extend(cl["replan_latencies_ms"])
                    bucket["details"].extend(dets)
                agg[pname]["n"] += 1

        per_snap[key] = {
            "snapshot_id": snap.snapshot_id,
            "alpha_e3": round(alpha_e3, 4),
            "e3_holds": e3_holds,
            "policies": {
                pk: {
                    "ze_worlds": pv["ze"],
                    "n_worlds": pv["n"],
                    "ze_rate": round(pv["ze"] / max(1, pv["n"]), 4),
                    "entrapments": pv["ent"],
                    "unburned_self_aborts": pv["unburned_self"],
                    "mean_residents": round(pv["res"] / max(1, pv["n"]), 2),
                    "proactive_aborts": pv["pro_ab"],
                    "reactive_aborts": pv["rea_ab"],
                    "median_latency_ms": round(float(np.median(pv["lats_ms"])), 2) if pv["lats_ms"] else None,
                    "entrapped_details": pv["details"],
                }
                for pk, pv in snap_res.items()
            },
        }
        print(
            f"  [closed-loop-v2] {key} (alpha_e3={alpha_e3:.3f}): done in {time.perf_counter()-t_snap_0:.1f}s | "
            f"def_prim={snap_res['CL_E3_default_primary']['ze']}/{n_oos}, "
            f"grn_prim={snap_res['CL_E3_green_primary']['ze']}/{n_oos} (unb={snap_res['CL_E3_green_primary']['unburned_self']}), "
            f"inv={'PASS' if invariance_checks.get(key, {}).get('pass') else 'FAIL'}",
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
            "unburned_self_aborts": pv["unburned_self"],
            "mean_residents_per_world": round(pv["res"] / max(1, pv["n"]), 2),
            "proactive_aborts": pv["pro_ab"],
            "reactive_aborts": pv["rea_ab"],
            "median_latency_ms": round(float(np.median(pv["lats_ms"])), 2) if pv["lats_ms"] else None,
            "p95_latency_ms": round(float(np.percentile(pv["lats_ms"], 95)), 2) if pv["lats_ms"] else None,
            "entrapped_details": pv["details"],
        }

    inv_all_pass = bool(invariance_checks) and all(v["pass"] for v in invariance_checks.values())
    uiseong_grn_unb = per_snap["uiseong_1400"]["policies"]["CL_E3_green_primary"]["unburned_self_aborts"]
    uiseong_def_unb = per_snap["uiseong_1400"]["policies"]["CL_E3_default_primary"]["unburned_self_aborts"]
    c2_checks = {
        "ast_zero_clairvoyance": ast_ok,
        "hidden_future_invariance_4_of_4": inv_all_pass,
        "uiseong_green_primary_unburned_self_aborts_0": uiseong_grn_unb == 0,
        "default_primary_ge_90pct": pooled["CL_E3_default_primary"]["ze_rate"] >= 0.90,
        "green_primary_ge_90pct": pooled["CL_E3_green_primary"]["ze_rate"] >= 0.90,
        "default_van_art_ge_90pct": pooled["CL_E3_default_van_art"]["ze_rate"] >= 0.90,
        "green_van_art_ge_90pct": pooled["CL_E3_green_van_art"]["ze_rate"] >= 0.90,
        "all_median_latencies_lt_1000ms": all((v["median_latency_ms"] or 0.0) < 1000.0 for v in pooled.values()),
    }

    return {
        "protocol": "results_exp6/PROTOCOL_EXP6_REVIEW_SOLVER.md",
        "note": "Model output in simulated scenarios on reconstructed fire timing; strict zero-clairvoyance received-only feeds.",
        "ast_zero_clairvoyance_pass": ast_ok,
        "ast_violations": ast_viols,
        "hidden_future_invariance_all_pass": inv_all_pass,
        "hidden_future_invariance": invariance_checks,
        "cadence_s": delta_replan_s,
        "n_cal": n_cal,
        "n_oos_per_snapshot": n_oos,
        "uiseong_default_primary_unburned_self_aborts": uiseong_def_unb,
        "uiseong_green_primary_unburned_self_aborts": uiseong_grn_unb,
        "pooled": pooled,
        "per_snapshot": per_snap,
        "verdict_C_2": "PASS" if all(c2_checks.values()) else "FAIL",
        "verdict_C_2_checks": c2_checks,
        "wall_s": round(time.perf_counter() - t_all, 2),
    }


def main() -> int:
    ap = argparse.ArgumentParser(description="Exp 6 Phase C.2: De-duplicated closed-loop replanning v2.")
    ap.add_argument("--out", default=str(OUT_JSON))
    ap.add_argument("--n-cal", type=int, default=20)
    ap.add_argument("--n-oos", type=int, default=10)
    ap.add_argument("--ast-only", action="store_true")
    args = ap.parse_args()

    ok_ast, viols = audit_v2_ast()
    print(f"AST Zero-Clairvoyance Check (v2 + feed): {'PASS' if ok_ast else 'FAIL'} (violations={len(viols)})", flush=True)
    if viols:
        print(json.dumps(viols, indent=2))
    if args.ast_only:
        return 0 if ok_ast else 1

    res = run_closed_loop_v2_benchmark(n_cal=args.n_cal, n_oos=args.n_oos)
    out_p = Path(args.out)
    out_p.parent.mkdir(parents=True, exist_ok=True)
    out_p.write_text(json.dumps(res, indent=2) + "\n", encoding="utf-8")
    print(f"Saved {out_p} in {res['wall_s']}s | C-2 = {res['verdict_C_2']}", flush=True)
    print("Checks:", json.dumps(res["verdict_C_2_checks"], indent=2), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
