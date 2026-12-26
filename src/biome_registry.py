"""Sub-Swarm 2: Zero-Overhead Country/Biome Dispatch Registry (AST-Pure Layer 3).

Applies `principle-model-the-domain` to replace scattered biome/country conditionals with an
immutable, import-time compiled registry of typed `BiomeProfile` records (`@dataclass(frozen=True,
slots=True)` inside `MappingProxyType`):
  - `US_WUI_CANYON` (`US`): Sheriff/Genasys zone staging, Caltrans PeMS multi-lane freeways,
    Carr 2018 empirical 19.02% shadow evacuation multiplier, single-spine canyon unlocking.
  - `KR_MOUNTAIN_PINE` (`KR`): Steep > 20 deg Jirisan/Taebaek `Pinus densiflora` ridges,
    narrow rural valley throats, KEC Dataset 148 expressway VDS, elderly non-driving village
    fleets, Korean stand-type fuel/slope metadata (zero Layer 1/2 code imports).
  - `CA_BOREAL_HIGHWAY` (`CA`): Canadian boreal subalpine single-highway tourist surges,
    long inter-town distances, sparse communications tower redundancy.
  - `AU_EUCALYPTUS_BLACKOUT` (`AU`): Australian dry eucalyptus cool-change wind reversals,
    long-range bark ember corridor buffers, power/telecom blackout persistence.

Strict Isolation & Zero-Overhead Invariants:
  1. Zero cross-country rule contamination: `BiomeContaminationError` is raised immediately
     if a caller attempts to dispatch a biome under a mismatched `country_code` or fire ID.
     US parameters (e.g., Carr shadow evac, Genasys staging) never exist on KR/CA/AU profiles
     and vice versa.
  2. Zero per-tick overhead (`<= 2.0%` latency and `<= 2.0%` peak memory vs. `C4_AMR_Graph`
     baseline): biome parameters are resolved ONCE at router construction time into compiled
     scalar attributes with ZERO per-tick dict lookups and ZERO per-edge allocations.
  3. Zero Layer 1/2 wildfire-physics imports (AST-pure Layer 3).
"""
from __future__ import annotations

from dataclasses import dataclass, replace
from enum import Enum
import math
from types import MappingProxyType
from typing import Any, Mapping, Sequence

from .dynamic_router import ExitCorridor, RouterConfig
from .exp18_adaptive_multiepoch_synthesis import (
    AdaptiveDualMapRouter,
    Exp18ArmConfig,
    Exp18SkeletonBundle,
)
from .traffic_realism import ContraflowTransitionSpec


# ---------------------------------------------------------------------------
# 1. Domain Enums & Isolation Exceptions
# ---------------------------------------------------------------------------

class BiomeId(str, Enum):
    US_WUI_CANYON = "US_WUI_CANYON"
    KR_MOUNTAIN_PINE = "KR_MOUNTAIN_PINE"
    CA_BOREAL_HIGHWAY = "CA_BOREAL_HIGHWAY"
    AU_EUCALYPTUS_BLACKOUT = "AU_EUCALYPTUS_BLACKOUT"


class CountryCode(str, Enum):
    US = "US"
    KR = "KR"
    CA = "CA"
    AU = "AU"


class BiomeContaminationError(ValueError):
    """Raised when a cross-country biome dispatch or rule contamination is attempted."""


_RAW_COUNTRY_MAP: dict[CountryCode, tuple[BiomeId, ...]] = {
    CountryCode.US: (BiomeId.US_WUI_CANYON,),
    CountryCode.KR: (BiomeId.KR_MOUNTAIN_PINE,),
    CountryCode.CA: (BiomeId.CA_BOREAL_HIGHWAY,),
    CountryCode.AU: (BiomeId.AU_EUCALYPTUS_BLACKOUT,),
}
COUNTRY_TO_BIOMES: Mapping[CountryCode, tuple[BiomeId, ...]] = MappingProxyType(_RAW_COUNTRY_MAP)

_COUNTRY_PROTOCOL_PREFIX: dict[CountryCode, str] = {
    CountryCode.US: "US_",
    CountryCode.KR: "KR_",
    CountryCode.CA: "CA_",
    CountryCode.AU: "AU_",
}
_COUNTRY_SENSOR_MARKERS: dict[CountryCode, tuple[str, ...]] = {
    CountryCode.US: ("CALTRANS", "PEMS", "US_"),
    CountryCode.KR: ("KEC", "KR_"),
    CountryCode.CA: ("CA_",),
    CountryCode.AU: ("AU_",),
}
_COUNTRY_CANONICAL_FIRES: dict[CountryCode, frozenset[str]] = {
    CountryCode.US: frozenset({
        "camp_fire_2018",
        "camp_2018",
        "palisades_2025",
        "eaton_2025",
        "lahaina_2023",
        "kincade_2019",
        "glass_2020",
        "silverado_2020",
    }),
    CountryCode.KR: frozenset({
        "uiseong_yeongdeok_2025",
        "uljin_samcheok_2022",
        "gangneung_2023",
    }),
    CountryCode.CA: frozenset({
        "fort_mcmurray_2016",
        "jasper_2024",
        "lytton_2021",
        "kelowna_2023",
    }),
    CountryCode.AU: frozenset({
        "black_saturday_2009",
        "black_summer_2019",
        "mallacoota_2019",
        "cobargo_2019",
    }),
}
_CANONICAL_FIRE_OWNER: dict[str, CountryCode] = {
    fid: cc for cc, fids in _COUNTRY_CANONICAL_FIRES.items() for fid in fids
}
_US_CARR_SHADOW_EVAC_MULT = 1.1902


# ---------------------------------------------------------------------------
# 2. Frozen Slotted Profile Types (Zero Per-Tick Dict Lookups)
# ---------------------------------------------------------------------------

@dataclass(frozen=True, slots=True)
class BiomeRoutingParams:
    """Compiled scalar routing & leave-by parameters applied once at router initialization."""

    shadow_evac_multiplier: float
    default_occupancy: float
    mobilization_horizon_s: int
    use_single_spine_canyon_gate: bool
    jam_mult_threshold: float
    collector_min_cap_vps: float
    conservative_portal_margin_s: int
    capacity_scale_default: float
    free_flow_speed_scale_default: float
    blackout_persistence_s: int
    contraflow_clearing_delay_s: float
    contraflow_ramp_duration_s: float
    contraflow_capacity_gain_frac: float

    def __post_init__(self) -> None:
        if (not math.isfinite(self.shadow_evac_multiplier)) or self.shadow_evac_multiplier < 1.0:
            raise ValueError(f"shadow_evac_multiplier must be finite and >= 1.0, got {self.shadow_evac_multiplier}")
        if (not math.isfinite(self.default_occupancy)) or self.default_occupancy <= 0.0:
            raise ValueError(f"default_occupancy must be finite and > 0, got {self.default_occupancy}")
        if self.mobilization_horizon_s <= 0:
            raise ValueError(f"mobilization_horizon_s must be > 0, got {self.mobilization_horizon_s}")
        if (not math.isfinite(self.jam_mult_threshold)) or self.jam_mult_threshold <= 0.0:
            raise ValueError(f"jam_mult_threshold must be finite and > 0, got {self.jam_mult_threshold}")
        if (not math.isfinite(self.collector_min_cap_vps)) or self.collector_min_cap_vps <= 0.0:
            raise ValueError(f"collector_min_cap_vps must be finite and > 0, got {self.collector_min_cap_vps}")
        if self.conservative_portal_margin_s < 0:
            raise ValueError(
                f"conservative_portal_margin_s must be >= 0 (G1 conservatism), got {self.conservative_portal_margin_s}"
            )
        if (not math.isfinite(self.capacity_scale_default)) or self.capacity_scale_default <= 0.0:
            raise ValueError(f"capacity_scale_default must be finite and > 0, got {self.capacity_scale_default}")
        if (not math.isfinite(self.free_flow_speed_scale_default)) or self.free_flow_speed_scale_default <= 0.0:
            raise ValueError(
                f"free_flow_speed_scale_default must be finite and > 0, got {self.free_flow_speed_scale_default}"
            )
        if self.blackout_persistence_s < 0:
            raise ValueError(f"blackout_persistence_s must be >= 0, got {self.blackout_persistence_s}")
        if (not math.isfinite(self.contraflow_clearing_delay_s)) or self.contraflow_clearing_delay_s < 0.0:
            raise ValueError(f"contraflow_clearing_delay_s must be finite and >= 0, got {self.contraflow_clearing_delay_s}")
        if (not math.isfinite(self.contraflow_ramp_duration_s)) or self.contraflow_ramp_duration_s < 0.0:
            raise ValueError(f"contraflow_ramp_duration_s must be finite and >= 0, got {self.contraflow_ramp_duration_s}")
        if (not math.isfinite(self.contraflow_capacity_gain_frac)) or not (0.0 <= self.contraflow_capacity_gain_frac <= 1.5):
            raise ValueError(
                f"contraflow_capacity_gain_frac must be finite and in [0.0, 1.5], got {self.contraflow_capacity_gain_frac}"
            )


def _validate_profile_country_isolation(
    profile: BiomeProfile,
    expected_country: CountryCode,
    *,
    fire_id: str | None = None,
) -> None:
    """Single source of truth enforcing complete structural country isolation on `BiomeProfile`."""
    if profile.country_code != expected_country:
        raise BiomeContaminationError(
            f"Profile country {profile.country_code.value} != expected {expected_country.value}"
        )
    allowed_biomes = COUNTRY_TO_BIOMES.get(expected_country, ())
    if profile.biome_id not in allowed_biomes:
        raise BiomeContaminationError(
            f"Biome {profile.biome_id.value} does not belong to country {expected_country.value} "
            f"(allowed={tuple(b.value for b in allowed_biomes)})"
        )
    expected_tag = f"{expected_country.value}::{profile.biome_id.value}"
    if profile.isolation_tag != expected_tag:
        raise BiomeContaminationError(
            f"Isolation tag mismatch: got {profile.isolation_tag!r}, expected {expected_tag!r}"
        )

    dom = profile.domain
    if expected_country != CountryCode.US:
        if dom.us_genasys_zone_staging or dom.us_pems_multilane_freeway:
            raise BiomeContaminationError(f"US rules contaminated non-US profile {profile.biome_id.value}")
        if abs(float(profile.routing.shadow_evac_multiplier) - _US_CARR_SHADOW_EVAC_MULT) < 1.0e-4:
            raise BiomeContaminationError(
                f"US Carr 2018 shadow_evac_multiplier ({_US_CARR_SHADOW_EVAC_MULT}) contaminated "
                f"{expected_country.value} profile {profile.biome_id.value}"
            )
    if expected_country != CountryCode.KR:
        if (
            dom.kr_steep_pine_ridge_gt20deg
            or dom.kr_elderly_nondriving_fleet_priority
            or dom.kr_stand_type_fuel_slope_mode != "none"
        ):
            raise BiomeContaminationError(f"KR rules contaminated non-KR profile {profile.biome_id.value}")
    if expected_country != CountryCode.CA:
        if dom.ca_boreal_tourist_surge or dom.ca_sparse_tower_redundancy:
            raise BiomeContaminationError(f"CA rules contaminated non-CA profile {profile.biome_id.value}")
    if expected_country != CountryCode.AU:
        if dom.au_cool_change_wind_reversal_guard or dom.au_power_telecom_blackout_persistence:
            raise BiomeContaminationError(f"AU rules contaminated non-AU profile {profile.biome_id.value}")

    proto_up = str(dom.agency_staging_protocol).strip().upper()
    req_prefix = _COUNTRY_PROTOCOL_PREFIX[expected_country]
    if not proto_up.startswith(req_prefix):
        raise BiomeContaminationError(
            f"agency_staging_protocol {dom.agency_staging_protocol!r} must start with {req_prefix!r} "
            f"for country {expected_country.value}"
        )
    if expected_country != CountryCode.US and "GENASYS" in proto_up:
        raise BiomeContaminationError(
            f"US Genasys protocol {dom.agency_staging_protocol!r} contaminated {expected_country.value}"
        )

    sensor_up = str(dom.traffic_sensor_source).strip().upper()
    if not any(tok in sensor_up for tok in _COUNTRY_SENSOR_MARKERS[expected_country]):
        raise BiomeContaminationError(
            f"traffic_sensor_source {dom.traffic_sensor_source!r} is not valid for country {expected_country.value}"
        )
    for other_cc, markers in _COUNTRY_SENSOR_MARKERS.items():
        if other_cc == expected_country:
            continue
        if any(tok in sensor_up for tok in markers):
            raise BiomeContaminationError(
                f"{other_cc.value} traffic_sensor_source {dom.traffic_sensor_source!r} contaminated "
                f"{expected_country.value} profile {profile.biome_id.value}"
            )

    for raw_fid in profile.canonical_fire_ids:
        fid_l = str(raw_fid).strip().lower()
        owner_cc = _CANONICAL_FIRE_OWNER.get(fid_l)
        if owner_cc is not None and owner_cc != expected_country:
            raise BiomeContaminationError(
                f"Canonical fire {fid_l!r} belongs to {owner_cc.value}, cannot appear on "
                f"{expected_country.value} profile {profile.biome_id.value}"
            )

    if fire_id is not None:
        fid = str(fire_id).strip().lower()
        known_cc = _CANONICAL_FIRE_OWNER.get(fid)
        if known_cc is not None and known_cc != expected_country:
            raise BiomeContaminationError(
                f"Fire {fid!r} belongs to country {known_cc.value}, not {expected_country.value}"
            )
        if "FIRE_ID_TO_BIOME" in globals():
            known_bid = FIRE_ID_TO_BIOME.get(fid)
            if known_bid is not None and known_bid != profile.biome_id:
                raise BiomeContaminationError(
                    f"Fire {fid!r} maps to {known_bid.value}, not {profile.biome_id.value}"
                )


@dataclass(frozen=True, slots=True)
class BiomeDomainSpec:
    """Country-isolated operational & environmental metadata (pure Layer 3 descriptors)."""

    agency_staging_protocol: str
    traffic_sensor_source: str
    dominant_fuel_morphology: str
    slope_convection_deg_threshold: float
    wind_reversal_deg_trigger: float
    ember_corridor_buffer_m: float
    # Country-specific operational flags (strictly isolated per country!)
    us_genasys_zone_staging: bool = False
    us_pems_multilane_freeway: bool = False
    kr_steep_pine_ridge_gt20deg: bool = False
    kr_elderly_nondriving_fleet_priority: bool = False
    kr_stand_type_fuel_slope_mode: str = "none"
    ca_boreal_tourist_surge: bool = False
    ca_sparse_tower_redundancy: bool = False
    au_cool_change_wind_reversal_guard: bool = False
    au_power_telecom_blackout_persistence: bool = False


@dataclass(frozen=True, slots=True)
class BiomeProfile:
    """Immutable compiled dispatch record for one country/biome operational domain."""

    biome_id: BiomeId
    country_code: CountryCode
    display_name: str
    isolation_tag: str
    routing: BiomeRoutingParams
    domain: BiomeDomainSpec
    contraflow_spec: ContraflowTransitionSpec
    canonical_fire_ids: tuple[str, ...]

    def __post_init__(self) -> None:
        _validate_profile_country_isolation(self, self.country_code)


# ---------------------------------------------------------------------------
# 3. Import-Time Compiled Immutable Registry Singleton
# ---------------------------------------------------------------------------

_US_WUI_CANYON = BiomeProfile(
    biome_id=BiomeId.US_WUI_CANYON,
    country_code=CountryCode.US,
    display_name="United States WUI Canyon & Multi-Lane Freeway",
    isolation_tag="US::US_WUI_CANYON",
    routing=BiomeRoutingParams(
        shadow_evac_multiplier=1.1902,     # Carr 2018 empirical 19.02% shadow evacuation
        default_occupancy=2.2,
        mobilization_horizon_s=7200,
        use_single_spine_canyon_gate=True,
        jam_mult_threshold=2.5,
        collector_min_cap_vps=0.24,
        conservative_portal_margin_s=0,
        capacity_scale_default=1.0,
        free_flow_speed_scale_default=1.0,
        blackout_persistence_s=1800,
        contraflow_clearing_delay_s=600.0,
        contraflow_ramp_duration_s=600.0,
        contraflow_capacity_gain_frac=0.65,
    ),
    domain=BiomeDomainSpec(
        agency_staging_protocol="US_SHERIFF_GENASYS_ZONES",
        traffic_sensor_source="Caltrans_PeMS_5min",
        dominant_fuel_morphology="chaparral_wui_canyon_mixed_conifer",
        slope_convection_deg_threshold=25.0,
        wind_reversal_deg_trigger=120.0,
        ember_corridor_buffer_m=800.0,
        us_genasys_zone_staging=True,
        us_pems_multilane_freeway=True,
    ),
    contraflow_spec=ContraflowTransitionSpec(
        clearing_delay_s=600.0,
        ramp_duration_s=600.0,
        capacity_gain_frac=0.65,
        clearing_staging_drag=1.0,
        release_ramp_s=300.0,
    ),
    canonical_fire_ids=(
        "camp_fire_2018",
        "camp_2018",
        "palisades_2025",
        "eaton_2025",
        "lahaina_2023",
        "kincade_2019",
        "glass_2020",
        "silverado_2020",
    ),
)

_KR_MOUNTAIN_PINE = BiomeProfile(
    biome_id=BiomeId.KR_MOUNTAIN_PINE,
    country_code=CountryCode.KR,
    display_name="Korea Steep Mountain Pinus densiflora & Rural Valley",
    isolation_tag="KR::KR_MOUNTAIN_PINE",
    routing=BiomeRoutingParams(
        shadow_evac_multiplier=1.00,       # Zero US Carr shadow evac contamination
        default_occupancy=2.6,             # Rural village family/shared vehicle occupancy
        mobilization_horizon_s=5400,
        use_single_spine_canyon_gate=True,
        jam_mult_threshold=2.5,
        collector_min_cap_vps=0.24,
        conservative_portal_margin_s=0,    # Exact baseline parity unless slope margin opted in
        capacity_scale_default=1.0,
        free_flow_speed_scale_default=1.0,
        blackout_persistence_s=2400,
        contraflow_clearing_delay_s=900.0, # KEC tunnel/bridge clearing interval
        contraflow_ramp_duration_s=600.0,
        contraflow_capacity_gain_frac=0.55,
    ),
    domain=BiomeDomainSpec(
        agency_staging_protocol="KR_MUNICIPAL_VILLAGE_DISPATCH",
        traffic_sensor_source="KEC_Dataset148_VDS_15min",
        dominant_fuel_morphology="jirisan_taebaek_pinus_densiflora_steep_ridge",
        slope_convection_deg_threshold=20.0,
        wind_reversal_deg_trigger=120.0,
        ember_corridor_buffer_m=1000.0,
        kr_steep_pine_ridge_gt20deg=True,
        kr_elderly_nondriving_fleet_priority=True,
        kr_stand_type_fuel_slope_mode="kr_nifos_pinus_densiflora_gt20deg",
    ),
    contraflow_spec=ContraflowTransitionSpec(
        clearing_delay_s=900.0,
        ramp_duration_s=600.0,
        capacity_gain_frac=0.55,
        clearing_staging_drag=1.0,
        release_ramp_s=300.0,
    ),
    canonical_fire_ids=(
        "uiseong_yeongdeok_2025",
        "uljin_samcheok_2022",
        "gangneung_2023",
    ),
)

_CA_BOREAL_HIGHWAY = BiomeProfile(
    biome_id=BiomeId.CA_BOREAL_HIGHWAY,
    country_code=CountryCode.CA,
    display_name="Canada Boreal Subalpine Single-Highway Tourist Corridor",
    isolation_tag="CA::CA_BOREAL_HIGHWAY",
    routing=BiomeRoutingParams(
        shadow_evac_multiplier=1.35,       # Seasonal park/resort tourist surge
        default_occupancy=2.4,
        mobilization_horizon_s=9000,       # Long inter-town egress distance
        use_single_spine_canyon_gate=False,# No urban residential alley bypasses on boreal trunk
        jam_mult_threshold=3.0,
        collector_min_cap_vps=0.30,
        conservative_portal_margin_s=300,  # Sparse tower relay margin (strictly conservative)
        capacity_scale_default=1.0,
        free_flow_speed_scale_default=1.0,
        blackout_persistence_s=3600,
        contraflow_clearing_delay_s=900.0,
        contraflow_ramp_duration_s=900.0,
        contraflow_capacity_gain_frac=0.70,
    ),
    domain=BiomeDomainSpec(
        agency_staging_protocol="CA_PROVINCIAL_RCMP_HIGHWAY",
        traffic_sensor_source="CA_Provincial_ATR_Loop",
        dominant_fuel_morphology="boreal_subalpine_spruce_pine",
        slope_convection_deg_threshold=22.0,
        wind_reversal_deg_trigger=120.0,
        ember_corridor_buffer_m=1200.0,
        ca_boreal_tourist_surge=True,
        ca_sparse_tower_redundancy=True,
    ),
    contraflow_spec=ContraflowTransitionSpec(
        clearing_delay_s=900.0,
        ramp_duration_s=900.0,
        capacity_gain_frac=0.70,
        clearing_staging_drag=1.0,
        release_ramp_s=450.0,
    ),
    canonical_fire_ids=(
        "fort_mcmurray_2016",
        "jasper_2024",
        "lytton_2021",
        "kelowna_2023",
    ),
)

_AU_EUCALYPTUS_BLACKOUT = BiomeProfile(
    biome_id=BiomeId.AU_EUCALYPTUS_BLACKOUT,
    country_code=CountryCode.AU,
    display_name="Australia Dry Eucalyptus Cool-Change & Telecom Blackout",
    isolation_tag="AU::AU_EUCALYPTUS_BLACKOUT",
    routing=BiomeRoutingParams(
        shadow_evac_multiplier=1.15,
        default_occupancy=2.3,
        mobilization_horizon_s=5400,
        use_single_spine_canyon_gate=True,
        jam_mult_threshold=2.5,
        collector_min_cap_vps=0.24,
        conservative_portal_margin_s=600,  # Cool-change wind reversal safety buffer (strictly conservative)
        capacity_scale_default=1.0,
        free_flow_speed_scale_default=1.0,
        blackout_persistence_s=5400,       # Extended power/telecom blackout persistence
        contraflow_clearing_delay_s=720.0,
        contraflow_ramp_duration_s=600.0,
        contraflow_capacity_gain_frac=0.60,
    ),
    domain=BiomeDomainSpec(
        agency_staging_protocol="AU_CFA_RFS_WATCH_AND_ACT",
        traffic_sensor_source="AU_State_Traffic_ATR",
        dominant_fuel_morphology="dry_eucalyptus_stringybark_spotting",
        slope_convection_deg_threshold=18.0,
        wind_reversal_deg_trigger=90.0,    # Sudden southerly/westerly cool-change reversal
        ember_corridor_buffer_m=2000.0,
        au_cool_change_wind_reversal_guard=True,
        au_power_telecom_blackout_persistence=True,
    ),
    contraflow_spec=ContraflowTransitionSpec(
        clearing_delay_s=720.0,
        ramp_duration_s=600.0,
        capacity_gain_frac=0.60,
        clearing_staging_drag=1.0,
        release_ramp_s=300.0,
    ),
    canonical_fire_ids=(
        "black_saturday_2009",
        "black_summer_2019",
        "mallacoota_2019",
        "cobargo_2019",
    ),
)

_RAW_REGISTRY: dict[BiomeId, BiomeProfile] = {
    BiomeId.US_WUI_CANYON: _US_WUI_CANYON,
    BiomeId.KR_MOUNTAIN_PINE: _KR_MOUNTAIN_PINE,
    BiomeId.CA_BOREAL_HIGHWAY: _CA_BOREAL_HIGHWAY,
    BiomeId.AU_EUCALYPTUS_BLACKOUT: _AU_EUCALYPTUS_BLACKOUT,
}

BIOME_REGISTRY: Mapping[BiomeId, BiomeProfile] = MappingProxyType(_RAW_REGISTRY)
BIOME_BY_NAME: Mapping[str, BiomeProfile] = MappingProxyType({k.value: v for k, v in _RAW_REGISTRY.items()})

_RAW_FIRE_MAP: dict[str, BiomeId] = {}
_RAW_FIRE_COUNTRY_MAP: dict[str, CountryCode] = {}
for _bid, _prof in _RAW_REGISTRY.items():
    for _fid in _prof.canonical_fire_ids:
        _RAW_FIRE_MAP[_fid] = _bid
        _RAW_FIRE_COUNTRY_MAP[_fid] = _prof.country_code

FIRE_ID_TO_BIOME: Mapping[str, BiomeId] = MappingProxyType(_RAW_FIRE_MAP)
FIRE_ID_TO_COUNTRY: Mapping[str, CountryCode] = MappingProxyType(_RAW_FIRE_COUNTRY_MAP)


# ---------------------------------------------------------------------------
# 4. Strict Non-Contamination Dispatch & Validation
# ---------------------------------------------------------------------------

def _coerce_country(country_code: CountryCode | str) -> CountryCode:
    if isinstance(country_code, CountryCode):
        return country_code
    key = str(country_code).strip().upper()
    try:
        return CountryCode(key)
    except ValueError as exc:
        raise BiomeContaminationError(f"Unsupported country_code={country_code!r}") from exc


def dispatch_biome_profile(
    biome_id: BiomeId | str,
    *,
    country_code: CountryCode | str | None = None,
) -> BiomeProfile:
    """O(1) immutable dispatch of a compiled `BiomeProfile` with strict country isolation."""
    if isinstance(biome_id, BiomeId):
        prof = BIOME_REGISTRY[biome_id]
    else:
        prof = BIOME_BY_NAME.get(str(biome_id).strip().upper())
        if prof is None:
            raise KeyError(f"Unknown biome_id={biome_id!r}; valid={tuple(BIOME_BY_NAME.keys())}")
    if country_code is not None:
        cc = _coerce_country(country_code)
        if prof.country_code != cc:
            raise BiomeContaminationError(
                f"Cross-country contamination blocked: biome {prof.biome_id.value} belongs to "
                f"{prof.country_code.value}, not {cc.value}"
            )
    return prof


def resolve_biome_for_fire(
    fire_id: str,
    *,
    expected_country: CountryCode | str | None = None,
) -> BiomeProfile:
    """Resolve the canonical `BiomeProfile` for `fire_id` and enforce zero cross-country leakage."""
    fid = str(fire_id).strip().lower()
    bid = FIRE_ID_TO_BIOME.get(fid)
    if bid is None:
        raise KeyError(f"Unknown fire_id={fire_id!r} in FIRE_ID_TO_BIOME registry")
    prof = BIOME_REGISTRY[bid]
    if expected_country is not None:
        assert_no_cross_country_contamination(prof, expected_country=expected_country, fire_id=fid)
    return prof


def assert_no_cross_country_contamination(
    profile: BiomeProfile,
    *,
    expected_country: CountryCode | str,
    fire_id: str | None = None,
) -> None:
    """Hard invariant proving country-specific mechanisms never leak across country namespaces."""
    cc = _coerce_country(expected_country)
    _validate_profile_country_isolation(profile, cc, fire_id=fire_id)


def verify_registry_isolation() -> dict[str, Any]:
    """Run exhaustive pairwise non-contamination audit across all 4 compiled country profiles."""
    checked = 0
    for bid, prof in BIOME_REGISTRY.items():
        assert_no_cross_country_contamination(prof, expected_country=prof.country_code)
        checked += 1
        for other_cc in CountryCode:
            if other_cc == prof.country_code:
                continue
            blocked = False
            try:
                dispatch_biome_profile(bid, country_code=other_cc)
            except BiomeContaminationError:
                blocked = True
            if not blocked:
                raise BiomeContaminationError(
                    f"Registry failed to block cross-country dispatch ({bid.value}, {other_cc.value})"
                )
    return {
        "n_profiles": len(BIOME_REGISTRY),
        "n_countries": len(COUNTRY_TO_BIOMES),
        "profiles_verified": checked,
        "zero_cross_country_contamination": True,
    }


# ---------------------------------------------------------------------------
# 5. Zero-Overhead Compilation Helpers & Frozen SW2 Latency Hook
# ---------------------------------------------------------------------------

def compile_biome_arm_config(base_arm_cfg: Exp18ArmConfig, profile: BiomeProfile) -> Exp18ArmConfig:
    """Compile a frozen `Exp18ArmConfig` with biome routing thresholds once (zero per-tick cost)."""
    r = profile.routing
    if (
        base_arm_cfg.use_dual_canyon_gate == r.use_single_spine_canyon_gate
        and base_arm_cfg.jam_mult_threshold == r.jam_mult_threshold
        and base_arm_cfg.collector_min_cap_vps == r.collector_min_cap_vps
    ):
        return base_arm_cfg
    return replace(
        base_arm_cfg,
        use_dual_canyon_gate=r.use_single_spine_canyon_gate,
        jam_mult_threshold=r.jam_mult_threshold,
        collector_min_cap_vps=r.collector_min_cap_vps,
    )


def compile_biome_router_config(
    base_cfg: RouterConfig,
    profile: BiomeProfile,
    *,
    preserve_explicit_t_mob: bool = True,
) -> RouterConfig:
    """Compile a frozen `RouterConfig` for `profile` once at init time (zero per-tick cost)."""
    if preserve_explicit_t_mob:
        return base_cfg
    if base_cfg.mobilization_horizon_s == profile.routing.mobilization_horizon_s:
        return base_cfg
    return replace(base_cfg, mobilization_horizon_s=profile.routing.mobilization_horizon_s)


def get_sw2_latency_treatment(
    *,
    fire_id: str,
    variant: str,
    bundle: Exp18SkeletonBundle,
    origin_veh: Mapping[int, float],
    corridors: Sequence[ExitCorridor],
    cfg: RouterConfig,
) -> dict[str, Any]:
    """Hook invoked by frozen `scripts/bench_sw2_traffic_and_registry.py --suite latency`.

    Dispatches the country-isolated `BiomeProfile` ONCE before the timed hot loop and compiles
    its scalar parameters directly into `AdaptiveDualMapRouter` with ZERO per-tick dict lookups.
    """
    profile = resolve_biome_for_fire(fire_id)
    assert_no_cross_country_contamination(
        profile, expected_country=profile.country_code, fire_id=fire_id
    )
    compiled_cfg = compile_biome_router_config(cfg, profile, preserve_explicit_t_mob=True)
    router = AdaptiveDualMapRouter(
        bundle,
        origin_veh,
        strategy="S4",
        detail_corridors=corridors,
        cfg=compiled_cfg,
        capacity_scale=profile.routing.capacity_scale_default,
        free_flow_speed_scale=profile.routing.free_flow_speed_scale_default,
        biome_profile=profile,
    )
    lb_kwargs: dict[str, Any] = {}
    if profile.routing.conservative_portal_margin_s > 0:
        lb_kwargs["conservative_portal_margin_s"] = profile.routing.conservative_portal_margin_s
    return {
        "biome_id": profile.biome_id.value,
        "country_code": profile.country_code.value,
        "isolation_tag": profile.isolation_tag,
        "router": router,
        "bundle": router.bundle,
        "leave_by_kwargs": lb_kwargs,
    }


__all__ = [
    "BIOME_BY_NAME",
    "BIOME_REGISTRY",
    "BiomeContaminationError",
    "BiomeDomainSpec",
    "BiomeId",
    "BiomeProfile",
    "BiomeRoutingParams",
    "COUNTRY_TO_BIOMES",
    "CountryCode",
    "FIRE_ID_TO_BIOME",
    "FIRE_ID_TO_COUNTRY",
    "assert_no_cross_country_contamination",
    "compile_biome_arm_config",
    "compile_biome_router_config",
    "dispatch_biome_profile",
    "get_sw2_latency_treatment",
    "resolve_biome_for_fire",
    "verify_registry_isolation",
]
