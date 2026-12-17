# Experiment 9 Report: Real-Data Traffic & Multi-Fire Grounding (California & South Korea)

- **Generated (UTC):** 2026-12-17T17:23:02Z
- **Branch / Base:** `exp9-real-data-traffic-grounding` branched from `exp6-pass4-and-certbind` (`0aecd34`)
- **Frozen Protocol:** `results_exp9/PROTOCOL_EXP9_REAL_DATA_GROUNDING.md` (committed as `3d9cdd9` before any run)
- **Frozen Modules Untouched:** `src/pass4.py`, `src/pass4_memory.py`, `src/data_loader.py`, `src/ctm_traffic.py`, `src/pass4_v3.py`, `data_cache/`, `results/`
- **G4 Evaluator Parity:** Opt-in standalone `src/exp9_pass4_g4.py` mirroring `exp7-radiant-heat-g4` (`97c2d8e`) without editing `src/pass4_v3.py`

> **Scientific Honesty Framing:** Every Cell Transmission Model (CTM) travel time, queue count, PASS-4 v3 passability status, and fleet dispatch count in this report is a **model output on reconstructed fire timing in simulated scenarios**. Real observed inputs and documented historical benchmarks are separated strictly from simulated counterfactual interventions and are not claims about what happened to real people or what officials should have done.

---

## 1. Cross-Fire Executive Comparison (All 6 Historical Wildfires)

### 1.1 Data Provenance: Real Inputs vs. Proxy/Modeled vs. Gated in `NEEDS.md`

| Fire | Region / Date | Graph (nodes / edges) | 100% Real Public Inputs | Proxy / Modeled / Reanalysis Inputs | Gated / Missing (`NEEDS.md`) |
| :--- | :--- | :--- | :--- | :--- | :--- |
| Camp Fire 2018 | CA / `2018-11-08` | 14,440 / 32,722 | ACS 2014–2018 (14 tracts, `www2.census.gov`), 2010/2020 Decennial `POP100`, OSM Paradise graph, Copernicus DEM, NIST TN 2252 travel times & gridlock milestones, 218 placed road obs & 23 burnovers, station wind | Equal split within each occupied tract; parameterized assisted-pickup demand; frozen CTM `7.5×` slowdown cap & static 75%/25% routing | `CENSUS_API_KEY` (302); Caltrans PeMS D3 `2018-11-08` 5-min CSV (rolling-day only) |
| Palisades 2025 | CA / `2025-01-07` | 15,052 / 34,433 | ACS 2020–2024 (26 tracts, Census Reporter), 2020 block footprint (`64,382`), OSM graph, Copernicus DEM, perimeter/VIIRS fire timing, 9 placed `ROAD_BLOCKED` records, LAFD/LAPD AAR & CA State Auditor 2025-114 milestones | ERA5 hourly reanalysis wind; equal split within tract; synthetic exterior shelters; frozen CTM `7.5×` cap; `n_neg` contains non-fire/unclear-cause blocks (not passable controls) | Caltrans PeMS D7 `2025-01-07..08` 5-min CSV; numeric OD travel-time benchmark (`travel_time_mae_min=null`) |
| Eaton 2025 | CA / `2025-01-07` | 15,378 / 35,395 | ACS 2020–2024 (39 tracts, Census Reporter), 2020 Decennial (`167,641`), 2020 block footprint (`124,969`), OSM graph, Copernicus DEM, perimeter/VIIRS fire timing, 12 placed `ROAD_BLOCKED` records, LA County AAR / Auditor 2025-114 milestones | ERA5 hourly reanalysis wind; single-wave `t=0` departure; equal split within tract; frozen CTM `7.5×` cap; `n_neg` contains non-fire/unclear-cause blocks | Caltrans PeMS D7 `2025-01-07..08` 5-min CSV; numeric OD travel-time benchmark (`travel_time_mae_min=null`) |
| Uiseong-Andong & Yeongdeok 2025 | KR / `2025-03-25` | 23,158 / 43,826 | HRSL 2 km Voronoi pop + MOIS 65+ elderly, OSM Uiseong–Andong & Yeongdeok graphs, exact KMA ASOS stations (`136, 276, 277, 278`), Choi 375 m / VIIRS fire timing, KEC Dataset 148 derived 15-min VDS tables (`4.66M` rows) & `RD1–RD12` official notices | Frozen CTM `7.5×` cap & single-wave mobilization; synthetic assisted-pickup share; flat terrain for sampled PASS-4 grid where DEM absent | `EX_API_KEY` (`key=test` ignores `sumDate=20250325`, returns live day only); `ITS_API_KEY` historical archive; raw VDS CSVs |
| Uljin-Samcheok 2022 | KR / `2022-03-04` | 2,454 / 3,655 | OSM Overpass (`maps.mail.ru` tiled) incl. Route 7, Route 36, Donghae Expwy; NASA FIRMS VIIRS 375 m (`2,048` rows); KFS ignition records (`#108124`, `#108684`); documented Route 7 Hosan & Donghae Expwy timestamps | Published eup/myeon/dong pop summaries (`is_real_data=false`, split across 8 nodes each); assumed 25% 65+ share; ERA5 reanalysis wind; flat terrain (no DEM); web/news blockage timestamps | `KMA_APIHUB_AUTH_KEY` (HTTP 401; Uljin 130 / Donghae 106); `KOSIS_API_KEY` / `DATA_GO_KR_KEY`; `EX_API_KEY` & ITS `2022-03` archive |
| Gangneung 2023 | KR / `2023-04-11` | 1,591 / 3,033 | OSM Overpass (`maps.mail.ru` tiled) incl. Route 7, Gyeongpo-ro, Haean-ro, Donghae Expwy; NASA FIRMS VIIRS 375 m (`11` NOAA-20 rows); KFS ignition `#194264`; documented Route 7 Jeumu timestamp | Published eup/myeon/dong pop summaries (`is_real_data=false`, split across 8 nodes each); assumed 25% 65+ share; ERA5 reanalysis wind; flat terrain (no DEM); 4.5 h morning VIIRS gap (`08:30` to `13:04 KST`) | `KMA_APIHUB_AUTH_KEY` (HTTP 401; Gangneung 105); `KOSIS_API_KEY` / `DATA_GO_KR_KEY`; `ITS_API_KEY` `2023-04-11` archive |

### 1.2 Demographics Replacement (Flat Proxy vs. Real / Published Summary)

| Fire | `is_real_data` | Origins | Flat Proxy Pop (`180/orig`) | Overlay / Summary Pop | 65+ Elderly | Disability | Zero-Veh / Occ. HH | Cons. Rel. Err |
| :--- | :---: | ---: | ---: | ---: | ---: | ---: | :---: | :---: |
| Camp Fire 2018 | Yes | 147 | 26,460 | **67,967** | 16,162 | 13,268 | 1,704 / 27,816 | `4.28e-16` |
| Palisades 2025 | Yes | 634 | 114,120 | **94,757** | 22,702 | 7,409 | 1,791 / 39,018 | `6.14e-16` |
| Eaton 2025 | Yes | 1,177 | 211,860 | **163,247** | 32,783 | 15,382 | 2,928 / 59,484 | `1.96e-15` |
| Uiseong-Andong & Yeongdeok 2025 | Yes | 84 | 15,120 | **47,423** | 10,388 | — | — | `0.00e+00` |
| Uljin-Samcheok 2022 | No (pub. summary) | 64 | 11,520 | **45,464** | — | — | — | `0.00e+00` |
| Gangneung 2023 | No (pub. summary) | 71 | 12,780 | **15,592** | — | — | — | `0.00e+00` |

*Note (minor protocol vintage difference):* For Palisades 2025 and Eaton 2025, the frozen protocol listed ACS 5-year 2019–2023, while the keyless Census Reporter `latest` endpoint served **ACS 5-year 2020–2024** (still strictly pre-January 2025 fire). On Palisades 2025, `decennial_2020_occupied_tracts_pop100` recorded `0` due to a TIGERweb attribute-join miss on that cached tract layer, while the 2020 block footprint sum (`64,382`) and ACS 2020–2024 total (`94,757`, 26/26 tracts) are intact.

### 1.3 CTM Calibration: Uncalibrated Proxy vs. Best Real / Summary Sweep (`t_mob` × `occ`)

| Fire | Metric Type | Proxy `(3600, 2.2)` Veh / Peak Q | Proxy Error (RMSE / MAE min) | Best `(t_mob s, occ)` | Best Veh / Peak Q | Best Error (RMSE / MAE min) | Max Corr. Mult (edge max) | Max Mass Err | FIFO |
| :--- | :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| Camp Fire 2018 | Travel time (n=5) | 12,027 / 3,151 | 59.84 / 48.52 | `(3600, 1.8)` | 37,759 / 19,661 | **51.67 / 39.29** | 6.18× (8.0×) | `4.49e-15` | PASS |
| Palisades 2025 | Onset only (`TT=null`) | 51,873 / 31,849 | 3 matched: 132.37 / 124.33 | `(5400, 2.6)` | 36,445 / 18,500 | 3 matched: 123.77 / 116.00 | 6.48× (8.0×) | `2.16e-14` | PASS |
| Eaton 2025 | Onset only (`TT=null`) | 96,300 / 50,085 | 2 matched: 495.16 / 370.50 | `(5400, 2.6)` | 62,787 / 29,791 | 2 matched: 459.47 / 340.50 | 2.60× (8.0×) | `4.72e-14` | PASS |
| Uiseong-Andong & Yeongdeok 2025 | Onset only (`TT=null`) | 6,873 / 1,427 | 0 matched (—) | `(5400, 2.6)` | 18,240 / 7,341 | 1 matched: 245.00 / 245.00 | 2.43× (8.0×) | `1.90e-14` | PASS |
| Uljin-Samcheok 2022 | Onset only (`TT=null`) | 5,155 / 115 | 0 matched (—) | `(3600, 1.8)` | 24,923 / 12,667 | 2 matched: 882.25 / 782.50 | 4.19× (8.0×) | `7.01e-15` | PASS |
| Gangneung 2023 | Onset only (`TT=null`) | 5,809 / 2,345 | 1 matched: 20.00 / 20.00 | `(5400, 2.2)` | 7,087 / 2,690 | 1 matched: 15.00 / 15.00 | 5.13× (8.0×) | `1.43e-14` | PASS |

Every one of the `6 × 13 = 78` CTM runs (1 proxy baseline + 12-point `(t_mob, occ)` sweep per fire) satisfied strict mass conservation (`max_mass_conservation_rel_err < 1e-12`, worst observed `4.72e-14`) and **0 FIFO violations** on every profiled edge and evaluated corridor. Note on edge multipliers: frozen `src/ctm_traffic.py` caps crawl slowdown at `MAX_CTM_SLOWDOWN_MULT = 7.5`; integer second rounding on 1-second micro-edges produces an `8.0×` single-edge display ceiling.

### 1.4 PASS-4 v3 Legacy vs. G4 Physical Radiant-Heat Comparison (California & South Korea)

| Fire | Primary Eval Scope (`vh`) | `CIV` Legacy → G4 Blocked (`O→B`) | `VAN` Legacy → G4 Blocked (`O→B`) | `ENG` Legacy → G4 Blocked (`O→B`) | `B→O` Flips | G4 `CIV` Avoid `[0.50, 0.70)` | `CIV` Human Review (Leg → G4) | Key Sensitivity |
| :--- | :--- | :---: | :---: | :---: | :---: | ---: | :---: | :--- |
| Camp Fire 2018 | 218 placed obs (500 m holdout, `vh=15 m`) | 115 → 115 (`+0`) | 80 → 80 (`+0`) | 69 → 69 (`+0`) | `0` | 16 | 19 → 23 | TP `110/195` (`56.4%`), TN `18/23` (`78.3%`); burnovers `17/23` both |
| Palisades 2025 | 1,056 corridor seg-ticks (`vh=4 m`) | 311 → 315 (`+4`) | 213 → 215 (`+2`) | 213 → 214 (`+1`) | `0` | 2 | 36 → 39 | Placed `n=9` (`cause_fire=1`): `1/1` TP; `vh=15 m`: `CIV +2`, `VAN 0`, `ENG +1` |
| Eaton 2025 | 1,104 corridor seg-ticks (`vh=4 m`) | 394 → 407 (`+13`) | 345 → 355 (`+10`) | 330 → 341 (`+11`) | `0` | 8 | 23 → 20 | Placed `n=12` (`cause_fire=4`): `CIV` TP **`2/4 → 3/4`** (`75%`); `vh=15 m`: `CIV 0`, `VAN +2`, `ENG +8` |
| Uiseong-Andong & Yeongdeok 2025 | 30,733 cell-ticks (`421` cells, `vh=15 m`) | 10,440 → 10,442 (`+2`) | 5,065 → 5,066 (`+1`) | 4,666 → 4,674 (`+8`) | `0` | 165 | 1,776 → 1,816 | `RD1–RD12` **`12/12`** both; `vh=8 m`: `CIV +27`, `VAN +9`, `ENG +22` |
| Uljin-Samcheok 2022 | 3000 seg-ticks (24 h, `vh=15 m`) | 242 → 243 (`+1`) | 207 → 208 (`+1`) | 192 → 194 (`+2`) | `0` | 6 | 19 → 21 | `vh=6 m`: `CIV +10`, `VAN +5`, `ENG +7` |
| Gangneung 2023 | 1824 seg-ticks (8 h, `vh=15 m`) | 289 → 293 (`+4`) | 277 → 277 (`+0`) | 274 → 277 (`+3`) | `0` | 2 | 6 → 5 | `vh=6 m`: `CIV +6`, `VAN +1`, `ENG +3` |

Across **every fire and every vehicle class**, G4 produced **0 blocked-to-open flips** (strictly conservative thermal tightening) and preserved exact vehicle-class monotonicity (`CIV >= VAN >= ENG`). Under chaparral/shrub canopy (`vh=4 m`) or moderate coastal/low pine (`vh=6–8 m`), the physical radiant-heat thresholds (`2.5 / 7.0 / 12.5 kW/m^2`) and tilted-wide flame geometry dominate over the `8 * V_h` safety-zone setback, generating hard open-to-blocked flips (e.g., Eaton `CIV +13`, Uiseong `vh=8 m` `CIV +27`). Under tall `vh=15 m` conifer defaults, the `8 * V_h = 120 m` setback (amplified by Campbell–Butler `delta`) already masks most near-field radiant-heat increases, shifting G4's incremental effect primarily into the asymmetric `[0.50, 0.70)` avoidance / `human review` band.

### 1.5 Simulated Multi-Trip Fleet Rescue Comparison (`F=4`, `C_van=8`, `tau_load=600 s`)

| Fire | Proxy CTM + Proxy Demand | Calibrated CTM + Proxy Demand (congestion only) | Calibrated CTM + Overlay Demand (joint) |
| :--- | :---: | :---: | :---: |
| Camp Fire 2018 | 456 / 1,756 (58 trips) | 444 / 1,756 (56 trips) | 413 / 2,187 (58 trips) |
| Palisades 2025 | 368 / 7,624 (46 trips) | 440 / 7,624 (55 trips) | 755 / 2,138 (104 trips) |
| Eaton 2025 | 1,096 / 14,144 (137 trips) | 1,144 / 14,144 (143 trips) | 806 / 3,591 (115 trips) |
| Uiseong-Andong & Yeongdeok 2025 | 360 / 1,008 (46 trips) | 332 / 1,008 (42 trips) | 340 / 1,224 (44 trips) |
| Uljin-Samcheok 2022 | 276 / 764 (38 trips) | 520 / 764 (70 trips) | 392 / 1,104 (55 trips) |
| Gangneung 2023 | 552 / 816 (69 trips) | 524 / 816 (66 trips) | 311 / 400 (53 trips) |

---

## 2. Detailed Regional Findings

### 2.1 Stage 1 — Camp Fire 2018 (Paradise / Magalia / Concow, CA)

- **Real Census Overlay (`147/147` origins matched, `14` tracts, `0` fallbacks):** ACS 2014–2018 population **`67,967`** (vs. flat proxy `26,460`; 2010 Decennial `65,687`; post-fire 2020 Decennial reference `38,595`, `-29,372`), including `16,162` age 65+ (`23.8%`), `13,268` with a disability, and `1,704 / 27,816` zero-vehicle households. Excluding the three east-Chico edge tracts (`06007000901/03/04`) yields the 11-tract Ridge/Concow sensitivity (`51,403` pop across 136 origins, bracketing NIST TN 2252 Table 56 CDP sum `39,957`), which selects the exact same best `(3600 s, 1.8)` parameters and identical RMSE/MAE (`peak_q = 15,451` vs. `19,661`).
- **Calibration Gain vs. NIST TN 2252:** Replacing the flat proxy `(3600, 2.2)` with real ACS demand at `(3600, 1.8)` reduces 5-corridor travel-time RMSE from **`59.84 min`** to **`51.67 min`** (`-13.6%`) and MAE from **`48.52 min`** to **`39.29 min`** (`-19.0%`). Under the proxy, three interior Paradise segments (`TD-058`, `TD-078`, `TD-042`) remained uncongested at `1.00×`; under real Census demand they congested to `2.44×`, `4.57×`, and `4.93×`. Full-artery peaks reached `Skyway 91.2 min (3.64×)`, `Clark Rd 95.7 min (6.00×)`, `Pentz Rd 94.8 min (4.44×)`, and `Neal Rd 38.2 min (2.15×)`.

| NIST TN 2252 Benchmark Segment | Free-Flow (min) | Observed (min) | Proxy Peak (min) | Real Best Peak (min) | Real Mult | Signed Err (min) |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: |
| `Clark_Wagstaff_to_Skyway_Neal_TD058` | 6.93 | 120.0 | 6.93 | 16.90 | 2.44× | -103.10 |
| `Bille_Skyway_to_PPD_TD078` | 3.65 | 60.0 | 3.65 | 16.68 | 4.57× | -43.32 |
| `Bille_Pentz_to_Clark_TD042` | 2.25 | 30.0 | 2.25 | 11.08 | 4.93× | -18.92 |
| `Neal_Rd_Wayland_to_99` | 14.32 | 44.1 | 29.70 | 29.70 | 2.08× | -14.40 |
| `Skyway_lower_Neal_to_Chico` | 16.73 | 60.0 | 28.95 | 43.28 | 2.59× | -16.72 |

- **Why residual bias remains negative (`-39.29 min`):** Observed 12–17× standstill trips (`TD-058`, `TD-078`) exceed frozen `src/ctm_traffic.py`'s `MAX_CTM_SLOWDOWN_MULT = 7.5` crawl cap, and `Neal_Rd_full` onset error (`-165 min`, vs. `5–20 min` on Pentz/Clark/Skyway) reflects static `75%/25%` routing loading Neal immediately instead of after the 11:00 PST law-enforcement diversion off Skyway.
- **PASS-4 v3:** On `218` placed observations (`195` blocked, `23` passable, 500 m holdout, `wind_ellipse`, `vh=15 m`, Copernicus DEM), G4 kept `CIV` TP `110/195` (`56.41%`) and TN `18/23` (`78.26%`) unchanged while adding `16` `CIV` cases into the `[0.50, 0.70)` avoid band (`pos_blocked_or_avoid_rate = 61.03%`). Burnovers: `17/23` blocked under both legacy and G4.

### 2.2 Stage 2 — Palisades Fire 2025 & Eaton Fire 2025 (Los Angeles County, CA)

- **Palisades 2025 (`15,052` nodes, `747` input blocks -> `634` unique origins, ERA5 max gust `23.9 m/s`, sustained `10.2 m/s`):** ACS 2020–2024 total `94,757` (vs. flat proxy `114,120`, 2020 block footprint `64,382`). Best `(5400 s, 2.6)` improved onset-timing RMSE from `132.37` to **`123.77 min`** (3/4 matched; MAE `124.33` → `116.00 min`), with `Palisades_Dr` `3.97×`, `Sunset_Blvd` `2.99×`, `PCH_Sunset_to_SantaMonica` `4.09×`, and `Chautauqua_to_PCH` `6.48×`. Under `vh=4 m` chaparral, G4 added `+4` `CIV`, `+2` `VAN`, and `+1` `ENG` open-to-blocked flips across `1,056` corridor segment-ticks.
- **Eaton 2025 (`15,378` nodes, `1,355` input blocks -> `1,177` unique origins, ERA5 max gust `20.7 m/s`, sustained `8.9 m/s`):** ACS 2020–2024 total `163,247` (vs. flat proxy `211,860`, 2020 block footprint `124,969`). Best `(5400 s, 2.6)` improved onset-timing RMSE from `495.16` to **`459.47 min`** (2/3 matched; MAE `370.50` → `340.50 min`). The large absolute offset is dominated by `Fair_Oaks_south` (documented blocked at `+719 min`, `06:14 PST` Jan 8 during the delayed west-of-Lake fire expansion and alert issuance documented in CA State Auditor 2025-114) compared against a single-wave `t=0` mobilization. Under `vh=4 m`, G4 added **`+13` `CIV`**, **`+10` `VAN`**, and **`+11` `ENG`** open-to-blocked flips across `1,104` segment-ticks, and raised `CIV` TP on placed fire-caused `ROAD_BLOCKED` events from **`2/4` (`50%`) to `3/4` (`75%`)**.
- **Important label caveat for Stage 2 placed events (`documented_placed_events_summary`):** In both Palisades (`n=9`) and Eaton (`n=12`), `label_blocked` was coded as `cause_fire == "yes"`. Consequently, `n_neg` (`8` in each fire) contains **non-fire or unclear-cause road blocks** (abandoned vehicles, downed trees, police/traffic blocks) rather than confirmed passable controls; `specificity` / `FPR` numbers in those small JSON fields should **not** be interpreted as false-alarm rates on open roads.

### 2.3 Stage 3 — South Korean Wildfires (2025, 2022, 2023)

- **Stage 3a — Uiseong–Andong & Yeongdeok 2025:** Real HRSL + MOIS 65+ demand (`47,423` pop, `10,388` 65+ vs. flat proxy `15,120`) and exact KMA ASOS stations (`136: 2,774`, `276: 4,345`, `277: 12,372`, `278: 11,242` cell-tick assignments). Directed-carriageway tracing resolved `Exp 30` EB/WB (`27.4 km`, `1.00×`) and `Exp 55` NB/SB (`27.9 km`, `1.00×`), while two-lane National Routes congested (`Route 5 NB 1.67×`, `Route 34 EB 2.43×`, onset MAE `245.0 min`, 1/4 matched). The lack of simulated expressway queuing before blockage is qualitatively consistent with the locally cached derived KEC Dataset 148 15-min VDS summary (`20/24` covered blocked conzone-directions had blockage runs vs. `3/46` controls; median pre-onset surge ratio **`0.11`**). PASS-4 v3 (`421` unique 375 m cells × `73` ticks = `30,733` evals, `vh=15 m` gust) detected **`12/12` `RD1–RD12` events** under both legacy and G4 (`ROUTE7_YD` `0.0 min` offset at `21:00 KST`; `RD9–RD12` leads `-69, -25, -58, -44 min`). At `vh=8 m`, G4 flips jumped to `CIV +27`, `VAN +9`, `ENG +22`. *(API probe clarification: `data.ex.co.kr` returned HTTP `400` without a User-Agent header; with a User-Agent and `key=test` it returned HTTP `200`, but ignored `sumDate=20250325` and served only the live-day `20261218` aggregate — logged accurately in `NEEDS.md`.)*
- **Stage 3b — Uljin–Samcheok 2022 (incl. Okgye–Donghae):** OSM Overpass LCC graph `2,454` nodes / `3,655` edges; ERA5 max gust **`26.4 m/s`** (sustained `12.28 m/s`); published-summary pop `45,464` (`is_real_data=false`, pending KOSIS CSV). Corridors resolved (`6`/6): `Route7_Uljin_to_Hosan_NB` 27.1 km (1.97×), `Route7_Hosan_to_Samcheok_NB` 33.0 km (1.65×), `Route7_Hosan_to_Uljin_SB` 27.0 km (4.19×), `Route36_Uljin_to_West` 33.8 km (1.40×), `Donghae_Expwy_Okgye_to_Donghae_SB` 16.3 km (1.52×), `Donghae_Expwy_Donghae_to_Okgye_NB` 16.2 km (1.00×). Documented blockage-point checks at `vh=15 m`: `UJ_HOSAN_R7` (2022-03-04 18:00 KST, gust 11.5 m/s, fail-safe unobserved, last obs 241.0 min prior, `CIV` leg=True/g4=True, `p=0.25`), `DH_OKGYE_DONGHAE` (2022-03-05 08:00 KST, gust 15.8 m/s, fail-safe unobserved, last obs 290.0 min prior, `CIV` leg=True/g4=True, `p=0.25`).
- **Stage 3c — Gangneung 2023 (Nangok-dong / Gyeongpo):** OSM Overpass LCC graph `1,591` nodes / `3,033` edges; ERA5 max gust **`29.1 m/s`** (sustained `15.78 m/s`); published-summary pop `15,592` (`is_real_data=false`, pending KOSIS CSV). Corridors resolved (`6`/6): `Route7_Gyeongpo_to_South` 7.5 km (3.34×), `Route7_South_to_Gyeongpo` 7.5 km (3.34×), `Gyeongpo_to_IceArena` 3.8 km (5.13×), `Haean_ro_coastal_SB` 5.9 km (1.73×), `Nangok_to_GangneungIC` 6.2 km (1.06×), `Donghae_Expwy_BukGN_to_GN` 9.1 km (2.05×). Documented blockage-point checks at `vh=15 m`: `GN_R7_JEUMU` (2023-04-11 09:00 KST, gust 29.1 m/s, observed, `CIV` leg=True/g4=True, `p=0.0`).
- **Interpretation note for Stages 3b and 3c:** In Uljin–Samcheok, the large onset MAE (`782.50 min`) reflects single-wave `t=0` departure (`2022-03-04 11:30 KST`) compared against `UJ_HOSAN_R7` (`+390 min`) and `DH_OKGYE_DONGHAE` (`+1,230 min`, triggered by the separate overnight Okgye ignition KFS `#108684` at `2022-03-05 01:08 KST`). Both Uljin blockage timestamps also fell just beyond PASS-4 v3's 240-min residence-plus-clearance interval (`241 min` and `290 min` after the preceding polar VIIRS pass), triggering the fail-safe unobserved response (`telemetry_obs=false`, `p=0.25`) rather than an active-flame hit. In Gangneung, `GN_R7_JEUMU` at `09:00 KST` (`telemetry_obs=true`, `CIV p=0.0`, `VAN p=0.0`, `ENG p=0.0002`) reflects 30-min downwind `wind_ellipse` propagation from the `08:30 KST` KFS ignition anchor (`#194264`) under `29.1 m/s` ERA5 gusts, prior to the first NOAA-20 VIIRS pass at `13:04 KST` (`4.5 h` gap). For Gangneung OSM coverage, `8/9` tiles succeeded (`1,138` ways, 100% of land-bearing tiles; only the open East Sea sub-tile `2_2_s1` returned HTTP 504); Uljin–Samcheok succeeded on `10/10` tiles (`1,675` ways).

---

## 3. Key Cross-Cutting Limitations & Dead Ends

1. **CTM crawl-speed ceiling (`7.5×`):** Frozen `src/ctm_traffic.py` caps edge slowdown at `MAX_CTM_SLOWDOWN_MULT = 7.5`, structurally preventing reproduction of 12–17× standstill speeds observed in Camp Fire (NIST TN 2252 `TD-058`, `TD-078`).
2. **Single-wave departure & static routing:** All 6 fires start evacuation as a single mobilization wave at `t=0` with static `75%/25%` shortest/alternate routing. This misses delayed alert zones (Eaton `Fair_Oaks_south` `+719 min`) and dynamic law-enforcement diversions (Camp Fire `Neal Rd` `11:00 PST`, `-165 min` simulated onset error).
3. **Polar VIIRS revisit gaps (especially Gangneung 2023):** Gangneung ignited at `08:30 KST` and was extinguished at `16:37 KST`, while the first NOAA-20 VIIRS pass occurred at `13:04 KST` (`4.5 h` gap, `11` detections total). No Himawari AHI archive was ingested here.
4. **Gated / real-time-only traffic and weather feeds:** Caltrans PeMS D3/D7, Korea Expressway `data.ex.co.kr`, and Korea ITS `openapi.its.go.kr` all expose only rolling current-day data without registered portal credentials/batch exports, and KMA API Hub returned HTTP `401` without `KMA_APIHUB_AUTH_KEY`. Full details, exact URLs, and observed HTTP statuses are recorded in `NEEDS.md` Section 4.
5. **Korea 2022/2023 Overpass & KOSIS:** Multiple public Overpass mirrors returned HTTP 502/403/timeout for South Korea; `maps.mail.ru` succeeded via gzip-compressed tiled queries (`<= 25 s` each), with exact tile coverage recorded in each fire's `osm_provenance.json`. Sub-municipal KOSIS CSV exports remain gated (`is_real_data=false` on Stages 3b and 3c).

---

## 4. Summary of Gated Resources (`NEEDS.md` Section 4)

| Resource | Env / Key Needed | Observed Public Probe | Impact on Exp 9 |
| :--- | :--- | :--- | :--- |
| US Census JSON API | `CENSUS_API_KEY` | HTTP `302` → `missing_key.html` | Replaced cleanly by official keyless `www2.census.gov` + TIGERweb + Census Reporter |
| Caltrans PeMS D3/D7 5-min archives | Full PeMS portal | HTTP `200`, rolling current-day only | Camp uses NIST TN 2252 + Appendix G; LA fires have `travel_time_mae_min=null` |
| Korea Expressway (`data.ex.co.kr`) | `EX_API_KEY` / batch CSV | HTTP `200` with UA, ignores `sumDate` (`key=test`) | Stage 3a uses cached derived KEC Dataset 148 VDS tables; 2022 Donghae raw VDS missing |
| Korea ITS (`openapi.its.go.kr`) | `ITS_API_KEY` + portal | HTTP `200` 20-item live sample only | Historical Route 7 / 36 / Gyeongpo link speeds missing |
| KMA API Hub ASOS | `KMA_APIHUB_AUTH_KEY` | HTTP `401 Unauthorized` | Stage 3a uses cached ASOS `136/276/277/278`; Stages 3b/3c use ERA5 reanalysis |
| KOSIS / MOIS Open API | `KOSIS_API_KEY` / `DATA_GO_KR_KEY` | Not configured (`keys.env` empty) | Stages 3b/3c flagged `is_real_data=false` (`published_summary_pending_kosis_csv`) |

