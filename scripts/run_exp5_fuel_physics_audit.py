#!/usr/bin/env python3
"""Generate EXPERIMENT_V_FUEL_PHYSICS_AUDIT.md (Narrowed Scope Parts 4a, 4b, 4c, 4d).

Does NOT touch `results/` or `data_cache/` and does NOT run corridor-thinning ROI,
certificate generation, or manuscript edits.

Usage:
    python3 scripts/run_exp5_fuel_physics_audit.py
"""
from __future__ import annotations

import ast
import math
import statistics
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src import korean_fuel_physics as kfp  # noqa: E402


def _extract_line_numbers() -> dict[str, int]:
    """Programmatically extract exact line numbers of every constant and stand field
    in `src/korean_fuel_physics.py` so the Part 4a table can never drift."""
    path = ROOT / "src" / "korean_fuel_physics.py"
    src = path.read_text(encoding="utf-8")
    tree = ast.parse(src)
    lines = src.splitlines()
    lmap: dict[str, int] = {}

    for node in tree.body:
        if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
            lmap[node.targets[0].id] = node.lineno
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            lmap[node.target.id] = node.lineno

    # Extract per-stand field lines inside KOREAN_FUEL_STANDS
    current_stand: str | None = None
    for idx, line in enumerate(lines, start=1):
        s = line.strip()
        if s.startswith('stand_id="'):
            current_stand = s.split('"', 2)[1]
            lmap[f"{current_stand}.stand_id"] = idx
        elif current_stand is not None:
            for fld in (
                "w_s_bounds_kg_m2",
                "w_c_bounds_kg_m2",
                "heat_of_combustion_bounds_kj_kg",
                "cbh_bounds_m",
                "cbd_bounds_kg_m3",
                "fmc_foliar_pct_bounds",
                "moisture_of_extinction",
                "can_crown",
                "spotting_multiplier",
                "ros_stand_factor_bounds",
            ):
                if s.startswith(f"{fld}="):
                    lmap[f"{current_stand}.{fld}"] = idx
        if current_stand is not None and s == "),":
            current_stand = None

    # Also capture road_clearance_half_width_m fallback & safe_separation defaults
    for node in tree.body:
        if isinstance(node, ast.FunctionDef):
            lmap[f"fn.{node.name}"] = node.lineno
    for idx, line in enumerate(lines, start=1):
        if "tol_m: float = 0.005" in line:
            lmap["safe_sep.tol_m"] = idx
        if "d_max_m: float = 5000.0" in line:
            lmap["safe_sep.d_max_m"] = idx
        if "return 5.0" in line and "road_clearance" not in line:
            lmap["road_clearance.default_fallback"] = idx

    return lmap


def build_part_4a_rows(lmap: dict[str, int]) -> list[tuple[str, str, str, str, str, str]]:
    """Return rows: (constant, value, unit, line, full_reference, opened_status)."""
    rows: list[tuple[str, str, str, str, str, str]] = [
        # --- Radiative constants ---
        (
            "`SIGMA_KW`",
            f"`{kfp.SIGMA_KW:.9e}`",
            "`kW m^-2 K^-4`",
            f"L{lmap['SIGMA_KW']}",
            "CODATA 2018 / 2019 SI redefinition (exact Stefan-Boltzmann constant from exact $k_B, h, c$)",
            "YES (exact SI definition)",
        ),
        (
            "`DEFAULT_FLAME_TEMP_K`",
            f"`{kfp.DEFAULT_FLAME_TEMP_K:.1f}`",
            "`K`",
            f"L{lmap['DEFAULT_FLAME_TEMP_K']}",
            "Cohen, J. D. & Butler, B. W. (1998), *Proc. 13th Fire & Forest Meteorol. Conf.*, p. 83; Butler, B. W. (2014), *Int. J. Wildland Fire* 23(3):295–308, p. 299 & Table 1 (p. 301)",
            "YES (opened)",
        ),
        (
            "`FLAME_TEMP_LOW_K`",
            f"`{kfp.FLAME_TEMP_LOW_K:.1f}`",
            "`K`",
            f"L{lmap['FLAME_TEMP_LOW_K']}",
            "Butler, B. et al. (2016), *Int. J. Wildland Fire* 25(1):76–89, Table 5 (p. 85): RxCADRE 2012 plot L2G mean peak kinetic air temperature `805 °C = 1078.15 K`",
            "YES (opened)",
        ),
        (
            "`FLAME_TEMP_HIGH_K`",
            f"`{kfp.FLAME_TEMP_HIGH_K:.1f}`",
            "`K`",
            f"L{lmap['FLAME_TEMP_HIGH_K']}",
            "Butler, B. W. (2010), *Proc. VI Int. Conf. on Forest Fire Research*, p. 5 (ICFME lower-canopy crown peak air temperature `~1400 K`, citing Butler et al. 2004)",
            "YES (opened)",
        ),
        (
            "`DEFAULT_EMISSIVITY`",
            f"`{kfp.DEFAULT_EMISSIVITY:.1f}`",
            "dimensionless",
            f"L{lmap['DEFAULT_EMISSIVITY']}",
            "Cohen, J. D. & Butler, B. W. (1998), p. 83; Butler, B. W. (2014), *IJWF* 23(3), pp. 299–300 & Table 1 (p. 301) (optically thick flame > 3 m)",
            "YES (opened)",
        ),
        (
            "`FLAME_ABSORPTION_COEFF_M1`",
            f"`{kfp.FLAME_ABSORPTION_COEFF_M1:.1f}`",
            "`m^-1`",
            f"L{lmap['FLAME_ABSORPTION_COEFF_M1']}",
            "Butler, B. W. (2014), *IJWF* 23(3):295–308, Fig. 3 caption (p. 299: `k = 0.7`) and p. 300 (typical biomass flame range `0.2–1.0 m^-1`)",
            "YES (opened)",
        ),
        (
            "`DEFAULT_RECEIVER_HEIGHT_M`",
            f"`{kfp.DEFAULT_RECEIVER_HEIGHT_M:.1f}`",
            "`m`",
            f"L{lmap['DEFAULT_RECEIVER_HEIGHT_M']}",
            "Engineering standing-height assumption (Frankman et al. 2013 p. H used `1.0 m`; Butler et al. 2016 p. 76 used `0.5 m`)",
            "**UNSOURCED**",
        ),
        # --- Thresholds ---
        (
            "`Q_CREW_CRIT_KW_M2`",
            f"`{kfp.Q_CREW_CRIT_KW_M2:.1f}`",
            "`kW m^-2`",
            f"L{lmap['Q_CREW_CRIT_KW_M2']}",
            "Cohen, J. D. & Butler, B. W. (1998), Table 1 (p. 84: max exposure for clothed firefighter ~90 s); Butler, B. W. (2014), *IJWF* 23(3), pp. 298–299 & Table 1 (p. 301)",
            "YES (opened)",
        ),
        (
            "`Q_VAN_CRIT_KW_M2`",
            f"`{kfp.Q_VAN_CRIT_KW_M2:.1f}`",
            "`kW m^-2`",
            f"L{lmap['Q_VAN_CRIT_KW_M2']}",
            "None — unverified sheltered vehicle-cab brief-transit threshold retained strictly for audit transparency (note: Green & Schimke 1971 `12.6 kW/m^2` in Butler 2014 Table 1 was a bare/clothed human threshold, not a vehicle cab limit)",
            "**UNSOURCED**",
        ),
        (
            "`I_DIRECT_ATTACK_USFS_KW_M`",
            f"`{kfp.I_DIRECT_ATTACK_USFS_KW_M:.1f}`",
            "`kW m^-1`",
            f"L{lmap['I_DIRECT_ATTACK_USFS_KW_M']}",
            "Andrews, P. L. & Rothermel, R. C. (1982), USDA FS GTR INT-131, Table 1 (p. 3); Rothermel, R. C. (1991), USDA FS RP INT-438, p. 11: `1,000 Btu ft^-1 s^-1 = 3,461.5 kW/m` (control efforts at head ineffective)",
            "YES (opened)",
        ),
        (
            "`I_DIRECT_ATTACK_LEGACY_KW_M`",
            f"`{kfp.I_DIRECT_ATTACK_LEGACY_KW_M:.1f}`",
            "`kW m^-1`",
            f"L{lmap['I_DIRECT_ATTACK_LEGACY_KW_M']}",
            "Canadian FBP / Hirsch & Martell (1996, *IJWF* 6:199–220) threshold cited in prior draft — original PDF NOT opened",
            "**UNSOURCED** (not opened)",
        ),
        # --- Front widths ---
        (
            "`FRONT_WIDTH_FIXED_20M`",
            f"`{kfp.FRONT_WIDTH_FIXED_20M:.1f}`",
            "`m`",
            f"L{lmap['FRONT_WIDTH_FIXED_20M']}",
            "Butler, B. W. (2014), *IJWF* 23(3):295–308, p. 299 & Fig. 3 caption (Butler & Cohen 1998a and Zárate et al. 2008 fixed `20 m` fire front width)",
            "YES (opened)",
        ),
        (
            "`FRONT_WIDTH_PROP_RATIO`",
            f"`{kfp.FRONT_WIDTH_PROP_RATIO:.1f}`",
            "`W / L_f`",
            f"L{lmap['FRONT_WIDTH_PROP_RATIO']}",
            "Numerical calibration chosen so McGuire planar view factor reproduces Butler & Cohen's `4 * H` rule across `L_f in [2, 20] m` (not a published constant)",
            "**UNSOURCED**",
        ),
        (
            "`FRONT_WIDTH_PROP_MIN_M`",
            f"`{kfp.FRONT_WIDTH_PROP_MIN_M:.1f}`",
            "`m`",
            f"L{lmap['FRONT_WIDTH_PROP_MIN_M']}",
            "Numerical lower floor for proportional width mode",
            "**UNSOURCED**",
        ),
        (
            "`FRONT_WIDTH_LONG_LINE_M`",
            f"`{kfp.FRONT_WIDTH_LONG_LINE_M:.1f}`",
            "`m`",
            f"L{lmap['FRONT_WIDTH_LONG_LINE_M']}",
            "VIIRS 375 m raster cell width used to probe the wide-front `W / L_f > 50` regime discussed in Butler (2014, p. 299 & Table 1, summarizing Rossi et al. 2011)",
            "**UNSOURCED** (grid choice)",
        ),
        # --- Rothermel 1972 ---
        (
            "`ROTHERMEL_ETA_C1`",
            f"`{kfp.ROTHERMEL_ETA_C1}`",
            "dimensionless",
            f"L{lmap['ROTHERMEL_ETA_C1']}",
            "Rothermel, R. C. (1972), USDA FS RP INT-115, Eq. (29), p. 26 (PDF p. 33)",
            "YES (opened)",
        ),
        (
            "`ROTHERMEL_ETA_C2`",
            f"`{kfp.ROTHERMEL_ETA_C2}`",
            "dimensionless",
            f"L{lmap['ROTHERMEL_ETA_C2']}",
            "Rothermel, R. C. (1972), USDA FS RP INT-115, Eq. (29), p. 26 (PDF p. 33)",
            "YES (opened)",
        ),
        (
            "`ROTHERMEL_ETA_C3`",
            f"`{kfp.ROTHERMEL_ETA_C3}`",
            "dimensionless",
            f"L{lmap['ROTHERMEL_ETA_C3']}",
            "Rothermel, R. C. (1972), USDA FS RP INT-115, Eq. (29), p. 26 (PDF p. 33)",
            "YES (opened)",
        ),
        (
            "`ROTHERMEL_QIG_A_KJ_KG`",
            f"`{kfp.ROTHERMEL_QIG_A_KJ_KG:.1f}`",
            "`kJ kg^-1`",
            f"L{lmap['ROTHERMEL_QIG_A_KJ_KG']}",
            "Rothermel, R. C. (1972), INT-115, Eq. (12), p. 26 (`250 Btu/lb`) × `2.324 kJ/kg per Btu/lb` (Scott & Reinhardt 2001, RMRS-RP-29, App. C p. 47) = `581.0 kJ/kg`",
            "YES (opened)",
        ),
        (
            "`ROTHERMEL_QIG_B_KJ_KG`",
            f"`{kfp.ROTHERMEL_QIG_B_KJ_KG:.1f}`",
            "`kJ kg^-1`",
            f"L{lmap['ROTHERMEL_QIG_B_KJ_KG']}",
            "Rothermel, R. C. (1972), INT-115, Eq. (12), p. 26 (`1,116 Btu/lb`) × `2.324 kJ/kg per Btu/lb` (Scott & Reinhardt 2001, App. C p. 47) = `2,593.6` (rounded `2,594.0 kJ/kg`)",
            "YES (opened)",
        ),
        (
            "`ROTHERMEL_MX_DEFAULT`",
            f"`{kfp.ROTHERMEL_MX_DEFAULT:.2f}`",
            "fraction",
            f"L{lmap['ROTHERMEL_MX_DEFAULT']}",
            "Rothermel, R. C. (1972), INT-115, p. 27 (PDF p. 34: `0.30`, fiber saturation point of dead fuels); Scott & Burgan (2005), RMRS-GTR-153, p. 11 (`TU2/TU3 = 30%`)",
            "YES (opened; US value)",
        ),
        (
            "`SCOTT_BURGAN_MX_TL6`",
            f"`{kfp.SCOTT_BURGAN_MX_TL6:.2f}`",
            "fraction",
            f"L{lmap['SCOTT_BURGAN_MX_TL6']}",
            "Scott, J. H. & Burgan, R. E. (2005), USDA FS RMRS-GTR-153, p. 62 (Model `TL6` Moderate Load Broadleaf Litter: `25%`)",
            "YES (opened; US proxy)",
        ),
        (
            "`SCOTT_BURGAN_MX_TL8`",
            f"`{kfp.SCOTT_BURGAN_MX_TL8:.2f}`",
            "fraction",
            f"L{lmap['SCOTT_BURGAN_MX_TL8']}",
            "Scott, J. H. & Burgan, R. E. (2005), USDA FS RMRS-GTR-153, p. 64 (Model `TL8` Long-Needle Litter: `35%`)",
            "YES (opened; US proxy)",
        ),
        # --- Heat content ---
        (
            "`HEAT_CONTENT_LOW_KJ_KG`",
            f"`{kfp.HEAT_CONTENT_LOW_KJ_KG:.1f}`",
            "`kJ kg^-1`",
            f"L{lmap['HEAT_CONTENT_LOW_KJ_KG']}",
            "Scott, J. H. & Reinhardt, E. D. (2001), USDA FS RMRS-RP-29, p. 21, Table 5 (p. 28), & p. 29 (`18,000 kJ/kg` nominal canopy heat yield)",
            "YES (opened; non-Korean)",
        ),
        (
            "`HEAT_CONTENT_CENTRAL_KJ_KG`",
            f"`{kfp.HEAT_CONTENT_CENTRAL_KJ_KG:.1f}`",
            "`kJ kg^-1`",
            f"L{lmap['HEAT_CONTENT_CENTRAL_KJ_KG']}",
            "Rothermel, R. C. (1991), INT-438, p. 8 (dry conifer needles) & Scott & Burgan (2005), RMRS-GTR-153, p. 3 (all timber/litter models): `8,000 Btu/lb × 2.326 = 18,608 kJ/kg`",
            "YES (opened; non-Korean)",
        ),
        (
            "`HEAT_CONTENT_HIGH_KJ_KG`",
            f"`{kfp.HEAT_CONTENT_HIGH_KJ_KG:.1f}`",
            "`kJ kg^-1`",
            f"L{lmap['HEAT_CONTENT_HIGH_KJ_KG']}",
            "Butler, B. W. (2014), *IJWF* 23(3):295–308, Table 2 footnote B (p. 302: `19.5 MJ/kg` = `19,500 kJ/kg`)",
            "YES (opened; non-Korean)",
        ),
        # --- Byram & Thomas ---
        (
            "`BYRAM_FLAME_COEFF`",
            f"`{kfp.BYRAM_FLAME_COEFF}`",
            "`m (kW/m)^-0.46`",
            f"L{lmap['BYRAM_FLAME_COEFF']}",
            "SI conversion of `L = 0.45 I^0.46` (ft, `Btu/ft/s`) confirmed in Andrews & Rothermel (1982, INT-131, App. A Eq. 3 p. 12) & Rothermel (1991, INT-438, Eq. 2 p. 8); exact `0.45*0.3048*(3.4615)^-0.46 = 0.07748` (Byram 1959 book not opened directly)",
            "YES (opened via USFS manuals)",
        ),
        (
            "`BYRAM_FLAME_EXP`",
            f"`{kfp.BYRAM_FLAME_EXP}`",
            "dimensionless",
            f"L{lmap['BYRAM_FLAME_EXP']}",
            "Andrews & Rothermel (1982, INT-131, Eq. 3 p. 12); Rothermel (1991, INT-438, Eq. 2 p. 8)",
            "YES (opened via USFS manuals)",
        ),
        (
            "`THOMAS_FLAME_COEFF`",
            f"`{kfp.THOMAS_FLAME_COEFF}`",
            "`m (kW/m)^-(2/3)`",
            f"L{lmap['THOMAS_FLAME_COEFF']}",
            "SI conversion of Thomas (1963) `L = 0.2 I^(2/3)` (ft, `Btu/ft/s`) confirmed in Rothermel (1991, INT-438, pp. 8 & 11: `1,000 Btu/ft/s -> 20 ft`); exact `0.2*0.3048*(3.4615)^(-2/3) = 0.02664` (Thomas 1963 original not opened)",
            "YES (opened via Rothermel 1991)",
        ),
        (
            "`THOMAS_FLAME_EXP`",
            "`2/3 (0.6667)`",
            "dimensionless",
            f"L{lmap['THOMAS_FLAME_EXP']}",
            "Rothermel, R. C. (1991), INT-438, pp. 8 & 11 (quoting Thomas 1963 2/3 power law)",
            "YES (opened via Rothermel 1991)",
        ),
        # --- Van Wagner via Scott & Reinhardt 2001 ---
        (
            "`VW_INIT_SCALE`",
            f"`{kfp.VW_INIT_SCALE}`",
            "`1/100`",
            f"L{lmap['VW_INIT_SCALE']}",
            "Scott, J. H. & Reinhardt, E. D. (2001), RMRS-RP-29, Eq. (11), p. 13 (quoting Van Wagner 1977; original 1977 PDF not opened)",
            "YES (opened via SR 2001)",
        ),
        (
            "`VW_INIT_A`",
            f"`{kfp.VW_INIT_A:.1f}`",
            "`kJ kg^-1`",
            f"L{lmap['VW_INIT_A']}",
            "Scott, J. H. & Reinhardt, E. D. (2001), RMRS-RP-29, Eq. (11), p. 13 (quoting Van Wagner 1977)",
            "YES (opened via SR 2001)",
        ),
        (
            "`VW_INIT_B`",
            f"`{kfp.VW_INIT_B:.1f}`",
            "`kJ kg^-1 %^-1`",
            f"L{lmap['VW_INIT_B']}",
            "Scott, J. H. & Reinhardt, E. D. (2001), RMRS-RP-29, Eq. (11), p. 13 (quoting Van Wagner 1977)",
            "YES (opened via SR 2001)",
        ),
        (
            "`VW_INIT_EXP`",
            f"`{kfp.VW_INIT_EXP:.1f}`",
            "dimensionless",
            f"L{lmap['VW_INIT_EXP']}",
            "Scott, J. H. & Reinhardt, E. D. (2001), RMRS-RP-29, Eq. (11), p. 13 (quoting Van Wagner 1977)",
            "YES (opened via SR 2001)",
        ),
        (
            "`VW_ACTIVE_MASS_FLOW_KG_M2_S`",
            f"`{kfp.VW_ACTIVE_MASS_FLOW_KG_M2_S}`",
            "`kg m^-2 s^-1`",
            f"L{lmap['VW_ACTIVE_MASS_FLOW_KG_M2_S']}",
            "Scott, J. H. & Reinhardt, E. D. (2001), RMRS-RP-29, Eqs. (13)–(14), p. 14 (`S = 0.05 kg m^-2 s^-1`, i.e. `R'_active = 3.0 / CBD` m/min, quoting Van Wagner 1977)",
            "YES (opened via SR 2001)",
        ),
        (
            "`VW_CFB_TARGET_REMAIN`",
            f"`{kfp.VW_CFB_TARGET_REMAIN}`",
            "dimensionless",
            f"L{lmap['VW_CFB_TARGET_REMAIN']}",
            "Scott, J. H. & Reinhardt, E. D. (2001), RMRS-RP-29, Appendix A Eq. (26), p. 39 (`ln(0.1)` for `CFB = 0.9`, quoting Van Wagner 1993)",
            "YES (opened via SR 2001)",
        ),
        (
            "`VW_CFB_SPAN_FRAC`",
            f"`{kfp.VW_CFB_SPAN_FRAC}`",
            "dimensionless",
            f"L{lmap['VW_CFB_SPAN_FRAC']}",
            "Scott, J. H. & Reinhardt, E. D. (2001), RMRS-RP-29, Appendix A Eq. (26), p. 39 (`0.9 * (R'_active - R'_initiation)`, quoting Van Wagner 1993)",
            "YES (opened via SR 2001)",
        ),
        (
            "`FMC_FOLIAR_LOW_HAZARD_PCT` / `CENTRAL` / `HIGH_HAZARD`",
            "`120.0` / `100.0` / `85.0`",
            "`%` dry mass",
            f"L{lmap['FMC_FOLIAR_LOW_HAZARD_PCT']}–L{lmap['FMC_FOLIAR_HIGH_HAZARD_PCT']}",
            "Scott, J. H. & Reinhardt, E. D. (2001), RMRS-RP-29, pp. 7, 13, Table 5 (p. 28), p. 29 (North American conifer range `85–120%`, nominal `100%`; Korean foliar moisture not opened)",
            "YES (opened; non-Korean)",
        ),
        # --- Song et al. 2026 allometric ---
        (
            "`SONG2026_NEEDLES_{A,B,CF}`",
            "`1.893`, `-3.835`, `1.028`",
            "allometric (`kg`)",
            f"L{lmap['SONG2026_NEEDLES_A']}–L{lmap['SONG2026_NEEDLES_CF']}",
            "Song, J.-h. et al. (2026), *Forests* 17(5):549, Eq. (4) p. 5 & Table 3 p. 8 (Korean *Pinus densiflora* needles, `n = 67`, `R^2_adj = 0.917`)",
            "YES (opened; Korean data)",
        ),
        (
            "`SONG2026_BR_0_05_{A,B,CF}`",
            "`1.828`, `-4.086`, `1.054`",
            "allometric (`kg`)",
            f"L{lmap['SONG2026_BR_0_05_A']}–L{lmap['SONG2026_BR_0_05_CF']}",
            "Song, J.-h. et al. (2026), *Forests* 17(5):549, Table 3 p. 8 (Korean *P. densiflora* branches `0.0–0.5 cm`, `n = 67`, `R^2_adj = 0.845`)",
            "YES (opened; Korean data)",
        ),
        (
            "`SONG2026_BR_05_10_{A,B,CF}`",
            "`1.748`, `-4.043`, `1.056`",
            "allometric (`kg`)",
            f"L{lmap['SONG2026_BR_05_10_A']}–L{lmap['SONG2026_BR_05_10_CF']}",
            "Song, J.-h. et al. (2026), *Forests* 17(5):549, Table 3 p. 8 (Korean *P. densiflora* branches `0.5–1.0 cm`, `n = 67`, `R^2_adj = 0.827`)",
            "YES (opened; Korean data)",
        ),
        # --- Unsourced scenario & road geometry constants ---
        (
            "`DEFAULT_FMC_LEVELS`",
            "`(0.06, 0.10, 0.15)`",
            "fraction",
            f"L{lmap['DEFAULT_FMC_LEVELS']}",
            "Scenario sensitivity grid (6%, 10%, 15% dead fine fuel moisture; not from a specific Korean weather record)",
            "**UNSOURCED**",
        ),
        (
            "`REFERENCE_FMC`",
            f"`{kfp.REFERENCE_FMC:.2f}`",
            "fraction",
            f"L{lmap['REFERENCE_FMC']}",
            "Reference dead fine fuel moisture anchor for relative Rothermel moisture spread ratio",
            "**UNSOURCED**",
        ),
        (
            "`ROADSIDE_THINNING_BUFFER_M`",
            f"`{kfp.ROADSIDE_THINNING_BUFFER_M:.1f}`",
            "`m`",
            f"L{lmap['ROADSIDE_THINNING_BUFFER_M']}",
            "None — hypothesized roadside fuel-break buffer width (no KFS/NIFoS official standard PDF opened)",
            "**UNSOURCED**",
        ),
        (
            "`OSM_ROAD_HALF_WIDTH_M` & fallback",
            "`15.0, 10.0, 7.5, 5.0` (fallback `5.0`)",
            "`m`",
            f"L{lmap['OSM_ROAD_HALF_WIDTH_M']}–L{lmap['OSM_ROAD_HALF_WIDTH_M']+17}, L{lmap['road_clearance.default_fallback']}",
            "None — assumed centerline-to-forest-edge half-widths by OpenStreetMap `highway` tag",
            "**UNSOURCED**",
        ),
        (
            "`safe_separation_distance_m` (`tol_m`, `d_max_m`)",
            "`0.005`, `5000.0`",
            "`m`",
            f"L{lmap['safe_sep.tol_m']}–L{lmap['safe_sep.d_max_m']}",
            "Numerical bisection convergence tolerance and upper search bracket (pure numerical parameters)",
            "N/A (numerical solver)",
        ),
    ]

    # --- Per-stand parameters in KOREAN_FUEL_STANDS ---
    stand_meta = [
        (
            "PINUS_DENSIFLORA",
            "Won et al. (2006), RMRS-P-41, Table 8 (p. 315): Uiseong-gun `C-1 = 7.65`, `C-3 = 8.62`, `C-2 = 10.99 t/ha`",
            "YES (opened; Korean field data)",
            "Derived from Song et al. (2026), *Forests* 17(5):549, Tables 1 & 3 (pp. 4, 8): needles + branches `<= 0.5 cm` (Bonghwa `0.639`, Natl. Mean `1.234`, Daegu `2.276 kg/m^2`); `<= 1.0 cm` gives `0.866–3.022 kg/m^2`",
            "YES (derived from opened Korean data)",
            "Won et al. (2006), RMRS-P-41, Table 8 (p. 315): Uiseong `C-1` overstory `5.7 m`, `C-3` overstory `3.8 m`, `C-3` middle-story `2.7 m` (within Song et al. 2026 Table 1 range `1.5–10.6 m`, mean `5.2 m`)",
            "YES (opened; Korean field data)",
            "Derived via uniform-crown `w_c/(TH-CBH)` (Scott & Reinhardt 2001, p. 5) from Song et al. (2026), Tables 1 & 3 (Mungyeong `0.094`, Natl. Mean `0.209`, Daegu `0.429 kg/m^3`)",
            "YES (derived from opened Korean data)",
            "Scott & Burgan (2005), RMRS-GTR-153, Model `TL8` (p. 64: `35%`)",
            "YES (opened; US proxy)",
        ),
        (
            "PINUS_DENSIFLORA_MANAGED",
            "Won et al. (2006), Table 8 (p. 315) Uiseong `C-1`/`C-3` reused as surface proxy (Song et al. 2026 did not measure surface loads)",
            "PROXY (opened Uiseong unmanaged `C-1/C-3`)",
            "Derived from Song et al. (2026), Section 2.1 p. 3 & Tables 1, 3 (pp. 4, 8) actively managed sites Yeongju (`0.682`), midpoint (`0.934`), Yangyang (`1.185 kg/m^2`, `<= 0.5 cm`)",
            "YES (derived from opened Korean data)",
            "Song et al. (2026), Table 1 (p. 4): actively managed sites Yangyang (`8.8 m`), midpoint (`6.9 m`), Yeongju (`5.0 m`)",
            "YES (opened; Korean field data)",
            "Derived via `w_c/(TH-CBH)` from Song et al. (2026), Tables 1 & 3: Yeongju (`0.139`), midpoint (`0.151`), Yangyang (`0.162 kg/m^3`)",
            "YES (derived from opened Korean data)",
            "Scott & Burgan (2005), Model `TL8` (p. 64: `35%`)",
            "YES (opened; US proxy)",
        ),
        (
            "MIXED_STAND",
            "Central `0.917 kg/m^2` from Won et al. (2006), Table 8 (p. 315: Uiseong `M = 9.17 t/ha`); `±20%` low/high (`0.734, 1.100`) not in Won 2006 (mean only)",
            "CENTRAL YES (opened Korea); low/high **UNSOURCED**",
            "50% conifer-fraction scaling of Song et al. (2026) *P. densiflora* `w_c` (no Korean mixed-stand crown measurement opened)",
            "**UNSOURCED**",
            "Won et al. (2006), Table 8 (p. 315): Uiseong `M` overstory `3.5 m`, middle-story `2.4 m`; central midpoint `2.95 m`",
            "YES (opened; Korean field data)",
            "50% conifer-fraction scaling of Song et al. (2026) *P. densiflora* `CBD`",
            "**UNSOURCED**",
            "Rothermel (1972), INT-115, p. 27 (`0.30`); Scott & Burgan (2005), `TU2/TU3` p. 11 (`0.30`)",
            "YES (opened; US proxy)",
        ),
        (
            "QUERCUS_BROADLEAF",
            "Central `1.101 kg/m^2` from Won et al. (2006), p. 314 & Table 8 p. 315 (`D = 11.01 t/ha`; note p. 305 abstract print typo `1.01 t/ha`); Low `0.538` (`TL6` p. 62) & High `1.491` (`TL9` p. 65) from Scott & Burgan (2005)",
            "YES (opened: central Korea; low/high US `TL6/TL9`)",
            "Modeling assumption (`w_c = 0.0`, `can_crown = False`: leafless / surface-fire dominated spring deciduous)",
            "**UNSOURCED**",
            "Won et al. (2006), Table 8 (p. 315): Uiseong `D` overstory `3.9 m`, middle-story `2.2 m`; midpoint `3.05 m` (unused while `can_crown = False`)",
            "YES (opened; Korean field data)",
            "Modeling assumption (`CBD = 0.0`)",
            "**UNSOURCED**",
            "Scott & Burgan (2005), RMRS-GTR-153, Model `TL6` broadleaf litter (p. 62: `25%`; note `TL9` p. 65 is `35%`)",
            "YES (opened; US proxy)",
        ),
        (
            "THINNED_CORRIDOR",
            "Hypothesized `-50%` surface reduction of Won et al. (2006) Uiseong pine `C-1/C-3/C-2` (no Korean thinning fuel-load PDF opened)",
            "**UNSOURCED**",
            "Hypothesized crown-isolation target (`w_c = 0.0`, `can_crown = False`; contrast opened `PINUS_DENSIFLORA_MANAGED`)",
            "**UNSOURCED**",
            "Hypothesized `>= 6.0 m` pruning target (compare opened Song et al. 2026 managed pine `5.0–8.8 m`)",
            "**UNSOURCED**",
            "Hypothesized crown-isolation target (`CBD = 0.0`)",
            "**UNSOURCED**",
            "Rothermel (1972), INT-115, p. 27 (`0.30`)",
            "YES (opened; US default)",
        ),
    ]

    for (
        sid,
        ws_ref, ws_ok,
        wc_ref, wc_ok,
        cbh_ref, cbh_ok,
        cbd_ref, cbd_ok,
        mx_ref, mx_ok,
    ) in stand_meta:
        sp = kfp.KOREAN_FUEL_STANDS[sid]
        rows.extend([
            (f"`{sid}.w_s_bounds_kg_m2`", f"`{sp.w_s_bounds_kg_m2}`", "`kg m^-2`", f"L{lmap[f'{sid}.w_s_bounds_kg_m2']}", ws_ref, ws_ok),
            (f"`{sid}.w_c_bounds_kg_m2`", f"`{sp.w_c_bounds_kg_m2}`", "`kg m^-2`", f"L{lmap[f'{sid}.w_c_bounds_kg_m2']}", wc_ref, wc_ok),
            (f"`{sid}.cbh_bounds_m`", f"`{sp.cbh_bounds_m}`", "`m`", f"L{lmap[f'{sid}.cbh_bounds_m']}", cbh_ref, cbh_ok),
            (f"`{sid}.cbd_bounds_kg_m3`", f"`{sp.cbd_bounds_kg_m3}`", "`kg m^-3`", f"L{lmap[f'{sid}.cbd_bounds_kg_m3']}", cbd_ref, cbd_ok),
            (f"`{sid}.moisture_of_extinction`", f"`{sp.moisture_of_extinction:.2f}`", "fraction", f"L{lmap[f'{sid}.moisture_of_extinction']}", mx_ref, mx_ok),
            (
                f"`{sid}.spotting_multiplier` / `ros_stand_factor_bounds`",
                f"`{sp.spotting_multiplier}` / `{sp.ros_stand_factor_bounds}`",
                "dimensionless",
                f"L{lmap[f'{sid}.spotting_multiplier']}–L{lmap[f'{sid}.ros_stand_factor_bounds']}",
                "None — unverified scenario behavioral multipliers (NOT used in Part 4c/4d physical tables)",
                "**UNSOURCED**",
            ),
        ])

    return rows


def generate_audit_markdown() -> str:
    lmap = _extract_line_numbers()
    part_4a = build_part_4a_rows(lmap)

    n_total = len(part_4a)
    n_fully_opened = sum(1 for r in part_4a if (r[5].startswith("YES") or r[5].startswith("PROXY")) and "UNSOURCED" not in r[5])
    n_partial = sum(1 for r in part_4a if r[5].startswith("CENTRAL YES") and "UNSOURCED" in r[5])
    n_unsourced = sum(1 for r in part_4a if r[5].startswith("**UNSOURCED**"))
    n_numerical = sum(1 for r in part_4a if r[5].startswith("N/A"))
    assert n_fully_opened + n_partial + n_unsourced + n_numerical == n_total

    md: list[str] = []
    md.append("# Experiment V (Narrowed Scope): Korean Forest-Stand Fuel-Physics Audit, Sensitivity & Field-Measurement Comparison")
    md.append("")
    md.append("**Scope (per 2026-12-07 Correction Note Part 4):** Strictly deliverables **(4a)** exhaustive parameter provenance table for `src/korean_fuel_physics.py`, **(4b)** primary-source citation check (`REFERENCES_CHECK.md`), **(4c)** stand-type sensitivity tables (`L_f`, radiant flux at `10 / 30 / 100 m`, and `D_safe`), and **(4d)** model-vs.-published field measurements with exact `model / measured` ratios. Corridor-thinning ROI, new evacuation certificates, `src/nifos_adapter.py` (blocked on real NIFoS sample file; see `NEEDS.md`), and manuscript additions are intentionally **stopped** pending review of this audit.")
    md.append("")
    md.append("**Reproducibility:** Generated deterministically by [`scripts/run_exp5_fuel_physics_audit.py`](scripts/run_exp5_fuel_physics_audit.py) from [`src/korean_fuel_physics.py`](src/korean_fuel_physics.py) without modifying `results/` or `data_cache/`. Primary source URLs and SHA-256 hashes are logged in [`REFERENCES_CHECK.md`](REFERENCES_CHECK.md). Missing external samples and unopened literature are logged in [`NEEDS.md`](NEEDS.md).")
    md.append("")
    md.append("---")
    md.append("")

    # =========================================================================
    # PART 4a
    # =========================================================================
    md.append("## Part 4a: Complete Parameter Table for `src/korean_fuel_physics.py`")
    md.append("")
    md.append(f"Every physical, fuel-stand, radiative, and engineering constant in [`src/korean_fuel_physics.py`](src/korean_fuel_physics.py) is audited below with programmatically verified line numbers (`{n_total}` entries: `{n_fully_opened}` opened/derived/proxy-confirmed, `{n_partial}` partially confirmed [`MIXED_STAND.w_s_bounds_kg_m2`: central Korean mean opened, ±20% spread `UNSOURCED`], `{n_unsourced}` **`UNSOURCED`**, and `{n_numerical}` pure numerical solver entry). All shared fuel-stand fields (`heat_of_combustion_bounds_kj_kg` and `fmc_foliar_pct_bounds`) reference the module-level constants `HEAT_CONTENT_*` (`L{lmap['HEAT_CONTENT_LOW_KJ_KG']}–L{lmap['HEAT_CONTENT_HIGH_KJ_KG']}`) and `FMC_FOLIAR_*` (`L{lmap['FMC_FOLIAR_LOW_HAZARD_PCT']}–L{lmap['FMC_FOLIAR_HIGH_HAZARD_PCT']}`).")
    md.append("")
    md.append("| Constant / Field | Value | Unit | Line | Full Reference (Authors, Year, Title, Journal/Report, Page/Table/Eq.) | Opened & Confirmed? |")
    md.append("|---|---|---|---|---|---|")
    for const, val, unit, ln, ref, ok in part_4a:
        md.append(f"| {const} | {val} | {unit} | {ln} | {ref} | {ok} |")
    md.append("")

    # =========================================================================
    # PART 4b
    # =========================================================================
    md.append("---")
    md.append("")
    md.append("## Part 4b: Citation Audit Summary")
    md.append("")
    md.append("Full source-by-source verification (retrieval URLs, uncommitted local files under `sources/`, SHA-256 checksums, exact pages/tables/equations confirmed, and list of unopened papers) is maintained in [`REFERENCES_CHECK.md`](REFERENCES_CHECK.md). Key findings from opening the primary PDFs:")
    md.append("")
    md.append("1. **Uiseong-gun Measured Surface Fuel Loads & Won et al. (2006) Abstract Typo:** Opening `sources/won_2006_uiseong_rmrs_p041.pdf` (Won, Koo, Lee, & Lee 2006, USDA FS RMRS-P-41, pp. 305–319) showed two critical discrepancies against the pre-correction draft: (a) actual Uiseong-gun *Pinus densiflora* surface fuel loads in Table 8 (p. 315) are **`0.765–1.099 kg/m^2`** (`7.65–10.99 t/ha`, NOT `1.2–1.8 kg/m^2`), and (b) the p. 305 Abstract contains a print typo (`1.01 t/ha` for broadleaf `D`), whereas p. 314 text, Table 6 row 9 (`11.0 t/ha`), and Table 8 p. 315 confirm **`11.01 t/ha` (`1.101 kg/m^2`)**—the highest surface load of all five Uiseong classes.")
    md.append("2. **Korean *Pinus densiflora* Crown Fuels from Song et al. (2026):** Replaced vague Korean fuel citations (`Kim et al. 2011, 2012`, wrong-journal `Jang et al. 2011`, unopened `Kim et al. 2020`) with opened **Song, Jang, Lee, Lee, Im, Lee, & Kim (2026), *Forests* 17(5):549** (`n = 67` trees across 7 Korean sites). Notably, Song et al. (2026) Table 1 shows that **actively managed** Korean pine stands (`Yeongju`, `Yangyang`) raise `CBH` (`5.0–8.8 m`) and lower stand density (`675–754 trees/ha`) while **still carrying `0.682–1.185 kg/m^2` of fine crown fuel (`<= 0.5 cm`)**—directly contradicting any unverified assumption that thinning sets `w_c = 0`.")
    md.append("3. **What Remains Non-Korean or `UNSOURCED`:** Consistent with Song Jae-hak's review critique, only *P. densiflora* crown biomass/CBH (Song et al. 2026) and Uiseong surface loads/CBH (Won et al. 2006) come from opened Korean field data. Heat content (`18,000–19,500 kJ/kg`), `M_x` (`0.25–0.35`), foliar moisture (`85–120%`), flame temperature (`1078–1400 K`), and direct-attack intensity (`3,461.5 kW/m`) come from opened USDA FS / IJWF sources; mixed-stand crown load/CBD, broadleaf non-crowning, thinning target reductions, `Q_VAN_CRIT_KW_M2 = 12.0`, `DEFAULT_RECEIVER_HEIGHT_M = 1.5`, `OSM_ROAD_HALF_WIDTH_M`, and stand ROS/spotting multipliers are all explicitly marked **`UNSOURCED`**.")
    md.append("")

    # =========================================================================
    # PART 4c
    # =========================================================================
    md.append("---")
    md.append("")
    md.append("## Part 4c: Stand-Type Sensitivity Tables (`L_f`, Radiant Flux at `10 / 30 / 100 m`, and `D_safe`)")
    md.append("")
    md.append("All tables in Part 4c disable `UNSOURCED` stand ROS multipliers (`apply_unsourced_stand_ros_factor=False`), scaling input spread rate `R_ref` solely by the opened Rothermel (1972, Eqs. 12, 29, 52) dead-fuel moisture ratio `(eta_M(FMC)/Q_ig(FMC)) / (eta_M(0.10)/Q_ig(0.10))` across `FMC ∈ {6%, 10%, 15%}`. Three physically anchored reference spread rates are evaluated: `R_ref = 0.15 m/s` (moderate surface fire), `0.50 m/s` (vigorous head fire / low-end crown fire), and `1.00 m/s` (extreme wind-driven run, matching Butler 2010/2014 ICFME `0.5–1.0 m/s`).")
    md.append("")

    # --- Table C.1: Core Stand x Bound x FMC at R_ref = 0.50 m/s (and 0.15 / 1.00 m/s summary) ---
    md.append("### Table C.1: Stand-Type × Fuel-Bound × Dead-FMC Sensitivity (`R_ref = 0.50 m/s`, `T_f = 1200 K`, `eps = 1.0`, `W = 20 m` [Butler 2014 Table 1])")
    md.append("")
    md.append("*(For crowning cells, `L_f` and `D_safe` are shown as `Byram / Thomas` where `Byram = 0.0775 I_B^0.46` and `Thomas = 0.0266 I_B^(2/3)`. Radiant fluxes `q(10/30/100 m)` use Byram `L_f` on the left and Thomas `L_f` in parentheses when crowning occurs.)*")
    md.append("")
    md.append("| Stand Class (Provenance Flag) | Bound | FMC | `R_eff` (m/s) | `w_eff` (kg/m²) | `CFB` | `I_B` (kW/m) | `L_f` Byr / Tho (m) | `q(10 m)` (kW/m²) | `q(30 m)` (kW/m²) | `q(100 m)` (kW/m²) | `D_safe(7 kW/m²)` Byr / Tho (m) |")
    md.append("|---|---|---:|---:|---:|---:|---:|---|---:|---:|---:|---|")

    stand_short = {
        "PINUS_DENSIFLORA": "`PINUS_DENSIFLORA` (KR `w_s,w_c,CBH,CBD`)",
        "PINUS_DENSIFLORA_MANAGED": "`PINUS_DENSIFLORA_MANAGED` (KR Song 2026)",
        "MIXED_STAND": "`MIXED_STAND` (KR `w_s,CBH`; `w_c,CBD` **UNSOURCED**)",
        "QUERCUS_BROADLEAF": "`QUERCUS_BROADLEAF` (KR `w_s`; `w_c=0` **UNSOURCED**)",
        "THINNED_CORRIDOR": "`THINNED_CORRIDOR` (**UNSOURCED** target)",
    }

    for sid in kfp.ORDERED_STAND_IDS:
        for bound in ("low", "central", "high"):
            for fmc in (0.06, 0.10, 0.15):
                # Keep table compact & complete: show all 3 FMC for central, and extreme 6% & 15% for low/high
                if bound != "central" and fmc == 0.10:
                    continue
                res_b = kfp.evaluate_stand_fire_and_radiation(
                    sid, fmc, 0.50, bound=bound, front_width_mode="fixed_20m", use_thomas_when_crowning=False
                )
                if res_b.crown_initiated:
                    res_t = kfp.evaluate_stand_fire_and_radiation(
                        sid, fmc, 0.50, bound=bound, front_width_mode="fixed_20m", use_thomas_when_crowning=True
                    )
                    lf_s = f"{res_b.flame_length_byram_m:.2f} / {res_t.flame_length_thomas_m:.2f}"
                    q10_s = f"{res_b.q_10m_kw_m2:.1f} ({res_t.q_10m_kw_m2:.1f})"
                    q30_s = f"{res_b.q_30m_kw_m2:.2f} ({res_t.q_30m_kw_m2:.2f})"
                    q100_s = f"{res_b.q_100m_kw_m2:.2f} ({res_t.q_100m_kw_m2:.2f})"
                    ds_s = f"{res_b.d_safe_crew_7kw_m:.1f} / {res_t.d_safe_crew_7kw_m:.1f}"
                else:
                    lf_s = f"{res_b.flame_length_byram_m:.2f}"
                    q10_s = f"{res_b.q_10m_kw_m2:.1f}"
                    q30_s = f"{res_b.q_30m_kw_m2:.2f}"
                    q100_s = f"{res_b.q_100m_kw_m2:.2f}"
                    ds_s = f"{res_b.d_safe_crew_7kw_m:.1f}"
                md.append(
                    f"| {stand_short[sid]} | `{bound}` | {int(round(fmc*100))}% | {res_b.r_eff_ms:.3f} | {res_b.w_eff_kg_m2:.3f} | "
                    f"{res_b.crown_fraction_burned:.2f} | {res_b.i_byram_kw_m:,.0f} | {lf_s} | {q10_s} | {q30_s} | {q100_s} | {ds_s} |"
                )
    md.append("")

    # --- Table C.2: Spread-Rate Regime Sweep (R_ref = 0.15, 0.50, 1.00 m/s) across Low / Central / High at FMC = 6% ---
    md.append("### Table C.2: Spread-Rate Regime Sweep (`R_ref ∈ {0.15, 0.50, 1.00} m/s`, Dry Spring `FMC = 6%`, `T_f = 1200 K`, `W = 20 m`)")
    md.append("")
    md.append("| Stand Class | `R_ref` (m/s) | `I_B` Low / Cent / High (kW/m) | `L_f` Byram Low / Cent / High (m) | `L_f` Thomas (if crown) (m) | `q(10 m)` Low–High (kW/m²) | `q(30 m)` Low–High (kW/m²) | `q(100 m)` Low–High (kW/m²) | `D_safe(7 kW/m²)` Byram Low–High (m) | `D_safe` Thomas High (m) |")
    md.append("|---|---:|---|---|---|---|---|---|---|---|")
    for sid in kfp.ORDERED_STAND_IDS:
        for r_ref in (0.15, 0.50, 1.00):
            rb = {b: kfp.evaluate_stand_fire_and_radiation(sid, 0.06, r_ref, bound=b, front_width_mode="fixed_20m", use_thomas_when_crowning=False) for b in ("low", "central", "high")}
            rt = {b: kfp.evaluate_stand_fire_and_radiation(sid, 0.06, r_ref, bound=b, front_width_mode="fixed_20m", use_thomas_when_crowning=True) for b in ("low", "central", "high")}
            any_crown = any(rb[b].crown_initiated for b in ("low", "central", "high"))
            tho_str = f"{rt['low'].flame_length_thomas_m:.1f} / {rt['central'].flame_length_thomas_m:.1f} / {rt['high'].flame_length_thomas_m:.1f}" if any_crown else "— (surface)"
            ds_tho_hi = f"{rt['high'].d_safe_crew_7kw_m:.1f}" if rb["high"].crown_initiated else "—"
            md.append(
                f"| `{sid}` | {r_ref:.2f} | {rb['low'].i_byram_kw_m:,.0f} / {rb['central'].i_byram_kw_m:,.0f} / {rb['high'].i_byram_kw_m:,.0f} | "
                f"{rb['low'].flame_length_byram_m:.2f} / {rb['central'].flame_length_byram_m:.2f} / {rb['high'].flame_length_byram_m:.2f} | {tho_str} | "
                f"{rb['low'].q_10m_kw_m2:.1f}–{rb['high'].q_10m_kw_m2:.1f} | {rb['low'].q_30m_kw_m2:.2f}–{rb['high'].q_30m_kw_m2:.2f} | "
                f"{rb['low'].q_100m_kw_m2:.2f}–{rb['high'].q_100m_kw_m2:.2f} | {rb['low'].d_safe_crew_7kw_m:.1f}–{rb['high'].d_safe_crew_7kw_m:.1f} | {ds_tho_hi} |"
            )
    md.append("")

    # --- Table C.3: Flame Temperature (1078, 1200, 1400 K) x Front Width (20 m, 3.5*L, 375 m) Sensitivity ---
    md.append("### Table C.3: Flame Temperature (`T_f ∈ {1078, 1200, 1400} K`) × Front-Width Geometry (`W ∈ {20 m, 3.5·L_f, 375 m}`) Sensitivity (`FMC = 6%`, `R_ref = 0.50 m/s`, Central Fuel Bounds)")
    md.append("")
    md.append("*(Directly addresses Song Jae-hak's critique that flame temperature and fire-front geometry dominate radiative safe separation distance. For `PINUS_DENSIFLORA` and `MIXED_STAND`, both Byram surface `L_f` and Thomas crown `L_f` are shown.)*")
    md.append("")
    md.append("| Stand Class (Flame Law) | `L_f` (m) | Front Width `W` | `q(10 m)` @ 1078 / 1200 / 1400 K (kW/m²) | `q(30 m)` @ 1078 / 1200 / 1400 K (kW/m²) | `q(100 m)` @ 1078 / 1200 / 1400 K (kW/m²) | `D_safe(7 kW/m²)` @ 1078 / 1200 / 1400 K (m) |")
    md.append("|---|---:|---|---|---|---|---|")
    cases_c3 = [
        ("PINUS_DENSIFLORA", False, "Byram"),
        ("PINUS_DENSIFLORA", True, "Thomas crown"),
        ("PINUS_DENSIFLORA_MANAGED", False, "Byram"),
        ("PINUS_DENSIFLORA_MANAGED", True, "Thomas crown"),
        ("MIXED_STAND", False, "Byram"),
        ("MIXED_STAND", True, "Thomas crown"),
        ("QUERCUS_BROADLEAF", False, "Byram surface"),
        ("THINNED_CORRIDOR", False, "Byram surface"),
    ]
    for sid, use_t, lbl in cases_c3:
        for wm, wlbl in (("fixed_20m", "`20 m` (Butler 2014)"), ("butler_cohen_4x", "`3.5·L_f` (4× fit)"), ("long_line_375m", "`375 m` (wide line)")):
            r_lo = kfp.evaluate_stand_fire_and_radiation(sid, 0.06, 0.50, bound="central", flame_temp_k=1078.0, front_width_mode=wm, use_thomas_when_crowning=use_t)
            r_md = kfp.evaluate_stand_fire_and_radiation(sid, 0.06, 0.50, bound="central", flame_temp_k=1200.0, front_width_mode=wm, use_thomas_when_crowning=use_t)
            r_hi = kfp.evaluate_stand_fire_and_radiation(sid, 0.06, 0.50, bound="central", flame_temp_k=1400.0, front_width_mode=wm, use_thomas_when_crowning=use_t)
            md.append(
                f"| `{sid}` ({lbl}) | {r_md.flame_length_used_m:.2f} | {wlbl} | "
                f"{r_lo.q_10m_kw_m2:.1f} / {r_md.q_10m_kw_m2:.1f} / {r_hi.q_10m_kw_m2:.1f} | "
                f"{r_lo.q_30m_kw_m2:.2f} / {r_md.q_30m_kw_m2:.2f} / {r_hi.q_30m_kw_m2:.2f} | "
                f"{r_lo.q_100m_kw_m2:.2f} / {r_md.q_100m_kw_m2:.2f} / {r_hi.q_100m_kw_m2:.2f} | "
                f"**{r_lo.d_safe_crew_7kw_m:.1f} / {r_md.d_safe_crew_7kw_m:.1f} / {r_hi.d_safe_crew_7kw_m:.1f}** |"
            )
    md.append("")

    # --- Table C.4: Reference Butler & Cohen (1998) / Butler (2014) Flame-Length Benchmark ---
    bc = kfp.verify_butler_cohen_benchmark()
    md.append("### Table C.4: Solid-Flame Radiative Benchmark (`T_f = 1200 K`, `eps = 1.0`, `E = 117.58 kW/m²`, `q_crit = 7.0 kW/m²`)")
    md.append("")
    md.append("| Reference `L_f` (m) | Butler & Cohen `4·L_f` (m) | `W = 20 m` `D_safe` (`D/L_f`) | `W = 3.5·L_f` `D_safe` (`D/L_f`, rel. err vs `4·L_f`) | `W = 375 m` `D_safe` (`D/L_f`) | `q(10 / 30 / 100 m)` at `W = 20 m` (kW/m²) |")
    md.append("|---:|---:|---|---|---|---|")
    for row in bc["rows"]:
        lf = row["flame_length_m"]
        q10 = kfp.radiant_heat_flux_kw_m2(10.0, lf, front_width_mode="fixed_20m")
        q30 = kfp.radiant_heat_flux_kw_m2(30.0, lf, front_width_mode="fixed_20m")
        q100 = kfp.radiant_heat_flux_kw_m2(100.0, lf, front_width_mode="fixed_20m")
        md.append(
            f"| {lf:.1f} | {row['ref_4L_m']:.1f} | {row['fixed20m_d7_m']:.2f} m (`{row['fixed20m_d7_over_L']:.2f}×`) | "
            f"{row['prop_3p5L_d7_m']:.2f} m (`{row['prop_3p5L_d7_over_L']:.2f}×`, `{100*row['prop_rel_err_vs_4L']:.2f}%`) | "
            f"{row['long375m_d7_m']:.2f} m (`{row['long375m_d7_over_L']:.2f}×`) | {q10:.2f} / {q30:.2f} / {q100:.2f} |"
        )
    md.append("")

    # =========================================================================
    # PART 4d
    # =========================================================================
    md.append("---")
    md.append("")
    md.append("## Part 4d: Comparison with Published Field-Measured Flame Lengths and Radiant Heat Fluxes (`Model / Measured` Ratios)")
    md.append("")
    md.append("Every field measurement below was read directly from an opened PDF in `sources/` (see `REFERENCES_CHECK.md`). Where Butler (2014) summarizes an external study whose original PDF was not opened (Morandini et al. 2006; Butler et al. 2004; historical case studies in Table 2), that secondary provenance is stated explicitly.")
    md.append("")

    # --- Table D.1: Frankman et al. (2013) Table 2 (12 burns) ---
    frankman = [
        ("Rombo 1", "Surface", "Frontal", 20.0, 22.0, 0.05, 0.83, 0.68, 0.47),
        ("Eglin 1", "Surface", "Frontal", 75.0, 60.0, 0.67, 1.25, 1.95, 0.38),
        ("Eglin 2", "Surface", "Lateral", 24.0, 13.0, 0.18, 0.39, 0.22, 0.33),
        ("Ichauway 1", "Surface", "Frontal", 115.0, 107.0, 0.53, 1.59, 3.12, 0.57),
        ("Ichauway 2", "Surface", "Frontal", 105.0, 100.0, 0.17, 0.82, 0.64, 0.17),
        ("Ichauway 3", "Surface", "Frontal", 90.0, 140.0, 0.42, 0.84, 3.00, 0.28),
        ("Ichauway 4", "Surface", "Frontal", 59.0, 82.0, 0.13, 1.25, 2.33, 0.38),
        ("Rombo 2", "Brush", "Frontal", 130.0, 94.0, 0.16, 2.40, None, 0.54),
        ("Leadore 1", "Brush", "Lateral", 120.0, 26.0, 0.63, 1.44, 5.20, 1.67),
        ("Leadore 2", "Brush", "Lateral", 132.0, 19.0, 0.63, 1.44, 5.20, 1.67),
        ("Rat Creek", "Crown", "Frontal", 300.0, 42.0, 0.80, 30.00, 40.00, 5.25),
        ("Mill Creek", "Crown", "Lateral", 189.0, 32.0, 0.77, 20.00, 30.00, 3.15),
    ]
    e_1200 = kfp.flame_emissive_power_kw_m2(1200.0, 1.0)
    e_1400 = kfp.flame_emissive_power_kw_m2(1400.0, 1.0)
    h_c = kfp.HEAT_CONTENT_CENTRAL_KJ_KG

    md.append("### Table D.1: Frankman et al. (2013, *IJWF* 22(2):157–167, Table 2, Opened) — 12 Field Burns (Surface, Brush, Crown)")
    md.append("")
    md.append("Model intensity uses measured consumed fuel `w` and spread rate `R` with central `H = 18,608 kJ/kg` (varying `H ∈ [18,000, 19,500]` shifts `L_Byram` by `-1.5% / +2.2%` and `L_Thomas` by `-2.2% / +3.2%`). Sensors in Frankman et al. (2013, p. C) were engulfed by the flame front, so peak measured irradiance `q_rad,meas` directly tests model flame emissive power `E = eps · sigma · T_f^4` (`E_1200 = 117.6 kW/m²`, `E_1400 = 217.8 kW/m²`, and finite-thickness `E_thin(D_f) = (1 - exp(-0.7 D_f)) · E_1200` per Butler 2014 p. 300).")
    md.append("")
    md.append("| Burn (Regime / Dir.) | `w` (kg/m²) | `R` (m/s) | `I_B` (kW/m) | `L_meas` (m) | `L_Byram` (**Ratio**) | `L_Thomas` (**Ratio**) | `D_f` (m) | `q_rad,meas` (kW/m²) | `q_conv,meas` (kW/m²) | `E_1200 / q_rad` | `E_thin(D_f) / q_rad` | `E_1400 / q_rad` |")
    md.append("|---|---:|---:|---:|---:|---|---|---:|---:|---:|---:|---:|---:|")

    surf_byr_r, surf_e12_r, surf_eth_r = [], [], []
    brush_byr_r, brush_e12_r = [], []
    crown_byr_r, crown_tho_r, crown_e12_r, crown_e14_r = [], [], [], []

    for name, typ, ddir, qrm, qcm, ros, lm, dep, w in frankman:
        ib = h_c * w * ros
        lb = kfp.byram_flame_length_m(ib)
        lt = kfp.thomas_crown_flame_length_m(ib)
        rb_r = lb / lm
        rt_r = lt / lm
        r12 = e_1200 / qrm
        r14 = e_1400 / qrm
        if dep is not None:
            eps_d = kfp.effective_flame_emissivity(dep, kfp.FLAME_ABSORPTION_COEFF_M1)
            eth = eps_d * e_1200
            reth = eth / qrm
            dep_s = f"{dep:.2f}"
            reth_s = f"**{reth:.2f}×**"
        else:
            dep_s = "—"
            reth = r12
            reth_s = "— (`D_f` n/a)"

        if typ == "Surface":
            surf_byr_r.append(rb_r)
            surf_e12_r.append(r12)
            surf_eth_r.append(reth)
        elif typ == "Brush":
            brush_byr_r.append(rb_r)
            brush_e12_r.append(r12)
        else:
            crown_byr_r.append(rb_r)
            crown_tho_r.append(rt_r)
            crown_e12_r.append(r12)
            crown_e14_r.append(r14)

        md.append(
            f"| {name} ({typ}, {ddir}) | {w:.2f} | {ros:.2f} | {ib:,.0f} | {lm:.2f} | "
            f"{lb:.2f} (**{rb_r:.2f}×**) | {lt:.2f} (**{rt_r:.2f}×**) | {dep_s} | "
            f"{qrm:.0f} | {qcm:.0f} | **{r12:.2f}×** | {reth_s} | **{r14:.2f}×** |"
        )
    md.append("")

    # --- Table D.2: Butler et al. (2016) RxCADRE 2012 ---
    rxcadre = [
        ("S5", 890.0, 0.45, 0.75, 14.5, 23.9, 3.7, 5.5, 682.0),
        ("L2G HIP 1", 1000.0, 0.90, 1.30, 38.4, 95.1, 9.5, 10.5, 868.0),
        ("L2G HIP 2", 2100.0, 0.60, 2.30, 31.0, 50.5, 10.6, 11.7, 809.0),
        ("L2G HIP 3", 2100.0, 0.75, 1.50, 41.0, 80.9, 10.2, 9.6, 739.0),
    ]
    md.append("### Table D.2: Butler et al. (2016, *IJWF* 25(1):76–89, Tables 3 & 5, Opened) — RxCADRE 2012 Low-Intensity Surface Fires")
    md.append("")
    md.append("Table 3 reports video-derived mean **flame height** `H_meas` (note flame length `L_f >= H_meas` under wind tilt) and flame depth `D_f`; Table 5 reports plot-average Byram intensity `I_B`, narrow-angle flame emissive power `E_F` (plot mean & single-sensor max), and mean peak incident radiant/convective fluxes `Q_R` / `Q_C`. Note that `E_1078 = 76.5 kW/m²` (L2G mean peak `T_air = 805 °C = 1078 K`).")
    md.append("")
    md.append("| Plot | Published `I_B` (kW/m) | `H_meas` (m) | `L_Byram` (**`L_Byr / H_meas`**) | `D_f` (m) | Meas. `E_F` Mean / Max (kW/m²) | `Q_R` / `Q_C` Mean Peak (kW/m²) | `E_1200 / E_F,mean` | `E_thin(1200 K) / E_F,mean` | `E_1200 / E_F,max` |")
    md.append("|---|---:|---:|---|---:|---|---|---:|---:|---:|")
    rxc_lh_r, rxc_e12_mean_r, rxc_eth_mean_r, rxc_e12_max_r = [], [], [], []
    for plot, ib, hm, dep, ef_m, ef_x, qr_m, qc_m, tair_c in rxcadre:
        lb = kfp.byram_flame_length_m(ib)
        eps_d = kfp.effective_flame_emissivity(dep, kfp.FLAME_ABSORPTION_COEFF_M1)
        eth = eps_d * e_1200
        rxc_lh_r.append(lb / hm)
        rxc_e12_mean_r.append(e_1200 / ef_m)
        rxc_eth_mean_r.append(eth / ef_m)
        rxc_e12_max_r.append(e_1200 / ef_x)
        md.append(
            f"| {plot} | {ib:,.0f} | {hm:.2f} | {lb:.2f} (**{lb/hm:.2f}×**) | {dep:.2f} | "
            f"{ef_m:.1f} / {ef_x:.1f} | {qr_m:.1f} / {qc_m:.1f} | **{e_1200/ef_m:.2f}×** | **{eth/ef_m:.2f}×** | **{e_1200/ef_x:.2f}×** |"
        )
    md.append("")

    # --- Table D.3: Stand-off distance radiant flux & ICFME crown fire reported in opened Butler (2014) & Butler (2010) ---
    md.append("### Table D.3: Stand-Off Radiant Heat Flux & Crown-Fire Benchmarks (Reported in Opened Butler 2010 & Butler 2014)")
    md.append("")
    md.append("*(Secondary provenance note: Morandini et al. 2006 and Butler et al. 2004 original PDFs were not opened directly; the measured values below are quoted verbatim from opened Butler 2014, p. 296, and Butler 2010, pp. 1–5.)*")
    md.append("")
    md.append("| Field Dataset (Opened Secondary Source) | Geometry / Distance | Measured Radiant Flux (kW/m²) | Model `T=1200 K, eps=1` (`W=20 m` / `W=3.5·L_f`) | **Model / Measured** (`W=20 m` / `W=3.5·L_f`) | Model with `eps(L)` or `T=1400 K` (**Ratio**) |")
    md.append("|---|---|---:|---|---|---|")

    # Morandini et al. (2006) at 5, 10, 15 m for 2.5 m tall shrub flame
    eps_25 = kfp.effective_flame_emissivity(2.5, kfp.FLAME_ABSORPTION_COEFF_M1)
    for d_m, qm in ((5.0, 7.8), (10.0, 2.2), (15.0, 1.0)):
        q20 = kfp.radiant_heat_flux_kw_m2(d_m, 2.5, front_width_mode="fixed_20m", receiver_height_m=1.0)
        qp = kfp.radiant_heat_flux_kw_m2(d_m, 2.5, front_width_mode="butler_cohen_4x", receiver_height_m=1.0)
        qp_thin = kfp.radiant_heat_flux_kw_m2(d_m, 2.5, front_width_mode="butler_cohen_4x", emissivity=eps_25, flame_temp_k=1078.0, receiver_height_m=1.0)
        md.append(
            f"| Morandini et al. (2006) 2.5 m Mediterranean shrub *(Butler 2014 p. 296)* | `d = {d_m:.0f} m` (`z_r = 1.0 m`) | {qm:.1f} | "
            f"{q20:.2f} / {qp:.2f} | **{q20/qm:.2f}× / {qp/qm:.2f}×** | `T=1078 K, eps=0.83`: {qp_thin:.2f} (**{qp_thin/qm:.2f}×**) |"
        )

    # ICFME Butler et al. (2004) avg 200 / peak 290 kW/m^2
    md.append(
        f"| ICFME boreal jack pine crown fire, 18–25 m flames *(Butler 2010 p. 1; Butler 2014 p. 296; Frankman 2013 p. A)* | Inside canopy (average irradiance) | 200.0 | "
        f"{e_1200:.1f} (blackbody `1200 K`) | **{e_1200/200.0:.2f}×** | `T=1400 K`: {e_1400:.1f} (**{e_1400/200.0:.2f}×**) |"
    )
    md.append(
        f"| ICFME boreal jack pine crown fire, 18–25 m flames *(Butler 2014 p. 296; Frankman 2013 p. A)* | Inside canopy (peak irradiance) | 290.0 | "
        f"{e_1200:.1f} (blackbody `1200 K`) | **{e_1200/290.0:.2f}×** | `T=1400 K`: {e_1400:.1f} (**{e_1400/290.0:.2f}×**) |"
    )
    md.append("")

    # --- Table D.4: Butler (2014) Table 2 Historical Wildfire Flame Height & Safety-Zone Outcome Check ---
    hist = [
        ("Baxter (2011) AB grass exp.", "0 injuries (safe)", 6500.0, 1.25, 1.75, "10 m"),
        ("Battlement Creek (1976) oak", "3 fatal, 1 inj.", 39500.0, 9.0, 14.0, "< 5 m"),
        ("Ahorn (2007) lodgepole pine", "0 inj. (shelter)", 35000.0, 30.0, 80.0, "70–150 m"),
        ("Blackwater (1937) Douglas-fir", "15 fatal, 36 inj.", 40000.0, 30.0, 80.0, "30–50 m"),
        ("Butte (1985) pine/spruce", "73 entrapped (shelters)", 44000.0, 60.0, 100.0, "90–125 m"),
        ("Thirtymile-1 / -2 (2001) fir", "4 fatal / 1 inj, 11 entr.", 69500.0, 30.0, 60.0, "5–7 m / 30 m"),
        ("South Canyon-1 / -2 (1994) oak", "8 entr. / 14 fatal", 240000.0, 16.0, 29.0, "160 m / 1–10 m"),
    ]
    md.append("### Table D.4: Butler (2014, Table 2 p. 302, Opened) Historical Wildfires & Grass Safety-Zone Experiment")
    md.append("")
    md.append("*(Uses midpoint of reported fireline intensity `I_B` and midpoint of reported observed flame height `H_obs` from Butler 2014 Table 2 to compare Byram vs. Thomas flame-length laws and model `D_safe(7 kW/m²)` against documented incident separation distances.)*")
    md.append("")
    md.append("| Incident (Outcome) | Reported `I_B` mid (kW/m) | Reported `H_obs` (m) | `L_Byram` (**Ratio vs. mid `H_obs`**) | `L_Thomas` (**Ratio vs. mid `H_obs`**) | Model `D_safe(7 kW/m², W=20 m)` Byr / Tho (m) | Observed Sep. Dist. |")
    md.append("|---|---:|---|---|---|---|---|")
    for inc, outc, ib, hlo, hhi, sep in hist:
        hmid = 0.5 * (hlo + hhi)
        lb = kfp.byram_flame_length_m(ib)
        lt = kfp.thomas_crown_flame_length_m(ib)
        db = kfp.safe_separation_distance_m(kfp.Q_CREW_CRIT_KW_M2, lb, front_width_mode="fixed_20m")
        dt = kfp.safe_separation_distance_m(kfp.Q_CREW_CRIT_KW_M2, lt, front_width_mode="fixed_20m")
        h_rng = f"{hlo:.2f}–{hhi:.2f}" if hlo < 2.0 else f"{int(round(hlo))}–{int(round(hhi))}"
        md.append(
            f"| {inc} ({outc}) | {ib:,.0f} | {h_rng} | "
            f"{lb:.1f} m (**{lb/hmid:.2f}×**) | {lt:.1f} m (**{lt/hmid:.2f}×**) | "
            f"{db:.1f} / {dt:.1f} m | {sep} |"
        )
    md.append("")

    # --- Summary of Model / Measured Findings & Limitations ---
    md.append("### Summary of Model-to-Measured Ratios & Physical Limitations")
    md.append("")
    md.append("| Regime & Metric | Opened Field Dataset | Model / Measured Median (Range) | Physical Interpretation |")
    md.append("|---|---|---|---|")
    md.append(
        f"| Surface fire flame length (`Byram 0.0775 I^0.46`) | Frankman et al. (2013) Table 2 (`n = 7` surface) | **{statistics.median(surf_byr_r):.2f}×** (`{min(surf_byr_r):.2f}×–{max(surf_byr_r):.2f}×`) | Overpredicts because `w_consumed` includes post-frontal fuel (`W_a > W_f`; Scott & Reinhardt 2001 pp. 8–10) and lateral spread (`Eglin 2`). |"
    )
    md.append(
        f"| Low-intensity surface `L_Byram / H_meas` | Butler et al. (2016) RxCADRE 2012 (`n = 4` plots) | **{statistics.median(rxc_lh_r):.2f}×** (`{min(rxc_lh_r):.2f}×–{max(rxc_lh_r):.2f}×`) | Overpredicts mean video flame height (both wind tilt `L_f > H` and post-frontal consumption). |"
    )
    md.append(
        f"| Crown fire flame length (`Byram` vs. `Thomas`) | Frankman et al. (2013) `Rat Creek` & `Mill Creek` (`n = 2`) | Byram: **{statistics.median(crown_byr_r):.2f}×** (`{min(crown_byr_r):.2f}×–{max(crown_byr_r):.2f}×`); Thomas: **{statistics.median(crown_tho_r):.2f}×** (`{min(crown_tho_r):.2f}×–{max(crown_tho_r):.2f}×`) | **Critical finding:** Byram underpredicts crown flames by ~2× (confirming Rothermel 1991 p. 8); Thomas brackets them from above (`1.62×–1.69×`) while badly overpredicting surface/brush fires (`1.85×–13.4×`). |"
    )
    md.append(
        f"| Thin surface-fire emissive power (`T=1200 K, eps=1` vs. `eps(D_f)`) | RxCADRE 2012 (`n = 4` plots, `D_f = 0.75–2.30 m`) | `eps=1`: **{statistics.median(rxc_e12_mean_r):.2f}×** (`{min(rxc_e12_mean_r):.2f}×–{max(rxc_e12_mean_r):.2f}×`); `eps(D_f)`: **{statistics.median(rxc_eth_mean_r):.2f}×** (`{min(rxc_eth_mean_r):.2f}×–{max(rxc_eth_mean_r):.2f}×`) | Fixed `1200 K, eps=1` strongly overpredicts optically thin low-intensity surface flames; finite-thickness `eps(D_f)` halves the bias. |"
    )
    md.append(
        f"| Vigorous surface & brush peak irradiance (`T=1200 K, eps=1`) | Frankman et al. (2013) `Ichauway 1–3`, `Rombo 2`, `Leadore 1–2` (`n = 6`) | **{statistics.median([e_1200/q for q in (115,105,90,130,120,132)]):.2f}×** (`0.89×–1.31×`) | `117.6 kW/m²` agrees within ±31% of optically thick surface/brush fire peaks (`90–132 kW/m²`). |"
    )
    md.append(
        f"| Crown fire peak irradiance (`1200 K` vs. `1400 K`) | Frankman et al. (2013) `Rat/Mill Creek` + ICFME (`n = 3` peaks) | `1200 K`: **{statistics.median([e_1200/300, e_1200/189, e_1200/290]):.2f}×** (`0.39×–0.62×`); `1400 K`: **{statistics.median([e_1400/300, e_1400/189, e_1400/290]):.2f}×** (`0.73×–1.15×`) | **Critical finding:** Fixed `1200 K` underpredicts full-scale crown irradiance (`189–300 kW/m²`) by `~2×`; `1400 K` (`217.8 kW/m²`) brings crown peaks near unity. |"
    )
    md.append(
        "| Stand-off radiant flux (`5, 10, 15 m`) | Morandini et al. (2006) 2.5 m shrub *(Butler 2014 p. 296)* | `W=3.5·L_f, 1200 K`: **3.28×** (`2.80×–3.43×`); `W=20 m`: **5.41×** (`3.49×–6.52×`) | Solid-flame `1200 K, eps=1` conservatively overpredicts stand-off shrub radiation; `T=1078 K, eps(2.5 m)=0.83` narrows ratio to `1.51×–1.85×`. |"
    )
    md.append("")
    md.append("### Key Physical Caveats Before Any Operational / Corridor-Thinning Use")
    md.append("")
    md.append("1. **Convective Heating Omitted on Uiseong-gun's Steep Slopes:** Won et al. (2006, p. 309) documents that **`99.5%` of Uiseong-gun's forest slopes exceed `20°` (`36.4%` slope)** (`22.6%` at `20–25°`, `40.3%` at `25–30°`, `36.6%` at `> 30°`). Butler (2014, pp. 296–297, 304–305) warns that once slopes exceed `~30%` (`16.7°`), flames attach to the slope and convective heating can extend `2–3` flame lengths ahead of the fire front—invalidating flat-terrain radiative-only safe separation distances. In Frankman et al. (2013, Table 2), peak convective heat flux equaled or exceeded radiative flux in `4 / 7` surface burns (`up to 140 kW/m²`), and in Butler (2010, ICFME), convective flux reached `40–80 kW/m²` sustained (`150–195 kW/m²` brief peaks).")
    pin_lo = kfp.evaluate_stand_fire_and_radiation("PINUS_DENSIFLORA", 0.06, 0.50, bound="central", flame_temp_k=1078.0, front_width_mode="fixed_20m", use_thomas_when_crowning=False)
    pin_hi = kfp.evaluate_stand_fire_and_radiation("PINUS_DENSIFLORA", 0.06, 0.50, bound="central", flame_temp_k=1400.0, front_width_mode="long_line_375m", use_thomas_when_crowning=True)
    pin_hi_1ms = kfp.evaluate_stand_fire_and_radiation("PINUS_DENSIFLORA", 0.06, 1.00, bound="central", flame_temp_k=1400.0, front_width_mode="long_line_375m", use_thomas_when_crowning=True)
    spread_ratio = pin_hi.d_safe_crew_7kw_m / max(pin_lo.d_safe_crew_7kw_m, 1e-6)
    md.append(
        f"2. **Crown-Fire Safe Separation Distance Varies by ~{spread_ratio:.1f}× Across Modeling Choices:** In Table C.3 for central `PINUS_DENSIFLORA` at `FMC = 6%, R_ref = 0.50 m/s`, `D_safe(7 kW/m²)` spans **`{pin_lo.d_safe_crew_7kw_m:.1f} m`** (Byram `L_f = {pin_lo.flame_length_used_m:.2f} m`, `W = 20 m`, `T_f = 1078 K`) to **`{pin_hi.d_safe_crew_7kw_m:.1f} m`** (Thomas crown `L_f = {pin_hi.flame_length_used_m:.2f} m`, `W = 375 m`, `T_f = 1400 K`)—and reaches **`{pin_hi_1ms.d_safe_crew_7kw_m:.1f} m`** at `R_ref = 1.00 m/s` (`L_Thomas = {pin_hi_1ms.flame_length_used_m:.2f} m`), consistent with the `133–308 m` flame-temperature sensitivity noted in the 4 Dec review-response audit (`PROJECT_MASTER_CONTEXT.md` Section 7). Any downstream corridor-defendability gate must therefore report explicit uncertainty intervals rather than a single deterministic threshold."
    )
    md.append("3. **Unsourced Parameters Require Korean Primary Data Before Corridor-Thinning ROI:** Before evaluating `THINNED_CORRIDOR` ROI, primary Korean data are needed for (a) post-thinning surface fuel loads and crown-fire isolation (since Song et al. 2026 shows managed Korean pine stands still carry `0.682–1.185 kg/m²` crown fuel), (b) Korean species-specific calorific values and `M_x`, (c) Korean mixed/broadleaf stand crown parameters, and (d) any vehicle-cab radiant-flux threshold (`Q_VAN_CRIT_KW_M2 = 12.0` is currently `UNSOURCED`).")
    md.append("")

    return "\n".join(md)


def main() -> None:
    out_path = ROOT / "EXPERIMENT_V_FUEL_PHYSICS_AUDIT.md"
    content = generate_audit_markdown()
    out_path.write_text(content, encoding="utf-8")
    print(f"Wrote {out_path} ({len(content):,} bytes, {len(content.splitlines())} lines)")


if __name__ == "__main__":
    main()
