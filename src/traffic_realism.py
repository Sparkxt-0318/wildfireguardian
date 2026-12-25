"""Sub-Swarm 2: Firefighter/DOT-Grade Traffic Realism Module (AST-Pure Layer 3).

Provides strictly opt-in physical traffic extensions without modifying frozen `src/ctm_traffic.py`
or changing any default Exp 10-18 behavior:
  1. Per-edge real OSM + pre-fire PeMS `ca_meta.csv` lane-count overrides (`EdgeLaneOverrideMap`),
     closing Exp 15 Structural Gap 4 on 5-7 lane urban freeways (e.g., I-5 Silverado 2020) and
     filtering OSM collector/gore tagging artifacts along continuous freeway mainlines.
  2. Strictly pre-fire day-of-week-matched mid-corridor on-ramp inflows & off-ramp exit fractions
     (`CorridorRampProfile`) derived from consecutive PeMS station routine flux differences with
     exact CTM mass conservation (`<= 1e-12`) and zero evaluation-day leakage.
  3. Daganzo asymmetric merge & intersection spillback (`AsymmetricMergeConfig`).
  4. Two-phase DOT/Police contraflow setup-delay transition dynamics (`ContraflowTransitionSpec`):
     clearing interval (opposing flush with full 1.00x outbound flow by default) followed by
     linear mobilization ramp and smooth release.
  5. Multi-modal traffic classes (`CIV_CAR`, `TRANSIT_BUS`, `RAIL_SHUTTLE_HUB`,
     `EMERGENCY_FIRE_APPARATUS`): PCE-weighted bus flow with first-claim hub loading, bounded
     intermodal rail-shuttle transfer capacity, and counter-flow/shoulder-adjacent emergency
     apparatus travel times decoupled from civilian jam crawl (except under total physical
     blockage) with lane-width-dependent opposing-lane capacity drag.

Zero Layer 1/2 wildfire-physics imports (AST-pure Layer 3). All simulation outputs are model
outputs on reconstructed fire timing in simulated scenarios.
"""
from __future__ import annotations

import datetime
import json
import math
import re
import zipfile
import xml.etree.ElementTree as ET
from collections import defaultdict
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any, Mapping, Sequence

import numpy as np

from .ctm_traffic import (
    MAX_CTM_SLOWDOWN_MULT,
    ROAD_CLASS_LANES,
    ROAD_CLASS_SAT_FLOW_VPS_PER_LANE,
    TimeDependentTravelTimes,
    enforce_fifo_knots,
)
from .hazard_interface import EdgeHazardState
from .model import DynamicGraph

ROOT = Path(__file__).resolve().parent.parent
DATA_SW2 = ROOT / "data_sw2_traffic_biome"

# Physical lane bounds per OSM road class (directional lanes)
CLASS_LANE_BOUNDS: dict[str | None, tuple[float, float]] = {
    "motorway": (1.0, 8.0),
    "trunk": (1.0, 6.0),
    "primary": (1.0, 5.0),
    "secondary": (1.0, 4.0),
    "tertiary": (1.0, 3.0),
    "unclassified": (1.0, 2.0),
    "residential": (1.0, 2.0),
    "living_street": (1.0, 1.5),
    "service": (1.0, 1.5),
    "track": (0.75, 1.5),
    "path": (0.5, 1.0),
    None: (1.0, 2.0),
}


# ---------------------------------------------------------------------------
# 1. Typed Domain Models (Model the Domain + Foundational Thinking)
# ---------------------------------------------------------------------------

def _require_finite(name: str, val: float) -> float:
    v = float(val)
    if not math.isfinite(v):
        raise ValueError(f"{name} must be finite, got {val!r}")
    return v


def _require_pos(name: str, val: float) -> float:
    v = _require_finite(name, val)
    if v <= 0.0:
        raise ValueError(f"{name} must be > 0, got {val!r}")
    return v


def _require_nonneg(name: str, val: float) -> float:
    v = _require_finite(name, val)
    if v < 0.0:
        raise ValueError(f"{name} must be >= 0, got {val!r}")
    return v


class TrafficClass(str, Enum):
    CIV_CAR = "CIV_CAR"
    TRANSIT_BUS = "TRANSIT_BUS"
    RAIL_SHUTTLE_HUB = "RAIL_SHUTTLE_HUB"
    EMERGENCY_FIRE_APPARATUS = "EMERGENCY_FIRE_APPARATUS"


@dataclass(frozen=True, slots=True)
class EdgeLaneOverrideMap:
    """Per-edge directional lane overrides grounded strictly in real OSM tags and pre-fire PeMS metadata."""

    edge_lanes: Mapping[int, float]
    monitor_edge_lanes: Mapping[int, float] = field(default_factory=dict)
    source_mode: str = "osm_and_pems_meta"
    n_edges_overridden: int = 0
    zero_eval_day_leakage: bool = True

    def __post_init__(self) -> None:
        if self.n_edges_overridden < 0:
            raise ValueError(f"n_edges_overridden must be >= 0, got {self.n_edges_overridden}")
        for e, ln in self.edge_lanes.items():
            _require_pos(f"edge_lanes[{e}]", ln)
        for e, ln in self.monitor_edge_lanes.items():
            _require_pos(f"monitor_edge_lanes[{e}]", ln)

    def lanes_for_edge(self, graph: DynamicGraph, e: int) -> float:
        ov = self.edge_lanes.get(e)
        if ov is not None:
            return float(ov)
        cls = graph.edge_classes[e] if graph.edge_classes else None
        return float(ROAD_CLASS_LANES.get(cls, 1.0))

    def monitor_lanes_for_edge(self, graph: DynamicGraph, e: int) -> float:
        mv = self.monitor_edge_lanes.get(e)
        if mv is not None:
            return float(mv)
        return self.lanes_for_edge(graph, e)

    def capacity_vps_for_edge(self, graph: DynamicGraph, e: int) -> float:
        cls = graph.edge_classes[e] if graph.edge_classes else None
        sat = ROAD_CLASS_SAT_FLOW_VPS_PER_LANE.get(cls, 0.24)
        return float(self.lanes_for_edge(graph, e) * sat)


@dataclass(frozen=True, slots=True)
class CorridorRampProfile:
    """Pre-fire day-of-week-matched mainline inflow, mid-corridor on-ramps, and off-ramp exit fractions."""

    upstream_inflow_vph: Mapping[int, tuple[float, ...]]
    mainline_corridor_paths: Mapping[int, tuple[int, ...]]
    mid_onramp_inflow_vph: Mapping[int, tuple[float, ...]] = field(default_factory=dict)
    mid_offramp_exit_frac: Mapping[int, tuple[float, ...]] = field(default_factory=dict)
    routine_days_used: tuple[str, ...] = ()
    zero_eval_day_leakage: bool = True

    def combined_background_inflow_vph(self) -> dict[int, list[float]]:
        out: dict[int, list[float]] = {int(e): list(v) for e, v in self.upstream_inflow_vph.items()}
        for e, v in self.mid_onramp_inflow_vph.items():
            ei = int(e)
            if ei in out:
                out[ei] = [a + b for a, b in zip(out[ei], v)]
            else:
                out[ei] = list(v)
        return out

    def combined_corridor_paths(self) -> dict[int, list[int]]:
        out: dict[int, list[int]] = {int(e): list(p) for e, p in self.mainline_corridor_paths.items()}
        for e_mid in self.mid_onramp_inflow_vph:
            ei = int(e_mid)
            if ei in out:
                continue
            for p_edges in self.mainline_corridor_paths.values():
                try:
                    pos = p_edges.index(ei)
                    out[ei] = list(p_edges[pos:])
                    break
                except ValueError:
                    continue
        return out


@dataclass(frozen=True, slots=True)
class AsymmetricMergeConfig:
    """Daganzo asymmetric merge priority and optional ramp-metering/merge-spillback parameters."""

    mainline_priority_mult: float = 1.50
    arterial_priority_mult: float = 1.00
    ramp_priority_mult: float = 0.65
    merge_turbulence_cap_frac: float = 1.00

    def __post_init__(self) -> None:
        _require_pos("mainline_priority_mult", self.mainline_priority_mult)
        _require_pos("arterial_priority_mult", self.arterial_priority_mult)
        _require_pos("ramp_priority_mult", self.ramp_priority_mult)
        turb = _require_finite("merge_turbulence_cap_frac", self.merge_turbulence_cap_frac)
        if not (0.50 <= turb <= 1.00):
            raise ValueError(f"merge_turbulence_cap_frac must be in [0.50, 1.00], got {self.merge_turbulence_cap_frac}")

    def cell_priority_multiplier(self, road_class: str | None) -> float:
        if road_class in ("motorway", "trunk"):
            return self.mainline_priority_mult
        if road_class in ("primary", "secondary"):
            return self.arterial_priority_mult
        return self.ramp_priority_mult


@dataclass(frozen=True, slots=True)
class ContraflowTransitionSpec:
    """Two-phase DOT/Police contraflow setup-delay transition dynamics.

    - Phase 0 (`t < t_activate`): `1.0` (normal lanes).
    - Phase 1 (`t_activate <= t < t_activate + clearing_delay_s`):
        clearing interval where opposing inbound traffic flushes out while existing outbound
        civilian lanes continue at full `1.00x` by default (`clearing_staging_drag=1.0`).
        Any `< 1.0` experimental drag is strictly opt-in and safety-margin gated in CTM.
    - Phase 2 (`t_activate + clearing_delay_s <= t < t_activate + clearing_delay_s + ramp_duration_s`):
        linear mobilization ramp from `clearing_staging_drag` up to `1.0 + capacity_gain_frac`.
    - Phase 3 (`t >= t_activate + clearing_delay_s + ramp_duration_s`):
        full reversed-lane steady state `1.0 + capacity_gain_frac`.
    - On release (`t >= t_release`):
        linear ramp-down over `release_ramp_s` back to `1.0`.
    """

    clearing_delay_s: float = 600.0
    ramp_duration_s: float = 600.0
    capacity_gain_frac: float = 0.65
    clearing_staging_drag: float = 1.0
    release_ramp_s: float = 300.0
    # Optional explicit scheduled contraflow edge activations: edge_id -> (t_activate_s, t_release_s or None)
    scheduled_edge_activations: Mapping[int, tuple[float, float | None]] = field(default_factory=dict)

    def __post_init__(self) -> None:
        _require_nonneg("clearing_delay_s", self.clearing_delay_s)
        _require_nonneg("ramp_duration_s", self.ramp_duration_s)
        _require_nonneg("release_ramp_s", self.release_ramp_s)
        gain = _require_finite("capacity_gain_frac", self.capacity_gain_frac)
        if gain < 0.0 or gain > 1.5:
            raise ValueError(f"capacity_gain_frac must be in [0.0, 1.5], got {self.capacity_gain_frac}")
        drag = _require_finite("clearing_staging_drag", self.clearing_staging_drag)
        if not (0.5 <= drag <= 1.0):
            raise ValueError(f"clearing_staging_drag must be in [0.5, 1.0], got {self.clearing_staging_drag}")
        for e_id, (ta_s, tr_s) in self.scheduled_edge_activations.items():
            ta = _require_nonneg(f"scheduled_edge_activations[{e_id}][0]", ta_s)
            if tr_s is not None:
                tr = _require_nonneg(f"scheduled_edge_activations[{e_id}][1]", tr_s)
                if tr < ta:
                    raise ValueError(f"scheduled_edge_activations[{e_id}] release {tr} < activate {ta}")

    def capacity_multiplier(
        self,
        t_s: float,
        t_activate_s: float | None,
        t_release_s: float | None = None,
    ) -> float:
        if t_activate_s is None or t_s < t_activate_s:
            return 1.0
        peak_mult = 1.0 + self.capacity_gain_frac

        def _active_mult(ts: float) -> float:
            dt_on = ts - t_activate_s
            if dt_on < 0.0:
                return 1.0
            if dt_on < self.clearing_delay_s:
                return self.clearing_staging_drag
            dt_ramp = dt_on - self.clearing_delay_s
            if self.ramp_duration_s <= 1.0e-9 or dt_ramp >= self.ramp_duration_s:
                return peak_mult
            frac = dt_ramp / self.ramp_duration_s
            return self.clearing_staging_drag + frac * (peak_mult - self.clearing_staging_drag)

        if t_release_s is not None and t_s >= t_release_s:
            mult_at_rel = _active_mult(t_release_s)
            dt_rel = t_s - t_release_s
            if self.release_ramp_s <= 1.0e-9 or dt_rel >= self.release_ramp_s:
                return 1.0
            frac_rel = dt_rel / self.release_ramp_s
            return mult_at_rel + frac_rel * (1.0 - mult_at_rel)

        return _active_mult(t_s)


@dataclass(frozen=True, slots=True)
class TransitBusSpec:
    """High-capacity transit bus species sharing CTM PCE capacity with first-claim hub loading."""

    hub_demand_buses: Mapping[int, float]
    pce: float = 2.5
    pax_per_bus: float = 40.0
    departure_start_s: float = 0.0
    mobilization_horizon_s: float = 3600.0

    def __post_init__(self) -> None:
        _require_pos("pce", self.pce)
        _require_pos("pax_per_bus", self.pax_per_bus)
        _require_nonneg("departure_start_s", self.departure_start_s)
        _require_pos("mobilization_horizon_s", self.mobilization_horizon_s)
        for h_node, demand in self.hub_demand_buses.items():
            _require_nonneg(f"hub_demand_buses[{h_node}]", demand)


@dataclass(frozen=True, slots=True)
class RailShuttleHubSpec:
    """Intermodal rail/BRT shuttle transfer hub capacity model."""

    hub_nodes: tuple[int, ...]
    transfer_cap_pax_per_h: float = 2400.0
    headway_s: int = 600

    def __post_init__(self) -> None:
        _require_pos("transfer_cap_pax_per_h", self.transfer_cap_pax_per_h)
        _require_pos("headway_s", float(self.headway_s))


@dataclass(frozen=True, slots=True)
class EmergencyApparatusSpec:
    """Firefighter apparatus counter-flow/shoulder travel & opposing-lane capacity drag model."""

    # Directed outbound edges where fire apparatus travel counter-flow against civilians:
    # edge_id -> (t_start_s, t_end_s)
    counterflow_active_windows: Mapping[int, tuple[float, float]] = field(default_factory=dict)
    shoulder_speed_factor: float = 0.85
    counterflow_speed_factor: float = 0.80
    opposing_drag_narrow: float = 0.25          # lanes <= 2.0 (mountain/canyon 2-lane)
    opposing_drag_arterial: float = 0.12        # 2.0 < lanes <= 3.5
    opposing_drag_divided_freeway: float = 0.03 # lanes > 3.5 (divided multi-lane interstate)
    block_threshold_eng: float = 0.50

    def __post_init__(self) -> None:
        ssf = _require_pos("shoulder_speed_factor", self.shoulder_speed_factor)
        if ssf > 1.0:
            raise ValueError(f"shoulder_speed_factor must be in (0, 1], got {self.shoulder_speed_factor}")
        csf = _require_pos("counterflow_speed_factor", self.counterflow_speed_factor)
        if csf > 1.0:
            raise ValueError(f"counterflow_speed_factor must be in (0, 1], got {self.counterflow_speed_factor}")
        for name, val in (
            ("opposing_drag_narrow", self.opposing_drag_narrow),
            ("opposing_drag_arterial", self.opposing_drag_arterial),
            ("opposing_drag_divided_freeway", self.opposing_drag_divided_freeway),
        ):
            v = _require_nonneg(name, val)
            if v >= 1.0:
                raise ValueError(f"{name} must be in [0, 1), got {val}")
        bt = _require_nonneg("block_threshold_eng", self.block_threshold_eng)
        if bt > 1.0:
            raise ValueError(f"block_threshold_eng must be in [0, 1], got {self.block_threshold_eng}")
        for e_id, (tw0, tw1) in self.counterflow_active_windows.items():
            t0 = _require_finite(f"counterflow_active_windows[{e_id}][0]", tw0)
            t1 = _require_finite(f"counterflow_active_windows[{e_id}][1]", tw1)
            if t1 < t0:
                raise ValueError(f"counterflow_active_windows[{e_id}] end {t1} < start {t0}")

    def opposing_capacity_factor(self, lanes: float) -> float:
        if lanes <= 2.0 + 1.0e-6:
            return max(0.50, 1.0 - self.opposing_drag_narrow)
        if lanes <= 3.5 + 1.0e-6:
            return max(0.65, 1.0 - self.opposing_drag_arterial)
        return max(0.85, 1.0 - self.opposing_drag_divided_freeway)


@dataclass(frozen=True, slots=True)
class MultiModalFleetSpec:
    transit_bus: TransitBusSpec | None = None
    rail_shuttle: RailShuttleHubSpec | None = None
    emergency_apparatus: EmergencyApparatusSpec | None = None


@dataclass
class MultiModalTelemetry:
    """Conserved multi-modal telemetry emitted when `MultiModalFleetSpec` is active."""

    bus_injected: float = 0.0
    bus_arrived: float = 0.0
    bus_remaining: float = 0.0
    bus_pax_arrived: float = 0.0
    bus_mass_conservation_rel_err: float = 0.0
    rail_pax_arrived_at_hubs: float = 0.0
    rail_pax_boarded: float = 0.0
    rail_pax_waiting: float = 0.0
    rail_mass_conservation_rel_err: float = 0.0
    apparatus_counterflow_drag_cell_steps: int = 0
    d_td_apparatus: TimeDependentTravelTimes | None = None
    fifo_violations_apparatus: int = 0
    contraflow_ramp_active_cell_steps: int = 0
    contraflow_peak_mult_observed: float = 1.0


@dataclass(frozen=True, slots=True)
class FundamentalDiagramConfig:
    """Opt-in HCM 6th Ed. Ch. 12 sub-critical speed-flow bend & optional multi-lane HOV cap.

    Preserves exact CTM cell flux conservation (`S`, `R` unchanged) while replacing the flat
    triangular sub-critical speed plateau with a smooth, strictly monotonic HCM quadratic bend
    above `bp_rho_frac * rho_c`.

    Note: `enable_multilane_hov_cap` defaults to `False` and is disabled in default `full_realism`.
    `hov_min_lanes` and `multilane_hov_max_mult` are UNSOURCED research-sensitivity constants.
    """

    bp_rho_frac: float = 0.55
    crit_slowdown_mult: float = 1.25
    enable_multilane_hov_cap: bool = False  # Disabled by default; HOV cap constants are UNSOURCED
    hov_min_lanes: float = 5.0              # UNSOURCED opt-in sensitivity parameter
    multilane_hov_max_mult: float = 3.2     # UNSOURCED opt-in sensitivity parameter

    def __post_init__(self) -> None:
        bp = _require_finite("bp_rho_frac", self.bp_rho_frac)
        if not (0.1 <= bp < 1.0):
            raise ValueError(f"bp_rho_frac must be in [0.1, 1.0), got {self.bp_rho_frac}")
        crit = _require_finite("crit_slowdown_mult", self.crit_slowdown_mult)
        if not (1.0 <= crit <= 2.5):
            raise ValueError(f"crit_slowdown_mult must be in [1.0, 2.5], got {self.crit_slowdown_mult}")
        _require_pos("hov_min_lanes", self.hov_min_lanes)
        hov_max = _require_finite("multilane_hov_max_mult", self.multilane_hov_max_mult)
        if hov_max < 1.5:
            raise ValueError(f"multilane_hov_max_mult must be >= 1.5, got {self.multilane_hov_max_mult}")
        if self.enable_multilane_hov_cap and crit > hov_max:
            raise ValueError(
                f"crit_slowdown_mult ({crit}) must be <= multilane_hov_max_mult ({hov_max}) "
                "when enable_multilane_hov_cap=True to preserve speed monotonicity"
            )


@dataclass(frozen=True, slots=True)
class TrafficRealismConfig:
    """Single opt-in container passed to `build_shared_dynamic_ctm_network` & `run_strategy_simulation`."""

    edge_lanes: EdgeLaneOverrideMap | None = None
    ramp_profile: CorridorRampProfile | None = None
    asymmetric_merge: AsymmetricMergeConfig | None = None
    contraflow_transition: ContraflowTransitionSpec | None = None
    multimodal: MultiModalFleetSpec | None = None
    fundamental_diagram: FundamentalDiagramConfig | None = None


# ---------------------------------------------------------------------------
# 2. Real OSM + Pre-Fire PeMS Per-Edge Lane Map Builder (Zero Eval Leakage)
# ---------------------------------------------------------------------------

def _clamp_class_lanes(cls: str | None, val: float) -> float:
    lo, hi = CLASS_LANE_BOUNDS.get(cls, (1.0, 2.0))
    return float(min(hi, max(lo, val)))


def build_edge_lanes_override(
    graph_json: Mapping[str, Any],
    detectors_snapped: Mapping[str, Any],
    routine_bg_json: Mapping[str, Any],
    *,
    include_non_motorway_osm: bool = True,
    mainline_lane_source: str = "osm_smoothed_with_pems_floor",
    hov_bonus_lanes: float = 0.0,
    heal_motorway_artifacts: bool = False,
    min_motorway_link_lanes: float = 1.0,
) -> EdgeLaneOverrideMap:
    """Build a strictly zero-leakage per-edge directional lane-count map from:
      - real OSM `lanes` tags already archived in `data_exp14/<fire_id>/graph.json`
      - official pre-fire PeMS `ca_meta.csv` station lane metadata (`ca_meta_lanes` / `pems_active_lanes`)
        propagated cleanly along continuous directed mainline freeway corridors so 1-lane OSM
        ramp-gore/collector split artifacts never create artificial bottlenecks on 5-7 lane freeways.

    When `heal_motorway_artifacts=True`:
      - Heals 1-lane OSM HOV-bypass/gore slivers on named `raw_highway == "motorway"` carriageways
        (e.g., a 1-lane sliver on 6-lane Santa Ana Freeway I-5 downstream of the last PeMS station)
        to the corridor's median mainline OSM lane count for that freeway `ref`/`name` (or `>= 2`
        lane mainline neighbors).
      - Applies `min_motorway_link_lanes` floor to `raw_highway == "motorway_link"` ramps so
        cropped bounding-box shelter ramps do not create artificial 1-lane boundary gridlock.
    """
    edges_raw = graph_json["edges"]
    edge_lanes_map: dict[int, float] = {}

    # Optional freeway mainline median lookup by ref/name (using >=2 lane true motorway edges)
    mw_median_by_key: dict[str, float] = {}
    if heal_motorway_artifacts:
        by_key: dict[str, list[float]] = defaultdict(list)
        for ed in edges_raw:
            if ed.get("raw_highway") == "motorway" and ed.get("lanes") is not None:
                v = float(ed["lanes"])
                if math.isfinite(v) and v >= 2.0:
                    key = str(ed.get("ref") or ed.get("name") or "").strip()
                    if key:
                        by_key[key].append(v)
        for k, vals in by_key.items():
            mw_median_by_key[k] = float(np.median(vals))

    # Step 1: Real OSM directional lane tags
    for idx, ed in enumerate(edges_raw):
        cls = str(ed.get("highway") or "unclassified")
        raw_hw = str(ed.get("raw_highway") or cls)
        osm_ln = ed.get("lanes")
        if osm_ln is None:
            continue
        if (not include_non_motorway_osm) and cls != "motorway":
            continue
        val = float(osm_ln)
        if not math.isfinite(val) or val <= 0.0:
            continue
        if heal_motorway_artifacts:
            if raw_hw == "motorway" and val < 2.0:
                key = str(ed.get("ref") or ed.get("name") or "").strip()
                # Also strip " HOV" suffix to match parent freeway mainline capacity when parallel
                base_key = key[:-4].strip() if key.endswith(" HOV") else key
                healed = mw_median_by_key.get(key) or mw_median_by_key.get(base_key) or ROAD_CLASS_LANES["motorway"]
                val = max(val, float(healed))
            elif raw_hw == "motorway_link":
                val = max(val, float(min_motorway_link_lanes))
        edge_lanes_map[idx] = _clamp_class_lanes(cls, val)

    # Step 2: Clean mainline freeway propagation between consecutive PeMS stations (strictly pre-fire metadata)
    matched = detectors_snapped["matched"]
    mon_lanes: dict[int, float] = {}
    for dr in ("N", "S"):
        d_rec = routine_bg_json["directions"][dr]
        path_edges: list[int] = [int(e) for e in d_rec["mainline_corridor_edge_indices"]]
        if not path_edges:
            continue
        edge_pos = {e: i for i, e in enumerate(path_edges)}
        sts = sorted([m for m in matched if m["direction"] == dr], key=lambda m: float(m["lat"]))
        if dr == "S":
            sts = list(reversed(sts))

        anchors: list[tuple[int, float, float]] = []  # (pos, meta_lanes, osm_lanes)
        for m in sts:
            ei = int(m["edge_idx"])
            meta_ln = float(m.get("ca_meta_lanes") or m.get("pems_active_lanes") or ROAD_CLASS_LANES["motorway"])
            osm_ln = float(m.get("osm_lanes") or meta_ln)
            mon_lanes[ei] = meta_ln
            if ei in edge_pos:
                anchors.append((edge_pos[ei], meta_ln, osm_ln))
        anchors.sort(key=lambda x: x[0])
        if not anchors:
            continue

        # Assign every mainline segment between anchor i and i+1 cleanly
        n_path = len(path_edges)
        for seg_idx in range(len(anchors)):
            p0, m0, o0 = anchors[seg_idx]
            if seg_idx + 1 < len(anchors):
                p1, m1, o1 = anchors[seg_idx + 1]
            else:
                p1, m1, o1 = n_path - 1, m0, o0
            i_start = 0 if seg_idx == 0 else p0
            i_end = n_path if seg_idx == len(anchors) - 1 else (p1 + 1)

            seg_edges = path_edges[i_start:i_end]
            seg_osm = [
                float(edges_raw[e]["lanes"])
                for e in seg_edges
                if edges_raw[e].get("lanes") is not None and float(edges_raw[e]["lanes"]) >= max(2.0, min(m0, m1))
            ]
            med_osm = float(np.median(seg_osm)) if seg_osm else max(m0, o0)
            pems_seg = max(m0, m1) if seg_idx + 1 < len(anchors) else m0

            for e in seg_edges:
                raw_osm_e = edges_raw[e].get("lanes")
                raw_osm_f = float(raw_osm_e) if raw_osm_e is not None else med_osm
                if mainline_lane_source == "pems_meta_only":
                    ln_val = m0 if e == path_edges[p0] else pems_seg
                elif mainline_lane_source == "pems_plus_hov":
                    seg_base = max(m0, m1) if seg_idx + 1 < len(anchors) else m0
                    hov_avail = max(0.0, med_osm - seg_base)
                    ln_val = seg_base + min(max(0.0, hov_bonus_lanes), hov_avail)
                elif mainline_lane_source == "osm_bounded_by_pems_through":
                    # Keep local OSM if within [pems_floor, pems_seg + hov_bonus_lanes];
                    # heals both 1-lane OSM dips AND 7-8 lane interchange exit-only gore spikes.
                    pems_floor = min(m0, m1)
                    pems_ceil = pems_seg + max(0.0, hov_bonus_lanes)
                    ln_val = raw_osm_f if raw_osm_f >= pems_floor else max(pems_floor, med_osm)
                    ln_val = min(ln_val, pems_ceil)
                else:
                    # "osm_smoothed_with_pems_floor": keep local OSM if >= pems_floor, else heal dip to med_osm
                    pems_floor = min(m0, m1)
                    ln_val = raw_osm_f if raw_osm_f >= pems_floor else max(pems_floor, med_osm)
                edge_lanes_map[e] = _clamp_class_lanes("motorway", ln_val)

        # Ensure detector edges reflect modeled mainline lanes (GP + HOV) for consistent CTM flow_vph_lane reporting
        for m in sts:
            ei = int(m["edge_idx"])
            mon_lanes[ei] = float(edge_lanes_map.get(ei, m.get("ca_meta_lanes") or 3.0))

    return EdgeLaneOverrideMap(
        edge_lanes=edge_lanes_map,
        monitor_edge_lanes=mon_lanes,
        source_mode=f"{mainline_lane_source}|non_mw={include_non_motorway_osm}|hov={hov_bonus_lanes}",
        n_edges_overridden=len(edge_lanes_map),
        zero_eval_day_leakage=True,
    )


# ---------------------------------------------------------------------------
# 3. Pre-Fire Day-of-Week-Matched Mid-Corridor Ramp Flux Extractor
# ---------------------------------------------------------------------------

def _excel_serial_to_dt(serial: float) -> datetime.datetime:
    base = datetime.datetime(1899, 12, 30) + datetime.timedelta(days=float(serial))
    # Round to nearest minute to avoid floating-point HH:MM:59.999999 truncation artifacts
    sec = round(base.second + base.microsecond / 1e6)
    base = base.replace(second=0, microsecond=0) + datetime.timedelta(seconds=sec)
    if base.second >= 30:
        return base.replace(second=0) + datetime.timedelta(minutes=1)
    return base.replace(second=0)


def extract_or_load_prefire_station_routine_profiles(
    fire_id: str,
    *,
    force_rebuild: bool = False,
) -> dict[str, Any]:
    """Extract strictly pre-fire day-of-week-matched 5-minute routine total & per-lane flows
    for ALL matched PeMS stations on `fire_id` directly from raw Zenodo Excel workbooks.

    Caches deterministically under `data_sw2_traffic_biome/<fire_id>_prefire_station_routines.json`.
    Asserts strictly zero evaluation-day leakage (`day < eval_date_local` and exact weekday match).
    """
    cache_p = DATA_SW2 / f"{fire_id}_prefire_station_routines.json"
    if (not force_rebuild) and cache_p.exists() and cache_p.stat().st_size > 200:
        return json.loads(cache_p.read_text(encoding="utf-8"))

    from scripts.fetch_exp14_empirical_data import FIRE_SPECS

    spec = FIRE_SPECS[fire_id]
    ev_date_str = spec["eval_date_local"]
    ev_date = datetime.date.fromisoformat(ev_date_str)
    ev_dow = ev_date.weekday()
    sim_start_utc = datetime.datetime.fromisoformat(spec["sim_start_utc"].replace("Z", "+00:00"))
    sim_start_loc = (sim_start_utc + datetime.timedelta(hours=float(spec["tz_offset_h"]))).replace(tzinfo=None)
    n_bins = int(spec["horizon_s"] // 300)
    target_tods = [(sim_start_loc + datetime.timedelta(minutes=5 * k)).strftime("%H:%M") for k in range(n_bins)]
    tods_set = set(target_tods)

    pems_parsed = json.loads((ROOT / f"data_exp14/{fire_id}/pems_parsed.json").read_text(encoding="utf-8"))
    det_snap = json.loads((ROOT / f"data_exp14/{fire_id}/detectors_snapped.json").read_text(encoding="utf-8"))
    matched = det_snap["matched"]
    xlsx_path = ROOT / spec["pems_xlsx"]

    dow_rout: dict[str, dict[str, list[tuple[float, float]]]] = defaultdict(lambda: defaultdict(list))
    routine_days_used: set[str] = set()
    with zipfile.ZipFile(xlsx_path) as z:
        sst: list[str] = []
        if "xl/sharedStrings.xml" in z.namelist():
            sr = ET.fromstring(z.read("xl/sharedStrings.xml"))
            for si in sr.findall("{http://schemas.openxmlformats.org/spreadsheetml/2006/main}si"):
                sst.append("".join(t.text or "" for t in si.iter("{http://schemas.openxmlformats.org/spreadsheetml/2006/main}t")))
        hdr: list[str] | None = None
        i_tf = i_ts = -1
        lane_cols: list[int] = []
        with z.open("xl/worksheets/sheet1.xml") as f:
            for _, el in ET.iterparse(f, events=("end",)):
                if el.tag.endswith("}row"):
                    rmap: dict[int, str] = {}
                    mc = 0
                    for c in el:
                        ref = c.attrib.get("r", "")
                        ci = 0
                        for ch in ref:
                            if ch.isalpha():
                                ci = ci * 26 + (ord(ch) - 64)
                            else:
                                break
                        ci -= 1
                        if ci > mc:
                            mc = ci
                        t = c.attrib.get("t", "")
                        v = c.find("{http://schemas.openxmlformats.org/spreadsheetml/2006/main}v")
                        rmap[ci] = "" if (v is None or v.text is None) else (sst[int(v.text)] if t == "s" else v.text)
                    vals = [rmap.get(i, "") for i in range(mc + 1)]
                    if hdr is None:
                        hdr = vals
                        i_tf = hdr.index("T Flow (veh/h/lane)")
                        i_ts = hdr.index("T Speed (km/h)")
                        lane_cols = [i for i, h in enumerate(hdr) if re.match(r"^L\d+\s+Speed \(km/h\)$", h)]
                    elif len(vals) > i_ts and vals[0]:
                        if "evac" not in vals[2].lower() and vals[i_tf] != "" and vals[i_ts] != "":
                            dt = _excel_serial_to_dt(float(vals[0]))
                            day_s = dt.strftime("%Y-%m-%d")
                            if day_s < ev_date_str and dt.weekday() == ev_dow:
                                tod = dt.strftime("%H:%M")
                                if tod in tods_set:
                                    routine_days_used.add(day_s)
                                    n_act = max(1, sum(1 for li in lane_cols if li < len(vals) and vals[li] != ""))
                                    q_ln = float(vals[i_tf])
                                    dow_rout[vals[1]][tod].append((q_ln, q_ln * n_act))
                    el.clear()

    all_evac_days = set(pems_parsed["all_evac_days"])
    if not routine_days_used:
        raise RuntimeError(f"No pre-fire DOW routine days found for {fire_id}")
    if not routine_days_used.isdisjoint(all_evac_days):
        raise RuntimeError(f"Leakage detected: routine_days intersect all_evac_days for {fire_id}")
    if not all(d < ev_date_str for d in routine_days_used):
        raise RuntimeError(f"Leakage detected: routine_days >= eval_date for {fire_id}")

    stations_out: dict[str, Any] = {}
    for m in matched:
        det = m["detector"]
        q_tot_5m: list[float] = []
        q_ln_5m: list[float] = []
        last_t, last_l = 0.0, 0.0
        for tod in target_tods:
            pts = dow_rout[det].get(tod, [])
            if pts:
                ql = float(np.median([x[0] for x in pts]))
                qt = float(np.median([x[1] for x in pts]))
                last_l, last_t = ql, qt
            else:
                ql, qt = last_l, last_t
            q_ln_5m.append(round(ql, 2))
            q_tot_5m.append(round(qt, 2))
        stations_out[det] = {
            "detector": det,
            "direction": m["direction"],
            "edge_idx": int(m["edge_idx"]),
            "ca_meta_lanes": int(m["ca_meta_lanes"]),
            "pems_active_lanes": int(m["pems_active_lanes"]),
            "routine_flow_vph_lane_5min": q_ln_5m,
            "routine_flow_vph_total_5min": q_tot_5m,
        }

    payload = {
        "schema_version": "sw2.prefire_station_routines.v1",
        "fire_id": fire_id,
        "eval_date_local": ev_date_str,
        "eval_day_of_week": ev_date.strftime("%A"),
        "source_xlsx": spec["pems_xlsx"],
        "routine_days_used": sorted(routine_days_used),
        "zero_eval_day_leakage_verified": True,
        "tods_local": target_tods,
        "stations": stations_out,
    }
    DATA_SW2.mkdir(parents=True, exist_ok=True)
    tmp = cache_p.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    tmp.replace(cache_p)
    return payload


def build_prefire_corridor_ramp_profile(
    fire_id: str,
    detectors_snapped: Mapping[str, Any],
    routine_bg_json: Mapping[str, Any],
    *,
    enable_mid_ramps: bool = True,
    smooth_bins: int = 3,
    max_offramp_frac: float = 0.65,
    onramp_gain_scale: float = 1.0,
) -> CorridorRampProfile:
    """Build strictly pre-fire day-of-week-matched upstream boundary + mid-corridor on-ramp inflows
    and off-ramp exit fractions along directed N/S freeway corridors.

    For consecutive stations `s_i -> s_{i+1}` along a directed freeway mainline:
      - `delta(t) = Q_rout(s_{i+1}, t) - Q_rout(s_i, t)` (computed strictly from pre-fire DOW days!)
      - If `delta(t) > 0`: injects `onramp_gain_scale * delta(t)` on a midpoint edge strictly
        between `s_i` and `s_{i+1}` (strictly mass-conserved in `bg_buf`).
      - If `delta(t) < 0`: applies an off-ramp exit fraction `min(max_offramp_frac, -delta(t) / Q_rout(s_i, t))`
        on a midpoint edge strictly between `s_i` and `s_{i+1}` (strictly mass-conserved into `cum_bg_arrived`).
    """
    prof = extract_or_load_prefire_station_routine_profiles(fire_id)
    matched = detectors_snapped["matched"]
    st_map = prof["stations"]

    def _smooth(arr: Sequence[float]) -> np.ndarray:
        a = np.asarray(arr, dtype=float)
        if smooth_bins <= 1 or len(a) < smooth_bins:
            return a
        k = np.ones(smooth_bins, dtype=float) / float(smooth_bins)
        pad = smooth_bins // 2
        ap = np.pad(a, (pad, smooth_bins - 1 - pad), mode="edge")
        return np.convolve(ap, k, mode="valid")

    upstream_inflow: dict[int, tuple[float, ...]] = {}
    corridor_paths: dict[int, tuple[int, ...]] = {}
    mid_onramp: dict[int, tuple[float, ...]] = {}
    mid_offramp: dict[int, tuple[float, ...]] = {}

    for dr in ("N", "S"):
        d_rec = routine_bg_json["directions"][dr]
        path_edges = [int(e) for e in d_rec["mainline_corridor_edge_indices"]]
        e_up = int(d_rec["upstream_boundary_edge_idx"])
        up_det = d_rec["upstream_boundary_detector"]
        q_up = _smooth(st_map[up_det]["routine_flow_vph_total_5min"])
        upstream_inflow[e_up] = tuple(round(max(0.0, float(x)), 2) for x in q_up)
        corridor_paths[e_up] = tuple(path_edges)

        if not enable_mid_ramps:
            continue

        edge_pos = {e: i for i, e in enumerate(path_edges)}
        sts = sorted([m for m in matched if m["direction"] == dr], key=lambda m: float(m["lat"]))
        if dr == "S":
            sts = list(reversed(sts))

        for i in range(len(sts) - 1):
            d_a = sts[i]["detector"]
            d_b = sts[i + 1]["detector"]
            e_a = int(sts[i]["edge_idx"])
            e_b = int(sts[i + 1]["edge_idx"])
            if e_a not in edge_pos or e_b not in edge_pos:
                continue
            pa = edge_pos[e_a]
            pb = edge_pos[e_b]
            if pb <= pa + 1:
                continue
            # Place mid-corridor ramp strictly between detector a and detector b
            mid_pos = pa + max(1, (pb - pa) // 2)
            e_mid = path_edges[mid_pos]

            qa = _smooth(st_map[d_a]["routine_flow_vph_total_5min"])
            qb = _smooth(st_map[d_b]["routine_flow_vph_total_5min"])
            n_b = min(len(qa), len(qb))
            on_v = np.maximum(0.0, (qb[:n_b] - qa[:n_b]) * float(onramp_gain_scale))
            off_f = np.where(
                qa[:n_b] > 50.0,
                np.clip((qa[:n_b] - qb[:n_b]) / np.maximum(qa[:n_b], 50.0), 0.0, float(max_offramp_frac)),
                0.0,
            )
            if float(np.max(on_v)) > 25.0:
                if e_mid in mid_onramp:
                    prev = mid_onramp[e_mid]
                    mid_onramp[e_mid] = tuple(round(prev[k] + float(on_v[k]), 2) for k in range(n_b))
                else:
                    mid_onramp[e_mid] = tuple(round(float(x), 2) for x in on_v)
            if float(np.max(off_f)) > 0.02:
                # Choose edge right after detector a (pa + 1) if e_mid already carries on-ramp
                e_off = path_edges[pa + 1] if (e_mid in mid_onramp and pa + 1 < mid_pos) else e_mid
                if e_off in mid_offramp:
                    prev_f = mid_offramp[e_off]
                    mid_offramp[e_off] = tuple(
                        round(min(float(max_offramp_frac), 1.0 - (1.0 - prev_f[k]) * (1.0 - float(off_f[k]))), 4)
                        for k in range(n_b)
                    )
                else:
                    mid_offramp[e_off] = tuple(round(float(x), 4) for x in off_f)

    return CorridorRampProfile(
        upstream_inflow_vph=upstream_inflow,
        mainline_corridor_paths=corridor_paths,
        mid_onramp_inflow_vph=mid_onramp,
        mid_offramp_exit_frac=mid_offramp,
        routine_days_used=tuple(prof["routine_days_used"]),
        zero_eval_day_leakage=True,
    )


# ---------------------------------------------------------------------------
# 4. Emergency Fire Apparatus FIFO Travel-Time Builder & Rail-Shuttle Ledger
# ---------------------------------------------------------------------------

def build_apparatus_fifo_travel_times(
    graph: DynamicGraph,
    hazard_stream: Mapping[float, Mapping[int, EdgeHazardState]],
    apparatus_spec: EmergencyApparatusSpec,
    *,
    knot_step_s: int = 300,
    candidate_edges: Sequence[int] | None = None,
) -> tuple[TimeDependentTravelTimes, int]:
    """Compute strictly FIFO `TimeDependentTravelTimes` for `EMERGENCY_FIRE_APPARATUS`.

    Decoupled cleanly from civilian jam crawl via shoulder/counter-flow speeds moderated ONLY by
    smoke/thermal `speed_factor_eng`, falling back to blocked crawl ONLY under total physical
    blockage (`hard_fire_overlap` or `p_passable_eng < block_threshold_eng`).
    """
    H = graph.H
    n_knots = (H + knot_step_s - 1) // knot_step_s + 1
    stream_ts = sorted(float(t) for t in hazard_stream.keys())
    if not stream_ts:
        return TimeDependentTravelTimes(D_base=list(graph.D), H=H, step_s=knot_step_s, profiles={}), 0

    def _hz_at(t_s: float) -> Mapping[int, EdgeHazardState]:
        best_t = stream_ts[0]
        for ts in stream_ts:
            if ts <= t_s + 1.0e-6:
                best_t = ts
            else:
                break
        return hazard_stream[best_t]

    edges_to_eval = (
        sorted(set(int(e) for e in candidate_edges if 0 <= int(e) < graph.n_edges))
        if candidate_edges is not None
        else sorted({int(e) for mp in hazard_stream.values() for e in mp.keys() if 0 <= int(e) < graph.n_edges})
    )
    cf_wins = apparatus_spec.counterflow_active_windows
    profiles: dict[int, list[int]] = {}
    D_base = graph.D
    for e in edges_to_eval:
        d0 = max(1, int(D_base[e]))
        vals = [d0] * n_knots
        changed = False
        cf_win = cf_wins.get(e)
        for k in range(n_knots):
            t_k = float(k * knot_step_s)
            hz = _hz_at(t_k)
            st = hz.get(e)
            if st is not None and (st.hard_fire_overlap or st.p_passable_eng < apparatus_spec.block_threshold_eng):
                mult = MAX_CTM_SLOWDOWN_MULT * 1.5
            else:
                eng_spd = st.effective_speed_factor("ENG") if st is not None else 1.0
                if cf_win is not None and cf_win[0] <= t_k <= cf_win[1]:
                    base_spd = apparatus_spec.counterflow_speed_factor
                else:
                    base_spd = apparatus_spec.shoulder_speed_factor
                eff_spd = max(0.25, min(1.0, eng_spd * base_spd))
                mult = 1.0 / eff_spd
            ve = max(d0, int(round(d0 * mult)))
            vals[k] = ve
            if ve != d0:
                changed = True
        if changed:
            profiles[e] = enforce_fifo_knots(vals, knot_step_s, min_val=d0)

    d_td = TimeDependentTravelTimes(D_base=list(D_base), H=H, step_s=knot_step_s, profiles=profiles)
    fifo_viol = 0
    for e, prof in d_td.profiles.items():
        for m in range(len(prof) - 1):
            if prof[m + 1] < prof[m] - knot_step_s:
                fifo_viol += 1
                break
    return d_td, fifo_viol


def simulate_rail_shuttle_transfer_step(
    waiting_pax: float,
    arriving_pax: float,
    t_cur_s: int,
    dt_s: int,
    spec: RailShuttleHubSpec,
) -> tuple[float, float]:
    """Advance one CTM step of an intermodal `RAIL_SHUTTLE_HUB` platform with exact conservation.

    Passengers accumulate in `waiting_pax` and board on rail/shuttle headways up to
    `transfer_cap_pax_per_h * (headway_s / 3600.0)` per departure.
    Returns `(new_waiting_pax, boarded_pax)` with `new_waiting_pax + boarded_pax == waiting_pax + arriving_pax`.
    """
    pool = max(0.0, float(waiting_pax)) + max(0.0, float(arriving_pax))
    headway = max(int(dt_s), int(spec.headway_s))
    if t_cur_s % headway < int(dt_s):
        cap_train = max(0.0, float(spec.transfer_cap_pax_per_h) * (float(headway) / 3600.0))
        boarded = min(pool, cap_train)
        return max(0.0, pool - boarded), boarded
    return pool, 0.0


# ---------------------------------------------------------------------------
# 5. SW2 Benchmark Variant Dispatcher (Called by Frozen Harness)
# ---------------------------------------------------------------------------

def build_sw2_pems_simulation_inputs(
    *,
    fire_id: str,
    variant: str,
    bundle: Mapping[str, Any],
    lofo_rec: Mapping[str, Any],
    routine_bg: Mapping[str, Any],
    zone_mob: Mapping[str, Any],
    cfg: Any,
) -> dict[str, Any]:
    """Construct strictly zero-leakage traffic-realism inputs for frozen SW2 harness variants."""
    g_raw = json.loads((ROOT / f"data_exp14/{fire_id}/graph.json").read_text(encoding="utf-8"))
    det_snap = bundle["detectors_snapped"]

    # Preset configurations for systematic one-hypothesis-per-iteration hillclimbing
    if variant == "iter1_osm_pems_lanes":
        lane_map = build_edge_lanes_override(
            g_raw, det_snap, routine_bg, include_non_motorway_osm=True, mainline_lane_source="osm_smoothed_with_pems_floor"
        )
        ramp_prof = build_prefire_corridor_ramp_profile(fire_id, det_snap, routine_bg, enable_mid_ramps=False)
        tr_cfg = TrafficRealismConfig(edge_lanes=lane_map, ramp_profile=ramp_prof)
        return {
            "capacity_scale": float(lofo_rec["cap_scale_lofo"]),
            "free_flow_speed_scale": float(lofo_rec["speed_scale_lofo"]),
            "background_edge_inflow_vph": ramp_prof.combined_background_inflow_vph(),
            "background_corridor_paths": ramp_prof.combined_corridor_paths(),
            "ctm_kwargs": {"traffic_realism": tr_cfg},
            "sim_kwargs": {"traffic_realism": tr_cfg},
        }

    if variant == "iter2_lanes_plus_mid_ramps":
        lane_map = build_edge_lanes_override(
            g_raw, det_snap, routine_bg, include_non_motorway_osm=True, mainline_lane_source="osm_smoothed_with_pems_floor"
        )
        ramp_prof = build_prefire_corridor_ramp_profile(fire_id, det_snap, routine_bg, enable_mid_ramps=True)
        tr_cfg = TrafficRealismConfig(edge_lanes=lane_map, ramp_profile=ramp_prof)
        return {
            "capacity_scale": float(lofo_rec["cap_scale_lofo"]),
            "free_flow_speed_scale": float(lofo_rec["speed_scale_lofo"]),
            "background_edge_inflow_vph": ramp_prof.combined_background_inflow_vph(),
            "background_corridor_paths": ramp_prof.combined_corridor_paths(),
            "ctm_kwargs": {"traffic_realism": tr_cfg},
            "sim_kwargs": {"traffic_realism": tr_cfg},
        }

    if variant == "iter3_lanes_ramps_routine_anchored_lofo":
        lane_map = build_edge_lanes_override(
            g_raw, det_snap, routine_bg, include_non_motorway_osm=True, mainline_lane_source="osm_smoothed_with_pems_floor"
        )
        ramp_prof = build_prefire_corridor_ramp_profile(fire_id, det_snap, routine_bg, enable_mid_ramps=True)
        tr_cfg = TrafficRealismConfig(edge_lanes=lane_map, ramp_profile=ramp_prof)
        cap_ra = float(lofo_rec["diagnostic_routine_anchored_lofo"]["cap_scale_routine_anchored_lofo"])
        return {
            "capacity_scale": cap_ra,
            "free_flow_speed_scale": float(lofo_rec["speed_scale_lofo"]),
            "background_edge_inflow_vph": ramp_prof.combined_background_inflow_vph(),
            "background_corridor_paths": ramp_prof.combined_corridor_paths(),
            "ctm_kwargs": {"traffic_realism": tr_cfg},
            "sim_kwargs": {"traffic_realism": tr_cfg},
        }

    if variant == "iter3b_phys_floor_lofo_fd":
        lane_map = build_edge_lanes_override(
            g_raw, det_snap, routine_bg, include_non_motorway_osm=True, mainline_lane_source="osm_smoothed_with_pems_floor"
        )
        ramp_prof = build_prefire_corridor_ramp_profile(fire_id, det_snap, routine_bg, enable_mid_ramps=True)
        tr_cfg = TrafficRealismConfig(edge_lanes=lane_map, ramp_profile=ramp_prof)
        cap_lofo = float(lofo_rec["cap_scale_lofo"])
        cap_ra = float(lofo_rec["diagnostic_routine_anchored_lofo"]["cap_scale_routine_anchored_lofo"])
        # Zero-leakage physical capacity lower bound: a corridor's wildfire capacity cannot sit below
        # its own pre-fire routine throughput scaled by the out-of-sample LOFO wildfire drop.
        cap_phys = max(cap_lofo, cap_ra)
        return {
            "capacity_scale": cap_phys,
            "free_flow_speed_scale": float(lofo_rec["speed_scale_lofo"]),
            "background_edge_inflow_vph": ramp_prof.combined_background_inflow_vph(),
            "background_corridor_paths": ramp_prof.combined_corridor_paths(),
            "ctm_kwargs": {"traffic_realism": tr_cfg},
            "sim_kwargs": {"traffic_realism": tr_cfg},
        }

    if variant == "iter4_lanes_ramps_ra_asym_merge":
        lane_map = build_edge_lanes_override(
            g_raw, det_snap, routine_bg, include_non_motorway_osm=True, mainline_lane_source="osm_smoothed_with_pems_floor"
        )
        ramp_prof = build_prefire_corridor_ramp_profile(fire_id, det_snap, routine_bg, enable_mid_ramps=True)
        asym = AsymmetricMergeConfig(
            mainline_priority_mult=1.60,
            arterial_priority_mult=1.00,
            ramp_priority_mult=0.60,
        )
        tr_cfg = TrafficRealismConfig(
            edge_lanes=lane_map,
            ramp_profile=ramp_prof,
            asymmetric_merge=asym,
        )
        cap_lofo = float(lofo_rec["cap_scale_lofo"])
        cap_ra = float(lofo_rec["diagnostic_routine_anchored_lofo"]["cap_scale_routine_anchored_lofo"])
        cap_phys = max(cap_lofo, cap_ra)
        return {
            "capacity_scale": cap_phys,
            "free_flow_speed_scale": float(lofo_rec["speed_scale_lofo"]),
            "background_edge_inflow_vph": ramp_prof.combined_background_inflow_vph(),
            "background_corridor_paths": ramp_prof.combined_corridor_paths(),
            "ctm_kwargs": {"traffic_realism": tr_cfg},
            "sim_kwargs": {"traffic_realism": tr_cfg},
        }

    if variant == "iter5_pems_plus_hov":
        lane_map = build_edge_lanes_override(
            g_raw,
            det_snap,
            routine_bg,
            include_non_motorway_osm=True,
            mainline_lane_source="pems_plus_hov",
            hov_bonus_lanes=1.0,
        )
        ramp_prof = build_prefire_corridor_ramp_profile(fire_id, det_snap, routine_bg, enable_mid_ramps=True)
        tr_cfg = TrafficRealismConfig(
            edge_lanes=lane_map,
            ramp_profile=ramp_prof,
        )
        cap_lofo = float(lofo_rec["cap_scale_lofo"])
        cap_ra = float(lofo_rec["diagnostic_routine_anchored_lofo"]["cap_scale_routine_anchored_lofo"])
        cap_phys = max(cap_lofo, cap_ra)
        return {
            "capacity_scale": cap_phys,
            "free_flow_speed_scale": float(lofo_rec["speed_scale_lofo"]),
            "background_edge_inflow_vph": ramp_prof.combined_background_inflow_vph(),
            "background_corridor_paths": ramp_prof.combined_corridor_paths(),
            "ctm_kwargs": {"traffic_realism": tr_cfg},
            "sim_kwargs": {"traffic_realism": tr_cfg},
        }

    if variant == "iter6_pems_hov_gentle_asym_merge":
        lane_map = build_edge_lanes_override(
            g_raw,
            det_snap,
            routine_bg,
            include_non_motorway_osm=True,
            mainline_lane_source="pems_plus_hov",
            hov_bonus_lanes=1.0,
        )
        ramp_prof = build_prefire_corridor_ramp_profile(fire_id, det_snap, routine_bg, enable_mid_ramps=True)
        asym = AsymmetricMergeConfig(
            mainline_priority_mult=1.25,
            arterial_priority_mult=1.00,
            ramp_priority_mult=0.80,
        )
        tr_cfg = TrafficRealismConfig(
            edge_lanes=lane_map,
            ramp_profile=ramp_prof,
            asymmetric_merge=asym,
        )
        cap_lofo = float(lofo_rec["cap_scale_lofo"])
        cap_ra = float(lofo_rec["diagnostic_routine_anchored_lofo"]["cap_scale_routine_anchored_lofo"])
        cap_phys = max(cap_lofo, cap_ra)
        return {
            "capacity_scale": cap_phys,
            "free_flow_speed_scale": float(lofo_rec["speed_scale_lofo"]),
            "background_edge_inflow_vph": ramp_prof.combined_background_inflow_vph(),
            "background_corridor_paths": ramp_prof.combined_corridor_paths(),
            "ctm_kwargs": {"traffic_realism": tr_cfg},
            "sim_kwargs": {"traffic_realism": tr_cfg},
        }

    if variant == "iter6_heal_motorway_artifacts":
        lane_map = build_edge_lanes_override(
            g_raw,
            det_snap,
            routine_bg,
            include_non_motorway_osm=True,
            mainline_lane_source="osm_smoothed_with_pems_floor",
            heal_motorway_artifacts=True,
            min_motorway_link_lanes=2.0,
        )
        ramp_prof = build_prefire_corridor_ramp_profile(fire_id, det_snap, routine_bg, enable_mid_ramps=True)
        tr_cfg = TrafficRealismConfig(
            edge_lanes=lane_map,
            ramp_profile=ramp_prof,
        )
        cap_lofo = float(lofo_rec["cap_scale_lofo"])
        cap_ra = float(lofo_rec["diagnostic_routine_anchored_lofo"]["cap_scale_routine_anchored_lofo"])
        cap_phys = max(cap_lofo, cap_ra)
        return {
            "capacity_scale": cap_phys,
            "free_flow_speed_scale": float(lofo_rec["speed_scale_lofo"]),
            "background_edge_inflow_vph": ramp_prof.combined_background_inflow_vph(),
            "background_corridor_paths": ramp_prof.combined_corridor_paths(),
            "ctm_kwargs": {"traffic_realism": tr_cfg},
            "sim_kwargs": {"traffic_realism": tr_cfg},
        }

    if variant == "iter6b_heal_plus_pems_hov":
        lane_map = build_edge_lanes_override(
            g_raw,
            det_snap,
            routine_bg,
            include_non_motorway_osm=True,
            mainline_lane_source="pems_plus_hov",
            hov_bonus_lanes=1.0,
            heal_motorway_artifacts=True,
            min_motorway_link_lanes=2.0,
        )
        ramp_prof = build_prefire_corridor_ramp_profile(fire_id, det_snap, routine_bg, enable_mid_ramps=True)
        tr_cfg = TrafficRealismConfig(
            edge_lanes=lane_map,
            ramp_profile=ramp_prof,
        )
        cap_lofo = float(lofo_rec["cap_scale_lofo"])
        cap_ra = float(lofo_rec["diagnostic_routine_anchored_lofo"]["cap_scale_routine_anchored_lofo"])
        cap_phys = max(cap_lofo, cap_ra)
        return {
            "capacity_scale": cap_phys,
            "free_flow_speed_scale": float(lofo_rec["speed_scale_lofo"]),
            "background_edge_inflow_vph": ramp_prof.combined_background_inflow_vph(),
            "background_corridor_paths": ramp_prof.combined_corridor_paths(),
            "ctm_kwargs": {"traffic_realism": tr_cfg},
            "sim_kwargs": {"traffic_realism": tr_cfg},
        }

    if variant == "iter6c_heal_mainline_only":
        lane_map = build_edge_lanes_override(
            g_raw,
            det_snap,
            routine_bg,
            include_non_motorway_osm=True,
            mainline_lane_source="osm_smoothed_with_pems_floor",
            heal_motorway_artifacts=True,
            min_motorway_link_lanes=1.0,
        )
        ramp_prof = build_prefire_corridor_ramp_profile(fire_id, det_snap, routine_bg, enable_mid_ramps=True)
        tr_cfg = TrafficRealismConfig(
            edge_lanes=lane_map,
            ramp_profile=ramp_prof,
        )
        cap_lofo = float(lofo_rec["cap_scale_lofo"])
        cap_ra = float(lofo_rec["diagnostic_routine_anchored_lofo"]["cap_scale_routine_anchored_lofo"])
        cap_phys = max(cap_lofo, cap_ra)
        return {
            "capacity_scale": cap_phys,
            "free_flow_speed_scale": float(lofo_rec["speed_scale_lofo"]),
            "background_edge_inflow_vph": ramp_prof.combined_background_inflow_vph(),
            "background_corridor_paths": ramp_prof.combined_corridor_paths(),
            "ctm_kwargs": {"traffic_realism": tr_cfg},
            "sim_kwargs": {"traffic_realism": tr_cfg},
        }

    if variant == "iter7a_hcm_subcritical_only":
        lane_map = build_edge_lanes_override(
            g_raw,
            det_snap,
            routine_bg,
            include_non_motorway_osm=True,
            mainline_lane_source="osm_smoothed_with_pems_floor",
            heal_motorway_artifacts=True,
            min_motorway_link_lanes=1.0,
        )
        ramp_prof = build_prefire_corridor_ramp_profile(fire_id, det_snap, routine_bg, enable_mid_ramps=True)
        fd_cfg = FundamentalDiagramConfig(
            bp_rho_frac=0.55,
            crit_slowdown_mult=1.25,
            enable_multilane_hov_cap=False,
        )
        tr_cfg = TrafficRealismConfig(
            edge_lanes=lane_map,
            ramp_profile=ramp_prof,
            fundamental_diagram=fd_cfg,
        )
        cap_lofo = float(lofo_rec["cap_scale_lofo"])
        cap_ra = float(lofo_rec["diagnostic_routine_anchored_lofo"]["cap_scale_routine_anchored_lofo"])
        cap_phys = max(cap_lofo, cap_ra)
        return {
            "capacity_scale": cap_phys,
            "free_flow_speed_scale": float(lofo_rec["speed_scale_lofo"]),
            "background_edge_inflow_vph": ramp_prof.combined_background_inflow_vph(),
            "background_corridor_paths": ramp_prof.combined_corridor_paths(),
            "ctm_kwargs": {"traffic_realism": tr_cfg},
            "sim_kwargs": {"traffic_realism": tr_cfg},
        }

    if variant == "iter7b_hcm_plus_multilane_hov":
        lane_map = build_edge_lanes_override(
            g_raw,
            det_snap,
            routine_bg,
            include_non_motorway_osm=True,
            mainline_lane_source="osm_smoothed_with_pems_floor",
            heal_motorway_artifacts=True,
            min_motorway_link_lanes=1.0,
        )
        ramp_prof = build_prefire_corridor_ramp_profile(fire_id, det_snap, routine_bg, enable_mid_ramps=True)
        fd_cfg = FundamentalDiagramConfig(
            bp_rho_frac=0.55,
            crit_slowdown_mult=1.25,
            enable_multilane_hov_cap=True,
            hov_min_lanes=5.0,
            multilane_hov_max_mult=3.2,
        )
        tr_cfg = TrafficRealismConfig(
            edge_lanes=lane_map,
            ramp_profile=ramp_prof,
            fundamental_diagram=fd_cfg,
        )
        cap_lofo = float(lofo_rec["cap_scale_lofo"])
        cap_ra = float(lofo_rec["diagnostic_routine_anchored_lofo"]["cap_scale_routine_anchored_lofo"])
        cap_phys = max(cap_lofo, cap_ra)
        return {
            "capacity_scale": cap_phys,
            "free_flow_speed_scale": float(lofo_rec["speed_scale_lofo"]),
            "background_edge_inflow_vph": ramp_prof.combined_background_inflow_vph(),
            "background_corridor_paths": ramp_prof.combined_corridor_paths(),
            "ctm_kwargs": {"traffic_realism": tr_cfg},
            "sim_kwargs": {"traffic_realism": tr_cfg},
        }

    if variant == "iter7c_pems_hov_plus_hcm_multilane":
        lane_map = build_edge_lanes_override(
            g_raw,
            det_snap,
            routine_bg,
            include_non_motorway_osm=True,
            mainline_lane_source="pems_plus_hov",
            hov_bonus_lanes=1.0,
            heal_motorway_artifacts=True,
            min_motorway_link_lanes=1.0,
        )
        ramp_prof = build_prefire_corridor_ramp_profile(fire_id, det_snap, routine_bg, enable_mid_ramps=True)
        fd_cfg = FundamentalDiagramConfig(
            bp_rho_frac=0.55,
            crit_slowdown_mult=1.25,
            enable_multilane_hov_cap=True,
            hov_min_lanes=5.0,
            multilane_hov_max_mult=3.2,
        )
        tr_cfg = TrafficRealismConfig(
            edge_lanes=lane_map,
            ramp_profile=ramp_prof,
            fundamental_diagram=fd_cfg,
        )
        cap_lofo = float(lofo_rec["cap_scale_lofo"])
        cap_ra = float(lofo_rec["diagnostic_routine_anchored_lofo"]["cap_scale_routine_anchored_lofo"])
        cap_phys = max(cap_lofo, cap_ra)
        return {
            "capacity_scale": cap_phys,
            "free_flow_speed_scale": float(lofo_rec["speed_scale_lofo"]),
            "background_edge_inflow_vph": ramp_prof.combined_background_inflow_vph(),
            "background_corridor_paths": ramp_prof.combined_corridor_paths(),
            "ctm_kwargs": {"traffic_realism": tr_cfg},
            "sim_kwargs": {"traffic_realism": tr_cfg},
        }

    if variant == "iter8a_multilane_hov_cap_clean_fd":
        lane_map = build_edge_lanes_override(
            g_raw,
            det_snap,
            routine_bg,
            include_non_motorway_osm=True,
            mainline_lane_source="osm_smoothed_with_pems_floor",
            heal_motorway_artifacts=True,
            min_motorway_link_lanes=1.0,
        )
        ramp_prof = build_prefire_corridor_ramp_profile(fire_id, det_snap, routine_bg, enable_mid_ramps=True)
        fd_cfg = FundamentalDiagramConfig(
            bp_rho_frac=0.55,
            crit_slowdown_mult=1.0,
            enable_multilane_hov_cap=True,
            hov_min_lanes=5.0,
            multilane_hov_max_mult=3.2,
        )
        tr_cfg = TrafficRealismConfig(
            edge_lanes=lane_map,
            ramp_profile=ramp_prof,
            fundamental_diagram=fd_cfg,
        )
        cap_lofo = float(lofo_rec["cap_scale_lofo"])
        cap_ra = float(lofo_rec["diagnostic_routine_anchored_lofo"]["cap_scale_routine_anchored_lofo"])
        cap_phys = max(cap_lofo, cap_ra)
        return {
            "capacity_scale": cap_phys,
            "free_flow_speed_scale": float(lofo_rec["speed_scale_lofo"]),
            "background_edge_inflow_vph": ramp_prof.combined_background_inflow_vph(),
            "background_corridor_paths": ramp_prof.combined_corridor_paths(),
            "ctm_kwargs": {"traffic_realism": tr_cfg},
            "sim_kwargs": {"traffic_realism": tr_cfg},
        }

    if variant == "iter8b_through_bounded_hov_cap_clean_fd":
        lane_map = build_edge_lanes_override(
            g_raw,
            det_snap,
            routine_bg,
            include_non_motorway_osm=True,
            mainline_lane_source="osm_bounded_by_pems_through",
            hov_bonus_lanes=1.0,
            heal_motorway_artifacts=True,
            min_motorway_link_lanes=1.0,
        )
        ramp_prof = build_prefire_corridor_ramp_profile(fire_id, det_snap, routine_bg, enable_mid_ramps=True)
        fd_cfg = FundamentalDiagramConfig(
            bp_rho_frac=0.55,
            crit_slowdown_mult=1.0,
            enable_multilane_hov_cap=True,
            hov_min_lanes=5.0,
            multilane_hov_max_mult=3.2,
        )
        tr_cfg = TrafficRealismConfig(
            edge_lanes=lane_map,
            ramp_profile=ramp_prof,
            fundamental_diagram=fd_cfg,
        )
        cap_lofo = float(lofo_rec["cap_scale_lofo"])
        cap_ra = float(lofo_rec["diagnostic_routine_anchored_lofo"]["cap_scale_routine_anchored_lofo"])
        cap_phys = max(cap_lofo, cap_ra)
        return {
            "capacity_scale": cap_phys,
            "free_flow_speed_scale": float(lofo_rec["speed_scale_lofo"]),
            "background_edge_inflow_vph": ramp_prof.combined_background_inflow_vph(),
            "background_corridor_paths": ramp_prof.combined_corridor_paths(),
            "ctm_kwargs": {"traffic_realism": tr_cfg},
            "sim_kwargs": {"traffic_realism": tr_cfg},
        }

    if variant == "iter8c_pems_hov_clean_fd":
        lane_map = build_edge_lanes_override(
            g_raw,
            det_snap,
            routine_bg,
            include_non_motorway_osm=True,
            mainline_lane_source="pems_plus_hov",
            hov_bonus_lanes=1.0,
            heal_motorway_artifacts=True,
            min_motorway_link_lanes=1.0,
        )
        ramp_prof = build_prefire_corridor_ramp_profile(fire_id, det_snap, routine_bg, enable_mid_ramps=True)
        fd_cfg = FundamentalDiagramConfig(
            bp_rho_frac=0.55,
            crit_slowdown_mult=1.0,
            enable_multilane_hov_cap=True,
            hov_min_lanes=5.0,
            multilane_hov_max_mult=3.2,
        )
        tr_cfg = TrafficRealismConfig(
            edge_lanes=lane_map,
            ramp_profile=ramp_prof,
            fundamental_diagram=fd_cfg,
        )
        cap_lofo = float(lofo_rec["cap_scale_lofo"])
        cap_ra = float(lofo_rec["diagnostic_routine_anchored_lofo"]["cap_scale_routine_anchored_lofo"])
        cap_phys = max(cap_lofo, cap_ra)
        return {
            "capacity_scale": cap_phys,
            "free_flow_speed_scale": float(lofo_rec["speed_scale_lofo"]),
            "background_edge_inflow_vph": ramp_prof.combined_background_inflow_vph(),
            "background_corridor_paths": ramp_prof.combined_corridor_paths(),
            "ctm_kwargs": {"traffic_realism": tr_cfg},
            "sim_kwargs": {"traffic_realism": tr_cfg},
        }

    if variant == "iter8d_hov_cap_gentle_merge":
        lane_map = build_edge_lanes_override(
            g_raw,
            det_snap,
            routine_bg,
            include_non_motorway_osm=True,
            mainline_lane_source="osm_smoothed_with_pems_floor",
            heal_motorway_artifacts=True,
            min_motorway_link_lanes=1.0,
        )
        ramp_prof = build_prefire_corridor_ramp_profile(fire_id, det_snap, routine_bg, enable_mid_ramps=True)
        asym = AsymmetricMergeConfig(
            mainline_priority_mult=1.20,
            arterial_priority_mult=1.00,
            ramp_priority_mult=0.85,
        )
        fd_cfg = FundamentalDiagramConfig(
            bp_rho_frac=0.55,
            crit_slowdown_mult=1.0,
            enable_multilane_hov_cap=True,
            hov_min_lanes=5.0,
            multilane_hov_max_mult=3.2,
        )
        tr_cfg = TrafficRealismConfig(
            edge_lanes=lane_map,
            ramp_profile=ramp_prof,
            asymmetric_merge=asym,
            fundamental_diagram=fd_cfg,
        )
        cap_lofo = float(lofo_rec["cap_scale_lofo"])
        cap_ra = float(lofo_rec["diagnostic_routine_anchored_lofo"]["cap_scale_routine_anchored_lofo"])
        cap_phys = max(cap_lofo, cap_ra)
        return {
            "capacity_scale": cap_phys,
            "free_flow_speed_scale": float(lofo_rec["speed_scale_lofo"]),
            "background_edge_inflow_vph": ramp_prof.combined_background_inflow_vph(),
            "background_corridor_paths": ramp_prof.combined_corridor_paths(),
            "ctm_kwargs": {"traffic_realism": tr_cfg},
            "sim_kwargs": {"traffic_realism": tr_cfg},
        }

    if variant in ("iter5_full_realism", "full_realism"):
        lane_map = build_edge_lanes_override(
            g_raw,
            det_snap,
            routine_bg,
            include_non_motorway_osm=True,
            mainline_lane_source="osm_smoothed_with_pems_floor",
            heal_motorway_artifacts=True,
            min_motorway_link_lanes=1.0,
        )
        ramp_prof = build_prefire_corridor_ramp_profile(fire_id, det_snap, routine_bg, enable_mid_ramps=True)
        # Keep default full_realism free of unsourced fire-specific HOV slowdown caps:
        # rely solely on real OSM/PeMS lanes, pre-fire mid-corridor ramps, motorway sliver healing,
        # and zero-leakage physical capacity lower bound max(lofo, routine_anchored).
        cf_spec = ContraflowTransitionSpec(
            clearing_delay_s=600.0,
            ramp_duration_s=600.0,
            capacity_gain_frac=0.65,
            clearing_staging_drag=1.0,
        )
        tr_cfg = TrafficRealismConfig(
            edge_lanes=lane_map,
            ramp_profile=ramp_prof,
            contraflow_transition=cf_spec,
            fundamental_diagram=None,
        )
        cap_lofo = float(lofo_rec["cap_scale_lofo"])
        cap_ra = float(lofo_rec["diagnostic_routine_anchored_lofo"]["cap_scale_routine_anchored_lofo"])
        cap_phys = max(cap_lofo, cap_ra)
        return {
            "capacity_scale": cap_phys,
            "free_flow_speed_scale": float(lofo_rec["speed_scale_lofo"]),
            "background_edge_inflow_vph": ramp_prof.combined_background_inflow_vph(),
            "background_corridor_paths": ramp_prof.combined_corridor_paths(),
            "ctm_kwargs": {"traffic_realism": tr_cfg},
            "sim_kwargs": {"traffic_realism": tr_cfg},
        }

    raise ValueError(f"Unknown SW2 PeMS traffic realism variant={variant!r}")


__all__ = [
    "AsymmetricMergeConfig",
    "CLASS_LANE_BOUNDS",
    "ContraflowTransitionSpec",
    "CorridorRampProfile",
    "EdgeLaneOverrideMap",
    "EmergencyApparatusSpec",
    "FundamentalDiagramConfig",
    "MultiModalFleetSpec",
    "MultiModalTelemetry",
    "RailShuttleHubSpec",
    "TrafficClass",
    "TrafficRealismConfig",
    "TransitBusSpec",
    "build_apparatus_fifo_travel_times",
    "build_edge_lanes_override",
    "build_prefire_corridor_ramp_profile",
    "build_sw2_pems_simulation_inputs",
    "extract_or_load_prefire_station_routine_profiles",
    "simulate_rail_shuttle_transfer_step",
]
