"""Experiment 8: Vectorized Probabilistic Wildfire Spotting Kernel (Pure NumPy).

Implements the chain-of-models analytic spotting kernel frozen in
`results_exp8/PROTOCOL_EXP8_SPOTTING.md`:
  1. Expected ember landings on road-adjacent cell c (area A_c) over time interval dt:
       N_c = sum_s N_dot_src(s) * A_s * phi(age_s) * K(x_c - s; U, I) * A_c * dt
     Strictly causal (`fire_t_s <= t_eval_s`; raises ValueError on future inputs when
     `strict_causality=True`) with zero internal fire-front advection.
  2. Two normalized 2-D wind-oriented landing kernels K(r, dtheta):
       - Primary: Sardoy (2008) / ELMFIRE lognormal radial distance with von Mises
         angular spread (reduces to Gaussian crosswind in the downwind plume).
       - Comparator: Speer, Quaife & Sun (2026) Fokker-Planck advection-diffusion-
         burnout exponential survival S(r) = exp(-kappa * r).
  3. Per-ember ignition probability:
       p_c = m_LFM * f_state(r, U) * P_ign(FMC_dead, U_fuel, T_fuel, fuel_class)
     supporting Schroeder (1969) / NFDRS (with fuel-temperature term) and Ellis (2015)
     wind-dependent logistic litter ignition. Live fuel moisture (LFM) is applied
     strictly as a binary receptivity mask (never multiplied into P_ign).
     No validated firebrand ignition curve exists for Korean Pinus densiflora; the
     `korean_pinus_densiflora` preset carries an explicit wide uncertainty band.
  4. Poisson spot-fire probability:
       P_spot,c = 1 - exp(-N_c * p_c)
     Note: Poisson independence underestimates ignition under tandem or clustered
     ember showers (Tian et al. 2025, Int. J. Wildland Fire 34(6), 10.1071/WF24133).
  5. Clean PASS-4 v3 coupling without modifying frozen `src/pass4*.py`:
       p_passable_total = p_passable_v3 * (1 - P_spot,c)
     strictly preserving CIV <= VAN <= ENG passability monotonicity.

This module is an analytic kernel calibrated to physics models, not a 3-D CFD solver.
All replay outputs are model outputs on reconstructed timing.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, replace
from typing import Any

import numpy as np

from .pass4 import (
    FLAMING_BURNOUT_MIN_REL,
    FLAMING_PEAK_FRAC,
    FLAMING_RESIDENCE_S,
    HUMAN_REVIEW_PROB_BAND,
    P_PASSABLE_BLOCK_THRESHOLD,
    HazardMechanism,
    PASS4Evaluation,
    PassabilityStatus,
    VehicleClass,
    flaming_burnout_multiplier,
)

TWO_PI = 2.0 * math.pi
SQRT_TWO_PI = math.sqrt(TWO_PI)

# Reference scaling constants (frozen in PROTOCOL_EXP8_SPOTTING.md)
U_REF_MPS = 10.0
U_MIN_MPS = 0.5
I_REF_KW_M = 10000.0
I_MIN_KW_M = 50.0
DEFAULT_CELL_AREA_M2 = 375.0 * 375.0  # 140,625 m^2 standard 375 m road cell
DEFAULT_MIN_DISTANCE_M = 25.0         # floor preventing 1/r^2 singularity at r -> 0
DEFAULT_LFM_EXTINCTION_PCT = 120.0    # UNSOURCED standard curing boundary

VALID_KERNELS = frozenset({"sardoy_lognormal", "speer_exponential"})
VALID_IGNITION_MODELS = frozenset({"schroeder", "ellis"})

# Schroeder (1969) / NFDRS (Bradshaw et al. 1983) ignition probability constants [SOURCED]
_SCHROEDER_QIG_MAX = 344.0
_SCHROEDER_PNORM1 = 0.00232
_SCHROEDER_PNORM2 = 0.99767
_SCHROEDER_PNORM3 = 0.0000185
_SCHROEDER_EXP = 3.66

# Unit conversions for Albini (1983) BehavePlus/firelab spot.cpp equations [SOURCED]
_MPS_TO_MPH = 2.2369362920544
_KWM_TO_BTU_FT_S = 0.288894658272276
_M_TO_FT = 3.280839895013123
_MI_TO_M = 1609.344

# Precomputed 5-point deterministic perturbation pattern for (mu, sigma) or (log_lb, log_D)
_KERNEL_UQ_OFFSETS: tuple[tuple[float, float], ...] = (
    (0.0, 0.0),
    (-1.0, -1.0),
    (-1.0, +1.0),
    (+1.0, -1.0),
    (+1.0, +1.0),
)


@dataclass(frozen=True)
class FuelClassSpec:
    """Receptive fuel-bed parameters and explicit provenance / uncertainty band."""

    name: str
    p_ign_mult: float
    p_ign_mult_lo: float
    p_ign_mult_hi: float
    m_x_dead_pct: float
    lfm_extinction_pct: float = DEFAULT_LFM_EXTINCTION_PCT
    is_validated: bool = False
    provenance_note: str = "UNSOURCED"


FUEL_CLASSES: dict[str, FuelClassSpec] = {
    "fine_dead_default": FuelClassSpec(
        name="fine_dead_default",
        p_ign_mult=1.00,
        p_ign_mult_lo=0.75,
        p_ign_mult_hi=1.25,
        m_x_dead_pct=25.0,
        is_validated=True,
        provenance_note="SOURCED baseline: Schroeder (1969) / NFDRS fine dead fuels (Bradshaw et al. 1983).",
    ),
    "grass": FuelClassSpec(
        name="grass",
        p_ign_mult=1.05,
        p_ign_mult_lo=0.75,
        p_ign_mult_hi=1.35,
        m_x_dead_pct=15.0,
        is_validated=False,
        provenance_note="UNSOURCED multiplier around Schroeder (1969); 15% M_x follows standard NFDRS grass class.",
    ),
    "chaparral_shrub": FuelClassSpec(
        name="chaparral_shrub",
        p_ign_mult=0.90,
        p_ign_mult_lo=0.60,
        p_ign_mult_hi=1.25,
        m_x_dead_pct=20.0,
        is_validated=False,
        provenance_note="UNSOURCED multiplier around Schroeder (1969); 20% dead M_x for shrub litter.",
    ),
    "timber_litter": FuelClassSpec(
        name="timber_litter",
        p_ign_mult=1.00,
        p_ign_mult_lo=0.70,
        p_ign_mult_hi=1.30,
        m_x_dead_pct=25.0,
        is_validated=False,
        provenance_note="UNSOURCED multiplier around Schroeder (1969); 25% dead M_x for timber litter.",
    ),
    "korean_pinus_densiflora": FuelClassSpec(
        name="korean_pinus_densiflora",
        p_ign_mult=1.00,
        p_ign_mult_lo=0.45,
        p_ign_mult_hi=1.60,
        m_x_dead_pct=30.0,
        is_validated=False,
        provenance_note=(
            "UNSOURCED: No validated firebrand ignition curve exists for Korean Pinus densiflora. "
            "Parameterized with explicit wide uncertainty band [0.45, 1.60] and M_x=30% (25-35% proxy)."
        ),
    ),
    "korean_quercus_broadleaf": FuelClassSpec(
        name="korean_quercus_broadleaf",
        p_ign_mult=0.75,
        p_ign_mult_lo=0.35,
        p_ign_mult_hi=1.30,
        m_x_dead_pct=30.0,
        is_validated=False,
        provenance_note=(
            "UNSOURCED: No validated firebrand ignition curve exists for Korean Quercus litter. "
            "Parameterized with explicit wide uncertainty band [0.35, 1.30]."
        ),
    ),
    "wui_mixed": FuelClassSpec(
        name="wui_mixed",
        p_ign_mult=0.85,
        p_ign_mult_lo=0.45,
        p_ign_mult_hi=1.40,
        m_x_dead_pct=25.0,
        is_validated=False,
        provenance_note="UNSOURCED mixed vegetative/WUI litter receptivity proxy with wide uncertainty band.",
    ),
}


def get_fuel_class(fuel_class: str) -> FuelClassSpec:
    if fuel_class not in FUEL_CLASSES:
        raise ValueError(
            f"Unknown fuel_class={fuel_class!r}; expected one of {sorted(FUEL_CLASSES)}"
        )
    return FUEL_CLASSES[fuel_class]


@dataclass(frozen=True)
class SpottingConfig:
    """Configuration for the Exp 8 analytic spotting kernel.

    Default values serve as physically anchored priors; calibration parameters
    (`mu_0`, `sigma`, `kappa_theta_max`, `ember_flux_n0`, `speer_lambda_b0`) are
    tuned strictly on calibration fires (Camp Fire 2018 + Uiseong-Andong 2025).
    """

    kernel: str = "sardoy_lognormal"
    ignition_model: str = "schroeder"
    # Sardoy (2008) / ELMFIRE lognormal parameters
    mu_0: float = 5.40              # ln(221 m) reference median at U=10 m/s, I=10 MW/m [CALIBRATED]
    sigma: float = 0.85             # log-sd; Perryman (2013) ~0.71-0.83 [LITERATURE-BOUNDED/CALIBRATED]
    beta_u: float = 0.75            # between Albini 0.6 and Sardoy 2007 0.9 [LITERATURE-BOUNDED]
    beta_i: float = 0.15            # between Sardoy 2007 0.10 and Albini 0.25 [LITERATURE-BOUNDED]
    # Speer, Quaife & Sun (2026) Fokker-Planck exponential survival parameters
    speer_lambda_b0: float = 0.025  # s^-1 reference burnout rate at I_ref [CALIBRATED/UNSOURCED]
    speer_gamma_b_i: float = 0.25   # intensity scaling of burnout survival [UNSOURCED]
    speer_diffusivity_m2_s: float = 500.0  # turbulent diffusivity D [UNSOURCED]
    # Directional von Mises spread (Gaussian crosswind in small-angle plume)
    kappa_theta_max: float = 8.0    # sigma_theta ~ 0.35 rad at high U [CALIBRATED/UNSOURCED]
    u_kappa_mps: float = 3.0        # calm-wind transition scale [UNSOURCED]
    # Source emission rate N_dot_src = ember_flux_n0 * (I / I_ref)^gamma_i  [embers / (m^2 * s)]
    ember_flux_n0: float = 1.0e-8   # [CALIBRATED]; ~5 embers/cell-h for 375 m cell over 3600 s
    gamma_i: float = 0.50           # [CALIBRATED/UNSOURCED]
    default_intensity_kw_m: float = 12000.0  # matches PASS4V3Config.byram_intensity_kw_m
    default_source_area_m2: float = DEFAULT_CELL_AREA_M2
    # Flaming burnout matching PASS-4 (tau_res = 3600 s)
    flaming_residence_s: float = FLAMING_RESIDENCE_S
    flaming_peak_frac: float = FLAMING_PEAK_FRAC
    flaming_burnout_min_rel: float = FLAMING_BURNOUT_MIN_REL
    use_burnout: bool = True
    # Sardoy (2008) flaming-on-landing fraction f_state [UNSOURCED qualitative fit]
    lambda_flame_m: float = 400.0   # e-folding flaming distance at U_ref
    w_char: float = 0.25            # relative ignition efficiency of glowing/charring brands
    # Ellis (2015) logistic structure coefficients [UNSOURCED; PDF paywalled]
    ellis_flame_c0: float = 2.80
    ellis_flame_a_m: float = -0.35
    ellis_flame_b_u: float = 0.35
    ellis_glow_c0: float = 1.60
    ellis_glow_a_m: float = -0.40
    ellis_glow_b_u: float = 0.45
    # Geometry & numerical guards
    min_distance_m: float = DEFAULT_MIN_DISTANCE_M
    max_range_m: float | None = None
    chunk_size: int = 2048
    # Uncertainty propagation half-widths / multipliers
    uq_delta_mu: float = 0.30
    uq_delta_sigma: float = 0.15
    uq_n_src_mult_lo: float = 0.50
    uq_n_src_mult_hi: float = 2.00

    def __post_init__(self) -> None:
        if self.kernel not in VALID_KERNELS:
            raise ValueError(f"Unknown kernel={self.kernel!r}; expected {sorted(VALID_KERNELS)}")
        if self.ignition_model not in VALID_IGNITION_MODELS:
            raise ValueError(
                f"Unknown ignition_model={self.ignition_model!r}; expected {sorted(VALID_IGNITION_MODELS)}"
            )
        if self.sigma <= 0.0:
            raise ValueError(f"sigma must be > 0, got {self.sigma}")
        if self.speer_lambda_b0 <= 0.0:
            raise ValueError(f"speer_lambda_b0 must be > 0, got {self.speer_lambda_b0}")
        if self.speer_diffusivity_m2_s < 0.0:
            raise ValueError(f"speer_diffusivity_m2_s must be >= 0, got {self.speer_diffusivity_m2_s}")
        if self.ember_flux_n0 < 0.0:
            raise ValueError(f"ember_flux_n0 must be >= 0, got {self.ember_flux_n0}")
        if not (0.0 <= self.w_char <= 1.0):
            raise ValueError(f"w_char must be in [0, 1], got {self.w_char}")
        if self.min_distance_m <= 0.0:
            raise ValueError(f"min_distance_m must be > 0, got {self.min_distance_m}")
        if self.chunk_size < 1:
            raise ValueError(f"chunk_size must be >= 1, got {self.chunk_size}")


@dataclass(frozen=True)
class SpottingBatchResult:
    """Vectorized spotting evaluation over M target road cells."""

    expected_landings: np.ndarray    # N_c (M,)
    expected_ignitions: np.ndarray   # lambda_c = N_c * p_c_eff (M,)
    p_spot: np.ndarray               # 1 - exp(-lambda_c) (M,)
    p_ign_base: np.ndarray           # receptive-masked P_ign before f_state (M,)
    active_sources_count: int
    kernel: str
    ignition_model: str
    fuel_class: str
    p_spot_q05: np.ndarray | None = None
    p_spot_q50: np.ndarray | None = None
    p_spot_q95: np.ndarray | None = None


@dataclass(frozen=True)
class SpottingPointResult:
    """Single-target spotting evaluation."""

    expected_landings: float
    expected_ignitions: float
    p_spot: float
    p_ign_base: float
    active_sources_count: int
    kernel: str
    ignition_model: str
    fuel_class: str
    p_spot_q05: float | None = None
    p_spot_q50: float | None = None
    p_spot_q95: float | None = None


@dataclass(frozen=True)
class CoupledPass4SpottingEvaluation:
    """PASS-4 v3 evaluation coupled with probabilistic spotting without modifying PASS-4 v3."""

    vehicle_class: VehicleClass
    p_passable_v3: float
    p_spot: float
    p_passable_total: float
    p_blocked: float
    blocked: bool
    status: PassabilityStatus
    dominant_mechanism_label: str
    speed_factor: float
    telemetry_observed: bool
    requires_human_review: bool
    spotting_caused_block: bool
    base_eval: PASS4Evaluation
    p_spot_q05: float | None = None
    p_spot_q95: float | None = None

    def to_pass4_evaluation(self) -> PASS4Evaluation:
        """Project back to frozen `PASS4Evaluation` schema (never fabricating HEAT_RAD)."""
        return replace(
            self.base_eval,
            blocked=self.blocked,
            status=self.status,
            speed_factor=self.speed_factor,
            p_passable=self.p_passable_total,
            p_blocked=self.p_blocked,
            requires_human_review=self.requires_human_review,
        )


# ---------------------------------------------------------------------------
# 1. Moisture, Fuel Ignition & Landing-State Sub-Models
# ---------------------------------------------------------------------------

def simard_1968_emc_pct(temp_c: np.ndarray | float, rh_pct: np.ndarray | float) -> np.ndarray:
    """Simard (1968) / NFDRS equilibrium moisture content (%) [SOURCED]."""
    t_f = np.asarray(temp_c, dtype=float) * 9.0 / 5.0 + 32.0
    rh = np.clip(np.asarray(rh_pct, dtype=float), 0.0, 100.0)
    emc_low = 0.03229 + 0.281073 * rh - 0.000578 * rh * t_f
    emc_mid = 2.22749 + 0.160107 * rh - 0.01478 * t_f
    emc_hi = 21.0606 + 0.005565 * rh * rh - 0.00035 * rh * t_f - 0.483199 * rh
    emc = np.where(rh < 10.0, emc_low, np.where(rh <= 50.0, emc_mid, emc_hi))
    return np.clip(emc, 0.5, 40.0)


def schroeder_1969_p_ign(
    fmc_dead_pct: np.ndarray | float,
    fuel_temp_c: np.ndarray | float = 20.0,
) -> np.ndarray:
    """Schroeder (1969) / NFDRS (Bradshaw et al. 1983) fine-dead-fuel P_ign [SOURCED].

    Includes the fuel-temperature term (deg C) and 1-h fine dead fuel moisture (%).
    Returns probabilities clipped to [0.0, 1.0].
    """
    m = np.maximum(0.0, np.asarray(fmc_dead_pct, dtype=float))
    t_f = np.asarray(fuel_temp_c, dtype=float)
    q_ig = (
        144.51
        - 0.266 * t_f
        - 0.00058 * t_f * t_f
        - 0.01 * t_f * m
        + 18.54 * (1.0 - np.exp(-0.151 * m))
        + 6.4 * m
    )
    chi = np.maximum(0.0, (_SCHROEDER_QIG_MAX - q_ig) / 10.0)
    p = (_SCHROEDER_PNORM3 * np.power(chi, _SCHROEDER_EXP) - _SCHROEDER_PNORM1) / _SCHROEDER_PNORM2
    return np.clip(p, 0.0, 1.0)


def _sigmoid_np(z: np.ndarray) -> np.ndarray:
    zc = np.clip(np.asarray(z, dtype=float), -500.0, 500.0)
    return 1.0 / (1.0 + np.exp(-zc))


def ellis_2015_p_ign(
    fmc_dead_pct: np.ndarray | float,
    u_fuel_mps: np.ndarray | float = 1.5,
    *,
    flaming: bool = True,
    cfg: SpottingConfig = SpottingConfig(),
) -> np.ndarray:
    """Ellis (2015)-form wind-dependent logistic litter ignition [UNSOURCED coeffs].

    Full text of Ellis (2015, doi:10.1071/WF14048) is paywalled; logistic form matches
    the verified moisture-decreasing / wind-increasing behavior from the abstract.
    """
    m = np.maximum(0.0, np.asarray(fmc_dead_pct, dtype=float))
    u = np.maximum(0.0, np.asarray(u_fuel_mps, dtype=float))
    if flaming:
        z = cfg.ellis_flame_c0 + cfg.ellis_flame_a_m * m + cfg.ellis_flame_b_u * u
    else:
        z = cfg.ellis_glow_c0 + cfg.ellis_glow_a_m * m + cfg.ellis_glow_b_u * u
    return _sigmoid_np(z)


def compute_receptivity_mask(
    fmc_dead_pct: np.ndarray | float,
    *,
    fuel_class: str = "fine_dead_default",
    lfm_pct: np.ndarray | float | None = None,
    lfm_extinction_pct: float | None = None,
    is_receptive_fuel: np.ndarray | bool = True,
    m_x_dead_pct: float | None = None,
) -> np.ndarray:
    """Strict binary receptivity mask for dead M_x and live fuel moisture (LFM).

    LFM is applied strictly as a boolean gate (1 if receptive and <= extinction, 0
    otherwise) and is NEVER multiplied into P_ign.
    """
    spec = get_fuel_class(fuel_class)
    m_dead = np.asarray(fmc_dead_pct, dtype=float)
    mx = spec.m_x_dead_pct if m_x_dead_pct is None else float(m_x_dead_pct)
    mask = np.asarray(is_receptive_fuel, dtype=bool) & (m_dead < mx) & np.isfinite(m_dead)
    if lfm_pct is not None:
        lfm = np.asarray(lfm_pct, dtype=float)
        lfm_ext = spec.lfm_extinction_pct if lfm_extinction_pct is None else float(lfm_extinction_pct)
        mask = mask & (lfm <= lfm_ext) & np.isfinite(lfm)
    return mask


def compute_p_ign_base(
    fmc_dead_pct: np.ndarray | float,
    *,
    fuel_temp_c: np.ndarray | float = 20.0,
    u_fuel_mps: np.ndarray | float = 1.5,
    fuel_class: str = "fine_dead_default",
    lfm_pct: np.ndarray | float | None = None,
    lfm_extinction_pct: float | None = None,
    is_receptive_fuel: np.ndarray | bool = True,
    flaming: bool = True,
    cfg: SpottingConfig = SpottingConfig(),
) -> np.ndarray:
    """Base per-ember ignition probability (masked by strict binary LFM gate)."""
    spec = get_fuel_class(fuel_class)
    if cfg.ignition_model == "schroeder":
        raw = schroeder_1969_p_ign(fmc_dead_pct, fuel_temp_c)
    else:
        raw = ellis_2015_p_ign(fmc_dead_pct, u_fuel_mps, flaming=flaming, cfg=cfg)
    scaled = np.clip(raw * spec.p_ign_mult, 0.0, 1.0)
    mask = compute_receptivity_mask(
        fmc_dead_pct,
        fuel_class=fuel_class,
        lfm_pct=lfm_pct,
        lfm_extinction_pct=lfm_extinction_pct,
        is_receptive_fuel=is_receptive_fuel,
    )
    return np.where(mask, scaled, 0.0)


def sardoy_flaming_fraction(
    r_m: np.ndarray | float,
    wind_mps: np.ndarray | float,
    cfg: SpottingConfig = SpottingConfig(),
) -> np.ndarray:
    """Qualitative Sardoy (2008) flaming-on-landing fraction f_flame(r, U) [UNSOURCED]."""
    r = np.maximum(0.0, np.asarray(r_m, dtype=float))
    u_scale = np.maximum(np.asarray(wind_mps, dtype=float), U_MIN_MPS) / U_REF_MPS
    lam = np.maximum(1.0, cfg.lambda_flame_m * u_scale)
    return np.exp(-r / lam)


def sardoy_landing_state_factor(
    r_m: np.ndarray | float,
    wind_mps: np.ndarray | float,
    cfg: SpottingConfig = SpottingConfig(),
) -> np.ndarray:
    """Effective state factor f_state = f_flame + (1 - f_flame) * w_char in [w_char, 1]."""
    ff = sardoy_flaming_fraction(r_m, wind_mps, cfg)
    return ff + (1.0 - ff) * cfg.w_char


# ---------------------------------------------------------------------------
# 2. Landing Kernels & Deterministic Albini (1983) Baseline
# ---------------------------------------------------------------------------

def _log_i0_stable(kappa: np.ndarray) -> np.ndarray:
    """Overflow-safe log(I_0(kappa)) in pure NumPy for kappa >= 0."""
    k = np.maximum(0.0, np.asarray(kappa, dtype=float))
    out = np.empty_like(k, dtype=float)
    small = k <= 50.0
    if np.any(small):
        out[small] = np.log(np.i0(k[small]))
    big = ~small
    if np.any(big):
        kb = k[big]
        out[big] = (
            kb
            - 0.5 * np.log(TWO_PI * kb)
            + np.log(1.0 + 1.0 / (8.0 * kb) + 9.0 / (128.0 * kb * kb))
        )
    return out


def von_mises_kappa(wind_mps: np.ndarray | float, cfg: SpottingConfig = SpottingConfig()) -> np.ndarray:
    """Smooth wind-dependent directional concentration kappa_theta(U); 0 at calm wind."""
    u = np.maximum(0.0, np.asarray(wind_mps, dtype=float))
    if cfg.u_kappa_mps <= 0.0:
        return np.where(u > 0.0, cfg.kappa_theta_max, 0.0)
    return cfg.kappa_theta_max * (u / (u + cfg.u_kappa_mps))


def von_mises_pdf(cos_dtheta: np.ndarray, kappa: np.ndarray) -> np.ndarray:
    """Normalized von Mises angular density h(dtheta; kappa) = exp(k cos dtheta) / (2pi I_0(k))."""
    log_norm = math.log(TWO_PI) + _log_i0_stable(kappa)
    return np.exp(np.clip(kappa * cos_dtheta - log_norm, -700.0, 0.0))


def sardoy_mu(
    wind_mps: np.ndarray | float,
    intensity_kw_m: np.ndarray | float,
    cfg: SpottingConfig = SpottingConfig(),
) -> np.ndarray:
    """Log-distance location parameter mu(U, I) for the Sardoy/ELMFIRE lognormal kernel."""
    u = np.maximum(np.asarray(wind_mps, dtype=float), U_MIN_MPS)
    ib = np.maximum(np.asarray(intensity_kw_m, dtype=float), I_MIN_KW_M)
    return cfg.mu_0 + cfg.beta_u * np.log(u / U_REF_MPS) + cfg.beta_i * np.log(ib / I_REF_KW_M)


def speer_kappa(
    wind_mps: np.ndarray | float,
    intensity_kw_m: np.ndarray | float,
    cfg: SpottingConfig = SpottingConfig(),
) -> np.ndarray:
    """Decay rate kappa (m^-1) from 1-D Fokker-Planck advection-diffusion-burnout."""
    u = np.maximum(0.0, np.asarray(wind_mps, dtype=float))
    ib = np.maximum(np.asarray(intensity_kw_m, dtype=float), I_MIN_KW_M)
    lam_b = cfg.speer_lambda_b0 * np.power(ib / I_REF_KW_M, -cfg.speer_gamma_b_i)
    denom = u + np.sqrt(u * u + 4.0 * cfg.speer_diffusivity_m2_s * lam_b)
    return (2.0 * lam_b) / np.maximum(denom, 1.0e-12)


def speer_survival(r_m: np.ndarray | float, kappa_m1: np.ndarray | float) -> np.ndarray:
    """Speer, Quaife & Sun (2026) exponential survival S(r) = exp(-kappa * r)."""
    r = np.maximum(0.0, np.asarray(r_m, dtype=float))
    k = np.maximum(0.0, np.asarray(kappa_m1, dtype=float))
    return np.exp(-k * r)


def albini_1983_dmax_m(
    wind_mps: np.ndarray | float,
    intensity_kw_m: np.ndarray | float = 10000.0,
    cover_height_m: float = 10.0,
    *,
    wind_10m_to_20ft: float = 1.0,
) -> np.ndarray:
    """Albini (1983) deterministic surface-fire max spotting distance (m) [SOURCED].

    Matches `firelab/behave` `src/behave/spot.cpp` public-domain equations.
    Returns 0.0 when wind speed is <= 0.
    """
    u_mps = np.maximum(0.0, np.asarray(wind_mps, dtype=float)) * float(wind_10m_to_20ft)
    u_mph = u_mps * _MPS_TO_MPH
    ib_btu = np.maximum(1.0, np.asarray(intensity_kw_m, dtype=float)) * _KWM_TO_BTU_FT_S
    h_ft = max(0.0, float(cover_height_m)) * _M_TO_FT

    u_safe = np.maximum(u_mph, 1.0e-6)
    f = 322.0 * np.power(0.474 * u_safe, -1.01)
    z_f = 1.055 * np.sqrt(f * ib_btu)
    h_c = np.maximum(h_ft, np.maximum(0.1, 2.2 * np.power(z_f, 0.337) - 4.0))
    ratio = np.maximum(1.0, z_f / h_c)
    d_flat_mi = 0.000718 * u_safe * np.sqrt(h_c) * (0.362 + 0.5 * np.sqrt(ratio) * np.log(ratio))
    drift_mi = 0.000278 * u_safe * np.power(z_f, 0.643)
    d_m = (d_flat_mi + drift_mi) * _MI_TO_M
    return np.where(u_mps > 0.0, d_m, 0.0)


def simulate_max_spot_distribution_m(
    cfg: SpottingConfig,
    *,
    n_fires: int = 2000,
    mean_spots_per_fire: float = 13.0,
    wind_mps_range: tuple[float, float] = (3.0, 20.0),
    intensity_kw_m_range: tuple[float, float] = (2000.0, 40000.0),
    seed: int = 0,
) -> dict[str, float]:
    """Sample single-fire maximum spotting distances for Storey et al. (2020a) sanity checks."""
    rng = np.random.default_rng(seed)
    winds = rng.uniform(wind_mps_range[0], wind_mps_range[1], size=n_fires)
    intens = np.exp(
        rng.uniform(math.log(intensity_kw_m_range[0]), math.log(intensity_kw_m_range[1]), size=n_fires)
    )
    # Zero-truncated Poisson spot counts around Storey (2020a) mean 13 spots/fire
    counts = np.maximum(1, rng.poisson(mean_spots_per_fire, size=n_fires))
    max_d = np.empty(n_fires, dtype=float)
    if cfg.kernel == "sardoy_lognormal":
        mus = sardoy_mu(winds, intens, cfg)
        for i in range(n_fires):
            max_d[i] = float(np.max(rng.lognormal(mean=mus[i], sigma=cfg.sigma, size=counts[i])))
    else:
        kappas = speer_kappa(winds, intens, cfg)
        for i in range(n_fires):
            u_max = rng.random() ** (1.0 / counts[i])
            max_d[i] = -math.log(max(1.0e-15, 1.0 - u_max)) / float(kappas[i])
    return {
        "mean_m": float(np.mean(max_d)),
        "median_m": float(np.median(max_d)),
        "p90_m": float(np.percentile(max_d, 90.0)),
        "p95_m": float(np.percentile(max_d, 95.0)),
        "p99_m": float(np.percentile(max_d, 99.0)),
        "max_m": float(np.max(max_d)),
    }


def _to_1d_broadcast(val: np.ndarray | float | bool, n: int, name: str, dtype: Any = float) -> np.ndarray:
    arr = np.asarray(val, dtype=dtype)
    if arr.ndim == 0:
        return np.full(n, arr.item(), dtype=dtype)
    if arr.shape == (n,):
        return arr
    raise ValueError(f"{name} must be scalar or shape ({n},), got {arr.shape}")


# ---------------------------------------------------------------------------
# 3. Vectorized Causal Spotting Evaluator
# ---------------------------------------------------------------------------

def _downwind_unit_vec(wind_from_deg: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    toward_rad = np.radians((wind_from_deg + 180.0) % 360.0)
    return np.sin(toward_rad), np.cos(toward_rad)


def _radial_area_kernel(
    r_eff: np.ndarray,
    log_r: np.ndarray,
    u_row: np.ndarray,
    ib_col: np.ndarray,
    cfg: SpottingConfig,
    *,
    d_param1: float = 0.0,
    d_param2: float = 0.0,
) -> np.ndarray:
    """Compute f(r) / r (m^-2) for the configured radial spotting law."""
    if cfg.kernel == "sardoy_lognormal":
        mu = sardoy_mu(u_row, ib_col, cfg) + d_param1
        sig = max(0.15, cfg.sigma + d_param2)
        z = (log_r - mu) / sig
        f_r = np.exp(np.clip(-0.5 * z * z, -700.0, 0.0)) / (r_eff * sig * SQRT_TWO_PI)
        return f_r / r_eff
    # Speer, Quaife & Sun (2026) exponential survival -> radial PDF kappa * exp(-kappa * r)
    sub_cfg = (
        cfg
        if (d_param1 == 0.0 and d_param2 == 0.0)
        else replace(
            cfg,
            speer_lambda_b0=cfg.speer_lambda_b0 * math.exp(-d_param1),
            speer_diffusivity_m2_s=cfg.speer_diffusivity_m2_s * math.exp(d_param2),
        )
    )
    kap = speer_kappa(u_row, ib_col, sub_cfg)
    return (kap * np.exp(np.clip(-kap * r_eff, -700.0, 0.0))) / r_eff


def evaluate_spotting_batch(
    road_xy: np.ndarray,
    t_eval_s: float,
    fire_xy: np.ndarray,
    fire_t_s: np.ndarray,
    *,
    wind_mps: np.ndarray | float,
    wind_from_deg: np.ndarray | float,
    dt_s: float = 3600.0,
    cell_area_m2: np.ndarray | float = DEFAULT_CELL_AREA_M2,
    fire_area_m2: np.ndarray | float | None = None,
    fire_intensity_kw_m: np.ndarray | float | None = None,
    fmc_dead_pct: np.ndarray | float = 6.0,
    fuel_temp_c: np.ndarray | float = 20.0,
    u_fuel_mps: np.ndarray | float | None = None,
    fuel_class: str = "fine_dead_default",
    lfm_pct: np.ndarray | float | None = None,
    lfm_extinction_pct: float | None = None,
    is_receptive_fuel: np.ndarray | bool = True,
    strict_causality: bool = True,
    compute_uncertainty: bool = False,
    cfg: SpottingConfig = SpottingConfig(),
) -> SpottingBatchResult:
    """Evaluate expected ember landings and spot-fire probability for M road cells.

    Strictly causal: raises ValueError when `strict_causality=True` and any
    `fire_t_s > t_eval_s + 1e-9`. Contains zero internal fire-front advection.
    """
    t_eval = float(t_eval_s)
    dt = float(dt_s)
    if not math.isfinite(t_eval):
        raise ValueError(f"t_eval_s must be finite, got {t_eval_s}")
    if dt <= 0.0 or not math.isfinite(dt):
        raise ValueError(f"dt_s must be finite and > 0, got {dt_s}")

    spec = get_fuel_class(fuel_class)
    r_xy = np.asarray(road_xy, dtype=float)
    if r_xy.ndim != 2 or r_xy.shape[1] != 2:
        raise ValueError(f"road_xy must have shape (M, 2), got {r_xy.shape}")
    m = r_xy.shape[0]

    ft = np.asarray(fire_t_s, dtype=float)
    f_xy = np.asarray(fire_xy, dtype=float)
    if ft.ndim != 1:
        raise ValueError(f"fire_t_s must be 1-D, got {ft.shape}")
    if ft.size == 0:
        f_xy = np.zeros((0, 2), dtype=float)
    elif f_xy.shape != (ft.size, 2):
        raise ValueError(f"fire_xy must have shape ({ft.size}, 2), got {f_xy.shape}")

    if ft.size > 0 and strict_causality and np.any(ft > t_eval + 1.0e-9):
        raise ValueError("Non-causal active-fire observation: fire_t_s > t_eval_s")

    u_arr = _to_1d_broadcast(wind_mps, m, "wind_mps", float)
    if np.any(u_arr < 0.0):
        raise ValueError("wind_mps must be >= 0")
    wd_arr = _to_1d_broadcast(wind_from_deg, m, "wind_from_deg", float)
    ac_arr = _to_1d_broadcast(cell_area_m2, m, "cell_area_m2", float)
    if np.any(ac_arr <= 0.0):
        raise ValueError("cell_area_m2 must be > 0")
    fmc_arr = _to_1d_broadcast(fmc_dead_pct, m, "fmc_dead_pct", float)
    tf_arr = _to_1d_broadcast(fuel_temp_c, m, "fuel_temp_c", float)
    # Default sub-canopy fuel-bed wind is 0.4 * U_10m when not explicitly supplied
    uf_arr = (
        0.4 * u_arr
        if u_fuel_mps is None
        else _to_1d_broadcast(u_fuel_mps, m, "u_fuel_mps", float)
    )
    lfm_arr = None if lfm_pct is None else _to_1d_broadcast(lfm_pct, m, "lfm_pct", float)
    rec_arr = _to_1d_broadcast(is_receptive_fuel, m, "is_receptive_fuel", bool)

    p_ign_flame = compute_p_ign_base(
        fmc_arr,
        fuel_temp_c=tf_arr,
        u_fuel_mps=uf_arr,
        fuel_class=fuel_class,
        lfm_pct=lfm_arr,
        lfm_extinction_pct=lfm_extinction_pct,
        is_receptive_fuel=rec_arr,
        flaming=True,
        cfg=cfg,
    )
    if cfg.ignition_model == "ellis":
        p_ign_glow = compute_p_ign_base(
            fmc_arr,
            fuel_temp_c=tf_arr,
            u_fuel_mps=uf_arr,
            fuel_class=fuel_class,
            lfm_pct=lfm_arr,
            lfm_extinction_pct=lfm_extinction_pct,
            is_receptive_fuel=rec_arr,
            flaming=False,
            cfg=cfg,
        )
    else:
        p_ign_glow = None

    exp_land = np.zeros(m, dtype=float)
    exp_ign = np.zeros(m, dtype=float)
    uq_q05 = np.zeros(m, dtype=float) if compute_uncertainty else None
    uq_q50 = np.zeros(m, dtype=float) if compute_uncertainty else None
    uq_q95 = np.zeros(m, dtype=float) if compute_uncertainty else None

    if m == 0 or ft.size == 0 or cfg.ember_flux_n0 == 0.0:
        return SpottingBatchResult(
            expected_landings=exp_land,
            expected_ignitions=exp_ign,
            p_spot=np.zeros(m, dtype=float),
            p_ign_base=p_ign_flame,
            active_sources_count=0,
            kernel=cfg.kernel,
            ignition_model=cfg.ignition_model,
            fuel_class=fuel_class,
            p_spot_q05=uq_q05,
            p_spot_q50=uq_q50,
            p_spot_q95=uq_q95,
        )

    causal = ft <= t_eval + 1.0e-9
    ages_all = np.maximum(0.0, t_eval - ft)
    if cfg.use_burnout:
        active = causal & (ages_all <= cfg.flaming_residence_s)
    else:
        active = causal
    n_active = int(np.sum(active))
    if n_active == 0:
        return SpottingBatchResult(
            expected_landings=exp_land,
            expected_ignitions=exp_ign,
            p_spot=np.zeros(m, dtype=float),
            p_ign_base=p_ign_flame,
            active_sources_count=0,
            kernel=cfg.kernel,
            ignition_model=cfg.ignition_model,
            fuel_class=fuel_class,
            p_spot_q05=uq_q05,
            p_spot_q50=uq_q50,
            p_spot_q95=uq_q95,
        )

    s_xy = f_xy[active]
    s_ages = ages_all[active]
    s_phi = flaming_burnout_multiplier(s_ages, cfg) if cfg.use_burnout else np.ones(n_active, dtype=float)  # type: ignore[arg-type]

    if fire_area_m2 is None:
        s_area = np.full(n_active, cfg.default_source_area_m2, dtype=float)
    else:
        fa_all = _to_1d_broadcast(fire_area_m2, ft.size, "fire_area_m2", float)
        s_area = np.maximum(0.0, fa_all[active])

    if fire_intensity_kw_m is None:
        s_ib = np.full(n_active, cfg.default_intensity_kw_m, dtype=float)
    else:
        fi_all = _to_1d_broadcast(fire_intensity_kw_m, ft.size, "fire_intensity_kw_m", float)
        s_ib = np.maximum(I_MIN_KW_M, fi_all[active])

    # Source emitted ember count over dt: N_dot_src * A_s * phi * dt
    s_emitted = cfg.ember_flux_n0 * np.power(s_ib / I_REF_KW_M, cfg.gamma_i) * s_area * s_phi * dt
    sx = s_xy[:, 0][None, :]   # (1, S)
    sy = s_xy[:, 1][None, :]   # (1, S)
    ib_col = s_ib[None, :]     # (1, S)
    em_col = s_emitted[None, :]

    ux_all, uy_all = _downwind_unit_vec(wd_arr)
    ktheta_all = von_mises_kappa(u_arr, cfg)
    max_r_sq = None if cfg.max_range_m is None else float(cfg.max_range_m) ** 2
    s_xmin, s_xmax = float(np.min(s_xy[:, 0])), float(np.max(s_xy[:, 0]))
    s_ymin, s_ymax = float(np.min(s_xy[:, 1])), float(np.max(s_xy[:, 1]))

    if compute_uncertainty:
        rel_p_lo = spec.p_ign_mult_lo / max(1.0e-9, spec.p_ign_mult)
        rel_p_hi = spec.p_ign_mult_hi / max(1.0e-9, spec.p_ign_mult)
        n_mults = np.array([cfg.uq_n_src_mult_lo, 1.0, cfg.uq_n_src_mult_hi], dtype=float)
        p_mults = np.array([rel_p_lo, 1.0, rel_p_hi], dtype=float)
        outer_mults = (n_mults[:, None] * p_mults[None, :]).ravel()  # (9,)

    cs = cfg.chunk_size
    for i0 in range(0, m, cs):
        i1 = min(m, i0 + cs)
        cx = r_xy[i0:i1, 0]
        cy = r_xy[i0:i1, 1]

        if cfg.max_range_m is not None:
            mr = float(cfg.max_range_m)
            in_box = (
                (cx >= s_xmin - mr)
                & (cx <= s_xmax + mr)
                & (cy >= s_ymin - mr)
                & (cy <= s_ymax + mr)
            )
            if not np.any(in_box):
                continue
            local_idx = np.flatnonzero(in_box)
        else:
            local_idx = None

        if local_idx is not None:
            g_idx = i0 + local_idx
            rx = cx[local_idx, None] - sx
            ry = cy[local_idx, None] - sy
        else:
            g_idx = slice(i0, i1)
            rx = cx[:, None] - sx
            ry = cy[:, None] - sy

        r_sq = rx * rx + ry * ry
        r_raw = np.sqrt(r_sq)
        r_eff = np.maximum(r_raw, cfg.min_distance_m)
        r_dir_safe = np.maximum(r_raw, 1.0e-12)

        ux = ux_all[g_idx][:, None]
        uy = uy_all[g_idx][:, None]
        u_row = u_arr[g_idx][:, None]
        kt_row = ktheta_all[g_idx][:, None]
        ac_row = ac_arr[g_idx][:, None]

        along = rx * ux + ry * uy
        cos_dtheta = np.where(r_raw > 1.0e-12, np.clip(along / r_dir_safe, -1.0, 1.0), 1.0)
        h_vm = von_mises_pdf(cos_dtheta, kt_row)
        if max_r_sq is not None:
            h_vm = np.where(r_sq <= max_r_sq, h_vm, 0.0)

        log_r = np.log(r_eff)
        w_pair = em_col * h_vm * ac_row  # (chunk, S)

        if cfg.ignition_model == "ellis" and p_ign_glow is not None:
            ff = sardoy_flaming_fraction(r_eff, u_row, cfg)
            p_eff = ff * p_ign_flame[g_idx][:, None] + (1.0 - ff) * p_ign_glow[g_idx][:, None]
        else:
            f_st = sardoy_landing_state_factor(r_eff, u_row, cfg)
            p_eff = f_st * p_ign_flame[g_idx][:, None]

        k_rad0 = _radial_area_kernel(r_eff, log_r, u_row, ib_col, cfg)
        n_pair0 = w_pair * k_rad0
        exp_land[g_idx] = np.sum(n_pair0, axis=1)
        lam0 = np.sum(n_pair0 * p_eff, axis=1)
        exp_ign[g_idx] = lam0

        if compute_uncertainty and uq_q05 is not None and uq_q50 is not None and uq_q95 is not None:
            n_c = lam0.shape[0]
            lam_variants = np.empty((n_c, len(_KERNEL_UQ_OFFSETS)), dtype=float)
            lam_variants[:, 0] = lam0
            wp = w_pair * p_eff
            for j, (s1, s2) in enumerate(_KERNEL_UQ_OFFSETS[1:], start=1):
                k_rad_j = _radial_area_kernel(
                    r_eff,
                    log_r,
                    u_row,
                    ib_col,
                    cfg,
                    d_param1=s1 * cfg.uq_delta_mu,
                    d_param2=s2 * cfg.uq_delta_sigma,
                )
                lam_variants[:, j] = np.sum(wp * k_rad_j, axis=1)
            # 5 x 9 = 45 deterministic ensemble draws of lambda_c -> quantiles of P_spot
            all_lam = (lam_variants[:, :, None] * outer_mults[None, None, :]).reshape(n_c, -1)
            all_p = -np.expm1(-np.maximum(0.0, all_lam))
            qs = np.percentile(all_p, [5.0, 50.0, 95.0], axis=1)
            uq_q05[g_idx] = qs[0]
            uq_q50[g_idx] = qs[1]
            uq_q95[g_idx] = qs[2]

    p_spot = -np.expm1(-np.maximum(0.0, exp_ign))
    return SpottingBatchResult(
        expected_landings=exp_land,
        expected_ignitions=exp_ign,
        p_spot=p_spot,
        p_ign_base=p_ign_flame,
        active_sources_count=n_active,
        kernel=cfg.kernel,
        ignition_model=cfg.ignition_model,
        fuel_class=fuel_class,
        p_spot_q05=uq_q05,
        p_spot_q50=uq_q50,
        p_spot_q95=uq_q95,
    )


def evaluate_spotting_point(
    road_xy: tuple[float, float],
    t_eval_s: float,
    fire_xy: np.ndarray,
    fire_t_s: np.ndarray,
    *,
    wind_mps: float,
    wind_from_deg: float,
    dt_s: float = 3600.0,
    cell_area_m2: float = DEFAULT_CELL_AREA_M2,
    fire_area_m2: np.ndarray | float | None = None,
    fire_intensity_kw_m: np.ndarray | float | None = None,
    fmc_dead_pct: float = 6.0,
    fuel_temp_c: float = 20.0,
    u_fuel_mps: float | None = None,
    fuel_class: str = "fine_dead_default",
    lfm_pct: float | None = None,
    lfm_extinction_pct: float | None = None,
    is_receptive_fuel: bool = True,
    strict_causality: bool = True,
    compute_uncertainty: bool = False,
    cfg: SpottingConfig = SpottingConfig(),
) -> SpottingPointResult:
    """Single-point convenience wrapper around `evaluate_spotting_batch`."""
    res = evaluate_spotting_batch(
        road_xy=np.array([[float(road_xy[0]), float(road_xy[1])]], dtype=float),
        t_eval_s=t_eval_s,
        fire_xy=fire_xy,
        fire_t_s=fire_t_s,
        wind_mps=wind_mps,
        wind_from_deg=wind_from_deg,
        dt_s=dt_s,
        cell_area_m2=cell_area_m2,
        fire_area_m2=fire_area_m2,
        fire_intensity_kw_m=fire_intensity_kw_m,
        fmc_dead_pct=fmc_dead_pct,
        fuel_temp_c=fuel_temp_c,
        u_fuel_mps=u_fuel_mps,
        fuel_class=fuel_class,
        lfm_pct=lfm_pct,
        lfm_extinction_pct=lfm_extinction_pct,
        is_receptive_fuel=is_receptive_fuel,
        strict_causality=strict_causality,
        compute_uncertainty=compute_uncertainty,
        cfg=cfg,
    )
    return SpottingPointResult(
        expected_landings=float(res.expected_landings[0]),
        expected_ignitions=float(res.expected_ignitions[0]),
        p_spot=float(res.p_spot[0]),
        p_ign_base=float(res.p_ign_base[0]),
        active_sources_count=res.active_sources_count,
        kernel=res.kernel,
        ignition_model=res.ignition_model,
        fuel_class=res.fuel_class,
        p_spot_q05=None if res.p_spot_q05 is None else float(res.p_spot_q05[0]),
        p_spot_q50=None if res.p_spot_q50 is None else float(res.p_spot_q50[0]),
        p_spot_q95=None if res.p_spot_q95 is None else float(res.p_spot_q95[0]),
    )


# ---------------------------------------------------------------------------
# 4. PASS-4 v3 Coupling (Preserves Exact CIV <= VAN <= ENG Monotonicity)
# ---------------------------------------------------------------------------

def couple_pass4_v3_with_spotting(
    eval_v3: PASS4Evaluation,
    p_spot: float,
    *,
    p_spot_q05: float | None = None,
    p_spot_q95: float | None = None,
    block_threshold: float = P_PASSABLE_BLOCK_THRESHOLD,
    human_review_band: tuple[float, float] = HUMAN_REVIEW_PROB_BAND,
) -> CoupledPass4SpottingEvaluation:
    """Combine a PASS-4 v3 evaluation with P_spot via p_passable_total = p_v3 * (1 - P_spot).

    Because `1 - P_spot in [0, 1]` is class-independent and non-negative, this preserves
    exact `CIV <= VAN <= ENG` passability ordering and monotonic blocking across classes.
    """
    ps = float(p_spot)
    if not (0.0 <= ps <= 1.0) or not math.isfinite(ps):
        raise ValueError(f"p_spot must be in [0, 1], got {p_spot}")
    pv3 = min(1.0, max(0.0, float(eval_v3.p_passable)))
    p_tot = min(1.0, max(0.0, pv3 * (1.0 - ps)))
    p_blk = 1.0 - p_tot

    if not eval_v3.telemetry_observed:
        return CoupledPass4SpottingEvaluation(
            vehicle_class=eval_v3.vehicle_class,
            p_passable_v3=pv3,
            p_spot=ps,
            p_passable_total=p_tot,
            p_blocked=p_blk,
            blocked=True,
            status=PassabilityStatus.UNKNOWN_UNOBSERVED,
            dominant_mechanism_label=HazardMechanism.TELEMETRY_GAP.value,
            speed_factor=0.0,
            telemetry_observed=False,
            requires_human_review=True,
            spotting_caused_block=False,
            base_eval=eval_v3,
            p_spot_q05=p_spot_q05,
            p_spot_q95=p_spot_q95,
        )

    spotting_flipped = (not eval_v3.blocked) and (p_tot < float(block_threshold))
    blocked = bool(eval_v3.blocked or spotting_flipped)
    if spotting_flipped:
        status = PassabilityStatus.BLOCKED
        dom_label = "SPOTTING"
        spd = 0.0
    elif blocked:
        status = eval_v3.status
        dom_label = eval_v3.dominant_mechanism.value
        spd = 0.0
    else:
        status = eval_v3.status
        dom_label = eval_v3.dominant_mechanism.value
        spd = float(eval_v3.speed_factor)

    lo_hr, hi_hr = human_review_band
    uq_crosses = False
    if p_spot_q05 is not None and p_spot_q95 is not None:
        p_tot_hi = pv3 * (1.0 - float(p_spot_q05))
        p_tot_lo = pv3 * (1.0 - float(p_spot_q95))
        uq_crosses = (p_tot_lo < float(block_threshold)) != (p_tot_hi < float(block_threshold))
    req_hr = bool(eval_v3.requires_human_review or (lo_hr <= p_tot <= hi_hr) or uq_crosses)

    return CoupledPass4SpottingEvaluation(
        vehicle_class=eval_v3.vehicle_class,
        p_passable_v3=pv3,
        p_spot=ps,
        p_passable_total=p_tot,
        p_blocked=p_blk,
        blocked=blocked,
        status=status,
        dominant_mechanism_label=dom_label,
        speed_factor=spd,
        telemetry_observed=True,
        requires_human_review=req_hr,
        spotting_caused_block=spotting_flipped,
        base_eval=eval_v3,
        p_spot_q05=p_spot_q05,
        p_spot_q95=p_spot_q95,
    )


__all__ = [
    "DEFAULT_CELL_AREA_M2",
    "DEFAULT_LFM_EXTINCTION_PCT",
    "DEFAULT_MIN_DISTANCE_M",
    "FUEL_CLASSES",
    "I_MIN_KW_M",
    "I_REF_KW_M",
    "U_MIN_MPS",
    "U_REF_MPS",
    "VALID_IGNITION_MODELS",
    "VALID_KERNELS",
    "CoupledPass4SpottingEvaluation",
    "FuelClassSpec",
    "SpottingBatchResult",
    "SpottingConfig",
    "SpottingPointResult",
    "albini_1983_dmax_m",
    "compute_p_ign_base",
    "compute_receptivity_mask",
    "couple_pass4_v3_with_spotting",
    "ellis_2015_p_ign",
    "evaluate_spotting_batch",
    "evaluate_spotting_point",
    "get_fuel_class",
    "sardoy_flaming_fraction",
    "sardoy_landing_state_factor",
    "sardoy_mu",
    "schroeder_1969_p_ign",
    "simard_1968_emc_pct",
    "simulate_max_spot_distribution_m",
    "speer_kappa",
    "speer_survival",
    "von_mises_kappa",
    "von_mises_pdf",
]
