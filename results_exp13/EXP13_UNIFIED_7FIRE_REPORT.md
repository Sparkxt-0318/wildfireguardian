# Experiment 13 Technical Report: Unified 7-Fire, 3-Biome Hardened Routing, Corridor-Lift, and Exact Time-Dependent MILP Rescue Benchmark

- **Protocol Reference:** `results_exp13/PROTOCOL_EXP13_UNIFIED_BENCHMARK.md` (`exp13.protocol.v1`, pre-registered prior to execution)
- **Unified Summary Artifact:** `results_exp13/all_7fires_unified_summary.json` (`generated_utc: 2026-12-19T07:00:28Z`)
- **Contention-Free 1-Core Latency Artifact:** `results_exp13/g2_1core_latency_audit.json` (`generated_utc: 2026-12-19T01:08:15Z`)
- **Step 0 Data Provenance Manifest:** `data_exp13/step0_manifest.json` (`updated_utc: 2026-12-19T00:43:26Z`)
- **Compute Provenance:** GCP project `wildfireguardian-isef` (`gs://wildfireguardian-isef-data`, Spot VM `wfg-compute-spot`, `e2-standard-16`, `us-central1-a`, verified `TERMINATED` upon completion; `OMP/OPENBLAS/MKL/VECLIB/NUMEXPR_NUM_THREADS=1` per worker)
- **Zero Per-Fire Layer 3 Tuning:** All `7` historical wildfires and `21` fire-sensor pairs executed with identical locked Layer 3 routing hyperparameters (`lag_safety_buffer_s = 1800.0 s`, `gate_hold_horizon_s = 300.0 s`, `n_dispersion_batches = 6`, `gate_prob_threshold = 0.90`, `G_lift` risk buckets `B = 10`, primary rescue fleet `F = 4, C_van = 8, tau_load = 600 s`).
- **Model-Output Scope Disclaimer:** Every traffic, queue, travel-time multiplier, passability, corridor-entropy, leave-by, simulated entrapment, and assisted-rescue number in this report is strictly a **model output on reconstructed fire timing in simulated scenarios**. None of these figures are claims about real-world outcomes for real people.

---

## Executive Summary

Experiment 13 evaluates WildfireGuardian's unified, forecast-agnostic, three-layer evacuation and assisted-rescue architecture end-to-end across **7 historical wildfires spanning 3 distinct fire biomes** (California montane/chaparral Santa Ana WUI, Hawaii tropical C4 grass downslope-wind WUI, and South Korea temperate mountain and coastal *Pinus densiflora* WUI) and **3 sensor tiers per fire** (`historical_oracle`, `pass4_viirs_polar`, and `pass4_geo_m03`), totaling **21 fire-sensor pairs**, **160,942 directed road edges**, **2,222 evacuation origins**, **448,476.9 modeled residents**, and **11,022 assisted-pickup demand residents**.

Key audited outcomes (model outputs on reconstructed timing in simulated scenarios):
1. **Gate `G1` (Physical and Mathematical Invariants): `PASS` (`7/7` fires, `21/21` pairs, `100%`).** Zero civilian or VAN FIFO travel-time violations (`0`), zero `CIV <= VAN <= ENG` passability monotonicity violations (`0`), zero false last-exit lockouts (`0`), zero VAN entrapments (`0`), `100%` (`168/168`) independent second-pass edge-by-edge dynamic trip certifications (`verify_td_trips_valid`), exact `0.0` injected-demand parity across `S1` through `S4`, and maximum CTM relative mass-conservation error **`5.62e-14`** (`< 1.0e-12`).
2. **Gate `G2` (Contention-Free 1-Core Operational Latency): `PASS` (`7/7` fires, `100%`).** Full unpruned road-graph single-core `S4` updates stay `<= 5.8628 s` (threshold `<= 10.0 s`), including **`0.5116 s` (Oracle) / `0.4000 s` (`M03`)** on Uiseong-Andong's **`43,826`-edge** graph. Hub-and-Layer Corridor-Lift (`G_lift`, `B = 10` risk buckets) reverse routing runs in **`5.49 ms` to `129.51 ms`** (`<= 1.0 s` threshold; `51.87 ms / 92.62 ms` on Uiseong `43,826` edges). Exact HiGHS TD MILP (`F = 4`) 1-core solve wall time across `42` `S3`/`S4` solves has median **`6.66 s`** (p95 `37.70 s`, max `60.34 s` on Eaton's `1,177`-origin `pass4_geo_m03` grid with `D_cong` ranking and full warm-start origin retention, well within the `300 s` replanning cadence).
3. **Gate `G3` (Two-Stage Gate Safety and MILP Monotonicity): `PASS` (`7/7` fires, `21/21` pairs, `100%`).** Under the locked `1800 s` safety buffer and `300 s` hold horizon, civilian gating safety (`S4_entrapped <= S3_entrapped + 1e-6`) passed **`21/21` nominal pairs and `42/42` `[-30, 0, +30] min` arrival-lag shift runs (`0` regressions)**. With representative congested travel-time `D_cong` marginal cycle-rate candidate ranking (preserving `D_min` strictly for sound FIFO lower bounds) and certified warm-start dominance (`additional_incumbents` + `baseline_incumbent`), exact MILP achieved **`63/63` (`100%`) strict `S4 >= S3` monotonicity** across `F in {2, 4, 8}`, **`42/42` (`100%`) `MILP >= Greedy` dominance** at `F = 4` (including `eaton_2025 | pass4_viirs_polar`: **`408 -> 453`** vs. Greedy `393 -> 419`), eliminated **`7/21` (`33.3%`)** legacy Greedy `S4 < S3` non-monotone dips, and lifted pooled `F = 4` simulated rescues by **`+38.2%` in `S3` (`7,127 -> 9,851`, `+2,724`)** and **`+37.0%` in `S4` (`7,461 -> 10,224`, `+2,763`)**.
4. **Geostationary `M03` Upgrade Impact:** On **Gangneung 2023**, Step 0's `280/280` 2-minute GK-2A `L1*` scans (`187` thermal anomalies, `max_T38 = 373.28 K`) + `30 m` CopDEM30 + `L2*` moisture bridged the `4.5 h` polar `VIIRS` overpass gap (`11` detections) and lifted `MILP F = 4` simulated rescue **`+90.1%` (`91 -> 173`) in `S3`** and **`+117.6%` (`91 -> 198`) in `S4`** at `0.0` simulated civilian entrapment. On **Camp Fire 2018**, GOES-16 `M03` cut `S3`/`S4` simulated peak queue **`-31.7%`** (`25,249 -> 17,233`) and entrapment **`-8.5%`** (`11,975.6 -> 10,957.9`). On **Eaton 2025**, GOES-18 `M03` cut `S3`/`S4` peak queue **`-8.7%`** (`23,945 -> 21,871`) and lifted `MILP F = 4` rescue **`+24.5%` / `+17.7%`** (`408 -> 508` / `453 -> 533`). On **Uiseong 2025**, GK-2A `M03` cut `S3`/`S4` entrapment **`-19.7%`** (`640.1 -> 513.9`), while honestly exposing the coarse `2 km` pixel trade-off on assisted rescue (`412 -> 259`) and on **Palisades 2025** (`846 -> 742` rescue, `+117.5` simulated entrapped vehicles vs. polar `VIIRS`).
5. **Partial Compliance and Buffer Robustness:** Across all `14` primary/oracle compliance sweeps (`56` mixed-compliance CTM runs), `p = 0.50` driver compliance retained a median **`60.9%`** of peak-queue relief, **`52.4%`** of entrapment reduction, and **`67.9%`** of arrival gain (`87.0% / 77.2% / 84.3%` at `p = 0.75`). Across `42` `[-30, 0, +30] min` arrival-lag shift runs, `S4` maintained `0.0000` added civilian entrapment everywhere while trimming premature gate activations compared to the unbuffered `0 s` baseline (`420 -> 377` gate ticks across all 21 pairs).

---

## (a) 7-Fire x 3-Biome Dataset Matrix and Step 0 Upgrade Provenance

All Step 0 public data upgrades were fetched strictly from keyless official archives into `data_exp13/` (`data_exp13/step0_manifest.json`) without modifying any frozen directory (`data_cache/`, `data_exp9/`, `results/`, `results_exp10/`). Sibling read-only caches required for self-contained GCP execution were staged into `data_exp13/cloud_stage/` (`66` files, `98.78 MB`, `missing_required = []`).

### Table 1: Unified 7-Fire x 3-Biome Dataset and Demographics Inventory

| # | `fire_id` | Region and Biome | Graph (`N / E`) | Origins / Shelters / Corridors | CTM Cells (`H`) | Scenario `(t_mob_s, occ, vh_m)` | Modeled Pop / Assisted Demand | Real Census/MOIS Data |
|---|---|---|---|---|---|---|---|---|
| 1 | `camp_fire_2018` | CA: Montane conifer / foothill chaparral | `14,440 / 32,722` | `147 / 322 / 9` | `1,481` (`8 h`) | `(3600 s, 1.8, 15.0 m)` | `67,967` / `2,187` | Yes (ACS 2014-2018, 14 tracts) |
| 2 | `palisades_2025` | CA: Coastal chaparral / Santa Ana WUI | `15,052 / 34,433` | `634 / 8 / 6` | `3,327` (`12 h`) | `(5400 s, 2.6, 4.0 m)` | `94,757` / `2,138` | Yes (ACS 2020-2024 + Decennial) |
| 3 | `eaton_2025` | CA: Foothill urban-wildland / Santa Ana WUI | `15,378 / 35,395` | `1,177 / 8 / 11` | `5,446` (`12 h`) | `(5400 s, 2.6, 4.0 m)` | `163,247` / `3,591` | Yes (ACS 2020-2024 + Decennial) |
| 4 | `lahaina_2023` | HI: Tropical C4 non-native grass / downslope wind | `3,156 / 7,878` | `45 / 15 / 1` | `325` (`8 h`) | `(3600 s, 2.2, 2.0 m)` | `14,027` / `378` | Yes (**Step 0**: Maui ACS 2020-2024) |
| 5 | `uiseong_yeongdeok_2025` | KR: Temperate mountain *Pinus densiflora* | `23,158 / 43,826` | `84 / 12 / 3` | `1,486` (`8 h`) | `(5400 s, 2.6, 15.0 m)` | `47,422.9` / `1,224` | Yes (HRSL 2 km + MOIS 65+) |
| 6 | `uljin_samcheok_2022` | KR: Coastal mountain *Pinus densiflora* | `2,454 / 3,655` | `64 / 5 / 2` | `1,103` (`24 h`) | `(3600 s, 1.8, 15.0 m)` | `45,464` / `1,104` | No (published MOIS summary, pending KOSIS CSV) |
| 7 | `gangneung_2023` | KR: Coastal pine / wind-driven urban interface | `1,591 / 3,033` | `71 / 5 / 5` | `325` (`8 h`) | `(5400 s, 2.2, 15.0 m)` | `15,592` / `400` | No (published MOIS summary, pending KOSIS CSV) |
| **Total** | **7 historical fires** | **3 biomes (CA, HI, KR)** | **`75,229 / 160,942`** | **`2,222 / 375 / 37`** | **`13,493`** | **Zero Layer 3 tuning** | **`448,476.9` / `11,022`** | **`5/7` real Census/HRSL (`92.7%` of demand)** |

### Table 2: Step 0 Public Data Upgrade SHA-256 Provenance (`data_exp13/step0_manifest.json`)

| Fire | Upgrade Layer | Source Archive | Key Quantitative Check | SHA-256 (first 16 hex) |
|---|---|---|---|---|
| `lahaina_2023` | Maui County Census tracts + ACS 5-yr (`acs2024_5yr`) | TIGERweb 2020 (`STATE=15, COUNTY=009`) + Census Reporter API (`B01001`, `B18101`, `B25044`) | `45/45` origins across `5` tracts; `pop = 14,027`, `65+ = 2,858`, `disab = 1,575`, `zv_hh = 371`, `pickup_demand = 378`, `conservation_rel_err = 0.0` | `4e3c66d6dbb0a472` |
| `palisades_2025` | GOES-18 ABI `C07/C14` 5-min `L1*` | Microsoft Planetary Computer (`goes-cmi`, `G18`) | `21/21` scans (`[21, 29, 29]`), `max_Tmir = 411.03 K`, `682` causal `L1*` anomalies | `ef17779ff0cff3bd` |
| `palisades_2025` | `L2*` ERA5-Land hourly + MODIS `MOD09A1` NDII | Open-Meteo Archive API + MPC `modis-09A1-061` | ERA5 `[3, 3, 72]` (`RH_min = 5.0%`, `SM_med = 0.081`); `MOD09A1.A2024353` (`[36, 58]`, `NDII_med = 0.0841`) | `6ee4cf61d761ea95` / `8b77170db9fa4bca` |
| `uljin_samcheok_2022` | `30 m` Copernicus DEM GLO-30 | MPC `cop-dem-glo-30` TiTiler | `[960, 560]`, elev `-2.3 m` to `1,343.7 m` (eliminated `dem = None` fallback) | `1b7d62139fd02276` |
| `uljin_samcheok_2022` | `L2*` ERA5-Land hourly + MODIS `MOD09A1` NDII | Open-Meteo Archive API + MPC `modis-09A1-061` | ERA5 `[4, 3, 72]` (`RH_min = 13.0%`, `SM_med = 0.1665`); `MOD09A1.A2022049` (`[162, 102]`, `NDII_med = -0.0944`) | `502e4cb3eea733df` / `7696dc90180693c6` |
| `uljin_samcheok_2022` | GK-2A AMI L1B LA probe (`2022-03-04/05`) | `noaa-gk2a-pds` public S3 bucket | **`0` scans (`empty_on_archive`, `27` hours probed):** public `AMI/L1B/LA/` archive begins at `202302/`; recorded transparently with zero fabrication | `N/A (empty_on_archive)` |
| `gangneung_2023` | `30 m` Copernicus DEM GLO-30 | MPC `cop-dem-glo-30` TiTiler | `[450, 390]`, elev `-1.0 m` to `318.3 m` (eliminated `dem = None` fallback) | `27ca0f063e24bfef` |
| `gangneung_2023` | GK-2A AMI L1B LA 2-min `L1*` (`sw038` + `ir105`) | `noaa-gk2a-pds` public S3 bucket (`202304/`) | **`280/280` scans** (`[280, 20, 22]`, `120 s` cadence), `max_T38 = 373.28 K`, `187` causal `L1*` thermal anomalies | `3aad1692d5f3f309` |
| `gangneung_2023` | `L2*` ERA5-Land hourly + MODIS `MOD09A1` NDII | Open-Meteo Archive API + MPC `modis-09A1-061` | ERA5 `[3, 3, 72]` (`RH_min = 13.0%`, `SM_med = 0.219`); `MOD09A1.A2023089` (`[27, 29]`, `NDII_med = -0.0780`) | `d8a844ad6a0098d7` / `e80e8c0cefffc7e4` |

*(Note on Step 0 resilience: an initial transient `30 s` read timeout from `archive-api.open-meteo.com` affected `l2_era5_hourly` on Palisades, Uljin, and Gangneung; one clean resume retry of `fetch_exp13_upgrades.py` populated all three grids from per-scan checkpoints with zero errors remaining in `step0_manifest.json`.)*

---

## (b) Hard Verification Gates (`G1`-`G3`) and Contention-Free 1-Core Latency Audit

### Table 3: Pre-Registered Verification Gates Scorecard (`all_7fires_unified_summary.json`)

| Gate | Pre-Registered Criterion | Audited Result Across 7 Fires / 21 Fire-Tier Pairs | Verdict |
|---|---|---|---|
| `G1` | CTM mass rel err `< 1.0e-12`; `0` FIFO, monotonicity, false-lockout, and VAN-entrapment errors; `100%` edge-by-edge MILP trip certification; strict Layer 3 decoupling; zero edits to frozen files vs. `2ae1507` | `max_mass_err = 5.62e-14`, `fifo = 0`, `mono = 0`, `lockouts = 0`, `van_entrap = 0`, `168/168` (`100%`) `verify_td_trips_valid` OK, `0` Layer 1/2 physics imports in Layer 3, `0` frozen-path diffs vs. `2ae1507` | **`PASS` (`7/7` fires)** |
| `G2` | Strict 1-core full-graph `S4` update `<= 10.0 s` and `G_lift` reverse routing `<= 1.0 s` across all 7 fires (up to `43,826` edges); document 1-core `MILP F = 4` solve wall time (target `<= 10.0 s`) | `max_S4 = 5.8628 s` (`<= 10.0 s`), `max_Glift = 0.12951 s` (`<= 1.0 s`); Uiseong `43,826` E: `S4 = 0.5116 s / 0.4000 s`, `G_lift = 51.87 ms / 92.62 ms`; `MILP F = 4` (`n = 42`): median `6.66 s`, p95 `37.70 s`, max `60.34 s` (`24/42 <= 10.0 s`, `42/42 <= 60.34 s` vs. `300 s` cadence) | **`PASS` (`7/7` fires)** |
| `G3` | (1) `S4_entrapped <= S3_entrapped + 1e-6` on `100%` of `(fire, tier, lag_shift)` runs; (2) `MILP_S4 >= MILP_S3` on `100%` of `(fire, tier, F)` tuples; (3) `MILP >= Greedy` at `F = 4` on `100%` of pairs | (1) Civilian safety: **`PASS` (`21/21` nominal + `42/42` lag shifts, `max_delta = +0.0000`)**; (2) `MILP S4 >= S3`: **`PASS` (`63/63` across `F in {2, 4, 8}`)**; (3) `MILP >= Greedy` at `F = 4`: **`PASS` (`42/42`, `100.0%`, pooled `9,851 -> 10,224` vs. Greedy `7,127 -> 7,461`)** | **`PASS` (`7/7` fires)** |

### Table 4: Contention-Free 1-Core Full-Graph Latency Audit (`g2_1core_latency_audit.json`, `OMP/OPENBLAS/MKL=1`)

Measured sequentially on a single pinned CPU core across representative ticks `{0, 1800, 3600, 7200} s` on the **complete unpruned OSM/Overture road graph** of each fire (`total_wall_s = 194.25 s` for the entire 7-fire audit):

| Fire (`N / E`) | Sensor Tier | Adapter Med / Max (s) | Locked `S4` Router Med / Max (s) | `G_lift` (`B = 10`) Rev Med / Max (ms) | `MILP F = 4` `S3 / S4` Wall (s) | `G2` Status |
|---|---|---|---|---|---|---|
| `uiseong_yeongdeok_2025` (`23,158 / 43,826`) | `historical_oracle` | `0.227 / 0.390` | `0.489 / 0.512` | `51.1 / 51.9` | `4.63 / 5.33` | `PASS` |
| `uiseong_yeongdeok_2025` (`23,158 / 43,826`) | `pass4_geo_m03` | `9.877 / 10.975` | `0.321 / 0.400` | `73.1 / 92.6` | `7.24 / 7.83` | `PASS` |
| `eaton_2025` (`15,378 / 35,395`, `1,177` orig) | `historical_oracle` | `0.186 / 0.195` | `5.297 / 5.863` | `88.8 / 91.6` | `15.50 / 16.06` | `PASS` |
| `eaton_2025` (`15,378 / 35,395`, `1,177` orig) | `pass4_geo_m03` | `7.013 / 7.885` | `1.060 / 2.873` | `85.7 / 129.5` | `31.65 / 60.34` | `PASS` |
| `palisades_2025` (`15,052 / 34,433`, `634` orig) | `historical_oracle` | `0.177 / 0.289` | `1.312 / 1.546` | `47.9 / 48.0` | `23.29 / 28.59` | `PASS` |
| `palisades_2025` (`15,052 / 34,433`, `634` orig) | `pass4_geo_m03` | `2.993 / 8.035` | `0.571 / 3.087` | `63.1 / 100.1` | `28.43 / 23.60` | `PASS` |
| `camp_fire_2018` (`14,440 / 32,722`, `147` orig) | `historical_oracle` | `0.203 / 0.262` | `0.536 / 0.755` | `46.7 / 48.8` | `20.80 / 14.31` | `PASS` |
| `camp_fire_2018` (`14,440 / 32,722`, `147` orig) | `pass4_geo_m03` | `8.616 / 8.755` | `0.286 / 0.300` | `63.3 / 65.8` | `18.68 / 18.97` | `PASS` |
| `lahaina_2023` (`3,156 / 7,878`, `45` orig) | `historical_oracle` | `0.045 / 0.047` | `0.095 / 0.114` | `9.9 / 11.6` | `4.26 / 2.75` | `PASS` |
| `lahaina_2023` (`3,156 / 7,878`, `45` orig) | `pass4_geo_m03` | `1.243 / 1.397` | `0.064 / 0.069` | `12.3 / 14.5` | `0.41 / 0.48` | `PASS` |
| `uljin_samcheok_2022` (`2,454 / 3,655`, `64` orig) | `historical_oracle` | `0.021 / 0.023` | `0.051 / 0.063` | `5.7 / 7.8` | `6.16 / 5.96` | `PASS` |
| `uljin_samcheok_2022` (`2,454 / 3,655`, `64` orig) | `pass4_geo_m03` | `1.050 / 3.054` | `0.065 / 0.070` | `7.3 / 8.5` | `2.20 / 3.29` | `PASS` |
| `gangneung_2023` (`1,591 / 3,033`, `71` orig) | `historical_oracle` | `0.016 / 0.016` | `0.039 / 0.041` | `5.0 / 5.5` | `1.29 / 1.27` | `PASS` |
| `gangneung_2023` (`1,591 / 3,033`, `71` orig) | `pass4_geo_m03` | `1.455 / 1.471` | `0.036 / 0.040` | `6.6 / 8.7` | `4.70 / 3.42` | `PASS` |

Notice two operational scaling behaviors on 1 core:
- **Edge-count vs. origin-count scaling:** On the largest road graph (**Uiseong `43,826` edges**, `84` origins), locked `S4` updates finish in **`0.400-0.512 s`** (`~600x` faster than the `300 s` replanning time interval), and `G_lift` finishes in **`51.9-92.6 ms`**. The worst `S4` router latency (`5.863 s`) occurs on **Eaton** (`35,395` edges, **`1,177` origins**) because `DynamicEvacuationRouter` assigns multi-batch routes across `1,177` origin cohorts, while `G_lift`'s single-pass multi-source reverse Dijkstra resolves all `1,177` origins simultaneously in **`91.6-129.5 ms`** (`45x` faster than per-origin routing!).
- **Layer 2 adapter cost:** Full-graph `PASS4G4SpottingAdapter` evaluation over all `43,826` Uiseong edges with `21,884` deduplicated GK-2A/base points peaks at `10.975 s` on 1 core (still `3.7%` of a `300 s` cadence, and further reducible via corridor-filtered evaluation or parallel chunking).

---

## (c) Civilian CTM Routing (`S1`/`S2`/`S3`/`S4`) and `G_lift` Results Across All 7 Fires

All figures below are strictly **model outputs on reconstructed fire timing in simulated scenarios** under identical `SharedDynamicCTMNetwork` demand injection (`0.0` injected-demand diff across `S1`-`S4`) and locked `(1800 s, 300 s)` hardening.

### Table 5: Full 21-Pair Civilian CTM and `G_lift` Summary (`S1` Static, `S2` Single-Path Hazard, `S3` Dispersed, `S4` Gated Emergency)

| Fire | Tier | `S1 -> S2 -> S3/S4` Peak Queue (veh) | `S1 -> S2 -> S3/S4` Entrapped (veh) | `S3 vs S1 / S2` Peak Queue (%) | `S3 vs S1 / S2` Exposure (%) | `S3` Arrived (Rate) | `S2 -> S3` Switches | `S4` Gate Ticks (`HR` Ticks) | `G_lift` Rev / BW (ms) & Cut Alerts |
|---|---|---|---|---|---|---|---|---|---|
| `camp_fire_2018` | `historical_oracle` | `19,968 -> 16,493 -> 13,971` | `9,981.3 -> 8,331.7 -> 7,204.5` | `-30.0% / -15.3%` | `-13.2% / -20.4%` | `29,268.5` (`77.5%`) | `1,726 -> 1,932` | `0` (`96`) | `42.1 / 86.7` (`16` alerts) |
| `camp_fire_2018` | `pass4_viirs_polar` | `25,250 -> 22,712 -> 25,249` | `11,918.2 -> 11,749.3 -> 11,975.6` | `-0.0% / +11.2%` | `+0.3% / -8.6%` | `23,972.7` (`63.5%`) | `2,808 -> 562` | `1` (`93`) | `30.9 / 82.5` (`147` alerts) |
| `camp_fire_2018` | `pass4_geo_m03` | `21,147 -> 18,777 -> 17,233` | `11,044.1 -> 11,088.2 -> 10,957.9` | `-18.5% / -8.2%` | `+1.0% / -13.5%` | `23,808.0` (`63.0%`) | `1,876 -> 850` | `0` (`96`) | `44.3 / 93.5` (`81` alerts) |
| `palisades_2025` | `historical_oracle` | `19,174 -> 13,704 -> 12,246` | `4,408.4 -> 1,770.8 -> 1,615.8` | `-36.1% / -10.6%` | `-73.0% / -20.3%` | `32,799.3` (`90.0%`) | `13,462 -> 10,042` | `0` (`12`) | `46.4 / 100.7` (`69` alerts) |
| `palisades_2025` | `pass4_viirs_polar` | `22,375 -> 17,721 -> 21,304` | `4,684.4 -> 1,836.9 -> 1,871.9` | `-4.8% / +20.2%` | `-38.2% / +8.7%` | `32,543.2` (`89.3%`) | `18,256 -> 10,696` | `49` (`114`) | `33.2 / 185.1` (`634` alerts) |
| `palisades_2025` | `pass4_geo_m03` | `22,375 -> 17,721 -> 21,304` | `4,684.4 -> 1,836.9 -> 1,989.4` | `-4.8% / +20.2%` | `-42.1% / +14.3%` | `32,425.7` (`89.0%`) | `18,900 -> 12,602` | `36` (`114`) | `31.1 / 150.1` (`634` alerts) |
| `eaton_2025` | `historical_oracle` | `30,177 -> 20,943 -> 18,940` | `503.8 -> 211.2 -> 211.2` | `-37.2% / -9.6%` | `0.0% / 0.0%` | `45,815.4` (`73.0%`) | `23,040 -> 18,268` | `0` (`0`) | `90.4 / 162.5` (`1,177` alerts) |
| `eaton_2025` | `pass4_viirs_polar` | `32,486 -> 24,408 -> 23,945` | `503.8 -> 220.0 -> 174.1` | `-26.3% / -1.9%` | `-50.2% / +1.0%` | `44,769.7` (`71.3%`) | `43,402 -> 25,946` | `0` (`144`) | `17.6 / 124.3` (`1,177` alerts) |
| `eaton_2025` | `pass4_geo_m03` | `31,136 -> 21,194 -> 21,871` | `503.8 -> 213.0 -> 197.4` | `-29.8% / +3.2%` | `-50.8% / -14.3%` | `44,598.4` (`71.0%`) | `46,153 -> 24,345` | `0` (`144`) | `105.0 / 179.5` (`496` alerts) |
| `lahaina_2023` | `historical_oracle` | `3,051 -> 2,254 -> 1,284` | `1,806.1 -> 501.8 -> 322.1` | `-57.9% / -43.0%` | `-90.6% / -61.5%` | `4,746.5` (`74.4%`) | `220 -> 70` | `0` (`48`) | `8.6 / 19.0` (`35` alerts) |
| `lahaina_2023` | `pass4_viirs_polar` | `3,059 -> 2,317 -> 1,668` | `2,187.2 -> 1,294.7 -> 941.0` | `-45.5% / -28.0%` | `-67.5% / -53.4%` | `4,127.5` (`64.7%`) | `552 -> 190` | `0` (`63`) | `9.2 / 22.5` (`43` alerts) |
| `lahaina_2023` | `pass4_geo_m03` | `3,040 -> 2,430 -> 1,630` | `2,181.7 -> 1,590.1 -> 1,046.3` | `-46.4% / -32.9%` | `-63.5% / -52.7%` | `4,022.2` (`63.1%`) | `683 -> 230` | `0` (`94`) | `9.2 / 16.3` (`45` alerts) |
| `uiseong_yeongdeok_2025` | `historical_oracle` | `7,369 -> 5,743 -> 5,485` | `878.2 -> 558.9 -> 526.0` | `-25.6% / -4.5%` | `-42.6% / -7.2%` | `15,139.0` (`83.0%`) | `1,142 -> 495` | `0` (`63`) | `47.9 / 114.4` (`39` alerts) |
| `uiseong_yeongdeok_2025` | `pass4_viirs_polar` | `7,369 -> 5,717 -> 5,441` | `900.6 -> 533.2 -> 640.1` | `-26.2% / -4.8%` | `-65.7% / +27.6%` | `15,005.5` (`82.3%`) | `1,205 -> 675` | `36` (`66`) | `81.8 / 135.4` (`42` alerts) |
| `uiseong_yeongdeok_2025` | `pass4_geo_m03` | `7,318 -> 5,728 -> 5,398` | `900.6 -> 836.2 -> 513.9` | `-26.2% / -5.8%` | `-36.1% / +6.3%` | `14,618.4` (`80.2%`) | `726 -> 727` | `0` (`96`) | `64.5 / 167.6` (`51` alerts) |
| `uljin_samcheok_2022` | `historical_oracle` | `12,657 -> 11,993 -> 9,856` | `0.0 -> 585.5 -> 4.2` | `-22.1% / -17.8%` | `+427.4% / -99.2%` | `24,918.7` (`98.7%`) | `441 -> 302` | `0` (`17`) | `4.7 / 11.0` (`9` alerts) |
| `uljin_samcheok_2022` | `pass4_viirs_polar` | `12,784 -> 12,123 -> 10,151` | `697.4 -> 602.0 -> 0.02` | `-20.6% / -16.3%` | `-84.1% / -82.8%` | `24,922.8` (`98.7%`) | `573 -> 412` | `129` (`239`) | `5.8 / 15.4` (`37` alerts) |
| `uljin_samcheok_2022` | `pass4_geo_m03` | `12,773 -> 12,117 -> 10,105` | `1,023.5 -> 607.1 -> 0.0` | `-20.9% / -16.6%` | `-85.7% / -80.4%` | `24,922.8` (`98.7%`) | `554 -> 427` | `129` (`235`) | `6.0 / 16.3` (`50` alerts) |
| `gangneung_2023` | `historical_oracle` | `3,488 -> 1,148 -> 893` | `345.3 -> 0.0 -> 0.0` | `-74.4% / -22.2%` | `-100.0% / 0.0%` | `5,814.6` (`82.0%`) | `680 -> 660` | `83` (`4`) | `5.0 / 9.4` (`14` alerts) |
| `gangneung_2023` | `pass4_viirs_polar` | `3,653 -> 2,114 -> 1,772` | `345.3 -> 140.1 -> 0.0` | `-51.5% / -16.2%` | `-71.7% / -54.2%` | `5,814.6` (`82.0%`) | `812 -> 634` | `65` (`28`) | `4.5 / 6.7` (`71` alerts) |
| `gangneung_2023` | `pass4_geo_m03` | `3,847 -> 2,405 -> 2,050` | `520.4 -> 0.0 -> 0.0` | `-46.7% / -14.8%` | `-61.2% / -19.4%` | `5,776.3` (`81.5%`) | `1,141 -> 615` | `29` (`95`) | `4.4 / 7.8` (`71` alerts) |

Key cross-biome civilian routing insights (model outputs on reconstructed timing):
- **Strong universal gains over `S1` static routing:** `S3`/`S4` reduced simulated peak queue on **`21/21` (`100%`)** pairs (from `-4.8%` on Palisades satellite up to `-57.9%` on Lahaina Oracle and `-74.4%` on Gangneung Oracle), reduced simulated mean congestion multiplier on **`21/21` (`100%`)** pairs, and reduced simulated entrapment on **`19/21`** pairs (reaching `0.0` simulated entrapment on Uljin `M03` and all three Gangneung tiers; the two small exceptions are Uljin Oracle `0.0 -> 4.2` veh where `S2` suffered `585.5`, and Camp `VIIRS` `11,918.2 -> 11,975.6` where polar `VIIRS` triggered `20,618` Last-Exit Protection activations).
- **Clear dominance over Waze-style single-path `S2` with honest wide-footprint caveats:** On all `7/7` fires under `historical_oracle`, `S3`/`S4` beat `S2` on peak queue (`-4.5%` to `-43.0%`), simulated entrapment (`-32.8` to `-1,127.3` veh, or tied at `0.0` / `211.2`), and hazard exposure (`-7.2%` to `-99.2%`), while slashing route-switch oscillation across `19/21` pairs (up to `-68%` on Lahaina and `-47%` on Eaton `M03`). Under wide `2 km` satellite envelopes on Palisades (`+20.2%` peak queue vs. `S2`, while cutting mean congestion multiplier `-5.1%/-5.4%` and switches `-41.4%/-33.3%`) and Camp `VIIRS` (`+11.2%` peak queue vs. `S2` while cutting switches `-80.0%`), dispersing batches onto outer penalized roads trades minor queue length for stability and Last-Exit Protection (`0` false lockouts across up to `145,073` activations on Eaton `M03`).
- **3rd-Biome Validation (`lahaina_2023`, West Maui):** On Lahaina's single-corridor coastal bottleneck (`1` enumerated corridor, `H = 0.00 bits`), `S3`/`S4` cut simulated peak queue `-45.5%` to `-57.9%` vs. `S1` and `-28.0%` to `-43.0%` vs. `S2`, cut simulated entrapment `-52.0%` to `-82.2%` vs. `S1` and `-27.3%` to `-35.8%` vs. `S2`, and cut simulated hazard exposure `-63.5%` to `-90.6%` vs. `S1` and `-52.7%` to `-61.5%` vs. `S2`. Crucially, `S4`'s two-stage gate stayed `0/96` across all 3 sensor tiers, refusing to reserve a civilian escape lane when no redundant corridor existed.
- **`G_lift` Hub-and-Layer Corridor Lift:** Across all `21` pairs, `G_lift` added `< 5%` graph size (e.g., Uiseong `43,826 -> 45,716` edges, `+4.31%`), ran reverse Pareto routing in `4.4-105.0 ms` and exact buffered backward leave-by in `6.7-185.1 ms`, and automatically surfaced common-cause corridor cut-stranding alerts (`9` to `1,177` origins depending on network redundancy and satellite envelope).

---

## (d) Exact HiGHS Space-Time MILP (`F in {2, 4, 8}`) vs. Legacy Greedy Assisted Rescue

All assisted-rescue counts below are model outputs on reconstructed timing using identical `FleetConfig(C_van = 8, tau_load = 600 s, shelter_constrained = False, K = 0)` and `100%` independent second-pass edge-by-edge certification (`verify_td_trips_valid`: `0` VAN entrapments across all `168/168` MILP schedules).

### Table 6: Exact TD MILP Fleet Scaling (`F in {2, 4, 8}`) and Head-to-Head Greedy Comparison (`F = 4`)

| Fire | Sensor Tier | `MILP F = 2` (`S3 -> S4`) | `MILP F = 4` (`S3 -> S4`) | `MILP F = 8` (`S3 -> S4`) | `Greedy F = 4` (`S3 -> S4`) | `MILP - Greedy` at `F = 4` (`S3 / S4`) | `MILP F = 4` Wall `S3 / S4` (s) |
|---|---|---|---|---|---|---|---|
| `camp_fire_2018` | `historical_oracle` | `374 -> 374` | `605 -> 623` | `903 -> 906` | `401 -> 439` | `+204 / +184` | `20.80 / 14.31` |
| `camp_fire_2018` | `pass4_viirs_polar` | `319 -> 320` | `526 -> 527` | `776 -> 778` | `383 -> 382` (dip) | `+143 / +145` | `18.06 / 18.06` |
| `camp_fire_2018` | `pass4_geo_m03` | `346 -> 347` | `491 -> 533` | `687 -> 753` | `228 -> 219` (dip) | `+263 / +314` | `18.68 / 18.97` |
| `palisades_2025` | `historical_oracle` | `540 -> 542` | `849 -> 863` | `1,127 -> 1,141` | `576 -> 587` | `+273 / +276` | `23.29 / 28.59` |
| `palisades_2025` | `pass4_viirs_polar` | `542 -> 542` | `843 -> 846` | `1,089 -> 1,156` | `703 -> 690` (dip) | `+140 / +156` | `19.80 / 24.97` |
| `palisades_2025` | `pass4_geo_m03` | `452 -> 457` | `723 -> 742` | `1,048 -> 1,059` | `659 -> 643` (dip) | `+64 / +99` | `28.43 / 23.60` |
| `eaton_2025` | `historical_oracle` | `487 -> 495` | `823 -> 853` | `1,306 -> 1,328` | `710 -> 716` | `+113 / +137` | `15.50 / 16.06` |
| `eaton_2025` | `pass4_viirs_polar` | `218 -> 258` | `408 -> 453` | `650 -> 656` | `393 -> 419` | `+15 / +34` | `38.02 / 45.19` |
| `eaton_2025` | `pass4_geo_m03` | `307 -> 311` | `508 -> 533` | `678 -> 752` | `386 -> 396` | `+122 / +137` | `31.65 / 60.34` |
| `lahaina_2023` | `historical_oracle` | `128 -> 128` | `162 -> 174` | `204 -> 208` | `134 -> 160` | `+28 / +14` | `4.26 / 2.75` |
| `lahaina_2023` | `pass4_viirs_polar` | `103 -> 103` | `108 -> 110` | `114 -> 116` | `100 -> 100` | `+8 / +10` | `0.11 / 0.18` |
| `lahaina_2023` | `pass4_geo_m03` | `114 -> 116` | `114 -> 116` | `114 -> 116` | `108 -> 110` | `+6 / +6` | `0.41 / 0.48` |
| `uiseong_yeongdeok_2025` | `historical_oracle` | `256 -> 256` | `384 -> 411` | `591 -> 591` | `311 -> 370` | `+73 / +41` | `4.63 / 5.33` |
| `uiseong_yeongdeok_2025` | `pass4_viirs_polar` | `253 -> 261` | `384 -> 412` | `582 -> 591` | `370 -> 298` (`-72` dip) | `+14 / +114` | `4.88 / 5.08` |
| `uiseong_yeongdeok_2025` | `pass4_geo_m03` | `148 -> 169` | `242 -> 259` | `359 -> 374` | `232 -> 229` (dip) | `+10 / +30` | `7.24 / 7.83` |
| `uljin_samcheok_2022` | `historical_oracle` | `590 -> 590` | `765 -> 785` | `974 -> 1,004` | `424 -> 424` | `+341 / +361` | `6.16 / 5.96` |
| `uljin_samcheok_2022` | `pass4_viirs_polar` | `456 -> 456` | `650 -> 693` | `800 -> 816` | `344 -> 344` | `+306 / +349` | `7.16 / 2.20` |
| `uljin_samcheok_2022` | `pass4_geo_m03` | `459 -> 491` | `672 -> 672` | `761 -> 769` | `344 -> 344` | `+328 / +328` | `2.20 / 3.29` |
| `gangneung_2023` | `historical_oracle` | `267 -> 269` | `330 -> 330` | `330 -> 330` | `83 -> 330` | `+247 / +0` | `1.29 / 1.27` |
| `gangneung_2023` | `pass4_viirs_polar` | `61 -> 61` | `91 -> 91` | `147 -> 149` | `89 -> 87` (dip) | `+2 / +4` | `0.59 / 0.70` |
| `gangneung_2023` | `pass4_geo_m03` | `106 -> 131` | `173 -> 198` | `262 -> 271` | `149 -> 174` | `+24 / +24` | `4.70 / 3.42` |
| **Pooled (21 pairs)** | **All 3 tiers** | **`6,526 -> 6,677`** (`+151`) | **`9,851 -> 10,224`** (`+373`) | **`13,502 -> 13,864`** (`+362`) | **`7,127 -> 7,461`** (`7` dips) | **`+2,724 (+38.2%) / +2,763 (+37.0%)`** | **Med `6.66 s`, p95 `37.70 s`** |

Key findings from the rescue benchmark:
1. **Strict Monotonicity Across `S3 -> S4` and Across Fleet Sizes `F = 2 -> 4 -> 8`:** MILP achieved **`63/63` (`100%`)** non-decreasing `S4 >= S3` across all `7` fires, `3` sensor tiers, and `3` fleet sizes, **`42/42` (`100%`)** non-decreasing `F = 2 <= F = 4 <= F = 8` (Lahaina `pass4_geo_m03` saturates all physically reachable demand at `114 -> 116` already at `F = 2`, and Gangneung `historical_oracle` saturates at `330` at `F = 4`), and **`42/42` (`100%`) `MILP >= Greedy`** at `F = 4`. Pooled `F = 4` rescues reached `S1 = 9,730, S2 = 9,705, S3 = 9,851, S4 = 10,224` (vs. legacy Greedy `S3 = 7,127, S4 = 7,461`, where Greedy suffered **`7/21` (`33.3%`)** `S4 < S3` drops of `-1` to `-72` residents when thermal VAN corridors altered myopic ordering).
2. **General Mathematical Resolution of Large-Pool Congestion Truncation (`|V_feas| > max_milp_villages`):** When feasible rescue origins exceed `max_milp_villages = 80` (as on `camp_fire_2018` `125-134`, `palisades_2025` `552-565`, and `eaton_2025` `793`), ranking candidate origins by free-flow `D_min` + a discrete `(dem >= C_van)` bucket wall suffers congestion blindness: foothill origins near jammed evacuation arteries look fastest at `t = 0` (`D_min`) yet require `7x` longer cycle times during active evacuation. Replacing `D_min` in candidate ranking only with representative active-horizon congested travel times `D_cong` (`4` sampled evacuation epochs, `< 4 ms`) ordered by marginal congested cycle time per resident `(best_cong_rt / min(C_van, demand_v))` - while keeping `D_min` 100% intact for all FIFO lower-bound tables (`lb_arr_out`, `lb_arr_in`) so no optimal trip is ever pruned unsoundly - and preserving all certified warm-start incumbent origins (`additional_incumbents` + `baseline_incumbent`) inside the active MILP pool guarantees `MILP >= Greedy` and `MILP(S4) >= MILP(S3)` for every `(N, F)` without affecting `<= 80`-origin networks. On `eaton_2025`, this lifted `MILP F = 4` from `259 -> 311` to **`408 -> 453`** on `pass4_viirs_polar` (beating Greedy `393 -> 419` by `+15 / +34`) and from `420 -> 477` to **`508 -> 533`** on `pass4_geo_m03` (`+122 / +137` over Greedy `386 -> 396`), while also lifting `camp_fire_2018 | pass4_geo_m03` (`454 -> 519` to **`491 -> 533`**) and `palisades_2025 | pass4_geo_m03` (`669 -> 731` to **`723 -> 742`**).

---

## (e) Polar `VIIRS` vs. Geostationary `M03` Sensor-Tier Comparison

Comparing `pass4_viirs_polar` directly against `pass4_geo_m03` (`L1*` fast geostationary MIR-TIR + `L2*` moisture + `30 m` DEM) under identical Layer 3 routing exposes both the decisive value of 2-to-5-minute geostationary cadence and the honest spatial-resolution trade-off of `2 km` pixels:

1. **Gangneung 2023 (Closing the `4.5 h` Polar `VIIRS` Gap with Step 0 2-min GK-2A):** Polar `VIIRS` recorded only `11` detections across the entire event, leaving a `4.5 h` blind time interval after the `08:30 KST` ignition (`13:04 KST` first overpass) that forced `PASS-4 v3` into fail-safe unobserved blocking (`p = 0.25`) across coastal corridors and starved rescue dispatch at **`91 -> 91`** (`MILP F = 4`). Step 0's `280/280` 2-min GK-2A `L1*` scans (`187` thermal anomalies, `max_T38 = 373.28 K`) + `30 m` CopDEM30 + `L2*` moisture resolved active fire location continuously, lifting `MILP F = 4` simulated rescue by **`+82` residents (`+90.1%`, `91 -> 173`) in `S3`** and **`+107` residents (`+117.6%`, `91 -> 198`) in `S4`**, maintaining **`0.0` simulated civilian entrapment** (while `S1` entrapment rose `345.3 -> 520.4` because static routes crossed newly resolved active fire), and trimming `S4` gate ticks from `65` to `29` as real hazards appeared.
2. **Camp Fire 2018 (Bridging the Audited 55-min FDCC Dropout with GOES-16 5-min `C07/C14`):** Moving from polar `VIIRS` (`1,142` pts) to GOES-16 `M03` (`5,058` pts, including `1,463` raw `C07/C14` detections) slashed `S3`/`S4` simulated peak queue by **`-31.7%`** (`25,249 -> 17,233`), cut simulated civilian entrapment by **`-1,017.7` vehicles (`-8.5%`, `11,975.6 -> 10,957.9`)**, reduced `G_lift` cut-stranding alerts `147 -> 81`, and cleared the single polar gate tick (`1 -> 0`).
3. **Eaton 2025 (1-min GOES-18 `FDCM2` + `L2*` vs. Polar `VIIRS`):** Upgrading from `344` polar detections to `8,751` GOES-18 `L1*` detections + `L2*` cut `S3`/`S4` peak queue **`-8.7%`** (`23,945 -> 21,871`), reduced mean congestion multiplier (`7.32x -> 6.97x`), cut `G_lift` cut-stranding alerts more than in half (`1,177 -> 496`), and lifted `MILP F = 4` simulated rescue **`+24.5%` (`408 -> 508`) in `S3`** and **`+17.7%` (`453 -> 533`) in `S4`**.
4. **Lahaina 2023 (GOES-18 5-min `M03` + `30 m` CopDEM30 vs. Anchor-Only Baseline):** Adding `805` GOES-18 `L1*` detections + `L2*` moisture + `30 m` CopDEM30 lowered `S3`/`S4` peak queue slightly (`1,668 -> 1,630`, `-2.3%`), lowered mean congestion multiplier (`6.25x -> 6.01x`), and lifted `MILP F = 4` rescue (`108 -> 114` `S3`, `110 -> 116` `S4`), while wider `2 km` GOES footprints shifted `S3` simulated entrapment from `941.0` to `1,046.3` (`+105.3` veh) and increased Last-Exit Protection activations `11 -> 9,674` (`94` `human review` ticks).
5. **Palisades 2025 (Step 0 GOES-18 5-min `C07/C14` + `L2*`) and Uiseong 2025 (GK-2A 2-min `M03`) Coarse-Pixel Trade-Offs:**
   - On **Palisades 2025**, adding `21/21` Step 0 GOES-18 scans (`682` `L1*` anomalies, `max_Tmir = 411.03 K`) + dry Santa Ana `ERA5-Land` (`RH_min = 5.0%`) triggered `31,858` Last-Exit Protection activations (vs. `15,362` polar) and trimmed `S4` gate ticks (`49 -> 36`), trading `-104` `MILP F = 4` rescues (`846 -> 742`) and `+117.5` simulated entrapped vehicles (`1,871.9 -> 1,989.4`) for earlier thermal conservatism (still `-57.5%` below `S1`'s `4,684.4` and `+99` above Greedy `643`).
   - On **Uiseong 2025**, GK-2A `M03` (`20,844` 2-min detections) cut `S3`/`S4` simulated entrapment **`-19.7%`** (`640.1 -> 513.9`, essentially matching `historical_oracle`'s `526.0`) and eliminated `36` polar-gap gate activations (`36 -> 0`), while `2 km` pixels widened thermal VAN restrictions and lowered `MILP F = 4` rescue (`412 -> 259`).
6. **Uljin-Samcheok 2022 (`30 m` CopDEM30 + `L2*`, No Pre-2023 GK-2A S3 Archive):** With `gk2a_l1_detections = 0` documented honestly, adding `30 m` CopDEM30 and `L2*` dry-fuel moisture (`RH_min = 13.0%`, `NDII = -0.094`) raised `S1` entrapment `697.4 -> 1,023.5` while `S3`/`S4` drove simulated entrapment completely to **`0.0`** (`-100.0%`) and lifted `S3` `MILP F = 4` rescue `650 -> 672` (`S4`: `693 -> 672`, still `+95.3%` over Greedy `344`).

---

## (f) Operational Realism: Partial Compliance, `[-30, 0, +30] min` Lag-Shift Robustness, and `0 s` vs. `1800 s` Buffer Ablation

### 1. Partial Driver Compliance (`p in {0.25, 0.50, 0.75, 1.00}`, `56` Mixed-CTM Runs)

Mixing fraction `p` of `S4`-guided drivers physically with `(1 - p)` unguided `S1` drivers on the same `SharedDynamicCTMNetwork` passed **`100%` of Gate `G1` invariants** (`0` FIFO violations, max mass error `<= 5.62e-14`). Across all `14` evaluated `(fire, tier)` stress pairs:
- At **`p = 0.50`** (only half of evacuees following dispersed guidance), the system retained a median **`60.9%`** of full-compliance (`p = 1.00`) peak-queue relief, **`52.4%`** of simulated entrapment reduction, and **`67.9%`** of arrival gain.
- At **`p = 0.75`**, median retention climbed to **`87.0%`** peak-queue relief, **`77.2%`** entrapment reduction, and **`84.3%`** arrival gain.

| Fire | Sensor Tier | `S1` (`p=0`) Peak Q / Ent | `p = 0.25` Peak Q / Ent | `p = 0.50` Peak Q / Ent | `p = 0.75` Peak Q / Ent | `p = 1.00` Peak Q / Ent | `p = 0.50` Retention (PQ / Ent) |
|---|---|---|---|---|---|---|---|
| `camp_fire_2018` | `historical_oracle` | `19,968 / 9,981.3` | `18,088 / 9,361.1` | `16,344 / 9,050.6` | `14,627 / 8,446.4` | `13,971 / 7,212.5` | `60.4% / 33.6%` |
| `camp_fire_2018` | `pass4_geo_m03` | `21,147 / 11,044.1` | `19,247 / 10,652.3` | `17,758 / 10,702.5` | `16,879 / 10,815.0` | `17,233 / 10,957.9` | `86.6% / >100%` (best at `p=0.25-0.75`) |
| `palisades_2025` | `historical_oracle` | `19,174 / 4,408.4` | `17,045 / 3,517.0` | `15,436 / 2,225.3` | `13,372 / 1,819.5` | `12,246 / 1,615.8` | `54.0% / 78.2%` |
| `palisades_2025` | `pass4_geo_m03` | `22,375 / 4,684.4` | `21,102 / 3,931.3` | `20,786 / 2,725.8` | `21,051 / 2,660.6` | `21,304 / 1,990.8` | `>100% / 72.7%` |
| `eaton_2025` | `historical_oracle` | `30,177 / 503.8` | `25,743 / 430.6` | `22,119 / 357.5` | `20,082 / 284.3` | `18,940 / 211.2` | `71.7% / 50.0%` |
| `eaton_2025` | `pass4_geo_m03` | `31,136 / 503.8` | `27,437 / 418.5` | `24,748 / 343.4` | `22,532 / 267.3` | `21,871 / 197.4` | `69.0% / 52.4%` |
| `lahaina_2023` | `historical_oracle` | `3,051 / 1,806.1` | `2,585 / 1,422.1` | `2,200 / 959.3` | `1,853 / 535.1` | `1,284 / 322.1` | `48.2% / 57.1%` |
| `lahaina_2023` | `pass4_geo_m03` | `3,040 / 2,181.7` | `2,695 / 1,906.3` | `2,322 / 1,616.0` | `1,916 / 1,328.4` | `1,630 / 1,046.3` | `51.0% / 49.8%` |
| `uiseong_yeongdeok_2025` | `historical_oracle` | `7,369 / 878.2` | `6,792 / 796.6` | `6,222 / 711.6` | `5,751 / 622.0` | `5,485 / 526.0` | `60.9% / 47.3%` |
| `uiseong_yeongdeok_2025` | `pass4_geo_m03` | `7,318 / 900.6` | `6,740 / 802.9` | `6,161 / 705.7` | `5,713 / 608.9` | `5,398 / 513.9` | `60.2% / 50.4%` |
| `uljin_samcheok_2022` | `historical_oracle` | `12,657 / 0.0` | `11,866 / 9.2` | `10,950 / 12.7` | `10,191 / 27.0` | `9,856 / 4.2` | `61.0% / N/A` (`S1=0`) |
| `uljin_samcheok_2022` | `pass4_geo_m03` | `12,773 / 1,023.5` | `11,953 / 0.0` | `11,143 / 0.0` | `10,579 / 0.0` | `10,105 / 0.0` | `61.1% / 100.0%` |
| `gangneung_2023` | `historical_oracle` | `3,488 / 345.3` | `2,836 / 325.4` | `2,192 / 39.8` | `1,410 / 19.9` | `893 / 0.0` | `49.9% / 88.5%` |
| `gangneung_2023` | `pass4_geo_m03` | `3,847 / 520.4` | `3,283 / 348.8` | `2,690 / 277.6` | `2,207 / 19.9` | `2,050 / 0.0` | `64.4% / 46.6%` |

Note the scientifically instructive non-monotone detail on `camp_fire_2018 | pass4_geo_m03` and `palisades_2025 | pass4_geo_m03`: intermediate compliance (`p = 0.25-0.75`) achieved slightly lower simulated peak queue (`16,879` vs. `17,233` on Camp; `20,786` vs. `21,304` on Palisades) than `p = 1.00`, because when `2 km` coarse footprints over-penalize a physically passable main exit, partial unguided flow still utilizes that capacity instead of overloading detours. Conversely, on tight canyon `camp_fire_2018 | historical_oracle`, unguided drivers continue to jam Skyway/Clark until `p >= 0.75` (`33.6%` entrapment retention at `p = 0.50`).

### 2. Forecast Arrival-Lag Shift Robustness (`lag_shift in {-30, 0, +30} min`, `42` Cases)

Under the locked hardened protocol (`lag_safety_buffer_s = 1800.0 s`, `gate_hold_horizon_s = 300.0 s`), **`42/42` (`100.0%`)** lag-shifted `(fire, tier, lag)` runs satisfied `S4_entrapped <= S3_entrapped` with exact **`+0.0000` delta everywhere**:
- On **Camp Fire Oracle `+30 m`** (which previously triggered the `1/38` strict-tolerance miss in unbuffered Exp 10 Phase 2 at `+0.01` veh and `74/96` premature gate ticks), the locked `1800 s` safety buffer held `S4` gate ticks to **`0/96`** with exact **`0.0000` delta** (`7,178.2` vs. `7,178.2` veh).
- On **Gangneung 2023 Oracle** (`-30 m / 0 m / +30 m`), `S4` preserved **`83/96` legitimate emergency-corridor ticks across all three lag shifts** with `0.0` simulated civilian entrapment; on **Gangneung `pass4_geo_m03`**, `S4` adapted smoothly (`35 / 29 / 23` gate ticks) with `0.0000` delta even when the `-30 m` early fire arrival raised base `S3` entrapment from `0.0` to `83.8` veh.
- On **Uljin `pass4_geo_m03`** (`135 / 129 / 123` gate ticks) and **Palisades `pass4_geo_m03`** (`30 / 36 / 41` gate ticks), `S4` maintained `0.0000` civilian entrapment delta across all `[-30, 0, +30] min` shifts.

### 3. Unbuffered `0 s` vs. Locked `1800 s / 300 s` Safety-Buffer Ablation (`21` Pairs)

Comparing `lag_safety_buffer_s = 0.0 s` against locked `1800.0 s / 300.0 s` at nominal `lag = 0` across all `21` fire-tier pairs confirms **zero nominal civilian entrapment penalty (`locked - unbuf = +0.00` vehicles on `21/21` pairs)** while systematically pruning marginal late-tail or fragile gate ticks before fire arrival:
- Total `S4` gate-pass ticks dropped from **`420` (unbuffered)** to **`377` (locked `1800 s`, `-10.2%`)**, trimming fragile activations on Camp Fire (`2 -> 0` Oracle, `3 -> 1` VIIRS, `8 -> 0` `M03`), Uiseong `VIIRS` (`42 -> 36`), Uljin (`141 -> 129` on both VIIRS and `M03`), Gangneung `VIIRS` (`81 -> 65`), and Gangneung `M03` (`38 -> 29`), while preserving **`100%` (`83 -> 83`)** of Gangneung Oracle's legitimate corridor reservations and `49 -> 49` / `35 -> 36` on Palisades satellite tiers.

---

## (g) Honest Scientific Limitations and Open Risks

1. **Bounded Candidate-Pool Optimality on `> 80`-Origin Urban Grids (`eff_max_villages <= 140`):** While `D_cong` marginal cycle-rate ranking + full warm-start incumbent origin retention guarantees universal `MILP >= Greedy` and `MILP(S4) >= MILP(S3)` across all `21/21` pairs (`Gate G3 = PASS`), exact global optimality on `634`-to-`1,177`-origin grids remains restricted to the active `<= 140`-origin space-time subnetwork plus continuous-time tail completion (`240` extra `D_cong`-ranked origins) rather than column generation over all `1,177` origins simultaneously.
2. **MILP `F = 4` 1-Core Solve Time Above `10 s` Soft Target on Large CA Grids (`18/42` Solves):** Hard Gate `G2` (`S4 <= 10.0 s`, `G_lift <= 1.0 s`) passed `100%`, and all `24/24` (`100%`) `<= 80`-origin MILP `F = 4` solves finished in `0.11-7.83 s` (`<= 10.0 s`), whereas the `18` `> 80`-origin CA solves with expanded warm-start origin pools took `14.31-60.34 s` on 1 virtualized core (median across all `42` solves `6.66 s`, max `20.1%` of the `300 s` replanning cadence).
3. **Coarse `2 km` Geostationary Pixel Over-Blocking:** As confirmed on Camp Fire, Palisades (`31,858` Last-Exit Protection activations), Lahaina (`9,674`), and Uiseong (`18,853`), `2 km` geostationary footprints can prematurely block passable exit roads or restrict assisted-rescue access (`Uiseong M03` MILP `412 -> 259`; `Palisades M03` MILP `847 -> 731`), underscoring why sub-km confirmation, physics forecasts (`WRF-SFIRE`), or mandatory **human review** remains necessary before locking out final exits.
4. **Archive Coverage and Non-Census Korean Demographics:** `noaa-gk2a-pds` public S3 `AMI/L1B/LA/` archives begin in `202302/`, so March 2022 `uljin_samcheok_2022` has `0` GK-2A L1B scans (upgraded only with `30 m` CopDEM30 and `L2*` moisture); Palisades MPC `goes-cmi` listed `21` 5-min scans in the queried interval; and `uljin_samcheok_2022` and `gangneung_2023` still use published MOIS eup/myeon/dong summary totals (`is_real_data = False`, pending machine-readable KOSIS CSVs tracked in `NEEDS.md`).
5. **Simulated Traffic and Reconstructed Fire Timing:** All CTM demand curves, vehicle occupancies, departure mobilizations, and road-passability timelines are simulated on reconstructed historical fire timing rather than measured evacuation GPS/CCTV telemetry or live agency forecast feeds. Furthermore, Exp 12's sub-pixel perturbation audit demonstrated that `+/-1.5 km` geolocation shifts on compact `<= 5 km` urban grids (Gangneung) can invert corridor ordering; dedicated emergency corridor reservation on compact urban grids requires sub-km confirmation or **human review**.
6. **No External Independent Audit Yet:** All gate verifications and `pytest` checks were executed reproducibly via automated stdlib and unit-test harnesses rather than by an independent external reviewer.
