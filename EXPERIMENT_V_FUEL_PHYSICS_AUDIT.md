# Experiment V (Narrowed Scope): Korean Forest-Stand Fuel-Physics Audit, Sensitivity & Field-Measurement Comparison

**Scope (per 2026-12-07 Correction Note Part 4):** Strictly deliverables **(4a)** exhaustive parameter provenance table for `src/korean_fuel_physics.py`, **(4b)** primary-source citation check (`REFERENCES_CHECK.md`), **(4c)** stand-type sensitivity tables (`L_f`, radiant flux at `10 / 30 / 100 m`, and `D_safe`), and **(4d)** model-vs.-published field measurements with exact `model / measured` ratios. Corridor-thinning ROI, new evacuation certificates, `src/nifos_adapter.py` (blocked on real NIFoS sample file; see `NEEDS.md`), and manuscript additions are intentionally **stopped** pending review of this audit.

**Reproducibility:** Generated deterministically by [`scripts/run_exp5_fuel_physics_audit.py`](scripts/run_exp5_fuel_physics_audit.py) from [`src/korean_fuel_physics.py`](src/korean_fuel_physics.py) without modifying `results/` or `data_cache/`. Primary source URLs and SHA-256 hashes are logged in [`REFERENCES_CHECK.md`](REFERENCES_CHECK.md). Missing external samples and unopened literature are logged in [`NEEDS.md`](NEEDS.md).

---

## Part 4a: Complete Parameter Table for `src/korean_fuel_physics.py`

Every physical, fuel-stand, radiative, and engineering constant in [`src/korean_fuel_physics.py`](src/korean_fuel_physics.py) is audited below with programmatically verified line numbers (`76` entries: `51` opened/derived/proxy-confirmed, `1` partially confirmed [`MIXED_STAND.w_s_bounds_kg_m2`: central Korean mean opened, ±20% spread `UNSOURCED`], `23` **`UNSOURCED`**, and `1` pure numerical solver entry). All shared fuel-stand fields (`heat_of_combustion_bounds_kj_kg` and `fmc_foliar_pct_bounds`) reference the module-level constants `HEAT_CONTENT_*` (`L89–L91`) and `FMC_FOLIAR_*` (`L107–L109`).

| Constant / Field | Value | Unit | Line | Full Reference (Authors, Year, Title, Journal/Report, Page/Table/Eq.) | Opened & Confirmed? |
|---|---|---|---|---|---|
| `SIGMA_KW` | `5.670374419e-11` | `kW m^-2 K^-4` | L58 | CODATA 2018 / 2019 SI redefinition (exact Stefan-Boltzmann constant from exact $k_B, h, c$) | YES (exact SI definition) |
| `DEFAULT_FLAME_TEMP_K` | `1200.0` | `K` | L59 | Cohen, J. D. & Butler, B. W. (1998), *Proc. 13th Fire & Forest Meteorol. Conf.*, p. 83; Butler, B. W. (2014), *Int. J. Wildland Fire* 23(3):295–308, p. 299 & Table 1 (p. 301) | YES (opened) |
| `FLAME_TEMP_LOW_K` | `1078.0` | `K` | L60 | Butler, B. et al. (2016), *Int. J. Wildland Fire* 25(1):76–89, Table 5 (p. 85): RxCADRE 2012 plot L2G mean peak kinetic air temperature `805 °C = 1078.15 K` | YES (opened) |
| `FLAME_TEMP_HIGH_K` | `1400.0` | `K` | L61 | Butler, B. W. (2010), *Proc. VI Int. Conf. on Forest Fire Research*, p. 5 (ICFME lower-canopy crown peak air temperature `~1400 K`, citing Butler et al. 2004) | YES (opened) |
| `DEFAULT_EMISSIVITY` | `1.0` | dimensionless | L62 | Cohen, J. D. & Butler, B. W. (1998), p. 83; Butler, B. W. (2014), *IJWF* 23(3), pp. 299–300 & Table 1 (p. 301) (optically thick flame > 3 m) | YES (opened) |
| `FLAME_ABSORPTION_COEFF_M1` | `0.7` | `m^-1` | L63 | Butler, B. W. (2014), *IJWF* 23(3):295–308, Fig. 3 caption (p. 299: `k = 0.7`) and p. 300 (typical biomass flame range `0.2–1.0 m^-1`) | YES (opened) |
| `DEFAULT_RECEIVER_HEIGHT_M` | `1.5` | `m` | L64 | Engineering standing-height assumption (Frankman et al. 2013 p. H used `1.0 m`; Butler et al. 2016 p. 76 used `0.5 m`) | **UNSOURCED** |
| `Q_CREW_CRIT_KW_M2` | `7.0` | `kW m^-2` | L67 | Cohen, J. D. & Butler, B. W. (1998), Table 1 (p. 84: max exposure for clothed firefighter ~90 s); Butler, B. W. (2014), *IJWF* 23(3), pp. 298–299 & Table 1 (p. 301) | YES (opened) |
| `Q_VAN_CRIT_KW_M2` | `12.0` | `kW m^-2` | L68 | None — unverified sheltered vehicle-cab brief-transit threshold retained strictly for audit transparency (note: Green & Schimke 1971 `12.6 kW/m^2` in Butler 2014 Table 1 was a bare/clothed human threshold, not a vehicle cab limit) | **UNSOURCED** |
| `I_DIRECT_ATTACK_USFS_KW_M` | `3461.5` | `kW m^-1` | L69 | Andrews, P. L. & Rothermel, R. C. (1982), USDA FS GTR INT-131, Table 1 (p. 3); Rothermel, R. C. (1991), USDA FS RP INT-438, p. 11: `1,000 Btu ft^-1 s^-1 = 3,461.5 kW/m` (control efforts at head ineffective) | YES (opened) |
| `I_DIRECT_ATTACK_LEGACY_KW_M` | `4000.0` | `kW m^-1` | L70 | Canadian FBP / Hirsch & Martell (1996, *IJWF* 6:199–220) threshold cited in prior draft — original PDF NOT opened | **UNSOURCED** (not opened) |
| `FRONT_WIDTH_FIXED_20M` | `20.0` | `m` | L73 | Butler, B. W. (2014), *IJWF* 23(3):295–308, p. 299 & Fig. 3 caption (Butler & Cohen 1998a and Zárate et al. 2008 fixed `20 m` fire front width) | YES (opened) |
| `FRONT_WIDTH_PROP_RATIO` | `3.5` | `W / L_f` | L74 | Numerical calibration chosen so McGuire planar view factor reproduces Butler & Cohen's `4 * H` rule across `L_f in [2, 20] m` (not a published constant) | **UNSOURCED** |
| `FRONT_WIDTH_PROP_MIN_M` | `1.0` | `m` | L75 | Numerical lower floor for proportional width mode | **UNSOURCED** |
| `FRONT_WIDTH_LONG_LINE_M` | `375.0` | `m` | L76 | VIIRS 375 m raster cell width used to probe the wide-front `W / L_f > 50` regime discussed in Butler (2014, p. 299 & Table 1, summarizing Rossi et al. 2011) | **UNSOURCED** (grid choice) |
| `ROTHERMEL_ETA_C1` | `2.59` | dimensionless | L79 | Rothermel, R. C. (1972), USDA FS RP INT-115, Eq. (29), p. 26 (PDF p. 33) | YES (opened) |
| `ROTHERMEL_ETA_C2` | `5.11` | dimensionless | L80 | Rothermel, R. C. (1972), USDA FS RP INT-115, Eq. (29), p. 26 (PDF p. 33) | YES (opened) |
| `ROTHERMEL_ETA_C3` | `3.52` | dimensionless | L81 | Rothermel, R. C. (1972), USDA FS RP INT-115, Eq. (29), p. 26 (PDF p. 33) | YES (opened) |
| `ROTHERMEL_QIG_A_KJ_KG` | `581.0` | `kJ kg^-1` | L82 | Rothermel, R. C. (1972), INT-115, Eq. (12), p. 26 (`250 Btu/lb`) × `2.324 kJ/kg per Btu/lb` (Scott & Reinhardt 2001, RMRS-RP-29, App. C p. 47) = `581.0 kJ/kg` | YES (opened) |
| `ROTHERMEL_QIG_B_KJ_KG` | `2594.0` | `kJ kg^-1` | L83 | Rothermel, R. C. (1972), INT-115, Eq. (12), p. 26 (`1,116 Btu/lb`) × `2.324 kJ/kg per Btu/lb` (Scott & Reinhardt 2001, App. C p. 47) = `2,593.6` (rounded `2,594.0 kJ/kg`) | YES (opened) |
| `ROTHERMEL_MX_DEFAULT` | `0.30` | fraction | L84 | Rothermel, R. C. (1972), INT-115, p. 27 (PDF p. 34: `0.30`, fiber saturation point of dead fuels); Scott & Burgan (2005), RMRS-GTR-153, p. 11 (`TU2/TU3 = 30%`) | YES (opened; US value) |
| `SCOTT_BURGAN_MX_TL6` | `0.25` | fraction | L85 | Scott, J. H. & Burgan, R. E. (2005), USDA FS RMRS-GTR-153, p. 62 (Model `TL6` Moderate Load Broadleaf Litter: `25%`) | YES (opened; US proxy) |
| `SCOTT_BURGAN_MX_TL8` | `0.35` | fraction | L86 | Scott, J. H. & Burgan, R. E. (2005), USDA FS RMRS-GTR-153, p. 64 (Model `TL8` Long-Needle Litter: `35%`) | YES (opened; US proxy) |
| `HEAT_CONTENT_LOW_KJ_KG` | `18000.0` | `kJ kg^-1` | L89 | Scott, J. H. & Reinhardt, E. D. (2001), USDA FS RMRS-RP-29, p. 21, Table 5 (p. 28), & p. 29 (`18,000 kJ/kg` nominal canopy heat yield) | YES (opened; non-Korean) |
| `HEAT_CONTENT_CENTRAL_KJ_KG` | `18608.0` | `kJ kg^-1` | L90 | Rothermel, R. C. (1991), INT-438, p. 8 (dry conifer needles) & Scott & Burgan (2005), RMRS-GTR-153, p. 3 (all timber/litter models): `8,000 Btu/lb × 2.326 = 18,608 kJ/kg` | YES (opened; non-Korean) |
| `HEAT_CONTENT_HIGH_KJ_KG` | `19500.0` | `kJ kg^-1` | L91 | Butler, B. W. (2014), *IJWF* 23(3):295–308, Table 2 footnote B (p. 302: `19.5 MJ/kg` = `19,500 kJ/kg`) | YES (opened; non-Korean) |
| `BYRAM_FLAME_COEFF` | `0.0775` | `m (kW/m)^-0.46` | L94 | SI conversion of `L = 0.45 I^0.46` (ft, `Btu/ft/s`) confirmed in Andrews & Rothermel (1982, INT-131, App. A Eq. 3 p. 12) & Rothermel (1991, INT-438, Eq. 2 p. 8); exact `0.45*0.3048*(3.4615)^-0.46 = 0.07748` (Byram 1959 book not opened directly) | YES (opened via USFS manuals) |
| `BYRAM_FLAME_EXP` | `0.46` | dimensionless | L95 | Andrews & Rothermel (1982, INT-131, Eq. 3 p. 12); Rothermel (1991, INT-438, Eq. 2 p. 8) | YES (opened via USFS manuals) |
| `THOMAS_FLAME_COEFF` | `0.0266` | `m (kW/m)^-(2/3)` | L96 | SI conversion of Thomas (1963) `L = 0.2 I^(2/3)` (ft, `Btu/ft/s`) confirmed in Rothermel (1991, INT-438, pp. 8 & 11: `1,000 Btu/ft/s -> 20 ft`); exact `0.2*0.3048*(3.4615)^(-2/3) = 0.02664` (Thomas 1963 original not opened) | YES (opened via Rothermel 1991) |
| `THOMAS_FLAME_EXP` | `2/3 (0.6667)` | dimensionless | L97 | Rothermel, R. C. (1991), INT-438, pp. 8 & 11 (quoting Thomas 1963 2/3 power law) | YES (opened via Rothermel 1991) |
| `VW_INIT_SCALE` | `0.01` | `1/100` | L100 | Scott, J. H. & Reinhardt, E. D. (2001), RMRS-RP-29, Eq. (11), p. 13 (quoting Van Wagner 1977; original 1977 PDF not opened) | YES (opened via SR 2001) |
| `VW_INIT_A` | `460.0` | `kJ kg^-1` | L101 | Scott, J. H. & Reinhardt, E. D. (2001), RMRS-RP-29, Eq. (11), p. 13 (quoting Van Wagner 1977) | YES (opened via SR 2001) |
| `VW_INIT_B` | `25.9` | `kJ kg^-1 %^-1` | L102 | Scott, J. H. & Reinhardt, E. D. (2001), RMRS-RP-29, Eq. (11), p. 13 (quoting Van Wagner 1977) | YES (opened via SR 2001) |
| `VW_INIT_EXP` | `1.5` | dimensionless | L103 | Scott, J. H. & Reinhardt, E. D. (2001), RMRS-RP-29, Eq. (11), p. 13 (quoting Van Wagner 1977) | YES (opened via SR 2001) |
| `VW_ACTIVE_MASS_FLOW_KG_M2_S` | `0.05` | `kg m^-2 s^-1` | L104 | Scott, J. H. & Reinhardt, E. D. (2001), RMRS-RP-29, Eqs. (13)–(14), p. 14 (`S = 0.05 kg m^-2 s^-1`, i.e. `R'_active = 3.0 / CBD` m/min, quoting Van Wagner 1977) | YES (opened via SR 2001) |
| `VW_CFB_TARGET_REMAIN` | `0.1` | dimensionless | L105 | Scott, J. H. & Reinhardt, E. D. (2001), RMRS-RP-29, Appendix A Eq. (26), p. 39 (`ln(0.1)` for `CFB = 0.9`, quoting Van Wagner 1993) | YES (opened via SR 2001) |
| `VW_CFB_SPAN_FRAC` | `0.9` | dimensionless | L106 | Scott, J. H. & Reinhardt, E. D. (2001), RMRS-RP-29, Appendix A Eq. (26), p. 39 (`0.9 * (R'_active - R'_initiation)`, quoting Van Wagner 1993) | YES (opened via SR 2001) |
| `FMC_FOLIAR_LOW_HAZARD_PCT` / `CENTRAL` / `HIGH_HAZARD` | `120.0` / `100.0` / `85.0` | `%` dry mass | L107–L109 | Scott, J. H. & Reinhardt, E. D. (2001), RMRS-RP-29, pp. 7, 13, Table 5 (p. 28), p. 29 (North American conifer range `85–120%`, nominal `100%`; Korean foliar moisture not opened) | YES (opened; non-Korean) |
| `SONG2026_NEEDLES_{A,B,CF}` | `1.893`, `-3.835`, `1.028` | allometric (`kg`) | L113–L115 | Song, J.-h. et al. (2026), *Forests* 17(5):549, Eq. (4) p. 5 & Table 3 p. 8 (Korean *Pinus densiflora* needles, `n = 67`, `R^2_adj = 0.917`) | YES (opened; Korean data) |
| `SONG2026_BR_0_05_{A,B,CF}` | `1.828`, `-4.086`, `1.054` | allometric (`kg`) | L116–L118 | Song, J.-h. et al. (2026), *Forests* 17(5):549, Table 3 p. 8 (Korean *P. densiflora* branches `0.0–0.5 cm`, `n = 67`, `R^2_adj = 0.845`) | YES (opened; Korean data) |
| `SONG2026_BR_05_10_{A,B,CF}` | `1.748`, `-4.043`, `1.056` | allometric (`kg`) | L119–L121 | Song, J.-h. et al. (2026), *Forests* 17(5):549, Table 3 p. 8 (Korean *P. densiflora* branches `0.5–1.0 cm`, `n = 67`, `R^2_adj = 0.827`) | YES (opened; Korean data) |
| `DEFAULT_FMC_LEVELS` | `(0.06, 0.10, 0.15)` | fraction | L124 | Scenario sensitivity grid (6%, 10%, 15% dead fine fuel moisture; not from a specific Korean weather record) | **UNSOURCED** |
| `REFERENCE_FMC` | `0.10` | fraction | L125 | Reference dead fine fuel moisture anchor for relative Rothermel moisture spread ratio | **UNSOURCED** |
| `ROADSIDE_THINNING_BUFFER_M` | `30.0` | `m` | L126 | None — hypothesized roadside fuel-break buffer width (no KFS/NIFoS official standard PDF opened) | **UNSOURCED** |
| `OSM_ROAD_HALF_WIDTH_M` & fallback | `15.0, 10.0, 7.5, 5.0` (fallback `5.0`) | `m` | L128–L145, L576 | None — assumed centerline-to-forest-edge half-widths by OpenStreetMap `highway` tag | **UNSOURCED** |
| `safe_separation_distance_m` (`tol_m`, `d_max_m`) | `0.005`, `5000.0` | `m` | L543–L544 | Numerical bisection convergence tolerance and upper search bracket (pure numerical parameters) | N/A (numerical solver) |
| `PINUS_DENSIFLORA.w_s_bounds_kg_m2` | `(0.765, 0.862, 1.099)` | `kg m^-2` | L205 | Won et al. (2006), RMRS-P-41, Table 8 (p. 315): Uiseong-gun `C-1 = 7.65`, `C-3 = 8.62`, `C-2 = 10.99 t/ha` | YES (opened; Korean field data) |
| `PINUS_DENSIFLORA.w_c_bounds_kg_m2` | `(0.639, 1.234, 2.276)` | `kg m^-2` | L206 | Derived from Song et al. (2026), *Forests* 17(5):549, Tables 1 & 3 (pp. 4, 8): needles + branches `<= 0.5 cm` (Bonghwa `0.639`, Natl. Mean `1.234`, Daegu `2.276 kg/m^2`); `<= 1.0 cm` gives `0.866–3.022 kg/m^2` | YES (derived from opened Korean data) |
| `PINUS_DENSIFLORA.cbh_bounds_m` | `(5.7, 3.8, 2.7)` | `m` | L208 | Won et al. (2006), RMRS-P-41, Table 8 (p. 315): Uiseong `C-1` overstory `5.7 m`, `C-3` overstory `3.8 m`, `C-3` middle-story `2.7 m` (within Song et al. 2026 Table 1 range `1.5–10.6 m`, mean `5.2 m`) | YES (opened; Korean field data) |
| `PINUS_DENSIFLORA.cbd_bounds_kg_m3` | `(0.094, 0.209, 0.429)` | `kg m^-3` | L209 | Derived via uniform-crown `w_c/(TH-CBH)` (Scott & Reinhardt 2001, p. 5) from Song et al. (2026), Tables 1 & 3 (Mungyeong `0.094`, Natl. Mean `0.209`, Daegu `0.429 kg/m^3`) | YES (derived from opened Korean data) |
| `PINUS_DENSIFLORA.moisture_of_extinction` | `0.35` | fraction | L211 | Scott & Burgan (2005), RMRS-GTR-153, Model `TL8` (p. 64: `35%`) | YES (opened; US proxy) |
| `PINUS_DENSIFLORA.spotting_multiplier` / `ros_stand_factor_bounds` | `1.25` / `(1.05, 1.15, 1.25)` | dimensionless | L213–L214 | None — unverified scenario behavioral multipliers (NOT used in Part 4c/4d physical tables) | **UNSOURCED** |
| `PINUS_DENSIFLORA_MANAGED.w_s_bounds_kg_m2` | `(0.765, 0.765, 0.862)` | `kg m^-2` | L231 | Won et al. (2006), Table 8 (p. 315) Uiseong `C-1`/`C-3` reused as surface proxy (Song et al. 2026 did not measure surface loads) | PROXY (opened Uiseong unmanaged `C-1/C-3`) |
| `PINUS_DENSIFLORA_MANAGED.w_c_bounds_kg_m2` | `(0.682, 0.934, 1.185)` | `kg m^-2` | L232 | Derived from Song et al. (2026), Section 2.1 p. 3 & Tables 1, 3 (pp. 4, 8) actively managed sites Yeongju (`0.682`), midpoint (`0.934`), Yangyang (`1.185 kg/m^2`, `<= 0.5 cm`) | YES (derived from opened Korean data) |
| `PINUS_DENSIFLORA_MANAGED.cbh_bounds_m` | `(8.8, 6.9, 5.0)` | `m` | L234 | Song et al. (2026), Table 1 (p. 4): actively managed sites Yangyang (`8.8 m`), midpoint (`6.9 m`), Yeongju (`5.0 m`) | YES (opened; Korean field data) |
| `PINUS_DENSIFLORA_MANAGED.cbd_bounds_kg_m3` | `(0.139, 0.151, 0.162)` | `kg m^-3` | L235 | Derived via `w_c/(TH-CBH)` from Song et al. (2026), Tables 1 & 3: Yeongju (`0.139`), midpoint (`0.151`), Yangyang (`0.162 kg/m^3`) | YES (derived from opened Korean data) |
| `PINUS_DENSIFLORA_MANAGED.moisture_of_extinction` | `0.35` | fraction | L237 | Scott & Burgan (2005), Model `TL8` (p. 64: `35%`) | YES (opened; US proxy) |
| `PINUS_DENSIFLORA_MANAGED.spotting_multiplier` / `ros_stand_factor_bounds` | `1.0` / `(0.9, 1.0, 1.1)` | dimensionless | L239–L240 | None — unverified scenario behavioral multipliers (NOT used in Part 4c/4d physical tables) | **UNSOURCED** |
| `MIXED_STAND.w_s_bounds_kg_m2` | `(0.734, 0.917, 1.1)` | `kg m^-2` | L257 | Central `0.917 kg/m^2` from Won et al. (2006), Table 8 (p. 315: Uiseong `M = 9.17 t/ha`); `±20%` low/high (`0.734, 1.100`) not in Won 2006 (mean only) | CENTRAL YES (opened Korea); low/high **UNSOURCED** |
| `MIXED_STAND.w_c_bounds_kg_m2` | `(0.32, 0.617, 1.138)` | `kg m^-2` | L258 | 50% conifer-fraction scaling of Song et al. (2026) *P. densiflora* `w_c` (no Korean mixed-stand crown measurement opened) | **UNSOURCED** |
| `MIXED_STAND.cbh_bounds_m` | `(3.5, 2.95, 2.4)` | `m` | L260 | Won et al. (2006), Table 8 (p. 315): Uiseong `M` overstory `3.5 m`, middle-story `2.4 m`; central midpoint `2.95 m` | YES (opened; Korean field data) |
| `MIXED_STAND.cbd_bounds_kg_m3` | `(0.047, 0.105, 0.215)` | `kg m^-3` | L261 | 50% conifer-fraction scaling of Song et al. (2026) *P. densiflora* `CBD` | **UNSOURCED** |
| `MIXED_STAND.moisture_of_extinction` | `0.30` | fraction | L263 | Rothermel (1972), INT-115, p. 27 (`0.30`); Scott & Burgan (2005), `TU2/TU3` p. 11 (`0.30`) | YES (opened; US proxy) |
| `MIXED_STAND.spotting_multiplier` / `ros_stand_factor_bounds` | `1.0` / `(0.9, 1.0, 1.1)` | dimensionless | L265–L266 | None — unverified scenario behavioral multipliers (NOT used in Part 4c/4d physical tables) | **UNSOURCED** |
| `QUERCUS_BROADLEAF.w_s_bounds_kg_m2` | `(0.538, 1.101, 1.491)` | `kg m^-2` | L283 | Central `1.101 kg/m^2` from Won et al. (2006), p. 314 & Table 8 p. 315 (`D = 11.01 t/ha`; note p. 305 abstract print typo `1.01 t/ha`); Low `0.538` (`TL6` p. 62) & High `1.491` (`TL9` p. 65) from Scott & Burgan (2005) | YES (opened: central Korea; low/high US `TL6/TL9`) |
| `QUERCUS_BROADLEAF.w_c_bounds_kg_m2` | `(0.0, 0.0, 0.0)` | `kg m^-2` | L284 | Modeling assumption (`w_c = 0.0`, `can_crown = False`: leafless / surface-fire dominated spring deciduous) | **UNSOURCED** |
| `QUERCUS_BROADLEAF.cbh_bounds_m` | `(3.9, 3.05, 2.2)` | `m` | L286 | Won et al. (2006), Table 8 (p. 315): Uiseong `D` overstory `3.9 m`, middle-story `2.2 m`; midpoint `3.05 m` (unused while `can_crown = False`) | YES (opened; Korean field data) |
| `QUERCUS_BROADLEAF.cbd_bounds_kg_m3` | `(0.0, 0.0, 0.0)` | `kg m^-3` | L287 | Modeling assumption (`CBD = 0.0`) | **UNSOURCED** |
| `QUERCUS_BROADLEAF.moisture_of_extinction` | `0.25` | fraction | L289 | Scott & Burgan (2005), RMRS-GTR-153, Model `TL6` broadleaf litter (p. 62: `25%`; note `TL9` p. 65 is `35%`) | YES (opened; US proxy) |
| `QUERCUS_BROADLEAF.spotting_multiplier` / `ros_stand_factor_bounds` | `0.65` / `(0.62, 0.72, 0.82)` | dimensionless | L291–L292 | None — unverified scenario behavioral multipliers (NOT used in Part 4c/4d physical tables) | **UNSOURCED** |
| `THINNED_CORRIDOR.w_s_bounds_kg_m2` | `(0.383, 0.431, 0.55)` | `kg m^-2` | L308 | Hypothesized `-50%` surface reduction of Won et al. (2006) Uiseong pine `C-1/C-3/C-2` (no Korean thinning fuel-load PDF opened) | **UNSOURCED** |
| `THINNED_CORRIDOR.w_c_bounds_kg_m2` | `(0.0, 0.0, 0.0)` | `kg m^-2` | L309 | Hypothesized crown-isolation target (`w_c = 0.0`, `can_crown = False`; contrast opened `PINUS_DENSIFLORA_MANAGED`) | **UNSOURCED** |
| `THINNED_CORRIDOR.cbh_bounds_m` | `(7.0, 6.0, 6.0)` | `m` | L311 | Hypothesized `>= 6.0 m` pruning target (compare opened Song et al. 2026 managed pine `5.0–8.8 m`) | **UNSOURCED** |
| `THINNED_CORRIDOR.cbd_bounds_kg_m3` | `(0.0, 0.0, 0.0)` | `kg m^-3` | L312 | Hypothesized crown-isolation target (`CBD = 0.0`) | **UNSOURCED** |
| `THINNED_CORRIDOR.moisture_of_extinction` | `0.30` | fraction | L314 | Rothermel (1972), INT-115, p. 27 (`0.30`) | YES (opened; US default) |
| `THINNED_CORRIDOR.spotting_multiplier` / `ros_stand_factor_bounds` | `0.5` / `(0.45, 0.55, 0.65)` | dimensionless | L316–L317 | None — unverified scenario behavioral multipliers (NOT used in Part 4c/4d physical tables) | **UNSOURCED** |

---

## Part 4b: Citation Audit Summary

Full source-by-source verification (retrieval URLs, uncommitted local files under `sources/`, SHA-256 checksums, exact pages/tables/equations confirmed, and list of unopened papers) is maintained in [`REFERENCES_CHECK.md`](REFERENCES_CHECK.md). Key findings from opening the primary PDFs:

1. **Uiseong-gun Measured Surface Fuel Loads & Won et al. (2006) Abstract Typo:** Opening `sources/won_2006_uiseong_rmrs_p041.pdf` (Won, Koo, Lee, & Lee 2006, USDA FS RMRS-P-41, pp. 305–319) showed two critical discrepancies against the pre-correction draft: (a) actual Uiseong-gun *Pinus densiflora* surface fuel loads in Table 8 (p. 315) are **`0.765–1.099 kg/m^2`** (`7.65–10.99 t/ha`, NOT `1.2–1.8 kg/m^2`), and (b) the p. 305 Abstract contains a print typo (`1.01 t/ha` for broadleaf `D`), whereas p. 314 text, Table 6 row 9 (`11.0 t/ha`), and Table 8 p. 315 confirm **`11.01 t/ha` (`1.101 kg/m^2`)**—the highest surface load of all five Uiseong classes.
2. **Korean *Pinus densiflora* Crown Fuels from Song et al. (2026):** Replaced vague Korean fuel citations (`Kim et al. 2011, 2012`, wrong-journal `Jang et al. 2011`, unopened `Kim et al. 2020`) with opened **Song, Jang, Lee, Lee, Im, Lee, & Kim (2026), *Forests* 17(5):549** (`n = 67` trees across 7 Korean sites). Notably, Song et al. (2026) Table 1 shows that **actively managed** Korean pine stands (`Yeongju`, `Yangyang`) raise `CBH` (`5.0–8.8 m`) and lower stand density (`675–754 trees/ha`) while **still carrying `0.682–1.185 kg/m^2` of fine crown fuel (`<= 0.5 cm`)**—directly contradicting any unverified assumption that thinning sets `w_c = 0`.
3. **What Remains Non-Korean or `UNSOURCED`:** Consistent with Song Jae-hak's review critique, only *P. densiflora* crown biomass/CBH (Song et al. 2026) and Uiseong surface loads/CBH (Won et al. 2006) come from opened Korean field data. Heat content (`18,000–19,500 kJ/kg`), `M_x` (`0.25–0.35`), foliar moisture (`85–120%`), flame temperature (`1078–1400 K`), and direct-attack intensity (`3,461.5 kW/m`) come from opened USDA FS / IJWF sources; mixed-stand crown load/CBD, broadleaf non-crowning, thinning target reductions, `Q_VAN_CRIT_KW_M2 = 12.0`, `DEFAULT_RECEIVER_HEIGHT_M = 1.5`, `OSM_ROAD_HALF_WIDTH_M`, and stand ROS/spotting multipliers are all explicitly marked **`UNSOURCED`**.

---

## Part 4c: Stand-Type Sensitivity Tables (`L_f`, Radiant Flux at `10 / 30 / 100 m`, and `D_safe`)

All tables in Part 4c disable `UNSOURCED` stand ROS multipliers (`apply_unsourced_stand_ros_factor=False`), scaling input spread rate `R_ref` solely by the opened Rothermel (1972, Eqs. 12, 29, 52) dead-fuel moisture ratio `(eta_M(FMC)/Q_ig(FMC)) / (eta_M(0.10)/Q_ig(0.10))` across `FMC ∈ {6%, 10%, 15%}`. Three physically anchored reference spread rates are evaluated: `R_ref = 0.15 m/s` (moderate surface fire), `0.50 m/s` (vigorous head fire / low-end crown fire), and `1.00 m/s` (extreme wind-driven run, matching Butler 2010/2014 ICFME `0.5–1.0 m/s`).

### Table C.1: Stand-Type × Fuel-Bound × Dead-FMC Sensitivity (`R_ref = 0.50 m/s`, `T_f = 1200 K`, `eps = 1.0`, `W = 20 m` [Butler 2014 Table 1])

*(For crowning cells, `L_f` and `D_safe` are shown as `Byram / Thomas` where `Byram = 0.0775 I_B^0.46` and `Thomas = 0.0266 I_B^(2/3)`. Radiant fluxes `q(10/30/100 m)` use Byram `L_f` on the left and Thomas `L_f` in parentheses when crowning occurs.)*

| Stand Class (Provenance Flag) | Bound | FMC | `R_eff` (m/s) | `w_eff` (kg/m²) | `CFB` | `I_B` (kW/m) | `L_f` Byr / Tho (m) | `q(10 m)` (kW/m²) | `q(30 m)` (kW/m²) | `q(100 m)` (kW/m²) | `D_safe(7 kW/m²)` Byr / Tho (m) |
|---|---|---:|---:|---:|---:|---:|---|---:|---:|---:|---|
| `PINUS_DENSIFLORA` (KR `w_s,w_c,CBH,CBD`) | `low` | 6% | 0.660 | 1.386 | 0.97 | 16,466 | 6.74 / 17.22 | 29.1 (44.9) | 5.15 (11.61) | 0.50 (1.26) | 25.3 / 40.3 |
| `PINUS_DENSIFLORA` (KR `w_s,w_c,CBH,CBD`) | `low` | 15% | 0.401 | 1.264 | 0.78 | 9,135 | 5.14 / 11.62 | 23.5 (39.9) | 3.96 (8.49) | 0.38 (0.86) | 21.9 / 33.4 |
| `PINUS_DENSIFLORA` (KR `w_s,w_c,CBH,CBD`) | `central` | 6% | 0.660 | 2.096 | 1.00 | 25,738 | 8.28 / 23.19 | 33.5 (46.9) | 6.26 (14.06) | 0.61 (1.68) | 28.2 / 46.2 |
| `PINUS_DENSIFLORA` (KR `w_s,w_c,CBH,CBD`) | `central` | 10% | 0.500 | 2.094 | 1.00 | 19,487 | 7.29 / 19.26 | 30.8 (45.8) | 5.55 (12.55) | 0.54 (1.41) | 26.4 / 42.5 |
| `PINUS_DENSIFLORA` (KR `w_s,w_c,CBH,CBD`) | `central` | 15% | 0.401 | 2.089 | 0.99 | 15,603 | 6.58 / 16.61 | 28.6 (44.5) | 5.03 (11.31) | 0.49 (1.22) | 25.0 / 39.7 |
| `PINUS_DENSIFLORA` (KR `w_s,w_c,CBH,CBD`) | `high` | 6% | 0.660 | 3.375 | 1.00 | 43,434 | 10.54 / 32.87 | 38.2 (48.0) | 7.79 (16.53) | 0.78 (2.30) | 31.8 / 53.5 |
| `PINUS_DENSIFLORA` (KR `w_s,w_c,CBH,CBD`) | `high` | 15% | 0.401 | 3.375 | 1.00 | 26,420 | 8.38 / 23.60 | 33.7 (47.0) | 6.33 (14.20) | 0.62 (1.70) | 28.4 / 46.5 |
| `PINUS_DENSIFLORA_MANAGED` (KR Song 2026) | `low` | 6% | 0.660 | 1.447 | 1.00 | 17,189 | 6.88 / 17.72 | 29.5 (45.1) | 5.25 (11.85) | 0.51 (1.30) | 25.6 / 40.9 |
| `PINUS_DENSIFLORA_MANAGED` (KR Song 2026) | `low` | 15% | 0.401 | 0.765 | 0.00 | 5,528 | 4.08 | 19.1 | 3.15 | 0.30 | 19.2 |
| `PINUS_DENSIFLORA_MANAGED` (KR Song 2026) | `central` | 6% | 0.660 | 1.699 | 1.00 | 20,864 | 7.52 / 20.16 | 31.5 (46.1) | 5.71 (12.92) | 0.56 (1.47) | 26.8 / 43.4 |
| `PINUS_DENSIFLORA_MANAGED` (KR Song 2026) | `central` | 10% | 0.500 | 1.697 | 1.00 | 15,791 | 6.62 / 16.74 | 28.7 (44.6) | 5.06 (11.37) | 0.49 (1.23) | 25.1 / 39.8 |
| `PINUS_DENSIFLORA_MANAGED` (KR Song 2026) | `central` | 15% | 0.401 | 1.684 | 0.98 | 12,576 | 5.96 / 14.39 | 26.5 (42.9) | 4.57 (10.13) | 0.44 (1.06) | 23.7 / 37.1 |
| `PINUS_DENSIFLORA_MANAGED` (KR Song 2026) | `high` | 6% | 0.660 | 2.046 | 1.00 | 26,324 | 8.37 / 23.54 | 33.7 (47.0) | 6.32 (14.18) | 0.62 (1.70) | 28.3 / 46.5 |
| `PINUS_DENSIFLORA_MANAGED` (KR Song 2026) | `high` | 15% | 0.401 | 2.016 | 0.97 | 15,783 | 6.61 / 16.74 | 28.7 (44.6) | 5.06 (11.37) | 0.49 (1.23) | 25.1 / 39.8 |
| `MIXED_STAND` (KR `w_s,CBH`; `w_c,CBD` **UNSOURCED**) | `low` | 6% | 0.654 | 0.980 | 0.77 | 11,538 | 5.73 / 13.58 | 25.7 (42.2) | 4.40 (9.67) | 0.43 (1.00) | 23.2 / 36.1 |
| `MIXED_STAND` (KR `w_s,CBH`; `w_c,CBD` **UNSOURCED**) | `low` | 15% | 0.409 | 0.912 | 0.56 | 6,718 | 4.47 / 9.47 | 20.7 (36.2) | 3.45 (7.08) | 0.33 (0.70) | 20.2 / 30.2 |
| `MIXED_STAND` (KR `w_s,CBH`; `w_c,CBD` **UNSOURCED**) | `central` | 6% | 0.654 | 1.518 | 0.97 | 18,470 | 7.11 / 18.59 | 30.3 (45.5) | 5.42 (12.25) | 0.53 (1.36) | 26.0 / 41.8 |
| `MIXED_STAND` (KR `w_s,CBH`; `w_c,CBD` **UNSOURCED**) | `central` | 10% | 0.500 | 1.493 | 0.93 | 13,887 | 6.24 / 15.37 | 27.5 (43.7) | 4.78 (10.67) | 0.46 (1.13) | 24.3 / 38.3 |
| `MIXED_STAND` (KR `w_s,CBH`; `w_c,CBD` **UNSOURCED**) | `central` | 15% | 0.409 | 1.463 | 0.88 | 11,141 | 5.63 / 13.27 | 25.3 (41.9) | 4.33 (9.49) | 0.42 (0.98) | 23.0 / 35.7 |
| `MIXED_STAND` (KR `w_s,CBH`; `w_c,CBD` **UNSOURCED**) | `high` | 6% | 0.654 | 2.237 | 1.00 | 28,537 | 8.69 / 24.84 | 34.5 (47.2) | 6.54 (14.60) | 0.64 (1.79) | 28.9 / 47.6 |
| `MIXED_STAND` (KR `w_s,CBH`; `w_c,CBD` **UNSOURCED**) | `high` | 15% | 0.409 | 2.228 | 0.99 | 17,783 | 6.99 / 18.12 | 29.9 (45.3) | 5.33 (12.04) | 0.52 (1.33) | 25.8 / 41.3 |
| `QUERCUS_BROADLEAF` (KR `w_s`; `w_c=0` **UNSOURCED**) | `low` | 6% | 0.640 | 0.538 | 0.00 | 6,197 | 4.30 | 20.0 | 3.32 | 0.32 | 19.8 |
| `QUERCUS_BROADLEAF` (KR `w_s`; `w_c=0` **UNSOURCED**) | `low` | 15% | 0.409 | 0.538 | 0.00 | 3,961 | 3.50 | 16.5 | 2.71 | 0.26 | 17.6 |
| `QUERCUS_BROADLEAF` (KR `w_s`; `w_c=0` **UNSOURCED**) | `central` | 6% | 0.640 | 1.101 | 0.00 | 13,110 | 6.07 | 26.9 | 4.66 | 0.45 | 24.0 |
| `QUERCUS_BROADLEAF` (KR `w_s`; `w_c=0` **UNSOURCED**) | `central` | 10% | 0.500 | 1.101 | 0.00 | 10,244 | 5.42 | 24.5 | 4.17 | 0.40 | 22.5 |
| `QUERCUS_BROADLEAF` (KR `w_s`; `w_c=0` **UNSOURCED**) | `central` | 15% | 0.409 | 1.101 | 0.00 | 8,379 | 4.94 | 22.7 | 3.81 | 0.37 | 21.4 |
| `QUERCUS_BROADLEAF` (KR `w_s`; `w_c=0` **UNSOURCED**) | `high` | 6% | 0.640 | 1.491 | 0.00 | 18,605 | 7.13 | 30.3 | 5.44 | 0.53 | 26.1 |
| `QUERCUS_BROADLEAF` (KR `w_s`; `w_c=0` **UNSOURCED**) | `high` | 15% | 0.409 | 1.491 | 0.00 | 11,891 | 5.81 | 25.9 | 4.46 | 0.43 | 23.4 |
| `THINNED_CORRIDOR` (**UNSOURCED** target) | `low` | 6% | 0.654 | 0.383 | 0.00 | 4,509 | 3.72 | 17.5 | 2.88 | 0.28 | 18.2 |
| `THINNED_CORRIDOR` (**UNSOURCED** target) | `low` | 15% | 0.409 | 0.383 | 0.00 | 2,822 | 3.00 | 14.2 | 2.32 | 0.22 | 16.0 |
| `THINNED_CORRIDOR` (**UNSOURCED** target) | `central` | 6% | 0.654 | 0.431 | 0.00 | 5,246 | 3.98 | 18.7 | 3.08 | 0.30 | 19.0 |
| `THINNED_CORRIDOR` (**UNSOURCED** target) | `central` | 10% | 0.500 | 0.431 | 0.00 | 4,010 | 3.52 | 16.6 | 2.73 | 0.26 | 17.7 |
| `THINNED_CORRIDOR` (**UNSOURCED** target) | `central` | 15% | 0.409 | 0.431 | 0.00 | 3,283 | 3.21 | 15.2 | 2.49 | 0.24 | 16.7 |
| `THINNED_CORRIDOR` (**UNSOURCED** target) | `high` | 6% | 0.654 | 0.550 | 0.00 | 7,015 | 4.55 | 21.1 | 3.52 | 0.34 | 20.5 |
| `THINNED_CORRIDOR` (**UNSOURCED** target) | `high` | 15% | 0.409 | 0.550 | 0.00 | 4,390 | 3.67 | 17.3 | 2.84 | 0.27 | 18.1 |

### Table C.2: Spread-Rate Regime Sweep (`R_ref ∈ {0.15, 0.50, 1.00} m/s`, Dry Spring `FMC = 6%`, `T_f = 1200 K`, `W = 20 m`)

| Stand Class | `R_ref` (m/s) | `I_B` Low / Cent / High (kW/m) | `L_f` Byram Low / Cent / High (m) | `L_f` Thomas (if crown) (m) | `q(10 m)` Low–High (kW/m²) | `q(30 m)` Low–High (kW/m²) | `q(100 m)` Low–High (kW/m²) | `D_safe(7 kW/m²)` Byram Low–High (m) | `D_safe` Thomas High (m) |
|---|---:|---|---|---|---|---|---|---|---|
| `PINUS_DENSIFLORA` | 0.15 | 2,726 / 7,045 / 12,966 | 2.95 / 4.56 / 6.04 | 2.9 / 9.8 / 14.7 | 14.0–26.8 | 2.28–4.63 | 0.22–0.45 | 15.9–23.9 | 37.4 |
| `PINUS_DENSIFLORA` | 0.50 | 16,466 / 25,738 / 43,434 | 6.74 / 8.28 / 10.54 | 17.2 / 23.2 / 32.9 | 29.1–38.2 | 5.15–7.79 | 0.50–0.78 | 25.3–31.8 | 53.5 |
| `PINUS_DENSIFLORA` | 1.00 | 33,355 / 51,480 / 86,867 | 9.33 / 11.39 / 14.49 | 27.6 / 36.8 / 52.2 | 35.9–43.0 | 6.98–10.19 | 0.69–1.07 | 30.0–37.2 | 63.6 |
| `PINUS_DENSIFLORA_MANAGED` | 0.15 | 2,726 / 2,818 / 6,600 | 2.95 / 2.99 / 4.43 | 2.9 / 3.0 / 9.4 | 14.0–20.6 | 2.28–3.42 | 0.22–0.33 | 15.9–20.1 | 30.0 |
| `PINUS_DENSIFLORA_MANAGED` | 0.50 | 17,189 / 20,864 / 26,324 | 6.88 / 7.52 / 8.37 | 17.7 / 20.2 / 23.5 | 29.5–33.7 | 5.25–6.32 | 0.51–0.62 | 25.6–28.3 | 46.5 |
| `PINUS_DENSIFLORA_MANAGED` | 1.00 | 34,379 / 41,729 / 52,686 | 9.46 / 10.34 / 11.52 | 28.1 / 32.0 / 37.4 | 36.2–39.7 | 7.07–8.42 | 0.70–0.85 | 30.2–33.3 | 56.3 |
| `MIXED_STAND` | 0.15 | 2,835 / 4,664 / 8,037 | 3.00 / 3.78 / 4.85 | 5.3 / 7.4 / 10.7 | 14.3–22.3 | 2.33–3.74 | 0.22–0.36 | 16.1–21.2 | 32.1 |
| `MIXED_STAND` | 0.50 | 11,538 / 18,470 / 28,537 | 5.73 / 7.11 / 8.69 | 13.6 / 18.6 / 24.8 | 25.7–34.5 | 4.40–6.54 | 0.43–0.64 | 23.2–28.9 | 47.6 |
| `MIXED_STAND` | 1.00 | 24,514 / 37,332 / 57,088 | 8.10 / 9.83 / 11.95 | 22.4 / 29.7 / 39.4 | 33.0–40.3 | 6.13–8.69 | 0.60–0.88 | 27.9–33.9 | 57.5 |
| `QUERCUS_BROADLEAF` | 0.15 | 1,859 / 3,933 / 5,581 | 2.47 / 3.49 / 4.10 | — (surface) | 11.8–19.2 | 1.92–3.17 | 0.18–0.30 | 14.2–19.3 | — |
| `QUERCUS_BROADLEAF` | 0.50 | 6,197 / 13,110 / 18,605 | 4.30 / 6.07 / 7.13 | — (surface) | 20.0–30.3 | 3.32–5.44 | 0.32–0.53 | 19.8–26.1 | — |
| `QUERCUS_BROADLEAF` | 1.00 | 12,394 / 26,220 / 37,210 | 5.92 / 8.35 / 9.81 | — (surface) | 26.3–36.9 | 4.54–7.31 | 0.44–0.73 | 23.6–30.7 | — |
| `THINNED_CORRIDOR` | 0.15 | 1,353 / 1,574 / 2,104 | 2.14 / 2.29 / 2.62 | — (surface) | 10.2–12.5 | 1.66–2.03 | 0.16–0.19 | 13.0–14.8 | — |
| `THINNED_CORRIDOR` | 0.50 | 4,509 / 5,246 / 7,015 | 3.72 / 3.98 / 4.55 | — (surface) | 17.5–21.1 | 2.88–3.52 | 0.28–0.34 | 18.2–20.5 | — |
| `THINNED_CORRIDOR` | 1.00 | 9,018 / 10,491 / 14,030 | 5.11 / 5.48 / 6.27 | — (surface) | 23.3–27.6 | 3.94–4.80 | 0.38–0.47 | 21.8–24.4 | — |

### Table C.3: Flame Temperature (`T_f ∈ {1078, 1200, 1400} K`) × Front-Width Geometry (`W ∈ {20 m, 3.5·L_f, 375 m}`) Sensitivity (`FMC = 6%`, `R_ref = 0.50 m/s`, Central Fuel Bounds)

*(Directly addresses Song Jae-hak's critique that flame temperature and fire-front geometry dominate radiative safe separation distance. For `PINUS_DENSIFLORA` and `MIXED_STAND`, both Byram surface `L_f` and Thomas crown `L_f` are shown.)*

| Stand Class (Flame Law) | `L_f` (m) | Front Width `W` | `q(10 m)` @ 1078 / 1200 / 1400 K (kW/m²) | `q(30 m)` @ 1078 / 1200 / 1400 K (kW/m²) | `q(100 m)` @ 1078 / 1200 / 1400 K (kW/m²) | `D_safe(7 kW/m²)` @ 1078 / 1200 / 1400 K (m) |
|---|---:|---|---|---|---|---|
| `PINUS_DENSIFLORA` (Byram) | 8.28 | `20 m` (Butler 2014) | 21.8 / 33.5 / 62.0 | 4.07 / 6.26 / 11.59 | 0.40 / 0.61 / 1.14 | **22.1 / 28.2 / 39.4** |
| `PINUS_DENSIFLORA` (Byram) | 8.28 | `3.5·L_f` (4× fit) | 24.5 / 37.7 / 69.8 | 5.52 / 8.48 / 15.71 | 0.58 / 0.88 / 1.64 | **26.0 / 33.5 / 47.1** |
| `PINUS_DENSIFLORA` (Byram) | 8.28 | `375 m` (wide line) | 27.2 / 41.7 / 77.3 | 10.34 / 15.87 / 29.41 | 3.01 / 4.63 / 8.58 | **44.6 / 68.1 / 119.4** |
| `PINUS_DENSIFLORA` (Thomas crown) | 23.19 | `20 m` (Butler 2014) | 30.5 / 46.9 / 86.9 | 9.16 / 14.06 / 26.05 | 1.09 / 1.68 / 3.10 | **35.7 / 46.2 / 65.1** |
| `PINUS_DENSIFLORA` (Thomas crown) | 23.19 | `3.5·L_f` (4× fit) | 40.0 / 61.4 / 113.7 | 21.55 / 33.08 / 61.29 | 4.04 / 6.20 / 11.48 | **72.2 / 93.3 / 131.4** |
| `PINUS_DENSIFLORA` (Thomas crown) | 23.19 | `375 m` (wide line) | 40.4 / 62.1 / 115.0 | 24.29 / 37.30 / 69.11 | 8.27 / 12.70 / 23.52 | **116.2 / 165.2 / 254.5** |
| `PINUS_DENSIFLORA_MANAGED` (Byram) | 7.52 | `20 m` (Butler 2014) | 20.5 / 31.5 / 58.3 | 3.72 / 5.71 / 10.59 | 0.36 / 0.56 / 1.03 | **21.0 / 26.8 / 37.5** |
| `PINUS_DENSIFLORA_MANAGED` (Byram) | 7.52 | `3.5·L_f` (4× fit) | 22.5 / 34.5 / 63.9 | 4.68 / 7.18 / 13.31 | 0.48 / 0.73 / 1.35 | **23.7 / 30.4 / 42.8** |
| `PINUS_DENSIFLORA_MANAGED` (Byram) | 7.52 | `375 m` (wide line) | 25.4 / 39.0 / 72.3 | 9.43 / 14.48 / 26.82 | 2.74 / 4.20 / 7.79 | **40.6 / 62.1 / 109.9** |
| `PINUS_DENSIFLORA_MANAGED` (Thomas crown) | 20.16 | `20 m` (Butler 2014) | 30.0 / 46.1 / 85.4 | 8.42 / 12.92 / 23.94 | 0.96 / 1.47 / 2.72 | **33.7 / 43.4 / 61.0** |
| `PINUS_DENSIFLORA_MANAGED` (Thomas crown) | 20.16 | `3.5·L_f` (4× fit) | 38.8 / 59.6 / 110.4 | 18.87 / 28.97 / 53.68 | 3.14 / 4.83 / 8.94 | **62.8 / 81.1 / 114.3** |
| `PINUS_DENSIFLORA_MANAGED` (Thomas crown) | 20.16 | `375 m` (wide line) | 39.4 / 60.5 / 112.1 | 22.09 / 33.92 / 62.84 | 7.23 / 11.10 / 20.57 | **103.0 / 148.4 / 232.4** |
| `MIXED_STAND` (Byram) | 7.11 | `20 m` (Butler 2014) | 19.7 / 30.3 / 56.0 | 3.53 / 5.42 / 10.04 | 0.34 / 0.53 / 0.98 | **20.4 / 26.0 / 36.4** |
| `MIXED_STAND` (Byram) | 7.11 | `3.5·L_f` (4× fit) | 21.3 / 32.7 / 60.5 | 4.24 / 6.51 / 12.06 | 0.43 / 0.65 / 1.21 | **22.4 / 28.8 / 40.4** |
| `MIXED_STAND` (Byram) | 7.11 | `375 m` (wide line) | 24.4 / 37.5 / 69.4 | 8.93 / 13.72 / 25.42 | 2.59 / 3.98 / 7.37 | **38.4 / 58.8 / 104.6** |
| `MIXED_STAND` (Thomas crown) | 18.59 | `20 m` (Butler 2014) | 29.6 / 45.5 / 84.3 | 7.98 / 12.25 / 22.69 | 0.88 / 1.36 / 2.52 | **32.5 / 41.8 / 58.6** |
| `MIXED_STAND` (Thomas crown) | 18.59 | `3.5·L_f` (4× fit) | 38.0 / 58.3 / 108.1 | 17.33 / 26.61 / 49.30 | 2.71 / 4.16 / 7.71 | **57.9 / 74.8 / 105.4** |
| `MIXED_STAND` (Thomas crown) | 18.59 | `375 m` (wide line) | 38.7 / 59.5 / 110.1 | 20.82 / 31.97 / 59.23 | 6.68 / 10.26 / 19.02 | **95.9 / 139.2 / 220.1** |
| `QUERCUS_BROADLEAF` (Byram surface) | 6.07 | `20 m` (Butler 2014) | 17.5 / 26.9 / 49.8 | 3.03 / 4.66 / 8.63 | 0.29 / 0.45 / 0.84 | **18.7 / 24.0 / 33.6** |
| `QUERCUS_BROADLEAF` (Byram surface) | 6.07 | `3.5·L_f` (4× fit) | 17.9 / 27.5 / 51.0 | 3.20 / 4.91 / 9.09 | 0.31 / 0.48 / 0.89 | **19.2 / 24.6 / 34.6** |
| `QUERCUS_BROADLEAF` (Byram surface) | 6.07 | `375 m` (wide line) | 21.6 / 33.2 / 61.4 | 7.67 / 11.77 / 21.81 | 2.21 / 3.40 / 6.29 | **32.9 / 50.5 / 90.9** |
| `THINNED_CORRIDOR` (Byram surface) | 3.98 | `20 m` (Butler 2014) | 12.2 / 18.7 / 34.6 | 2.01 / 3.08 / 5.71 | 0.19 / 0.30 / 0.55 | **14.6 / 19.0 / 26.9** |
| `THINNED_CORRIDOR` (Byram surface) | 3.98 | `3.5·L_f` (4× fit) | 10.2 / 15.6 / 29.0 | 1.45 / 2.22 / 4.12 | 0.13 / 0.21 / 0.38 | **12.6 / 16.2 / 22.7** |
| `THINNED_CORRIDOR` (Byram surface) | 3.98 | `375 m` (wide line) | 14.9 / 22.9 / 42.4 | 5.06 / 7.78 / 14.41 | 1.45 / 2.23 / 4.13 | **21.7 / 33.3 / 61.2** |

### Table C.4: Solid-Flame Radiative Benchmark (`T_f = 1200 K`, `eps = 1.0`, `E = 117.58 kW/m²`, `q_crit = 7.0 kW/m²`)

| Reference `L_f` (m) | Butler & Cohen `4·L_f` (m) | `W = 20 m` `D_safe` (`D/L_f`) | `W = 3.5·L_f` `D_safe` (`D/L_f`, rel. err vs `4·L_f`) | `W = 375 m` `D_safe` (`D/L_f`) | `q(10 / 30 / 100 m)` at `W = 20 m` (kW/m²) |
|---:|---:|---|---|---|---|
| 2.0 | 8.0 | 12.40 m (`6.20×`) | 8.12 m (`4.06×`, `1.45%`) | 16.74 m (`8.37×`) | 9.53 / 1.55 / 0.15 |
| 5.0 | 20.0 | 21.56 m (`4.31×`) | 20.31 m (`4.06×`, `1.54%`) | 41.70 m (`8.34×`) | 22.90 / 3.85 / 0.37 |
| 10.0 | 40.0 | 31.03 m (`3.10×`) | 40.41 m (`4.04×`, `1.01%`) | 81.25 m (`8.12×`) | 37.23 / 7.44 / 0.74 |
| 20.0 | 80.0 | 43.22 m (`2.16×`) | 80.50 m (`4.03×`, `0.63%`) | 147.50 m (`7.38×`) | 46.04 / 12.86 / 1.46 |

---

## Part 4d: Comparison with Published Field-Measured Flame Lengths and Radiant Heat Fluxes (`Model / Measured` Ratios)

Every field measurement below was read directly from an opened PDF in `sources/` (see `REFERENCES_CHECK.md`). Where Butler (2014) summarizes an external study whose original PDF was not opened (Morandini et al. 2006; Butler et al. 2004; historical case studies in Table 2), that secondary provenance is stated explicitly.

### Table D.1: Frankman et al. (2013, *IJWF* 22(2):157–167, Table 2, Opened) — 12 Field Burns (Surface, Brush, Crown)

Model intensity uses measured consumed fuel `w` and spread rate `R` with central `H = 18,608 kJ/kg` (varying `H ∈ [18,000, 19,500]` shifts `L_Byram` by `-1.5% / +2.2%` and `L_Thomas` by `-2.2% / +3.2%`). Sensors in Frankman et al. (2013, p. C) were engulfed by the flame front, so peak measured irradiance `q_rad,meas` directly tests model flame emissive power `E = eps · sigma · T_f^4` (`E_1200 = 117.6 kW/m²`, `E_1400 = 217.8 kW/m²`, and finite-thickness `E_thin(D_f) = (1 - exp(-0.7 D_f)) · E_1200` per Butler 2014 p. 300).

| Burn (Regime / Dir.) | `w` (kg/m²) | `R` (m/s) | `I_B` (kW/m) | `L_meas` (m) | `L_Byram` (**Ratio**) | `L_Thomas` (**Ratio**) | `D_f` (m) | `q_rad,meas` (kW/m²) | `q_conv,meas` (kW/m²) | `E_1200 / q_rad` | `E_thin(D_f) / q_rad` | `E_1400 / q_rad` |
|---|---:|---:|---:|---:|---|---|---:|---:|---:|---:|---:|---:|
| Rombo 1 (Surface, Frontal) | 0.47 | 0.05 | 437 | 0.83 | 1.27 (**1.53×**) | 1.53 (**1.85×**) | 0.68 | 20 | 22 | **5.88×** | **2.23×** | **10.89×** |
| Eglin 1 (Surface, Frontal) | 0.38 | 0.67 | 4,738 | 1.25 | 3.80 (**3.04×**) | 7.50 (**6.00×**) | 1.95 | 75 | 60 | **1.57×** | **1.17×** | **2.90×** |
| Eglin 2 (Surface, Lateral) | 0.33 | 0.18 | 1,105 | 0.39 | 1.95 (**4.99×**) | 2.84 (**7.29×**) | 0.22 | 24 | 13 | **4.90×** | **0.70×** | **9.08×** |
| Ichauway 1 (Surface, Frontal) | 0.57 | 0.53 | 5,621 | 1.59 | 4.11 (**2.59×**) | 8.41 (**5.29×**) | 3.12 | 115 | 107 | **1.02×** | **0.91×** | **1.89×** |
| Ichauway 2 (Surface, Frontal) | 0.17 | 0.17 | 538 | 0.82 | 1.40 (**1.70×**) | 1.76 (**2.15×**) | 0.64 | 105 | 100 | **1.12×** | **0.40×** | **2.07×** |
| Ichauway 3 (Surface, Frontal) | 0.28 | 0.42 | 2,188 | 0.84 | 2.67 (**3.17×**) | 4.48 (**5.34×**) | 3.00 | 90 | 140 | **1.31×** | **1.15×** | **2.42×** |
| Ichauway 4 (Surface, Frontal) | 0.38 | 0.13 | 919 | 1.25 | 1.79 (**1.43×**) | 2.51 (**2.01×**) | 2.33 | 59 | 82 | **1.99×** | **1.60×** | **3.69×** |
| Rombo 2 (Brush, Frontal) | 0.54 | 0.16 | 1,608 | 2.40 | 2.31 (**0.96×**) | 3.65 (**1.52×**) | — | 130 | 94 | **0.90×** | — (`D_f` n/a) | **1.68×** |
| Leadore 1 (Brush, Lateral) | 1.67 | 0.63 | 19,577 | 1.44 | 7.30 (**5.07×**) | 19.32 (**13.42×**) | 5.20 | 120 | 26 | **0.98×** | **0.95×** | **1.82×** |
| Leadore 2 (Brush, Lateral) | 1.67 | 0.63 | 19,577 | 1.44 | 7.30 (**5.07×**) | 19.32 (**13.42×**) | 5.20 | 132 | 19 | **0.89×** | **0.87×** | **1.65×** |
| Rat Creek (Crown, Frontal) | 5.25 | 0.80 | 78,154 | 30.00 | 13.81 (**0.46×**) | 48.62 (**1.62×**) | 40.00 | 300 | 42 | **0.39×** | **0.39×** | **0.73×** |
| Mill Creek (Crown, Lateral) | 3.15 | 0.77 | 45,134 | 20.00 | 10.72 (**0.54×**) | 33.72 (**1.69×**) | 30.00 | 189 | 32 | **0.62×** | **0.62×** | **1.15×** |

### Table D.2: Butler et al. (2016, *IJWF* 25(1):76–89, Tables 3 & 5, Opened) — RxCADRE 2012 Low-Intensity Surface Fires

Table 3 reports video-derived mean **flame height** `H_meas` (note flame length `L_f >= H_meas` under wind tilt) and flame depth `D_f`; Table 5 reports plot-average Byram intensity `I_B`, narrow-angle flame emissive power `E_F` (plot mean & single-sensor max), and mean peak incident radiant/convective fluxes `Q_R` / `Q_C`. Note that `E_1078 = 76.5 kW/m²` (L2G mean peak `T_air = 805 °C = 1078 K`).

| Plot | Published `I_B` (kW/m) | `H_meas` (m) | `L_Byram` (**`L_Byr / H_meas`**) | `D_f` (m) | Meas. `E_F` Mean / Max (kW/m²) | `Q_R` / `Q_C` Mean Peak (kW/m²) | `E_1200 / E_F,mean` | `E_thin(1200 K) / E_F,mean` | `E_1200 / E_F,max` |
|---|---:|---:|---|---:|---|---|---:|---:|---:|
| S5 | 890 | 0.45 | 1.76 (**3.92×**) | 0.75 | 14.5 / 23.9 | 3.7 / 5.5 | **8.11×** | **3.31×** | **4.92×** |
| L2G HIP 1 | 1,000 | 0.90 | 1.86 (**2.07×**) | 1.30 | 38.4 / 95.1 | 9.5 / 10.5 | **3.06×** | **1.83×** | **1.24×** |
| L2G HIP 2 | 2,100 | 0.60 | 2.62 (**4.36×**) | 2.30 | 31.0 / 50.5 | 10.6 / 11.7 | **3.79×** | **3.03×** | **2.33×** |
| L2G HIP 3 | 2,100 | 0.75 | 2.62 (**3.49×**) | 1.50 | 41.0 / 80.9 | 10.2 / 9.6 | **2.87×** | **1.86×** | **1.45×** |

### Table D.3: Stand-Off Radiant Heat Flux & Crown-Fire Benchmarks (Reported in Opened Butler 2010 & Butler 2014)

*(Secondary provenance note: Morandini et al. 2006 and Butler et al. 2004 original PDFs were not opened directly; the measured values below are quoted verbatim from opened Butler 2014, p. 296, and Butler 2010, pp. 1–5.)*

| Field Dataset (Opened Secondary Source) | Geometry / Distance | Measured Radiant Flux (kW/m²) | Model `T=1200 K, eps=1` (`W=20 m` / `W=3.5·L_f`) | **Model / Measured** (`W=20 m` / `W=3.5·L_f`) | Model with `eps(L)` or `T=1400 K` (**Ratio**) |
|---|---|---:|---|---|---|
| Morandini et al. (2006) 2.5 m Mediterranean shrub *(Butler 2014 p. 296)* | `d = 5 m` (`z_r = 1.0 m`) | 7.8 | 27.24 / 21.86 | **3.49× / 2.80×** | `T=1078 K, eps=0.83`: 11.76 (**1.51×**) |
| Morandini et al. (2006) 2.5 m Mediterranean shrub *(Butler 2014 p. 296)* | `d = 10 m` (`z_r = 1.0 m`) | 2.2 | 11.91 / 7.22 | **5.41× / 3.28×** | `T=1078 K, eps=0.83`: 3.88 (**1.76×**) |
| Morandini et al. (2006) 2.5 m Mediterranean shrub *(Butler 2014 p. 296)* | `d = 15 m` (`z_r = 1.0 m`) | 1.0 | 6.52 / 3.43 | **6.52× / 3.43×** | `T=1078 K, eps=0.83`: 1.85 (**1.85×**) |
| ICFME boreal jack pine crown fire, 18–25 m flames *(Butler 2010 p. 1; Butler 2014 p. 296; Frankman 2013 p. A)* | Inside canopy (average irradiance) | 200.0 | 117.6 (blackbody `1200 K`) | **0.59×** | `T=1400 K`: 217.8 (**1.09×**) |
| ICFME boreal jack pine crown fire, 18–25 m flames *(Butler 2014 p. 296; Frankman 2013 p. A)* | Inside canopy (peak irradiance) | 290.0 | 117.6 (blackbody `1200 K`) | **0.41×** | `T=1400 K`: 217.8 (**0.75×**) |

### Table D.4: Butler (2014, Table 2 p. 302, Opened) Historical Wildfires & Grass Safety-Zone Experiment

*(Uses midpoint of reported fireline intensity `I_B` and midpoint of reported observed flame height `H_obs` from Butler 2014 Table 2 to compare Byram vs. Thomas flame-length laws and model `D_safe(7 kW/m²)` against documented incident separation distances.)*

| Incident (Outcome) | Reported `I_B` mid (kW/m) | Reported `H_obs` (m) | `L_Byram` (**Ratio vs. mid `H_obs`**) | `L_Thomas` (**Ratio vs. mid `H_obs`**) | Model `D_safe(7 kW/m², W=20 m)` Byr / Tho (m) | Observed Sep. Dist. |
|---|---:|---|---|---|---|---|
| Baxter (2011) AB grass exp. (0 injuries (safe)) | 6,500 | 1.25–1.75 | 4.4 m (**2.93×**) | 9.3 m (**6.18×**) | 20.1 / 29.9 m | 10 m |
| Battlement Creek (1976) oak (3 fatal, 1 inj.) | 39,500 | 9–14 | 10.1 m (**0.88×**) | 30.9 m (**2.68×**) | 31.2 / 52.2 m | < 5 m |
| Ahorn (2007) lodgepole pine (0 inj. (shelter)) | 35,000 | 30–80 | 9.5 m (**0.17×**) | 28.5 m (**0.52×**) | 30.3 / 50.4 m | 70–150 m |
| Blackwater (1937) Douglas-fir (15 fatal, 36 inj.) | 40,000 | 30–80 | 10.1 m (**0.18×**) | 31.1 m (**0.57×**) | 31.3 / 52.3 m | 30–50 m |
| Butte (1985) pine/spruce (73 entrapped (shelters)) | 44,000 | 60–100 | 10.6 m (**0.13×**) | 33.2 m (**0.41×**) | 31.9 / 53.7 m | 90–125 m |
| Thirtymile-1 / -2 (2001) fir (4 fatal / 1 inj, 11 entr.) | 69,500 | 30–60 | 13.1 m (**0.29×**) | 45.0 m (**1.00×**) | 35.4 / 60.4 m | 5–7 m / 30 m |
| South Canyon-1 / -2 (1994) oak (8 entr. / 14 fatal) | 240,000 | 16–29 | 23.1 m (**1.03×**) | 102.7 m (**4.57×**) | 46.1 / 76.5 m | 160 m / 1–10 m |

### Summary of Model-to-Measured Ratios & Physical Limitations

| Regime & Metric | Opened Field Dataset | Model / Measured Median (Range) | Physical Interpretation |
|---|---|---|---|
| Surface fire flame length (`Byram 0.0775 I^0.46`) | Frankman et al. (2013) Table 2 (`n = 7` surface) | **2.59×** (`1.43×–4.99×`) | Overpredicts because `w_consumed` includes post-frontal fuel (`W_a > W_f`; Scott & Reinhardt 2001 pp. 8–10) and lateral spread (`Eglin 2`). |
| Low-intensity surface `L_Byram / H_meas` | Butler et al. (2016) RxCADRE 2012 (`n = 4` plots) | **3.70×** (`2.07×–4.36×`) | Overpredicts mean video flame height (both wind tilt `L_f > H` and post-frontal consumption). |
| Crown fire flame length (`Byram` vs. `Thomas`) | Frankman et al. (2013) `Rat Creek` & `Mill Creek` (`n = 2`) | Byram: **0.50×** (`0.46×–0.54×`); Thomas: **1.65×** (`1.62×–1.69×`) | **Critical finding:** Byram underpredicts crown flames by ~2× (confirming Rothermel 1991 p. 8); Thomas brackets them from above (`1.62×–1.69×`) while badly overpredicting surface/brush fires (`1.85×–13.4×`). |
| Thin surface-fire emissive power (`T=1200 K, eps=1` vs. `eps(D_f)`) | RxCADRE 2012 (`n = 4` plots, `D_f = 0.75–2.30 m`) | `eps=1`: **3.43×** (`2.87×–8.11×`); `eps(D_f)`: **2.45×** (`1.83×–3.31×`) | Fixed `1200 K, eps=1` strongly overpredicts optically thin low-intensity surface flames; finite-thickness `eps(D_f)` halves the bias. |
| Vigorous surface & brush peak irradiance (`T=1200 K, eps=1`) | Frankman et al. (2013) `Ichauway 1–3`, `Rombo 2`, `Leadore 1–2` (`n = 6`) | **1.00×** (`0.89×–1.31×`) | `117.6 kW/m²` agrees within ±31% of optically thick surface/brush fire peaks (`90–132 kW/m²`). |
| Crown fire peak irradiance (`1200 K` vs. `1400 K`) | Frankman et al. (2013) `Rat/Mill Creek` + ICFME (`n = 3` peaks) | `1200 K`: **0.41×** (`0.39×–0.62×`); `1400 K`: **0.75×** (`0.73×–1.15×`) | **Critical finding:** Fixed `1200 K` underpredicts full-scale crown irradiance (`189–300 kW/m²`) by `~2×`; `1400 K` (`217.8 kW/m²`) brings crown peaks near unity. |
| Stand-off radiant flux (`5, 10, 15 m`) | Morandini et al. (2006) 2.5 m shrub *(Butler 2014 p. 296)* | `W=3.5·L_f, 1200 K`: **3.28×** (`2.80×–3.43×`); `W=20 m`: **5.41×** (`3.49×–6.52×`) | Solid-flame `1200 K, eps=1` conservatively overpredicts stand-off shrub radiation; `T=1078 K, eps(2.5 m)=0.83` narrows ratio to `1.51×–1.85×`. |

### Key Physical Caveats Before Any Operational / Corridor-Thinning Use

1. **Convective Heating Omitted on Uiseong-gun's Steep Slopes:** Won et al. (2006, p. 309) documents that **`99.5%` of Uiseong-gun's forest slopes exceed `20°` (`36.4%` slope)** (`22.6%` at `20–25°`, `40.3%` at `25–30°`, `36.6%` at `> 30°`). Butler (2014, pp. 296–297, 304–305) warns that once slopes exceed `~30%` (`16.7°`), flames attach to the slope and convective heating can extend `2–3` flame lengths ahead of the fire front—invalidating flat-terrain radiative-only safe separation distances. In Frankman et al. (2013, Table 2), peak convective heat flux equaled or exceeded radiative flux in `4 / 7` surface burns (`up to 140 kW/m²`), and in Butler (2010, ICFME), convective flux reached `40–80 kW/m²` sustained (`150–195 kW/m²` brief peaks).
2. **Crown-Fire Safe Separation Distance Varies by ~11.5× Across Modeling Choices:** In Table C.3 for central `PINUS_DENSIFLORA` at `FMC = 6%, R_ref = 0.50 m/s`, `D_safe(7 kW/m²)` spans **`22.1 m`** (Byram `L_f = 8.28 m`, `W = 20 m`, `T_f = 1078 K`) to **`254.5 m`** (Thomas crown `L_f = 23.19 m`, `W = 375 m`, `T_f = 1400 K`)—and reaches **`337.5 m`** at `R_ref = 1.00 m/s` (`L_Thomas = 36.81 m`), consistent with the `133–308 m` flame-temperature sensitivity noted in the 4 Dec review-response audit (`PROJECT_MASTER_CONTEXT.md` Section 7). Any downstream corridor-defendability gate must therefore report explicit uncertainty intervals rather than a single deterministic threshold.
3. **Unsourced Parameters Require Korean Primary Data Before Corridor-Thinning ROI:** Before evaluating `THINNED_CORRIDOR` ROI, primary Korean data are needed for (a) post-thinning surface fuel loads and crown-fire isolation (since Song et al. 2026 shows managed Korean pine stands still carry `0.682–1.185 kg/m²` crown fuel), (b) Korean species-specific calorific values and `M_x`, (c) Korean mixed/broadleaf stand crown parameters, and (d) any vehicle-cab radiant-flux threshold (`Q_VAN_CRIT_KW_M2 = 12.0` is currently `UNSOURCED`).
