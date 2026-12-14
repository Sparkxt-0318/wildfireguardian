"""PASS-4 v2: Probabilistic Multi-Mechanism Terrain-True Road-Passability Engine.

Replaces permanent binary cell-contact road blocking with four coupled physical
mechanisms evaluated across three vehicle classes, continuous probabilistic
traversability (`p_passable` in [0.0, 1.0]), conservative missing/stale telemetry
handling (`UNKNOWN_UNOBSERVED` / `TELEMETRY_GAP`), and spatial-temporal hazard
persistence under telemetry outages (`HazardMemory`).

Vehicle classes:
  - CIV: Unescorted civilian passenger vehicle
  - VAN: Escorted assisted-evacuation van / transit bus
  - ENG: Protected fire apparatus / emergency responder vehicle

Four coupled physical mechanisms:
  (a) Directional slope-wind convective/radiative thermal hazard using exact
      Campbell, Dennison, Thompson & Butler (2022, Fire 5(1):5, Table 1 p. 3 — OPENED)
      Slope-Wind Factor Delta in [0.8, 10.0], Butler (2014 — OPENED) >30% uphill
      convective attachment and finite-thickness emissivity eps(D_f) = 1 - exp(-0.7 D_f),
      Cohen & Butler (1998 — OPENED) 7.0 kW/m^2 threshold, plus directional 10%-wind
      elliptical front advection (Cruz & Alexander 2019).
  (b) Downwind smoke visibility attenuation via terrain-following Gaussian puff
      dispersion (Briggs Class D neutral stability + Koschmieder visibility extinction).
  (c) Fuel-governed finite flaming-residence burnout (single physical `tau_res`
      decoupled from vehicle class) and post-front debris clearance.
  (d) Vehicle-class tolerance separation (`Q_CRIT_KW_M2`, `THERMAL_SSD_MULT`,
      `CONV_REACH_MULT`, `VIS_CRIT_M`, post-front debris passage) + limited-access
      expressway TCP span projection.

Every constant is explicitly tagged SOURCED (with opened primary reference) or
UNSOURCED (engineering parameter frozen in `results_exp6/PROTOCOL_EXP6_PASS4_V2.md`
prior to benchmark execution).
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from enum import Enum

import numpy as np

from .korean_fuel_physics import (
    BYRAM_FLAME_COEFF,
    BYRAM_FLAME_EXP,
    DEFAULT_FLAME_TEMP_K,
    DEFAULT_RECEIVER_HEIGHT_M,
    FLAME_ABSORPTION_COEFF_M1,
    FLAME_TEMP_HIGH_K,
    Q_CREW_CRIT_KW_M2,
    Q_VAN_CRIT_KW_M2,
    SIGMA_KW,
    THOMAS_FLAME_COEFF,
    THOMAS_FLAME_EXP,
    radiant_heat_flux_kw_m2,
)


class VehicleClass(str, Enum):
    CIV = "civilian_passenger_car"
    VAN = "escorted_evacuation_van"
    ENG = "fire_apparatus"


class PassabilityStatus(str, Enum):
    OPEN = "OPEN"
    DEGRADED_SPEED = "DEGRADED_SPEED"
    POST_FRONT_DEBRIS = "POST_FRONT_DEBRIS"
    PERSISTENT_HAZARD = "PERSISTENT_HAZARD"
    BLOCKED = "BLOCKED"
    UNKNOWN_UNOBSERVED = "UNKNOWN_UNOBSERVED"


class HazardMechanism(str, Enum):
    NONE = "NONE"
    HEAT_RAD = "HEAT_RAD"
    HEAT_CONV = "HEAT_CONV"
    SMOKE_VIS = "SMOKE_VIS"
    DEBRIS_POST = "DEBRIS_POST"
    TCP_SPAN = "TCP_SPAN"
    TELEMETRY_GAP = "TELEMETRY_GAP"


# ---------------------------------------------------------------------------
# 1. Audited Physical & Engineering Constants (Frozen in PROTOCOL_EXP6_PASS4_V2.md)
# ---------------------------------------------------------------------------

# Exact Campbell, Dennison, Thompson & Butler (2022, Fire 5(1):5, Table 1 p. 3 — OPENED)
# Indexed as [wind_bin][burn_cond][slope_bin]:
#   wind_bin:  0 = Light (0-4.5 m/s), 1 = Moderate (4.6-8.9 m/s), 2 = High (>8.9 m/s)
#   burn_cond: 0 = Low, 1 = Moderate, 2 = Extreme
#   slope_bin: 0 = Flat (0-7.5%), 1 = Low (7.6-22.5%), 2 = Moderate (22.6-40%), 3 = Steep (>40%)
CAMPBELL_BUTLER_2022_DELTA: tuple[tuple[tuple[float, float, float, float], ...], ...] = (
    # Light wind (0 - 4.5 m/s)
    (
        (0.8, 1.0, 1.0, 2.0),  # Low burning condition
        (1.0, 1.0, 1.5, 2.0),  # Moderate burning condition
        (1.0, 1.5, 1.5, 3.0),  # Extreme burning condition
    ),
    # Moderate wind (4.6 - 8.9 m/s)
    (
        (1.5, 2.0, 3.0, 4.0),  # Low
        (2.0, 2.0, 4.0, 6.0),  # Moderate
        (2.0, 2.5, 5.0, 6.0),  # Extreme
    ),
    # High wind (> 8.9 m/s)
    (
        (2.5, 3.0, 4.0, 6.0),  # Low
        (3.0, 3.0, 5.0, 7.0),  # Moderate
        (3.0, 4.0, 5.0, 10.0),  # Extreme
    ),
)

_BURN_COND_IDX = {"low": 0, "moderate": 1, "extreme": 2}

# Mechanism (a) thermal parameters (vehicle-class tolerances decoupled from fuel physics)
Q_CRIT_KW_M2: dict[VehicleClass, float] = {
    VehicleClass.CIV: Q_CREW_CRIT_KW_M2,   # 7.0 kW/m^2 | SOURCED: Cohen & Butler (1998, Table 1 p. 84)
    VehicleClass.VAN: Q_VAN_CRIT_KW_M2,    # 12.0 kW/m^2 | UNSOURCED: escorted sheltered vehicle
    VehicleClass.ENG: 25.0,                # 25.0 kW/m^2 | UNSOURCED: cab-protected fire apparatus
}
THERMAL_SSD_MULT: dict[VehicleClass, float] = {
    VehicleClass.CIV: 1.00,  # SOURCED base: Campbell et al. (2022) Eq. 1 SSD = 8 * VH * Delta
    VehicleClass.VAN: 0.65,  # UNSOURCED: escorted transit vehicle reduction factor
    VehicleClass.ENG: 0.25,  # UNSOURCED: fire apparatus transient passage factor
}
CONV_REACH_MULT: dict[VehicleClass, float] = {
    VehicleClass.CIV: 1.00,  # SOURCED base: Butler (2014, pp. 296-297)
    VehicleClass.VAN: 0.80,  # UNSOURCED: escorted transit convective reduction factor
    VehicleClass.ENG: 0.50,  # UNSOURCED: cab-protected apparatus convective reduction factor
}
UPHILL_CONVECTIVE_SLOPE_PCT = 30.0  # % | SOURCED: Butler (2014, pp. 296-297 — OPENED)
CONVECTIVE_ATTACH_LF_MULT = 2.5     # x L_f | SOURCED: Butler (2014, pp. 296-297: 2-3 flame lengths)
DIRECT_IMPINGEMENT_LF_MULT = 2.0    # x L_f | UNSOURCED: direct flame-contact floor applied to ALL classes

# Mechanism (a') directional observation advection
WIND_SPREAD_RULE_FRAC = 0.10        # SOURCED: Cruz & Alexander (2019) 10% open wind rule
FLANK_SPREAD_RATIO = 0.35           # UNSOURCED: elliptical flank/head aspect ratio
BACK_SPREAD_RATIO = 0.15            # UNSOURCED: elliptical backing/head aspect ratio
MIN_HEAD_SPREAD_MPS = 0.40          # m/s | UNSOURCED: calm-wind floor (~1.44 km/h)
DEFAULT_ADVECT_HORIZON_S = 5400.0   # 90 min | UNSOURCED: max single-observation advection age

# Mechanism (b) Gaussian puff smoke visibility (all UNSOURCED engineering forms frozen in protocol)
SMOKE_MASS_SCATTER_M2_G = 4.5       # m^2/g | UNSOURCED: biomass smoke mass scattering efficiency
SMOKE_BG_EXTINCTION_M1 = 3.0e-4     # m^-1  | UNSOURCED: clean-air background (10 km visibility)
SMOKE_BASE_EMISSION_G_S = 1200.0    # g/s   | UNSOURCED: active front segment PM emission rate
SMOKE_FREE_VIS_M = 300.0            # m     | UNSOURCED: visibility above which speed is unattenuated
VIS_CRIT_M: dict[VehicleClass, float] = {
    VehicleClass.CIV: 50.0,         # m | UNSOURCED: unescorted civilian visibility blocking threshold
    VehicleClass.VAN: 25.0,         # m | UNSOURCED: escorted van crawl visibility threshold
    VehicleClass.ENG: 10.0,         # m | UNSOURCED: protected fire apparatus visibility threshold
}

# Mechanism (c) fuel/fire physical flaming residence & post-front debris clearance (UNSOURCED, frozen)
# Single physical flaming residence duration tau_res — IDENTICAL across CIV, VAN, and ENG.
FLAMING_RESIDENCE_S = 3600.0        # 60 min | UNSOURCED: physical WUI/forest active flaming duration
FLAMING_PEAK_FRAC = 0.25            # 15 min plateau | UNSOURCED: peak flaming plateau before decay
FLAMING_BURNOUT_MIN_REL = 0.15      # dimensionless | UNSOURCED: relative intensity at age = tau_res
DEBRIS_CLEARANCE_S = 10800.0        # +180 min (3 h) | UNSOURCED: post-front debris / downed-line duration
DEBRIS_IMPACT_MARGIN_M = 30.0       # 2 * VH (30 m) | UNSOURCED: roadside tree-fall / burnover debris zone
VAN_DEBRIS_SPEED_FACTOR = 0.50      # UNSOURCED: escorted van reduced speed on post-front road
ENG_DEBRIS_SPEED_FACTOR = 0.75      # UNSOURCED: fire apparatus reduced speed on post-front road

# Upgrade #1: Continuous probabilistic traversability parameters (UNSOURCED, frozen)
LOGISTIC_SCALE_SSD = 3.0            # dimensionless | UNSOURCED: smooth separation-margin transition slope
LOGISTIC_SCALE_FLUX = 2.5           # dimensionless | UNSOURCED: smooth log heat-flux margin slope
LOGISTIC_SCALE_VIS = 2.5            # dimensionless | UNSOURCED: smooth log visibility margin slope
DEBRIS_P_PASSABLE_RANGE: dict[VehicleClass, tuple[float, float]] = {
    VehicleClass.CIV: (0.15, 0.45),  # strictly < 0.50 throughout post-front debris interval
    VehicleClass.VAN: (0.55, 0.90),  # escorted transit passable with reduced probability
    VehicleClass.ENG: (0.75, 0.95),  # fire apparatus passable with high probability
}
P_PASSABLE_BLOCK_THRESHOLD = 0.50   # UNSOURCED: symmetric binary blocking boundary
HUMAN_REVIEW_PROB_BAND = (0.35, 0.65)  # UNSOURCED: marginal probability band flagging human review

# Bug Fix 1 & Upgrade #4: Conservative telemetry-outage & hazard-memory constants (UNSOURCED, frozen)
TELEMETRY_TIMEOUT_S = 1800.0        # 30 min | UNSOURCED: live-feed staleness threshold
UNOBSERVED_P_PASSABLE = 0.25        # UNSOURCED: conservative passability when telemetry is absent (< 0.50)
UNCONFIRMED_CLEARANCE_P_CAP: dict[VehicleClass, float] = {
    VehicleClass.CIV: 0.20,         # <= UNOBSERVED_P_PASSABLE < 0.50
    VehicleClass.VAN: 0.22,         # preserves CIV <= VAN <= ENG <= UNKNOWN_UNOBSERVED
    VehicleClass.ENG: 0.25,         # never silently returns OPEN during blackout
}
HAZARD_LATCH_P_THRESHOLD = 0.85     # UNSOURCED: threshold below which HazardMemory latches a hazard


@dataclass(frozen=True)
class PASS4Config:
    """Frozen PASS-4 v2 configuration with ablation switches (no post-hoc tuning on test fires)."""
    vh_default_m: float = 15.0                  # Vegetation height (m); Won 2006 / Song 2026 pine ~15 m
    flame_depth_m: float = 4.0                  # Active flame depth D_f (m) for finite emissivity eps(D_f)
    byram_intensity_kw_m: float = 12000.0       # Central intense forest/WUI fireline intensity (kW/m)
    is_crown_fire: bool = True                  # Use crown flame-length bracket under wind >= 4.5 m/s
    burn_condition: str = "extreme"             # "low", "moderate", or "extreme"
    advect_horizon_s: float = DEFAULT_ADVECT_HORIZON_S
    flaming_residence_s: float = FLAMING_RESIDENCE_S      # Single physical tau_res for ALL vehicle classes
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
    # Ablation switches
    use_slope_wind: bool = True
    use_directional_advection: bool = True
    use_smoke: bool = True
    use_burnout: bool = True
    use_vehicle_classes: bool = True
    use_tcp_span: bool = True


@dataclass(frozen=True)
class PASS4Evaluation:
    vehicle_class: VehicleClass
    blocked: bool
    status: PassabilityStatus
    dominant_mechanism: HazardMechanism
    speed_factor: float
    p_passable: float
    p_blocked: float
    telemetry_observed: bool
    requires_human_review: bool
    delta_cb2022: float
    radiant_flux_kw_m2: float
    visibility_m: float
    min_front_dist_m: float
    active_sources_count: int
    p_thermal: float = 1.0
    p_smoke: float = 1.0
    p_debris: float = 1.0
    latest_impact_source_t_s: float | None = None
    telemetry_age_s: float | None = None


# ---------------------------------------------------------------------------
# 2. Core Physical & Probabilistic Functions
# ---------------------------------------------------------------------------

def _sigmoid(z: float) -> float:
    """Overflow-safe logistic function sigma(z) = 1 / (1 + exp(-z)) in [0.0, 1.0]."""
    zf = float(z)
    if zf >= 500.0:
        return 1.0
    if zf <= -500.0:
        return 0.0
    if zf >= 0.0:
        return 1.0 / (1.0 + math.exp(-zf))
    ez = math.exp(zf)
    return ez / (1.0 + ez)


def _sigmoid_vec(z: np.ndarray) -> np.ndarray:
    """Overflow-safe vectorized logistic function in [0.0, 1.0]."""
    zc = np.clip(np.asarray(z, dtype=float), -500.0, 500.0)
    return np.where(zc >= 0.0, 1.0 / (1.0 + np.exp(-zc)), np.exp(zc) / (1.0 + np.exp(zc)))


def campbell_butler_delta(slope_pct: float, wind_mps: float, burn_condition: str = "extreme") -> float:
    """Exact Campbell, Dennison, Thompson & Butler (2022, Fire 5(1):5, Table 1, p. 3) Delta in [0.8, 10.0]."""
    b_idx = _BURN_COND_IDX.get(burn_condition.lower())
    if b_idx is None:
        raise ValueError(f"Unknown burn_condition={burn_condition!r}; expected low/moderate/extreme")
    s = max(0.0, float(slope_pct))
    if s <= 7.5:
        s_idx = 0
    elif s <= 22.5:
        s_idx = 1
    elif s <= 40.0:
        s_idx = 2
    else:
        s_idx = 3

    w = max(0.0, float(wind_mps))
    if w <= 4.5:
        w_idx = 0
    elif w <= 8.9:
        w_idx = 1
    else:
        w_idx = 2
    return float(CAMPBELL_BUTLER_2022_DELTA[w_idx][b_idx][s_idx])


def campbell_butler_delta_vec(
    slope_pct: np.ndarray,
    wind_mps: np.ndarray,
    burn_condition: str = "extreme",
) -> np.ndarray:
    """Vectorized Campbell-Butler (2022) Table 1 lookup."""
    b_idx = _BURN_COND_IDX[burn_condition.lower()]
    table = np.array([row[b_idx] for row in CAMPBELL_BUTLER_2022_DELTA], dtype=float)  # shape (3, 4)
    s = np.maximum(0.0, np.asarray(slope_pct, dtype=float))
    w = np.maximum(0.0, np.asarray(wind_mps, dtype=float))
    s_idx = np.where(s <= 7.5, 0, np.where(s <= 22.5, 1, np.where(s <= 40.0, 2, 3)))
    w_idx = np.where(w <= 4.5, 0, np.where(w <= 8.9, 1, 2))
    return table[w_idx, s_idx]


def wind_from_deg_to_downwind_unit(wind_from_deg: float) -> tuple[float, float]:
    """Convert meteorological wind-FROM bearing (deg CW from North) to downwind (ux_east, uy_north)."""
    toward_rad = math.radians((float(wind_from_deg) + 180.0) % 360.0)
    return math.sin(toward_rad), math.cos(toward_rad)


def finite_flame_emissivity(flame_depth_m: float, k_abs: float = FLAME_ABSORPTION_COEFF_M1) -> float:
    """Butler (2014, p. 300 — OPENED) optically thin/thick flame emissivity eps = 1 - exp(-0.7 * D_f)."""
    return 1.0 - math.exp(-max(0.0, float(k_abs)) * max(0.0, float(flame_depth_m)))


def regime_flame_length_m(byram_intensity_kw_m: float, is_crown: bool) -> float:
    """Byram (1959) surface flame length; geometric mean with Thomas (1963) for active crown fire."""
    ib = max(1.0, float(byram_intensity_kw_m))
    l_byram = BYRAM_FLAME_COEFF * (ib ** BYRAM_FLAME_EXP)
    if not is_crown:
        return l_byram
    l_thomas = THOMAS_FLAME_COEFF * (ib ** THOMAS_FLAME_EXP)
    return math.sqrt(l_byram * l_thomas)


def regime_flame_length_vec(byram_intensity_kw_m: np.ndarray, is_crown: bool) -> np.ndarray:
    """Vectorized regime flame length matching `regime_flame_length_m`."""
    ib = np.maximum(1.0, np.asarray(byram_intensity_kw_m, dtype=float))
    l_byram = BYRAM_FLAME_COEFF * np.power(ib, BYRAM_FLAME_EXP)
    if not is_crown:
        return l_byram
    l_thomas = THOMAS_FLAME_COEFF * np.power(ib, THOMAS_FLAME_EXP)
    return np.sqrt(l_byram * l_thomas)


def solid_flame_radiant_flux_kw_m2(
    distance_m: float,
    flame_length_m: float,
    front_width_m: float,
    flame_temp_k: float = DEFAULT_FLAME_TEMP_K,
    emissivity: float = 1.0,
    receiver_height_m: float = DEFAULT_RECEIVER_HEIGHT_M,
) -> float:
    """Scalar wrapper around `korean_fuel_physics.radiant_heat_flux_kw_m2`."""
    return radiant_heat_flux_kw_m2(
        d_m=distance_m,
        flame_length_m=flame_length_m,
        front_width_m=front_width_m,
        flame_temp_k=flame_temp_k,
        emissivity=emissivity,
        receiver_height_m=receiver_height_m,
    )


def solid_flame_radiant_flux_vec(
    distance_m: np.ndarray,
    flame_length_m: np.ndarray,
    front_width_m: np.ndarray,
    flame_temp_k: float = DEFAULT_FLAME_TEMP_K,
    emissivity: float = 1.0,
    receiver_height_m: float = DEFAULT_RECEIVER_HEIGHT_M,
) -> np.ndarray:
    """Exact vectorized planar solid-flame radiant heat flux (kW/m^2) matching
    `korean_fuel_physics.radiant_heat_flux_kw_m2` to machine precision."""
    d = np.asarray(distance_m, dtype=float)
    lf = np.asarray(flame_length_m, dtype=float)
    wf = np.asarray(front_width_m, dtype=float)
    valid = (d > 0.0) & (lf > 0.0) & (wf > 0.0)
    out = np.zeros_like(d, dtype=float)
    if not np.any(valid):
        return out

    dv = d[valid]
    lfv = lf[valid]
    half_w = 0.5 * wf[valid]
    up = np.maximum(lfv - float(receiver_height_m), 0.0)
    down = np.minimum(max(float(receiver_height_m), 0.0), lfv)

    def _corner_vf(a: np.ndarray, b: np.ndarray, c: np.ndarray) -> np.ndarray:
        pos = (a > 0.0) & (b > 0.0) & (c > 0.0)
        res = np.zeros_like(c, dtype=float)
        if np.any(pos):
            x = a[pos] / c[pos]
            y = b[pos] / c[pos]
            sx = np.sqrt(1.0 + x * x)
            sy = np.sqrt(1.0 + y * y)
            res[pos] = (x / sx * np.arctan(y / sx) + y / sy * np.arctan(x / sy)) / (2.0 * math.pi)
        return res

    vf = np.minimum(1.0, 2.0 * (_corner_vf(half_w, up, dv) + _corner_vf(half_w, down, dv)))
    emissive_power = float(emissivity) * SIGMA_KW * (float(flame_temp_k) ** 4)
    out[valid] = emissive_power * vf
    return out


def flaming_burnout_multiplier(ages_s: np.ndarray, cfg: PASS4Config = PASS4Config()) -> np.ndarray:
    """Physical fuel/fire flaming intensity multiplier phi_burn(age) in [0.0, 1.0].

    Strictly identical across all vehicle classes (CIV, VAN, ENG).
    """
    ages = np.asarray(ages_s, dtype=float)
    if not cfg.use_burnout:
        return np.ones_like(ages, dtype=float)
    tau_res = max(1.0, float(cfg.flaming_residence_s))
    tau_peak = min(tau_res, max(0.0, float(cfg.flaming_peak_frac) * tau_res))
    phi_min = min(0.999, max(1.0e-4, float(cfg.flaming_burnout_min_rel)))
    span = max(1.0, tau_res - tau_peak)
    lam = -math.log(phi_min) / span

    phi = np.zeros_like(ages, dtype=float)
    in_peak = (ages >= 0.0) & (ages <= tau_peak)
    in_decay = (ages > tau_peak) & (ages <= tau_res)
    phi[in_peak] = 1.0
    phi[in_decay] = np.exp(-lam * (ages[in_decay] - tau_peak))
    return phi


def gaussian_puff_visibility_m(
    along_wind_m: np.ndarray,
    cross_wind_m: np.ndarray,
    wind_mps: float,
    emission_g_s: float = SMOKE_BASE_EMISSION_G_S,
    source_radii_m: np.ndarray | None = None,
    source_intensity_scale: np.ndarray | None = None,
) -> float:
    """Downwind Gaussian-puff ground-level smoke concentration -> Koschmieder visibility (m).

    Sums PM2.5 mass concentration across all active upwind fire sources along the wind sector
    (Briggs Class D neutral dispersion). Upwind sources (`along_wind_m < -r_src`) contribute 0.
    """
    if len(along_wind_m) == 0:
        return 10000.0
    x = np.asarray(along_wind_m, dtype=float)
    y = np.abs(np.asarray(cross_wind_m, dtype=float))
    r_src = np.zeros_like(x) if source_radii_m is None else np.asarray(source_radii_m, dtype=float)
    scale = (
        np.ones_like(x)
        if source_intensity_scale is None
        else np.maximum(0.0, np.asarray(source_intensity_scale, dtype=float))
    )

    # Downwind sector mask: x > -r_src and within 15 km plume fetch
    mask = (x > -r_src) & (x <= 15000.0) & (scale > 0.0)
    if not np.any(mask):
        return 10000.0

    xm = np.maximum(60.0, x[mask] + 0.5 * r_src[mask])
    ym = np.maximum(0.0, y[mask] - 0.5 * r_src[mask])

    u_eff = max(1.5, float(wind_mps))
    # Briggs Class D open-country dispersion (m)
    sigma_y = 0.08 * xm / np.sqrt(1.0 + 1.0e-4 * xm) + 0.25 * r_src[mask]
    sigma_z = 0.06 * xm / np.sqrt(1.0 + 1.5e-3 * xm) + 8.0

    # Stronger winds bend the smoke plume closer to ground level (valley floor trapping)
    h_eff = max(8.0, 35.0 - 1.5 * u_eff)
    # Higher wind intensifies emission flux along active flaming front, scaled by physical burnout
    q_eff = float(emission_g_s) * (1.0 + 0.12 * max(0.0, u_eff - 3.0)) * scale[mask]

    # Ground-level centerline concentration (g/m^3) with ground reflection factor (2 / (2*pi) = 1/pi)
    c_i = (
        (q_eff / (math.pi * u_eff * sigma_y * sigma_z))
        * np.exp(-0.5 * (ym / sigma_y) ** 2)
        * np.exp(-0.5 * (h_eff / sigma_z) ** 2)
    )
    c_tot = float(np.sum(c_i))
    k_ext = SMOKE_MASS_SCATTER_M2_G * c_tot + SMOKE_BG_EXTINCTION_M1
    return float(min(10000.0, 3.0 / max(1.0e-9, k_ext)))


def smoke_speed_factor(vis_m: float, v_crit_m: float) -> float:
    if vis_m < v_crit_m:
        return 0.0
    if vis_m >= SMOKE_FREE_VIS_M:
        return 1.0
    return float(min(1.0, max(0.15, math.sqrt(vis_m / SMOKE_FREE_VIS_M))))


def _unobserved_eval(
    vehicle_class: VehicleClass,
    cfg: PASS4Config,
    telemetry_age_s: float | None = None,
) -> PASS4Evaluation:
    """Conservative UNKNOWN_UNOBSERVED evaluation requiring human review (NEVER silent OPEN)."""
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


# ---------------------------------------------------------------------------
# 3. Unified PASS-4 v2 Point / Road-Segment Evaluator
# ---------------------------------------------------------------------------

def evaluate_pass4_point(
    road_xy: tuple[float, float],
    t_eval_s: float,
    fire_xy: np.ndarray,
    fire_t_s: np.ndarray,
    *,
    wind_mps: float,
    wind_from_deg: float,
    vehicle_class: VehicleClass = VehicleClass.CIV,
    road_elev_m: float | None = None,
    road_slope_pct: float = 0.0,
    fire_elev_m: np.ndarray | None = None,
    fire_radius_m: np.ndarray | None = None,
    telemetry_last_update_s: float | None = None,
    telemetry_alive: bool = True,
    cfg: PASS4Config = PASS4Config(),
) -> PASS4Evaluation:
    """Evaluate PASS-4 v2 road passability at `(road_xy, t_eval_s)` strictly causally (`fire_t_s <= t_eval_s`).

    Bug Fix 1: Never returns `OPEN` when `fire_t_s` is empty, all observations are in the future,
    `telemetry_alive=False`, or live feed silence exceeds `cfg.telemetry_timeout_s`.
    Bug Fix 2: Uses a single fuel/fire-governed `cfg.flaming_residence_s` identical across all
    vehicle classes; classes differ only via physical tolerance parameters.
    Upgrade #1: Computes continuous `p_passable` in [0.0, 1.0] and `p_blocked = 1.0 - p_passable`.
    """
    eff_cls = vehicle_class if cfg.use_vehicle_classes else VehicleClass.CIV
    t_eval = float(t_eval_s)

    # Strict causality guard on telemetry heartbeat timestamp
    telemetry_age_s: float | None = None
    if telemetry_last_update_s is not None:
        telemetry_age_s = t_eval - float(telemetry_last_update_s)
        if telemetry_age_s < -1.0e-6:
            raise ValueError(
                f"Non-causal telemetry_last_update_s={telemetry_last_update_s} > t_eval_s={t_eval}"
            )
        telemetry_age_s = max(0.0, telemetry_age_s)

    # Bug Fix 1: Missing telemetry, outage, or stale feed -> UNKNOWN_UNOBSERVED (NEVER silent OPEN)
    if not telemetry_alive:
        return _unobserved_eval(vehicle_class, cfg, telemetry_age_s=telemetry_age_s)
    if telemetry_age_s is not None and telemetry_age_s > cfg.telemetry_timeout_s:
        return _unobserved_eval(vehicle_class, cfg, telemetry_age_s=telemetry_age_s)

    fire_t_arr = np.asarray(fire_t_s, dtype=float)
    if fire_t_arr.size == 0:
        return _unobserved_eval(vehicle_class, cfg, telemetry_age_s=telemetry_age_s)

    # Strictly causal filter: ONLY fire observations at or before t_eval_s
    causal_mask = fire_t_arr <= t_eval
    if not np.any(causal_mask):
        return _unobserved_eval(vehicle_class, cfg, telemetry_age_s=telemetry_age_s)

    fire_xy_arr = np.asarray(fire_xy, dtype=float)
    f_xy = fire_xy_arr[causal_mask]
    f_t = fire_t_arr[causal_mask]
    f_rad = (
        np.full(len(f_t), 187.5, dtype=float)
        if fire_radius_m is None
        else np.asarray(fire_radius_m, dtype=float)[causal_mask]
    )
    f_elev = None if fire_elev_m is None else np.asarray(fire_elev_m, dtype=float)[causal_mask]

    ages_s = t_eval - f_t
    # Bug Fix 2: Single fuel/fire flaming residence duration identical across CIV, VAN, ENG
    tau_res = float(cfg.flaming_residence_s)
    phi_all = flaming_burnout_multiplier(ages_s, cfg)
    active_mask = (ages_s <= tau_res) if cfg.use_burnout else np.ones(len(f_t), dtype=bool)

    ux, uy = wind_from_deg_to_downwind_unit(wind_from_deg)
    rx = float(road_xy[0]) - f_xy[:, 0]
    ry = float(road_xy[1]) - f_xy[:, 1]
    dist = np.hypot(rx, ry)
    safe_dist = np.maximum(dist, 1.0)
    along = rx * ux + ry * uy
    cross = np.abs(-rx * uy + ry * ux)
    cos_w = along / safe_dist

    # Mechanism (a'): directional elliptical front advection (Cruz & Alexander 2019 10% wind rule)
    v_head = max(MIN_HEAD_SPREAD_MPS, WIND_SPREAD_RULE_FRAC * max(0.0, float(wind_mps)))
    if cfg.use_directional_advection:
        dir_speed = np.where(
            cos_w >= 0.0,
            v_head * (FLANK_SPREAD_RATIO + (1.0 - FLANK_SPREAD_RATIO) * cos_w),
            v_head * (FLANK_SPREAD_RATIO + (BACK_SPREAD_RATIO - FLANK_SPREAD_RATIO) * (-cos_w)),
        )
        eff_age_adv = np.minimum(ages_s, cfg.advect_horizon_s)
        adv_reach = dir_speed * eff_age_adv
        # Flaming-lifetime impact reach (fixed once age >= tau_res, preventing post-burnout jumps)
        eff_age_impact = np.minimum(ages_s, min(tau_res, cfg.advect_horizon_s))
        adv_reach_impact = dir_speed * eff_age_impact
    else:
        adv_reach = np.zeros_like(dist)
        adv_reach_impact = np.zeros_like(dist)

    front_dist_all = np.maximum(0.0, dist - f_rad - adv_reach)

    # Mechanism (a) & (b): Active flaming sources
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

    is_crown_now = cfg.is_crown_fire and (float(wind_mps) >= 4.5)
    eps_f = finite_flame_emissivity(cfg.flame_depth_m)
    t_flame = FLAME_TEMP_HIGH_K if (cfg.is_crown_fire and float(wind_mps) >= 8.9) else DEFAULT_FLAME_TEMP_K

    if n_active > 0:
        d_act = dist[active_mask]
        fd_act = front_dist_all[active_mask]
        cos_act = cos_w[active_mask]
        along_act = along[active_mask]
        cross_act = cross[active_mask]
        rad_act = f_rad[active_mask]
        phi_act = phi_all[active_mask]
        ft_act = f_t[active_mask]

        # Fuel/fire physical fields (identical across CIV, VAN, ENG)
        ib_act = cfg.byram_intensity_kw_m * phi_act
        lf_act = regime_flame_length_vec(ib_act, is_crown_now)
        wf_act = np.maximum(20.0, 3.5 * lf_act)

        if cfg.use_slope_wind:
            if road_elev_m is not None and f_elev is not None:
                dz = float(road_elev_m) - f_elev[active_mask]
                path_slope = np.where(dz > 0.0, 100.0 * dz / np.maximum(d_act, 30.0), 0.0)
                eff_slope = np.where(dz >= 0.0, np.maximum(road_slope_pct, path_slope), 0.0)
            else:
                eff_slope = np.where(cos_act > 0.0, max(0.0, float(road_slope_pct)), 0.0)
            eff_wind = float(wind_mps) * np.maximum(0.0, cos_act)
            deltas = campbell_butler_delta_vec(eff_slope, eff_wind, cfg.burn_condition)
            conv_reach = np.where(
                eff_slope > UPHILL_CONVECTIVE_SLOPE_PCT,
                CONVECTIVE_ATTACH_LF_MULT * lf_act,
                0.0,
            )
        else:
            eff_slope = np.zeros_like(d_act)
            deltas = np.ones_like(d_act)
            conv_reach = np.zeros_like(d_act)

        q_rad_act = solid_flame_radiant_flux_vec(
            distance_m=np.maximum(1.0, fd_act),
            flame_length_m=lf_act,
            front_width_m=wf_act,
            flame_temp_k=t_flame,
            emissivity=eps_f,
        )
        q_eff_act = q_rad_act * np.maximum(1.0, deltas / 1.5) if cfg.use_slope_wind else q_rad_act

        # Vehicle-class thermal separation distance (direct flame impingement applies to ALL classes)
        ssd_eff = 8.0 * cfg.vh_default_m * deltas * np.sqrt(phi_act)
        d_impinge = DIRECT_IMPINGEMENT_LF_MULT * lf_act
        d_therm = np.maximum(
            d_impinge,
            np.maximum(ssd_eff * THERMAL_SSD_MULT[eff_cls], conv_reach * CONV_REACH_MULT[eff_cls]),
        )

        # Smooth dimensionless thermal safety margins -> p_thermal in [0, 1]
        z_ssd = LOGISTIC_SCALE_SSD * (fd_act - d_therm) / np.maximum(25.0, d_therm)
        z_flux = LOGISTIC_SCALE_FLUX * np.log(Q_CRIT_KW_M2[eff_cls] / np.maximum(1.0e-3, q_eff_act))
        z_therm = np.minimum(z_ssd, z_flux)
        p_therm_vec = _sigmoid_vec(z_therm)

        worst_i = int(np.argmin(z_therm))
        p_thermal = float(p_therm_vec[worst_i])
        min_active_front_dist = float(fd_act[worst_i])
        max_delta = float(deltas[worst_i])
        max_q_rad = float(q_rad_act[worst_i])

        if z_therm[worst_i] <= 0.0:
            hard_thermal_block = True
            if eff_slope[worst_i] > UPHILL_CONVECTIVE_SLOPE_PCT or max_delta >= 3.0:
                thermal_mech = HazardMechanism.HEAT_CONV
            else:
                thermal_mech = HazardMechanism.HEAT_RAD

        # Track latest physical source timestamp using class-independent CIV reference margin
        # so CIV, VAN, and ENG share an identical physical fire clock in HazardMemory.
        d_therm_ref = np.maximum(
            d_impinge,
            np.maximum(ssd_eff * THERMAL_SSD_MULT[VehicleClass.CIV], conv_reach * CONV_REACH_MULT[VehicleClass.CIV]),
        )
        z_ssd_ref = LOGISTIC_SCALE_SSD * (fd_act - d_therm_ref) / np.maximum(25.0, d_therm_ref)
        z_flux_ref = LOGISTIC_SCALE_FLUX * np.log(Q_CRIT_KW_M2[VehicleClass.CIV] / np.maximum(1.0e-3, q_eff_act))
        p_therm_ref = _sigmoid_vec(np.minimum(z_ssd_ref, z_flux_ref))
        therm_impact_mask = p_therm_ref < cfg.hazard_latch_p_threshold
        if np.any(therm_impact_mask):
            t_therm_max = float(np.max(ft_act[therm_impact_mask]))
            latest_impact_t = t_therm_max if latest_impact_t is None else max(latest_impact_t, t_therm_max)

        # Mechanism (b): Downwind Gaussian-puff smoke visibility (scaled by physical burnout phi_act)
        if cfg.use_smoke:
            vis_m = gaussian_puff_visibility_m(
                along_wind_m=along_act,
                cross_wind_m=cross_act,
                wind_mps=wind_mps,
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

    # Mechanism (c): Continuous post-front debris state for physically burned-over roadways
    p_debris = 1.0
    in_post_front_debris = False
    if cfg.use_burnout:
        burned_here = (dist - f_rad - adv_reach_impact) <= cfg.debris_impact_margin_m
        if np.any(burned_here):
            most_recent_burn_age = float(np.min(ages_s[burned_here]))
            t_burn_max = float(np.max(f_t[burned_here]))
            if most_recent_burn_age <= tau_res + cfg.debris_clearance_s:
                u = min(1.0, max(0.0, (most_recent_burn_age - tau_res) / max(1.0, cfg.debris_clearance_s)))
                p0, p1 = DEBRIS_P_PASSABLE_RANGE[eff_cls]
                p_debris = float(p0 + (p1 - p0) * u)
                if most_recent_burn_age > tau_res:
                    in_post_front_debris = True
                # Class-independent physical burnover impact clock
                latest_impact_t = t_burn_max if latest_impact_t is None else max(latest_impact_t, t_burn_max)

    # Combined independent-barrier traversability probability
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
        # Coupled multi-mechanism block where joint survival probability < threshold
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

    requires_human_review = bool(cfg.human_review_prob_low <= p_passable <= cfg.human_review_prob_high)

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


def evaluate_corridor_tcp(
    segment_evals: list[PASS4Evaluation],
    *,
    is_expressway: bool,
    vehicle_class: VehicleClass,
    cfg: PASS4Config = PASS4Config(),
) -> PASS4Evaluation:
    """Mechanism (d) corridor & expressway TCP aggregation (subdivision-invariant bottleneck bound).

    Bug Fix 1: Empty `segment_evals` returns `UNKNOWN_UNOBSERVED` (`TELEMETRY_GAP`), never `OPEN`.
    Probabilistic aggregation uses `min_k p_passable_k` so road subdivision never artificially
    decays passability while preserving exact `CIV <= VAN <= ENG` monotonicity.
    """
    eff_cls = vehicle_class if cfg.use_vehicle_classes else VehicleClass.CIV
    if not segment_evals:
        return _unobserved_eval(vehicle_class, cfg)

    min_p = min(ev.p_passable for ev in segment_evals)
    min_p_therm = min(ev.p_thermal for ev in segment_evals)
    min_p_smoke = min(ev.p_smoke for ev in segment_evals)
    min_p_debris = min(ev.p_debris for ev in segment_evals)
    all_observed = all(ev.telemetry_observed for ev in segment_evals)
    any_review = any(ev.requires_human_review for ev in segment_evals)
    impact_ts = [ev.latest_impact_source_t_s for ev in segment_evals if ev.latest_impact_source_t_s is not None]
    latest_impact = max(impact_ts) if impact_ts else None
    tel_ages = [ev.telemetry_age_s for ev in segment_evals if ev.telemetry_age_s is not None]
    max_tel_age = max(tel_ages) if tel_ages else None

    blocked_list = [ev for ev in segment_evals if ev.blocked]
    if blocked_list:
        worst = min(
            blocked_list,
            key=lambda x: (x.p_passable, -x.radiant_flux_kw_m2, x.visibility_m, -x.delta_cb2022),
        )
        if is_expressway and cfg.use_tcp_span and eff_cls == VehicleClass.CIV:
            if worst.status in (PassabilityStatus.UNKNOWN_UNOBSERVED, PassabilityStatus.PERSISTENT_HAZARD):
                corr_status = worst.status
                corr_mech = worst.dominant_mechanism
            else:
                corr_status = PassabilityStatus.BLOCKED
                corr_mech = (
                    worst.dominant_mechanism
                    if worst.dominant_mechanism != HazardMechanism.NONE
                    else HazardMechanism.TCP_SPAN
                )
        else:
            corr_status = worst.status
            corr_mech = worst.dominant_mechanism

        return PASS4Evaluation(
            vehicle_class=vehicle_class,
            blocked=True,
            status=corr_status,
            dominant_mechanism=corr_mech,
            speed_factor=0.0,
            p_passable=min_p,
            p_blocked=1.0 - min_p,
            telemetry_observed=all_observed,
            requires_human_review=any_review or (not all_observed),
            delta_cb2022=worst.delta_cb2022,
            radiant_flux_kw_m2=worst.radiant_flux_kw_m2,
            visibility_m=worst.visibility_m,
            min_front_dist_m=worst.min_front_dist_m,
            active_sources_count=max(ev.active_sources_count for ev in segment_evals),
            p_thermal=min_p_therm,
            p_smoke=min_p_smoke,
            p_debris=min_p_debris,
            latest_impact_source_t_s=latest_impact,
            telemetry_age_s=max_tel_age,
        )

    worst_open = min(segment_evals, key=lambda x: (x.p_passable, x.speed_factor))
    return PASS4Evaluation(
        vehicle_class=vehicle_class,
        blocked=False,
        status=worst_open.status,
        dominant_mechanism=worst_open.dominant_mechanism,
        speed_factor=min(ev.speed_factor for ev in segment_evals),
        p_passable=min_p,
        p_blocked=1.0 - min_p,
        telemetry_observed=all_observed,
        requires_human_review=any_review or (not all_observed),
        delta_cb2022=max(ev.delta_cb2022 for ev in segment_evals),
        radiant_flux_kw_m2=max(ev.radiant_flux_kw_m2 for ev in segment_evals),
        visibility_m=min(ev.visibility_m for ev in segment_evals),
        min_front_dist_m=min(ev.min_front_dist_m for ev in segment_evals),
        active_sources_count=max(ev.active_sources_count for ev in segment_evals),
        p_thermal=min_p_therm,
        p_smoke=min_p_smoke,
        p_debris=min_p_debris,
        latest_impact_source_t_s=latest_impact,
        telemetry_age_s=max_tel_age,
    )


# Re-export HazardMemory for convenient unified import from `src.pass4`
from .pass4_memory import HazardMemory, SegmentHazardRecord  # noqa: E402, F401
