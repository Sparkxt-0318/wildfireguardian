# Prospective 2027 US and South Korea Wildfire-Evacuation Forecast Suite

**Protocol Version:** `SW4_PROSPECTIVE_2027_V1.0`
**Lock Status:** Pre-registered before the 2027 fire season and sealed by SHA-256 checksums (`manifest_root_digest`) in `results_prospective_2027/PROSPECTIVE_2027_MANIFEST.json`
**Scope:** 13 real wildland-urban interface (WUI) basins across the United States (6 California + 1 Hawaii) and South Korea (6 basins spanning Gangwon, Gyeongbuk, and Gyeongnam), covering 2,788 feasible community origins and 39 stdlib-verified separating min-cut certificates.

> **Framing and Scientific Disclaimer:** Every simulation table, bottleneck road, `leave-by` `time interval`, and assisted-rescue count in this document reports **model outputs in pre-registered 2027 conditional scenarios**. These outputs do not predict exact 2027 wildfire ignition dates, do not forecast specific ignition coordinates, and do not claim real-world fatality reductions. All risk rankings and conditional evacuation plans are cryptographically locked before 2027 observations exist so post-season scoring against 2027 `burned area`, road-blockage logs, and evacuation severity remains strictly leak-free.

---

## 1. Real-Data Provenance (Gate G0)

All 55 input sources recorded in `results_prospective_2027/data_manifest.json` are real public or verified local cached datasets with public provenance URLs and repo-relative paths. Zero synthetic fire perimeters, thermal hotspots, weather fields, or mock road graphs were used. The sealed 2026 confirmatory evaluation archive was never opened, extracted, or referenced.

| Data Domain | Source and Temporal Span | Coverage | Verification |
| :--- | :--- | :--- | :--- |
| Meteorology & Antecedent Dryness | Open-Meteo ERA5 Historical Archive (`2016-01-01` to `2026-12-20`, 4,007 daily records/basin, `m/s`) | All 13 basins | SHA-256 per JSON |
| County Drought Severity (US) | US Drought Monitor weekly county DSCI (`2025-01-01` to `2026-12-25`, 104 weeks/county) | 6 US county FIPS | SHA-256 per JSON |
| Historical Recurrence (US) | CAL FIRE FRAP `California_Historic_Fire_Perimeters` (`2018-2025`, all 6 CA basins) and NIFC Operational Data Archives + WFIGS (`2018-2025`, Maui HI), exact 50 km circle filter and IRWINID + name deduplication | All 7 US basins | SHA-256 per JSON |
| Historical Recurrence (KR) | NASA FIRMS VIIRS S-NPP & NOAA-20 (`2019-2025`, 14 Republic of Korea CSVs, 50 km circle, `type=0`, nominal/high confidence) | All 6 KR basins | SHA-256 per CSV + summary |
| Terrain Elevation & Slope | Copernicus DEM GLO-30 (30 m resolution via Microsoft Planetary Computer & verified Exp 13/14 caches) | All 13 basins | SHA-256 per NPZ |
| Road Networks & Way Metadata | OpenStreetMap real road graphs (`data_cache`, `data_exp13`, `data_exp14`, cached Miryang graph + places + Overpass way tags, live Overpass graphs for Goseong-Sokcho and Sancheong-Hadong) | All 13 basins (`1,432` to `23,158` nodes) | SHA-256 per graph JSON |
| Demographics | US Census ACS 5-year (all 7 US basins); verified sub-municipal census (`kr_gb_uiseong_andong`); published municipal census summaries marked `*` for 5 KR basins pending `KOSIS_API_KEY` | All 13 basins | Flagged in manifest and `human review` triggers |

---

## 2. Pre-Registered 2027 Basin Risk Rankings (Phase 1)

Each basin receives a non-fitted, pre-registered risk score `R_2027` in `[0, 100]` using five locked pillar weights summing to `1.00`:

1. `2026 Antecedent Dryness` (`0.25`): late-2026 ERA5 soil-moisture deficit `z`-score, 2026 cumulative precipitation deficit `z`-score, and fire-season 95th-percentile VPD.
2. `Extreme Wind Climatology` (`0.25`): 2016-2026 ERA5 fire-season 95th- and 99th-percentile 10 m wind gusts.
3. `50 km Burn Recurrence` (`0.15`): real 2018-2025 CAL FIRE FRAP / NIFC WFIGS deduplicated incident counts and cumulative `burned area` within a 50 km circle (US) or real 2019-2025 VIIRS fire clusters and cumulative FRP (South Korea), plus nearest-event proximity.
4. `30 m DEM Slope and Fuel Standoff` (`0.15`): Copernicus DEM steep-slope fraction (`> 20 deg` Butler threshold) and `korean_fuel_physics_v2` crown-fraction-burned plus safe separation distance.
5. `Elderly and Exit-Throat Exposure` (`0.20`): age 65+ resident share, zero-vehicle or assisted-mobility share, and total vehicles divided by aggregate exit-corridor throughput (`throat_clearing_hours_ratio`).

Pre-registered probability of a severe 2027 evacuation event follows `p_severe_evac_2027 = sigmoid(0.085 * (R_2027 - 52.0))`. Critical fire-danger wind roses are extracted from the top 10% of fire-season days ranked by the Fosberg/HDW kinetic-aridity index `gust^2 * max(0.1, VPD) / max(10, RH_min)`.

### 2.1 United States 2027 Basin Rankings (California and Hawaii)

| US Rank | Overall Rank | Basin | `R_2027` | `p_severe` | Dryness / Wind / Hist / Terrain / Evac | Late-2026 Soil `z` | ERA5 `g95` / `g99` (`m/s`) | Primary Wind Sector | 50 km 2018-2025 Incidents / `Burned Area` | USDM DSCI | Slope `>20 deg` | Age 65+ | Throat Ratio |
| :---: | :---: | :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| 1 | 2 | Napa-Sonoma / Glass (CA) | **65.91** | 0.7654 | 0.725 / 0.526 / 1.000 / 0.433 / 0.657 | +1.80 | 15.74 / 19.40 | W (57%) | 46 / 248,536 ha | 0.0 | 5.5% | 24.1% | 8.27 h |
| 2 | 3 | Butte / Paradise (CA) | **65.11** | 0.7529 | 0.755 / 0.506 / 1.000 / 0.495 / 0.558 | +1.85 | 15.50 / 19.00 | NE (37%) | 84 / 761,024 ha | 19.74 | 14.0% | 23.8% | 4.25 h |
| 3 | 5 | Sonoma / Kincade (CA) | **59.89** | 0.6616 | 0.690 / 0.384 / 0.987 / 0.414 / 0.602 | +1.29 | 14.40 / 16.00 | NW (37%) | 40 / 439,224 ha | 0.0 | 5.6% | 21.6% | 13.31 h |
| 4 | 8 | LA / Eaton-Altadena (CA) | **56.62** | 0.5969 | 0.456 / 0.375 / 0.981 / 0.685 / 0.542 | -0.05 | 12.90 / 17.90 | NE (22%) | 58 / 139,430 ha | 0.0 | 43.7% | 20.1% | 5.29 h |
| 5 | 9 | LA / Palisades (CA) | **55.59** | 0.5757 | 0.298 / 0.505 / 0.979 / 0.528 / 0.645 | -0.45 | 14.90 / 19.85 | N (67%) | 64 / 128,588 ha | 0.0 | 20.4% | 24.0% | 7.03 h |
| 6 | 12 | Orange Co / Silverado (CA) | **50.85** | 0.4756 | 0.426 / 0.430 / 0.939 / 0.373 / 0.488 | +0.28 | 13.48 / 19.10 | NE (55%) | 50 / 37,654 ha | 0.0 | 4.0% | 14.6% | 13.28 h |
| 7 | 13 | West Maui / Lahaina (HI) | **46.72** | 0.3896 | 0.223 / 0.663 / 0.727 / 0.156 / 0.567 | +0.02 | 18.00 / 21.20 | NE (98%) | 9 / 13,611 ha | 27.54 | 21.6% | 20.4% | 5.21 h |

Northern California basins rank highest in the US due to strong late-2026 soil moisture deficits (`+1.29` to `+1.85` standard deviations drier than the 2016-2025 baseline), high fire-season VPD (`5.02` to `6.01 kPa`), complete 2018-2025 CAL FIRE FRAP 50 km burn recurrence (including Dixie 2021, North Complex 2020, Park 2024, Glass 2020, Hennessey 2020, and Kincade 2019), and elderly WUI demographics (`21.6%` to `24.1%` age 65+). Southern California basins recorded near-normal or slightly wetter late-2026 soil moisture (`-0.45` to `+0.28`), while retaining steep terrain (`43.7%` slope `> 20 deg` in Eaton-Altadena) and intense Santa Ana / northerly wind regimes (`g99 = 17.9` to `19.85 m/s`).

### 2.2 South Korea 2027 Basin Rankings (Gangwon, Gyeongbuk, and Gyeongnam)

Basins marked `*` use published municipal census summaries pending `KOSIS_API_KEY` sub-municipal (`eup`/`myeon`/`dong`) integration. `kr_gb_uiseong_andong` uses verified sub-municipal census data.

| KR Rank | Overall Rank | Basin | `R_2027` | `p_severe` | Dryness / Wind / Hist / Terrain / Evac | Late-2026 Soil `z` | ERA5 `g95` / `g99` (`m/s`) | Primary Wind Sector | 50 km VIIRS Clusters / FRP | Slope `>20 deg` | Safe Standoff `d_safe` | Age 65+ | Throat Ratio |
| :---: | :---: | :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| 1 | 1 | Goseong-Sokcho (Gangwon) | **66.68*** | 0.7769 | 0.538 / 0.883 / 0.713 / 0.458 / 0.679 | +2.49 | 20.50 / 25.80 | W (59%) | 13 / 2,980 MW | 8.7% | 222.0 m | 31.0% | 2.76 h |
| 2 | 4 | Sancheong-Hadong (Gyeongnam) | **64.65*** | 0.7456 | 0.324 / 0.721 / 0.799 / 0.770 / 0.750 | +0.69 | 18.79 / 22.22 | NW (51%) | 24 / 5,866 MW | 58.2% | 344.0 m | 42.0% | 1.71 h |
| 3 | 6 | Uljin-Samcheok (GB/GW) | **58.92*** | 0.6430 | 0.385 / 0.752 / 0.744 / 0.543 / 0.560 | +1.41 | 18.70 / 23.52 | W (60%) | 8 / 30,562 MW | 23.6% | 224.3 m | 25.0% | 4.68 h |
| 4 | 7 | Miryang (Gyeongnam) | **58.16*** | 0.6280 | 0.305 / 0.613 / 0.899 / 0.613 / 0.626 | +0.39 | 17.20 / 20.52 | S (24%) | 123 / 6,189 MW | 33.2% | 241.3 m | 34.0% | 0.84 h |
| 5 | 10 | Uiseong-Andong (Gyeongbuk) | **53.72** | 0.5365 | 0.281 / 0.697 / 0.780 / 0.437 / 0.551 | +0.48 | 18.49 / 21.75 | W (65%) | 11 / 35,447 MW | 10.0% | 194.9 m | 21.9% | 5.28 h |
| 6 | 11 | Gangneung (Gangwon) | **53.31*** | 0.5278 | 0.566 / 0.590 / 0.741 / 0.394 / 0.370 | +3.01 | 16.69 / 20.40 | SW (47%) | 12 / 8,765 MW | 4.7% | 180.8 m | 25.0% | 1.38 h |

Every South Korean basin exceeds the `20.0 m/s` ERA5 `g99` extreme-gust `human review` threshold (`20.40` to `25.80 m/s`), reflecting spring Taebaek foehn (`Yangganjipung`) and ridge-crossing downslope winds. Gangwon coastal basins exhibit severe late-2026 soil moisture deficits (`+3.01` in Gangneung and `+2.49` in Goseong-Sokcho), while Sancheong-Hadong combines extreme relief (`58.2%` slope `> 20 deg`, `d_safe = 344.0 m`) with high rural aging (`42.0%` age 65+).

![Pre-Registered Prospective 2027 US and South Korea Risk Rankings](figures/fig1_us_kr_2027_risk_rankings.png)

---

## 3. Coupled Evacuation Regimes, Certified Dynamic Min-Cut Bottlenecks, and Staged Leave-By Schedules (Phase 2)

For every basin, WildfireGuardian evaluates a pre-registered conditional hazard scenario driven by a 5-point upwind wildland ignition line perpendicular to the basin's ERA5 critical wind-rose vector. Fire arrival uses Alexander (1985) elliptical spread under sustained effective 10 m wind `0.5 * (wind_p95 + 0.55 * gust_p95)`, signed Copernicus DEM ray-elevation upslope amplification, backing-fire attenuation, and `korean_fuel_physics_v2` thermal standoff (`35` to `150 m`).

Every basin passed **all** Gate G1 and certificate checks with zero violations:
- **Gate G1 (`Ref_Full` CTM replay for `S3` and `S4`):** `max_mass_conservation_rel_err < 1e-12`, `0` FIFO violations, `0` monotonicity violations, `0` unsafe dual-map overestimates across all 13 basins.
- **Stdlib Zero-Solver-Import Min-Cut Verification:** `39 / 39` (`100%`) certificates (`t0_maxflow`, `minimax_binding_cut`, and `lex_final_schedule` per basin, stored losslessly in `results_prospective_2027/certificates/*_mincut_certs.json.xz`) passed `scripts/run_exp16_verify_certificate.py::verify_flow_and_mincut_certificate` with exact `flow_value == cut_capacity`.
- **Escape-Margin Regime Breakdown (`2,788` feasible origins total):**
  - **Regime I (Fire-Front / Standoff Limited):** `79 / 2,788` (`2.83%`), concentrated in short-horizon coastal and urban-edge basins (Gangneung `59.2%`, Lahaina `55.6%`, Sancheong-Hadong `14.3%`, Miryang `11.1%`).
  - **Regime II (Corridor-Throat Capacity Limited):** `2,709 / 2,788` (`97.17%`), with Regime II median exit-throat leave-by shrinkage `delta_throat = L_free - L_flow = 180.50 min` (90th percentile `282.50 min`, maximum `345.07 min`).
  - **Regime III (Queue-Spillback Inversion under `S3` Dispersal):** `0 / 2,788` (`0.0%`). Hydrodynamic CTM delay reduces `L_CTM` strictly below `L_free` on `901 / 2,788` origins (`32.32%`, up to `17.53 min` in Miryang and `9.38 min` in Sancheong-Hadong), confirming active CTM queueing. Under `C4_AMR_Graph` `S3` corridor dispersal (`S3` arrival rate `0.918` to `1.000` across 12 basins, `0.759` in Miryang), dispersal prevents junction spillback from pushing `L_CTM` below `L_flow`. Uncoordinated shortest-path (`S0`) evacuation remains vulnerable to Regime III spillback as established in Experiment 18.

### 3.1 Per-Basin Coupled Pipeline Verification, Regimes, and Buffered Leave-By Schedules

All staged `leave-by` `time interval` deadlines deduct a locked `30 min` (`1,800 s`) `safety buffer` from the minimum coupled feasibility deadline and attach explicit `human review` triggers (`glift_common_cause_corridor_cut_alert`, `escape_margin_below_30min_safety_buffer`, `era5_p99_gust_exceeds_20ms_extreme_threshold`, or `submunicipal_demographics_pending_kosis_key`).

| Basin | Graph (`N` / `E`) | Feasible Origins | Flow `dt` | Edges `Blocked` in `H` | Regimes (`I` / `II` / `III`) | Median `L_free` / `L_flow` / `L_CTM` / `t_latest` (min) | `S3` Arrival Rate | Tightest Origin `Leave-By` `Time Interval` | Median Origin `Leave-By` `Time Interval` | `Human Review` Origins |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| Goseong-Sokcho (KR) | 2,408 / 5,557 | 77 | 120 s | 48.3% | 2 / 75 / 0 | 299.3 / 158.0 / 298.7 / 128.0 | 0.951 | `[19:00 KST, 19:00 KST]` | `[20:08 KST, 21:08 KST]` | 77 / 77 |
| Napa-Sonoma / Glass (US) | 7,110 / 13,336 | 138 | 120 s | 1.9% | 1 / 137 / 0 | 565.4 / 244.0 / 565.4 / 214.0 | 0.987 | `[06:00 PDT, 06:00 PDT]` | `[08:34 PDT, 09:34 PDT]` | 138 / 138 |
| Butte / Paradise (US) | 14,440 / 32,722 | 147 | 120 s | 13.3% | 0 / 147 / 0 | 460.3 / 358.0 / 460.3 / 328.0 | 0.993 | `[08:00 PST, 08:00 PST]` | `[12:28 PST, 13:28 PST]` | 147 / 147 |
| Sancheong-Hadong (KR) | 1,432 / 3,117 | 35 | 60 s | 25.9% | 5 / 30 / 0 | 344.2 / 226.0 / 341.0 / 196.0 | 1.000 | `[14:00 KST, 14:23 KST]` | `[16:16 KST, 17:16 KST]` | 35 / 35 |
| Sonoma / Kincade (US) | 7,312 / 13,684 | 203 | 120 s | 4.4% | 0 / 203 / 0 | 579.6 / 312.0 / 579.1 / 282.0 | 1.000 | `[09:00 PDT, 09:00 PDT]` | `[12:42 PDT, 13:42 PDT]` | 203 / 203 |
| Uljin-Samcheok (KR) | 2,454 / 3,655 | 63 | 60 s | 5.7% | 0 / 63 / 0 | 457.8 / 349.0 / 457.8 / 319.0 | 0.987 | `[12:20 KST, 13:20 KST]` | `[15:19 KST, 16:19 KST]` | 63 / 63 |
| Miryang (KR) | 1,494 / 3,115 | 36 | 60 s | 99.8% | 4 / 32 / 0 | 61.5 / 32.5 / 60.6 / 13.5 | 0.759 | `[10:00 KST, 10:00 KST]` | `[10:00 KST, 10:27 KST]` | 36 / 36 |
| LA / Eaton-Altadena (US) | 15,378 / 35,395 | 1,177 | 240 s | 26.0% | 0 / 1,177 / 0 | 359.2 / 152.0 / 359.2 / 122.0 | 0.999 | `[18:15 PST, 18:15 PST]` | `[19:17 PST, 20:17 PST]` | 1,177 / 1,177 |
| LA / Palisades (US) | 15,052 / 34,433 | 634 | 240 s | 10.8% | 0 / 634 / 0 | 442.0 / 260.0 / 442.0 / 230.0 | 0.982 | `[10:30 PST, 10:30 PST]` | `[13:20 PST, 14:20 PST]` | 634 / 634 |
| Uiseong-Andong (KR) | 23,158 / 43,826 | 84 | 120 s | 18.3% | 0 / 84 / 0 | 453.7 / 354.0 / 453.6 / 324.0 | 0.995 | `[14:00 KST, 14:20 KST]` | `[18:24 KST, 19:24 KST]` | 84 / 84 |
| Gangneung (KR) | 1,591 / 3,033 | 71 | 60 s | 31.2% | 42 / 29 / 0 | 182.8 / 170.0 / 182.8 / 140.0 | 0.918 | `[08:30 KST, 08:30 KST]` | `[09:50 KST, 10:50 KST]` | 71 / 71 |
| Orange Co / Silverado (US) | 17,178 / 25,036 | 78 | 240 s | 23.0% | 0 / 78 / 0 | 580.5 / 280.0 / 580.5 / 250.0 | 1.000 | `[09:00 PDT, 09:14 PDT]` | `[12:10 PDT, 13:10 PDT]` | 78 / 78 |
| West Maui / Lahaina (HI) | 3,156 / 7,878 | 45 | 120 s | 14.7% | 25 / 20 / 0 | 84.3 / 72.0 / 82.7 / 42.0 | 0.924 | `[15:00 HST, 15:00 HST]` | `[15:00 HST, 15:42 HST]` | 45 / 45 |

### 3.2 Stdlib-Certified Dynamic Min-Cut Road Bottlenecks

Every road below is extracted directly from the actual crossing arcs of the independently verified `minimax_binding_cut` certificate (`results_prospective_2027/certificates/`), mapping contracted cut edges via `new_edge_orig_edges` to exact OSM way IDs, underlying graph edge IDs, coordinates (`0.0 m` error from the binding cut arc), and capacities (`results_prospective_2027/all_2027_mincut_bottlenecks.csv`).

| Basin | Primary Certified Bottleneck Road | Class | Capacity (`veh/h`) | Cut Share | Exact Cut Coordinates (`lat, lon`) | Cut OSM Way IDs | Secondary Bottleneck (`veh/h`) |
| :--- | :--- | :---: | :---: | :---: | :---: | :--- | :--- |
| Goseong-Sokcho (KR) | 떡밭재로 (Tteokbatjae-ro) | tertiary | 1,224 | 0.389 | `38.18392, 128.58228` | `184766452` | Unnamed residential (`367369823`, 864) |
| Napa-Sonoma / Glass (US) | Chalk Hill Road | tertiary | 1,224 | 0.361 | `38.59491, -122.75417` | `29594976, 1451706037` | Oakville Grade Road (1,224) |
| Butte / Paradise (US) | Pentz Road | tertiary | 1,224 | 1.000 | `39.67430, -121.54614` | `1005422811, 2835810832` | None (single controlling cut) |
| Sancheong-Hadong (KR) | Unnamed unclassified (`OSM way 751427609`) | unclassified | 900 | 0.343 | `35.23423, 127.88266` | `751427609` | Unnamed residential (`1219422755`, 864) |
| Sonoma / Kincade (US) | Redwood Highway (US 101) | motorway | 5,940 | 0.201 | `38.42426, -122.71533` | `31781384, 949647707` | Gravenstein Highway North / CA 116 (3,240) |
| Uljin-Samcheok (KR) | 울진북로 (917) (Uljinbuk-ro) | secondary | 2,160 | 1.000 | `36.98211, 129.39711` | `481787416, 60196740` | None (single controlling cut) |
| Miryang (KR) | 금산5길 (Geumsan 5-gil) | unclassified | 900 | 0.310 | `35.55318, 128.75991` | `493692716, 493692715` | 밀양대로 (24;25) / Miryang-daero (3,240) |
| LA / Eaton-Altadena (US) | Angeles Crest Highway | primary | 3,240 | 0.208 | `34.20482, -118.20017` | `700029922` | South Oak Knoll Avenue (1,224) |
| LA / Palisades (US) | Malibu Road | residential | 864 | 0.414 | `34.03213, -118.69803` | `13452810` | Park Entrada (864) |
| Uiseong-Andong (KR) | 마지1길 (Maji 1-gil) | residential | 864 | 1.000 | `36.54848, 128.71137` | `664074671, 32003741` | None (single controlling cut) |
| Gangneung (KR) | Unnamed unclassified (`OSM way 1474207866`) | unclassified | 900 | 1.000 | `37.83501, 128.85955` | `1474207866` | None (single controlling cut) |
| Orange Co / Silverado (US) | San Joaquin Hills Transportation Corridor (CA 73 Toll) | motorway | 5,940 | 0.143 | `33.62840, -117.83470` | `971646987, 31483014` | South Tustin Street (3,240) |
| West Maui / Lahaina (HI) | Kualapa Loop | residential | 864 | 0.627 | `20.92216, -156.68342` | `99933290, 44726511` | Lahainaluna Road (720) |

![Prospective 2027 Escape-Margin Regimes, Certified Dynamic Min-Cut Bottlenecks, and MILP Assisted-Rescue Staging](figures/fig2_us_kr_2027_escape_regimes_and_bottlenecks.png)

---

## 4. Exact HiGHS MILP Assisted-Rescue Fleet Staging and Abort-Safe PNR Plans

For mobility-limited and elderly residents requiring assisted evacuation, `solve_milp_deadline_rescue` computes exact deadline-feasible van schedules (`C_van = 8` seats, `tau_load = 600 s`) across fleet sizes `F in {2, 4, 8}` staged strictly at open hubs with positive outbound road degree (`out_deg > 0`). Every `F = 4` certified trip (up to 30 audited trips per basin, 390 trips total) was audited with `EscapeOracle` and `analyze_trip_abort_safety` against `1.5x` (`+15 min` early shift) and `2.0x` (`+20 min` early shift) fire acceleration shocks.

- **Monotonicity and Zero Entrapments:** `F = 2 <= F = 4 <= F = 8` transported residents holds strictly in all 13 basins, with `0` van entrapments and `100%` independent certificate validity across all 39 MILP solves.
- **Abort-Safe PNR Verification:** `390 / 390` (`100.0%`) audited `F = 4` trips achieved zero entrapment exposure (`green_auto_prep_safe = True`) under both `1.5x` and `2.0x` accelerated fire shocks.

| Basin | Assisted Demand | `F = 2` Pickups | `F = 4` Pickups (`Coverage`) | `F = 8` Pickups | PNR Zero-Exposure (`F = 4`) | Primary Locked `F = 4` Staging Hub(s) |
| :--- | :---: | :---: | :---: | :---: | :---: | :--- |
| Goseong-Sokcho (KR) | 1,343 | 218 | 409 (30.5%) | 675 | 30 / 30 (100%) | Sokcho Sports Complex South (2), Sokcho Port / Route 7 South (1), Goseong Ganseong North (1) |
| Napa-Sonoma / Glass (US) | 2,490 | 304 | 576 (23.1%) | 1,053 | 30 / 30 (100%) | Petaluma / US-101 South (4) |
| Butte / Paradise (US) | 2,187 | 362 | 656 (30.0%) | 1,014 | 30 / 30 (100%) | Canyon Oaks Country Club (2), Butte College Foundation (2) |
| Sancheong-Hadong (KR) | 840 | 232 | 408 (48.6%) | 648 | 30 / 30 (100%) | Okjong-myeon Hadong South (1), Sancheong-eup North (1), Sicheon Deoksan West (1), Danseong IC / Tongyeong-Daejeon Expwy East (1) |
| Sonoma / Kincade (US) | 2,695 | 413 | 735 (27.3%) | 1,325 | 30 / 30 (100%) | Petaluma Fairgrounds / US-101 South (4) |
| Uljin-Samcheok (KR) | 1,104 | 280 | 440 (39.9%) | 766 | 30 / 30 (100%) | Route 36 West / Bonghwa (2), Uljin South / Pyeonghae (2) |
| Miryang (KR) | 905 | 246 | 356 (39.3%) | 453 | 30 / 30 (100%) | 상동중학교 / Sangdong Middle School (2), 상동초등학교 / Sangdong Elementary (2) |
| LA / Eaton-Altadena (US) | 3,591 | 280 | 510 (14.2%) | 891 | 30 / 30 (100%) | Glendale / Verdugo (1), La Canada Flintridge / I-210 West (1), Rose Bowl / Brookside (1), South Pasadena / Lake (1) |
| LA / Palisades (US) | 2,138 | 415 | 673 (31.5%) | 982 | 30 / 30 (100%) | Santa Monica / I-10 East (2), Santa Monica North / Wilshire (2) |
| Uiseong-Andong (KR) | 1,224 | 276 | 466 (38.1%) | 722 | 30 / 30 (100%) | 일직초등학교 (2), 성희여자고등학교 (1), 국립경국대학교 파워플랜트 (1) |
| Gangneung (KR) | 400 | 165 | 263 (65.8%) | 348 | 30 / 30 (100%) | Gangneung IC / 강릉IC (2), Songjeong / Anmok South Coast (1), Bukgangneung / Sacheon North (1) |
| Orange Co / Silverado (US) | 2,514 | 296 | 592 (23.6%) | 1,164 | 30 / 30 (100%) | Mission Viejo / I-5 South (4) |
| West Maui / Lahaina (HI) | 378 | 126 | 172 (45.5%) | 222 | 30 / 30 (100%) | Maalaea / Haycraft Park Safe Zone South (4) |

---

## 5. Immutable Cryptographic Lock and Post-Season 2027 Scoring Protocol (Phase 3)

The entire canonical manifest payload (`protocol_version`, `created_utc`, `git_head_commit`, `locked_parameters`, `55` `input_sources` with provenance metadata, `6` protocol `code_checksums`, and `36` `artifact_checksums` with both `sha256` and exact `bytes`) is sealed inside a single SHA-256 `manifest_root_digest` in `results_prospective_2027/PROSPECTIVE_2027_MANIFEST.json`. Verification defaults to `check_code=True`, rejects unlisted or omitted files inside `results_prospective_2027/`, checks on-disk input files when present, and supports external root pinning via `--expected-root-sha256`.

### Verification and Post-Season Scoring Commands

```bash
# 1. Verify zero-tamper cryptographic integrity of all artifacts, metadata, and protocol code
python scripts/score_prospective_2027_postseason.py --verify-only

# 2. Run deterministic replay self-test (non-2027 dry run)
python scripts/score_prospective_2027_postseason.py --self-test-replay

# 3. After the 2027 fire season, score against observed 2027 perimeters and blockage logs
python scripts/score_prospective_2027_postseason.py \
    --expected-root-sha256 <PINNED_MANIFEST_ROOT_DIGEST> \
    --observations /path/to/observed_2027_wildfire_evac_outcomes.json \
    --output /path/to/postseason_2027_audit_report.json
```

The post-season scorer refuses to evaluate if a single byte of any locked forecast file, certificate, figure, report, protocol script, metadata field, or root digest has been modified, or if any unlisted file exists in `results_prospective_2027/`. It validates strict JSON types (`allow_nan=False`, real booleans, non-negative finite numbers, ISO `>= 2027` dates), computes Spearman `rho`, Kendall `tau`, Brier score (`n >= 1`), and Brier Skill Score on basin rankings, enforces 500 m spatial-first and 2,000 m bounded non-generic road-name matching on certified min-cut bottlenecks, and reports coverage rate (`t_latest <= t_observed_block`), median lead margin, and unmatched basin/origin counts on staged `leave-by` deadlines.

---

## 6. Honest Caveats and Gated Data Recommendations

1. **Conditional Scenarios vs. Ignition Forecasting:** The Phase 2 evacuation schedules condition on an upwind WUI ignition line occurring under each basin's historical ERA5 `p95` critical wind-rose regime. Actual 2027 wildfires may ignite from non-dominant wind directions or inside urban neighborhoods, requiring live `human review` and real-time re-planning via the online M04/C4_AMR loop.
2. **Gated South Korea Sub-Municipal Demographics (`KOSIS_API_KEY` / `DATA_GO_KR_KEY`):** Five of six South Korean basins (`Goseong-Sokcho`, `Sancheong-Hadong`, `Uljin-Samcheok`, `Miryang`, and `Gangneung`) currently use published municipal census aggregates distributed across real OSM settlements and are explicitly flagged with `is_real_data = false` and `human review` triggers. Obtaining a `KOSIS_API_KEY` enables drop-in replacement with `eup`/`myeon`/`dong` elderly and single-person-household counts.
3. **Gated South Korea Surface Meteorology (`KMA_APIHUB_AUTH_KEY`):** ERA5 (`~25 km` reanalysis) can smooth localized Taebaek ridge gusts compared with Korea Meteorological Administration (KMA) ASOS stations. Integrating `KMA_APIHUB_AUTH_KEY` station wind-gust series is recommended for 2027 operational deployment.
4. **Operational Fire-Spread Feeds (`NIFoS`):** National Institute of Forest Science (`NIFoS`) real-time fire-spread grids are not publicly downloadable without an agency account. WildfireGuardian's `HazardForecastAdapter` interface allows drop-in ingestion of `NIFoS` arrival rasters without modifying routing, min-cut certification, or MILP scheduling logic.
5. **Local Graph Extent in Miryang:** The cached Miryang OSM network spans a compact `5.8 x 7.7 km` local zone centered on the 2022 burn footprint, causing `99.8%` of edges to be reached within the 6-hour conditional horizon and producing short buffered `leave-by` intervals (`13.5 min` median). Expanding the Miryang Overpass bounding box to include regional arterial exits toward Gimhae and Yangsan is recommended in future updates.
6. **Temporal Discretization Tradeoff on Metro Graphs:** To maintain tractable wall-clock runtimes and compact lossless `.json.xz` certificate archives (`<= 8.17 MiB` / `<= 8.56 MB`), Exp 16 dynamic min-cut solves use `dt = 60 s` for graphs with `<= 1,200` contracted nodes, `dt = 120 s` up to `3,800` nodes, and `dt = 240 s` above `3,800` nodes (`Eaton`, `Palisades`, `Silverado`). All 39 returned certificates (`t0_maxflow`, `minimax_binding_cut`, and `lex_final_schedule` per basin) remain bit-exact under `verify_flow_and_mincut_certificate`.
