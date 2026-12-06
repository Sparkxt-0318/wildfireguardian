"""Experiment IV Part B: CMIP6 / IPCC AR6 Climate-Warming Evacuation Stress Modeling.

Applies literature-grounded fire-weather amplification scenarios (HIST 1.0x vs.
Mid-Century SSP2-4.5 +2.0 C vs. Late-Century SSP5-8.5 +4.0 C) with explicit
low / central / high sensitivity bounds to any real-event wildfire snapshot,
preserving strict mathematical monotonicity of fire arrival and leave-by bounds.

Literature provenance (all 100% public peer-reviewed assessments):
  - IPCC AR6 WGI Ch. 11 (Seneviratne et al., 2021) & Ch. 12 (Ranasinghe et al., 2021):
    high confidence in anthropogenic intensification of atmospheric vapor pressure
    deficit (VPD), fuel aridity, and extreme fire-weather index (FWI) across Western
    North America, East Asia, and leeward Pacific island rain-shadow regimes.
  - IPCC AR6 WGII Ch. 2 (Parmesan et al., 2022) & Ch. 14 (Hicke et al., 2022):
    compounding WUI evacuation exposure, denser smoke plumes, and suppression limits
    under +2.0 C to +4.0 C warming.
  - CMIP6 multi-model fire-weather projections: Abatzoglou, Williams & Barbero (2019,
    GRL); Williams et al. (2019, Earth's Future); Touma et al. (2021, Sci. Adv.);
    Jones et al. (2022, Rev. Geophys.); Jain et al. (2022, Nat. Commun.).
  - Physical spread-rate & spotting scaling: Rothermel (1972) surface rate-of-spread
    sensitivity to wind speed and dead fine fuel moisture under VPD drying; Albini
    (1979) lofted-ember spotting range scaling with fireline intensity and wind speed.

Terminology conventions:
  - Roads are "blocked" (never "closed" or "cut off").
  - Safe windows are "time intervals"; deadlines are "leave-by"; margins are "safety buffers".
"""
from __future__ import annotations

import math
import time
from dataclasses import dataclass, field

from .corridors import build_corridors_g3_reach_aware
from .data_loader import DWELL_SHELTER_S, RealSnapshot, ShelterMeta, VillageMeta
from .diagnosis import (
    ALL_CAUSES,
    CAUSE_CONGESTION_ONLY,
    CAUSE_FIRE_HOLDABLE,
    CAUSE_JOINT_FIRE_AND_CONGESTION,
    CAUSE_UNHOLDABLE_CUTOFF,
    OPEN_TIER0,
    diagnose_snapshot,
)
from .fleet import CREW_REACH_BUFFER_S
from .model import DynamicGraph, RoundTripTask
from .robust_envelope import _scale_blocking_intervals, compute_crew_node_arrivals
from .solvers import eval_round_trip_all_villages
from .traffic_contraflow import build_snapshot_congestion


# ---------------------------------------------------------------------------
# 1. Literature-Grounded CMIP6 / IPCC AR6 Scenario Specifications
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class ClimateScenarioSpec:
    scenario_id: str
    label: str
    pathway: str
    horizon_label: str
    delta_temp_c: float
    spread_scale_bounds: dict[str, float]         # {"low", "central", "high"}
    spot_scale_bounds: dict[str, float]           # multiplier on base (500, 2000) m spotting
    smoke_speed_factor: float                     # driving speed multiplier in smoke ring
    smoke_lead_s: int                             # smoke lead ahead of flame arrival (s)
    smoke_dist_m: float                           # downwind smoke plume distance (m)
    wind_speed_range: tuple[float, float] = (0.85, 2.00)
    base_spot_range_m: tuple[float, float] = (500.0, 2000.0)
    citations: tuple[str, ...] = ()

    def spread_scale(self, bound: str = "central") -> float:
        if bound not in self.spread_scale_bounds:
            raise ValueError(f"Unknown bound {bound!r}; expected one of {tuple(self.spread_scale_bounds)}")
        return float(self.spread_scale_bounds[bound])

    def spot_dist_range_m(self, bound: str = "central") -> tuple[float, float]:
        sc = float(self.spot_scale_bounds[bound])
        return (round(self.base_spot_range_m[0] * sc, 1), round(self.base_spot_range_m[1] * sc, 1))

    def to_dict(self, bound: str = "central") -> dict:
        sp_lo, sp_hi = self.spot_dist_range_m(bound)
        return {
            "scenario_id": self.scenario_id,
            "label": self.label,
            "pathway": self.pathway,
            "horizon_label": self.horizon_label,
            "delta_temp_c": self.delta_temp_c,
            "bound": bound,
            "spread_scale": self.spread_scale(bound),
            "spread_scale_bounds": dict(self.spread_scale_bounds),
            "spot_scale_bounds": dict(self.spot_scale_bounds),
            "spot_dist_range_m": [sp_lo, sp_hi],
            "smoke_speed_factor": self.smoke_speed_factor,
            "smoke_speed_reduction_pct": int(round((1.0 - self.smoke_speed_factor) * 100)),
            "smoke_lead_s": self.smoke_lead_s,
            "smoke_dist_m": self.smoke_dist_m,
            "wind_speed_range": list(self.wind_speed_range),
            "citations": list(self.citations),
        }


CLIMATE_CITATIONS: tuple[str, ...] = (
    "IPCC AR6 WGI Ch. 11 (Seneviratne et al., 2021) & Ch. 12 (Ranasinghe et al., 2021): VPD & FWI extremes",
    "IPCC AR6 WGII Ch. 2 (Parmesan et al., 2022) & Ch. 14 (Hicke et al., 2022): WUI evacuation & smoke risks",
    "Jones et al. (2022, Rev. Geophys.) & Jain et al. (2022, Nat. Commun.): global CMIP6 fire-weather scaling",
    "Abatzoglou, Williams & Barbero (2019, GRL) & Williams et al. (2019, Earth's Future): Clausius-Clapeyron VPD drying",
    "Rothermel (1972, USDA FS INT-115) & Albini (1979, USDA FS INT-56): ROS sensitivity to wind/fuel moisture & ember spotting range",
)

CLIMATE_SCENARIOS: dict[str, ClimateScenarioSpec] = {
    "HIST": ClimateScenarioSpec(
        scenario_id="HIST",
        label="Historical Baseline (1.00x)",
        pathway="Historical",
        horizon_label="Observed Reference",
        delta_temp_c=0.0,
        spread_scale_bounds={"low": 1.00, "central": 1.00, "high": 1.00},
        spot_scale_bounds={"low": 1.00, "central": 1.00, "high": 1.00},
        smoke_speed_factor=0.50,
        smoke_lead_s=900,
        smoke_dist_m=500.0,
        citations=CLIMATE_CITATIONS,
    ),
    "SSP2_45_2050": ClimateScenarioSpec(
        scenario_id="SSP2_45_2050",
        label="Mid-Century SSP2-4.5 (+2.0 C)",
        pathway="SSP2-4.5",
        horizon_label="2041-2060 (+2.0 C regional)",
        delta_temp_c=2.0,
        spread_scale_bounds={"low": 1.15, "central": 1.20, "high": 1.25},
        spot_scale_bounds={"low": 1.15, "central": 1.20, "high": 1.25},
        smoke_speed_factor=0.45,
        smoke_lead_s=990,
        smoke_dist_m=550.0,
        citations=CLIMATE_CITATIONS,
    ),
    "SSP5_85_2090": ClimateScenarioSpec(
        scenario_id="SSP5_85_2090",
        label="Late-Century SSP5-8.5 (+4.0 C)",
        pathway="SSP5-8.5",
        horizon_label="2081-2100 (+4.0 C regional)",
        delta_temp_c=4.0,
        spread_scale_bounds={"low": 1.35, "central": 1.425, "high": 1.50},
        spot_scale_bounds={"low": 1.35, "central": 1.40, "high": 1.50},
        smoke_speed_factor=0.40,
        smoke_lead_s=1080,
        smoke_dist_m=600.0,
        citations=CLIMATE_CITATIONS,
    ),
}

ORDERED_SCENARIO_IDS: tuple[str, ...] = ("HIST", "SSP2_45_2050", "SSP5_85_2090")

# Full strictly non-decreasing sensitivity ladder across scenarios & bounds
ORDERED_SENSITIVITY_LADDER: tuple[tuple[str, str], ...] = (
    ("HIST", "central"),
    ("SSP2_45_2050", "low"),
    ("SSP2_45_2050", "central"),
    ("SSP2_45_2050", "high"),
    ("SSP5_85_2090", "low"),
    ("SSP5_85_2090", "central"),
    ("SSP5_85_2090", "high"),
)


# ---------------------------------------------------------------------------
# 2. Strictly Monotonic Snapshot Climate Scaling
# ---------------------------------------------------------------------------

def _scale_arrival_s(fa: int | None, spread_scale: float) -> int | None:
    if fa is None:
        return None
    if fa <= 0:
        return 0
    return max(1, int(math.floor(float(fa) / float(spread_scale))))


def scale_snapshot_for_climate(
    snap: RealSnapshot,
    spread_scale: float,
    *,
    scenario_tag: str = "custom",
    extra_climate_meta: dict | None = None,
) -> RealSnapshot:
    """Apply a strictly monotonic fire spread-rate amplification `spread_scale >= 1.0`
    to `snap`, scaling B, VBlock, W, A, AN, village/shelter fire arrivals, and
    `extra['node_fire_arrival_s']` while preserving `anchor_wind` and all topology/metadata.

    Mathematical monotonicity guarantee:
      For any `s2 >= s1 >= 1.0` and every edge `e` / node `u`,
      `B_{s2}[e] supseteq B_{s1}[e]`, `VBlock_{s2}[u] supseteq VBlock_{s1}[u]`,
      `A_{s2}[e] subseteq A_{s1}[e]`, and `leave_by(s2, v) <= leave_by(s1, v)`.
    """
    if spread_scale < 1.0 - 1e-12:
        raise ValueError(f"Climate spread_scale must be >= 1.0, got {spread_scale}")

    g = snap.graph
    H = g.H
    is_unit = abs(spread_scale - 1.0) < 1e-12

    if is_unit:
        new_B = [list(b) for b in g.B]
        new_VBlock = [list(vb) for vb in g.VBlock]
        new_W = [list(w) for w in g.W]
        new_vmeta = dict(snap.village_meta)
        new_smeta = dict(snap.shelter_meta)
        safe_shelters = list(snap.task.shelters)
        new_A = [list(a) for a in g.A]
        new_AN = {int(k): list(v) for k, v in g.AN.items()}
        new_depots = list(snap.staging_depots)
        new_node_fa = dict(snap.extra.get("node_fire_arrival_s") or {})
    else:
        new_B = [_scale_blocking_intervals(g.B[e], spread_scale, H) for e in range(g.n_edges)]
        new_VBlock = [_scale_blocking_intervals(g.VBlock[u], spread_scale, H) for u in range(g.n_nodes)]
        new_W = [_scale_blocking_intervals(g.W[u], spread_scale, H) for u in range(g.n_nodes)]

        new_vmeta = {}
        for v, vm in snap.village_meta.items():
            new_vmeta[v] = VillageMeta(
                node=vm.node,
                place_id=vm.place_id,
                name=vm.name,
                area=vm.area,
                demand_residents=vm.demand_residents,
                pop_total=vm.pop_total,
                residents65=vm.residents65,
                vulnerable=vm.vulnerable,
                lonlat=vm.lonlat,
                xy=vm.xy,
                fire_arrival_s=_scale_arrival_s(vm.fire_arrival_s, spread_scale),
            )

        new_smeta = {}
        safe_shelters = []
        for s, sm in sorted(snap.shelter_meta.items()):
            fa_new = _scale_arrival_s(sm.fire_arrival_s, spread_scale)
            new_smeta[s] = ShelterMeta(
                node=sm.node,
                shelter_id=sm.shelter_id,
                name=sm.name,
                capacity=sm.capacity,
                lonlat=sm.lonlat,
                xy=sm.xy,
                fire_arrival_s=fa_new,
            )
            if fa_new is None or fa_new > DWELL_SHELTER_S:
                safe_shelters.append(s)

        safe_sh_set = set(safe_shelters)
        new_A = [[] for _ in range(g.n_edges)]
        for e in range(g.n_edges):
            if not g.A[e]:
                continue
            hv = g.head[e]
            if hv not in safe_sh_set:
                continue
            sm = new_smeta.get(hv)
            if sm is None or sm.fire_arrival_s is None:
                new_A[e] = [(0, H - DWELL_SHELTER_S)]
            else:
                hi = min(H - DWELL_SHELTER_S, sm.fire_arrival_s - DWELL_SHELTER_S - 1)
                if hi >= 0:
                    new_A[e] = [(0, hi)]

        new_AN = {}
        for u, ivs in g.AN.items():
            if not ivs or u not in safe_sh_set:
                continue
            sm = new_smeta.get(u)
            if sm is None or sm.fire_arrival_s is None:
                new_AN[u] = [(0, H - DWELL_SHELTER_S)]
            else:
                hi = min(H - DWELL_SHELTER_S, sm.fire_arrival_s - DWELL_SHELTER_S - 1)
                if hi >= 0:
                    new_AN[u] = [(0, hi)]

        new_depots = [
            d for d in snap.staging_depots
            if d not in new_smeta or new_smeta[d].fire_arrival_s is None or new_smeta[d].fire_arrival_s > DWELL_SHELTER_S
        ]
        if not new_depots:
            new_depots = list(snap.staging_depots)

        raw_nfa = snap.extra.get("node_fire_arrival_s") or {}
        new_node_fa = {
            int(u): _scale_arrival_s(int(t_fa), spread_scale)
            for u, t_fa in raw_nfa.items()
            if t_fa is not None
        }

    g_scaled = DynamicGraph(
        H=H,
        n_nodes=g.n_nodes,
        tail=g.tail,
        head=g.head,
        D=list(g.D),
        waitable=list(g.waitable),
        forbidden=set(g.forbidden),
        B=new_B,
        W=new_W,
        VBlock=new_VBlock,
        A=new_A,
        AN=new_AN,
        length_m=list(g.length_m),
        reverse_edge=list(g.reverse_edge),
        edge_names=g.edge_names,
        edge_classes=g.edge_classes,
        source_ways=g.source_ways,
        node_xy=g.node_xy,
    )
    new_task = RoundTripTask(
        depot=new_depots[0],
        villages=list(snap.task.villages),
        tau_load=snap.task.tau_load,
        depot_ready_t=snap.task.depot_ready_t,
        shelters=safe_shelters,
    )

    # Preserve non-blocking metadata (especially anchor_wind, local_hour, local_tz, biome)
    new_extra = {}
    for k, val in snap.extra.items():
        if k in ("_static_fleet_cache", "node_fire_arrival_s"):
            continue
        if isinstance(val, dict):
            new_extra[k] = dict(val)
        else:
            new_extra[k] = val
    if "_static_fleet_cache" in snap.extra:
        new_extra["_static_fleet_cache"] = snap.extra["_static_fleet_cache"]
    new_extra["node_fire_arrival_s"] = new_node_fa
    new_extra["climate_spread_scale"] = float(spread_scale)
    new_extra["climate_scenario_tag"] = scenario_tag
    if extra_climate_meta:
        new_extra["climate_spec"] = dict(extra_climate_meta)

    return RealSnapshot(
        event=snap.event,
        snapshot_id=f"{snap.snapshot_id}__{scenario_tag}",
        issue_label=f"{snap.issue_label} [{scenario_tag}, {spread_scale:.3f}x]",
        data_source=f"{snap.data_source}+{scenario_tag}",
        graph=g_scaled,
        task=new_task,
        staging_depots=new_depots,
        staging_names=dict(snap.staging_names),
        village_meta=new_vmeta,
        shelter_meta=new_smeta,
        fire_head_xy=snap.fire_head_xy,
        human_review_required=True if spread_scale > 1.0 else snap.human_review_required,
        human_review_reason=(
            f"climate stress projection ({scenario_tag}, spread_scale={spread_scale:.3f}x); "
            + snap.human_review_reason
            if spread_scale > 1.0
            else snap.human_review_reason
        ),
        extra=new_extra,
    )


def apply_climate_scenario_to_snapshot(
    snap: RealSnapshot,
    scenario_id: str,
    *,
    bound: str = "central",
) -> tuple[RealSnapshot, ClimateScenarioSpec]:
    """Return `(climate_scaled_snapshot, scenario_spec)` for `(scenario_id, bound)`."""
    if scenario_id not in CLIMATE_SCENARIOS:
        raise ValueError(f"Unknown climate scenario_id={scenario_id!r}; expected one of {tuple(CLIMATE_SCENARIOS)}")
    spec = CLIMATE_SCENARIOS[scenario_id]
    scale = spec.spread_scale(bound)
    tag = scenario_id if bound == "central" else f"{scenario_id}_{bound}"
    scaled = scale_snapshot_for_climate(
        snap,
        scale,
        scenario_tag=tag,
        extra_climate_meta=spec.to_dict(bound),
    )
    return scaled, spec


# ---------------------------------------------------------------------------
# 3. Exact Monotonicity Verifier Across Climate Ladder
# ---------------------------------------------------------------------------

def verify_climate_monotonicity(
    snap_hist: RealSnapshot,
    ladder: tuple[tuple[str, str], ...] = ORDERED_SENSITIVITY_LADDER,
    *,
    stress_level: str = "severe",
) -> dict:
    """Verify exact monotonicity across an ordered climate ladder:
    strictly higher spread amplification must NEVER relax any edge blocking onset or
    increase any village's baseline free-flow or congested leave-by time."""
    t0 = time.perf_counter()
    prev_scale = 0.0
    prev_B: list[int | None] | None = None
    prev_lb_free: dict[int, int | None] | None = None
    prev_lb_cong: dict[int, int | None] | None = None

    edge_checks = 0
    edge_violations = 0
    village_free_checks = 0
    village_free_violations = 0
    village_cong_checks = 0
    village_cong_violations = 0
    steps: list[dict] = []

    for sc_id, bound in ladder:
        snap_c, spec = apply_climate_scenario_to_snapshot(snap_hist, sc_id, bound=bound)
        sc = spec.spread_scale(bound)
        assert sc >= prev_scale - 1e-12, f"Ladder not non-decreasing: {sc} < {prev_scale}"

        g_f = snap_c.graph
        snap_cong, _ = build_snapshot_congestion(snap_c, stress_level=stress_level)
        g_k = snap_cong.graph

        cur_B = [g_f.B[e][0][0] if g_f.B[e] else None for e in range(g_f.n_edges)]
        rt_f = eval_round_trip_all_villages(g_f, snap_c.task)
        rt_k = eval_round_trip_all_villages(g_k, snap_c.task)
        cur_lb_free = {v: (rt_f[v][-1][1] if rt_f[v] else None) for v in snap_c.task.villages}
        cur_lb_cong = {v: (rt_k[v][-1][1] if rt_k[v] else None) for v in snap_c.task.villages}

        if prev_B is not None:
            for e in range(g_f.n_edges):
                edge_checks += 1
                b_prev = prev_B[e]
                b_cur = cur_B[e]
                if b_prev is not None:
                    if b_cur is None or b_cur > b_prev:
                        edge_violations += 1

            for v in snap_c.task.villages:
                village_free_checks += 1
                pf = prev_lb_free[v]
                cf = cur_lb_free[v]
                if pf is None and cf is not None:
                    village_free_violations += 1
                elif pf is not None and cf is not None and cf > pf:
                    village_free_violations += 1

                village_cong_checks += 1
                pk = prev_lb_cong[v]
                ck = cur_lb_cong[v]
                if pk is None and ck is not None:
                    village_cong_violations += 1
                elif pk is not None and ck is not None and ck > pk:
                    village_cong_violations += 1

        steps.append({
            "scenario_id": sc_id,
            "bound": bound,
            "spread_scale": sc,
            "feasible_free": sum(1 for v in cur_lb_free.values() if v is not None),
            "feasible_cong": sum(1 for v in cur_lb_cong.values() if v is not None),
        })
        prev_scale = sc
        prev_B = cur_B
        prev_lb_free = cur_lb_free
        prev_lb_cong = cur_lb_cong

    total_viol = edge_violations + village_free_violations + village_cong_violations
    return {
        "snapshot_id": snap_hist.snapshot_id,
        "ladder_len": len(ladder),
        "edge_checks": edge_checks,
        "edge_violations": edge_violations,
        "village_free_checks": village_free_checks,
        "village_free_violations": village_free_violations,
        "village_cong_checks": village_cong_checks,
        "village_cong_violations": village_cong_violations,
        "total_monotonicity_violations": total_viol,
        "steps": steps,
        "wall_s": round(time.perf_counter() - t0, 3),
    }


# ---------------------------------------------------------------------------
# 4. Physical Tipping-Point Scan (Ground Defense Saturation -> PRE_FIRE_EVAC)
# ---------------------------------------------------------------------------

DEFAULT_TIPPING_ALPHA_GRID: tuple[float, ...] = (
    1.00, 1.15, 1.20, 1.25, 1.35, 1.425, 1.50, 1.75, 2.00, 2.50, 3.00, 4.00,
)


def scan_physical_tipping_point(
    snap_hist: RealSnapshot,
    *,
    alpha_grid: tuple[float, ...] = DEFAULT_TIPPING_ALPHA_GRID,
    stress_level: str = "severe",
    k_max: int = 2,
    max_hold_s: int = 3600,
) -> dict:
    """Sweep fire spread-rate amplification `alpha` across `alpha_grid` using exact
    5-Class Failure-Cause Diagnosis to identify the exact physical tipping point where
    Tiers 0-2 ground defense saturates and `PRE_FIRE_EVAC_REQUIRED` becomes mandatory."""
    t0 = time.perf_counter()
    curve: list[dict] = []
    fixed_hist_active: list[int] | None = None

    for alpha in alpha_grid:
        snap_a = scale_snapshot_for_climate(snap_hist, alpha, scenario_tag=f"alpha_{alpha:.3f}x")
        diag, _ = diagnose_snapshot(
            snap_a, stress_level=stress_level, k_max=k_max, max_hold_s=max_hold_s,
        )
        if fixed_hist_active is None:
            fixed_hist_active = list(diag.active_threatened_villages)
        c_act = diag.counts_active_threatened
        c_all = diag.counts_all_threatened
        n_act = max(1, len(diag.active_threatened_villages))
        n_open = c_act[OPEN_TIER0]
        n_cong = c_act[CAUSE_CONGESTION_ONLY]
        n_fire = c_act[CAUSE_FIRE_HOLDABLE]
        n_joint = c_act[CAUSE_JOINT_FIRE_AND_CONGESTION]
        n_unh = c_act[CAUSE_UNHOLDABLE_CUTOFF]
        n_ground_ok = n_open + n_cong + n_fire + n_joint
        lbs_cond = [
            diag.villages[v].leave_by_cong_s / 60.0
            for v in diag.active_threatened_villages
            if diag.villages[v].leave_by_cong_s is not None
        ]
        # Unconditional leave-by across fixed HIST active threatened pool (infeasible -> 0.0 min)
        # prevents survivor bias as vulnerable villages drop out of OPEN_TIER0.
        lbs_uncond = [
            (diag.villages[v].leave_by_cong_s / 60.0 if diag.villages[v].leave_by_cong_s is not None else 0.0)
            for v in fixed_hist_active
            if v in diag.villages
        ]
        curve.append({
            "spread_scale": float(alpha),
            "active_threatened": len(diag.active_threatened_villages),
            "all_threatened": len(diag.threatened_villages),
            "counts_active": dict(c_act),
            "counts_all": dict(c_all),
            "ground_evacuable_active": n_ground_ok,
            "ground_evacuable_pct": round(100.0 * n_ground_ok / n_act, 2),
            "ground_defense_leverage_active": n_fire + n_joint,
            "unholdable_active": n_unh,
            "unholdable_active_pct": round(100.0 * n_unh / n_act, 2),
            "unholdable_sub_reasons": dict(diag.unholdable_sub_reasons),
            "median_leave_by_cong_min": round(float(sorted(lbs_cond)[len(lbs_cond) // 2]), 2) if lbs_cond else None,
            "unconditional_mean_leave_by_min": round(sum(lbs_uncond) / max(1, len(lbs_uncond)), 2),
            "unconditional_median_leave_by_min": round(float(sorted(lbs_uncond)[len(lbs_uncond) // 2]), 2) if lbs_uncond else 0.0,
        })

    # Identify exact physical tipping thresholds
    hist_ground = curve[0]["ground_evacuable_active"] if curve else 0
    hist_open = curve[0]["counts_active"][OPEN_TIER0] if curve else 0
    peak_def_row = max(curve, key=lambda r: (r["ground_defense_leverage_active"], -r["spread_scale"])) if curve else None
    peak_def_alpha = peak_def_row["spread_scale"] if (peak_def_row and peak_def_row["ground_defense_leverage_active"] > 0) else None
    alpha_50_unh = next((r["spread_scale"] for r in curve if r["unholdable_active_pct"] >= 50.0), None)
    alpha_75_unh = next((r["spread_scale"] for r in curve if r["unholdable_active_pct"] >= 75.0), None)
    alpha_ground_halved = next(
        (r["spread_scale"] for r in curve if hist_ground > 0 and r["ground_evacuable_active"] <= 0.5 * hist_ground),
        None,
    )
    alpha_open_halved = next(
        (r["spread_scale"] for r in curve if hist_open > 0 and r["counts_active"][OPEN_TIER0] <= 0.5 * hist_open),
        None,
    )
    alpha_defense_exhausted = next(
        (
            r["spread_scale"]
            for r in curve
            if (peak_def_alpha is not None and r["spread_scale"] > peak_def_alpha and r["ground_defense_leverage_active"] == 0)
        ),
        None,
    )

    return {
        "snapshot_id": snap_hist.snapshot_id,
        "event": snap_hist.event,
        "stress_level": stress_level,
        "tipping_thresholds": {
            "alpha_open_tier0_halved": alpha_open_halved,
            "alpha_ground_evacuable_halved": alpha_ground_halved,
            "alpha_50pct_unholdable_pre_fire_evac": alpha_50_unh,
            "alpha_75pct_unholdable_pre_fire_evac": alpha_75_unh,
            "peak_defense_leverage_alpha": peak_def_alpha,
            "peak_defense_leverage_villages": peak_def_row["ground_defense_leverage_active"] if peak_def_row else 0,
            "alpha_post_peak_defense_exhausted": alpha_defense_exhausted,
        },
        "curve": curve,
        "wall_s": round(time.perf_counter() - t0, 3),
    }


# ---------------------------------------------------------------------------
# 5. Climate-Adaptation Resilience Recovery Metric
# ---------------------------------------------------------------------------

def compute_adaptation_resilience_recovery(
    *,
    ent_static_hist: int,
    ent_static_warm: int,
    ent_adapted_warm: int,
    res_static_hist: float,
    res_static_warm: float,
    res_adapted_hist: float,
    res_adapted_warm: float,
) -> dict:
    """Quantify how much of the climate-warming entrapment burden and throughput loss
    is eliminated by coupled quantile + Green + closed-loop adaptation vs. static planning."""
    surge_static = ent_static_warm - ent_static_hist
    abs_elim_pct = (
        round(100.0 * (ent_static_warm - ent_adapted_warm) / float(ent_static_warm), 2)
        if ent_static_warm > 0
        else (100.0 if ent_adapted_warm == 0 else 0.0)
    )
    surge_elim_pct = (
        round(100.0 * max(0, surge_static - max(0, ent_adapted_warm)) / float(surge_static), 2)
        if surge_static > 0
        else None
    )
    static_res_loss = max(0.0, res_static_hist - res_static_warm)
    adapted_res_loss = max(0.0, res_adapted_hist - res_adapted_warm)
    throughput_gain_vs_static = round(res_adapted_warm - res_static_warm, 2)
    throughput_loss_recovered_pct = (
        round(100.0 * (static_res_loss - max(0.0, res_static_hist - res_adapted_warm)) / static_res_loss, 2)
        if static_res_loss > 1e-6
        else None
    )
    return {
        "static_entrapments_hist": int(ent_static_hist),
        "static_entrapments_warm": int(ent_static_warm),
        "adapted_entrapments_warm": int(ent_adapted_warm),
        "climate_entrapment_surge_static": int(surge_static),
        "warm_entrapment_eliminated_pct": abs_elim_pct,
        "climate_surge_eliminated_pct": surge_elim_pct,
        "static_residents_hist": round(float(res_static_hist), 2),
        "static_residents_warm": round(float(res_static_warm), 2),
        "adapted_residents_hist": round(float(res_adapted_hist), 2),
        "adapted_residents_warm": round(float(res_adapted_warm), 2),
        "static_warming_throughput_loss": round(static_res_loss, 2),
        "adapted_warming_throughput_loss": round(adapted_res_loss, 2),
        "adapted_net_resident_gain_vs_static_warm": throughput_gain_vs_static,
        "warming_throughput_loss_recovered_pct": throughput_loss_recovered_pct,
    }
