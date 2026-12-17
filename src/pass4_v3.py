"""PASS-4 v3: Decoupled Local Road-Standoff Evaluator & Standalone Upstream Front Propagation.

Implements the three surgical fixes frozen in `results_exp6/PROTOCOL_EXP6_PASS4_V3.md`
(motivated by `results_exp6/SLOPE_WIND_ROOT_CAUSE_ANALYSIS.md`) while keeping frozen
`src/pass4.py` (v2) and `src/pass4_memory.py` completely untouched:

  1. Decoupled front-arrival propagation: `evaluate_pass4_v3_point` and `PASS4V3Config`
     contain NO internal advection logic (`wind_mps` is never applied to front distance
     inside the local standoff evaluator). Raw-sighting replays run the standalone
     `propagate_fire_front_upstream` step once before calling `evaluate_pass4_v3_point`.
  2. Strictly unadvected `DEBRIS_POST`: post-front debris triggers solely on unadvected
     physical fire contact (`dist_raw - rad_raw <= debris_impact_margin_m`), never on
     upstream-propagated ellipse reach.
  3. Removed dead `conv_reach` branch in `d_therm`: Campbell-Butler (2022) Table 1
     Delta in [0.8, 10.0] already integrates convective and radiative slope-wind
     enlargement (Butler 2014 p. 2; Campbell et al. 2022 p. 3). `eff_slope > 30%`
     or `delta >= 3.0` is retained strictly as the diagnostic `HEAT_CONV` vs
     `HEAT_RAD` mechanism label.

All inherited constants, provenance tags (`SOURCED` vs `UNSOURCED`), `PASS4Evaluation`
return schema, `evaluate_corridor_tcp`, and `HazardMemory` are reused directly from
`src/pass4.py` and `src/pass4_memory.py`.
"""
from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

from .korean_fuel_physics import DEFAULT_FLAME_TEMP_K, FLAME_TEMP_HIGH_K
from .pass4 import (
    BACK_SPREAD_RATIO,
    CAMPBELL_BUTLER_2022_DELTA,
    DEBRIS_CLEARANCE_S,
    DEBRIS_IMPACT_MARGIN_M,
    DEBRIS_P_PASSABLE_RANGE,
    DIRECT_IMPINGEMENT_LF_MULT,
    ENG_DEBRIS_SPEED_FACTOR,
    FLAMING_BURNOUT_MIN_REL,
    FLAMING_PEAK_FRAC,
    FLAMING_RESIDENCE_S,
    FLANK_SPREAD_RATIO,
    HAZARD_LATCH_P_THRESHOLD,
    HUMAN_REVIEW_PROB_BAND,
    LOGISTIC_SCALE_FLUX,
    LOGISTIC_SCALE_SSD,
    LOGISTIC_SCALE_VIS,
    MIN_HEAD_SPREAD_MPS,
    P_PASSABLE_BLOCK_THRESHOLD,
    Q_CRIT_KW_M2,
    SMOKE_BASE_EMISSION_G_S,
    TELEMETRY_TIMEOUT_S,
    THERMAL_SSD_MULT,
    UNCONFIRMED_CLEARANCE_P_CAP,
    UNOBSERVED_P_PASSABLE,
    UPHILL_CONVECTIVE_SLOPE_PCT,
    VAN_DEBRIS_SPEED_FACTOR,
    VIS_CRIT_M,
    WIND_SPREAD_RULE_FRAC,
    HazardMechanism,
    HazardMemory,
    PASS4Config,
    PASS4Evaluation,
    PassabilityStatus,
    SegmentHazardRecord,
    VehicleClass,
    _sigmoid,
    _sigmoid_vec,
    campbell_butler_delta,
    campbell_butler_delta_vec,
    evaluate_corridor_tcp,
    finite_flame_emissivity,
    flaming_burnout_multiplier,
    gaussian_puff_visibility_m,
    regime_flame_length_m,
    regime_flame_length_vec,
    smoke_speed_factor,
    solid_flame_radiant_flux_vec,
    wind_from_deg_to_downwind_unit,
)

VALID_UPSTREAM_MODES = frozenset({"none", "isotropic", "wind_ellipse"})
UPSTREAM_DEFAULT_HORIZON_S = 5400.0  # UNSOURCED; inherited 90-min cap (only applies if use_burnout=False)

# Opt-in G4 physical radiant-heat thresholds & tilted-wide geometry constants
# (disabled by default in PASS4V3Config to preserve frozen v3 behavior bit-for-bit)
Q_CRIT_G4_PHYSICAL_KW_M2: dict[VehicleClass, float] = {
    VehicleClass.CIV: 2.5,   # kW/m^2 | SOURCED: ISO 13571 / NFPA 502 human skin tenability limit
    VehicleClass.VAN: 7.0,   # kW/m^2 | SOURCED: Cohen & Butler (1998, Table 1 p. 84) firefighter PPE limit
    VehicleClass.ENG: 12.5,  # kW/m^2 | SOURCED: AS 3959:2018 BAL-12.5 glass-cracking / ignition limit
}
G4_ASYMMETRIC_AVOID_P_THRESHOLD = 0.70  # UNSOURCED: opt-in risk-averse avoidance band [0.50, 0.70)
G4_WIDE_FLAME_MIN_WIDTH_M = 100.0       # m | SOURCED basis: AS 3959:2018 100 m standard flame width
G4_WIDE_FLAME_LF_MULT = 5.0             # x L_f | UNSOURCED: wide-front scaling floor
G4_MAX_TILT_DEG = 45.0                  # deg | SOURCED basis: AS 3959 / Rossi et al. (2011) tilt envelope


def tilted_wide_radiant_flux_vec(
    distance_m: np.ndarray,
    flame_length_m: np.ndarray,
    front_width_m: np.ndarray,
    tilt_deg: np.ndarray,
    flame_temp_k: float = DEFAULT_FLAME_TEMP_K,
    emissivity: float = 1.0,
    receiver_height_m: float = 1.5,
) -> np.ndarray:
    """AS 3959 / Rossi et al. (2011) wind-tilted solid-flame radiant heat flux (kW/m^2).

    Evaluates the vertical sheet, the wind-tilted sheet at `tilt_deg`, and the AS 3959
    worst-case tilt angle maximizing view factor for downwind receivers (`tilt_deg > 0`),
    returning their elementwise maximum so flux is strictly >= vertical planar flux.
    """
    d = np.asarray(distance_m, dtype=float)
    lf = np.asarray(flame_length_m, dtype=float)
    wf = np.asarray(front_width_m, dtype=float)
    tilt = np.asarray(tilt_deg, dtype=float)

    q_vert = solid_flame_radiant_flux_vec(
        distance_m=d,
        flame_length_m=lf,
        front_width_m=wf,
        flame_temp_k=flame_temp_k,
        emissivity=emissivity,
        receiver_height_m=receiver_height_m,
    )
    rad = np.radians(np.clip(tilt, 0.0, 60.0))
    d_eff = np.maximum(1.0, d - 0.5 * lf * np.sin(rad))
    lf_eff = np.maximum(0.5, lf * np.cos(rad))
    q_tilt = solid_flame_radiant_flux_vec(
        distance_m=d_eff,
        flame_length_m=lf_eff,
        front_width_m=wf,
        flame_temp_k=flame_temp_k,
        emissivity=emissivity,
        receiver_height_m=receiver_height_m,
    )
    rad_wc = np.minimum(np.radians(G4_MAX_TILT_DEG), np.arctan2(lf, 2.0 * np.maximum(1.0, d)))
    rad_wc = np.where(tilt > 0.0, np.maximum(rad, rad_wc), 0.0)
    d_wc = np.maximum(1.0, d - 0.5 * lf * np.sin(rad_wc))
    lf_wc = np.maximum(0.5, lf * np.cos(rad_wc))
    q_wc = solid_flame_radiant_flux_vec(
        distance_m=d_wc,
        flame_length_m=lf_wc,
        front_width_m=wf,
        flame_temp_k=flame_temp_k,
        emissivity=emissivity,
        receiver_height_m=receiver_height_m,
    )
    return np.maximum(q_vert, np.maximum(q_tilt, q_wc))


# ---------------------------------------------------------------------------
# 1. Exact Vectorized Point-to-Filled-Ellipse Euclidean Distance & Normal
# ---------------------------------------------------------------------------

def point_to_ellipses_distance_and_normal(
    road_xy: tuple[float, float],
    centers_xy: np.ndarray,
    semi_major_m: np.ndarray,
    semi_minor_m: np.ndarray,
    axis_unit_xy: np.ndarray,
    fallback_xy: np.ndarray,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Exact shortest Euclidean distance from `road_xy` to each filled 2-D ellipse.

    Each ellipse `i` is centered at `centers_xy[i]` with semi-major axis `semi_major_m[i]`
    aligned along unit vector `axis_unit_xy[i]` and semi-minor axis `semi_minor_m[i]`
    perpendicular to it (`semi_major_m >= semi_minor_m >= 0`).

    Returns `(dist_m, nx, ny)` where `(nx, ny)` is the outward unit vector from the
    closest boundary point to `road_xy` when strictly outside, or the unit vector from
    `fallback_xy[i]` to `road_xy` (with `max(r, 1.0)` guard) when inside/on the boundary.
    """
    n = len(semi_major_m)
    if n == 0:
        empty = np.zeros((0,), dtype=float)
        return empty, empty.copy(), empty.copy()

    x = float(road_xy[0])
    y = float(road_xy[1])
    rx = x - centers_xy[:, 0]
    ry = y - centers_xy[:, 1]
    ux = axis_unit_xy[:, 0]
    uy = axis_unit_xy[:, 1]
    a = np.asarray(semi_major_m, dtype=float)
    b = np.asarray(semi_minor_m, dtype=float)

    # Fallback radial vector from raw observation (used when road lies inside/on boundary)
    frx = x - fallback_xy[:, 0]
    fry = y - fallback_xy[:, 1]
    fr_safe = np.maximum(np.hypot(frx, fry), 1.0)
    nx = frx / fr_safe
    ny = fry / fr_safe
    dist_out = np.zeros(n, dtype=float)

    is_circle = np.abs(a - b) <= 1.0e-9
    if np.any(is_circle):
        r_c = np.hypot(rx[is_circle], ry[is_circle])
        a_c = a[is_circle]
        d_c = np.maximum(0.0, r_c - a_c)
        dist_out[is_circle] = d_c
        out_c = d_c > 0.0
        if np.any(out_c):
            idx_c = np.flatnonzero(is_circle)[out_c]
            safe_r = np.maximum(r_c[out_c], 1.0e-12)
            nx[idx_c] = rx[idx_c] / safe_r
            ny[idx_c] = ry[idx_c] / safe_r

    if np.all(is_circle):
        return dist_out, nx, ny

    idx_el = np.flatnonzero(~is_circle)
    ae = a[idx_el]
    be = b[idx_el]
    rxe = rx[idx_el]
    rye = ry[idx_el]
    uxe = ux[idx_el]
    uye = uy[idx_el]

    p = rxe * uxe + rye * uye
    q = -rxe * uye + rye * uxe

    # Degenerate zero-width segment (b <= 1e-12 < a)
    deg = be <= 1.0e-12
    if np.any(deg):
        id_d = idx_el[deg]
        cx_l = np.clip(p[deg], -ae[deg], ae[deg])
        dx_l = p[deg] - cx_l
        dy_l = q[deg]
        dd = np.hypot(dx_l, dy_l)
        dist_out[id_d] = dd
        out_d = dd > 0.0
        if np.any(out_d):
            id_do = id_d[out_d]
            sd = np.maximum(dd[out_d], 1.0e-12)
            nxl = dx_l[out_d] / sd
            nyl = dy_l[out_d] / sd
            nx[id_do] = nxl * ux[id_do] - nyl * uy[id_do]
            ny[id_do] = nxl * uy[id_do] + nyl * ux[id_do]

    reg = ~deg
    if not np.any(reg):
        return dist_out, nx, ny

    id_r = idx_el[reg]
    e0 = ae[reg]
    e1 = be[reg]
    pr = p[reg]
    qr = q[reg]

    z0 = np.abs(pr) / e0
    z1 = np.abs(qr) / e1
    outside = (z0 * z0 + z1 * z1) > (1.0 + 1.0e-15)
    if not np.any(outside):
        return dist_out, nx, ny

    id_o = id_r[outside]
    e0 = e0[outside]
    e1 = e1[outside]
    po = pr[outside]
    qo = qr[outside]
    z0 = z0[outside]
    z1 = z1[outside]

    # Exact dimensionless Eberly secular equation on tau in [0, hypot(r_sq*z0, z1)]:
    #   G(tau) = (r_sq * z0 / (tau + r_sq))^2 + (z1 / (tau + 1))^2 - 1 = 0
    # G(0) = z0^2 + z1^2 - 1 > 0, G(hi) < 0, strictly decreasing and convex on [0, hi].
    r_sq = (e0 / e1) ** 2
    rz0 = r_sq * z0
    rz0_sq = rz0 * rz0
    z1_sq = z1 * z1

    lo = np.zeros_like(z0)
    hi = np.hypot(rz0, z1)
    tau = np.maximum(0.0, hi - r_sq)
    for _ in range(60):
        d0 = tau + r_sq
        d1 = tau + 1.0
        t0 = rz0 / d0
        t1 = z1 / d1
        g = t0 * t0 + t1 * t1 - 1.0
        lo = np.where(g > 0.0, tau, lo)
        hi = np.where(g < 0.0, tau, hi)
        if np.max(np.abs(g)) <= 1.0e-12 or np.max((hi - lo) / (1.0 + tau)) <= 1.0e-12:
            break
        gp = -2.0 * (rz0_sq / (d0 * d0 * d0) + z1_sq / (d1 * d1 * d1))
        cand = tau - g / np.minimum(gp, -1.0e-30)
        tau = np.where((cand > lo) & (cand < hi), cand, 0.5 * (lo + hi))

    x0_l = np.sign(po) * e0 * (rz0 / (tau + r_sq))
    x1_l = np.sign(qo) * e1 * (z1 / (tau + 1.0))
    # Preserve exact 0 when po == 0 or qo == 0
    x0_l = np.where(po == 0.0, 0.0, x0_l)
    x1_l = np.where(qo == 0.0, 0.0, x1_l)

    dx_l = po - x0_l
    dy_l = qo - x1_l
    dd = np.hypot(dx_l, dy_l)
    dist_out[id_o] = dd
    sd = np.maximum(dd, 1.0e-12)
    nxl = dx_l / sd
    nyl = dy_l / sd
    nx[id_o] = nxl * ux[id_o] - nyl * uy[id_o]
    ny[id_o] = nxl * uy[id_o] + nyl * ux[id_o]
    return dist_out, nx, ny


# ---------------------------------------------------------------------------
# 2. Standalone Upstream Fire-Front Representation & Propagation
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class UpstreamFront:
    """Propagated (or raw) causal fire-front geometry paired with unadvected raw observations.

    The propagated ellipse arrays `(centers_xy, semi_major_m, semi_minor_m, axis_unit_xy)`
    are used strictly for thermal standoff distance; `DEBRIS_POST` burnover impact and
    smoke emission anchors always read the preserved unadvected `raw_fire_*` arrays.
    """
    mode: str
    t_eval_s: float
    centers_xy: np.ndarray
    semi_major_m: np.ndarray
    semi_minor_m: np.ndarray
    axis_unit_xy: np.ndarray
    raw_fire_xy: np.ndarray
    raw_fire_t_s: np.ndarray
    raw_fire_radius_m: np.ndarray
    raw_fire_elev_m: np.ndarray | None = None

    @property
    def n_sources(self) -> int:
        return int(self.raw_fire_t_s.size)

    @classmethod
    def empty(cls, t_eval_s: float, mode: str = "none") -> "UpstreamFront":
        z2 = np.zeros((0, 2), dtype=float)
        z1 = np.zeros((0,), dtype=float)
        return cls(
            mode=mode,
            t_eval_s=float(t_eval_s),
            centers_xy=z2,
            semi_major_m=z1,
            semi_minor_m=z1.copy(),
            axis_unit_xy=z2.copy(),
            raw_fire_xy=z2.copy(),
            raw_fire_t_s=z1.copy(),
            raw_fire_radius_m=z1.copy(),
            raw_fire_elev_m=None,
        )

    def distance_and_normal(
        self,
        road_xy: tuple[float, float],
        mask: np.ndarray | None = None,
    ) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        if mask is None:
            return point_to_ellipses_distance_and_normal(
                road_xy,
                self.centers_xy,
                self.semi_major_m,
                self.semi_minor_m,
                self.axis_unit_xy,
                self.raw_fire_xy,
            )
        return point_to_ellipses_distance_and_normal(
            road_xy,
            self.centers_xy[mask],
            self.semi_major_m[mask],
            self.semi_minor_m[mask],
            self.axis_unit_xy[mask],
            self.raw_fire_xy[mask],
        )


def propagate_fire_front_upstream(
    fire_xy: np.ndarray,
    fire_t_s: np.ndarray,
    t_eval_s: float,
    *,
    mode: str = "none",
    fire_radius_m: np.ndarray | None = None,
    fire_elev_m: np.ndarray | None = None,
    wind_mps: float = 0.0,
    wind_from_deg: float = 270.0,
    iso_speed_mps: float = MIN_HEAD_SPREAD_MPS,
    flank_ratio: float = FLANK_SPREAD_RATIO,
    back_ratio: float = BACK_SPREAD_RATIO,
    flaming_residence_s: float = FLAMING_RESIDENCE_S,
    use_burnout: bool = True,
    max_horizon_s: float = UPSTREAM_DEFAULT_HORIZON_S,
) -> UpstreamFront:
    """Standalone upstream spread-rate/perimeter step (strictly separate from PASS-4 v3).

    Filters strictly to causal observations (`fire_t_s <= t_eval_s`) and constructs an
    `UpstreamFront` while preserving unadvected `raw_fire_*` coordinates and radii.
    """
    if mode not in VALID_UPSTREAM_MODES:
        raise ValueError(f"Unknown upstream mode={mode!r}; expected one of {sorted(VALID_UPSTREAM_MODES)}")

    t_eval = float(t_eval_s)
    ft_arr = np.asarray(fire_t_s, dtype=float)
    if ft_arr.size == 0:
        return UpstreamFront.empty(t_eval, mode=mode)

    causal = ft_arr <= t_eval
    if not np.any(causal):
        return UpstreamFront.empty(t_eval, mode=mode)

    f_xy = np.asarray(fire_xy, dtype=float)[causal]
    f_t = ft_arr[causal]
    n = len(f_t)
    f_rad = (
        np.full(n, 187.5, dtype=float)
        if fire_radius_m is None
        else np.maximum(0.0, np.asarray(fire_radius_m, dtype=float)[causal])
    )
    f_elev = None if fire_elev_m is None else np.asarray(fire_elev_m, dtype=float)[causal]

    ages_s = np.maximum(0.0, t_eval - f_t)
    cap_s = min(float(flaming_residence_s), float(max_horizon_s)) if use_burnout else float(max_horizon_s)
    dt = np.minimum(ages_s, max(0.0, cap_s))

    if mode == "none":
        centers = f_xy.copy()
        a = f_rad.copy()
        b = f_rad.copy()
        axis = np.zeros((n, 2), dtype=float)
        axis[:, 0] = 1.0
    elif mode == "isotropic":
        v_iso = max(0.0, float(iso_speed_mps))
        centers = f_xy.copy()
        a = f_rad + v_iso * dt
        b = a.copy()
        axis = np.zeros((n, 2), dtype=float)
        axis[:, 0] = 1.0
    else:
        # Decoupled Cruz & Alexander (2019) 10%-wind ellipse (true shifted filled ellipse)
        ux, uy = wind_from_deg_to_downwind_unit(wind_from_deg)
        v_head = max(MIN_HEAD_SPREAD_MPS, WIND_SPREAD_RULE_FRAC * max(0.0, float(wind_mps)))
        v_flank = max(0.0, float(flank_ratio)) * v_head
        v_back = max(0.0, float(back_ratio)) * v_head

        shift = 0.5 * (v_head - v_back) * dt
        centers = np.empty_like(f_xy)
        centers[:, 0] = f_xy[:, 0] + shift * ux
        centers[:, 1] = f_xy[:, 1] + shift * uy
        a_raw = f_rad + 0.5 * (v_head + v_back) * dt
        b_raw = f_rad + v_flank * dt

        axis = np.empty((n, 2), dtype=float)
        swap = b_raw > a_raw
        a = np.where(swap, b_raw, a_raw)
        b = np.where(swap, a_raw, b_raw)
        axis[:, 0] = np.where(swap, -uy, ux)
        axis[:, 1] = np.where(swap, ux, uy)

    return UpstreamFront(
        mode=mode,
        t_eval_s=t_eval,
        centers_xy=centers,
        semi_major_m=a,
        semi_minor_m=b,
        axis_unit_xy=axis,
        raw_fire_xy=f_xy,
        raw_fire_t_s=f_t,
        raw_fire_radius_m=f_rad,
        raw_fire_elev_m=f_elev,
    )


# ---------------------------------------------------------------------------
# 3. PASS-4 v3 Configuration & Local Standoff Evaluator (Zero Advection)
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class PASS4V3Config:
    """Frozen PASS-4 v3 local standoff configuration (zero internal advection options)."""
    vh_default_m: float = 15.0
    flame_depth_m: float = 4.0
    byram_intensity_kw_m: float = 12000.0
    is_crown_fire: bool = True
    burn_condition: str = "extreme"
    flaming_residence_s: float = FLAMING_RESIDENCE_S
    flaming_peak_frac: float = FLAMING_PEAK_FRAC
    flaming_burnout_min_rel: float = FLAMING_BURNOUT_MIN_REL
    debris_clearance_s: float = DEBRIS_CLEARANCE_S
    debris_impact_margin_m: float = DEBRIS_IMPACT_MARGIN_M
    smoke_emission_g_s: float = SMOKE_BASE_EMISSION_G_S
    p_passable_block_threshold: float = P_PASSABLE_BLOCK_THRESHOLD
    telemetry_timeout_s: float = TELEMETRY_TIMEOUT_S
    unobserved_p_passable: float = UNOBSERVED_P_PASSABLE
    human_review_prob_low: float = HUMAN_REVIEW_PROB_BAND[0]
    human_review_prob_high: float = HUMAN_REVIEW_PROB_BAND[1]
    hazard_latch_p_threshold: float = HAZARD_LATCH_P_THRESHOLD
    # Opt-in G4 physical radiant-heat & asymmetric avoidance controls (all off by default)
    q_crit_civ_kw_m2: float | None = None
    q_crit_van_kw_m2: float | None = None
    q_crit_eng_kw_m2: float | None = None
    use_tilted_wide_flame: bool = False
    p_passable_avoid_threshold: float = P_PASSABLE_BLOCK_THRESHOLD
    # Ablation switches (no internal advection flag)
    use_slope_wind: bool = True
    use_smoke: bool = True
    use_burnout: bool = True
    use_vehicle_classes: bool = True
    use_tcp_span: bool = True

    def __post_init__(self) -> None:
        qc_civ = self.q_crit_for(VehicleClass.CIV)
        qc_van = self.q_crit_for(VehicleClass.VAN)
        qc_eng = self.q_crit_for(VehicleClass.ENG)
        if not (0.0 < qc_civ <= qc_van <= qc_eng):
            raise ValueError(
                f"q_crit must satisfy 0 < CIV <= VAN <= ENG; got ({qc_civ}, {qc_van}, {qc_eng})"
            )
        if self.p_passable_avoid_threshold < self.p_passable_block_threshold:
            raise ValueError(
                f"p_passable_avoid_threshold ({self.p_passable_avoid_threshold}) "
                f"must be >= p_passable_block_threshold ({self.p_passable_block_threshold})"
            )

    def q_crit_for(self, vehicle_class: VehicleClass) -> float:
        """Return active radiant-heat critical threshold (kW/m^2) for `vehicle_class`."""
        if vehicle_class == VehicleClass.CIV and self.q_crit_civ_kw_m2 is not None:
            return float(self.q_crit_civ_kw_m2)
        if vehicle_class == VehicleClass.VAN and self.q_crit_van_kw_m2 is not None:
            return float(self.q_crit_van_kw_m2)
        if vehicle_class == VehicleClass.ENG and self.q_crit_eng_kw_m2 is not None:
            return float(self.q_crit_eng_kw_m2)
        return float(Q_CRIT_KW_M2[vehicle_class])

    @classmethod
    def g4_asymmetric_physical(cls, **overrides) -> "PASS4V3Config":
        """Opt-in G4 preset: physical Q_CRIT (2.5/7.0/12.5 kW/m^2), tilted-wide flame, and [0.50, 0.70) avoid band."""
        params = dict(
            q_crit_civ_kw_m2=Q_CRIT_G4_PHYSICAL_KW_M2[VehicleClass.CIV],
            q_crit_van_kw_m2=Q_CRIT_G4_PHYSICAL_KW_M2[VehicleClass.VAN],
            q_crit_eng_kw_m2=Q_CRIT_G4_PHYSICAL_KW_M2[VehicleClass.ENG],
            use_tilted_wide_flame=True,
            p_passable_avoid_threshold=G4_ASYMMETRIC_AVOID_P_THRESHOLD,
            human_review_prob_high=max(HUMAN_REVIEW_PROB_BAND[1], G4_ASYMMETRIC_AVOID_P_THRESHOLD),
        )
        params.update(overrides)
        return cls(**params)

    def to_v2_compat_config(self) -> PASS4Config:
        """Convert to a v2 PASS4Config with internal advection disabled (for typed callers)."""
        return PASS4Config(
            vh_default_m=self.vh_default_m,
            flame_depth_m=self.flame_depth_m,
            byram_intensity_kw_m=self.byram_intensity_kw_m,
            is_crown_fire=self.is_crown_fire,
            burn_condition=self.burn_condition,
            flaming_residence_s=self.flaming_residence_s,
            flaming_peak_frac=self.flaming_peak_frac,
            flaming_burnout_min_rel=self.flaming_burnout_min_rel,
            debris_clearance_s=self.debris_clearance_s,
            debris_impact_margin_m=self.debris_impact_margin_m,
            smoke_emission_g_s=self.smoke_emission_g_s,
            p_passable_block_threshold=self.p_passable_block_threshold,
            telemetry_timeout_s=self.telemetry_timeout_s,
            unobserved_p_passable=self.unobserved_p_passable,
            human_review_prob_low=self.human_review_prob_low,
            human_review_prob_high=self.human_review_prob_high,
            hazard_latch_p_threshold=self.hazard_latch_p_threshold,
            use_slope_wind=self.use_slope_wind,
            use_directional_advection=False,
            use_smoke=self.use_smoke,
            use_burnout=self.use_burnout,
            use_vehicle_classes=self.use_vehicle_classes,
            use_tcp_span=self.use_tcp_span,
        )


def compute_d_therm_v3(
    ssd_eff_m: np.ndarray | float,
    flame_length_m: np.ndarray | float,
    vehicle_class: VehicleClass,
) -> np.ndarray:
    """PASS-4 v3 thermal separation distance (dead 2.5*L_f convective branch removed)."""
    d_impinge = DIRECT_IMPINGEMENT_LF_MULT * np.asarray(flame_length_m, dtype=float)
    d_ssd = np.asarray(ssd_eff_m, dtype=float) * THERMAL_SSD_MULT[vehicle_class]
    return np.maximum(d_impinge, d_ssd)


def _unobserved_eval_v3(
    vehicle_class: VehicleClass,
    cfg: PASS4V3Config,
    telemetry_age_s: float | None = None,
) -> PASS4Evaluation:
    p_unobs = min(1.0, max(0.0, float(cfg.unobserved_p_passable)))
    return PASS4Evaluation(
        vehicle_class=vehicle_class,
        blocked=True,
        status=PassabilityStatus.UNKNOWN_UNOBSERVED,
        dominant_mechanism=HazardMechanism.TELEMETRY_GAP,
        speed_factor=0.0,
        p_passable=p_unobs,
        p_blocked=1.0 - p_unobs,
        telemetry_observed=False,
        requires_human_review=True,
        delta_cb2022=1.0,
        radiant_flux_kw_m2=0.0,
        visibility_m=10000.0,
        min_front_dist_m=float("inf"),
        active_sources_count=0,
        p_thermal=p_unobs,
        p_smoke=p_unobs,
        p_debris=p_unobs,
        latest_impact_source_t_s=None,
        telemetry_age_s=telemetry_age_s,
    )


def evaluate_pass4_v3_point(
    road_xy: tuple[float, float],
    t_eval_s: float,
    front: UpstreamFront,
    *,
    wind_mps: float,
    wind_from_deg: float,
    vehicle_class: VehicleClass = VehicleClass.CIV,
    road_elev_m: float | None = None,
    road_slope_pct: float = 0.0,
    telemetry_last_update_s: float | None = None,
    telemetry_alive: bool = True,
    cfg: PASS4V3Config = PASS4V3Config(),
) -> PASS4Evaluation:
    """Pure local standoff evaluator against a pre-supplied `UpstreamFront`.

    Never propagates or advects the fire front: `front_dist` comes solely from `front`,
    `DEBRIS_POST` triggers solely on unadvected physical fire contact, and `d_therm`
    omits the mathematically dead 2.5 * L_f convective branch.
    """
    eff_cls = vehicle_class if cfg.use_vehicle_classes else VehicleClass.CIV
    t_eval = float(t_eval_s)

    # Strict causality and timestamp guards
    telemetry_age_s: float | None = None
    if telemetry_last_update_s is not None:
        telemetry_age_s = t_eval - float(telemetry_last_update_s)
        if telemetry_age_s < -1.0e-6:
            raise ValueError(
                f"Non-causal telemetry_last_update_s={telemetry_last_update_s} > t_eval_s={t_eval}"
            )
        telemetry_age_s = max(0.0, telemetry_age_s)

    if abs(float(front.t_eval_s) - t_eval) > 1.0e-6:
        raise ValueError(
            f"UpstreamFront timestamp mismatch: front.t_eval_s={front.t_eval_s} != t_eval_s={t_eval}"
        )
    if front.n_sources > 0 and np.any(front.raw_fire_t_s > t_eval + 1.0e-9):
        raise ValueError("Non-causal UpstreamFront contains raw_fire_t_s > t_eval_s")

    # Conservative missing / dead / stale telemetry guard (never silent OPEN)
    if not telemetry_alive:
        return _unobserved_eval_v3(vehicle_class, cfg, telemetry_age_s=telemetry_age_s)
    if telemetry_age_s is not None and telemetry_age_s > cfg.telemetry_timeout_s:
        return _unobserved_eval_v3(vehicle_class, cfg, telemetry_age_s=telemetry_age_s)
    if front.n_sources == 0:
        return _unobserved_eval_v3(vehicle_class, cfg, telemetry_age_s=telemetry_age_s)

    f_xy = front.raw_fire_xy
    f_t = front.raw_fire_t_s
    f_rad = front.raw_fire_radius_m
    f_elev = front.raw_fire_elev_m

    ages_s = np.maximum(0.0, t_eval - f_t)
    tau_res = float(cfg.flaming_residence_s)
    phi_all = flaming_burnout_multiplier(ages_s, cfg)  # type: ignore[arg-type]
    active_mask = (ages_s <= tau_res) if cfg.use_burnout else np.ones(len(f_t), dtype=bool)

    ux, uy = wind_from_deg_to_downwind_unit(wind_from_deg)
    rx_raw = float(road_xy[0]) - f_xy[:, 0]
    ry_raw = float(road_xy[1]) - f_xy[:, 1]
    dist_raw = np.hypot(rx_raw, ry_raw)

    n_active = int(np.sum(active_mask))
    p_thermal = 1.0
    p_smoke = 1.0
    hard_thermal_block = False
    thermal_mech = HazardMechanism.NONE
    max_delta = 1.0
    max_q_rad = 0.0
    min_active_front_dist = float("inf")
    vis_m = 10000.0
    latest_impact_t: float | None = None

    w_loc = max(0.0, float(wind_mps))
    is_crown_now = cfg.is_crown_fire and (w_loc >= 4.5)
    eps_f = finite_flame_emissivity(cfg.flame_depth_m)
    t_flame = FLAME_TEMP_HIGH_K if (cfg.is_crown_fire and w_loc >= 8.9) else DEFAULT_FLAME_TEMP_K

    if n_active > 0:
        d_raw_act = dist_raw[active_mask]
        fd_act, norm_x, norm_y = front.distance_and_normal(road_xy, mask=active_mask)
        cos_act = norm_x * ux + norm_y * uy

        phi_act = phi_all[active_mask]
        ft_act = f_t[active_mask]
        rad_act = f_rad[active_mask]

        ib_act = cfg.byram_intensity_kw_m * phi_act
        lf_act = regime_flame_length_vec(ib_act, is_crown_now)
        if cfg.use_tilted_wide_flame:
            wf_act = np.maximum(G4_WIDE_FLAME_MIN_WIDTH_M, G4_WIDE_FLAME_LF_MULT * lf_act)
        else:
            wf_act = np.maximum(20.0, 3.5 * lf_act)

        eff_wind_act = w_loc * np.maximum(0.0, cos_act)
        if cfg.use_slope_wind:
            if road_elev_m is not None and f_elev is not None:
                dz = float(road_elev_m) - f_elev[active_mask]
                path_slope = np.where(dz > 0.0, 100.0 * dz / np.maximum(d_raw_act, 30.0), 0.0)
                eff_slope = np.where(dz >= 0.0, np.maximum(road_slope_pct, path_slope), 0.0)
            else:
                eff_slope = np.where(cos_act > 0.0, max(0.0, float(road_slope_pct)), 0.0)
            deltas = campbell_butler_delta_vec(eff_slope, eff_wind_act, cfg.burn_condition)
        else:
            eff_slope = np.zeros_like(d_raw_act)
            deltas = np.ones_like(d_raw_act)

        if cfg.use_tilted_wide_flame:
            tilt_deg = np.where(cos_act > 0.0, np.minimum(G4_MAX_TILT_DEG, 2.0 * eff_wind_act), 0.0)
            q_rad_act = tilted_wide_radiant_flux_vec(
                distance_m=np.maximum(1.0, fd_act),
                flame_length_m=lf_act,
                front_width_m=wf_act,
                tilt_deg=tilt_deg,
                flame_temp_k=t_flame,
                emissivity=eps_f,
            )
        else:
            q_rad_act = solid_flame_radiant_flux_vec(
                distance_m=np.maximum(1.0, fd_act),
                flame_length_m=lf_act,
                front_width_m=wf_act,
                flame_temp_k=t_flame,
                emissivity=eps_f,
            )
        q_eff_act = q_rad_act * np.maximum(1.0, deltas / 1.5) if cfg.use_slope_wind else q_rad_act

        ssd_eff = 8.0 * cfg.vh_default_m * deltas * np.sqrt(phi_act)
        d_therm = compute_d_therm_v3(ssd_eff, lf_act, eff_cls)

        q_crit_eff = cfg.q_crit_for(eff_cls)
        z_ssd = LOGISTIC_SCALE_SSD * (fd_act - d_therm) / np.maximum(25.0, d_therm)
        z_flux = LOGISTIC_SCALE_FLUX * np.log(q_crit_eff / np.maximum(1.0e-3, q_eff_act))
        z_therm = np.minimum(z_ssd, z_flux)
        p_therm_vec = _sigmoid_vec(z_therm)

        worst_i = int(np.argmin(z_therm))
        p_thermal = float(p_therm_vec[worst_i])
        min_active_front_dist = float(fd_act[worst_i])
        max_delta = float(deltas[worst_i])
        max_q_rad = float(q_rad_act[worst_i])

        if z_therm[worst_i] <= 0.0:
            hard_thermal_block = True
            # Label-only convective tag (Delta already integrates slope-wind enlargement)
            if eff_slope[worst_i] > UPHILL_CONVECTIVE_SLOPE_PCT or max_delta >= 3.0:
                thermal_mech = HazardMechanism.HEAT_CONV
            else:
                thermal_mech = HazardMechanism.HEAT_RAD

        # Class-independent CIV reference clock for HazardMemory compatibility
        q_crit_civ = cfg.q_crit_for(VehicleClass.CIV)
        d_therm_ref = compute_d_therm_v3(ssd_eff, lf_act, VehicleClass.CIV)
        z_ssd_ref = LOGISTIC_SCALE_SSD * (fd_act - d_therm_ref) / np.maximum(25.0, d_therm_ref)
        z_flux_ref = LOGISTIC_SCALE_FLUX * np.log(q_crit_civ / np.maximum(1.0e-3, q_eff_act))
        p_therm_ref = _sigmoid_vec(np.minimum(z_ssd_ref, z_flux_ref))
        therm_impact_mask = p_therm_ref < cfg.hazard_latch_p_threshold
        if np.any(therm_impact_mask):
            t_therm_max = float(np.max(ft_act[therm_impact_mask]))
            latest_impact_t = t_therm_max if latest_impact_t is None else max(latest_impact_t, t_therm_max)

        # Mechanism (b): Downwind Gaussian-puff smoke anchored on raw active fire observations
        if cfg.use_smoke:
            rx_a = rx_raw[active_mask]
            ry_a = ry_raw[active_mask]
            along_act = rx_a * ux + ry_a * uy
            cross_act = np.abs(-rx_a * uy + ry_a * ux)
            vis_m = gaussian_puff_visibility_m(
                along_wind_m=along_act,
                cross_wind_m=cross_act,
                wind_mps=w_loc,
                emission_g_s=cfg.smoke_emission_g_s,
                source_radii_m=rad_act,
                source_intensity_scale=phi_act,
            )
            z_vis = LOGISTIC_SCALE_VIS * math.log(max(1.0, vis_m) / VIS_CRIT_M[eff_cls])
            p_smoke = _sigmoid(z_vis)
            z_vis_ref = LOGISTIC_SCALE_VIS * math.log(max(1.0, vis_m) / VIS_CRIT_M[VehicleClass.CIV])
            if _sigmoid(z_vis_ref) < cfg.hazard_latch_p_threshold:
                downwind_smoke = (along_act > -rad_act) & (along_act <= 15000.0) & (phi_act > 0.0)
                if np.any(downwind_smoke):
                    t_smk_max = float(np.max(ft_act[downwind_smoke]))
                    latest_impact_t = t_smk_max if latest_impact_t is None else max(latest_impact_t, t_smk_max)

    hard_smoke_block = cfg.use_smoke and (vis_m < VIS_CRIT_M[eff_cls])

    # Mechanism (c): Strictly unadvected physical fire contact for DEBRIS_POST
    p_debris = 1.0
    in_post_front_debris = False
    if cfg.use_burnout:
        burned_here = (dist_raw - f_rad) <= cfg.debris_impact_margin_m
        if np.any(burned_here):
            most_recent_burn_age = float(np.min(ages_s[burned_here]))
            t_burn_max = float(np.max(f_t[burned_here]))
            if most_recent_burn_age <= tau_res + cfg.debris_clearance_s:
                u = min(1.0, max(0.0, (most_recent_burn_age - tau_res) / max(1.0, cfg.debris_clearance_s)))
                p0, p1 = DEBRIS_P_PASSABLE_RANGE[eff_cls]
                p_debris = float(p0 + (p1 - p0) * u)
                if most_recent_burn_age > tau_res:
                    in_post_front_debris = True
                latest_impact_t = t_burn_max if latest_impact_t is None else max(latest_impact_t, t_burn_max)

    p_passable = min(1.0, max(0.0, float(p_thermal * p_smoke * p_debris)))
    p_blocked = 1.0 - p_passable

    hard_debris_block = in_post_front_debris and (eff_cls == VehicleClass.CIV)
    blocked = bool(
        hard_thermal_block
        or hard_smoke_block
        or hard_debris_block
        or (p_passable < cfg.p_passable_block_threshold)
    )

    if hard_thermal_block:
        status = PassabilityStatus.BLOCKED
        dom_mech = thermal_mech
        spd = 0.0
    elif hard_smoke_block:
        status = PassabilityStatus.BLOCKED
        dom_mech = HazardMechanism.SMOKE_VIS
        spd = 0.0
    elif hard_debris_block:
        status = PassabilityStatus.POST_FRONT_DEBRIS
        dom_mech = HazardMechanism.DEBRIS_POST
        spd = 0.0
    elif blocked:
        status = PassabilityStatus.BLOCKED
        min_comp = min(p_thermal, p_smoke, p_debris)
        if p_thermal == min_comp:
            dom_mech = HazardMechanism.HEAT_CONV if max_delta >= 3.0 else HazardMechanism.HEAT_RAD
        elif p_smoke == min_comp:
            dom_mech = HazardMechanism.SMOKE_VIS
        else:
            dom_mech = HazardMechanism.DEBRIS_POST
        spd = 0.0
    elif in_post_front_debris:
        status = PassabilityStatus.POST_FRONT_DEBRIS
        dom_mech = HazardMechanism.DEBRIS_POST
        spd_deb = VAN_DEBRIS_SPEED_FACTOR if eff_cls == VehicleClass.VAN else ENG_DEBRIS_SPEED_FACTOR
        spd_vis = smoke_speed_factor(vis_m, VIS_CRIT_M[eff_cls]) if cfg.use_smoke else 1.0
        spd = round(min(spd_deb, spd_vis), 3)
    else:
        spd_raw = smoke_speed_factor(vis_m, VIS_CRIT_M[eff_cls]) if cfg.use_smoke else 1.0
        status = PassabilityStatus.DEGRADED_SPEED if spd_raw < 0.99 else PassabilityStatus.OPEN
        dom_mech = HazardMechanism.SMOKE_VIS if spd_raw < 0.99 else HazardMechanism.NONE
        spd = round(spd_raw, 3)

    in_review_band = cfg.human_review_prob_low <= p_passable <= cfg.human_review_prob_high
    in_avoid_band = (not blocked) and (p_passable < cfg.p_passable_avoid_threshold)
    requires_human_review = bool(in_review_band or in_avoid_band)

    return PASS4Evaluation(
        vehicle_class=vehicle_class,
        blocked=blocked,
        status=status,
        dominant_mechanism=dom_mech,
        speed_factor=spd,
        p_passable=p_passable,
        p_blocked=p_blocked,
        telemetry_observed=True,
        requires_human_review=requires_human_review,
        delta_cb2022=round(max_delta, 3),
        radiant_flux_kw_m2=round(max_q_rad, 3),
        visibility_m=round(vis_m, 1),
        min_front_dist_m=round(min_active_front_dist, 1) if math.isfinite(min_active_front_dist) else float("inf"),
        active_sources_count=n_active,
        p_thermal=p_thermal,
        p_smoke=p_smoke,
        p_debris=p_debris,
        latest_impact_source_t_s=latest_impact_t,
        telemetry_age_s=telemetry_age_s,
    )


def evaluate_pass4_v3_from_observations(
    road_xy: tuple[float, float],
    t_eval_s: float,
    fire_xy: np.ndarray,
    fire_t_s: np.ndarray,
    *,
    local_wind_mps: float,
    local_wind_from_deg: float,
    upstream_mode: str = "none",
    upstream_wind_mps: float | None = None,
    upstream_wind_from_deg: float | None = None,
    vehicle_class: VehicleClass = VehicleClass.CIV,
    road_elev_m: float | None = None,
    road_slope_pct: float = 0.0,
    fire_elev_m: np.ndarray | None = None,
    fire_radius_m: np.ndarray | None = None,
    telemetry_last_update_s: float | None = None,
    telemetry_alive: bool = True,
    cfg: PASS4V3Config = PASS4V3Config(),
) -> PASS4Evaluation:
    """Explicit two-step wrapper: propagate upstream front once, then evaluate local standoff."""
    front = propagate_fire_front_upstream(
        fire_xy=fire_xy,
        fire_t_s=fire_t_s,
        t_eval_s=t_eval_s,
        mode=upstream_mode,
        fire_radius_m=fire_radius_m,
        fire_elev_m=fire_elev_m,
        wind_mps=local_wind_mps if upstream_wind_mps is None else upstream_wind_mps,
        wind_from_deg=local_wind_from_deg if upstream_wind_from_deg is None else upstream_wind_from_deg,
        flaming_residence_s=cfg.flaming_residence_s,
        use_burnout=cfg.use_burnout,
    )
    return evaluate_pass4_v3_point(
        road_xy=road_xy,
        t_eval_s=t_eval_s,
        front=front,
        wind_mps=local_wind_mps,
        wind_from_deg=local_wind_from_deg,
        vehicle_class=vehicle_class,
        road_elev_m=road_elev_m,
        road_slope_pct=road_slope_pct,
        telemetry_last_update_s=telemetry_last_update_s,
        telemetry_alive=telemetry_alive,
        cfg=cfg,
    )


__all__ = [
    "BACK_SPREAD_RATIO",
    "CAMPBELL_BUTLER_2022_DELTA",
    "DEBRIS_CLEARANCE_S",
    "DEBRIS_IMPACT_MARGIN_M",
    "DEBRIS_P_PASSABLE_RANGE",
    "DIRECT_IMPINGEMENT_LF_MULT",
    "ENG_DEBRIS_SPEED_FACTOR",
    "FLAMING_BURNOUT_MIN_REL",
    "FLAMING_PEAK_FRAC",
    "FLAMING_RESIDENCE_S",
    "FLANK_SPREAD_RATIO",
    "G4_ASYMMETRIC_AVOID_P_THRESHOLD",
    "G4_MAX_TILT_DEG",
    "G4_WIDE_FLAME_LF_MULT",
    "G4_WIDE_FLAME_MIN_WIDTH_M",
    "MIN_HEAD_SPREAD_MPS",
    "P_PASSABLE_BLOCK_THRESHOLD",
    "PASS4V3Config",
    "Q_CRIT_G4_PHYSICAL_KW_M2",
    "Q_CRIT_KW_M2",
    "THERMAL_SSD_MULT",
    "UNCONFIRMED_CLEARANCE_P_CAP",
    "UNOBSERVED_P_PASSABLE",
    "UPHILL_CONVECTIVE_SLOPE_PCT",
    "UPSTREAM_DEFAULT_HORIZON_S",
    "VALID_UPSTREAM_MODES",
    "VAN_DEBRIS_SPEED_FACTOR",
    "VIS_CRIT_M",
    "WIND_SPREAD_RULE_FRAC",
    "HazardMechanism",
    "HazardMemory",
    "PASS4Config",
    "PASS4Evaluation",
    "PassabilityStatus",
    "SegmentHazardRecord",
    "UpstreamFront",
    "VehicleClass",
    "campbell_butler_delta",
    "campbell_butler_delta_vec",
    "compute_d_therm_v3",
    "evaluate_corridor_tcp",
    "evaluate_pass4_v3_from_observations",
    "evaluate_pass4_v3_point",
    "finite_flame_emissivity",
    "flaming_burnout_multiplier",
    "gaussian_puff_visibility_m",
    "point_to_ellipses_distance_and_normal",
    "propagate_fire_front_upstream",
    "regime_flame_length_m",
    "regime_flame_length_vec",
    "smoke_speed_factor",
    "solid_flame_radiant_flux_vec",
    "tilted_wide_radiant_flux_vec",
    "wind_from_deg_to_downwind_unit",
]
