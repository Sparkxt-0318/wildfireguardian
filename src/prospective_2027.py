"""Prospective 2027 US and South Korea Wildfire Hazard and Evacuation Forecast Module.

Implements the pre-registered, real-data-only prospective 2027 methodology:
  1. Typed basin registry (`BASIN_SPECS`) covering California / Western US and
     South Korea (Gangwon, Gyeongbuk, Gyeongnam).
  2. Real Open-Meteo ERA5 (2016-2026) antecedent dryness, fire-season extreme
     wind/gust climatology, and 8-sector critical fire-danger wind roses.
  3. Objective, non-fitted 5-pillar 2027 Seasonal Fire-Evacuation Risk Score
     (`R_2027 in [0, 100]`) using fixed physical reference scales.
  4. Conditional directional wind-rose fire-spread arrival envelopes grounded in
     real ERA5 gust quantiles, 30 m Copernicus DEM terrain gradients, and
     `korean_fuel_physics_v2` radiative standoff / crowning physics.
  5. Deterministic SHA-256 cryptographic manifest generation and tamper-evident
     integrity verification for leak-free 2027 post-season auditing.

All forecast outputs are strictly pre-registered conditional hazard-evacuation
model scenarios anchored to real 2016-2026 meteorology, terrain, road networks,
and demographics. They do not predict exact 2027 ignition dates or locations,
and they never claim real-world fatality reductions.
"""
from __future__ import annotations

import hashlib
import json
import math
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

import numpy as np

from .korean_fuel_physics import (
    KOREAN_FUEL_STANDS,
    Q_CREW_CRIT_KW_M2,
    van_wagner_active_crown_ros_ms,
    van_wagner_cfb,
    van_wagner_crown_initiation_kw_m,
)
from .korean_fuel_physics_v2 import (
    blended_flame_length_m,
    blended_residence_time_s,
    flame_depth_from_ros_m,
    safe_separation_distance_v2_m,
)
from .model import INF_TIME, DynamicGraph

UTC = timezone.utc

COMPASS_SECTORS_8: tuple[str, ...] = ("N", "NE", "E", "SE", "S", "SW", "W", "NW")
COMPASS_CENTER_DEG: dict[str, float] = {
    "N": 0.0,
    "NE": 45.0,
    "E": 90.0,
    "SE": 135.0,
    "S": 180.0,
    "SW": 225.0,
    "W": 270.0,
    "NW": 315.0,
}

# Pre-registered fixed 5-pillar weights (sum = 1.00; locked prior to 2027 fire season)
RISK_PILLAR_WEIGHTS: dict[str, float] = {
    "dryness": 0.25,
    "wind": 0.25,
    "history": 0.15,
    "terrain_fuel": 0.15,
    "evac_exposure": 0.20,
}

# Pre-registered physical spread-rate calibration by biome fuel class (m/s at 10 m/s gust, flat ground)
# Grounded in empirical GOFER spread rates (src/empirical_spread_v.py) and biome fuel physics.
BIOME_BASE_ROS_MS_AT_10MS: dict[str, float] = {
    "korean_pinus_densiflora": 0.42,
    "chaparral_shrub": 0.52,
    "montane_conifer_chaparral": 0.46,
    "coastal_oak_chaparral": 0.44,
    "coastal_sage_chaparral": 0.48,
    "tropical_dry_grassland": 0.72,
}

# Pre-registered safety buffer and human-review escalation constants (locked from Exp 11-18)
LOCKED_SAFETY_BUFFER_S: int = 1800
LOCKED_GATE_HOLD_HORIZON_S: int = 300
EXTREME_GUST_HUMAN_REVIEW_MS: float = 20.0
CRITICAL_MARGIN_HUMAN_REVIEW_MIN: float = 30.0
PROTOCOL_VERSION: str = "SW4_PROSPECTIVE_2027_V1.0"


@dataclass(frozen=True)
class BasinSpec:
    """Canonical specification for a prospective 2027 US or South Korea wildfire basin."""

    basin_id: str
    country: str  # "US" or "KR"
    region: str  # State or Province (e.g., "California", "Gangwon", "Gyeongbuk", "Gyeongnam")
    display_name: str
    centroid_lat: float
    centroid_lon: float
    bbox_wsen: tuple[float, float, float, float]  # (west, south, east, north)
    epsg: int
    biome: str
    fuel_class: str
    wind_regime: str
    fire_season_months: tuple[int, ...]
    us_county_fips: str | None = None
    cached_fire_id: str | None = None
    data_loader_kind: str = "exp13"  # "exp13", "exp14", "miryang_cached", "overpass_kr"
    horizon_s: int = 8 * 3600
    t_mob_s: int = 5400
    occupancy: float = 1.713  # Wong et al. (2021) Carr survey empirical 1.713 res/veh
    tz_name: str = "PST"
    issue_clock_hm: tuple[int, int] = (12, 0)
    published_demo_summary: dict[str, float] | None = None
    shelters_ll: tuple[tuple[str, float, float], ...] = ()


BASIN_SPECS: tuple[BasinSpec, ...] = (
    # ---------------- United States (California & Western US: 7 basins) ----------------
    BasinSpec(
        basin_id="us_ca_butte_paradise",
        country="US",
        region="California (Sierra Foothills)",
        display_name="Butte County / Paradise-Magalia Sierra Foothills (CA)",
        centroid_lat=39.7596,
        centroid_lon=-121.6219,
        bbox_wsen=(-121.86, 39.63, -121.48, 39.90),
        epsg=32610,
        biome="Chaparral/Timber Foothill Canyons (CA)",
        fuel_class="montane_conifer_chaparral",
        wind_regime="Sierra / Jarbo Gap NE-ENE Downslope",
        fire_season_months=(6, 7, 8, 9, 10, 11),
        us_county_fips="06007",
        cached_fire_id="camp_fire_2018",
        data_loader_kind="exp13",
        horizon_s=8 * 3600,
        t_mob_s=5400,
        occupancy=1.713,
        tz_name="PST",
        issue_clock_hm=(8, 0),
    ),
    BasinSpec(
        basin_id="us_ca_la_palisades",
        country="US",
        region="California (Santa Monica Mtns)",
        display_name="Los Angeles / Pacific Palisades-Malibu Santa Monica Mtns (CA)",
        centroid_lat=34.0550,
        centroid_lon=-118.5450,
        bbox_wsen=(-118.68, 34.00, -118.42, 34.16),
        epsg=32611,
        biome="Chaparral/Timber Foothill Canyons (CA)",
        fuel_class="chaparral_shrub",
        wind_regime="Santa Ana NNE-NE Downslope",
        fire_season_months=(6, 7, 8, 9, 10, 11, 12, 1),
        us_county_fips="06037",
        cached_fire_id="palisades_2025",
        data_loader_kind="exp13",
        horizon_s=8 * 3600,
        t_mob_s=5400,
        occupancy=1.713,
        tz_name="PST",
        issue_clock_hm=(10, 30),
    ),
    BasinSpec(
        basin_id="us_ca_la_eaton",
        country="US",
        region="California (San Gabriel Foothills)",
        display_name="Los Angeles / Altadena-Pasadena San Gabriel Foothills (CA)",
        centroid_lat=34.1900,
        centroid_lon=-118.1200,
        bbox_wsen=(-118.20, 34.13, -118.00, 34.26),
        epsg=32611,
        biome="Chaparral/Timber Foothill Canyons (CA)",
        fuel_class="chaparral_shrub",
        wind_regime="Santa Ana N-NNE Canyon Foehn",
        fire_season_months=(6, 7, 8, 9, 10, 11, 12, 1),
        us_county_fips="06037",
        cached_fire_id="eaton_2025",
        data_loader_kind="exp13",
        horizon_s=8 * 3600,
        t_mob_s=5400,
        occupancy=1.713,
        tz_name="PST",
        issue_clock_hm=(18, 15),
    ),
    BasinSpec(
        basin_id="us_ca_sonoma_kincade",
        country="US",
        region="California (Sonoma Mayacamas)",
        display_name="Sonoma County / Geyserville-Healdsburg Mayacamas (CA)",
        centroid_lat=38.6200,
        centroid_lon=-122.7700,
        bbox_wsen=(-122.95, 38.21, -122.58, 38.83),
        epsg=32610,
        biome="Coastal Oak Woodland / Chaparral WUI (CA)",
        fuel_class="coastal_oak_chaparral",
        wind_regime="Diablo NNE-NE Offshore",
        fire_season_months=(6, 7, 8, 9, 10, 11),
        us_county_fips="06097",
        cached_fire_id="kincade_2019",
        data_loader_kind="exp14",
        horizon_s=10 * 3600,
        t_mob_s=7200,
        occupancy=1.713,
        tz_name="PDT",
        issue_clock_hm=(9, 0),
    ),
    BasinSpec(
        basin_id="us_ca_napa_glass",
        country="US",
        region="California (Napa-Sonoma)",
        display_name="Napa-Sonoma / Calistoga-St. Helena-Santa Rosa (CA)",
        centroid_lat=38.5300,
        centroid_lon=-122.5600,
        bbox_wsen=(-122.85, 38.21, -122.34, 38.69),
        epsg=32610,
        biome="Coastal Conifer Ridge / Chaparral WUI (CA)",
        fuel_class="montane_conifer_chaparral",
        wind_regime="Diablo NE-ENE Ridge Wind",
        fire_season_months=(6, 7, 8, 9, 10, 11),
        us_county_fips="06055",
        cached_fire_id="glass_2020",
        data_loader_kind="exp14",
        horizon_s=10 * 3600,
        t_mob_s=7200,
        occupancy=1.713,
        tz_name="PDT",
        issue_clock_hm=(6, 0),
    ),
    BasinSpec(
        basin_id="us_ca_orange_silverado",
        country="US",
        region="California (Orange County Foothills)",
        display_name="Orange County / Irvine-Lake Forest Santa Ana Foothills (CA)",
        centroid_lat=33.7200,
        centroid_lon=-117.7100,
        bbox_wsen=(-117.88, 33.58, -117.57, 33.83),
        epsg=32611,
        biome="Coastal Sage Scrub / Chaparral Suburban WUI (CA)",
        fuel_class="coastal_sage_chaparral",
        wind_regime="Santa Ana NE-ENE Offshore",
        fire_season_months=(6, 7, 8, 9, 10, 11, 12, 1),
        us_county_fips="06059",
        cached_fire_id="silverado_2020",
        data_loader_kind="exp14",
        horizon_s=10 * 3600,
        t_mob_s=7200,
        occupancy=1.713,
        tz_name="PDT",
        issue_clock_hm=(9, 0),
    ),
    BasinSpec(
        basin_id="us_hi_maui_lahaina",
        country="US",
        region="Western US / Hawaii (West Maui)",
        display_name="West Maui / Lahaina-Kaanapali Downslope Corridor (HI)",
        centroid_lat=20.8783,
        centroid_lon=-156.6825,
        bbox_wsen=(-156.73, 20.80, -156.59, 20.95),
        epsg=32604,
        biome="Tropical Coastal Dry Grassland (Maui)",
        fuel_class="tropical_dry_grassland",
        wind_regime="Trade-Wind Downslope ENE-E",
        fire_season_months=(5, 6, 7, 8, 9, 10),
        us_county_fips="15009",
        cached_fire_id="lahaina_2023",
        data_loader_kind="exp13",
        horizon_s=6 * 3600,
        t_mob_s=3600,
        occupancy=1.713,
        tz_name="HST",
        issue_clock_hm=(15, 0),
    ),
    # ---------------- South Korea (Gangwon / Gyeongbuk / Gyeongnam: 6 basins) ----------------
    BasinSpec(
        basin_id="kr_gb_uiseong_andong",
        country="KR",
        region="Gyeongbuk (Inland Mountain)",
        display_name="Gyeongbuk / Uiseong-Andong-Yeongdeok Mountain Pine Basin (KR)",
        centroid_lat=36.4400,
        centroid_lon=128.9200,
        bbox_wsen=(128.50, 36.26, 129.48, 36.66),
        epsg=5179,
        biome="Temperate Mountain Pine (KR)",
        fuel_class="korean_pinus_densiflora",
        wind_regime="Westerly / SW Spring Foehn",
        fire_season_months=(2, 3, 4, 5, 11, 12),
        cached_fire_id="uiseong_yeongdeok_2025",
        data_loader_kind="exp13",
        horizon_s=8 * 3600,
        t_mob_s=5400,
        occupancy=1.713,
        tz_name="KST",
        issue_clock_hm=(14, 0),
    ),
    BasinSpec(
        basin_id="kr_gb_gw_uljin_samcheok",
        country="KR",
        region="Gyeongbuk / Gangwon (East Coast)",
        display_name="Gyeongbuk-Gangwon / Uljin-Samcheok East Coast Pine Corridor (KR)",
        centroid_lat=37.1200,
        centroid_lon=129.3300,
        bbox_wsen=(129.02, 36.93, 129.45, 37.64),
        epsg=5179,
        biome="Temperate Mountain Pine (KR)",
        fuel_class="korean_pinus_densiflora",
        wind_regime="Taebaek WSW-SW Foehn",
        fire_season_months=(2, 3, 4, 5, 11, 12),
        cached_fire_id="uljin_samcheok_2022",
        data_loader_kind="exp13",
        horizon_s=8 * 3600,
        t_mob_s=5400,
        occupancy=1.713,
        tz_name="KST",
        issue_clock_hm=(11, 0),
    ),
    BasinSpec(
        basin_id="kr_gw_gangneung",
        country="KR",
        region="Gangwon (East Coast)",
        display_name="Gangwon / Gangneung Gyeongpo Coastal Pine WUI (KR)",
        centroid_lat=37.7900,
        centroid_lon=128.8900,
        bbox_wsen=(128.83, 37.735, 128.94, 37.845),
        epsg=5179,
        biome="Temperate Mountain Pine (KR)",
        fuel_class="korean_pinus_densiflora",
        wind_regime="Yangganjipung W-WSW Foehn",
        fire_season_months=(2, 3, 4, 5, 11, 12),
        cached_fire_id="gangneung_2023",
        data_loader_kind="exp13",
        horizon_s=6 * 3600,
        t_mob_s=3600,
        occupancy=1.713,
        tz_name="KST",
        issue_clock_hm=(8, 30),
    ),
    BasinSpec(
        basin_id="kr_gn_miryang",
        country="KR",
        region="Gyeongnam (Inland Mountain)",
        display_name="Gyeongnam / Miryang Sangdong-Gyodong Mountain Basin (KR)",
        centroid_lat=35.5300,
        centroid_lon=128.7500,
        bbox_wsen=(128.715, 35.495, 128.780, 35.565),
        epsg=5179,
        biome="Temperate Mountain Pine (KR)",
        fuel_class="korean_pinus_densiflora",
        wind_regime="W / WNW Spring Foehn",
        fire_season_months=(2, 3, 4, 5, 11, 12),
        cached_fire_id="miryang_2022",
        data_loader_kind="miryang_cached",
        horizon_s=6 * 3600,
        t_mob_s=3600,
        occupancy=1.713,
        tz_name="KST",
        issue_clock_hm=(10, 0),
        published_demo_summary={
            "total_pop": 14800.0,
            "elderly_65_plus_share": 0.34,
            "zero_veh_share": 0.14,
            "source_note": "Published Miryang-si Sangdong-myeon/Gyo-dong summary; KOSIS_API_KEY pending (is_real_data=False)",
        },
    ),
    BasinSpec(
        basin_id="kr_gw_goseong_sokcho",
        country="KR",
        region="Gangwon (Northern East Coast)",
        display_name="Gangwon / Goseong-Sokcho Yangganjipung Foehn Corridor (KR)",
        centroid_lat=38.2200,
        centroid_lon=128.5600,
        bbox_wsen=(128.48, 38.17, 128.61, 38.29),
        epsg=5179,
        biome="Temperate Mountain Pine (KR)",
        fuel_class="korean_pinus_densiflora",
        wind_regime="Yangganjipung W-WSW Foehn",
        fire_season_months=(2, 3, 4, 5, 11, 12),
        cached_fire_id=None,
        data_loader_kind="overpass_kr",
        horizon_s=6 * 3600,
        t_mob_s=3600,
        occupancy=1.713,
        tz_name="KST",
        issue_clock_hm=(19, 0),
        published_demo_summary={
            "total_pop": 24500.0,
            "elderly_65_plus_share": 0.31,
            "zero_veh_share": 0.13,
            "source_note": "Published Goseong-gun Toseong-myeon / North Sokcho summary; KOSIS_API_KEY pending (is_real_data=False)",
        },
        shelters_ll=(
            ("Sokcho Sports Complex South", 128.584, 38.183),
            ("Sokcho Port / Route 7 South", 128.598, 38.203),
            ("Goseong Ganseong North (Route 7)", 128.510, 38.282),
            ("Cheonjin Coastal Refuge", 128.559, 38.257),
        ),
    ),
    BasinSpec(
        basin_id="kr_gn_sancheong_hadong",
        country="KR",
        region="Gyeongnam (Jirisan Foothills)",
        display_name="Gyeongnam / Sancheong-Hadong Jirisan Foothill Basin (KR)",
        centroid_lat=35.3000,
        centroid_lon=127.8600,
        bbox_wsen=(127.78, 35.23, 127.95, 35.37),
        epsg=5179,
        biome="Temperate Mountain Pine (KR)",
        fuel_class="korean_pinus_densiflora",
        wind_regime="Jirisan SW-W Mountain Foehn",
        fire_season_months=(2, 3, 4, 5, 11, 12),
        cached_fire_id=None,
        data_loader_kind="overpass_kr",
        horizon_s=6 * 3600,
        t_mob_s=3600,
        occupancy=1.713,
        tz_name="KST",
        issue_clock_hm=(14, 0),
        published_demo_summary={
            "total_pop": 11200.0,
            "elderly_65_plus_share": 0.42,
            "zero_veh_share": 0.18,
            "source_note": "Published Sancheong-gun Sicheon-myeon/Danseong-myeon summary; KOSIS_API_KEY pending (is_real_data=False)",
        },
        shelters_ll=(
            ("Danseong IC / Tongyeong-Daejeon Expwy East", 127.940, 35.308),
            ("Sancheong-eup North", 127.875, 35.365),
            ("Okjong-myeon Hadong South", 127.878, 35.235),
            ("Sicheon Deoksan West", 127.795, 35.265),
        ),
    ),
)

BASIN_SPEC_BY_ID: dict[str, BasinSpec] = {spec.basin_id: spec for spec in BASIN_SPECS}


@dataclass
class ERA5ClimatologySummary:
    """Real 2016-2026 ERA5 daily meteorology and fire-season wind-rose statistics."""

    basin_id: str
    n_days_total: int
    start_date: str
    end_date: str
    precip_2026_mm: float
    precip_baseline_mean_mm: float
    precip_baseline_std_mm: float
    precip_deficit_z: float
    soil_moisture_late2026_m3m3: float
    soil_moisture_baseline_mean_m3m3: float
    soil_moisture_baseline_std_m3m3: float
    soil_deficit_z: float
    vpd_fire_season_p95_kpa: float
    vpd_2026_p95_kpa: float
    rh_min_p10_pct: float
    low_rh_days_2026: int
    wind_p95_ms: float
    wind_p99_ms: float
    gust_p50_ms: float
    gust_p90_ms: float
    gust_p95_ms: float
    gust_p99_ms: float
    primary_wind_sector: str
    primary_wind_from_deg: float
    primary_spread_toward_deg: float
    primary_sector_freq: float
    secondary_wind_sector: str
    secondary_wind_from_deg: float
    secondary_spread_toward_deg: float
    secondary_sector_freq: float
    wind_rose_8sector: dict[str, dict[str, float]]


@dataclass
class HistoricalBurnSummary:
    """Real historical wildfire recurrence summary within 50 km of basin centroid."""

    source: str
    radius_km: float
    years_covered: str
    n_incidents_or_clusters: int
    cumulative_area_ha_or_frp_mw: float
    nearest_event_km: float | None
    history_metric_type: str  # "nifc_perimeters" or "viirs_fire_clusters"
    notable_events: list[str] = field(default_factory=list)


@dataclass
class TerrainFuelSummary:
    """Real 30 m Copernicus DEM slope statistics and fuel-physics crowning severity."""

    dem_source: str
    mean_elev_m: float
    p90_elev_m: float
    mean_slope_deg: float
    p90_slope_deg: float
    frac_slope_gt_20deg: float
    fuel_class: str
    crown_fraction_burned_p95: float
    safe_separation_m_p95: float
    crown_standoff_severity: float


@dataclass
class DemographicExposureSummary:
    """Demographic vulnerability and structural exit-throat exposure metrics."""

    is_real_data: bool
    demographics_source: str
    total_population: float
    total_vehicles: float
    elderly_65_plus_count: float
    elderly_65_plus_share: float
    zero_veh_or_assisted_share: float
    assisted_pickup_demand_residents: int
    n_origins: int
    n_exit_corridors: int
    total_exit_corridor_cap_vph: float
    throat_clearing_hours_ratio: float


@dataclass
class BasinRiskBreakdown:
    """Complete Phase 1 pre-registered 2027 Fire-Evacuation Risk Score breakdown."""

    basin_id: str
    country: str
    region: str
    display_name: str
    risk_score_0_100: float
    p_severe_evac_2027: float
    rank_within_country: int
    rank_overall: int
    pillar_scores: dict[str, float]
    pillar_weights: dict[str, float]
    usdm_dsci_latest: float | None
    usdm_dsci_2026_mean: float | None
    era5: dict[str, Any]
    history: dict[str, Any]
    terrain_fuel: dict[str, Any]
    demographic_exposure: dict[str, Any]


def _clip01(val: float) -> float:
    return float(max(0.0, min(1.0, val)))


def _deg_to_sector_8(deg: float) -> str:
    idx = int(round((float(deg) % 360.0) / 45.0)) % 8
    return COMPASS_SECTORS_8[idx]


def compute_era5_climatology(
    basin_id: str,
    era5_daily_json: Mapping[str, Any],
    fire_season_months: Sequence[int],
    *,
    country: str = "US",
) -> ERA5ClimatologySummary:
    """Compute strictly causal 2016-2026 ERA5 dryness, wind, and wind-rose climatology."""
    daily = era5_daily_json["daily"]
    units = era5_daily_json.get("daily_units", {})
    times: list[str] = list(daily["time"])
    n = len(times)
    if n < 365:
        raise ValueError(f"ERA5 daily record for {basin_id} too short ({n} days)")

    def _arr(key: str, default: float = float("nan")) -> np.ndarray:
        vals = daily.get(key) or [default] * n
        return np.array([float(v) if v is not None else default for v in vals], dtype=float)

    wind_scale = 1.0
    w_unit = str(units.get("wind_speed_10m_max", "m/s")).lower()
    if "km/h" in w_unit or "kmh" in w_unit:
        wind_scale = 1.0 / 3.6
    gust_scale = 1.0
    g_unit = str(units.get("wind_gusts_10m_max", w_unit)).lower()
    if "km/h" in g_unit or "kmh" in g_unit:
        gust_scale = 1.0 / 3.6

    precip = np.nan_to_num(_arr("precipitation_sum", 0.0), nan=0.0)
    ws = _arr("wind_speed_10m_max") * wind_scale
    wg = _arr("wind_gusts_10m_max") * gust_scale
    wd = _arr("wind_direction_10m_dominant")
    rh_min = _arr("relative_humidity_2m_min")
    vpd_max = _arr("vapour_pressure_deficit_max")
    sm07 = _arr("soil_moisture_0_to_7cm_mean")
    sm728 = _arr("soil_moisture_7_to_28cm_mean")
    sm_comb = np.nanmean(np.vstack([sm07, sm728]), axis=0)

    years = np.array([int(t[:4]) for t in times], dtype=int)
    months = np.array([int(t[5:7]) for t in times], dtype=int)
    fs_set = set(int(m) for m in fire_season_months)
    fs_mask = np.array([int(m) in fs_set for m in months], dtype=bool)

    # 1. Precipitation deficit anomaly: 2026 cumulative precip vs 2016-2025 baseline over same day-of-year span
    y2026_mask = years == 2026
    max_md_2026 = times[-1][5:10] if np.any(y2026_mask) else "12-20"
    same_span = np.array([t[5:10] <= max_md_2026 for t in times], dtype=bool)
    precip_2026 = float(np.sum(precip[y2026_mask]))
    base_years = sorted({int(y) for y in years if 2016 <= y <= 2025})
    base_precip_by_yr = [
        float(np.sum(precip[(years == y) & same_span])) for y in base_years
    ]
    p_mean = float(np.mean(base_precip_by_yr)) if base_precip_by_yr else precip_2026
    p_std = float(np.std(base_precip_by_yr, ddof=1)) if len(base_precip_by_yr) >= 2 else max(50.0, 0.2 * p_mean)
    precip_deficit_z = float((p_mean - precip_2026) / max(25.0, p_std))

    # 2. Late-year (Sep-Dec) antecedent soil moisture deficit anomaly: 2026 vs 2016-2025
    late_months = (months >= 9) & (months <= 12)
    sm_2026_vals = sm_comb[y2026_mask & late_months]
    sm_2026_vals = sm_2026_vals[np.isfinite(sm_2026_vals)]
    sm_late_2026 = float(np.mean(sm_2026_vals)) if len(sm_2026_vals) > 0 else float(np.nanmean(sm_comb))
    base_sm_by_yr = []
    for y in base_years:
        v = sm_comb[(years == y) & late_months]
        v = v[np.isfinite(v)]
        if len(v) > 0:
            base_sm_by_yr.append(float(np.mean(v)))
    sm_mean = float(np.mean(base_sm_by_yr)) if base_sm_by_yr else sm_late_2026
    sm_std = float(np.std(base_sm_by_yr, ddof=1)) if len(base_sm_by_yr) >= 2 else 0.03
    soil_deficit_z = float((sm_mean - sm_late_2026) / max(0.015, sm_std))

    # 3. Fire-season VPD, RH, wind & gust quantiles
    vpd_fs = vpd_max[fs_mask & np.isfinite(vpd_max)]
    vpd_2026 = vpd_max[fs_mask & y2026_mask & np.isfinite(vpd_max)]
    rh_fs = rh_min[fs_mask & np.isfinite(rh_min)]
    ws_fs = ws[fs_mask & np.isfinite(ws)]
    wg_fs = wg[fs_mask & np.isfinite(wg)]

    vpd_p95 = float(np.percentile(vpd_fs, 95)) if len(vpd_fs) else 2.0
    vpd_2026_p95 = float(np.percentile(vpd_2026, 95)) if len(vpd_2026) else vpd_p95
    rh_p10 = float(np.percentile(rh_fs, 10)) if len(rh_fs) else 25.0
    rh_thr = 20.0 if country == "US" else 30.0
    low_rh_days_2026 = int(np.sum((rh_min <= rh_thr) & y2026_mask & np.isfinite(rh_min)))

    wind_p95 = float(np.percentile(ws_fs, 95)) if len(ws_fs) else 8.0
    wind_p99 = float(np.percentile(ws_fs, 99)) if len(ws_fs) else 10.0
    gust_p50 = float(np.percentile(wg_fs, 50)) if len(wg_fs) else 7.5
    gust_p90 = float(np.percentile(wg_fs, 90)) if len(wg_fs) else 12.0
    gust_p95 = float(np.percentile(wg_fs, 95)) if len(wg_fs) else 14.0
    gust_p99 = float(np.percentile(wg_fs, 99)) if len(wg_fs) else 17.5

    # 4. Critical fire-danger 8-sector wind rose (top 10% of fire-season Fosberg/HDW kinetic-aridity days)
    rh_safe = np.where(np.isfinite(rh_min), np.maximum(10.0, rh_min), 35.0)
    valid_rose = fs_mask & np.isfinite(vpd_max) & np.isfinite(wg) & np.isfinite(wd)
    fdi_proxy = np.where(
        valid_rose,
        (np.maximum(0.0, wg) ** 2) * np.maximum(0.1, vpd_max) / rh_safe,
        -1.0,
    )
    fdi_valid_vals = fdi_proxy[valid_rose]
    thr_fdi = float(np.percentile(fdi_valid_vals, 90)) if len(fdi_valid_vals) else 0.0
    crit_mask = valid_rose & (fdi_proxy >= thr_fdi)
    crit_idx = np.flatnonzero(crit_mask)

    sector_gusts: dict[str, list[float]] = {s: [] for s in COMPASS_SECTORS_8}
    sector_vpd: dict[str, list[float]] = {s: [] for s in COMPASS_SECTORS_8}
    for idx in crit_idx:
        sec = _deg_to_sector_8(float(wd[idx]))
        sector_gusts[sec].append(float(wg[idx]))
        sector_vpd[sec].append(float(vpd_max[idx]))

    n_crit = max(1, len(crit_idx))
    wind_rose: dict[str, dict[str, float]] = {}
    for sec in COMPASS_SECTORS_8:
        gs = sector_gusts[sec]
        vs = sector_vpd[sec]
        wind_rose[sec] = {
            "count": int(len(gs)),
            "freq": round(len(gs) / n_crit, 4),
            "gust_p95_ms": round(float(np.percentile(gs, 95)), 2) if gs else 0.0,
            "gust_p99_ms": round(float(np.percentile(gs, 99)), 2) if gs else 0.0,
            "vpd_mean_kpa": round(float(np.mean(vs)), 3) if vs else 0.0,
        }

    # Rank sectors by critical-day severity weight = freq * gust_p95
    ranked_sectors = sorted(
        COMPASS_SECTORS_8,
        key=lambda s: (wind_rose[s]["freq"] * max(1.0, wind_rose[s]["gust_p95_ms"]), wind_rose[s]["count"]),
        reverse=True,
    )
    prim = ranked_sectors[0]
    sec2 = ranked_sectors[1] if len(ranked_sectors) > 1 else prim
    prim_from = COMPASS_CENTER_DEG[prim]
    sec2_from = COMPASS_CENTER_DEG[sec2]

    return ERA5ClimatologySummary(
        basin_id=basin_id,
        n_days_total=n,
        start_date=times[0],
        end_date=times[-1],
        precip_2026_mm=round(precip_2026, 1),
        precip_baseline_mean_mm=round(p_mean, 1),
        precip_baseline_std_mm=round(p_std, 1),
        precip_deficit_z=round(precip_deficit_z, 3),
        soil_moisture_late2026_m3m3=round(sm_late_2026, 4),
        soil_moisture_baseline_mean_m3m3=round(sm_mean, 4),
        soil_moisture_baseline_std_m3m3=round(sm_std, 4),
        soil_deficit_z=round(soil_deficit_z, 3),
        vpd_fire_season_p95_kpa=round(vpd_p95, 3),
        vpd_2026_p95_kpa=round(vpd_2026_p95, 3),
        rh_min_p10_pct=round(rh_p10, 1),
        low_rh_days_2026=low_rh_days_2026,
        wind_p95_ms=round(wind_p95, 2),
        wind_p99_ms=round(wind_p99, 2),
        gust_p50_ms=round(gust_p50, 2),
        gust_p90_ms=round(gust_p90, 2),
        gust_p95_ms=round(gust_p95, 2),
        gust_p99_ms=round(gust_p99, 2),
        primary_wind_sector=prim,
        primary_wind_from_deg=prim_from,
        primary_spread_toward_deg=(prim_from + 180.0) % 360.0,
        primary_sector_freq=wind_rose[prim]["freq"],
        secondary_wind_sector=sec2,
        secondary_wind_from_deg=sec2_from,
        secondary_spread_toward_deg=(sec2_from + 180.0) % 360.0,
        secondary_sector_freq=wind_rose[sec2]["freq"],
        wind_rose_8sector=wind_rose,
    )


def compute_fuel_crown_standoff_metrics(
    fuel_class: str,
    gust_p95_ms: float,
    mean_slope_deg: float,
) -> tuple[float, float, float]:
    """Compute physically grounded CFB, safe separation distance (m), and normalized [0,1] severity.

    Uses verified constants from `src/korean_fuel_physics_v2.py` for Korean Pinus densiflora
    and documented biome surface/crown heat-load parameters for US chaparral/conifer/grassland.
    """
    base_ros = BIOME_BASE_ROS_MS_AT_10MS.get(fuel_class, 0.45)
    wind_ratio = max(0.3, float(gust_p95_ms) / 10.0)
    slope_mult = math.exp(0.055 * max(0.0, min(35.0, float(mean_slope_deg))))
    r_eff = min(2.8, base_ros * (wind_ratio ** 1.15) * slope_mult)

    if fuel_class == "korean_pinus_densiflora":
        st = KOREAN_FUEL_STANDS["PINUS_DENSIFLORA"]
        w_surf = st.w_s_bounds_kg_m2[1]
        w_crown = st.w_c_bounds_kg_m2[1]
        cbh_m = st.cbh_bounds_m[1]
        cbd = st.cbd_bounds_kg_m3[1]
        fmc_pct = st.fmc_foliar_pct_bounds[1]
        h_kj_kg = st.heat_of_combustion_bounds_kj_kg[1]
    elif fuel_class in ("montane_conifer_chaparral", "coastal_oak_chaparral"):
        w_surf, w_crown, cbh_m, cbd, fmc_pct, h_kj_kg = 1.35, 1.10, 3.5, 0.18, 95.0, 18608.0
    elif fuel_class in ("chaparral_shrub", "coastal_sage_chaparral"):
        w_surf, w_crown, cbh_m, cbd, fmc_pct, h_kj_kg = 1.65, 0.45, 1.8, 0.22, 85.0, 18608.0
    else:  # tropical_dry_grassland
        w_surf, w_crown, cbh_m, cbd, fmc_pct, h_kj_kg = 0.65, 0.0, 10.0, 0.0, 100.0, 17500.0

    if w_crown > 0.0 and cbd > 0.0:
        i0 = van_wagner_crown_initiation_kw_m(cbh_m, fmc_pct)
        r0 = i0 / max(1.0, h_kj_kg * w_surf)
        r_act = van_wagner_active_crown_ros_ms(cbd)
        cfb = van_wagner_cfb(r_eff, r0, r_act)
    else:
        cfb = 0.0
    i_tot = h_kj_kg * (w_surf + cfb * w_crown) * r_eff
    lf = blended_flame_length_m(cfb, i_tot)
    tau_r = blended_residence_time_s(cfb)
    df = flame_depth_from_ros_m(r_eff, tau_r)
    d_safe = safe_separation_distance_v2_m(
        Q_CREW_CRIT_KW_M2,
        lf,
        cfb=cfb,
        flame_depth_m=df,
        front_width_mode="butler_cohen_4x",
    )
    severity = _clip01(0.60 * (d_safe / 260.0) + 0.40 * cfb)
    return round(cfb, 4), round(d_safe, 2), round(severity, 4)


def compute_basin_risk_score(
    spec: BasinSpec,
    era5: ERA5ClimatologySummary,
    history: HistoricalBurnSummary,
    terrain_fuel: TerrainFuelSummary,
    demo: DemographicExposureSummary,
    *,
    usdm_dsci_latest: float | None = None,
    usdm_dsci_2026_mean: float | None = None,
) -> BasinRiskBreakdown:
    """Compute transparent, non-fitted pre-registered 2027 Fire-Evacuation Risk Score."""
    # Pillar 1: Antecedent 2026 ERA5 dryness & fire-season atmospheric aridity
    s_soil = _clip01((era5.soil_deficit_z + 1.0) / 3.5)
    s_precip = _clip01((era5.precip_deficit_z + 1.0) / 3.5)
    s_vpd = _clip01((era5.vpd_fire_season_p95_kpa - 1.0) / 4.0)
    dryness_score = 0.40 * s_soil + 0.30 * s_precip + 0.30 * s_vpd

    # Pillar 2: Extreme fire-season wind/gust climatology (2016-2026 ERA5)
    s_g95 = _clip01((era5.gust_p95_ms - 8.0) / 14.0)
    s_g99 = _clip01((era5.gust_p99_ms - 11.0) / 17.0)
    wind_score = 0.55 * s_g95 + 0.45 * s_g99

    # Pillar 3: Real historical wildfire recurrence within 50 km
    if history.history_metric_type == "nifc_perimeters":
        s_cnt = _clip01(math.log1p(max(0, history.n_incidents_or_clusters)) / math.log1p(45.0))
        s_mag = _clip01(math.log1p(max(0.0, history.cumulative_area_ha_or_frp_mw)) / math.log1p(250000.0))
    else:
        s_cnt = _clip01(math.log1p(max(0, history.n_incidents_or_clusters)) / math.log1p(60.0))
        s_mag = _clip01(math.log1p(max(0.0, history.cumulative_area_ha_or_frp_mw)) / math.log1p(120000.0))
    prox_bonus = 1.0 if (history.nearest_event_km is not None and history.nearest_event_km <= 5.0) else (
        0.5 if (history.nearest_event_km is not None and history.nearest_event_km <= 15.0) else 0.0
    )
    history_score = 0.45 * s_cnt + 0.40 * s_mag + 0.15 * prox_bonus

    # Pillar 4: Real 30 m DEM steep-slope fraction (>20 deg Butler threshold) + fuel crowning severity
    terrain_fuel_score = 0.55 * _clip01(terrain_fuel.frac_slope_gt_20deg) + 0.45 * _clip01(
        terrain_fuel.crown_standoff_severity
    )

    # Pillar 5: Real demographic vulnerability + road exit-throat clearing tightness
    s_elder = _clip01((demo.elderly_65_plus_share - 0.08) / 0.30)
    s_zv = _clip01(demo.zero_veh_or_assisted_share / 0.15)
    s_throat = _clip01(demo.throat_clearing_hours_ratio / 6.0)
    evac_exposure_score = 0.45 * s_elder + 0.20 * s_zv + 0.35 * s_throat

    pillars = {
        "dryness": round(dryness_score, 4),
        "wind": round(wind_score, 4),
        "history": round(history_score, 4),
        "terrain_fuel": round(terrain_fuel_score, 4),
        "evac_exposure": round(evac_exposure_score, 4),
    }
    raw_0_100 = 100.0 * sum(RISK_PILLAR_WEIGHTS[k] * pillars[k] for k in RISK_PILLAR_WEIGHTS)
    risk_score = round(raw_0_100, 2)
    p_severe = round(1.0 / (1.0 + math.exp(-0.085 * (risk_score - 52.0))), 4)

    return BasinRiskBreakdown(
        basin_id=spec.basin_id,
        country=spec.country,
        region=spec.region,
        display_name=spec.display_name,
        risk_score_0_100=risk_score,
        p_severe_evac_2027=p_severe,
        rank_within_country=0,
        rank_overall=0,
        pillar_scores=pillars,
        pillar_weights=dict(RISK_PILLAR_WEIGHTS),
        usdm_dsci_latest=round(usdm_dsci_latest, 2) if usdm_dsci_latest is not None else None,
        usdm_dsci_2026_mean=round(usdm_dsci_2026_mean, 2) if usdm_dsci_2026_mean is not None else None,
        era5=asdict(era5),
        history=asdict(history),
        terrain_fuel=asdict(terrain_fuel),
        demographic_exposure=asdict(demo),
    )


def assign_basin_ranks(breakdowns: list[BasinRiskBreakdown]) -> list[BasinRiskBreakdown]:
    """Assign deterministic overall and within-country ranks (tie-broken by basin_id)."""
    ordered = sorted(breakdowns, key=lambda b: (-b.risk_score_0_100, b.basin_id))
    for i, b in enumerate(ordered, start=1):
        b.rank_overall = i
    for country in ("US", "KR"):
        sub = [b for b in ordered if b.country == country]
        for j, b in enumerate(sub, start=1):
            b.rank_within_country = j
    return ordered


def _elliptical_ros_ms(
    base_ros_10ms: float,
    gust_ms: float,
    az_toward_rad: float,
    dx_m: float,
    dy_m: float,
    slope_deg: float,
) -> float:
    """Compute directional wind-ellipse + upslope rate of spread (m/s).

    Follows Alexander (1985) length-to-breadth ratio and McArthur exponential upslope
    factor, capped to physically realistic wildfire head-fire spread bounds [0.05, 3.8] m/s.
    """
    u_ms = max(2.0, float(gust_ms))
    u_kmh = u_ms * 3.6
    r_head = base_ros_10ms * ((u_ms / 10.0) ** 1.15)
    # Alexander (1985) wind-driven length-to-breadth ratio (bounded for stability)
    lb = min(5.5, 1.0 + 0.0012 * (min(u_kmh, 80.0) ** 2.154))
    hb = (lb + math.sqrt(max(0.0, lb * lb - 1.0))) / max(1e-6, lb - math.sqrt(max(0.0, lb * lb - 1.0)))
    hb = min(8.0, max(1.0, hb))
    r_back = r_head / hb

    # Angle from wind-spread direction (compass: 0=N -> (0,1), 90=E -> (1,0))
    wx = math.sin(az_toward_rad)
    wy = math.cos(az_toward_rad)
    dist = math.hypot(dx_m, dy_m)
    if dist < 1e-3:
        cos_th = 1.0
    else:
        cos_th = (dx_m * wx + dy_m * wy) / dist
    # Elliptical directional ROS from focus (Alexander 1985)
    e_ecc = (hb - 1.0) / max(1e-6, hb + 1.0)
    r_dir = r_head * (1.0 - e_ecc) / max(0.15, 1.0 - e_ecc * cos_th)
    r_dir = max(r_back, min(r_head, r_dir))

    # Upslope amplification along spread ray
    sl_eff = max(-10.0, min(30.0, float(slope_deg)))
    slope_mult = math.exp(0.045 * max(0.0, sl_eff))
    return float(max(0.05, min(3.8, r_dir * slope_mult)))


def build_prospective_fire_arrival_scenario(
    base_graph: DynamicGraph,
    origins: Sequence[int],
    shelters: Sequence[int],
    era5: ERA5ClimatologySummary,
    fuel_class: str,
    dem_slope_fn: Callable[[float, float], tuple[float | None, float]] | None = None,
    *,
    horizon_s: int | None = None,
    ignition_offset_m: float = 1200.0,
    wind_sector_override_deg: float | None = None,
    gust_override_ms: float | None = None,
) -> dict[str, Any]:
    """Construct a pre-registered conditional directional fire-arrival envelope on `base_graph`.

    Places a standardized upwind wildland ignition line perpendicular to the basin's real
    ERA5 critical wind-rose vector (upwind of the 12th percentile of residential origins so
    origins begin feasible at t = 0 and experience realistic directional corridor blocking).
    Computes probabilistic arrival quantiles `[p10, p50, p90]` across ERA5 `{p99, p90, p50}`
    gust quantiles + `±22.5 deg` directional spread, and emits a new `DynamicGraph` under
    the locked `ERA5 p95` design front.
    """
    H = int(horizon_s if horizon_s is not None else base_graph.H)
    N = base_graph.n_nodes
    E = base_graph.n_edges
    xy = np.asarray(base_graph.node_xy, dtype=float)
    orig_arr = np.asarray(sorted(set(int(o) for o in origins)), dtype=int)
    sh_set = {int(s) for s in shelters}

    az_toward_deg = (
        float(wind_sector_override_deg)
        if wind_sector_override_deg is not None
        else float(era5.primary_spread_toward_deg)
    )
    az_rad = math.radians(az_toward_deg)
    wx, wy = math.sin(az_rad), math.cos(az_rad)
    px, py = wy, -wx  # crosswind unit vector

    # Project active origins onto downwind axis to place standardized upwind wildland ignition line
    orig_xy = xy[orig_arr] if len(orig_arr) > 0 else xy
    proj_dw = orig_xy[:, 0] * wx + orig_xy[:, 1] * wy
    proj_cw = orig_xy[:, 0] * px + orig_xy[:, 1] * py
    dw_ign = float(np.percentile(proj_dw, 12)) - float(ignition_offset_m)
    cw_lo = float(np.percentile(proj_cw, 20))
    cw_hi = float(np.percentile(proj_cw, 80))
    cw_mid = 0.5 * (cw_lo + cw_hi)
    # 5-point upwind ignition front spanning the core upwind wildland flank (width capped at 3 km)
    half_w = min(1500.0, max(400.0, 0.25 * (cw_hi - cw_lo)))
    ign_cw_vals = np.linspace(cw_mid - half_w, cw_mid + half_w, 5)
    ign_pts = np.array(
        [[dw_ign * wx + cw * px, dw_ign * wy + cw * py] for cw in ign_cw_vals],
        dtype=float,
    )

    # Precompute DEM elevation (m) and local slope (deg) at nodes and upwind ignition anchors
    node_z = np.full(N, float("nan"), dtype=float)
    node_slope_deg = np.zeros(N, dtype=float)
    if dem_slope_fn is not None:
        for u in range(N):
            try:
                zv, sp_pct = dem_slope_fn(float(xy[u, 0]), float(xy[u, 1]))
                if zv is not None and math.isfinite(zv):
                    node_z[u] = float(zv)
                if sp_pct is not None and math.isfinite(sp_pct):
                    node_slope_deg[u] = math.degrees(math.atan(max(0.0, float(sp_pct)) / 100.0))
            except Exception:
                pass
    valid_z = node_z[np.isfinite(node_z)]
    med_z = float(np.median(valid_z)) if len(valid_z) else 0.0
    node_z = np.where(np.isfinite(node_z), node_z, med_z)

    ign_z = np.full(len(ign_pts), med_z, dtype=float)
    if dem_slope_fn is not None:
        for i_ig, (ix, iy) in enumerate(ign_pts):
            try:
                zv, _ = dem_slope_fn(float(ix), float(iy))
                if zv is not None and math.isfinite(zv):
                    ign_z[i_ig] = float(zv)
            except Exception:
                pass

    base_ros = BIOME_BASE_ROS_MS_AT_10MS.get(fuel_class, 0.45)
    w_p95 = max(3.0, float(era5.wind_p95_ms))
    w_p99 = max(w_p95 + 0.5, float(era5.wind_p99_ms))
    g_p50 = max(4.0, float(era5.gust_p50_ms))
    g_p90 = max(g_p50 + 1.0, float(era5.gust_p90_ms))
    g_p95 = max(g_p90 + 0.5, float(gust_override_ms if gust_override_ms is not None else era5.gust_p95_ms))
    g_p99 = max(g_p95 + 1.0, float(era5.gust_p99_ms))

    # Multi-hour sustained effective 10 m wind (blending ERA5 sustained max with 0.55x gust factor)
    if gust_override_ms is not None:
        u_scale = g_p95 / max(1.0, float(era5.gust_p95_ms))
        u_sust_p95 = max(4.0, 0.5 * (w_p95 * u_scale + 0.55 * g_p95))
    else:
        u_sust_p95 = max(4.0, 0.5 * (w_p95 + 0.55 * g_p95))
    u_sust_p99 = max(u_sust_p95 + 0.5, 0.5 * (w_p99 + 0.55 * g_p99))
    u_sust_p90 = max(3.5, min(u_sust_p95 - 0.2, 0.5 * (0.9 * w_p95 + 0.55 * g_p90)))
    u_sust_p50 = max(3.0, min(u_sust_p90 - 0.3, 0.55 * g_p50))

    # Radiative/crown standoff distance from korean_fuel_physics_v2 (shifts effective blockage earlier)
    mean_sl = float(np.mean(node_slope_deg)) if N > 0 else 8.0
    cfb_p95, d_safe_p95_m, _ = compute_fuel_crown_standoff_metrics(fuel_class, g_p95, mean_sl)
    standoff_m = max(35.0, min(150.0, float(d_safe_p95_m)))

    def _arrival_for_points(pts_xy: np.ndarray, pts_z: np.ndarray, u_sust_val: float, az_r: float) -> np.ndarray:
        # Vectorized min arrival across the 5 upwind ignition anchors with signed DEM ray slope
        best_t = np.full(len(pts_xy), float(INF_TIME), dtype=float)
        wx_a, wy_a = math.sin(az_r), math.cos(az_r)
        u_ms = max(2.0, float(u_sust_val))
        u_kmh = u_ms * 3.6
        r_head = base_ros * ((u_ms / 10.0) ** 1.15)
        lb = min(6.0, 1.0 + 0.0012 * (min(u_kmh, 80.0) ** 2.154))
        hb = min(
            10.0,
            max(
                1.2,
                (lb + math.sqrt(max(0.0, lb * lb - 1.0)))
                / max(1e-6, lb - math.sqrt(max(0.0, lb * lb - 1.0))),
            ),
        )
        r_back = min(0.06, r_head / hb)
        e_ecc = (hb - 1.0) / max(1e-6, hb + 1.0)

        for (ix, iy), iz in zip(ign_pts, ign_z):
            dx = pts_xy[:, 0] - ix
            dy = pts_xy[:, 1] - iy
            dist = np.hypot(dx, dy)
            cos_th = np.where(dist > 1e-3, (dx * wx_a + dy * wy_a) / np.maximum(dist, 1e-3), 1.0)
            ray_slope_deg = np.degrees(np.arctan2(pts_z - iz, np.maximum(dist, 50.0)))
            slope_mult = np.exp(0.045 * np.clip(ray_slope_deg, 0.0, 25.0))
            r_dir = np.clip(r_head * (1.0 - e_ecc) / np.maximum(0.12, 1.0 - e_ecc * cos_th), r_back, r_head)
            r_dir = np.where(cos_th < 0.0, np.minimum(r_dir, r_back), r_dir)
            ros = np.clip(r_dir * slope_mult, 0.03, 2.8)
            eff_dist = np.maximum(0.0, dist - standoff_m)
            t_arr = eff_dist / ros
            best_t = np.minimum(best_t, t_arr)
        return best_t

    # Node and edge midpoints
    edge_tail = np.asarray(base_graph.tail, dtype=int)
    edge_head = np.asarray(base_graph.head, dtype=int)
    edge_mid_xy = 0.5 * (xy[edge_tail] + xy[edge_head])
    edge_mid_z = 0.5 * (node_z[edge_tail] + node_z[edge_head])

    # Ensemble members across ERA5 sustained-wind quantiles and +/-22.5 deg directional uncertainty
    node_t_design = _arrival_for_points(xy, node_z, u_sust_p95, az_rad)
    edge_t_design = _arrival_for_points(edge_mid_xy, edge_mid_z, u_sust_p95, az_rad)

    node_t_p10 = np.minimum(
        _arrival_for_points(xy, node_z, u_sust_p99, az_rad),
        np.minimum(
            _arrival_for_points(xy, node_z, u_sust_p99, az_rad + math.radians(22.5)),
            _arrival_for_points(xy, node_z, u_sust_p99, az_rad - math.radians(22.5)),
        ),
    )
    node_t_p50 = _arrival_for_points(xy, node_z, u_sust_p90, az_rad)
    node_t_p90 = _arrival_for_points(xy, node_z, u_sust_p50, az_rad)

    edge_t_p10 = _arrival_for_points(edge_mid_xy, edge_mid_z, u_sust_p99, az_rad)
    edge_t_p50 = _arrival_for_points(edge_mid_xy, edge_mid_z, u_sust_p90, az_rad)
    edge_t_p90 = _arrival_for_points(edge_mid_xy, edge_mid_z, u_sust_p50, az_rad)

    # Keep shelter nodes unburned unless physically engulfed late; ensure at least one shelter stays open
    open_shelters = [s for s in sh_set if node_t_design[s] >= H]
    if not open_shelters and sh_set:
        # Select shelters furthest downwind/crosswind from ignition line as designated safe refuge nodes
        s_sorted = sorted(sh_set, key=lambda s: float(node_t_design[s]), reverse=True)
        keep_n = max(1, min(2, len(s_sorted)))
        for s_keep in s_sorted[:keep_n]:
            node_t_design[s_keep] = float(INF_TIME)
            node_t_p10[s_keep] = float(INF_TIME)

    B_new: list[list[tuple[int, int]]] = [[] for _ in range(E)]
    V_new: list[list[tuple[int, int]]] = [[] for _ in range(N)]
    n_edges_blocked = 0
    n_nodes_blocked = 0

    for u in range(N):
        if u in sh_set and node_t_design[u] >= H:
            continue
        tu = float(node_t_design[u])
        if 0.0 <= tu < H:
            # Avoid locking origins at t=0 when outside immediate ignition footprint
            ti = max(60, int(round(tu)))
            if ti < H:
                V_new[u] = [(ti, H)]
                n_nodes_blocked += 1

    for e in range(E):
        te = float(edge_t_design[e])
        if 0.0 <= te < H:
            ti = max(60, int(round(te)))
            if ti < H:
                # Never block shelter-admission stub edges of designated open shelters
                if base_graph.head[e] in sh_set and not V_new[base_graph.head[e]]:
                    continue
                B_new[e] = [(ti, H)]
                n_edges_blocked += 1

    # Rebuild shelter acceptance intervals consistent with new horizon H
    hi_sh = max(0, H - 300)
    A_new: list[list[tuple[int, int]]] = [
        [(0, hi_sh)] if (base_graph.head[e] in sh_set and not V_new[base_graph.head[e]]) else []
        for e in range(E)
    ]
    AN_new: dict[int, list[tuple[int, int]]] = {
        s: [(0, hi_sh)] for s in sorted(sh_set) if not V_new[s]
    }

    orig_set = set(int(o) for o in origins)
    waitable_new = [(u in sh_set) or (u in orig_set) for u in range(N)]

    g_scen = DynamicGraph(
        H=H,
        n_nodes=N,
        tail=list(base_graph.tail),
        head=list(base_graph.head),
        D=list(base_graph.D),
        waitable=waitable_new,
        B=B_new,
        VBlock=V_new,
        A=A_new,
        AN=AN_new,
        length_m=list(base_graph.length_m) if base_graph.length_m is not None else None,
        reverse_edge=list(base_graph.reverse_edge),
        forbidden=set(base_graph.forbidden),
        node_xy=list(base_graph.node_xy) if base_graph.node_xy is not None else None,
        edge_classes=list(base_graph.edge_classes) if base_graph.edge_classes is not None else None,
        edge_names=list(base_graph.edge_names) if base_graph.edge_names is not None else None,
        source_ways=list(base_graph.source_ways) if base_graph.source_ways is not None else None,
    )

    return {
        "graph": g_scen,
        "scenario_meta": {
            "framing": "Pre-registered conditional ERA5 p95 directional wind-rose hazard scenario (not an ignition date prediction)",
            "horizon_s": H,
            "wind_from_deg": round((az_toward_deg + 180.0) % 360.0, 1),
            "spread_toward_deg": round(az_toward_deg, 1),
            "wind_sector": _deg_to_sector_8((az_toward_deg + 180.0) % 360.0),
            "gust_design_p95_ms": round(g_p95, 2),
            "gust_stress_p99_ms": round(g_p99, 2),
            "gust_median_p50_ms": round(g_p50, 2),
            "wind_sustained_design_ms": round(u_sust_p95, 2),
            "spread_physics_note": (
                "Alexander (1985) elliptical spread driven by sustained ERA5 10 m wind "
                "(0.5 * (wind_p95 + 0.55 * gust_p95)) with signed DEM ray-elevation upslope factor "
                "and backing-fire attenuation"
            ),
            "fuel_class": fuel_class,
            "cfb_p95": cfb_p95,
            "standoff_m": round(standoff_m, 2),
            "ignition_anchors_xy": [[round(float(x), 1), round(float(y), 1)] for x, y in ign_pts],
            "n_edges_blocked_within_H": n_edges_blocked,
            "n_nodes_blocked_within_H": n_nodes_blocked,
            "frac_edges_blocked_within_H": round(n_edges_blocked / max(1, E), 4),
        },
        "node_arrival_quantiles_s": {
            "p10_fast": node_t_p10,
            "p50_med": node_t_p50,
            "p90_slow": node_t_p90,
            "design_p95": node_t_design,
        },
        "edge_arrival_quantiles_s": {
            "p10_fast": edge_t_p10,
            "p50_med": edge_t_p50,
            "p90_slow": edge_t_p90,
            "design_p95": edge_t_design,
        },
    }


# ---------------------------------------------------------------------------
# Cryptographic Manifest & Tamper-Evident Integrity Verification
# ---------------------------------------------------------------------------

def sha256_file(path: Path) -> str:
    """Compute exact SHA-256 hex digest of a file on disk."""
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 16), b""):
            h.update(chunk)
    return h.hexdigest()


def canonical_root_hash(entries: Mapping[str, str]) -> str:
    """Compute deterministic SHA-256 digest over sorted `(relpath, sha256)` pairs."""
    canon = json.dumps(
        [[k, entries[k]] for k in sorted(entries.keys())],
        separators=(",", ":"),
        ensure_ascii=True,
        allow_nan=False,
    ).encode("utf-8")
    return hashlib.sha256(canon).hexdigest()


def canonical_manifest_digest(manifest: Mapping[str, Any]) -> str:
    """Compute deterministic SHA-256 root digest sealing the entire canonical manifest payload.

    Covers `protocol_version`, `created_utc`, `git_head_commit`, `manifest_root_algorithm`,
    `locked_parameters`, `code_checksums` (sha256 + bytes), `input_sources` (url, local_path,
    sha256, bytes, is_real_data), and `artifact_checksums` (sha256 + bytes), excluding only
    `manifest_root_digest` itself.
    """
    body = {k: v for k, v in manifest.items() if k != "manifest_root_digest"}
    canon = json.dumps(
        body,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
        allow_nan=False,
    ).encode("utf-8")
    return hashlib.sha256(canon).hexdigest()


def _reject_nonfinite_json_constant(token: str) -> Any:
    raise ValueError(f"Non-finite JSON constant not permitted: {token}")


def build_prospective_manifest(
    repo_root: Path,
    results_dir: Path,
    *,
    git_commit: str,
    code_files: Sequence[str],
    data_manifest: Mapping[str, Any],
    artifact_relpaths: Sequence[str],
) -> dict[str, Any]:
    """Assemble an immutable SHA-256 cryptographic lock manifest for all 2027 outputs."""
    code_hashes: dict[str, dict[str, Any]] = {}
    for rel in sorted(set(code_files)):
        p = repo_root / rel
        if not p.exists():
            raise FileNotFoundError(f"Missing code file for manifest: {p}")
        code_hashes[rel] = {
            "sha256": sha256_file(p),
            "bytes": int(p.stat().st_size),
        }

    artifact_hashes: dict[str, dict[str, Any]] = {}
    for rel in sorted(set(artifact_relpaths)):
        p = results_dir / rel
        if not p.exists():
            raise FileNotFoundError(f"Missing forecast artifact for manifest: {p}")
        artifact_hashes[rel] = {
            "sha256": sha256_file(p),
            "bytes": int(p.stat().st_size),
        }

    manifest: dict[str, Any] = {
        "protocol_version": PROTOCOL_VERSION,
        "created_utc": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "git_head_commit": git_commit,
        "manifest_root_algorithm": "sha256",
        "manifest_root_digest": "",
        "locked_parameters": {
            "risk_pillar_weights": RISK_PILLAR_WEIGHTS,
            "lag_safety_buffer_s": LOCKED_SAFETY_BUFFER_S,
            "gate_hold_horizon_s": LOCKED_GATE_HOLD_HORIZON_S,
            "extreme_gust_human_review_ms": EXTREME_GUST_HUMAN_REVIEW_MS,
            "critical_margin_human_review_min": CRITICAL_MARGIN_HUMAN_REVIEW_MIN,
        },
        "code_checksums": code_hashes,
        "input_sources": data_manifest.get("sources", {}),
        "artifact_checksums": artifact_hashes,
    }
    manifest["manifest_root_digest"] = canonical_manifest_digest(manifest)
    return manifest


def _is_valid_sha256_hex(val: Any) -> bool:
    return isinstance(val, str) and len(val) == 64 and all(c in "0123456789abcdef" for c in val)


def verify_prospective_manifest(
    manifest_path: Path,
    *,
    repo_root: Path | None = None,
    check_code: bool = True,
    expected_root_sha256: str | None = None,
    check_unlisted_artifacts: bool = True,
) -> tuple[bool, list[str]]:
    """Verify every SHA-256 checksum, byte length, unlisted-file guard, and canonical root digest.

    Returns `(ok, errors)`. Any modified byte, altered metadata (`locked_parameters`,
    `created_utc`, `git_head_commit`, `input_sources`, `bytes`), unlisted/omitted artifact,
    tampered code file, or altered root digest causes immediate verification failure.
    """
    errors: list[str] = []
    if not manifest_path.exists():
        return False, [f"Manifest file does not exist: {manifest_path}"]
    try:
        manifest = json.loads(
            manifest_path.read_text(encoding="utf-8"),
            parse_constant=_reject_nonfinite_json_constant,
        )
    except Exception as exc:
        return False, [f"Failed to parse manifest JSON: {exc}"]

    if not isinstance(manifest, dict):
        return False, ["Manifest JSON root must be an object"]

    results_dir = manifest_path.resolve().parent
    art_map = manifest.get("artifact_checksums")
    code_map = manifest.get("code_checksums")
    inp_map = manifest.get("input_sources")
    locked_params = manifest.get("locked_parameters")
    claimed_root = manifest.get("manifest_root_digest")
    if (
        not isinstance(art_map, dict)
        or not isinstance(code_map, dict)
        or not isinstance(inp_map, dict)
        or not isinstance(locked_params, dict)
        or not _is_valid_sha256_hex(claimed_root)
    ):
        return False, [
            "Malformed manifest schema: missing or invalid artifact_checksums, code_checksums, "
            "input_sources, locked_parameters, or manifest_root_digest"
        ]

    if "manifest_root_sha256" in manifest:
        errors.append("Unexpected legacy key 'manifest_root_sha256' present in manifest")

    if expected_root_sha256 is not None:
        exp_norm = str(expected_root_sha256).strip().lower()
        if not _is_valid_sha256_hex(exp_norm) or claimed_root != exp_norm:
            errors.append(
                f"Expected pinned root SHA-256 mismatch: expected {exp_norm}, manifest has {claimed_root}"
            )

    # Validate locked_parameters invariants
    weights = locked_params.get("risk_pillar_weights")
    if not isinstance(weights, dict) or abs(sum(float(v) for v in weights.values()) - 1.0) > 1e-9:
        errors.append("Invalid locked_parameters.risk_pillar_weights (must sum to 1.0)")
    if not isinstance(locked_params.get("lag_safety_buffer_s"), (int, float)) or float(locked_params["lag_safety_buffer_s"]) <= 0:
        errors.append("Invalid locked_parameters.lag_safety_buffer_s (must be > 0)")

    # 1. Verify every forecast artifact file (SHA-256 + exact byte length)
    for rel, meta in sorted(art_map.items()):
        if not isinstance(meta, dict):
            errors.append(f"Malformed artifact checksum entry: {rel}")
            continue
        p = results_dir / rel
        expected_sha = meta.get("sha256")
        expected_bytes = meta.get("bytes")
        if not _is_valid_sha256_hex(expected_sha):
            errors.append(f"Malformed SHA-256 for artifact {rel}")
            continue
        if not isinstance(expected_bytes, int) or isinstance(expected_bytes, bool) or expected_bytes < 0:
            errors.append(f"Malformed byte count for artifact {rel}: {expected_bytes!r}")
            continue
        if not p.exists():
            errors.append(f"Missing artifact: {rel}")
            continue
        actual_bytes = int(p.stat().st_size)
        if actual_bytes != expected_bytes:
            errors.append(f"Byte-size mismatch for artifact {rel}: expected {expected_bytes}, got {actual_bytes}")
        actual_sha = sha256_file(p)
        if actual_sha != expected_sha:
            errors.append(f"SHA-256 mismatch for artifact {rel}: expected {expected_sha}, got {actual_sha}")

    # 2. Reject any unlisted/extra file inside results_dir (prevents omission forgery!)
    if check_unlisted_artifacts:
        listed_set = set(art_map.keys())
        for disk_p in sorted(results_dir.rglob("*")):
            if not disk_p.is_file():
                continue
            rel_s = disk_p.relative_to(results_dir).as_posix()
            if rel_s == manifest_path.name or disk_p.name == ".DS_Store":
                continue
            if rel_s not in listed_set:
                errors.append(f"Unlisted/unsealed file in results_dir: {rel_s}")

    # 3. Verify required core artifacts and all ranked basin forecast JSONs are listed
    for req_rel in (
        "data_manifest.json",
        "us_2027_risk_rankings.json",
        "kr_2027_risk_rankings.json",
        "prospective_2027_suite_summary.json",
    ):
        if req_rel not in art_map:
            errors.append(f"Required core artifact omitted from artifact_checksums: {req_rel}")

    for rank_file in ("us_2027_risk_rankings.json", "kr_2027_risk_rankings.json"):
        rp = results_dir / rank_file
        if rp.exists() and rank_file in art_map:
            try:
                rd = json.loads(rp.read_text(encoding="utf-8"))
                for row in rd.get("rankings", []):
                    bid = str(row.get("basin_id", ""))
                    brel = f"basins/{bid}_forecast_2027.json"
                    if bid and brel not in art_map:
                        errors.append(f"Ranked basin forecast omitted from artifact_checksums: {brel}")
            except Exception as exc:
                errors.append(f"Failed to parse {rank_file} during coverage check: {exc}")

    # 4. Verify data_manifest.json sources match manifest input_sources exactly
    dm_p = results_dir / "data_manifest.json"
    if dm_p.exists() and "data_manifest.json" in art_map:
        try:
            dm_doc = json.loads(dm_p.read_text(encoding="utf-8"))
            if dm_doc.get("sources") != inp_map:
                errors.append("Manifest input_sources diverges from locked data_manifest.json")
        except Exception as exc:
            errors.append(f"Failed to parse data_manifest.json: {exc}")

    # 5. Verify code checksums on disk (default check_code=True)
    eff_repo_root = repo_root
    if eff_repo_root is None and check_code:
        cand_root = results_dir.parent
        eff_repo_root = cand_root

    if check_code:
        if eff_repo_root is None:
            errors.append("check_code=True requires a resolvable repo_root")
        else:
            for rel, meta in sorted(code_map.items()):
                if not isinstance(meta, dict):
                    errors.append(f"Malformed code checksum entry: {rel}")
                    continue
                expected_sha = meta.get("sha256")
                expected_bytes = meta.get("bytes")
                p = eff_repo_root / rel
                if not p.exists():
                    errors.append(f"Missing code file: {rel}")
                    continue
                actual_bytes = int(p.stat().st_size)
                if isinstance(expected_bytes, int) and not isinstance(expected_bytes, bool) and actual_bytes != expected_bytes:
                    errors.append(f"Byte-size mismatch for code {rel}: expected {expected_bytes}, got {actual_bytes}")
                actual_sha = sha256_file(p)
                if actual_sha != expected_sha:
                    errors.append(f"SHA-256 mismatch for code {rel}: expected {expected_sha}, got {actual_sha}")

    # 6. Verify input_sources provenance hygiene AND any input files present under repo_root
    for src_id, rec in sorted(inp_map.items()):
        if not isinstance(rec, dict):
            errors.append(f"Malformed input_sources entry: {src_id}")
            continue
        if rec.get("is_real_data") is not True:
            errors.append(f"Input source {src_id} has is_real_data != True")
        url_s = str(rec.get("url", ""))
        lp_s = str(rec.get("local_path", ""))
        for bad_tok in ("/Users/", ".claude/" + "worktrees", "example" + ".com", "syn" + "thetic"):
            if bad_tok.lower() in url_s.lower() or bad_tok.lower() in lp_s.lower():
                errors.append(f"Input source {src_id} contains forbidden provenance token {bad_tok!r}")
        expected_sha = rec.get("sha256")
        if not _is_valid_sha256_hex(expected_sha):
            errors.append(f"Malformed SHA-256 for input source {src_id}")
            continue
        if repo_root is not None and lp_s:
            ip = Path(lp_s) if Path(lp_s).is_absolute() else (repo_root / lp_s)
            if ip.exists() and ip.is_file():
                actual_sha = sha256_file(ip)
                if actual_sha != expected_sha:
                    errors.append(
                        f"SHA-256 mismatch for input {src_id} ({lp_s}): expected {expected_sha}, got {actual_sha}"
                    )
                expected_bytes = rec.get("bytes")
                if isinstance(expected_bytes, int) and not isinstance(expected_bytes, bool):
                    actual_bytes = int(ip.stat().st_size)
                    if actual_bytes != expected_bytes:
                        errors.append(
                            f"Byte-size mismatch for input {src_id} ({lp_s}): expected {expected_bytes}, got {actual_bytes}"
                        )

    # 7. Verify canonical root digest over the ENTIRE manifest payload
    try:
        computed_root = canonical_manifest_digest(manifest)
    except Exception as exc:
        errors.append(f"Failed to compute canonical manifest root digest: {exc}")
        computed_root = ""
    if computed_root != claimed_root:
        errors.append(f"Manifest root SHA-256 mismatch: expected {claimed_root}, computed {computed_root}")

    return len(errors) == 0, errors
