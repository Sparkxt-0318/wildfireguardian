"""Continuous CFB-Blended Combustion & Finite-Optical-Depth Radiation Physics (v2).

Additive module for Experiment 6 Phase A (frozen protocol:
`results_exp6/PROTOCOL_EXP6_REVIEW_SOLVER.md`). Imports verified physical constants
and helpers from frozen `src/korean_fuel_physics.py` and `campbell_butler_delta`
from frozen `src/pass4.py` without modifying either file.

Key additions over `src/korean_fuel_physics.py` (v1):
  1. Continuous CFB-blended flame length:
       L_f(CFB, I_B) = (1 - CFB) * L_Byram(I_B) + CFB * L_Thomas(I_B)
     Exact endpoint recovery at CFB = 0 (Byram) and CFB = 1 (Thomas); strictly
     increasing in I_B > 0 for all CFB in [0, 1] and strictly increasing in
     CFB in [0, 1] for all I_B > I_cross (~176.68 kW/m, hence all I_B > 177 kW/m).
  2. Finite-optical-depth CFB-blended emissive power:
       T_f(CFB) = (1 - CFB) * T_surf + CFB * T_crown
       E(CFB, D_f) = (1 - exp(-k * D_f)) * sigma * T_f(CFB)^4
     using opened constants k = 0.7 m^-1 (Butler 2014), T_surf = 1200 K
     (1078 K sensitivity bound), T_crown = 1400 K (Butler 2010), and flame depth
     D_f = R_eff * tau_r (or measured field D_f when supplied).
  3. Steep-slope convective standoff coupling via Campbell et al. (2022) Table 1:
       D_safe_sw(theta, U) = Delta_sw(theta, U) * D_safe(q_crit).
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

from .korean_fuel_physics import (
    BYRAM_FLAME_COEFF,
    BYRAM_FLAME_EXP,
    DEFAULT_FLAME_TEMP_K,
    DEFAULT_RECEIVER_HEIGHT_M,
    FLAME_ABSORPTION_COEFF_M1,
    FLAME_TEMP_HIGH_K,
    FLAME_TEMP_LOW_K,
    FRONT_WIDTH_FIXED_20M,
    FRONT_WIDTH_LONG_LINE_M,
    HEAT_CONTENT_CENTRAL_KJ_KG,
    KOREAN_FUEL_STANDS,
    Q_CREW_CRIT_KW_M2,
    Q_VAN_CRIT_KW_M2,
    SIGMA_KW,
    THOMAS_FLAME_COEFF,
    THOMAS_FLAME_EXP,
    byram_flame_length_m,
    planar_view_factor,
    resolve_front_width_m,
    rothermel_moisture_spread_multiplier,
    safe_separation_distance_m,
    thomas_crown_flame_length_m,
    van_wagner_active_crown_ros_ms,
    van_wagner_cfb,
    van_wagner_crown_initiation_kw_m,
)
from .pass4 import campbell_butler_delta

# Exact crossover intensity where L_Thomas(I_B) == L_Byram(I_B):
#   0.0775 * I^0.46 = 0.0266 * I^(2/3)  =>  I_cross ~ 176.682635 kW/m.
FLAME_LENGTH_CROSSOVER_KW_M: float = (
    BYRAM_FLAME_COEFF / THOMAS_FLAME_COEFF
) ** (1.0 / (THOMAS_FLAME_EXP - BYRAM_FLAME_EXP))

# Opened flaming residence times used to form D_f = R_eff * tau_r when measured D_f is absent.
# Source: Frankman et al. (2013, IJWF 22(2):157-167, Table 2, PDF p. 5 — OPENED, non-Korean proxy).
# Surface median of n=7 burns [4, 9, 11, 12, 17, 22, 42] s = 12.0 s (compare Butler et al. 2016
# RxCADRE p. 7: S5 = 12.3 s, L2G = 10.0 s). Crown: Mill Creek = 50.0 s (Rat Creek unreported).
TAU_R_SURFACE_S: float = 12.0
TAU_R_CROWN_S: float = 50.0

PHASE_A_STAND_IDS: tuple[str, ...] = (
    "PINUS_DENSIFLORA",
    "PINUS_DENSIFLORA_MANAGED",
    "MIXED_STAND",
    "QUERCUS_BROADLEAF",
)

V2_CONSTANT_PROVENANCE: dict[str, dict[str, Any]] = {
    "FLAME_LENGTH_CROSSOVER_KW_M": {
        "value": FLAME_LENGTH_CROSSOVER_KW_M,
        "unit": "kW m^-1",
        "source": "Exact algebraic root of BYRAM_FLAME_COEFF * I^0.46 = THOMAS_FLAME_COEFF * I^(2/3)",
        "status": "DERIVED_EXACT",
    },
    "FLAME_ABSORPTION_COEFF_M1": {
        "value": FLAME_ABSORPTION_COEFF_M1,
        "unit": "m^-1",
        "source": "Butler (2014, IJWF 23(3):295-308, Fig. 3 caption p. 299; range 0.2-1.0 m^-1 p. 300)",
        "status": "OPENED",
    },
    "T_SURF_PRIMARY_K": {
        "value": DEFAULT_FLAME_TEMP_K,
        "unit": "K",
        "source": "Cohen & Butler (1998, p. 83); Butler (2014, Table 1 p. 301)",
        "status": "OPENED",
    },
    "T_SURF_LOW_K": {
        "value": FLAME_TEMP_LOW_K,
        "unit": "K",
        "source": "Butler et al. (2016, IJWF 25(1):76-89, Table 5 p. 85: RxCADRE L2G 805 C = 1078.15 K)",
        "status": "OPENED",
    },
    "T_CROWN_K": {
        "value": FLAME_TEMP_HIGH_K,
        "unit": "K",
        "source": "Butler (2010, Proc. VI Int. Conf. Forest Fire Research, p. 5: ICFME ~1400 K)",
        "status": "OPENED",
    },
    "TAU_R_SURFACE_S": {
        "value": TAU_R_SURFACE_S,
        "unit": "s",
        "source": "Frankman et al. (2013, IJWF 22(2):157-167, Table 2: median of n=7 surface burns [4..42] s)",
        "status": "OPENED_NON_KOREAN_PROXY",
    },
    "TAU_R_CROWN_S": {
        "value": TAU_R_CROWN_S,
        "unit": "s",
        "source": "Frankman et al. (2013, IJWF 22(2):157-167, Table 2: Mill Creek crown burn 50 s)",
        "status": "OPENED_NON_KOREAN_PROXY",
    },
}


def _validate_cfb(cfb: float) -> float:
    val = float(cfb)
    if not math.isfinite(val) or val < 0.0 or val > 1.0:
        raise ValueError(f"CFB must lie in [0, 1], got {cfb!r}")
    return val


def blended_flame_length_m(cfb: float, intensity_kw_m: float) -> float:
    """Continuous CFB-blended flame length (m):
        L_f(CFB, I_B) = (1 - CFB) * L_Byram(I_B) + CFB * L_Thomas(I_B).

    Recovers `byram_flame_length_m` identically at CFB = 0 and
    `thomas_crown_flame_length_m` identically at CFB = 1.
    """
    c = _validate_cfb(cfb)
    ib = float(intensity_kw_m)
    if not math.isfinite(ib) or ib < 0.0:
        raise ValueError(f"intensity_kw_m must be finite and >= 0, got {intensity_kw_m!r}")
    if ib == 0.0:
        return 0.0
    if c == 0.0:
        return byram_flame_length_m(ib)
    if c == 1.0:
        return thomas_crown_flame_length_m(ib)
    return float((1.0 - c) * byram_flame_length_m(ib) + c * thomas_crown_flame_length_m(ib))


def blended_flame_temp_k(
    cfb: float,
    *,
    t_surf_k: float = DEFAULT_FLAME_TEMP_K,
    t_crown_k: float = FLAME_TEMP_HIGH_K,
) -> float:
    """Continuous CFB-blended effective flame temperature (K)."""
    c = _validate_cfb(cfb)
    ts = float(t_surf_k)
    tc = float(t_crown_k)
    if not (math.isfinite(ts) and math.isfinite(tc)) or ts < 0.0 or tc < 0.0:
        raise ValueError(f"Flame temperatures must be finite and >= 0, got {t_surf_k!r}, {t_crown_k!r}")
    if c == 0.0:
        return ts
    if c == 1.0:
        return tc
    return float((1.0 - c) * ts + c * tc)


def blended_residence_time_s(
    cfb: float,
    *,
    tau_r_surf_s: float = TAU_R_SURFACE_S,
    tau_r_crown_s: float = TAU_R_CROWN_S,
) -> float:
    """Continuous CFB-blended flaming residence time (s) for D_f = R_eff * tau_r."""
    c = _validate_cfb(cfb)
    ts = float(tau_r_surf_s)
    tc = float(tau_r_crown_s)
    if ts < 0.0 or tc < 0.0 or not (math.isfinite(ts) and math.isfinite(tc)):
        raise ValueError(f"Residence times must be finite and >= 0, got {tau_r_surf_s!r}, {tau_r_crown_s!r}")
    return float((1.0 - c) * ts + c * tc)


def flame_depth_from_ros_m(r_eff_ms: float, tau_r_s: float) -> float:
    """Flame depth D_f = R_eff * tau_r (m)."""
    r = float(r_eff_ms)
    t = float(tau_r_s)
    if r < 0.0 or t < 0.0:
        raise ValueError(f"r_eff_ms and tau_r_s must be >= 0, got {r_eff_ms!r}, {tau_r_s!r}")
    if math.isinf(t) and r > 0.0:
        return math.inf
    return float(r * t)


def optical_depth_emissivity(
    flame_depth_m: float,
    k_m1: float = FLAME_ABSORPTION_COEFF_M1,
) -> float:
    """Finite-optical-depth emissivity eps = 1 - exp(-k * D_f), numerically exact near 0."""
    d = float(flame_depth_m)
    k = float(k_m1)
    if math.isnan(d) or math.isnan(k) or d < 0.0 or k < 0.0:
        raise ValueError(f"flame_depth_m and k_m1 must be >= 0, got {flame_depth_m!r}, {k_m1!r}")
    if d == 0.0 or k == 0.0:
        return 0.0
    if math.isinf(d) or math.isinf(k):
        return 1.0
    return float(-math.expm1(-k * d))


def finite_depth_emissive_power_kw_m2(
    cfb: float,
    flame_depth_m: float,
    *,
    k_m1: float = FLAME_ABSORPTION_COEFF_M1,
    t_surf_k: float = DEFAULT_FLAME_TEMP_K,
    t_crown_k: float = FLAME_TEMP_HIGH_K,
) -> float:
    """Finite-optical-depth CFB-blended flame emissive power (kW/m^2):
        E(CFB, D_f) = (1 - exp(-k * D_f)) * sigma * ((1 - CFB) * T_surf + CFB * T_crown)^4.
    """
    t_eff = blended_flame_temp_k(cfb, t_surf_k=t_surf_k, t_crown_k=t_crown_k)
    eps = optical_depth_emissivity(flame_depth_m, k_m1=k_m1)
    return float(eps * SIGMA_KW * (t_eff ** 4))


def radiant_heat_flux_v2_kw_m2(
    d_m: float,
    flame_length_m: float,
    *,
    cfb: float,
    flame_depth_m: float,
    front_width_m: float | None = None,
    front_width_mode: str = "fixed_20m",
    k_m1: float = FLAME_ABSORPTION_COEFF_M1,
    t_surf_k: float = DEFAULT_FLAME_TEMP_K,
    t_crown_k: float = FLAME_TEMP_HIGH_K,
    receiver_height_m: float = DEFAULT_RECEIVER_HEIGHT_M,
) -> float:
    """Solid-flame incident radiant flux q(d) = E(CFB, D_f) * F(d) (kW/m^2)."""
    if flame_length_m <= 0.0 or d_m <= 0.0:
        return 0.0
    w_f = resolve_front_width_m(flame_length_m, front_width_m, front_width_mode)
    vf = min(1.0, planar_view_factor(d_m, flame_length_m, w_f, receiver_height_m))
    e_pow = finite_depth_emissive_power_kw_m2(
        cfb, flame_depth_m, k_m1=k_m1, t_surf_k=t_surf_k, t_crown_k=t_crown_k
    )
    return float(e_pow * vf)


def safe_separation_distance_v2_m(
    q_crit_kw_m2: float,
    flame_length_m: float,
    *,
    cfb: float,
    flame_depth_m: float,
    front_width_m: float | None = None,
    front_width_mode: str = "fixed_20m",
    k_m1: float = FLAME_ABSORPTION_COEFF_M1,
    t_surf_k: float = DEFAULT_FLAME_TEMP_K,
    t_crown_k: float = FLAME_TEMP_HIGH_K,
    receiver_height_m: float = DEFAULT_RECEIVER_HEIGHT_M,
    tol_m: float = 0.005,
    d_max_m: float = 5000.0,
) -> float:
    """Exact horizontal safe separation distance D_safe (m) using v2 emissive power."""
    t_eff = blended_flame_temp_k(cfb, t_surf_k=t_surf_k, t_crown_k=t_crown_k)
    eps = optical_depth_emissivity(flame_depth_m, k_m1=k_m1)
    if eps <= 0.0 or t_eff <= 0.0:
        return 0.0
    return safe_separation_distance_m(
        q_crit_kw_m2,
        flame_length_m,
        front_width_m=front_width_m,
        front_width_mode=front_width_mode,
        flame_temp_k=t_eff,
        emissivity=eps,
        receiver_height_m=receiver_height_m,
        tol_m=tol_m,
        d_max_m=d_max_m,
    )


def slope_deg_to_pct(slope_deg: float) -> float:
    """Convert terrain slope angle in degrees (in [0, 90)) to percent grade."""
    ang = float(slope_deg)
    if ang < 0.0 or ang >= 90.0:
        raise ValueError(f"slope_deg must be in [0, 90), got {slope_deg!r}")
    return float(100.0 * math.tan(math.radians(ang)))


def slope_wind_standoff_factor(
    slope_deg: float,
    wind_mps: float,
    burn_condition: str = "extreme",
) -> float:
    """Campbell, Dennison, Thompson & Butler (2022) Table 1 factor Delta_sw(theta, U)."""
    return campbell_butler_delta(slope_deg_to_pct(slope_deg), float(wind_mps), burn_condition)


@dataclass(frozen=True)
class StandRadiationResultV2:
    stand_id: str
    bound: str
    fmc: float
    r_input_ms: float
    r_eff_ms: float
    w_s_kg_m2: float
    w_c_kg_m2: float
    w_eff_kg_m2: float
    heat_of_combustion_kj_kg: float
    cbh_m: float
    cbd_kg_m3: float
    fmc_foliar_pct: float
    i_surface_kw_m: float
    i_0_crown_kw_m: float
    crown_initiated: bool
    crown_fraction_burned: float
    i_byram_kw_m: float
    flame_length_byram_m: float
    flame_length_thomas_m: float
    flame_length_blended_m: float
    tau_r_s: float
    flame_depth_m: float
    flame_temp_eff_k: float
    emissivity_eff: float
    emissive_power_kw_m2: float
    front_width_m: float
    front_width_mode: str
    q_10m_kw_m2: float
    q_30m_kw_m2: float
    q_100m_kw_m2: float
    d_safe_7kw_m: float
    d_safe_12kw_m: float
    slope_deg: float
    slope_pct: float
    wind_mps: float
    burn_condition: str
    delta_sw: float
    d_safe_7kw_sw_m: float


def evaluate_stand_fire_and_radiation_v2(
    stand_id: str,
    fmc: float,
    r_input_ms: float,
    *,
    bound: str = "central",
    slope_deg: float = 0.0,
    wind_mps: float = 0.0,
    burn_condition: str = "extreme",
    apply_rothermel_moisture_scaling: bool = True,
    apply_unsourced_stand_ros_factor: bool = False,
    flame_depth_m: float | None = None,
    tau_r_s: float | None = None,
    k_m1: float = FLAME_ABSORPTION_COEFF_M1,
    t_surf_k: float = DEFAULT_FLAME_TEMP_K,
    t_crown_k: float = FLAME_TEMP_HIGH_K,
    front_width_mode: str = "fixed_20m",
    front_width_m: float | None = None,
    receiver_height_m: float = DEFAULT_RECEIVER_HEIGHT_M,
) -> StandRadiationResultV2:
    """Evaluate continuous CFB-blended fire behavior, finite-depth radiation, and
    steep-slope convective standoff for a Korean forest stand."""
    spec = KOREAN_FUEL_STANDS[stand_id]
    r_scale = 1.0
    if apply_rothermel_moisture_scaling:
        r_scale *= rothermel_moisture_spread_multiplier(fmc, m_x=spec.moisture_of_extinction)
    if apply_unsourced_stand_ros_factor:
        r_scale *= spec.ros_stand_factor(bound)
    r_eff = max(0.0, float(r_input_ms) * r_scale)

    w_s = spec.w_s(bound)
    w_c = spec.w_c(bound)
    h_comb = spec.heat_of_combustion(bound)
    cbh = spec.cbh(bound)
    cbd = spec.cbd(bound)
    fmc_fol = spec.fmc_foliar_pct(bound)

    i_surf = h_comb * w_s * r_eff
    i_0 = van_wagner_crown_initiation_kw_m(cbh, fmc_fol)

    crown_initiated = False
    cfb = 0.0
    if spec.can_crown and w_c > 0.0 and cbd > 0.0 and i_surf >= i_0 and r_eff > 0.0:
        crown_initiated = True
        r_init = i_0 / max(h_comb * w_s, 1e-9)
        r_active = van_wagner_active_crown_ros_ms(cbd)
        cfb = van_wagner_cfb(r_eff, r_init, r_active)

    w_eff = w_s + cfb * w_c
    i_byram = h_comb * w_eff * r_eff
    lf_byram = byram_flame_length_m(i_byram)
    lf_thomas = thomas_crown_flame_length_m(i_byram)
    lf_blend = blended_flame_length_m(cfb, i_byram)

    tau_used = blended_residence_time_s(cfb) if tau_r_s is None else float(tau_r_s)
    df_used = flame_depth_from_ros_m(r_eff, tau_used) if flame_depth_m is None else float(flame_depth_m)
    t_eff = blended_flame_temp_k(cfb, t_surf_k=t_surf_k, t_crown_k=t_crown_k)
    eps_eff = optical_depth_emissivity(df_used, k_m1=k_m1)
    e_pow = float(eps_eff * SIGMA_KW * (t_eff ** 4))
    w_resolved = resolve_front_width_m(lf_blend, front_width_m, front_width_mode)

    rad_kw = dict(
        cfb=cfb,
        flame_depth_m=df_used,
        front_width_m=front_width_m,
        front_width_mode=front_width_mode,
        k_m1=k_m1,
        t_surf_k=t_surf_k,
        t_crown_k=t_crown_k,
        receiver_height_m=receiver_height_m,
    )
    q10 = radiant_heat_flux_v2_kw_m2(10.0, lf_blend, **rad_kw)
    q30 = radiant_heat_flux_v2_kw_m2(30.0, lf_blend, **rad_kw)
    q100 = radiant_heat_flux_v2_kw_m2(100.0, lf_blend, **rad_kw)
    d7 = safe_separation_distance_v2_m(Q_CREW_CRIT_KW_M2, lf_blend, **rad_kw)
    d12 = safe_separation_distance_v2_m(Q_VAN_CRIT_KW_M2, lf_blend, **rad_kw)

    s_pct = slope_deg_to_pct(slope_deg)
    d_sw = campbell_butler_delta(s_pct, float(wind_mps), burn_condition)

    return StandRadiationResultV2(
        stand_id=stand_id,
        bound=bound,
        fmc=float(fmc),
        r_input_ms=float(r_input_ms),
        r_eff_ms=r_eff,
        w_s_kg_m2=w_s,
        w_c_kg_m2=w_c,
        w_eff_kg_m2=w_eff,
        heat_of_combustion_kj_kg=h_comb,
        cbh_m=cbh,
        cbd_kg_m3=cbd,
        fmc_foliar_pct=fmc_fol,
        i_surface_kw_m=i_surf,
        i_0_crown_kw_m=i_0,
        crown_initiated=crown_initiated,
        crown_fraction_burned=cfb,
        i_byram_kw_m=i_byram,
        flame_length_byram_m=lf_byram,
        flame_length_thomas_m=lf_thomas,
        flame_length_blended_m=lf_blend,
        tau_r_s=tau_used,
        flame_depth_m=df_used,
        flame_temp_eff_k=t_eff,
        emissivity_eff=eps_eff,
        emissive_power_kw_m2=e_pow,
        front_width_m=w_resolved,
        front_width_mode=front_width_mode,
        q_10m_kw_m2=q10,
        q_30m_kw_m2=q30,
        q_100m_kw_m2=q100,
        d_safe_7kw_m=d7,
        d_safe_12kw_m=d12,
        slope_deg=float(slope_deg),
        slope_pct=s_pct,
        wind_mps=float(wind_mps),
        burn_condition=burn_condition,
        delta_sw=d_sw,
        d_safe_7kw_sw_m=float(d_sw * d7),
    )


def crown_initiation_ratio_managed_vs_unmanaged(bound: str = "central") -> dict[str, float]:
    """Compute exact Van Wagner (1977) crown-initiation intensity ratio
    I_0(PINUS_DENSIFLORA_MANAGED) / I_0(PINUS_DENSIFLORA) and compare with (CBH_m / CBH_u)^1.5."""
    unm = KOREAN_FUEL_STANDS["PINUS_DENSIFLORA"]
    mng = KOREAN_FUEL_STANDS["PINUS_DENSIFLORA_MANAGED"]
    cbh_u = unm.cbh(bound)
    cbh_m = mng.cbh(bound)
    fmc_u = unm.fmc_foliar_pct(bound)
    fmc_m = mng.fmc_foliar_pct(bound)
    i0_u = van_wagner_crown_initiation_kw_m(cbh_u, fmc_u)
    i0_m = van_wagner_crown_initiation_kw_m(cbh_m, fmc_m)
    ratio = i0_m / i0_u
    cbh_ratio_15 = (cbh_m / cbh_u) ** 1.5
    return {
        "cbh_unmanaged_m": cbh_u,
        "cbh_managed_m": cbh_m,
        "fmc_foliar_pct": fmc_u,
        "i_0_unmanaged_kw_m": i0_u,
        "i_0_managed_kw_m": i0_m,
        "ratio_i0_managed_over_unmanaged": ratio,
        "analytical_cbh_ratio_pow_1_5": cbh_ratio_15,
        "abs_diff": abs(ratio - cbh_ratio_15),
    }


def verify_v2_analytical_invariants() -> dict[str, Any]:
    """Verify exact CFB limit recovery and strict monotonicity invariants on dense grids."""
    intensities = [1.0, 10.0, 50.0, 176.0, 177.0, 177.01, 200.0, 500.0, 1500.0, 5000.0, 20000.0, 80000.0, 250000.0]
    cfbs = [i / 20.0 for i in range(21)]
    depths = [1e-4, 0.01, 0.1, 0.25, 0.5, 0.75, 1.0, 1.5, 2.5, 4.0, 6.0, 10.0, 15.0, 20.0, 30.0, 40.0]

    max_err_cfb0 = max(abs(blended_flame_length_m(0.0, ib) - byram_flame_length_m(ib)) for ib in intensities)
    max_err_cfb1 = max(abs(blended_flame_length_m(1.0, ib) - thomas_crown_flame_length_m(ib)) for ib in intensities)
    crossover_diff = abs(
        byram_flame_length_m(FLAME_LENGTH_CROSSOVER_KW_M)
        - thomas_crown_flame_length_m(FLAME_LENGTH_CROSSOVER_KW_M)
    )

    mono_ib_ok = all(
        blended_flame_length_m(c, intensities[i]) < blended_flame_length_m(c, intensities[i + 1])
        for c in cfbs
        for i in range(len(intensities) - 1)
    )
    intensities_above = [ib for ib in intensities if ib > 177.0]
    mono_cfb_lf_ok = all(
        blended_flame_length_m(cfbs[i], ib) < blended_flame_length_m(cfbs[i + 1], ib)
        for ib in intensities_above
        for i in range(len(cfbs) - 1)
    )
    mono_cfb_e_ok = all(
        finite_depth_emissive_power_kw_m2(cfbs[i], d) < finite_depth_emissive_power_kw_m2(cfbs[i + 1], d)
        for d in depths
        for i in range(len(cfbs) - 1)
    )
    mono_df_e_ok = all(
        finite_depth_emissive_power_kw_m2(c, depths[i]) < finite_depth_emissive_power_kw_m2(c, depths[i + 1])
        for c in cfbs
        for i in range(len(depths) - 1)
    )
    zero_depth_ok = all(finite_depth_emissive_power_kw_m2(c, 0.0) == 0.0 for c in cfbs)
    temp_end_ok = (
        blended_flame_temp_k(0.0) == DEFAULT_FLAME_TEMP_K
        and blended_flame_temp_k(1.0) == FLAME_TEMP_HIGH_K
    )

    # Analytical I_0 ratio check
    i0_check = crown_initiation_ratio_managed_vs_unmanaged("central")
    i0_ok = i0_check["abs_diff"] <= 1e-12

    all_ok = bool(
        max_err_cfb0 == 0.0
        and max_err_cfb1 == 0.0
        and crossover_diff <= 1e-12
        and FLAME_LENGTH_CROSSOVER_KW_M < 177.0
        and mono_ib_ok
        and mono_cfb_lf_ok
        and mono_cfb_e_ok
        and mono_df_e_ok
        and zero_depth_ok
        and temp_end_ok
        and i0_ok
    )
    return {
        "pass": all_ok,
        "i_crossover_kw_m": round(FLAME_LENGTH_CROSSOVER_KW_M, 6),
        "crossover_abs_diff_m": crossover_diff,
        "max_err_cfb0_m": max_err_cfb0,
        "max_err_cfb1_m": max_err_cfb1,
        "strict_mono_in_I_B": mono_ib_ok,
        "strict_mono_Lf_in_CFB_above_177": mono_cfb_lf_ok,
        "strict_mono_E_in_CFB": mono_cfb_e_ok,
        "strict_mono_E_in_D_f": mono_df_e_ok,
        "zero_depth_zero_emissive": zero_depth_ok,
        "temp_endpoints_exact": temp_end_ok,
        "i0_managed_vs_unmanaged": i0_check,
    }


__all__ = [
    "DEFAULT_FLAME_TEMP_K",
    "FLAME_ABSORPTION_COEFF_M1",
    "FLAME_LENGTH_CROSSOVER_KW_M",
    "FLAME_TEMP_HIGH_K",
    "FLAME_TEMP_LOW_K",
    "FRONT_WIDTH_FIXED_20M",
    "FRONT_WIDTH_LONG_LINE_M",
    "HEAT_CONTENT_CENTRAL_KJ_KG",
    "PHASE_A_STAND_IDS",
    "SIGMA_KW",
    "TAU_R_CROWN_S",
    "TAU_R_SURFACE_S",
    "V2_CONSTANT_PROVENANCE",
    "StandRadiationResultV2",
    "blended_flame_length_m",
    "blended_flame_temp_k",
    "blended_residence_time_s",
    "crown_initiation_ratio_managed_vs_unmanaged",
    "evaluate_stand_fire_and_radiation_v2",
    "finite_depth_emissive_power_kw_m2",
    "flame_depth_from_ros_m",
    "optical_depth_emissivity",
    "radiant_heat_flux_v2_kw_m2",
    "safe_separation_distance_v2_m",
    "slope_deg_to_pct",
    "slope_wind_standoff_factor",
    "verify_v2_analytical_invariants",
]
