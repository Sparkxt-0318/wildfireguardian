"""Korean Forest-Stand Fuel-Physics & Solid-Flame Radiant-Heat Module (Experiment V Audit).

Implements the literature-grounded fuel-behavior and radiative heat-flux equations
audited under Experiment V (narrowed scope: parameter provenance table, citation check,
stand-type sensitivity analysis, and comparison with published field measurements).

All cited numerical constants are audited in `REFERENCES_CHECK.md` and
`EXPERIMENT_V_FUEL_PHYSICS_AUDIT.md`. Every constant whose value was NOT directly
confirmed in an opened primary source PDF in `sources/` is explicitly tagged
`UNSOURCED`.

Opened primary sources (see `REFERENCES_CHECK.md` for URLs, SHA-256 hashes, and exact
pages/tables/equations):
  1. Won, M. S., Koo, K. S., Lee, M. B., & Lee, S. Y. (2006). Fuel Type Classification
     and Fuel Loading in Central Interior, Korea: Uiseong-Gun. USDA Forest Service
     Proceedings RMRS-P-41, pp. 305-319.
  2. Song, J.-h., Jang, M.-n., Lee, B.-d., Lee, W.-h., Im, S.-k., Lee, H., &
     Kim, S.-y. (2026). Allometric Equations for Estimating Crown Fuel Biomass of
     Pinus densiflora in South Korea. Forests, 17(5), 549.
  3. Rothermel, R. C. (1972). A Mathematical Model for Predicting Fire Spread in
     Wildland Fuels. USDA Forest Service Research Paper INT-115.
  4. Andrews, P. L., & Rothermel, R. C. (1982). Charts for Interpreting Wildland
     Fire Behavior Characteristics. USDA Forest Service Gen. Tech. Rep. INT-131.
  5. Rothermel, R. C. (1991). Predicting Behavior and Size of Crown Fires in the
     Northern Rocky Mountains. USDA Forest Service Research Paper INT-438.
  6. Cohen, J. D., & Butler, B. W. (1998). Modeling Potential Structure Ignitions
     from Flame Radiation Exposure with Implications for Wildland/Urban Interface
     Fire Management. Proc. 13th Fire and Forest Meteorology Conference, pp. 81-86.
  7. Scott, J. H., & Reinhardt, E. D. (2001). Assessing Crown Fire Potential by
     Linking Models of Surface and Crown Fire Behavior. USDA Forest Service
     Research Paper RMRS-RP-29.
  8. Scott, J. H., & Burgan, R. E. (2005). Standard Fire Behavior Fuel Models:
     A Comprehensive Set for Use with Rothermel's Surface Fire Spread Model.
     USDA Forest Service Gen. Tech. Rep. RMRS-GTR-153.
  9. Butler, B. W. (2010). Characterization of Convective Heating in Full Scale
     Wildland Fires. Proc. VI International Conference on Forest Fire Research.
 10. Frankman, D., Webb, B. W., Butler, B. W., Jimenez, D., Forthofer, J. M.,
     Sopko, P., Shannon, K. S., Hiers, J. K., & Ottmar, R. D. (2013). Measurements
     of Convective and Radiative Heating in Wildland Fires. Int. J. Wildland Fire,
     22(2), 157-167 (published online 11 September 2012).
 11. Butler, B. W. (2014). Wildland Firefighter Safety Zones: A Review of Past
     Science and Summary of Future Needs. Int. J. Wildland Fire, 23(3), 295-308.
 12. Butler, B., Teske, C., Jimenez, D., O'Brien, J., Sopko, P., Wold, C.,
     Vosburgh, M., Hornsby, B., & Loudermilk, E. (2016). Observations of Energy
     Transport and Rate of Spreads from Low-Intensity Fires in Longleaf Pine
     Habitat - RxCADRE 2012. Int. J. Wildland Fire, 25(1), 76-89.
"""
from __future__ import annotations

import math
from dataclasses import dataclass

# ---------------------------------------------------------------------------
# 1. Fundamental & Model Constants (Every Constant Explicitly Audited)
# ---------------------------------------------------------------------------

# Radiative heat transfer constants
SIGMA_KW = 5.670374419e-11          # kW m^-2 K^-4 | Exact SI/CODATA 2018 Stefan-Boltzmann constant
DEFAULT_FLAME_TEMP_K = 1200.0       # K | SOURCED: Cohen & Butler (1998, p. 83); Butler (2014, p. 299, Table 1 p. 301)
FLAME_TEMP_LOW_K = 1078.0           # K | SOURCED: Butler et al. (2016, Table 5 p. 85, L2G mean peak T_air 805 C = 1078 K)
FLAME_TEMP_HIGH_K = 1400.0          # K | SOURCED: Butler (2010, p. 5, lower-canopy crown peak ~1400 K, citing Butler et al. 2004)
DEFAULT_EMISSIVITY = 1.0            # dimensionless | SOURCED: Cohen & Butler (1998, p. 83); Butler (2014, p. 299, Table 1 p. 301)
FLAME_ABSORPTION_COEFF_M1 = 0.7     # m^-1 | SOURCED: Butler (2014, Fig. 3 caption p. 299; range 0.2-1.0 m^-1 on p. 300)
DEFAULT_RECEIVER_HEIGHT_M = 1.5     # m | UNSOURCED: engineering standing-height assumption (field sensors used 0.5-1.0 m)

# Human / vehicle / suppression thresholds
Q_CREW_CRIT_KW_M2 = 7.0             # kW m^-2 | SOURCED: Cohen & Butler (1998, Table 1 p. 84); Butler (2014, pp. 298-299, Table 1 p. 301)
Q_VAN_CRIT_KW_M2 = 12.0             # kW m^-2 | UNSOURCED: unverified sheltered-vehicle transit assumption (retained for audit transparency)
I_DIRECT_ATTACK_USFS_KW_M = 3461.5  # kW m^-1 | SOURCED: Andrews & Rothermel (1982, Table 1 p. 3) & Rothermel (1991, p. 11): 1,000 Btu ft^-1 s^-1
I_DIRECT_ATTACK_LEGACY_KW_M = 4000.0  # kW m^-1 | UNSOURCED (original Canadian FBP / Hirsch & Martell 1996 PDF not opened)

# Flame front width geometry constants
FRONT_WIDTH_FIXED_20M = 20.0        # m | SOURCED: Butler (2014, p. 299, Fig. 3 caption: Butler & Cohen 1998a & Zarate et al. 2008)
FRONT_WIDTH_PROP_RATIO = 3.5        # dimensionless (W / L_f) | UNSOURCED: numerical calibration reproducing Butler & Cohen 4*L_f rule
FRONT_WIDTH_PROP_MIN_M = 1.0        # m | UNSOURCED: numerical floor for very short flames
FRONT_WIDTH_LONG_LINE_M = 375.0     # m | UNSOURCED: VIIRS 375 m raster cell width probing Rossi et al. (2011) W/L_f > 50 regime

# Rothermel (1972) dead-fuel moisture damping & heat of preignition constants
ROTHERMEL_ETA_C1 = 2.59             # dimensionless | SOURCED: Rothermel (1972, Eq. 29, p. 26)
ROTHERMEL_ETA_C2 = 5.11             # dimensionless | SOURCED: Rothermel (1972, Eq. 29, p. 26)
ROTHERMEL_ETA_C3 = 3.52             # dimensionless | SOURCED: Rothermel (1972, Eq. 29, p. 26)
ROTHERMEL_QIG_A_KJ_KG = 581.0       # kJ kg^-1 | SOURCED: Rothermel (1972, Eq. 12, p. 26: 250 Btu/lb * 2.324 kJ/kg per Scott & Reinhardt 2001 App. C p. 47)
ROTHERMEL_QIG_B_KJ_KG = 2594.0      # kJ kg^-1 | SOURCED: Rothermel (1972, Eq. 12, p. 26: 1,116 Btu/lb * 2.324 = 2593.6 kJ/kg per Scott & Reinhardt 2001 App. C p. 47)
ROTHERMEL_MX_DEFAULT = 0.30         # fraction (dry basis) | SOURCED: Rothermel (1972, p. 27: fiber saturation point 0.30)
SCOTT_BURGAN_MX_TL6 = 0.25          # fraction (dry basis) | SOURCED: Scott & Burgan (2005, TL6 broadleaf litter, p. 62: 25%)
SCOTT_BURGAN_MX_TL8 = 0.35          # fraction (dry basis) | SOURCED: Scott & Burgan (2005, TL8 long-needle pine litter, p. 64: 35%)

# Wildland fuel heat content bounds (non-Korean standard values; no Korean bomb-calorimetry PDF opened)
HEAT_CONTENT_LOW_KJ_KG = 18000.0    # kJ kg^-1 | SOURCED: Scott & Reinhardt (2001, p. 21, Table 5 p. 28, p. 29)
HEAT_CONTENT_CENTRAL_KJ_KG = 18608.0  # kJ kg^-1 | SOURCED: Rothermel (1991, p. 8) & Scott & Burgan (2005, p. 3): 8,000 Btu/lb * 2.326 kJ/kg
HEAT_CONTENT_HIGH_KJ_KG = 19500.0   # kJ kg^-1 | SOURCED: Butler (2014, Table 2 footnote B, p. 302: 19.5 MJ/kg)

# Byram (1959) & Thomas (1963) flame-length constants
BYRAM_FLAME_COEFF = 0.0775          # m (kW m^-1)^-0.46 | SOURCED: Andrews & Rothermel (1982, Eq. 3 p. 12) & Rothermel (1991, Eq. 2 p. 8) 0.45*I^0.46 ft -> SI
BYRAM_FLAME_EXP = 0.46              # dimensionless | SOURCED: Andrews & Rothermel (1982, Eq. 3 p. 12); Rothermel (1991, Eq. 2 p. 8)
THOMAS_FLAME_COEFF = 0.0266         # m (kW m^-1)^-(2/3) | SOURCED: Rothermel (1991, pp. 8 & 11: Thomas 1963 0.2*I^(2/3) ft -> SI; 1,000 Btu/ft/s -> 20 ft)
THOMAS_FLAME_EXP = 2.0 / 3.0        # dimensionless | SOURCED: Rothermel (1991, pp. 8 & 11, quoting Thomas 1963)

# Van Wagner (1977, 1993) crown-fire initiation & transition constants (confirmed in Scott & Reinhardt 2001)
VW_INIT_SCALE = 0.010               # dimensionless (1/100) | SOURCED: Scott & Reinhardt (2001, Eq. 11 p. 13, quoting Van Wagner 1977)
VW_INIT_A = 460.0                   # kJ kg^-1 | SOURCED: Scott & Reinhardt (2001, Eq. 11 p. 13, quoting Van Wagner 1977)
VW_INIT_B = 25.9                    # kJ kg^-1 pct^-1 | SOURCED: Scott & Reinhardt (2001, Eq. 11 p. 13, quoting Van Wagner 1977)
VW_INIT_EXP = 1.5                   # dimensionless | SOURCED: Scott & Reinhardt (2001, Eq. 11 p. 13, quoting Van Wagner 1977)
VW_ACTIVE_MASS_FLOW_KG_M2_S = 0.05  # kg m^-2 s^-1 (3.0 m min^-1 / CBD) | SOURCED: Scott & Reinhardt (2001, Eqs. 13-14 p. 14, quoting Van Wagner 1977)
VW_CFB_TARGET_REMAIN = 0.1          # dimensionless (1 - 0.9) | SOURCED: Scott & Reinhardt (2001, App. A Eq. 26 p. 39, quoting Van Wagner 1993)
VW_CFB_SPAN_FRAC = 0.9              # dimensionless | SOURCED: Scott & Reinhardt (2001, App. A Eq. 26 p. 39, quoting Van Wagner 1993)
FMC_FOLIAR_LOW_HAZARD_PCT = 120.0   # % dry mass | SOURCED: Scott & Reinhardt (2001, p. 13, North American conifer range 85-120%)
FMC_FOLIAR_CENTRAL_PCT = 100.0      # % dry mass | SOURCED: Scott & Reinhardt (2001, pp. 7, 13, 28, 29, nominal 100%)
FMC_FOLIAR_HIGH_HAZARD_PCT = 85.0   # % dry mass | SOURCED: Scott & Reinhardt (2001, p. 13, North American conifer range 85-120%)

# Song et al. (2026, Forests 17(5):549, Table 3 p. 8) Korean Pinus densiflora allometric equations
# Wt (kg/tree) = exp(a * ln(DBH_cm) + b) * CF
SONG2026_NEEDLES_A = 1.893          # dimensionless | SOURCED: Song et al. (2026, Table 3, p. 8)
SONG2026_NEEDLES_B = -3.835         # dimensionless | SOURCED: Song et al. (2026, Table 3, p. 8)
SONG2026_NEEDLES_CF = 1.028         # dimensionless | SOURCED: Song et al. (2026, Table 3, p. 8)
SONG2026_BR_0_05_A = 1.828          # dimensionless | SOURCED: Song et al. (2026, Table 3, p. 8)
SONG2026_BR_0_05_B = -4.086         # dimensionless | SOURCED: Song et al. (2026, Table 3, p. 8)
SONG2026_BR_0_05_CF = 1.054         # dimensionless | SOURCED: Song et al. (2026, Table 3, p. 8)
SONG2026_BR_05_10_A = 1.748         # dimensionless | SOURCED: Song et al. (2026, Table 3, p. 8)
SONG2026_BR_05_10_B = -4.043        # dimensionless | SOURCED: Song et al. (2026, Table 3, p. 8)
SONG2026_BR_05_10_CF = 1.056        # dimensionless | SOURCED: Song et al. (2026, Table 3, p. 8)

# Scenario design & road-geometry constants (all UNSOURCED engineering parameters)
DEFAULT_FMC_LEVELS: tuple[float, ...] = (0.06, 0.10, 0.15)  # fraction | UNSOURCED: scenario sensitivity grid (6%, 10%, 15% dead fine FMC)
REFERENCE_FMC = 0.10                # fraction | UNSOURCED: reference dead fine FMC for relative moisture multiplier
ROADSIDE_THINNING_BUFFER_M = 30.0   # m | UNSOURCED: hypothesized roadside buffer width (no opened KFS/NIFoS standard PDF)

OSM_ROAD_HALF_WIDTH_M: dict[str, float] = {  # m | UNSOURCED: assumed half-width from road centerline to forest edge
    "motorway": 15.0,
    "motorway_link": 15.0,
    "trunk": 15.0,
    "trunk_link": 15.0,
    "primary": 10.0,
    "primary_link": 10.0,
    "secondary": 7.5,
    "secondary_link": 7.5,
    "tertiary": 5.0,
    "tertiary_link": 5.0,
    "unclassified": 5.0,
    "residential": 5.0,
    "living_street": 5.0,
    "service": 5.0,
    "track": 5.0,
    "path": 5.0,
}


# ---------------------------------------------------------------------------
# 2. Korean Forest-Stand Fuel Classes (Low / Central / High Hazard Bounds)
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class KoreanFuelStandSpec:
    stand_id: str
    korean_name: str
    english_label: str
    # Tuples ordered as (low_hazard, central, high_hazard)
    w_s_bounds_kg_m2: tuple[float, float, float]
    w_c_bounds_kg_m2: tuple[float, float, float]
    heat_of_combustion_bounds_kj_kg: tuple[float, float, float]
    cbh_bounds_m: tuple[float, float, float]          # Higher CBH = lower crown hazard
    cbd_bounds_kg_m3: tuple[float, float, float]
    fmc_foliar_pct_bounds: tuple[float, float, float]  # Higher foliar moisture = lower crown hazard
    moisture_of_extinction: float
    can_crown: bool
    # Unsourced scenario-level behavioral multipliers (NOT used in raw physical sensitivity)
    spotting_multiplier: float
    ros_stand_factor_bounds: tuple[float, float, float]
    # Explicit per-field provenance audit tags
    provenance_notes: dict[str, str]

    def _pick(self, tup: tuple[float, float, float], bound: str) -> float:
        idx_map = {"low": 0, "central": 1, "high": 2}
        if bound not in idx_map:
            raise ValueError(f"Unknown bound {bound!r}; expected one of ('low', 'central', 'high')")
        return float(tup[idx_map[bound]])

    def w_s(self, bound: str = "central") -> float:
        return self._pick(self.w_s_bounds_kg_m2, bound)

    def w_c(self, bound: str = "central") -> float:
        return self._pick(self.w_c_bounds_kg_m2, bound)

    def heat_of_combustion(self, bound: str = "central") -> float:
        return self._pick(self.heat_of_combustion_bounds_kj_kg, bound)

    def cbh(self, bound: str = "central") -> float:
        return self._pick(self.cbh_bounds_m, bound)

    def cbd(self, bound: str = "central") -> float:
        return self._pick(self.cbd_bounds_kg_m3, bound)

    def fmc_foliar_pct(self, bound: str = "central") -> float:
        return self._pick(self.fmc_foliar_pct_bounds, bound)

    def ros_stand_factor(self, bound: str = "central") -> float:
        return self._pick(self.ros_stand_factor_bounds, bound)


KOREAN_FUEL_STANDS: dict[str, KoreanFuelStandSpec] = {
    "PINUS_DENSIFLORA": KoreanFuelStandSpec(
        stand_id="PINUS_DENSIFLORA",
        korean_name="소나무림 (침엽수)",
        english_label="Korean Red Pine (Pinus densiflora)",
        w_s_bounds_kg_m2=(0.765, 0.862, 1.099),            # SOURCED: Won et al. (2006, Table 8 p. 315: C-1 7.65, C-3 8.62, C-2 10.99 t/ha)
        w_c_bounds_kg_m2=(0.639, 1.234, 2.276),            # SOURCED (derived): Song et al. (2026, Tables 1 & 3 pp. 4, 8: needles + br <= 0.5 cm; Bonghwa / Natl Mean / Daegu)
        heat_of_combustion_bounds_kj_kg=(HEAT_CONTENT_LOW_KJ_KG, HEAT_CONTENT_CENTRAL_KJ_KG, HEAT_CONTENT_HIGH_KJ_KG),
        cbh_bounds_m=(5.7, 3.8, 2.7),                      # SOURCED: Won et al. (2006, Table 8 p. 315: C-1 overstory 5.7, C-3 overstory 3.8, C-3 midstory 2.7 m)
        cbd_bounds_kg_m3=(0.094, 0.209, 0.429),            # SOURCED (derived w_c/(TH-CBH)): Song et al. (2026, Tables 1 & 3: Mungyeong / Natl Mean / Daegu)
        fmc_foliar_pct_bounds=(FMC_FOLIAR_LOW_HAZARD_PCT, FMC_FOLIAR_CENTRAL_PCT, FMC_FOLIAR_HIGH_HAZARD_PCT),
        moisture_of_extinction=SCOTT_BURGAN_MX_TL8,        # SOURCED (US proxy): Scott & Burgan (2005, TL8 p. 64: 0.35)
        can_crown=True,
        spotting_multiplier=1.25,                          # UNSOURCED
        ros_stand_factor_bounds=(1.05, 1.15, 1.25),        # UNSOURCED
        provenance_notes={
            "w_s": "OPENED & CONFIRMED (Korean field data): Won et al. (2006, RMRS-P-41, Table 8 p. 315) Uiseong-gun C-1=7.65, C-3=8.62, C-2=10.99 t/ha.",
            "w_c": "OPENED & DERIVED (Korean field data): needles + branches <=0.5 cm from Song et al. (2026, Forests 17(5):549, Tables 1 & 3 pp. 4, 8) Bonghwa=0.639, National Mean=1.234, Daegu=2.276 kg/m^2 (including 0.5-1.0 cm yields 0.866-3.022 kg/m^2).",
            "H": "OPENED & CONFIRMED (non-Korean wildland fuel bounds): 18,000 (Scott & Reinhardt 2001 pp. 21, 29), 18,608 (Rothermel 1991 p. 8; Scott & Burgan 2005 p. 3), 19,500 kJ/kg (Butler 2014 Table 2 fn. B). Korean species-specific calorific value not opened.",
            "CBH": "OPENED & CONFIRMED (Korean field data): Won et al. (2006, Table 8 p. 315) Uiseong C-1 overstory 5.7 m, C-3 overstory 3.8 m, C-3 midstory 2.7 m (within Song et al. 2026 Table 1 range 1.5-10.6 m, mean 5.2 m).",
            "CBD": "OPENED & DERIVED (uniform-crown w_c/(TH-CBH) per Scott & Reinhardt 2001 p. 5): Song et al. (2026, Tables 1 & 3) Mungyeong=0.094, National Mean=0.209, Daegu=0.429 kg/m^3.",
            "FMC_foliar": "OPENED & CONFIRMED (North American conifer range): Scott & Reinhardt (2001, p. 13 & p. 29: 85-120%, nominal 100%). Korean foliar moisture not opened.",
            "M_x": "OPENED & CONFIRMED (US long-needle pine proxy): Scott & Burgan (2005, TL8 p. 64: 0.35). Korean M_x not opened.",
            "spotting_multiplier": "UNSOURCED.",
            "ros_stand_factor": "UNSOURCED.",
        },
    ),
    "PINUS_DENSIFLORA_MANAGED": KoreanFuelStandSpec(
        stand_id="PINUS_DENSIFLORA_MANAGED",
        korean_name="관리 소나무림 (송재학 등 2026 양양·영주)",
        english_label="Managed Korean Red Pine (Song et al. 2026 Yeongju & Yangyang)",
        w_s_bounds_kg_m2=(0.765, 0.765, 0.862),            # SOURCED (Uiseong proxy): Won et al. (2006, Table 8 p. 315: C-1 7.65, C-3 8.62 t/ha; Song 2026 did not measure surface load)
        w_c_bounds_kg_m2=(0.682, 0.934, 1.185),            # SOURCED (derived): Song et al. (2026, Tables 1 & 3 pp. 3, 4, 8: Yeongju 0.682, midpoint 0.934, Yangyang 1.185 kg/m^2)
        heat_of_combustion_bounds_kj_kg=(HEAT_CONTENT_LOW_KJ_KG, HEAT_CONTENT_CENTRAL_KJ_KG, HEAT_CONTENT_HIGH_KJ_KG),
        cbh_bounds_m=(8.8, 6.9, 5.0),                      # SOURCED: Song et al. (2026, Table 1 p. 4: Yangyang 8.8 m, midpoint 6.9 m, Yeongju 5.0 m)
        cbd_bounds_kg_m3=(0.139, 0.151, 0.162),            # SOURCED (derived): Song et al. (2026, Tables 1 & 3: Yeongju 0.139, midpoint 0.151, Yangyang 0.162 kg/m^3)
        fmc_foliar_pct_bounds=(FMC_FOLIAR_LOW_HAZARD_PCT, FMC_FOLIAR_CENTRAL_PCT, FMC_FOLIAR_HIGH_HAZARD_PCT),
        moisture_of_extinction=SCOTT_BURGAN_MX_TL8,        # SOURCED (US proxy): Scott & Burgan (2005, TL8 p. 64: 0.35)
        can_crown=True,
        spotting_multiplier=1.00,                          # UNSOURCED
        ros_stand_factor_bounds=(0.90, 1.00, 1.10),        # UNSOURCED
        provenance_notes={
            "w_s": "PROXY FROM OPENED SOURCE: Song et al. (2026) did not measure surface fuels; reuses Won et al. (2006, Table 8 p. 315) Uiseong C-1/C-3 surface loads (0.765-0.862 kg/m^2).",
            "w_c": "OPENED & DERIVED (Korean managed pine field data): Song et al. (2026, Section 2.1 p. 3, Tables 1 & 3 pp. 4, 8) actively managed Yeongju=0.682, Yangyang=1.185 kg/m^2 (<=0.5 cm).",
            "CBH": "OPENED & CONFIRMED (Korean managed pine field data): Song et al. (2026, Table 1 p. 4) Yangyang=8.8 m, Yeongju=5.0 m.",
            "CBD": "OPENED & DERIVED (Korean managed pine field data): Song et al. (2026, Tables 1 & 3) Yeongju=0.139, Yangyang=0.162 kg/m^3.",
            "H": "OPENED & CONFIRMED (non-Korean wildland fuel bounds): 18,000-19,500 kJ/kg.",
            "FMC_foliar": "OPENED & CONFIRMED (North American conifer range): Scott & Reinhardt (2001, p. 13: 85-120%).",
            "M_x": "OPENED & CONFIRMED (US long-needle pine proxy): Scott & Burgan (2005, TL8 p. 64: 0.35).",
            "spotting_multiplier": "UNSOURCED.",
            "ros_stand_factor": "UNSOURCED.",
        },
    ),
    "MIXED_STAND": KoreanFuelStandSpec(
        stand_id="MIXED_STAND",
        korean_name="침활혼효림",
        english_label="Mixed Pine-Oak Forest (Pinus-Quercus)",
        w_s_bounds_kg_m2=(0.734, 0.917, 1.100),            # CENTRAL SOURCED: Won et al. (2006, Table 8 p. 315: M = 9.17 t/ha); +/-20% low/high UNSOURCED
        w_c_bounds_kg_m2=(0.320, 0.617, 1.138),            # UNSOURCED: 50% scaling of Song et al. (2026) P. densiflora crown load
        heat_of_combustion_bounds_kj_kg=(HEAT_CONTENT_LOW_KJ_KG, HEAT_CONTENT_CENTRAL_KJ_KG, HEAT_CONTENT_HIGH_KJ_KG),
        cbh_bounds_m=(3.5, 2.95, 2.4),                     # SOURCED: Won et al. (2006, Table 8 p. 315: M overstory 3.5 m, midstory 2.4 m; central midpoint 2.95 m)
        cbd_bounds_kg_m3=(0.047, 0.105, 0.215),            # UNSOURCED: 50% scaling of Song et al. (2026) P. densiflora CBD
        fmc_foliar_pct_bounds=(FMC_FOLIAR_LOW_HAZARD_PCT, FMC_FOLIAR_CENTRAL_PCT, FMC_FOLIAR_HIGH_HAZARD_PCT),
        moisture_of_extinction=ROTHERMEL_MX_DEFAULT,       # SOURCED (US proxy): Rothermel (1972, p. 27: 0.30); Scott & Burgan (2005, TU2/TU3 p. 11: 0.30)
        can_crown=True,
        spotting_multiplier=1.00,                          # UNSOURCED
        ros_stand_factor_bounds=(0.90, 1.00, 1.10),        # UNSOURCED
        provenance_notes={
            "w_s": "CENTRAL OPENED & CONFIRMED (Korean field data): Won et al. (2006, Table 8 p. 315) Uiseong M = 9.17 t/ha (0.917 kg/m^2). Low/high +/-20% range (0.734, 1.100) is UNSOURCED (Won 2006 reports mean only).",
            "w_c": "UNSOURCED: 50% conifer-fraction scaling of Song et al. (2026) P. densiflora w_c (no opened Korean mixed-stand crown measurement).",
            "CBH": "OPENED & CONFIRMED (Korean field data): Won et al. (2006, Table 8 p. 315) Uiseong M overstory=3.5 m, midstory=2.4 m (midpoint 2.95 m).",
            "CBD": "UNSOURCED: 50% conifer-fraction scaling of Song et al. (2026) P. densiflora CBD.",
            "H": "OPENED & CONFIRMED (non-Korean wildland fuel bounds): 18,000-19,500 kJ/kg.",
            "FMC_foliar": "OPENED & CONFIRMED (North American conifer range): Scott & Reinhardt (2001, p. 13: 85-120%).",
            "M_x": "OPENED & CONFIRMED (US default): Rothermel (1972, p. 27: 0.30); Scott & Burgan (2005, p. 11: 0.30).",
            "spotting_multiplier": "UNSOURCED.",
            "ros_stand_factor": "UNSOURCED.",
        },
    ),
    "QUERCUS_BROADLEAF": KoreanFuelStandSpec(
        stand_id="QUERCUS_BROADLEAF",
        korean_name="참나무류 (활엽수림)",
        english_label="Korean Oak Broadleaf (Quercus spp.)",
        w_s_bounds_kg_m2=(0.538, 1.101, 1.491),            # CENTRAL SOURCED (Korea): Won et al. (2006, Table 8 p. 315: D=11.01 t/ha); LOW/HIGH SOURCED (US TL6/TL9): Scott & Burgan (2005, pp. 62, 65)
        w_c_bounds_kg_m2=(0.0, 0.0, 0.0),                  # UNSOURCED: spring leafless/non-crowning deciduous canopy assumption
        heat_of_combustion_bounds_kj_kg=(HEAT_CONTENT_LOW_KJ_KG, HEAT_CONTENT_CENTRAL_KJ_KG, HEAT_CONTENT_HIGH_KJ_KG),
        cbh_bounds_m=(3.9, 3.05, 2.2),                     # SOURCED: Won et al. (2006, Table 8 p. 315: D overstory 3.9 m, midstory 2.2 m; midpoint 3.05 m)
        cbd_bounds_kg_m3=(0.0, 0.0, 0.0),                  # UNSOURCED: non-crowning deciduous canopy assumption
        fmc_foliar_pct_bounds=(FMC_FOLIAR_LOW_HAZARD_PCT, FMC_FOLIAR_CENTRAL_PCT, FMC_FOLIAR_HIGH_HAZARD_PCT),
        moisture_of_extinction=SCOTT_BURGAN_MX_TL6,        # SOURCED (US proxy): Scott & Burgan (2005, TL6 broadleaf litter p. 62: 0.25)
        can_crown=False,                                   # UNSOURCED: modeling assumption (surface-fire dominated spring deciduous)
        spotting_multiplier=0.65,                          # UNSOURCED
        ros_stand_factor_bounds=(0.62, 0.72, 0.82),        # UNSOURCED
        provenance_notes={
            "w_s": "OPENED & CONFIRMED: Central 1.101 kg/m^2 from Won et al. (2006, p. 314 & Table 8 p. 315, Uiseong D=11.01 t/ha; note p. 305 abstract print typo '1.01 t/ha'). Low 0.538 kg/m^2 (TL6, 2.4 t/ac) and High 1.491 kg/m^2 (TL9, 6.65 t/ac) from US broadleaf models in Scott & Burgan (2005, pp. 62, 65).",
            "w_c": "UNSOURCED modeling assumption (w_c = 0.0; spring deciduous broadleaf treated as surface-fire only).",
            "CBH": "OPENED & CONFIRMED (Korean field data): Won et al. (2006, Table 8 p. 315) Uiseong D overstory=3.9 m, midstory=2.2 m (unused when can_crown=False).",
            "CBD": "UNSOURCED modeling assumption (CBD = 0.0).",
            "H": "OPENED & CONFIRMED (non-Korean wildland fuel bounds): 18,000-19,500 kJ/kg.",
            "M_x": "OPENED & CONFIRMED (US broadleaf litter proxy): Scott & Burgan (2005, TL6 p. 62: 0.25; note TL9 p. 65 is 0.35).",
            "spotting_multiplier": "UNSOURCED.",
            "ros_stand_factor": "UNSOURCED.",
        },
    ),
    "THINNED_CORRIDOR": KoreanFuelStandSpec(
        stand_id="THINNED_CORRIDOR",
        korean_name="산불예방숲가꾸기 (가정 연료완충대)",
        english_label="Hypothesized Fuel-Treated Roadside Buffer (Unverified Target)",
        w_s_bounds_kg_m2=(0.383, 0.431, 0.550),            # UNSOURCED: hypothesized -50% reduction of Won et al. (2006) Uiseong pine C-1/C-3/C-2 w_s
        w_c_bounds_kg_m2=(0.0, 0.0, 0.0),                  # UNSOURCED: hypothesized crown-fire elimination target (contrast PINUS_DENSIFLORA_MANAGED)
        heat_of_combustion_bounds_kj_kg=(HEAT_CONTENT_LOW_KJ_KG, HEAT_CONTENT_CENTRAL_KJ_KG, HEAT_CONTENT_HIGH_KJ_KG),
        cbh_bounds_m=(7.0, 6.0, 6.0),                      # UNSOURCED: hypothesized >=6.0 m pruning target (compare Song 2026 managed sites 5.0-8.8 m)
        cbd_bounds_kg_m3=(0.0, 0.0, 0.0),                  # UNSOURCED: hypothesized crown-isolation target
        fmc_foliar_pct_bounds=(FMC_FOLIAR_LOW_HAZARD_PCT, FMC_FOLIAR_CENTRAL_PCT, FMC_FOLIAR_HIGH_HAZARD_PCT),
        moisture_of_extinction=ROTHERMEL_MX_DEFAULT,       # SOURCED (US default): Rothermel (1972, p. 27: 0.30)
        can_crown=False,                                   # UNSOURCED: hypothesized crown-isolation target
        spotting_multiplier=0.50,                          # UNSOURCED
        ros_stand_factor_bounds=(0.45, 0.55, 0.65),        # UNSOURCED
        provenance_notes={
            "w_s": "UNSOURCED: hypothesized -50% surface fuel load reduction relative to Won et al. (2006) Uiseong C-1/C-3/C-2 (no opened Korean thinning surface-load paper obtained).",
            "w_c": "UNSOURCED: hypothesized zero active crown participation (compare opened PINUS_DENSIFLORA_MANAGED from Song et al. 2026 where managed pine stands still carry 0.682-1.185 kg/m^2).",
            "CBH": "UNSOURCED: hypothesized >=6.0 m pruning target.",
            "CBD": "UNSOURCED: hypothesized crown-isolation target.",
            "H": "OPENED & CONFIRMED (non-Korean wildland fuel bounds): 18,000-19,500 kJ/kg.",
            "M_x": "OPENED & CONFIRMED (US default): Rothermel (1972, p. 27: 0.30).",
            "spotting_multiplier": "UNSOURCED.",
            "ros_stand_factor": "UNSOURCED.",
        },
    ),
}

ORDERED_STAND_IDS: tuple[str, ...] = (
    "PINUS_DENSIFLORA",
    "PINUS_DENSIFLORA_MANAGED",
    "MIXED_STAND",
    "QUERCUS_BROADLEAF",
    "THINNED_CORRIDOR",
)


# ---------------------------------------------------------------------------
# 3. Core Physical Equations (Rothermel, Byram, Thomas, Van Wagner, Solid Flame)
# ---------------------------------------------------------------------------

def song2026_crown_fuel_tree_kg(dbh_cm: float, include_05_to_10_cm: bool = False) -> float:
    """Korean Pinus densiflora combustible crown biomass per tree (kg dry mass)
    from Song et al. (2026, Forests 17(5):549, Eq. 4 p. 5 & Table 3 p. 8).

    By default returns needles + fine branches (0.0-0.5 cm) matching Scott & Reinhardt
    (2001, p. 5) flaming-front crown fuel (<6 mm). Set `include_05_to_10_cm=True` for
    Song et al. (2026, Section 4.3 p. 11) <=1.0 cm combustible crown definition.
    """
    if dbh_cm <= 0.0:
        return 0.0
    ln_d = math.log(float(dbh_cm))
    w = (
        math.exp(SONG2026_NEEDLES_A * ln_d + SONG2026_NEEDLES_B) * SONG2026_NEEDLES_CF
        + math.exp(SONG2026_BR_0_05_A * ln_d + SONG2026_BR_0_05_B) * SONG2026_BR_0_05_CF
    )
    if include_05_to_10_cm:
        w += math.exp(SONG2026_BR_05_10_A * ln_d + SONG2026_BR_05_10_B) * SONG2026_BR_05_10_CF
    return float(w)


def rothermel_moisture_damping(fmc: float, m_x: float = ROTHERMEL_MX_DEFAULT) -> float:
    """Rothermel (1972, Eq. 29, p. 26) dead fine-fuel moisture damping coefficient eta_M in [0, 1]."""
    if m_x <= 0.0:
        raise ValueError(f"moisture_of_extinction must be > 0, got {m_x}")
    r_m = min(1.0, max(0.0, float(fmc) / float(m_x)))
    return max(
        0.0,
        1.0
        - ROTHERMEL_ETA_C1 * r_m
        + ROTHERMEL_ETA_C2 * (r_m ** 2)
        - ROTHERMEL_ETA_C3 * (r_m ** 3),
    )


def rothermel_heat_of_preignition_kj_kg(fmc: float) -> float:
    """Rothermel (1972, Eq. 12, p. 26) heat of preignition converted to kJ/kg
    via Scott & Reinhardt (2001, Appendix C, p. 47): `Q_ig = 581 + 2594 * FMC`."""
    return ROTHERMEL_QIG_A_KJ_KG + ROTHERMEL_QIG_B_KJ_KG * max(0.0, float(fmc))


def rothermel_moisture_spread_multiplier(
    fmc: float,
    *,
    m_x: float = ROTHERMEL_MX_DEFAULT,
    fmc_ref: float = REFERENCE_FMC,
) -> float:
    """Rothermel (1972, Eq. 52, p. 26) moisture-only ratio on surface spread rate:
    `[eta_M(fmc) / Q_ig(fmc)] / [eta_M(fmc_ref) / Q_ig(fmc_ref)]`."""
    num = rothermel_moisture_damping(fmc, m_x) / rothermel_heat_of_preignition_kj_kg(fmc)
    den = rothermel_moisture_damping(fmc_ref, m_x) / rothermel_heat_of_preignition_kj_kg(fmc_ref)
    if den <= 0.0:
        raise ValueError(f"Invalid reference FMC {fmc_ref} >= m_x {m_x}")
    return num / den


def van_wagner_crown_initiation_kw_m(cbh_m: float, fmc_foliar_pct: float) -> float:
    """Van Wagner (1977) critical surface fireline intensity for crown-fire initiation (kW/m),
    confirmed in Scott & Reinhardt (2001, Eq. 11, p. 13):
    `I_0 = (0.010 * CBH * (460 + 25.9 * FMC_foliar))^1.5`."""
    if cbh_m <= 0.0:
        return 0.0
    return float(
        (VW_INIT_SCALE * float(cbh_m) * (VW_INIT_A + VW_INIT_B * float(fmc_foliar_pct))) ** VW_INIT_EXP
    )


def van_wagner_active_crown_ros_ms(cbd_kg_m3: float) -> float:
    """Van Wagner (1977) critical forward spread rate for active crowning (m/s),
    confirmed in Scott & Reinhardt (2001, Eqs. 13-14, p. 14): `R'_active = 0.05 / CBD`."""
    if cbd_kg_m3 <= 0.0:
        return math.inf
    return float(VW_ACTIVE_MASS_FLOW_KG_M2_S / float(cbd_kg_m3))


def van_wagner_cfb(r_eff_ms: float, r_init_ms: float, r_active_ms: float) -> float:
    """Van Wagner (1993) exponential Crown Fraction Burned (CFB) transition, confirmed in
    Scott & Reinhardt (2001, Appendix A, Eqs. 23 & 26, p. 39)."""
    if r_eff_ms <= r_init_ms or not math.isfinite(r_init_ms):
        return 0.0
    if not math.isfinite(r_active_ms):
        return 0.0
    if r_active_ms <= r_init_ms + 1e-9:
        return 1.0
    a_c = -math.log(VW_CFB_TARGET_REMAIN) / (VW_CFB_SPAN_FRAC * (r_active_ms - r_init_ms))
    return float(min(1.0, max(0.0, 1.0 - math.exp(-a_c * max(0.0, r_eff_ms - r_init_ms)))))


def byram_flame_length_m(intensity_kw_m: float) -> float:
    """Byram (1959) surface flame length converted to SI from Andrews & Rothermel (1982,
    Eq. 3, p. 12) and Rothermel (1991, Eq. 2, p. 8): `L_f = 0.0775 * I_B^0.46` (m)."""
    if intensity_kw_m <= 0.0:
        return 0.0
    return float(BYRAM_FLAME_COEFF * (float(intensity_kw_m) ** BYRAM_FLAME_EXP))


def thomas_crown_flame_length_m(intensity_kw_m: float) -> float:
    """Thomas (1963) crown-fire flame length converted to SI from Rothermel (1991,
    pp. 8 & 11): `L_f = 0.0266 * I_B^(2/3)` (m)."""
    if intensity_kw_m <= 0.0:
        return 0.0
    return float(THOMAS_FLAME_COEFF * (float(intensity_kw_m) ** THOMAS_FLAME_EXP))


def effective_flame_emissivity(
    flame_depth_m: float,
    absorption_coeff_m1: float = FLAME_ABSORPTION_COEFF_M1,
) -> float:
    """Optically thin/thick flame emissivity `eps = 1 - exp(-k * L)` from
    Butler (2014, p. 300 & Fig. 3 caption p. 299; k in [0.2, 1.0] m^-1, inset uses 0.7)."""
    if flame_depth_m <= 0.0 or absorption_coeff_m1 <= 0.0:
        return 0.0
    return float(1.0 - math.exp(-float(absorption_coeff_m1) * float(flame_depth_m)))


def _planar_corner_view_factor(a: float, b: float, c: float) -> float:
    """Exact analytical diffuse configuration factor from a differential element to a
    parallel rectangle `a x b` with one corner on the element normal at separation `c`."""
    if a <= 0.0 or b <= 0.0 or c <= 0.0:
        return 0.0
    x = a / c
    y = b / c
    sx = math.sqrt(1.0 + x * x)
    sy = math.sqrt(1.0 + y * y)
    return (x / sx * math.atan(y / sx) + y / sy * math.atan(x / sy)) / (2.0 * math.pi)


def planar_view_factor(
    d_m: float,
    flame_height_m: float,
    front_width_m: float,
    receiver_height_m: float = DEFAULT_RECEIVER_HEIGHT_M,
) -> float:
    """Exact closed-form vertical planar flame-sheet view factor for a receiver on the
    centerline at horizontal distance `d_m` and elevation `receiver_height_m`."""
    if d_m <= 0.0 or flame_height_m <= 0.0 or front_width_m <= 0.0:
        return 0.0
    half_w = 0.5 * float(front_width_m)
    up = max(float(flame_height_m) - float(receiver_height_m), 0.0)
    down = min(max(float(receiver_height_m), 0.0), float(flame_height_m))
    return 2.0 * (
        _planar_corner_view_factor(half_w, up, d_m)
        + _planar_corner_view_factor(half_w, down, d_m)
    )


def flame_emissive_power_kw_m2(
    flame_temp_k: float = DEFAULT_FLAME_TEMP_K,
    emissivity: float = DEFAULT_EMISSIVITY,
) -> float:
    """Stefan-Boltzmann planar flame emissive power `E = eps * sigma * T_f^4` (kW/m^2),
    confirmed in Cohen & Butler (1998, Eq. 1, p. 83)."""
    return float(emissivity) * SIGMA_KW * (float(flame_temp_k) ** 4)


def resolve_front_width_m(
    flame_length_m: float,
    front_width_m: float | None,
    front_width_mode: str,
) -> float:
    """Resolve flame-front width `W` (m) for the solid-flame view factor."""
    if front_width_m is not None:
        return float(front_width_m)
    if front_width_mode == "fixed_20m":
        return FRONT_WIDTH_FIXED_20M
    if front_width_mode == "butler_cohen_4x":
        return max(FRONT_WIDTH_PROP_RATIO * float(flame_length_m), FRONT_WIDTH_PROP_MIN_M)
    if front_width_mode == "long_line_375m":
        return FRONT_WIDTH_LONG_LINE_M
    raise ValueError(f"Unknown front_width_mode {front_width_mode!r}")


def radiant_heat_flux_kw_m2(
    d_m: float,
    flame_length_m: float,
    *,
    front_width_m: float | None = None,
    front_width_mode: str = "fixed_20m",
    flame_temp_k: float = DEFAULT_FLAME_TEMP_K,
    emissivity: float = DEFAULT_EMISSIVITY,
    receiver_height_m: float = DEFAULT_RECEIVER_HEIGHT_M,
) -> float:
    """Solid-flame incident radiant heat flux `q(d) = eps * sigma * T_f^4 * F(d)` (kW/m^2)
    with `tau = 1.0` per Cohen & Butler (1998, Eq. 1, p. 83) and Butler (2014, p. 299)."""
    if flame_length_m <= 0.0 or d_m <= 0.0:
        return 0.0
    w_f = resolve_front_width_m(flame_length_m, front_width_m, front_width_mode)
    vf = min(1.0, planar_view_factor(d_m, flame_length_m, w_f, receiver_height_m))
    return flame_emissive_power_kw_m2(flame_temp_k, emissivity) * vf


def safe_separation_distance_m(
    q_crit_kw_m2: float,
    flame_length_m: float,
    *,
    front_width_m: float | None = None,
    front_width_mode: str = "fixed_20m",
    flame_temp_k: float = DEFAULT_FLAME_TEMP_K,
    emissivity: float = DEFAULT_EMISSIVITY,
    receiver_height_m: float = DEFAULT_RECEIVER_HEIGHT_M,
    tol_m: float = 0.005,
    d_max_m: float = 5000.0,
) -> float:
    """Exact bisection for minimum horizontal separation `D_safe` (m) where `q(D_safe) <= q_crit`."""
    if flame_length_m <= 0.0 or q_crit_kw_m2 <= 0.0:
        return 0.0
    kw = dict(
        front_width_m=front_width_m,
        front_width_mode=front_width_mode,
        flame_temp_k=flame_temp_k,
        emissivity=emissivity,
        receiver_height_m=receiver_height_m,
    )
    lo = 0.05
    if radiant_heat_flux_kw_m2(lo, flame_length_m, **kw) <= q_crit_kw_m2:
        return 0.0
    hi = max(8.0 * float(flame_length_m), 20.0)
    while radiant_heat_flux_kw_m2(hi, flame_length_m, **kw) > q_crit_kw_m2:
        hi *= 2.0
        if hi >= d_max_m:
            return float(d_max_m)
    while hi - lo > tol_m:
        mid = 0.5 * (lo + hi)
        if radiant_heat_flux_kw_m2(mid, flame_length_m, **kw) > q_crit_kw_m2:
            lo = mid
        else:
            hi = mid
    return float(hi)


def road_clearance_half_width_m(road_class: str | None) -> float:
    """Right-of-way clearance half-width `W_road` (m) from OSM road class (UNSOURCED)."""
    if not road_class:
        return 5.0
    return float(OSM_ROAD_HALF_WIDTH_M.get(str(road_class).lower().strip(), 5.0))


# ---------------------------------------------------------------------------
# 4. Stand-Type Fire-Behavior & Sensitivity Evaluator
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class StandRadiationResult:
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
    flame_length_used_m: float
    flame_model_used: str
    flame_temp_k: float
    emissivity: float
    front_width_mode: str
    q_10m_kw_m2: float
    q_30m_kw_m2: float
    q_100m_kw_m2: float
    d_safe_crew_7kw_m: float
    d_safe_van_12kw_m: float


def evaluate_stand_fire_and_radiation(
    stand_id: str,
    fmc: float,
    r_input_ms: float,
    *,
    bound: str = "central",
    apply_rothermel_moisture_scaling: bool = True,
    apply_unsourced_stand_ros_factor: bool = False,
    flame_temp_k: float = DEFAULT_FLAME_TEMP_K,
    emissivity: float = DEFAULT_EMISSIVITY,
    front_width_mode: str = "fixed_20m",
    front_width_m: float | None = None,
    use_thomas_when_crowning: bool = False,
    receiver_height_m: float = DEFAULT_RECEIVER_HEIGHT_M,
) -> StandRadiationResult:
    """Evaluate fireline intensity, crown transition, flame length, radiant flux at
    10/30/100 m, and safe separation distance for a Korean forest stand.

    By default `apply_unsourced_stand_ros_factor=False` so sensitivity tables reflect
    only the physical fuel-load, moisture, CBH/CBD, flame-temperature, and front-width
    ranges without injecting unverified stand ROS multipliers.
    """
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
    lf_thomas = thomas_crown_flame_length_m(i_byram) if crown_initiated else lf_byram

    if use_thomas_when_crowning and crown_initiated:
        lf_used = lf_thomas
        model_used = "thomas_1963_crown"
    else:
        lf_used = lf_byram
        model_used = "byram_1959"

    rad_kw = dict(
        front_width_m=front_width_m,
        front_width_mode=front_width_mode,
        flame_temp_k=flame_temp_k,
        emissivity=emissivity,
        receiver_height_m=receiver_height_m,
    )
    q10 = radiant_heat_flux_kw_m2(10.0, lf_used, **rad_kw)
    q30 = radiant_heat_flux_kw_m2(30.0, lf_used, **rad_kw)
    q100 = radiant_heat_flux_kw_m2(100.0, lf_used, **rad_kw)
    d_crew = safe_separation_distance_m(Q_CREW_CRIT_KW_M2, lf_used, **rad_kw)
    d_van = safe_separation_distance_m(Q_VAN_CRIT_KW_M2, lf_used, **rad_kw)

    return StandRadiationResult(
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
        flame_length_used_m=lf_used,
        flame_model_used=model_used,
        flame_temp_k=float(flame_temp_k),
        emissivity=float(emissivity),
        front_width_mode=front_width_mode,
        q_10m_kw_m2=q10,
        q_30m_kw_m2=q30,
        q_100m_kw_m2=q100,
        d_safe_crew_7kw_m=d_crew,
        d_safe_van_12kw_m=d_van,
    )


def verify_butler_cohen_benchmark(
    flame_lengths_m: tuple[float, ...] = (2.0, 5.0, 10.0, 20.0),
) -> dict:
    """Verify the solid-flame radiative solver against Butler (2014, p. 299, Table 1 p. 301)
    and Cohen & Butler (1998, Eq. 1 p. 83, Table 1 p. 84) at T_f = 1200 K, eps = 1.0,
    q_crit = 7.0 kW/m^2 across W = 20 m, W = 3.5 * L_f, and W = 375 m."""
    rows = []
    max_rel_err_4x = 0.0
    for lf in flame_lengths_m:
        d7_20m = safe_separation_distance_m(Q_CREW_CRIT_KW_M2, lf, front_width_mode="fixed_20m")
        d7_prop = safe_separation_distance_m(Q_CREW_CRIT_KW_M2, lf, front_width_mode="butler_cohen_4x")
        d7_long = safe_separation_distance_m(Q_CREW_CRIT_KW_M2, lf, front_width_mode="long_line_375m")
        ref_4l = 4.0 * lf
        rel_err = abs(d7_prop - ref_4l) / ref_4l
        max_rel_err_4x = max(max_rel_err_4x, rel_err)
        rows.append({
            "flame_length_m": float(lf),
            "ref_4L_m": round(ref_4l, 2),
            "fixed20m_d7_m": round(d7_20m, 2),
            "fixed20m_d7_over_L": round(d7_20m / lf, 3),
            "prop_3p5L_d7_m": round(d7_prop, 2),
            "prop_3p5L_d7_over_L": round(d7_prop / lf, 3),
            "prop_rel_err_vs_4L": round(rel_err, 4),
            "long375m_d7_m": round(d7_long, 2),
            "long375m_d7_over_L": round(d7_long / lf, 3),
        })
    return {
        "emissive_power_1200K_kw_m2": round(flame_emissive_power_kw_m2(DEFAULT_FLAME_TEMP_K, DEFAULT_EMISSIVITY), 2),
        "q_crew_crit_kw_m2": Q_CREW_CRIT_KW_M2,
        "max_rel_err_prop_vs_4L": round(max_rel_err_4x, 4),
        "passed_5pct_prop_rule": bool(max_rel_err_4x <= 0.05),
        "rows": rows,
    }
