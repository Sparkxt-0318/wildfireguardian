"""Experiment 10 Layer 2: Backend-Agnostic Road-Hazard Interface & Adapters.

Enforces the frozen 3-layer boundary in `results_exp10/PROTOCOL_EXP10_DECOUPLED_ROUTER.md`:
  - Layer 1 (Upstream Fire State) -> Layer 2 (`EdgeHazardState`) -> Layer 3 (Dynamic Router)
  - Strictly preserves `0 <= p_passable_civ <= p_passable_van <= p_passable_eng <= 1`
  - Never modifies frozen `src/pass4.py`, `src/pass4_memory.py`, `src/pass4_v3.py`,
    or `src/ctm_traffic.py`.

Adapters provided:
  1. `PASS4G4SpottingAdapter`: wraps `PASS4V3Config.g4_asymmetric_physical(...)`,
     `src/spotting_kernel.py` (calibrated Exp 8 Sardoy/Schroeder kernel), and
     `M03 [L1*+L2*]` (`causal_slice_dedup` + `L2MoistureLayer` from
     `results_sat_ablation/scripts/sat_layers.py`).
  2. `HistoricalOracleAdapter`: wraps reconstructed fire arrival timing (NIST TN 2135/2252
     RBF on Camp Fire, Choi 375 m TOA on Uiseong, or explicit per-edge arrival dicts)
     to isolate router performance from upstream fire-model error.
  3. `WRFSFIREAdapter`: documented NetCDF interface stub (`TIGN_G`, `U10`, `V10`, `FGRNHFX`)
     for drop-in SJSU WIRC integration without touching Layer 3 router code.

All passability and hazard values are strictly model outputs on reconstructed timing
or causal archival telemetry in simulated scenarios.
"""
from __future__ import annotations

import abc
import dataclasses
import importlib.util
import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping, Sequence

import numpy as np

from .model import INF_TIME, DynamicGraph
from .pass4 import (
    FLAMING_RESIDENCE_S,
    HUMAN_REVIEW_PROB_BAND,
    MIN_HEAD_SPREAD_MPS,
    P_PASSABLE_BLOCK_THRESHOLD,
    UNOBSERVED_P_PASSABLE,
    WIND_SPREAD_RULE_FRAC,
    HazardMechanism,
    VehicleClass,
    wind_from_deg_to_downwind_unit,
)
from .pass4_v3 import (
    G4_ASYMMETRIC_AVOID_P_THRESHOLD,
    PASS4V3Config,
    Q_CRIT_G4_PHYSICAL_KW_M2,
    UpstreamFront,
    evaluate_pass4_v3_point,
    propagate_fire_front_upstream,
)
from .spotting_kernel import (
    SpottingConfig,
    couple_pass4_v3_with_spotting,
    evaluate_spotting_batch,
)

ROOT = Path(__file__).resolve().parents[1]
_SAT_LAYERS_PATH = ROOT / "results_sat_ablation" / "scripts" / "sat_layers.py"
_SAT_LAYERS_MOD: Any | None = None

# Calibrated Exp 8 primary spotting configuration (Camp Fire + Uiseong west RD1-RD8)
EXP8_CALIBRATED_SPOTTING_CFG = SpottingConfig(
    kernel="sardoy_lognormal",
    ignition_model="schroeder",
    mu_0=5.6,
    sigma=1.05,
    kappa_theta_max=4.0,
    ember_flux_n0=3.0e-6,
    max_range_m=12000.0,
)


def _load_sat_layers_module() -> Any:
    """Dynamically load `results_sat_ablation/scripts/sat_layers.py` once (read-only)."""
    global _SAT_LAYERS_MOD
    if _SAT_LAYERS_MOD is not None:
        return _SAT_LAYERS_MOD
    if not _SAT_LAYERS_PATH.exists():
        raise FileNotFoundError(f"Expected sat_layers module at {_SAT_LAYERS_PATH}")
    spec = importlib.util.spec_from_file_location("wfg_exp10_sat_layers", _SAT_LAYERS_PATH)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Could not create import spec for {_SAT_LAYERS_PATH}")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    _SAT_LAYERS_MOD = mod
    return mod


# ---------------------------------------------------------------------------
# 1. Layer 2 Output Contract: EdgeHazardState
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class EdgeHazardState:
    """Backend-agnostic per-edge, per-tick hazard state consumed by Layer 3 routing.

    Enforces exact vehicle-class passability monotonicity (`CIV <= VAN <= ENG`),
    bounds in `[0, 1]`, and explicit `[0.50, 0.70)` civilian avoidance band flagging.
    """

    edge_id: int
    t_eval_s: float
    p_passable_civ: float
    p_passable_van: float
    p_passable_eng: float
    p_spot: float
    dominant_mechanism: str
    speed_factor: float
    t_block_est_s: float | None
    telemetry_observed: bool
    requires_human_review: bool
    avoid_band_civ: bool
    # Additional diagnostic & gating fields (defaults preserve minimal construction)
    q_rad_kw_m2: float = 0.0
    hard_fire_overlap: bool = False
    coarse_uncertainty_only: bool = False
    speed_factor_van: float | None = None
    speed_factor_eng: float | None = None
    p_passable_civ_q05: float | None = None
    p_passable_civ_q95: float | None = None

    def __post_init__(self) -> None:
        for name, val in (
            ("p_passable_civ", self.p_passable_civ),
            ("p_passable_van", self.p_passable_van),
            ("p_passable_eng", self.p_passable_eng),
            ("p_spot", self.p_spot),
            ("speed_factor", self.speed_factor),
        ):
            if not math.isfinite(val) or val < -1.0e-12 or val > 1.0 + 1.0e-12:
                raise ValueError(f"{name} must be finite in [0, 1], got {val}")
        if self.p_passable_civ > self.p_passable_van + 1.0e-12:
            raise ValueError(
                f"Monotonicity violation on edge {self.edge_id}: "
                f"p_passable_civ ({self.p_passable_civ}) > p_passable_van ({self.p_passable_van})"
            )
        if self.p_passable_van > self.p_passable_eng + 1.0e-12:
            raise ValueError(
                f"Monotonicity violation on edge {self.edge_id}: "
                f"p_passable_van ({self.p_passable_van}) > p_passable_eng ({self.p_passable_eng})"
            )
        if not math.isfinite(self.q_rad_kw_m2) or self.q_rad_kw_m2 < 0.0:
            raise ValueError(f"q_rad_kw_m2 must be finite and >= 0, got {self.q_rad_kw_m2}")

    def p_passable_for(self, vehicle_class: str | VehicleClass) -> float:
        vc = vehicle_class.value if isinstance(vehicle_class, VehicleClass) else str(vehicle_class).upper()
        if vc == "CIV":
            return float(self.p_passable_civ)
        if vc == "VAN":
            return float(self.p_passable_van)
        if vc == "ENG":
            return float(self.p_passable_eng)
        raise ValueError(f"Unsupported vehicle_class={vehicle_class!r}")

    def is_blocked(self, vehicle_class: str | VehicleClass = "CIV", threshold: float = P_PASSABLE_BLOCK_THRESHOLD) -> bool:
        return self.p_passable_for(vehicle_class) < float(threshold)

    def is_thermally_passable_for_emergency(self, threshold: float = P_PASSABLE_BLOCK_THRESHOLD) -> bool:
        """True iff edge is blocked for CIV (e.g. > 2.5 kW/m^2 or debris) yet passable for VAN or ENG."""
        return (self.p_passable_civ < threshold) and (
            self.p_passable_van >= threshold or self.p_passable_eng >= threshold
        )

    def effective_speed_factor(self, vehicle_class: str | VehicleClass = "CIV") -> float:
        vc = vehicle_class.value if isinstance(vehicle_class, VehicleClass) else str(vehicle_class).upper()
        if vc == "CIV":
            return float(self.speed_factor)
        if vc == "VAN":
            if self.speed_factor_van is not None:
                return float(self.speed_factor_van)
            return float(self.speed_factor) if self.p_passable_civ >= 0.50 else (0.60 if self.p_passable_van >= 0.50 else 0.0)
        if vc == "ENG":
            if self.speed_factor_eng is not None:
                return float(self.speed_factor_eng)
            return float(self.speed_factor) if self.p_passable_civ >= 0.50 else (0.75 if self.p_passable_eng >= 0.50 else 0.0)
        raise ValueError(f"Unsupported vehicle_class={vehicle_class!r}")


def count_monotonicity_violations(states: Mapping[int, EdgeHazardState] | Iterable[EdgeHazardState]) -> int:
    """Count any `CIV <= VAN <= ENG` passability ordering inversions."""
    seq = states.values() if isinstance(states, Mapping) else states
    viol = 0
    for st in seq:
        if (st.p_passable_civ > st.p_passable_van + 1.0e-12) or (st.p_passable_van > st.p_passable_eng + 1.0e-12):
            viol += 1
    return viol


def _graph_edge_midpoints(graph: DynamicGraph) -> np.ndarray:
    """Return `(E, 2)` midpoint coordinates for every directed edge in `graph`."""
    E = graph.n_edges
    if graph.node_xy is None:
        return np.zeros((E, 2), dtype=float)
    xy = np.asarray(graph.node_xy, dtype=float)
    t_arr = np.asarray(graph.tail, dtype=np.intp)
    h_arr = np.asarray(graph.head, dtype=np.intp)
    return 0.5 * (xy[t_arr] + xy[h_arr])


def _make_clear_state(edge_id: int, t_eval_s: float) -> EdgeHazardState:
    return EdgeHazardState(
        edge_id=edge_id,
        t_eval_s=float(t_eval_s),
        p_passable_civ=1.0,
        p_passable_van=1.0,
        p_passable_eng=1.0,
        p_spot=0.0,
        dominant_mechanism=HazardMechanism.NONE.value,
        speed_factor=1.0,
        t_block_est_s=None,
        telemetry_observed=True,
        requires_human_review=False,
        avoid_band_civ=False,
        q_rad_kw_m2=0.0,
        hard_fire_overlap=False,
        coarse_uncertainty_only=False,
        speed_factor_van=1.0,
        speed_factor_eng=1.0,
    )


def _make_unobserved_state(
    edge_id: int,
    t_eval_s: float,
    unobserved_p: float = UNOBSERVED_P_PASSABLE,
) -> EdgeHazardState:
    p = float(min(1.0, max(0.0, unobserved_p)))
    return EdgeHazardState(
        edge_id=edge_id,
        t_eval_s=float(t_eval_s),
        p_passable_civ=p,
        p_passable_van=p,
        p_passable_eng=p,
        p_spot=0.0,
        dominant_mechanism=HazardMechanism.TELEMETRY_GAP.value,
        speed_factor=0.0,
        t_block_est_s=None,
        telemetry_observed=False,
        requires_human_review=True,
        avoid_band_civ=False,
        q_rad_kw_m2=0.0,
        hard_fire_overlap=False,
        coarse_uncertainty_only=True,
        speed_factor_van=0.0,
        speed_factor_eng=0.0,
    )


# ---------------------------------------------------------------------------
# 2. Abstract Hazard Adapter Base
# ---------------------------------------------------------------------------

class HazardAdapter(abc.ABC):
    """Backend-agnostic Layer 2 interface producing `EdgeHazardState` streams."""

    adapter_name: str = "abstract_hazard_adapter"

    @abc.abstractmethod
    def evaluate_tick(
        self,
        graph: DynamicGraph,
        t_eval_s: float,
        *,
        edge_ids: Sequence[int] | None = None,
    ) -> dict[int, EdgeHazardState]:
        """Evaluate hazard state for all (or requested) edges at causal time `t_eval_s`."""

    def evaluate_stream(
        self,
        graph: DynamicGraph,
        tick_times_s: Sequence[float],
        *,
        edge_ids: Sequence[int] | None = None,
    ) -> dict[float, dict[int, EdgeHazardState]]:
        """Pre-evaluate a fixed hazard stream across `tick_times_s` for exact 4-strategy parity."""
        return {
            float(t): self.evaluate_tick(graph, float(t), edge_ids=edge_ids)
            for t in tick_times_s
        }


# ---------------------------------------------------------------------------
# 3. Adapter 1: PASS4G4SpottingAdapter (PASS-4 v3 G4 + Exp 8 Spotting + M03)
# ---------------------------------------------------------------------------

class PASS4G4SpottingAdapter(HazardAdapter):
    """Couples frozen `PASS4V3Config.g4_asymmetric_physical(...)`, Exp 8 `src/spotting_kernel.py`,
    and `M03 [L1*+L2*]` (`causal_slice_dedup` + `L2MoistureLayer` from `sat_layers.py`).

    Zero internal router/traffic logic; strictly causal (`fire_t_s <= t_eval_s`);
    uses spatial cell deduplication across in-range road edges to preserve single-core
    county-graph latency well within <= 10.0 s.
    """

    adapter_name: str = "pass4_g4_spotting_m03"

    def __init__(
        self,
        fire_xy: np.ndarray,
        fire_t_s: np.ndarray,
        *,
        fire_radius_m: np.ndarray | None = None,
        fire_elev_m: np.ndarray | None = None,
        wind_mps: float = 10.0,
        wind_from_deg: float = 45.0,
        wind_fn: Callable[[float], tuple[float, float]] | None = None,
        dem: Any | None = None,
        l2_layer: Any | None = None,
        xy_to_lonlat: Callable[[float, float], tuple[float, float]] | None = None,
        epoch_utc_s: float = 0.0,
        upstream_mode: str = "wind_ellipse",
        g4_overrides: dict[str, Any] | None = None,
        spotting_cfg: SpottingConfig = EXP8_CALIBRATED_SPOTTING_CFG,
        spotting_dt_s: float = 1800.0,
        fuel_class: str = "fine_dead_default",
        fmc_dead_pct: float = 6.0,
        fuel_temp_c: float = 20.0,
        compute_spotting_uq: bool = False,
        max_age_s: float = 14400.0,
        dedup_grid_m: float = 100.0,
        spatial_cell_m: float = 200.0,
        max_hazard_range_m: float = 12000.0,
        horizon_s: float = 28800.0,
        telemetry_alive_fn: Callable[[float], bool] | None = None,
        telemetry_last_update_fn: Callable[[float], float | None] | None = None,
        coarse_radius_threshold_m: float = 900.0,
    ) -> None:
        self.fire_xy = np.asarray(fire_xy, dtype=float)
        self.fire_t_s = np.asarray(fire_t_s, dtype=float)
        if self.fire_t_s.size == 0:
            self.fire_xy = np.zeros((0, 2), dtype=float)
        elif self.fire_xy.shape != (self.fire_t_s.size, 2):
            raise ValueError(f"fire_xy shape {self.fire_xy.shape} != ({self.fire_t_s.size}, 2)")
        self.fire_radius_m = (
            np.full(self.fire_t_s.size, 375.0, dtype=float)
            if fire_radius_m is None
            else np.asarray(fire_radius_m, dtype=float)
        )
        self.fire_elev_m = None if fire_elev_m is None else np.asarray(fire_elev_m, dtype=float)
        self.wind_mps = float(wind_mps)
        self.wind_from_deg = float(wind_from_deg)
        self.wind_fn = wind_fn
        self.dem = dem
        self.l2_layer = l2_layer
        self.xy_to_lonlat = xy_to_lonlat
        self.epoch_utc_s = float(epoch_utc_s)
        self.upstream_mode = str(upstream_mode)
        self.g4_overrides = dict(g4_overrides or {})
        self.base_g4_cfg = PASS4V3Config.g4_asymmetric_physical(**self.g4_overrides)
        self.spotting_cfg = spotting_cfg
        self.spotting_dt_s = float(spotting_dt_s)
        self.fuel_class = str(fuel_class)
        self.fmc_dead_pct = float(fmc_dead_pct)
        self.fuel_temp_c = float(fuel_temp_c)
        self.compute_spotting_uq = bool(compute_spotting_uq)
        self.max_age_s = float(max_age_s)
        self.dedup_grid_m = float(dedup_grid_m)
        self.spatial_cell_m = max(10.0, float(spatial_cell_m))
        self.max_hazard_range_m = max(500.0, float(max_hazard_range_m))
        self.horizon_s = float(horizon_s)
        self.telemetry_alive_fn = telemetry_alive_fn
        self.telemetry_last_update_fn = telemetry_last_update_fn
        self.coarse_radius_threshold_m = float(coarse_radius_threshold_m)

        self._sat_mod = _load_sat_layers_module()
        self.sat_stack_code: str = str(self._sat_mod.mask_to_code(self._sat_mod.DEFAULT_PRODUCTION_SAT_MASK))
        self._midpoint_cache: dict[int, np.ndarray] = {}
        self._dem_cell_cache: dict[tuple[int, int], tuple[float | None, float]] = {}

    def _get_midpoints(self, graph: DynamicGraph) -> np.ndarray:
        gid = id(graph)
        arr = self._midpoint_cache.get(gid)
        if arr is None or len(arr) != graph.n_edges:
            arr = _graph_edge_midpoints(graph)
            self._midpoint_cache[gid] = arr
        return arr

    def _query_dem(self, cell_key: tuple[int, int], x: float, y: float) -> tuple[float | None, float]:
        if self.dem is None:
            return None, 0.0
        cached = self._dem_cell_cache.get(cell_key)
        if cached is not None:
            return cached
        if hasattr(self.dem, "elev_and_slope_pct_utm"):
            res = self.dem.elev_and_slope_pct_utm(x, y)
        elif callable(self.dem):
            res = self.dem(x, y)
        else:
            res = (None, 0.0)
        self._dem_cell_cache[cell_key] = (res[0], float(res[1]))
        return self._dem_cell_cache[cell_key]

    def _query_l2_for_tick(
        self,
        t_eval_s: float,
        ref_xy: tuple[float, float],
    ) -> tuple[PASS4V3Config, float, float]:
        """Query optional M03 L2* moisture layer at `(ref_lon, ref_lat, epoch + t_eval_s)`."""
        if self.l2_layer is None or self.xy_to_lonlat is None:
            return self.base_g4_cfg, 1.0, self.fmc_dead_pct
        lon, lat = self.xy_to_lonlat(float(ref_xy[0]), float(ref_xy[1]))
        fmc_eff, m_ros, _fmc_foliar, bcond = self.l2_layer.query(lon, lat, self.epoch_utc_s + t_eval_s)
        overrides = dict(self.g4_overrides)
        overrides.setdefault("byram_intensity_kw_m", 12000.0 * float(m_ros))
        overrides.setdefault("burn_condition", str(bcond))
        cfg = PASS4V3Config.g4_asymmetric_physical(**overrides)
        fmc_pct = float(min(35.0, max(2.0, float(fmc_eff) * 100.0)))
        return cfg, float(m_ros), fmc_pct

    def evaluate_tick(
        self,
        graph: DynamicGraph,
        t_eval_s: float,
        *,
        edge_ids: Sequence[int] | None = None,
    ) -> dict[int, EdgeHazardState]:
        t_eval = float(t_eval_s)
        eids = list(range(graph.n_edges)) if edge_ids is None else [int(e) for e in edge_ids]
        if not eids:
            return {}

        tel_alive = True if self.telemetry_alive_fn is None else bool(self.telemetry_alive_fn(t_eval))
        tel_last = None if self.telemetry_last_update_fn is None else self.telemetry_last_update_fn(t_eval)
        if tel_last is not None and float(tel_last) > t_eval + 1.0e-6:
            raise ValueError(f"Non-causal telemetry_last_update_s={tel_last} > t_eval_s={t_eval}")
        tel_stale = (
            tel_last is not None
            and (t_eval - float(tel_last)) > float(self.base_g4_cfg.telemetry_timeout_s)
        )

        # Strictly causal M03 [L1*+L2*] pixel-deduplicated active-fire slice
        s_xy, s_t, s_rad, s_el = self._sat_mod.causal_slice_dedup(
            self.fire_xy,
            self.fire_t_s,
            self.fire_radius_m,
            self.fire_elev_m,
            t_eval,
            max_age_s=self.max_age_s,
            dedup_grid_m=self.dedup_grid_m,
        )

        # Conservative fail-safe unobserved handling (never silent OPEN on blackout/missing feed)
        if (not tel_alive) or tel_stale or len(s_t) == 0:
            p_u = float(self.base_g4_cfg.unobserved_p_passable)
            return {e: _make_unobserved_state(e, t_eval, unobserved_p=p_u) for e in eids}

        ws, wd = self.wind_fn(t_eval) if self.wind_fn is not None else (self.wind_mps, self.wind_from_deg)
        ws = max(0.0, float(ws))
        wd = float(wd)

        # Fire centroid for L2* moisture & ROS adjustment
        ref_xy = (float(np.mean(s_xy[:, 0])), float(np.mean(s_xy[:, 1])))
        cfg_g4, m_ros, fmc_pct = self._query_l2_for_tick(t_eval, ref_xy)

        if self.upstream_mode == "wind_ellipse" and abs(m_ros - 1.0) > 1.0e-6:
            front: UpstreamFront = self._sat_mod.propagate_fire_front_scaled(
                s_xy,
                s_t,
                t_eval,
                fire_radius_m=s_rad,
                fire_elev_m=s_el,
                wind_mps=ws,
                wind_from_deg=wd,
                m_ros=m_ros,
                flaming_residence_s=cfg_g4.flaming_residence_s,
            )
        else:
            front = propagate_fire_front_upstream(
                s_xy,
                s_t,
                t_eval,
                mode=self.upstream_mode,
                fire_radius_m=s_rad,
                fire_elev_m=s_el,
                wind_mps=ws,
                wind_from_deg=wd,
                flaming_residence_s=cfg_g4.flaming_residence_s,
                use_burnout=cfg_g4.use_burnout,
            )

        mid_all = self._get_midpoints(graph)
        eid_arr = np.asarray(eids, dtype=np.intp)
        mids = mid_all[eid_arr]

        # Bounding-box range filter around causal active/recent sources
        mr = self.max_hazard_range_m + float(np.max(front.semi_major_m)) if front.n_sources > 0 else self.max_hazard_range_m
        xmin = float(np.min(s_xy[:, 0])) - mr
        xmax = float(np.max(s_xy[:, 0])) + mr
        ymin = float(np.min(s_xy[:, 1])) - mr
        ymax = float(np.max(s_xy[:, 1])) + mr
        in_range = (
            (mids[:, 0] >= xmin)
            & (mids[:, 0] <= xmax)
            & (mids[:, 1] >= ymin)
            & (mids[:, 1] <= ymax)
        )

        out: dict[int, EdgeHazardState] = {}
        out_idx = np.flatnonzero(~in_range)
        for i in out_idx.tolist():
            e = eids[i]
            out[e] = _make_clear_state(e, t_eval)

        in_idx = np.flatnonzero(in_range)
        if in_idx.size == 0:
            return out

        # Spatial cell deduplication over in-range edges
        inv_cell = 1.0 / self.spatial_cell_m
        in_xy = mids[in_idx]
        qx = np.rint(in_xy[:, 0] * inv_cell).astype(np.int64)
        qy = np.rint(in_xy[:, 1] * inv_cell).astype(np.int64)

        cell_to_local_edges: dict[tuple[int, int], list[int]] = {}
        cell_keys: list[tuple[int, int]] = []
        cell_coords: list[tuple[float, float]] = []
        for pos, idx_in_eids in enumerate(in_idx.tolist()):
            key = (int(qx[pos]), int(qy[pos]))
            lst = cell_to_local_edges.get(key)
            if lst is None:
                cell_to_local_edges[key] = [idx_in_eids]
                cell_keys.append(key)
                cell_coords.append((key[0] * self.spatial_cell_m, key[1] * self.spatial_cell_m))
            else:
                lst.append(idx_in_eids)

        cell_xy_arr = np.asarray(cell_coords, dtype=float)
        # Vectorized Exp 8 spotting batch over unique in-range cells
        spot_res = evaluate_spotting_batch(
            road_xy=cell_xy_arr,
            t_eval_s=t_eval,
            fire_xy=s_xy,
            fire_t_s=s_t,
            wind_mps=ws,
            wind_from_deg=wd,
            dt_s=self.spotting_dt_s,
            fire_area_m2=np.pi * (s_rad ** 2),
            fmc_dead_pct=fmc_pct,
            fuel_temp_c=self.fuel_temp_c,
            fuel_class=self.fuel_class,
            strict_causality=True,
            compute_uncertainty=self.compute_spotting_uq,
            cfg=self.spotting_cfg,
        )

        ux, uy = wind_from_deg_to_downwind_unit(wd)
        v_head_eff = max(MIN_HEAD_SPREAD_MPS, WIND_SPREAD_RULE_FRAC * ws) * max(0.25, m_ros)
        hr_band = (cfg_g4.human_review_prob_low, cfg_g4.human_review_prob_high)

        # Active source mask for causal ETA and coarse-footprint provenance
        ages_s = np.maximum(0.0, t_eval - s_t)
        act_mask = (ages_s <= cfg_g4.flaming_residence_s) if cfg_g4.use_burnout else np.ones(len(s_t), dtype=bool)
        act_xy = s_xy[act_mask] if np.any(act_mask) else s_xy
        act_rad = s_rad[act_mask] if np.any(act_mask) else s_rad

        for ci, (ckey, (cx, cy)) in enumerate(zip(cell_keys, cell_coords)):
            road_el, road_slp = self._query_dem(ckey, cx, cy)
            ev_c = evaluate_pass4_v3_point(
                road_xy=(cx, cy),
                t_eval_s=t_eval,
                front=front,
                wind_mps=ws,
                wind_from_deg=wd,
                vehicle_class=VehicleClass.CIV,
                road_elev_m=road_el,
                road_slope_pct=road_slp,
                telemetry_last_update_s=tel_last,
                telemetry_alive=tel_alive,
                cfg=cfg_g4,
            )
            ev_v = evaluate_pass4_v3_point(
                road_xy=(cx, cy),
                t_eval_s=t_eval,
                front=front,
                wind_mps=ws,
                wind_from_deg=wd,
                vehicle_class=VehicleClass.VAN,
                road_elev_m=road_el,
                road_slope_pct=road_slp,
                telemetry_last_update_s=tel_last,
                telemetry_alive=tel_alive,
                cfg=cfg_g4,
            )
            ev_e = evaluate_pass4_v3_point(
                road_xy=(cx, cy),
                t_eval_s=t_eval,
                front=front,
                wind_mps=ws,
                wind_from_deg=wd,
                vehicle_class=VehicleClass.ENG,
                road_elev_m=road_el,
                road_slope_pct=road_slp,
                telemetry_last_update_s=tel_last,
                telemetry_alive=tel_alive,
                cfg=cfg_g4,
            )

            ps = float(spot_res.p_spot[ci])
            ps_q05 = None if spot_res.p_spot_q05 is None else float(spot_res.p_spot_q05[ci])
            ps_q95 = None if spot_res.p_spot_q95 is None else float(spot_res.p_spot_q95[ci])

            cc = couple_pass4_v3_with_spotting(
                ev_c, ps, p_spot_q05=ps_q05, p_spot_q95=ps_q95, human_review_band=hr_band,
            )
            cv = couple_pass4_v3_with_spotting(
                ev_v, ps, p_spot_q05=ps_q05, p_spot_q95=ps_q95, human_review_band=hr_band,
            )
            ce = couple_pass4_v3_with_spotting(
                ev_e, ps, p_spot_q05=ps_q05, p_spot_q95=ps_q95, human_review_band=hr_band,
            )

            # Nearest raw active source distance & radius (for overlap + coarse-uncertainty attribution)
            dx_a = cx - act_xy[:, 0]
            dy_a = cy - act_xy[:, 1]
            d_raw = np.hypot(dx_a, dy_a)
            near_i = int(np.argmin(d_raw))
            min_raw_center_d = float(d_raw[near_i])
            near_rad = float(act_rad[near_i])
            cos_dir = (dx_a[near_i] * ux + dy_a[near_i] * uy) / max(1.0, min_raw_center_d)

            # Check whether any sub-km active source (e.g. VIIRS 375 m / high-res perimeter) confirms close contact
            subkm_mask = act_rad < self.coarse_radius_threshold_m
            if np.any(subkm_mask):
                min_subkm_edge_d = float(np.min(np.maximum(0.0, d_raw[subkm_mask] - act_rad[subkm_mask])))
            else:
                min_subkm_edge_d = float("inf")

            # Strictly causal blocking ETA from current active front
            t_blk_est: float | None
            if cc.blocked:
                t_blk_est = t_eval
            elif math.isfinite(ev_c.min_front_dist_m):
                # Directional spread speed along fire-to-road vector
                if cos_dir >= 0.0:
                    v_dir = v_head_eff * (0.35 + 0.65 * cos_dir)
                else:
                    v_dir = v_head_eff * max(0.10, 0.35 + 0.25 * cos_dir)
                rem_d = max(0.0, float(ev_c.min_front_dist_m) - 100.0)
                est_t = t_eval + rem_d / max(0.05, v_dir)
                t_blk_est = float(est_t) if est_t <= self.horizon_s else None
            else:
                t_blk_est = None

            has_subkm_confirmation = min_subkm_edge_d <= 250.0
            hard_overlap = bool(
                cc.telemetry_observed
                and (
                    (min_subkm_edge_d <= 50.0)
                    or (min_raw_center_d <= min(350.0, 0.35 * near_rad) and cc.p_passable_total < 0.05)
                )
            )
            # Any block driven strictly by coarse >= 1 km geostationary footprints (without
            # sub-km confirmation) or distant spotting or telemetry gaps is coarse uncertainty only
            coarse_only = bool(
                (not cc.telemetry_observed)
                or (
                    cc.p_passable_total < P_PASSABLE_BLOCK_THRESHOLD
                    and (not has_subkm_confirmation)
                    and (
                        (near_rad >= self.coarse_radius_threshold_m)
                        or (cc.spotting_caused_block and ev_c.min_front_dist_m > 250.0)
                    )
                )
            )
            avoid_civ = bool(
                P_PASSABLE_BLOCK_THRESHOLD <= cc.p_passable_total < G4_ASYMMETRIC_AVOID_P_THRESHOLD
            )
            req_hr = bool(cc.requires_human_review or avoid_civ or coarse_only)
            p_civ_q05 = None if ps_q95 is None else float(max(0.0, min(1.0, ev_c.p_passable * (1.0 - ps_q95))))
            p_civ_q95 = None if ps_q05 is None else float(max(0.0, min(1.0, ev_c.p_passable * (1.0 - ps_q05))))

            template = EdgeHazardState(
                edge_id=0,
                t_eval_s=t_eval,
                p_passable_civ=float(cc.p_passable_total),
                p_passable_van=float(cv.p_passable_total),
                p_passable_eng=float(ce.p_passable_total),
                p_spot=ps,
                dominant_mechanism=str(cc.dominant_mechanism_label),
                speed_factor=float(cc.speed_factor),
                t_block_est_s=t_blk_est,
                telemetry_observed=bool(cc.telemetry_observed),
                requires_human_review=req_hr,
                avoid_band_civ=avoid_civ,
                q_rad_kw_m2=float(ev_c.radiant_flux_kw_m2),
                hard_fire_overlap=hard_overlap,
                coarse_uncertainty_only=coarse_only,
                speed_factor_van=float(cv.speed_factor),
                speed_factor_eng=float(ce.speed_factor),
                p_passable_civ_q05=p_civ_q05,
                p_passable_civ_q95=p_civ_q95,
            )

            for idx_in_eids in cell_to_local_edges[ckey]:
                e = eids[idx_in_eids]
                out[e] = dataclasses.replace(template, edge_id=e)

        return out


# ---------------------------------------------------------------------------
# 4. Adapter 2: HistoricalOracleAdapter (NIST TN 2135/2252 / Choi 375 m TOA)
# ---------------------------------------------------------------------------

class HistoricalOracleAdapter(HazardAdapter):
    """Wraps reconstructed fire arrival timing (NIST TN 2252/2135 RBF or Choi 375 m TOA)
    to isolate Layer 3 router behavior from upstream fire-model error.

    Produces physically coherent, strictly monotone `CIV <= VAN <= ENG` passabilities
    matching the G4 thermal hierarchy (`2.5 / 7.0 / 12.5 kW/m^2`) and `[0.50, 0.70)`
    approaching-fire avoidance band.
    """

    adapter_name: str = "historical_oracle"

    def __init__(
        self,
        edge_arrival_s: Mapping[int, float] | None = None,
        *,
        pre_thermal_civ_s: float = 300.0,
        avoid_band_horizon_s: float = 1200.0,
        approach_horizon_s: float = 3600.0,
        flaming_residence_s: float = FLAMING_RESIDENCE_S,
        use_burnout: bool = True,
        coarse_uncertainty_edges: Iterable[int] = (),
        telemetry_observed_fn: Callable[[float], bool] | None = None,
        source_label: str = "reconstructed_fire_toa",
    ) -> None:
        self._explicit_arr: dict[int, float] | None = (
            {int(e): float(t) for e, t in edge_arrival_s.items()}
            if edge_arrival_s is not None
            else None
        )
        self.pre_thermal_civ_s = max(1.0, float(pre_thermal_civ_s))
        self.avoid_band_horizon_s = max(self.pre_thermal_civ_s + 1.0, float(avoid_band_horizon_s))
        self.approach_horizon_s = max(self.avoid_band_horizon_s + 1.0, float(approach_horizon_s))
        self.flaming_residence_s = max(1.0, float(flaming_residence_s))
        self.use_burnout = bool(use_burnout)
        self.coarse_uncertainty_edges = frozenset(int(e) for e in coarse_uncertainty_edges)
        self.telemetry_observed_fn = telemetry_observed_fn
        self.source_label = str(source_label)

    @classmethod
    def from_dynamic_graph(
        cls,
        graph: DynamicGraph,
        *,
        source_label: str = "dynamic_graph_reconstructed_B",
        **kwargs: Any,
    ) -> "HistoricalOracleAdapter":
        """Build oracle directly from a `DynamicGraph`'s reconstructed blocking times `B[e]`."""
        arr = {
            e: float(graph.B[e][0][0])
            for e in range(graph.n_edges)
            if graph.B[e]
        }
        return cls(edge_arrival_s=arr, source_label=source_label, **kwargs)

    def _edge_arrival(self, graph: DynamicGraph, e: int) -> float | None:
        if self._explicit_arr is not None:
            v = self._explicit_arr.get(e)
            return None if (v is None or not math.isfinite(v) or v >= INF_TIME) else float(v)
        b = graph.B[e]
        return float(b[0][0]) if b else None

    def evaluate_tick(
        self,
        graph: DynamicGraph,
        t_eval_s: float,
        *,
        edge_ids: Sequence[int] | None = None,
    ) -> dict[int, EdgeHazardState]:
        t_eval = float(t_eval_s)
        eids = list(range(graph.n_edges)) if edge_ids is None else [int(e) for e in edge_ids]
        if self.telemetry_observed_fn is not None and not bool(self.telemetry_observed_fn(t_eval)):
            return {e: _make_unobserved_state(e, t_eval) for e in eids}

        out: dict[int, EdgeHazardState] = {}
        pre_t = self.pre_thermal_civ_s
        avoid_t = self.avoid_band_horizon_s
        app_t = self.approach_horizon_s
        tau_res = self.flaming_residence_s

        for e in eids:
            t_arr = self._edge_arrival(graph, e)
            is_coarse = e in self.coarse_uncertainty_edges
            if t_arr is None:
                out[e] = _make_clear_state(e, t_eval)
                continue

            lead_s = t_arr - t_eval
            if lead_s <= 0.0:
                age_s = -lead_s
                if self.use_burnout and age_s > tau_res:
                    # Post-front debris: CIV remains blocked, VAN/ENG can traverse at reduced speed
                    p_civ, p_van, p_eng = 0.15, 0.60, 0.80
                    spd_c, spd_v, spd_e = 0.0, 0.50, 0.75
                    mech = HazardMechanism.DEBRIS_POST.value
                    q_rad = 1.0
                    hard_ov = True
                else:
                    # Active direct fire overlap
                    p_civ, p_van, p_eng = 0.0, 0.0, 0.0
                    spd_c, spd_v, spd_e = 0.0, 0.0, 0.0
                    mech = "FIRE_ARRIVAL_ORACLE"
                    q_rad = 35.0
                    hard_ov = True
                out[e] = EdgeHazardState(
                    edge_id=e,
                    t_eval_s=t_eval,
                    p_passable_civ=p_civ,
                    p_passable_van=p_van,
                    p_passable_eng=p_eng,
                    p_spot=0.0,
                    dominant_mechanism=mech,
                    speed_factor=spd_c,
                    t_block_est_s=t_arr,
                    telemetry_observed=True,
                    requires_human_review=is_coarse,
                    avoid_band_civ=False,
                    q_rad_kw_m2=q_rad,
                    hard_fire_overlap=hard_ov,
                    coarse_uncertainty_only=is_coarse,
                    speed_factor_van=spd_v,
                    speed_factor_eng=spd_e,
                )
            elif lead_s <= pre_t:
                # Pre-arrival thermal tiering band: > 2.5 kW/m^2 (CIV blocked) yet <= 7.0/12.5 (VAN/ENG passable)
                u = lead_s / pre_t  # 0 at arrival -> 1 at pre_t
                p_civ = 0.20 + 0.29 * u          # [0.20, 0.49]
                p_van = 0.55 + 0.23 * u          # [0.55, 0.78]
                p_eng = 0.75 + 0.15 * u          # [0.75, 0.90]
                q_rad = 6.5 - 3.8 * u            # 6.5 -> 2.7 kW/m^2 (in (2.5, 7.0] thermal gap)
                p_spot = 0.35 * (1.0 - 0.5 * u)
                out[e] = EdgeHazardState(
                    edge_id=e,
                    t_eval_s=t_eval,
                    p_passable_civ=p_civ,
                    p_passable_van=p_van,
                    p_passable_eng=p_eng,
                    p_spot=p_spot,
                    dominant_mechanism=HazardMechanism.HEAT_RAD.value,
                    speed_factor=0.0,
                    t_block_est_s=t_arr,
                    telemetry_observed=True,
                    requires_human_review=True,
                    avoid_band_civ=False,
                    q_rad_kw_m2=q_rad,
                    hard_fire_overlap=False,
                    coarse_uncertainty_only=is_coarse,
                    speed_factor_van=0.65 + 0.15 * u,
                    speed_factor_eng=0.80 + 0.10 * u,
                )
            elif lead_s <= avoid_t:
                # Approaching-fire civilian avoidance band [0.50, 0.70)
                u = (lead_s - pre_t) / (avoid_t - pre_t)
                p_civ = 0.50 + 0.199 * u         # [0.50, 0.699]
                p_van = 0.78 + 0.16 * u          # [0.78, 0.94]
                p_eng = 0.90 + 0.08 * u          # [0.90, 0.98]
                q_rad = 2.4 * (1.0 - 0.7 * u)
                p_spot = 0.18 * (1.0 - u) + 0.03 * u
                spd_c = 0.70 + 0.25 * u
                out[e] = EdgeHazardState(
                    edge_id=e,
                    t_eval_s=t_eval,
                    p_passable_civ=p_civ,
                    p_passable_van=p_van,
                    p_passable_eng=p_eng,
                    p_spot=p_spot,
                    dominant_mechanism=HazardMechanism.SMOKE_VIS.value,
                    speed_factor=spd_c,
                    t_block_est_s=t_arr,
                    telemetry_observed=True,
                    requires_human_review=True,
                    avoid_band_civ=True,
                    q_rad_kw_m2=q_rad,
                    hard_fire_overlap=False,
                    coarse_uncertainty_only=False,
                    speed_factor_van=0.85 + 0.12 * u,
                    speed_factor_eng=0.92 + 0.07 * u,
                )
            elif lead_s <= app_t:
                u = (lead_s - avoid_t) / (app_t - avoid_t)
                p_civ = 0.70 + 0.29 * u          # [0.70, 0.99]
                p_van = 0.94 + 0.055 * u         # [0.94, 0.995]
                p_eng = 0.98 + 0.02 * u          # [0.98, 1.00]
                p_spot = 0.03 * (1.0 - u)
                spd_c = 0.95 + 0.05 * u
                out[e] = EdgeHazardState(
                    edge_id=e,
                    t_eval_s=t_eval,
                    p_passable_civ=p_civ,
                    p_passable_van=p_van,
                    p_passable_eng=p_eng,
                    p_spot=p_spot,
                    dominant_mechanism=HazardMechanism.NONE.value if spd_c >= 0.99 else HazardMechanism.SMOKE_VIS.value,
                    speed_factor=spd_c,
                    t_block_est_s=t_arr,
                    telemetry_observed=True,
                    requires_human_review=False,
                    avoid_band_civ=False,
                    q_rad_kw_m2=0.5 * (1.0 - u),
                    hard_fire_overlap=False,
                    coarse_uncertainty_only=False,
                    speed_factor_van=min(1.0, spd_c + 0.03),
                    speed_factor_eng=1.0,
                )
            else:
                out[e] = EdgeHazardState(
                    edge_id=e,
                    t_eval_s=t_eval,
                    p_passable_civ=1.0,
                    p_passable_van=1.0,
                    p_passable_eng=1.0,
                    p_spot=0.0,
                    dominant_mechanism=HazardMechanism.NONE.value,
                    speed_factor=1.0,
                    t_block_est_s=t_arr,
                    telemetry_observed=True,
                    requires_human_review=False,
                    avoid_band_civ=False,
                    q_rad_kw_m2=0.0,
                    hard_fire_overlap=False,
                    coarse_uncertainty_only=False,
                    speed_factor_van=1.0,
                    speed_factor_eng=1.0,
                )

        return out


# ---------------------------------------------------------------------------
# 5. Adapter 3: WRFSFIREAdapter Interface Stub (SJSU WIRC Drop-In Contract)
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class WRFSFIREVariableSpec:
    """Expected NetCDF variable contract for SJSU WIRC WRF-SFIRE outputs."""

    name: str
    dims: tuple[str, ...]
    units: str
    required: bool
    description: str


WRFSFIRE_EXPECTED_VARIABLES: tuple[WRFSFIREVariableSpec, ...] = (
    WRFSFIREVariableSpec(
        name="TIGN_G",
        dims=("Time", "south_north_subgrid", "west_east_subgrid"),
        units="s",
        required=True,
        description=(
            "Fire ignition/arrival time on the WRF-SFIRE fuel subgrid (seconds since "
            "simulation start; large sentinel >= simulation end marks unburned cells). "
            "Strictly causal slicing retains only cells with TIGN_G <= t_eval_s."
        ),
    ),
    WRFSFIREVariableSpec(
        name="U10",
        dims=("Time", "south_north", "west_east"),
        units="m s-1",
        required=True,
        description="10 m zonal (east-positive) wind component on the atmospheric mass grid.",
    ),
    WRFSFIREVariableSpec(
        name="V10",
        dims=("Time", "south_north", "west_east"),
        units="m s-1",
        required=True,
        description=(
            "10 m meridional (north-positive) wind component on the atmospheric mass grid; "
            "combined with U10 to compute wind_mps = hypot(U10, V10) and meteorological "
            "wind_from_deg = (degrees(atan2(-U10, -V10)) % 360)."
        ),
    ),
    WRFSFIREVariableSpec(
        name="FGRNHFX",
        dims=("Time", "south_north_subgrid", "west_east_subgrid"),
        units="W m-2",
        required=True,
        description=(
            "Surface sensible heat flux from active fire cells on the fuel subgrid; "
            "integrated across flaming depth to parameterize Byram intensity I_b (kW/m) "
            "for PASS-4 v3 G4 radiant flux and Exp 8 ember-flux emission."
        ),
    ),
    WRFSFIREVariableSpec(
        name="FXLONG",
        dims=("Time", "south_north_subgrid", "west_east_subgrid"),
        units="degree_east",
        required=False,
        description="Fire subgrid cell longitude (WGS84; alternatively static 2-D grid).",
    ),
    WRFSFIREVariableSpec(
        name="FXLAT",
        dims=("Time", "south_north_subgrid", "west_east_subgrid"),
        units="degree_north",
        required=False,
        description="Fire subgrid cell latitude (WGS84; alternatively static 2-D grid).",
    ),
    WRFSFIREVariableSpec(
        name="XLONG",
        dims=("Time", "south_north", "west_east"),
        units="degree_east",
        required=False,
        description="Atmospheric grid longitude (WGS84) for U10/V10 interpolation.",
    ),
    WRFSFIREVariableSpec(
        name="XLAT",
        dims=("Time", "south_north", "west_east"),
        units="degree_north",
        required=False,
        description="Atmospheric grid latitude (WGS84) for U10/V10 interpolation.",
    ),
    WRFSFIREVariableSpec(
        name="Times",
        dims=("Time", "DateStrLen"),
        units="ISO-8601 UTC char array",
        required=False,
        description="WRF output frame timestamps (YYYY-MM-DD_HH:MM:SS UTC).",
    ),
)


class WRFSFIREAdapter(HazardAdapter):
    """Interface stub documenting the drop-in SJSU WIRC WRF-SFIRE NetCDF adapter.

    Designed so SJSU WIRC WRF-SFIRE outputs (`wrfout_*` / `creek_tign_g.nc` with
    `TIGN_G`, `U10`, `V10`, `FGRNHFX`) can drop directly into Layer 2 without
    modifying any Layer 3 routing, CTM, or fleet dispatch code.

    This stub performs zero file fabrication and intentionally raises
    `NotImplementedError` on `evaluate_tick` until bound to an authorized WRF-SFIRE
    NetCDF file and per-cell timing-uncertainty specification from SJSU WIRC.
    """

    adapter_name: str = "wrf_sfire_stub"
    REQUIRED_VARS: tuple[str, ...] = ("TIGN_G", "U10", "V10", "FGRNHFX")

    def __init__(
        self,
        netcdf_path: str | Path | None = None,
        *,
        simulation_start_utc: str | None = None,
        per_cell_timing_sigma_s: float | None = None,
        g4_overrides: dict[str, Any] | None = None,
        spotting_cfg: SpottingConfig = EXP8_CALIBRATED_SPOTTING_CFG,
    ) -> None:
        self.netcdf_path = None if netcdf_path is None else Path(netcdf_path)
        self.simulation_start_utc = simulation_start_utc
        self.per_cell_timing_sigma_s = per_cell_timing_sigma_s
        self.g4_overrides = dict(g4_overrides or {})
        self.spotting_cfg = spotting_cfg

    @classmethod
    def schema_spec(cls) -> list[dict[str, Any]]:
        """Return machine-readable NetCDF input contract for SJSU WIRC integration."""
        return [
            {
                "name": v.name,
                "dims": list(v.dims),
                "units": v.units,
                "required": v.required,
                "description": v.description,
            }
            for v in WRFSFIRE_EXPECTED_VARIABLES
        ]

    @classmethod
    def validate_dataset_schema(cls, available_variables: Iterable[str]) -> dict[str, Any]:
        """Validate whether a NetCDF variable list satisfies the WRF-SFIRE adapter contract."""
        avail = {str(v) for v in available_variables}
        missing_req = [v for v in cls.REQUIRED_VARS if v not in avail]
        optional_vars = [v.name for v in WRFSFIRE_EXPECTED_VARIABLES if not v.required]
        missing_opt = [v for v in optional_vars if v not in avail]
        return {
            "valid": len(missing_req) == 0,
            "required_variables": list(cls.REQUIRED_VARS),
            "missing_required": missing_req,
            "missing_optional": missing_opt,
            "present_count": len(avail),
        }

    def evaluate_tick(
        self,
        graph: DynamicGraph,
        t_eval_s: float,
        *,
        edge_ids: Sequence[int] | None = None,
    ) -> dict[int, EdgeHazardState]:
        raise NotImplementedError(
            "WRFSFIREAdapter is an interface stub awaiting authorized SJSU WIRC WRF-SFIRE "
            "NetCDF inputs (`TIGN_G`, `U10`, `V10`, `FGRNHFX`) and per-cell timing-error "
            "bounds. Once bound, extract causal active cells (`TIGN_G <= t_eval_s`), map "
            "(`U10`, `V10`) -> (wind_mps, wind_from_deg) and `FGRNHFX` -> Byram I_b, and "
            "delegate to PASS4V3Config.g4_asymmetric_physical + src/spotting_kernel.py "
            "without modifying Layer 3 router code."
        )


__all__ = [
    "EXP8_CALIBRATED_SPOTTING_CFG",
    "WRFSFIRE_EXPECTED_VARIABLES",
    "EdgeHazardState",
    "HazardAdapter",
    "HistoricalOracleAdapter",
    "PASS4G4SpottingAdapter",
    "WRFSFIREAdapter",
    "WRFSFIREVariableSpec",
    "count_monotonicity_violations",
]
