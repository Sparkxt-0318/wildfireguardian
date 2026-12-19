# Experiment 14 Technical Report: Multi-Fire Empirical Evacuation Traffic & Route-Decision Validation Beyond Camp Fire

**Branch:** `exp14-empirical-evacuation-validation` (branched from `exp6-pass4-and-certbind` at `ba1266f`)  
**Pre-Registered Protocol:** [PROTOCOL_EXP14_EMPIRICAL_VALIDATION.md](PROTOCOL_EXP14_EMPIRICAL_VALIDATION.md) (locked and committed at `df2577b` prior to Phase B execution)  
**Data Provenance Manifest:** [exp14_data_manifest.json](../data_exp14/exp14_data_manifest.json) (SHA-256 verified)  
**Machine-Readable Summary:** [all_exp14_empirical_summary.json](all_exp14_empirical_summary.json)  
**Honest External Data Gaps Log:** [NEEDS.md](../NEEDS.md) Section 8  
**Frozen Asset Anchor:** Commit `2ae1507` (`src/pass4.py`, `src/pass4_memory.py`, `src/pass4_v3.py`, `src/ctm_traffic.py`, `src/hazard_interface.py`, `data_cache/`, `results/`, `results_exp10/`) and commit `ba1266f` (`results_exp13/`) permanently unmodified.

> **Mandatory Counterfactual Scope Statement:** Experiment 14 strictly separates two distinct scientific questions. **Track 1 (Empirical Hindcast Fidelity)** evaluates unguided/myopic hydrodynamic traffic baselines (`S1`, `S2`, and Carr-calibrated departure sensitivity) directly against real historical 5-minute California PeMS loop detectors, 2018 Carr Fire evacuee survey records, 2025 South Korea KEC expressway VDS archives, and 2023 Lahaina UL FSRI timeline anchors, reporting every matched station without cherry-picking. **Track 2 (Counterfactual Locked-Protocol Routing & Exact MILP Rescue)** evaluates Experiment 13's exact locked Layer 3 protocol (`S1`..`S4`, `G_lift`, and exact HiGHS MILP assisted rescue) on newly grounded external fires with zero per-fire retuning. **All Track 2 corridor redistributions, detector queue reductions, simulated entrapment changes, leave-by alerts, and MILP assisted-rescue pickups are strictly counterfactual model outputs in simulated scenarios; they are not claims of real-world lives saved, and counterfactual `S3`/`S4` flows are never equated with historical unguided `S1` detector counts.**

---

## 1. Executive Summary & Hard Verification Gate Scorecard

Experiment 14 extends WildfireGuardian's validation beyond reconstructed single-fire benchmarks by grounding **three new out-of-sample California wildfire evacuations with real 5-minute Caltrans PeMS loop-detector measurements** (`kincade_2019`, `glass_2020`, `silverado_2020`; `64/67` stations snapped to exact directed OpenStreetMap highway edges at `<= 32.18 m`), paired with **2018 Carr Fire empirical evacuee survey data** (`n = 647` respondents), **2025 Uiseong-Andong & Yeongdeok KEC Dataset 148 expressway VDS archives** (`70` active conzones, `150` blockage runs, `RD1-RD8`), and **2023 Lahaina UL FSRI / Hawaii AG timeline anchors** (`24` documented fire-arrival and blockage timestamps).

All four pre-registered verification gates **PASS (`4/4`)**:

| Gate | Requirement (Pre-Registered in `df2577b`) | Experiment 14 Verified Outcome | Status |
| :--- | :--- | :--- | :--- |
| **Gate `G1`** | CTM mass error `< 1e-12`; `0` civilian/VAN FIFO violations; `0` `CIV <= VAN <= ENG` monotonicity violations; `0` false last-exit lockouts; `0` VAN entrapments; `100%` `verify_td_trips_valid` edge certification; `0` frozen-path diffs vs. `2ae1507` / `ba1266f`; `0` Layer 1/2 physics imports in Layer 3; untouched `RouterConfig()` defaults (`0.0`). | Max CTM mass conservation relative error **`3.16e-14`** (`< 1e-12`); `0` FIFO violations; `0` monotonicity violations; `0` false last-exit lockouts; `0` VAN entrapments; `100%` edge-by-edge MILP trip certification; `0` diffs on all frozen files; `0` Layer 1/2 AST imports in `src/dynamic_router.py` and `src/corridor_lift_router.py`; `RouterConfig()` defaults untouched. | **PASS** |
| **Gate `G2`** | Contention-free 1-core (`OMP/OPENBLAS/MKL/VECLIB/NUMEXPR_NUM_THREADS=1`) full-graph `S4` update `<= 10.0 s` and `G_lift` (`B = 10`) reverse routing `<= 1.0 s` on all three new external fires. | `kincade_2019` (`13,684 E`): `S4` max **`0.0802 s`**, `G_lift` max **`0.0083 s`**. `glass_2020` (`13,336 E`): `S4` max **`0.0761 s`**, `G_lift` max **`0.0081 s`**. `silverado_2020` (`25,036 E`): `S4` max **`0.0614 s`**, `G_lift` max **`0.0203 s`**. (`124x` to `162x` faster than the `10.0 s` budget). | **PASS** |
| **Gate `G3`** | Zero per-fire Layer 3 hyperparameter retuning; `S4_entrapped <= S3_entrapped + 1e-6` on `100%` of new external `(fire, tier, lag_shift in {-30, 0, +30} min)` runs; `MILP(S4) >= MILP(S3)` across `F in {2, 4, 8}` and `MILP >= Greedy` at `F = 4` on `100%` of new external `(fire, tier)` pairs. | Zero per-fire retuning; **`18/18` (`100%`)** lag-shift safety checks pass (`S4 <= S3 + 1e-6`); **`18/18` (`100%`)** MILP fleet-sweep dominance checks pass (`MILP(S4) >= MILP(S3)`); **`24/24` (`100%`)** `MILP >= Greedy` checks pass at `F = 4`. | **PASS** |
| **Gate `G4`** | Report ALL `64` matched California PeMS stations with zero cherry-picking, including speed RMSE, peak-congestion magnitude error, correlations, onset timing error, fundamental-diagram capacity comparison, directional flow-share MAE, and honest physical failure-mode diagnosis. | All **`64/64`** matched PeMS stations (`23` Kincade + `23` Glass + `18` Silverado) evaluated live in `SharedDynamicCTMNetwork` and tabulated in Section 4.4. Pooled 64-station `S1` median speed RMSE **`11.95 km/h`** (IQR `[6.12, 28.80]`). Key physical gap quantified: frozen HCM motorway capacity (`1,980 veh/h/lane`) exceeds measured wildfire-evacuation 99th-percentile capacity (`1,312` to `1,699.2 veh/h/lane`) by **`1.165x` to `1.509x`**. | **PASS** |

---

## 2. Dataset Provenance, Keyless Acquisition & SHA-256 Verification

All new empirical data were acquired strictly via public, keyless endpoints (`scripts/fetch_exp14_empirical_data.py`) or audited read-only local archives, with zero authentication bypasses and zero fabricated observations. Large raw archives (`> 25 MB`) are git-ignored while every input artifact's SHA-256 digest is committed in [data_exp14/exp14_data_manifest.json](../data_exp14/exp14_data_manifest.json).

| Validation Event | Empirical Sensor / Survey Source | Evaluation Time Interval | Directed OSM Graph (`SHA-256` prefix) | Real Demographics (`cons_err`) | Causal Satellite & Weather Stack |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **`kincade_2019`** (Sonoma Co., CA; oak woodland / chaparral WUI) | Zenodo `7410114` (`data_routine_evacuation.xlsx`, `e4e92a94`, 24 PeMS US-101 5-min stations; `23/24` snapped) | `2019-10-26 09:00-21:00 PDT` (`16:00Z-04:00Z`, `12 h`) | `N = 7,312`, `E = 13,684` (`13d24c76`) | ACS 2024 5-yr: `215` tracts (`203` graph origins), `174,250` pop, `37,596` 65+, `20,184` disab, `2,867` zero-veh HH, `2,695` pickup (`0.0`) | CAL FIRE perimeter (`85fe2929`), GOES-17 `ABI-L2-FDCC` (`1,961` px, `1,928` in burned area), GOES-16 `CMI` (`31` scans), ERA5 `3x3` (`RH_min=8.0%`), MODIS NDII, CopDEM 30 m |
| **`glass_2020`** (Napa & Sonoma Co., CA; chaparral / conifer ridge WUI) | Zenodo `7483487` (`data.xlsx`, `fcafd414`, 25 PeMS US-101 5-min stations; `23/25` snapped) | `2020-09-28 00:00-12:00 PDT` (`07:00Z-19:00Z`, `12 h`) | `N = 7,110`, `E = 13,336` (`a48a06c0`) | ACS 2024 5-yr: `138` origins, `134,582` pop, `32,493` 65+, `17,265` disab, `2,987` zero-veh HH, `2,490` pickup (`0.0`) | CAL FIRE perimeter (`c17b04ca`), GOES-17 `ABI-L2-FDCC` (`3,534` px, `3,491` in burned area), GOES-16 `CMI` (`33` scans, `356.7 K`), ERA5 `3x3` (`RH_min=7.0%`), MODIS NDII, CopDEM 30 m |
| **`silverado_2020`** (Irvine / Lake Forest, CA; Santa Ana urban WUI) | Zenodo `7500333` (`data.xlsx`, `d7585e1b`, 18 PeMS I-5 5-min stations; `18/18` snapped) | `2020-10-26 06:30-18:30 PDT` (`13:30Z-01:30Z`, `12 h`) | `N = 17,178`, `E = 25,036` (`e53fb828`) | ACS 2024 5-yr: `78` origins, `278,875` pop, `40,654` 65+, `20,494` disab, `3,758` zero-veh HH, `2,514` pickup (`0.0`) | CAL FIRE perimeter (`3504a3e3`), GOES-17 `ABI-L2-FDCC` (`1,157` px, `1,155` in burned area), GOES-16 `CMI` (`31` scans, `379.4 K`), ERA5 `3x3` (`RH_min=2.0%`), MODIS NDII, CopDEM 30 m |
| **`carr_2018`** (Redding / Shasta Co., CA; behavioral survey) | Zenodo `4408243` (`Wong_Carr_Wildfire_Dataset.csv`, `5259798e`, `n = 647` rows, `485` mode, `326` paired delays) | `2018-07-23..08-05` survey responses | Behavioral benchmark (no road sim) | Survey households: `32.9%` with 65+, `19.7%` with disability | N/A (empirical evacuee survey) |
| **`uiseong_yeongdeok_2025`** (Gyeongbuk, KR; temperate mountain pine) | Read-only KEC Dataset 148 derived VDS archive (`7` files, `f9c47588`..`cf4b0a33`; `70` active conzones, `150` blockage runs, `RD1-RD8`) | `2025-03-25 14:00-22:00 KST` (`8 h`) + Mar 22-27 daily ratios | `N = 23,158`, `E = 43,826` (`EPSG:5179`, frozen Exp 13) | Real HRSL + MOIS 65+ (`47` feasible origins, `1,224` demand residents) | Cached Exp 13 `historical_oracle` + GK-2A `L1*` / `L2*` archive |
| **`lahaina_2023`** (West Maui, HI; coastal C4 grass / downslope wind) | Read-only `data_cache/lahaina/lahaina_meta.json` (`5f438fcf`, `24` UL FSRI / Hawaii AG anchors) | `2023-08-08 15:00-18:00 HST` (`3 h` core) | `data_cache/lahaina/lahaina_graph.json` (`809624f8`) | Maui TIGERweb 2020 + ACS 5-yr (`4e3c66d6`, `14,027` pop) | Frozen `lahaina_arrival.npz` (`ba1083d5`) + 24 UL FSRI anchors |

**Honest Provenance Notes (logged in [NEEDS.md](../NEEDS.md) Section 8):**
1. **PeMS Station Coordinates:** Public Caltrans clearinghouse `pems.dot.ca.gov/feeds/clhouse/d04/` omits a `meta/` directory, so official VDS coordinates and mainline lane counts were sourced from LargeST NeurIPS 2023 (`ca_meta.csv`, `sha256: 57c5edb5`, 8,600 California PeMS VDS stations).
2. **GOES-17 vs. GOES-16 Satellite Feeds:** Direct AWS S3 `noaa-goes17` provided `1,961` to `3,534` strictly causal 5-minute GOES-17 `ABI-L2-FDCC` active-fire pixels per fire. Microsoft Planetary Computer `mpc:goes-cmi` returned `0` `G17` items for 2019-2020 but `31-33` strictly causal 5-minute `G16` `C07`/`C14` scans per fire. Both feeds are causal and archived with SHA-256 verification.
3. **Kincade Station Label Provenance:** Unlike Glass (`N2-415667`..`S12-410545`) and Silverado (explicit VDS lookup in NFPA FPRF `RFWUI-NITY3report.pdf` Table 13), Zenodo `7410114` uses anonymized labels (`L1N..L12N`, `L1S..L12S`). These were anchored via verified South-to-North Sonoma US-101 dual-loop ordering with `23/23` exact active-lane agreement and explicitly tagged `corridor_ordered_sonoma_us101_dual_loop` rather than conflating them with explicit VDS IDs.

---

## 3. Detector-to-Directed-OSM-Edge Snapping Audit

Each detector coordinate was projected into local UTM coordinates (`EPSG:32610` for Sonoma/Napa, `EPSG:32611` for Orange County) and snapped strictly to directed OSM mainline highway edges matching BOTH route identity (`US 101` or `I 5`) and travel-direction bearing (`N` or `S`) within a hard rejection tolerance of `150.0 m`.

| Fire ID | Total PeMS Stations | Matched (`<= 150 m`) | Rejected (Transparent) | Median Snap Dist (m) | Max Snap Dist (m) | PeMS vs. `ca_meta` Lane Exact Match | PeMS vs. OSM Lane Exact Match |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `kincade_2019` | 24 | **23** | 1 (`L1S / 424611`, absent in `ca_meta.csv`) | `2.11` | `32.18` | `23 / 23` (`100%`) | `22 / 23` (`L1N`: 2 vs 3 aux lane) |
| `glass_2020` | 25 | **23** | 2 (`N1-424573`, `S1-424611`, absent in `ca_meta.csv`) | `1.63` | `32.18` | `23 / 23` (`100%`) | `21 / 23` (`N2`, `N3`: 2 vs 3 aux lane) |
| `silverado_2020` | 18 | **18** | 0 | `3.73` | `21.37` | `18 / 18` (`100%`) | `1 / 18` (OSM includes `+1` to `+2` HOV/carpool lanes separate from PeMS `ML` stations) |
| **Total (CA PeMS)** | **67** | **64** | **3** | **`1.63-3.73`** | **`32.18`** | **`64 / 64` (`100%`)** | **Documented** |

All `64` matched directed OSM edges were explicitly added to each fire's `SharedDynamicCTMNetwork` via the non-invasive default-`None` `extra_monitor_edges` hook in [src/dynamic_router.py](../src/dynamic_router.py), which was verified bit-exact against unmonitored simulation runs (`test_noninvasive_telemetry_hook_parity_and_metric_helpers`).

---

## 4. Track 1: Empirical Hindcast Fidelity (Model vs. Real Sensor Data)

### 4.1 Key Physical Discovery: Wildfire Evacuation Fundamental-Diagram Capacity Gap

Comparing real measured 5-minute Caltrans PeMS routine vs. evacuation traffic states against the frozen Highway Capacity Manual (HCM) motorway parameters in [src/ctm_traffic.py](../src/ctm_traffic.py) (`q_cap = 1,980.0 veh/h/lane`, `K_JAM = 135.0 veh/km/lane`) reveals a systematic physical shift across all three California wildfires, directly confirming Rohaert et al. (2022, 2023) and Janfeshanaraghi et al. (2025):

| Fire ID & Freeway | Measured Routine Free-Flow (km/h) | Measured Evac Free-Flow (km/h) | Measured Routine `q_p99` (veh/h/ln) | Measured Evac `q_p99` (veh/h/ln) | Evac Capacity Drop vs. Routine | Evac minus Routine Speed Drop Across Density Bins (km/h) | Frozen CTM `q_cap` / Measured Evac `q_p99` Ratio |
| :--- | ---: | ---: | ---: | ---: | ---: | :--- | ---: |
| `kincade_2019` (US-101) | `108.31` | `106.70` | `1,368.0` | `1,312.0` | `-4.1%` | `-1.37` to `-7.18` (peak `-7.18` at `25-30 veh/km/ln`) | **`1.509x`** |
| `glass_2020` (US-101) | `106.06` | `105.57` | `1,532.0` | `1,484.0` | `-3.1%` | `-0.40` to `-5.02` (peak `-5.02` at `20-25 veh/km/ln`) | **`1.334x`** |
| `silverado_2020` (I-5) | `113.14` | `112.01` | `1,804.8` | `1,699.2` | `-5.9%` | `-0.88` to `-11.80` (peak `-11.80` at `20-25 veh/km/ln`) | **`1.165x`** |

**Scientific Implication:** Even before any routing error occurs, textbook HCM motorway capacity (`1,980 veh/h/lane`) overestimates real wildfire evacuation lane throughput by **`16.5%` to `50.9%`**, while measured drivers slow by `0.4` to `11.8 km/h` at identical densities due to smoke visibility reduction, unfamiliar detouring, heavy trailer/loaded-vehicle mixes, and anxious headways. Because `src/ctm_traffic.py` is permanently frozen at commit `2ae1507`, Experiment 14 preserves it untouched and quantifies this capacity mismatch as a primary target for future opt-in wildfire-calibrated CTM parameterization (never silently retuning frozen code).

### 4.2 Fire-Level Aggregate Empirical Hindcast Scorecard (All 64 Matched Stations, Zero Cherry-Picking)

Across all `64` matched California PeMS stations, pooled `S1` median speed RMSE is **`11.95 km/h`** (IQR `[6.12, 28.80] km/h`). Per-fire metrics for static unguided `S1` (default S-curve), congestion-reactive `S2`, and `S1` driven by the empirical 2018 Carr Fire post-order departure CDF (`S1_carr_empirical_cdf`) are reported below:

| Fire ID (`N` Matched) | Model Variant | Obs / Sim / Both Congested Stations | Speed RMSE Med (IQR) [km/h] | Min-Speed MAE [km/h] | Cong. Onset Error Med (Abs Med) [min] | Norm. Flow Spearman Med | Speed Spearman Med | Dir. Flow-Share MAE (`Obs N/S` vs. `Sim N/S`) |
| :--- | :--- | :---: | :---: | ---: | :---: | ---: | ---: | :--- |
| `kincade_2019` (`23`) | `S1` default S-curve | `11 / 0 / 0` | `7.89` (`[4.20, 41.95]`) | `24.31` | `N/A` | `-0.6869` | `+0.1522` | `0.4883` (`48.8/51.2%` vs `0.0/100.0%`) |
| `kincade_2019` (`23`) | `S2` reactive hazard | `11 / 2 / 2` | `7.89` (`[4.20, 46.25]`) | `23.18` | `-190.0` (`190.0`) | `-0.3649` | `+0.2358` | **`0.4481`** (`48.8/51.2%` vs `4.0/96.0%`) |
| `kincade_2019` (`23`) | `S1` Carr CDF | `11 / 1 / 1` | `7.89` (`[4.20, 41.95]`) | `24.31` | `-110.0` (`110.0`) | `-0.5353` | `+0.2306` | `0.4883` (`48.8/51.2%` vs `0.0/100.0%`) |
| `glass_2020` (`23`) | `S1` default S-curve | `9 / 1 / 0` | `11.06` (`[7.30, 15.75]`) | `30.92` | `N/A` | **`+0.4144`** | `+0.2062` | `0.4894` (`51.1/48.9%` vs `100.0/0.0%`) |
| `glass_2020` (`23`) | `S2` reactive hazard | `9 / 6 / 5` | `11.74` (`[7.30, 16.32]`) | **`23.65`** | `-390.0` (`390.0`) | `-0.7043` | `-0.1889` | **`0.2555`** (`51.1/48.9%` vs `25.5/74.5%`) |
| `glass_2020` (`23`) | `S1` Carr CDF | `9 / 2 / 1` | `11.06` (`[7.30, 15.75]`) | `30.92` | **`+10.0` (`10.0`)** | **`+0.5948`** | `+0.1275` | `0.4894` (`51.1/48.9%` vs `100.0/0.0%`) |
| `silverado_2020` (`18`) | `S1` default S-curve | `13 / 1 / 1` | `23.69` (`[10.21, 61.86]`) | `39.80` | **`-35.0` (`35.0`)** | `-0.1055` | `+0.2252` | `0.2552` (`47.5/52.5%` vs `73.0/27.0%`) |
| `silverado_2020` (`18`) | `S2` reactive hazard | `13 / 7 / 7` | `24.04` (`[10.21, 35.59]`) | `41.59` | `-170.0` (`170.0`) | `-0.1001` | `-0.0711` | **`0.1112`** (`47.5/52.5%` vs `58.6/41.4%`) |
| `silverado_2020` (`18`) | `S1` Carr CDF | `13 / 1 / 1` | `23.69` (`[10.21, 61.51]`) | `39.80` | **`-35.0` (`35.0`)** | `-0.0979` | `+0.2446` | `0.2559` (`47.5/52.5%` vs `73.1/26.9%`) |

### 4.3 Honest Diagnosis of Where CTM Matches vs. Where It Diverges

Reporting every matched station without filtering exposes BOTH genuine physical fidelity and five concrete structural divergences between pure-evacuation CTM and live regional freeway loop detectors:

1. **Where CTM Matches Real Sensor Dynamics:**
   - **Carr-calibrated timing on `glass_2020`:** Replacing the synthetic 1-hour S-curve with the empirical 2018 Carr Fire departure CDF boosts `glass_2020` normalized flow Spearman correlation from `+0.4144` to **`+0.5948`** (`N13-409668` River Rd `r_s = +0.5999`) and predicts congestion onset at `N13-409668` within **`+10.0 min`** of measured PeMS onset (`55 min` simulated vs. `45 min` observed).
   - **Congestion-reactive rerouting (`S2`) matches spatial spread and cuts directional flow-share MAE on all 3 fires:** Allowing drivers to react to congestion expands matched congested stations from `0-1` (`S1`) to **`2/11` (Kincade)**, **`5/9` (Glass)**, and **`7/13` (Silverado)**, cuts directional flow-share MAE on all three fires (`0.4883 -> 0.4481` Kincade; `0.4894 -> 0.2555` Glass; `0.2552 -> 0.1112` Silverado, predicting `58.6% N / 41.4% S` vs. observed `47.5% N / 52.5% S`), and slashes individual-station RMSE where `S1` creates unrealistic permanent static jams (e.g., Glass `N12-409673` `79.08 -> 11.74 km/h`, `N13-409668` `82.83 -> 28.61 km/h`; Silverado `L2S` `79.52 -> 23.48 km/h`, `L3S` `75.64 -> 24.99 km/h`, `L6N` `62.48 -> 37.65 km/h`).
   - **Early-wave onset accuracy on `silverado_2020`:** Static `S1` captures southbound I-5 congestion onset at `L2S` (`VDS 1204565`, Irvine Center Dr / Bake Pkwy) within **`-35.0 min`** (`40 min` simulated vs. `75 min` observed).

2. **Honest Physical Divergences & Failure Modes:**
   - **Divergence 1 (Non-Evacuee Background Through-Traffic):** Real US-101 (Sonoma County) and I-5 (Orange County) detectors measure combined evacuation demand PLUS regional intercity and commuter traffic (`1,800-7,200 veh/h`). On Kincade (Saturday `09:00-21:00 PDT`), US-101 North carried `48.8%` of measured freeway volume (routine regional travel and emergency staging), whereas pure-evacuation `S1` sends `100%` of Healdsburg/Windsor evacuees south away from the fire (`dir_share_mae = 0.4883`, flow Spearman `-0.6869`). On Silverado (Monday `06:30-18:30 PDT`), I-5 experienced an afternoon non-evacuee commuter peak (`15:00-18:00 PDT`) while simulated evacuation demand peaked in the morning (`07:00-10:00 PDT`), producing negative flow Spearman (`-0.1055`).
   - **Divergence 2 (Single-Wave `t_0` Mobilization vs. Multi-Wave Zone Evacuation Orders):** Real evacuations release orders progressively across police/sheriff zones over `4-8 hours` (e.g., Kincade orders escalated from Geyserville at `09:00 PDT` to Healdsburg/Windsor mid-day and Santa Rosa/Sebastopol in the afternoon; Glass escalated from Calistoga/Napa overnight to East Santa Rosa at dawn). Launching all census tracts at `t = 0` explains why `S2` congestion onsets occur **`170` to `390 min` earlier** than observed downstream detector peaks.
   - **Divergence 3 (HCM vs. Wildfire Evacuation Lane Capacity):** Because frozen CTM gives each motorway lane `1,980 veh/h/lane` (`1.165x-1.509x` above observed `1,312-1,699 veh/h/lane`), moderate simulated evacuation flows that would break down in reality remain near free-flow in CTM.
   - **Divergence 4 (Unmodeled Collisions, Caltrans Ramp Metering & Police Contraflow):** During Glass Fire, NFPA FPRF `RFWUI-NITY3report.pdf` Appendix 1 documents a 131-minute collision starting at `00:41 PDT` near `N13-409668` (River Rd), which triggered a real speed collapse to `11.3 km/h` independent of pure evacuation volume. Caltrans District 4/12 ramp metering and ad-hoc CHP lane controls are similarly unmodeled in open OSM networks.
   - **Divergence 5 (Pre-Registered Self-Referenced `p95` Onset Artifact Under Persistent `S1` Gridlock):** Under static `S1`, stations `L9S..L11S` (Kincade), `N12-409673` (Glass), and `L6N..L9N`/`L3S` (Silverado) drop into persistent `13.4-14.4 km/h` jam for `> 95%` of the 12-hour evaluation time interval. Under the pre-registered self-referenced threshold (`0.75 * p95(s_v)`), `p95(s_v)` collapses to `~14.4 km/h`, flagging `onset_sim = None` even though the cell is jammed. Per pre-registration discipline, we did NOT alter the locked metric post-hoc and report both `min_speed_sim` and `onset_sim` side by side below.

### 4.4 Full Unfiltered 64-Station California PeMS Hindcast Tables (Zero Cherry-Picking)

#### 4.4.1 Kincade Fire 2019 (`kincade_2019`, US-101 Sonoma County, all `23/23` matched stations)

| Detector | PeMS VDS | Dir | Snap (m) | Obs Min Spd (km/h) | Obs Onset (min) | S1 RMSE (km/h) | S1 Min Spd | S2 RMSE (km/h) | S2 Onset (min) | S1 Flow Sp. | S2 Flow Sp. |
| :--- | :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `L1N` | `406287` | N | 7.47 | 95.8 | - | 4.38 | 106.9 | 4.38 | - | - | - |
| `L2N` | `406553` | N | 1.42 | 88.5 | - | 4.84 | 102.3 | 4.84 | - | - | 0.473 |
| `L3N` | `406554` | N | 3.96 | 91.6 | - | 2.70 | 105.8 | 2.70 | - | - | - |
| `L4N` | `406557` | N | 8.88 | 71.1 | 375 | 9.95 | 103.4 | 9.95 | - | - | - |
| `L5N` | `406562` | N | 1.10 | 89.8 | - | 7.89 | 107.9 | 7.89 | - | - | - |
| `L6N` | `401598` | N | 1.62 | 102.7 | - | 2.03 | 107.1 | 2.03 | - | - | - |
| `L7N` | `401602` | N | 3.92 | 92.2 | - | 4.18 | 108.0 | 4.18 | - | - | - |
| `L8N` | `402129` | N | 2.47 | 96.7 | - | 2.46 | 103.1 | 2.46 | - | - | - |
| `L9N` | `409674` | N | 0.79 | 100.6 | - | 2.93 | 108.0 | 2.93 | - | - | - |
| `L10N` | `409673` | N | 32.18 | 94.0 | - | 4.21 | 105.8 | 4.21 | - | - | - |
| `L11N` | `409668` | N | 0.64 | 100.6 | - | 6.13 | 101.8 | 6.13 | - | - | - |
| `L12N` | `409678` | N | 4.28 | 98.0 | - | 5.35 | 102.8 | 5.35 | - | - | - |
| `L2S` | `416620` | S | 0.43 | 16.1 | 210 | 46.36 | 104.0 | 46.36 | - | - | - |
| `L3S` | `406577` | S | 1.06 | 98.0 | - | 3.57 | 108.0 | 3.57 | - | - | - |
| `L4S` | `409712` | S | 0.31 | 77.1 | 160 | 10.04 | 106.7 | 10.04 | - | - | - |
| `L5S` | `401766` | S | 0.95 | 51.2 | 245 | 17.82 | 102.5 | 17.82 | - | - | - |
| `L6S` | `401601` | S | 24.27 | 24.6 | 140 | 46.15 | 107.7 | 46.15 | - | - | - |
| `L7S` | `401599` | S | 5.14 | 28.0 | 175 | 37.74 | 105.2 | 37.74 | - | - | - |
| `L8S` | `402126` | S | 0.88 | 48.3 | 245 | 18.23 | 108.0 | 48.13 | 10 | - | -0.008 |
| `L9S` | `409722` | S | 7.48 | 22.1 | 130 | 64.86 | 14.2 | 64.67 | - | -0.680 | -0.726 |
| `L10S` | `409733` | S | 2.44 | 19.3 | 140 | 69.28 | 14.4 | 68.85 | - | -0.706 | -0.753 |
| `L11S` | `409728` | S | 2.11 | 11.1 | 130 | 70.88 | 13.4 | 70.40 | - | -0.694 | -0.680 |
| `L12S` | `410545` | S | 0.23 | 10.5 | 160 | 76.45 | 14.2 | 69.65 | 15 | -0.651 | -0.050 |

#### 4.4.2 Glass Fire 2020 (`glass_2020`, US-101 Sonoma County, all `23/23` matched stations)

| Detector | PeMS VDS | Dir | Snap (m) | Obs Min Spd (km/h) | Obs Onset (min) | S1 RMSE (km/h) | S1 Min Spd | S2 RMSE (km/h) | S2 Onset (min) | S1 Flow Sp. | S2 Flow Sp. |
| :--- | :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `N2-415667` | `415667` | N | 1.63 | 98.2 | - | 4.40 | 108.0 | 4.40 | - | - | - |
| `N3-406287` | `406287` | N | 7.47 | 81.6 | - | 13.92 | 106.9 | 13.92 | - | - | - |
| `N4-406553` | `406553` | N | 1.42 | 90.1 | - | 6.24 | 102.3 | 6.24 | - | - | -0.806 |
| `N5-406554` | `406554` | N | 3.96 | 88.7 | - | 7.57 | 105.8 | 7.57 | - | - | - |
| `N6-406557` | `406557` | N | 8.88 | 89.8 | - | 6.70 | 103.4 | 6.70 | - | - | - |
| `N7-406562` | `406562` | N | 1.10 | 88.5 | - | 9.86 | 107.9 | 9.86 | - | - | - |
| `N8-401598` | `401598` | N | 1.62 | 66.3 | 460 | 12.88 | 107.1 | 12.88 | - | - | - |
| `N9-401602` | `401602` | N | 3.92 | 72.9 | 460 | 17.28 | 108.0 | 17.28 | - | - | - |
| `N10-402129` | `402129` | N | 2.47 | 56.2 | 470 | 13.30 | 103.1 | 13.30 | - | - | - |
| `N11-409674` | `409674` | N | 0.79 | 76.6 | 465 | 14.83 | 108.0 | 14.83 | - | - | - |
| `N12-409673` | `409673` | N | 32.18 | 81.9 | - | 79.08 | 14.1 | 11.74 | - | 0.423 | -0.172 |
| `N13-409668` | `409668` | N | 0.64 | 11.3 | 45 | 82.83 | 13.6 | 28.61 | 15 | 0.406 | -0.417 |
| `S2-416620` | `416620` | S | 0.43 | 30.1 | 385 | 28.59 | 104.0 | 53.75 | 45 | - | -0.819 |
| `S3-406577` | `406577` | S | 1.06 | 44.9 | 475 | 16.66 | 108.0 | 37.28 | 70 | - | -0.817 |
| `S4-409712` | `409712` | S | 0.31 | 56.3 | 520 | 11.08 | 106.7 | 15.37 | 130 | - | -0.763 |
| `S5-401766` | `401766` | S | 0.95 | 89.6 | - | 5.96 | 102.5 | 5.96 | - | - | -0.748 |
| `S6-401601` | `401601` | S | 24.27 | 90.1 | - | 9.32 | 107.7 | 9.26 | - | - | -0.730 |
| `S7-401599` | `401599` | S | 5.14 | 75.0 | - | 11.06 | 105.2 | 26.91 | 25 | - | -0.679 |
| `S8-402126` | `402126` | S | 0.88 | 39.9 | 475 | 17.82 | 108.0 | 35.26 | 25 | - | -0.541 |
| `S9-409722` | `409722` | S | 7.48 | 88.2 | - | 9.37 | 106.3 | 9.37 | - | - | -0.367 |
| `S10-409733` | `409733` | S | 2.44 | 84.2 | - | 10.93 | 106.5 | 10.93 | - | - | -0.356 |
| `S11-409728` | `409728` | S | 2.11 | 85.8 | - | 5.30 | 102.1 | 5.30 | - | - | - |
| `S12-410545` | `410545` | S | 0.23 | 90.5 | - | 7.04 | 106.9 | 7.04 | - | - | - |

#### 4.4.3 Silverado Fire 2020 (`silverado_2020`, I-5 Orange County, all `18/18` matched stations)

| Detector | PeMS VDS | Dir | Snap (m) | Obs Min Spd (km/h) | Obs Onset (min) | S1 RMSE (km/h) | S1 Min Spd | S2 RMSE (km/h) | S2 Onset (min) | S1 Flow Sp. | S2 Flow Sp. |
| :--- | :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `L1N` | `1211107` | N | 4.60 | 78.0 | - | 6.01 | 104.0 | 6.01 | - | - | - |
| `L2N` | `1204472` | N | 3.45 | 85.5 | - | 6.10 | 103.8 | 6.10 | - | - | - |
| `L3N` | `1204586` | N | 4.01 | 67.1 | - | 9.34 | 97.7 | 9.34 | - | - | - |
| `L4N` | `1204672` | N | 2.32 | 82.2 | - | 8.23 | 106.9 | 8.23 | - | - | - |
| `L5N` | `1204861` | N | 1.45 | 55.4 | 120 | 24.59 | 107.4 | 24.59 | - | - | -0.205 |
| `L6N` | `1204924` | N | 1.59 | 43.9 | 95 | 62.48 | 14.3 | 37.65 | 125 | -0.031 | 0.053 |
| `L7N` | `1204982` | N | 4.12 | 58.1 | 240 | 68.48 | 14.0 | 39.13 | 10 | 0.159 | -0.100 |
| `L8N` | `1205135` | N | 6.27 | 58.9 | 195 | 60.01 | 14.1 | 46.44 | 30 | -0.180 | 0.277 |
| `L9N` | `1205175` | N | 4.56 | 62.4 | 460 | 78.13 | 14.4 | 41.65 | 60 | 0.003 | 0.153 |
| `L1S` | `1204458` | S | 14.92 | 96.4 | - | 4.37 | 102.9 | 7.28 | - | - | -0.561 |
| `L2S` | `1204565` | S | 2.05 | 56.3 | 75 | 79.52 | 13.5 | 23.48 | 30 | -0.303 | -0.479 |
| `L3S` | `1204621` | S | 2.82 | 63.4 | 225 | 75.64 | 14.4 | 24.99 | 55 | -0.351 | -0.343 |
| `L4S` | `1204701` | S | 6.53 | 48.6 | 540 | 21.67 | 108.0 | 40.46 | 35 | - | -0.319 |
| `L5S` | `1204841` | S | 11.29 | 75.8 | 190 | 12.81 | 106.4 | 12.81 | - | - | 0.020 |
| `L6S` | `1204904` | S | 1.45 | 45.4 | 40 | 22.79 | 105.4 | 22.79 | - | - | 0.070 |
| `L7S` | `1205105` | S | 1.96 | 48.0 | 25 | 29.41 | 106.5 | 29.41 | - | - | - |
| `L8S` | `1205182` | S | 21.37 | 65.8 | 50 | 13.81 | 100.5 | 13.81 | - | - | - |
| `L9S` | `1205230` | S | 2.30 | 49.7 | 5 | 28.18 | 106.3 | 28.18 | - | - | - |

### 4.5 2018 Carr Fire Evacuee Behavioral Survey Validation (`carr_2018`)

Parsing Zenodo Record `4408243` (`Wong_Carr_Wildfire_Dataset.csv`, `n = 647` respondents, `485` reporting evacuation mode, `326` with paired mandatory-order and departure timestamps; full output in [carr_2018_survey_validation.json](carr_2018_survey_validation.json)) provides direct empirical grounding for four core WildfireGuardian modeling assumptions:

| Behavioral Dimension | Empirical Carr Fire 2018 Measurement | Direct Implication for WildfireGuardian Architecture |
| :--- | :--- | :--- |
| **GPS / Smartphone Routing Non-Adoption (`n = 440`)** | **`87.3%` (`384/440`) did NOT use smartphone/GPS routing** (`7.7%` frequently followed, `5.0%` rarely followed). | Directly validates unguided static familiar routing (`S1`) as the historical behavioral baseline and proves the necessity of partial-compliance sweeps (`p < 1.0`, Experiment 12 & 13). |
| **Empirical Vehicle Occupancy (`n = 485`)** | `93.6%` used personal vehicles (`35.5%` 1 veh, `41.9%` 2 veh, `16.3%` >2 veh; `6.4%` non-personal/assisted); mean `1.795` veh/HH; **`1.713` empirical residents/vehicle** (median `1.50`). | Empirically validates WildfireGuardian's locked CTM occupancy parameter (`occupancy = 1.8` residents/vehicle within `5%`). |
| **Departure Delay Distribution (`n = 326` paired, `249` within `0..12 h`)** | **`19.0%` (`62/326`) departed before mandatory order** (shadow evacuation). Post-order `0..12 h`: `59.8%` departed within `<= 1 h`, `76.7% <= 2 h`, `81.5% <= 3 h`, `88.8% <= 6 h`, mean `1.59 h`, `p90 = 6.2 h`. Self-reported evacuation trip duration median `1.50 h` (IQR `0.75-3.00 h`, mean `2.38 h`). | Best logistic S-curve match across `{1800, 3600, 5400, 7200, 10800} s` is **`t_mob = 10,800 s`** (`CDF RMSE = 0.117`, `KS = 0.185`) vs. default `3,600 s` (`CDF RMSE = 0.165`, `KS = 0.402`), showing real evacuations combine a sharp first-hour surge (`59.8%`) with a heavy `2-12 h` tail. |
| **Route-Class Mix & Vulnerable Assistance (`n = 441` / `335`)** | Route mix: `46.5%` highways, `29.2%` major local roads, `16.8%` minor local roads, `7.6%` rural roads. Vulnerability: **`32.9%` households include age `65+`**, **`19.7%` include disability**, and **`41.5%` offered or provided a non-household ride** (`18.5%` provided). | Confirms both multi-tier highway/arterial dispersion and the operational scale of vulnerable-resident assisted-rescue demand modeled in our exact MILP fleet module. |

### 4.6 2025 Uiseong-Andong & Yeongdeok KEC Dataset 148 VDS Cross-Check (`uiseong_yeongdeok_2025`)

Auditing the read-only derived KEC Dataset 148 expressway archive ([uiseong_yeongdeok_2025/summary.json](uiseong_yeongdeok_2025/summary.json)) confirms strong physical agreement between expressway VDS sensors, official KEC blockage events, and `PASS-4` + CTM:
- **Blockage Run Discrimination (`70` active conzones, `150` blockage runs):** `20 / 24` (`83.3%`) officially blocked conzone directions exhibited sustained VDS blockage runs during Mar 22-27, compared against only `3 / 46` (`6.5%`) unblocked control directions.
- **Corridor Volume Collapse & Shift (Mar 25 vs. Baseline):** Median Mar 25 traffic volume ratio fell to **`r_25 = 0.197`** on Seosan-Yeongdeok Expressway (Route 30, overrun early) vs. **`0.641`** on Jungang Expressway (Route 55) and **`0.925`** on unblocked controls (collapsing further on Mar 26 to `0.029` on Route 30 and `0.122` on Route 55).
- **Observed vs. Simulated Expressway Share:** Measured Mar 25 expressway traffic split **`80.8%` Jungang (Route 55) / `19.2%` Seosan-Yeongdeok (Route 30)**. Explicitly monitoring all **`311` Route 30** and **`614` Route 55** motorway and ramp edges via `extra_monitor_edges` confirms `0.0 vph` on Route 30 across `S1..S4` (eastern sections are already inside the `14:00 KST` `RD1` blocked zone and local municipal shelters sit inside Uiseong/Andong), `100%` Jungang mainline share under congestion-reactive `S2` (`MAE = 0.1924` vs. KEC Mar 25), and exit-corridor `중앙고속도로 (C1)` (Jungang) shares rising from `56.9%` (`S1`, abs diff `0.2388` vs. KEC `80.8%`) to **`70.0%` (`S2`, abs diff `0.1074`)** and **`69.4%` (`S3`/`S4`, abs diff `0.1133`)** alongside `26.0%` Chumok-ro + `4.6%` Iljikjeomgok-ro, cutting simulated entrapment from `878.2 -> 526.1` vehicles (`-40.1%`) and raising exact MILP `F = 4` assisted-rescue pickups from `384` (`S3`) to **`408` (`S4`, `+24` residents, `0` VAN entrapments, `100%` certified)**.
- **`PASS-4` Warning Lead Time vs. VDS Onset (`RD1-RD8`):** Across the `8` matched official expressway blockage events, `PASS-4` issued road-blockage warnings at or before measured VDS blockage onset on **`6 / 8` events (`75%`)** with a median lead of **`-45.0 min`** (early), while `RD2` (`+90 min`) and `RD5` (`+150 min`) lagged early localized VDS slowdowns (`14:30 KST`) that preceded official highway-wide blockage timestamps (`15:58` and `18:00 KST`).

### 4.7 2023 Lahaina Fire Official UL FSRI / Hawaii AG Timeline Cross-Check (`lahaina_2023`)

Cross-checking `SharedDynamicCTMNetwork` (`S1`) against `24` documented UL FSRI / Hawaii AG / MFD fire-arrival and road-blockage anchors across `2023-08-08 14:55-19:10 HST` ([lahaina_2023/summary.json](lahaina_2023/summary.json)):
- **Median Absolute Blockage Timing Error:** **`6.5 min`** across all post-`15:00 HST` anchors. Along the critical Honoapiilani Highway (`HI-30`) oceanfront arterial, graph blockage timestamps match official UL FSRI timestamps within minutes: `HI-30` at Lahainaluna Rd (`15:28 HST`, error **`+2.3 min`**), Papalaua St (`15:30 HST`, error **`+1.3 min`**), Dickenson St (`15:34 HST`, error **`-0.4 min`**), and Keawe St (`15:42 HST`, error **`-0.2 min`**).
- **Queue Gridlock Progression:** `S1` reaches peak network queue of **`3,049.1 vehicles` at `15:45.8 HST`** (`45.8 min` after `15:00 HST`, mass conservation error `1.11e-14`), matching the documented `15:40-16:15 HST` downtown Lahaina / Front St / `HI-30` gridlock time interval. Late peripheral anchors (`A21` Bypass south flank `-60.0 min`, `A24` Launiupoko north edge `-118.5 min`) honestly reflect smooth gridded arrival-surface extrapolation along the flanks outside the downtown core.

---

## 5. Track 2: Counterfactual Out-of-Sample Locked-Protocol Evaluation

> **Explicit Counterfactual Disclaimer:** Every metric in Section 5 (`S1..S4` civilian evacuation counts, corridor shares, detector-edge queue changes, `G_lift` leave-by alerts, lag-shift checks, and exact MILP assisted-rescue pickups) is a **counterfactual model output in simulated scenarios** executed under Experiment 13's exact locked Layer 3 protocol (`lag_safety_buffer_s = 1800.0`, `gate_hold_horizon_s = 300.0`, `n_dispersion_batches = 6`, `gate_prob_threshold = 0.90`, `G_lift B = 10`, `FleetConfig(F=4, C_van=8, tau_load=600)`) with **zero per-fire Layer 3 hyperparameter retuning**.

### 5.1 Civilian Evacuation Flow Redistribution & Simulated Entrapment (`S1..S4`)

| Fire ID (`Demand Veh`) | Sensor Tier | Strat | Arrived Veh (`Rate %`) | Simulated Entrapped Veh | Peak Network Queue Veh (`@ t`) | Corridor Entropy (bits) | Route Switches | `human review` Ticks | `S4` Gate Pass / Fail (`CF / Th`) | Max Mass Rel. Err |
| :--- | :--- | :---: | ---: | ---: | ---: | ---: | ---: | ---: | :---: | ---: |
| `kincade_2019` (`96,805.6`) | `historical_oracle` | `S1` | `37,229.6` (`38.5%`) | `48.26` | `76,005.0` (`3585 s`) | `1.010` | `0` | `0` | `-` | `1.01e-14` |
| `kincade_2019` (`96,805.6`) | `historical_oracle` | `S2` | `88,399.1` (`91.3%`) | `48.26` | `64,223.0` (`2985 s`) | `2.227` | `6,508` | `0` | `-` | `1.40e-15` |
| `kincade_2019` (`96,805.6`) | `historical_oracle` | `S3` | `93,311.9` (`96.4%`) | `48.26` | `58,046.0` (`2985 s`) | `2.363` | `12,246` | `8` | `-` | `1.87e-15` |
| `kincade_2019` (`96,805.6`) | `historical_oracle` | `S4` | `93,311.9` (`96.4%`) | **`48.26`** | **`58,046.0`** (`2985 s`) | `2.363` | `12,246` | `8` | `0/144` (`144 / 125`) | `1.87e-15` |
| `kincade_2019` (`96,805.6`) | `pass4_geo_m03` | `S1` | `37,229.6` (`38.5%`) | `48.26` | `76,004.8` (`3585 s`) | `1.010` | `0` | `0` | `-` | `1.01e-14` |
| `kincade_2019` (`96,805.6`) | `pass4_geo_m03` | `S2` | `90,063.3` (`93.0%`) | `48.26` | `64,196.1` (`2985 s`) | `2.208` | `7,941` | `0` | `-` | `2.65e-15` |
| `kincade_2019` (`96,805.6`) | `pass4_geo_m03` | `S3` | `88,867.3` (`91.8%`) | `49.79` | `58,524.0` (`2985 s`) | `2.487` | `12,912` | `122` | `-` | `4.99e-15` |
| `kincade_2019` (`96,805.6`) | `pass4_geo_m03` | `S4` | `88,867.3` (`91.8%`) | **`49.79`** | **`58,524.0`** (`2985 s`) | `2.487` | `12,912` | `122` | `0/144` (`144 / 96`) | `4.99e-15` |
| `glass_2020` (`74,767.8`) | `historical_oracle` | `S1` | `54,260.6` (`72.6%`) | `1,567.64` | `50,412.2` (`3180 s`) | `1.862` | `0` | `0` | `-` | `1.33e-14` |
| `glass_2020` (`74,767.8`) | `historical_oracle` | `S2` | `63,326.8` (`84.7%`) | `1,477.85` | `41,156.6` (`2685 s`) | `2.323` | `2,758` | `0` | `-` | `1.08e-14` |
| `glass_2020` (`74,767.8`) | `historical_oracle` | `S3` | `63,326.8` (`84.7%`) | `1,477.85` | `35,987.6` (`2685 s`) | `2.397` | `3,291` | `13` | `-` | `1.56e-14` |
| `glass_2020` (`74,767.8`) | `historical_oracle` | `S4` | `63,326.8` (`84.7%`) | **`1,477.85`** (`-5.7%`) | **`35,987.6`** (`-28.6%`) | `2.397` | `3,291` | `13` | `0/144` (`144 / 127`) | `1.56e-14` |
| `glass_2020` (`74,767.8`) | `pass4_geo_m03` | `S1` | `54,260.6` (`72.6%`) | `1,567.64` | `50,531.2` (`3180 s`) | `1.862` | `0` | `0` | `-` | `1.26e-14` |
| `glass_2020` (`74,767.8`) | `pass4_geo_m03` | `S2` | `60,480.1` (`80.9%`) | `1,662.40` | `41,826.9` (`2970 s`) | `2.441` | `3,102` | `0` | `-` | `7.55e-15` |
| `glass_2020` (`74,767.8`) | `pass4_geo_m03` | `S3` | `63,326.8` (`84.7%`) | `1,169.25` | `37,760.0` (`2850 s`) | `2.410` | `3,408` | `144` | `-` | `6.33e-15` |
| `glass_2020` (`74,767.8`) | `pass4_geo_m03` | `S4` | `63,326.8` (`84.7%`) | **`1,169.25`** (`-25.4%`) | **`37,760.0`** (`-25.3%`) | `2.410` | `3,408` | `144` | `0/144` (`144 / 131`) | `6.33e-15` |
| `silverado_2020` (`154,930.6`) | `historical_oracle` | `S1` | `102,341.2` (`66.1%`) | `9,197.73` | `119,572.7` (`3045 s`) | `2.370` | `0` | `0` | `-` | `1.97e-14` |
| `silverado_2020` (`154,930.6`) | `historical_oracle` | `S2` | `150,292.8` (`97.0%`) | `3,011.39` | `104,207.1` (`2685 s`) | `2.932` | `2,701` | `0` | `-` | `1.13e-15` |
| `silverado_2020` (`154,930.6`) | `historical_oracle` | `S3` | `152,039.2` (`98.1%`) | `1,787.69` | `95,418.0` (`2685 s`) | `2.956` | `6,703` | `26` | `-` | `1.90e-14` |
| `silverado_2020` (`154,930.6`) | `historical_oracle` | `S4` | `152,039.2` (`98.1%`) | **`1,787.69`** (`-80.6%`) | **`95,418.0`** (`-20.2%`) | `2.956` | `6,703` | `26` | `0/144` (`144 / 127`) | `1.90e-14` |
| `silverado_2020` (`154,930.6`) | `pass4_geo_m03` | `S1` | `101,222.6` (`65.3%`) | `9,525.04` | `125,616.5` (`2955 s`) | `2.370` | `0` | `0` | `-` | `8.27e-15` |
| `silverado_2020` (`154,930.6`) | `pass4_geo_m03` | `S2` | `140,647.0` (`90.8%`) | `5,692.49` | `115,290.9` (`2685 s`) | `2.706` | `3,187` | `0` | `-` | `2.63e-15` |
| `silverado_2020` (`154,930.6`) | `pass4_geo_m03` | `S3` | `143,215.2` (`92.4%`) | `5,639.50` | `108,298.9` (`2685 s`) | `2.798` | `6,441` | `144` | `-` | `5.45e-15` |
| `silverado_2020` (`154,930.6`) | `pass4_geo_m03` | `S4` | `143,215.2` (`92.4%`) | **`5,639.50`** (`-40.8%`) | **`108,298.9`** (`-13.8%`) | `2.798` | `6,441` | `144` | `0/144` (`133 / 125`) | `5.45e-15` |
| `uiseong_yeongdeok_2025` (`18,239.6`) | `historical_oracle` | `S1` -> `S3/S4` | `14,786.8` (`81.1%`) -> **`15,139.0` (`83.0%`)** | `878.20` -> **`526.05`** (`-40.1%`) | `7,368.2` -> **`5,486.1`** (`-25.5%`) | `1.321` -> `1.072` | `0` -> `495` | `63` | `0/96` (`96 / 89`) | `1.40e-14` |

**Corridor Redistribution Highlights (Counterfactual Simulated Scenarios):**
- **`kincade_2019`:** Static `S1` piles `80.6%` of simulated outflow onto `Old Redwood Highway (C1)`, stalling 12-hour arrival at `38.5%`. Dispersed `S3`/`S4` rebalance flow across `Old Redwood Highway (30.9%)`, `Fulton Road (22.7%)`, `Mendocino Avenue (20.7%)`, `Gravenstein Hwy N CA-116 (14.2%)`, `CA-128 (6.3%)`, and `Westside Road (5.2%)`, lifting simulated 12-hour arrival to **`96.4%`** (oracle) and **`91.8%`** (`pass4_geo_m03`) while cutting peak network queue by **`-23.6%`**.
- **`glass_2020`:** Static `S1` concentrates `50.4%` onto `Luther Burbank Memorial Hwy (CA 12)`. Dispersed `S3`/`S4` spread outflow across `CA 12 (29.9%)`, `Montgomery Drive (24.9%)`, `Old Redwood Hwy (18.7%)`, `US 101 (10.2%)`, `CA 29 / CA 128 (8.9%)`, and `Sonoma Hwy CA 12 (7.4%)`, reducing simulated entrapment by **`-5.7%`** (oracle) and **`-25.4%`** (`pass4_geo_m03`, where reactive `S2` actually *increased* simulated entrapment from `1,567.6` to `1,662.4` via late unbuffered rerouting, proving why `S3`/`S4`'s `1800 s` safety buffer prevents hazard-chasing).
- **`silverado_2020`:** Static `S1` loads `58.3%` onto I-5 (`Santa Ana Freeway 39.1% + San Diego Freeway 19.1%`) while foothill corridors (`SR-133`/`SR-241`/`SR-261`) become blocked, leaving `9,197.7` simulated entrapped vehicles (oracle) and `9,525.0` (`pass4_geo_m03`). Dispersed `S3`/`S4` balance load across `Jeffrey Road (18.3%)`, `Irvine Blvd (25.4% combined)`, `Alicia Pkwy (13.5%)`, `I-5 (23.5% combined)`, `Bryan Ave (11.7%)`, and `CA-133 (7.7%)`, slashing simulated entrapment by **`-80.6%`** (`9,197.7 -> 1,787.7`, oracle) and **`-40.8%`** (`9,525.0 -> 5,639.5`, `pass4_geo_m03`).

### 5.2 Counterfactual Queue & Congestion Duration Impact at Empirically Congested PeMS Stations

Evaluating `S3`/`S4` versus unguided `S1` directly on the exact OSM edges hosting the empirically congested PeMS loop detectors (`11` on Kincade, `9` on Glass, `13` on Silverado) demonstrates a dual physical effect in simulated scenarios:

| Fire ID | Sensor Tier | Empirically Congested PeMS Stations | Sum Peak Detector Queue `S1` -> `S3/S4` (veh) | Sum Congested Station-Minutes `S1` -> `S3/S4` | Congested Station-Minute Reduction (`S3/S4` vs `S1`) |
| :--- | :--- | ---: | ---: | ---: | ---: |
| `kincade_2019` | `historical_oracle` | 11 | `613.6` -> `1,050.2` | `2,835` -> **`1,975`** | **`-30.3%`** |
| `kincade_2019` | `pass4_geo_m03` | 11 | `613.6` -> `900.9` | `2,835` -> **`1,175`** | **`-58.6%`** |
| `glass_2020` | `historical_oracle` | 9 | `133.3` -> `706.3` | `700` -> **`490`** | **`-30.0%`** |
| `glass_2020` | `pass4_geo_m03` | 9 | `133.3` -> `585.9` | `700` -> **`290`** | **`-58.6%`** |
| `silverado_2020` | `historical_oracle` | 13 | `914.5` -> `1,010.8` | `4,195` -> **`910`** | **`-78.3%`** |
| `silverado_2020` | `pass4_geo_m03` | 13 | `914.5` -> `1,170.2` | `5,070` -> **`2,430`** | **`-52.1%`** |

**Physical Explanation:** `S3`/`S4` actively pull evacuees off endangered foothill/arterial streets and distribute them across multiple survivable freeway entrances on US-101 and I-5. While this raises instantaneous peak utilization across previously under-used mainline stations (`sum_peak_queue` rises from `133-914` to `586-1,170` veh), balanced dispersion clears bottlenecks dramatically faster, cutting total congested station-minutes across the empirically congested PeMS detectors by **`-30.0%` to `-78.3%`** across all six fire-tier pairs!

### 5.3 Exact Multi-Trip MILP Assisted-Rescue Fleet Sweep (`F in {2, 4, 8}`, Zero Retuning)

Across all new out-of-sample fires and both sensor tiers (`18/18` fleet runs), exact time-dependent HiGHS MILP (`solve_milp_deadline_rescue`, warm-started by Greedy at `F = 4`, `0` VAN entrapments, `100%` `verify_td_trips_valid` edge certification) satisfies **`MILP(S4) >= MILP(S3)` on `18/18` (`100%`)** and **`MILP >= Greedy` at `F = 4` on `24/24` (`100%`)**:

| Fire ID (`Pickup Demand`) | Sensor Tier | `MILP F=2` (`S3 -> S4`, `Delta`) | `MILP F=4` (`S3 -> S4`, `Delta`) | `Greedy F=4` (`S1 / S2 / S3 / S4`) | `MILP F=8` (`S3 -> S4`, `Delta`) | Edge Cert & VAN Entrapments |
| :--- | :--- | :---: | :---: | :---: | :---: | :---: |
| `kincade_2019` (`2,695`) | `historical_oracle` | `368 -> 397` (**`+29`**) | `693 -> 696` (**`+3`**) | `664 / 668 / 660 / 696` | `1,261 -> 1,364` (**`+103`**) | `100%` / `0` |
| `kincade_2019` (`2,695`) | `pass4_geo_m03` | `368 -> 381` (**`+13`**) | `688 -> 704` (**`+16`**) | `664 / 660 / 688 / 704` | `1,263 -> 1,315` (**`+52`**) | `100%` / `0` |
| `glass_2020` (`2,490`) | `historical_oracle` | `320 -> 320` (`0`) | `604 -> 604` (`0`) | `560 / 576 / 604 / 600` | `1,169 -> 1,194` (**`+25`**) | `100%` / `0` |
| `glass_2020` (`2,490`) | `pass4_geo_m03` | `304 -> 304` (`0`) | `584 -> 600` (**`+16`**) | `540 / 560 / 560 / 560` | `1,136 -> 1,168` (**`+32`**) | `100%` / `0` |
| `silverado_2020` (`2,514`) | `historical_oracle` | `344 -> 352` (**`+8`**) | `692 -> 692` (`0`) | `640 / 685 / 688 / 680` | `1,376 -> 1,380` (**`+4`**) | `100%` / `0` |
| `silverado_2020` (`2,514`) | `pass4_geo_m03` | `312 -> 354` (**`+42`**) | `648 -> 672` (**`+24`**) | `668 / 656 / 648 / 672` | `1,328 -> 1,354` (**`+26`**) | `100%` / `0` |
| `uiseong_yeongdeok_2025` (`1,224`) | `historical_oracle` | `-` | `384 -> 408` (**`+24`**) | `-` | `-` | `100%` / `0` |

Notice two Greedy dip witnesses eliminated by exact MILP on the new external fires: under `historical_oracle` at `F = 4`, Greedy dipped from `S3` to `S4` on BOTH `glass_2020` (`604 -> 600`, `-4`) and `silverado_2020` (`688 -> 680`, `-8`), whereas exact MILP strictly preserved monotonicity (`604 -> 604` and `692 -> 692`, beating Greedy by up to `+40` residents on `glass_2020 pass4_geo_m03` `600 vs. 560`).

### 5.4 Forecast Timing-Lag Robustness (`lag_shift in {-30, 0, +30} min`) & `G_lift` Pareto Leave-By

Under Experiment 13's locked `lag_safety_buffer_s = 1800.0` (`30 min`) and `gate_hold_horizon_s = 300.0`, **`18 / 18` (`100%`)** out-of-sample lag-shift evaluations satisfy `S4_entrapped <= S3_entrapped + 1e-6` with `0` false last-exit lockouts and `0` regressions:

| Fire ID | Sensor Tier | `lag = -30 min` (`S3` / `S4` Ent. Veh) | `lag = 0 min` (`S3` / `S4` Ent. Veh) | `lag = +30 min` (`S3` / `S4` Ent. Veh) | `G_lift (B=10)` Lifted Graph (`N / E`) | `G_lift` Pareto Origins / Cut-Stranding Alerts |
| :--- | :--- | :---: | :---: | :---: | :---: | :---: |
| `kincade_2019` | `historical_oracle` | `48.26 / 48.26` (PASS) | `48.26 / 48.26` (PASS) | `48.26 / 48.26` (PASS) | `8,216 / 15,478` | `152` origins / `66` cut-stranding alerts |
| `kincade_2019` | `pass4_geo_m03` | `54.38 / 54.38` (PASS) | `49.79 / 49.79` (PASS) | `49.79 / 49.79` (PASS) | `8,216 / 15,478` | `198` origins / `51` cut-stranding alerts |
| `glass_2020` | `historical_oracle` | `1,477.85 / 1,477.85` (PASS) | `1,477.85 / 1,477.85` (PASS) | `1,852.17 / 1,852.17` (PASS) | `7,882 / 14,868` | `104` origins / `67` cut-stranding alerts |
| `glass_2020` | `pass4_geo_m03` | `1,169.25 / 1,169.25` (PASS) | `1,169.25 / 1,169.25` (PASS) | `1,425.12 / 1,425.12` (PASS) | `7,882 / 14,868` | `77` origins / `138` cut-stranding alerts |
| `silverado_2020` | `historical_oracle` | `1,906.98 / 1,906.98` (PASS) | `1,787.69 / 1,787.69` (PASS) | `2,368.49 / 2,368.49` (PASS) | `18,479 / 27,622` | `75` origins / `8` cut-stranding alerts |
| `silverado_2020` | `pass4_geo_m03` | `4,487.49 / 4,487.49` (PASS) | `5,639.50 / 5,639.50` (PASS) | `5,780.48 / 5,780.48` (PASS) | `18,479 / 27,622` | `73` origins / `7` cut-stranding alerts |

---

## 6. Gate `G2`: Contention-Free 1-Core Operational Latency Audit

Standalone single-process timing (`OMP/OPENBLAS/MKL/VECLIB/NUMEXPR_NUM_THREADS=1`, archived in [g2_1core_latency_audit.json](g2_1core_latency_audit.json)) confirms every new external fire graph executes more than `120x` faster than the `10.0 s` operational budget and `49x` faster than the `1.0 s` `G_lift` reverse-routing budget:

| Fire ID | Nodes (`N`) | Directed Edges (`E`) | Active Origins | Exit Corridors | `S4` Update Med (s) | `S4` Update Max (s) [`<= 10.0 s`] | `G_lift (B=10)` Med (s) | `G_lift (B=10)` Max (s) [`<= 1.0 s`] | Gate `G2` |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | :---: |
| `kincade_2019` | `7,312` | `13,684` | `203` | `7` | `0.0786` | **`0.0802`** | `0.0080` | **`0.0083`** | **PASS** |
| `glass_2020` | `7,110` | `13,336` | `138` | `6` | `0.0746` | **`0.0761`** | `0.0075` | **`0.0081`** | **PASS** |
| `silverado_2020` | `17,178` | `25,036` | `78` | `8` | `0.0605` | **`0.0614`** | `0.0191` | **`0.0203`** | **PASS** |

---

## 7. Synthesis, Open Limitations & Recommended Next Priorities

Experiment 14 closes a major empirical validation gap for ISEF `EAEV` review by demonstrating **both** honest real-sensor hindcasting across `64` California PeMS stations, `647` Carr Fire survey respondents, `70` South Korean KEC expressway conzones, and `24` Lahaina UL FSRI anchors **and** `100%` zero-retuning Gate `G1`/`G2`/`G3`/`G4` generalization of WildfireGuardian's locked Layer 3 architecture on three brand-new external California wildfires.

**Honest Open Limitations Preserved for Future Work:**
1. **Wildfire-Calibrated Opt-In CTM Fundamental Diagram:** Frozen HCM capacity (`1,980 veh/h/lane`) overstates measured wildfire-evacuation lane throughput (`1,312-1,699 veh/h/lane`) by `1.165x-1.509x`. Future work should add an *opt-in* smoke/evacuation capacity discount (`~0.68x-0.85x`) and speed-drop curve without touching frozen `src/ctm_traffic.py` defaults.
2. **Background Non-Evacuee Traffic & Multi-Wave Zone Order Schedules:** Regional freeways carry substantial non-evacuee commuter/intercity volume alongside staggered multi-wave sheriff/police zone orders (`0-8 h`). Incorporating timestamped zone-level WEA/order schedules plus routine background O-D inflow will directly address the `170-390 min` early-onset bias and directional flow-share gap documented in Track 1.
3. **Unmodeled Mid-Evacuation Collisions, Ramp Metering & Police Contraflow:** Real bottlenecks such as the `00:41 PDT` Glass Fire collision (`N13-409668`) and Caltrans District 4/12 ramp metering are absent from static OSM attributes and require live CHP/Caltrans CAD incident ingestion paired with `human review` escalation.
4. **External Verification Items Still Tracked in [NEEDS.md](../NEEDS.md):** Explicit Kincade VDS ID table from Rohaert et al., raw KEC Dataset 148 15-minute CSV (`EX_API_KEY`), authorized SJSU WIRC `WRF-SFIRE` NetCDF outputs, and Korean `KOSIS_API_KEY` / `KMA_APIHUB_AUTH_KEY` archives for Uljin 2022 and Gangneung 2023.
