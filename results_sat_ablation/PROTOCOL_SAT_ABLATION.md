# Frozen Protocol: Full $2^4 = 16$ Satellite-Layer Ablation Study (`PROTOCOL_SAT_ABLATION.md`)

**Branch:** `research/sat-ablation-2026-12-18` (branched off `0aecd34`; `e2fcc20` and `main` untouched)  
**Status:** FROZEN PRIOR TO DATA DOWNLOAD AND ABLATION EXECUTION  
**Scope & Framing Notice:** Every reported metric is strictly **model output in retrospective replay scenarios or simulated scenarios** on public or read-only reconstructed inputs. No claim of real-world operational outcomes, agency adoption, "lives saved", what would have happened to real people, or "first" is permitted. For Lahaina 2023 (101 people died in the real fire), all routing and blocking numbers are strictly model output. All production defaults in `src/`, `data_cache/`, `results/`, and `results_exp6/` remain untouched; all new scripts, caches, tables, and figures live under `results_sat_ablation/`.

**External Path & Key Reachability Notice:**
- `/Users/jp/Desktop/wildfire` does not exist on this host (`No such file or directory`). All local reads use existing read-only repo caches (`data_cache/`) and existing read-only sibling repositories (`/Users/jp/wildfireguardian-forecast/`, `/Users/jp/Desktop/wildfire-route-evidence/`, `/Users/jp/Desktop/wfg-road-lost-first/`, `/Users/jp/Desktop/wfg-software-max/`) without writing inside them.
- `/Users/jp/wildfireguardian-keys/keys.env` exists but is **0 bytes (empty)** — zero API keys or login tokens are configured. Missing credential names and verified auth-gated endpoints (HTTP 302 to `urs.earthdata.nasa.gov`) are logged in `NEEDS.md`. **No satellite downloads are fabricated.**

---

## 1. Objective & Experimental Matrix ($2^4 = 16$)

Evaluate whether adding four open-source satellite layers on top of **Baseline (`[]` = standard Geostationary active fire + VIIRS 375 m)** improves road-blocking safety (primary: lower **False Negative Rate** / higher **Blocked-Road Recall**) enough to justify added ingestion time, per-update inference latency, peak RSS / traced heap memory, and local disk footprint.

All $2^4 = 16$ subsets of `{L1, L2*, L3, L4*}` are run identically:
- **0 removed (1 config):** `[L1, L2*, L3, L4*]`
- **1 removed (4 configs):** `[L2*, L3, L4*]`, `[L1, L3, L4*]`, `[L1, L2*, L4*]`, `[L1, L2*, L3]`
- **2 removed (6 configs):** `[L1, L2*]`, `[L1, L3]`, `[L1, L4*]`, `[L2*, L3]`, `[L2*, L4*]`, `[L3, L4*]`
- **3 removed (4 configs):** `[L1]`, `[L2*]`, `[L3]`, `[L4*]`
- **4 removed (1 config):** `[]` (Baseline only)

An asterisk (`*`) explicitly marks layers where the exact named target product requires an unavailable API key or lacks a historical archive and is substituted by a **real, strictly causal, unauthenticated open-access satellite/land-surface product** (never synthetic data).

---

## 2. Exact Sensor-Date Mapping & Provenance

| Fire Case | Role | Ignition / Replay Time Interval | Baseline `[]` (GEO + VIIRS) | `L1` / `L1*` Fast GEO | `L2*` Moisture / VWC | `L3` Sentinel-1 C-band SAR (10 m RTC, MPC) | `L4*` 30 m Canopy + Thermal Water Stress |
|---|---|---|---|---|---|---|---|
| **Camp Fire 2018** (Butte Co., CA) | Primary | Ign `2018-11-08 06:15 PST` (`14:15Z`); eval `11-08 07:00`–`11-09 23:00 PST` | GOES-16 `ABI-L2-FDCC` 5-min (masks 10–14, 30–34; `r = 1414.2 m`) + VIIRS S-NPP/NOAA-20 375 m | `L1*`: GOES-16 `ABI-L1b-RadC` 5-min C07/C14 (`13:30–20:00Z`) causal MIR–TIR anomaly + FDCC codes 15/35 *(GOES-18 did not exist; M1 not over CA until `19:00Z`)* | `L2*`: MODIS `MOD09A1` 500 m pre-fire NDII + ERA5-Land 9 km hourly SM & T/RH *(SMAP `SPL3SMP_E` = HTTP 302)* | Pre: `S1A des 115` `2018-10-28T14:15Z`; **Mid-fire causal:** `S1A des 115` **`2018-11-09T14:15Z` (`06:15 PST`)** | `L4*`: LANDFIRE `LF2016_CH/CBH/CBD` 30 m + HLS `S30` `2018-10-27` + Landsat C2 L2 `lwir11` TVDI *(GEDI launched Dec 2018 — excluded to prevent leakage; ECOSTRESS = HTTP 302)* |
| **Uiseong-Andong 2025** (incl. Yeongdeok `RD9–RD12`, KR) | Primary | Run eval `2025-03-25 06:00`–`03-26 08:00 KST` (`2025-03-24 21:00Z`–`03-25 23:00Z`) | Cached `fire_discs.json`: Himawari-9 AHI 10-min (`2000 m`) + VIIRS S-NPP/NOAA-20 (`375 m`) + MODIS (`1000 m`, matching Exp 6; strict AHI+VIIRS check reported separately) | `L1*`: Real **GK-2A AMI L1B `LA` 2-min** `sw038`/`ir105` (`05:00–13:00Z` = `14:00–22:00 KST`, `r = 2000 m` matching AHI) causal MIR–TIR anomaly *(NMSC L2 `FF` requires key)* | `L2*`: MODIS `MOD09A1` 500 m pre-fire NDII + ERA5-Land 9 km hourly SM & T/RH *(SMAP `SPL3SMP_E` = HTTP 302)* | Pre: `S1A asc 54` `2025-03-09T09:24Z` (fuel mask only); **0 mid-fire passes** (`Mar 21 -> Apr 02` gap, verified on MPC + CDSE) | `L4*`: Meta/WRI GEDI-calibrated CHM (~30 m overview, 2018–2020) + ESA WorldCover 2021 + HLS `S30`/`L30` `2025-03-19` NDVI + Song (2026)/Won (2006) allometry + Landsat C2 L2 `lwir11` TVDI |
| **Lahaina 2023** (Maui, HI) | Primary | PM flare-up `2023-08-08 14:55 HST` (`08-09 00:55Z`); eval `14:00–02:30 HST` | GOES-18 `ABI-L2-FDCC` 5-min PACUS (masks 10–14, 30–34; `r = 1414.2 m`) + VIIRS 375 m *(0 VIIRS passes during `14:36–01:25 HST` gap)* | `L1*`: GOES-18 `ABI-L1b-RadC` 5-min PACUS C07/C14 (`00:00–06:00Z`) causal MIR–TIR anomaly + FDCC codes 15/35 *(verified M1/M2 missed Maui)* | `L2*`: MODIS `MOD09A1` 500 m pre-fire NDII + ERA5-Land 9 km hourly SM & T/RH *(SMAP `SPL3SMP_E` = HTTP 302)* | Pre: `S1A des 160` `2023-08-06T16:24Z` (fuel mask only); **0 mid-fire passes** (`2023-08-09 asc 22` swath missed West Maui; next pass `2023-08-16`) | `L4*`: Meta/WRI GEDI-calibrated CHM (~30 m) + LANDFIRE `LF2016_CBH/CBD` *(strictly pre-2023)* + HLS `S30` `2023-08-08T21:09Z` + Landsat C2 L2 `lwir11` TVDI |
| **Eaton 2025** (Altadena, CA) | Supplemental (tests native 1-min GOES-18 FDCM2 + mid-fire S1) | Ign `2025-01-07 18:11 PST` (`01-08 02:11Z`); eval `01-07 18:00`–`01-09 06:00 PST` | GOES-18 `ABI-L2-FDCC` 5-min (masks 10–14, 30–34; `r = 1414.2 m`) + VIIRS 375 m | **Native `L1`**: Cached GOES-18 `ABI-L2-FDCM2` **1-min** mesoscale (masks 10–15, 30–35; `r = 1414.2 m`) | `L2*`: MODIS `MOD09A1` 500 m pre-fire NDII + ERA5-Land 9 km hourly SM & T/RH | Pre: `S1A asc 64` `2024-12-28T01:50Z`; **Mid-fire causal:** `S1A asc 64` **`2025-01-09T01:50Z` (`01-08 17:50 PST`)** | `L4*`: LANDFIRE `LF2024_CH/CBH/CBD` 30 m *(strictly pre-2025)* + HLS `S30` + Landsat C2 L2 `lwir11` TVDI |

*Note on `NOAA NGFS`:* Official operational NGFS outputs have no public historical AWS S3 archive for 2018–2025 (and NGFS was not operational in 2018). Logged in `NEEDS.md`.

---

## 3. Evaluation Ground Truth & Splits (Identical Across All 16 Configs)

1. **Camp Fire 2018** (reusing exact Exp 6 `load_camp_dataset()` targets — strictly satellite observations as fire input, NO NIST `FIRE_ARRIVAL` ground reports leaked into inputs):
   - `195` placed NIST `ROAD_CLOSED` (positive = blocked) + `23` placed NIST `ROAD_PASSABLE` (negative = passable; class-matched `CIV_CLEAR` vs `ENG_RESPONDER`), `23` NIST TN 2252 burnover sites, and `943` site-hours (`23 × 41` hourly ticks, `11-08 07:00` to `11-09 23:00 PST`) for false-block hours.
   - Because `n = 23` passable rows are small, we also record a secondary balanced-time **pre-blocking hourly negative check** and **943 site-hour FPR** alongside the primary 195/23 metrics (with 95% Wilson CIs).
   - Lead time: `t_recorded - t_first_blocked` (positive = early warning) measured over a 5-min causal scan of each of the 195 blocked roads from `06:00 PST` Nov 8 to `t_recorded + 180 min`.
2. **Uiseong-Andong 2025** (reusing exact Exp 6 `load_korea_dataset()` targets):
   - `12` official corridors `RD1–RD12` (`8` expressway, `4` local `RD9–RD12`, `386` unique cells), evaluated on `157` 10-min ticks (`2025-03-25 06:00` to `2025-03-26 08:00 KST`).
   - Primary recall: blocked at recorded time or within `[-120, +30] min` (`/12`, plus tight local onset `/4`).
   - Primary specificity / FPR & Brier: exact Exp 6 buffered hourly corridor calibration grid (`n = 176`: `164` pre-blocking hourly negatives `>= 30 min` before `t_rec`, `12` positives at `t_rec`), plus expressway pre-blocking false-block hours (`all8` and `dedup3`).
   - Lead time: `t_rec - t_nearest_onset` (min) across `RD1–RD12` (and separately for the 4 tight local corridors `RD9–RD12`).
3. **Lahaina 2023** (from read-only `wfg-road-lost-first/fires/lahaina_2023/inputs/events.csv`, FSRI/MPD/MFD):
   - `22` timed, placed `cause_fire = yes` `ROAD_BLOCKED` events (`2023-08-08 15:21` to `2023-08-09 02:00 HST`) — plus secondary `27` pooled fire-caused events (adding `4` `ENTRAPMENT` + `1` `BURNOVER` timed+placed).
   - Negatives (passable / non-fire): strictly pre-fire hourly ticks (`>= 60 min` before each road's `t_rec`, starting `14:00 HST`) across the 22 road locations, PLUS `3` far-outside perimeter police traffic-control points (`LAH-E075` Kaanapali Pkwy, `LAH-E077` Kai Hele Ku St, `LAH-E062` Olowalu — never burned) evaluated hourly over `14:00–02:00 HST`.
   - Lead time: `t_rec - t_first_blocked` (min) from `14:00 HST` to `t_rec + 180 min`.
4. **Eaton 2025 (Supplemental)** (from read-only `wfg-road-lost-first/fires/eaton_2025/inputs/events.csv`):
   - `20` timed, placed `cause_fire = yes` events (`4` `ROAD_BLOCKED` + `16` `ENTRAPMENT`), paired with strictly pre-fire hourly negatives (`>= 60 min` before `t_rec`, starting `18:00 PST` Jan 7).
   - Note: pooled 3-fire primary Pareto ranking uses **Camp Fire 2018 + Uiseong-Andong 2025 + Lahaina 2023** (the 3 core repo fires); **Eaton 2025** is reported in its own rows and a separate 4-fire check.

---

## 4. Frozen Coupling Constants & Equations (No Post-Hoc Tuning)

- **Core PASS-4 v3:** `upstream_mode = "wind_ellipse"`, `use_slope_wind = True`, `use_smoke = True`, `use_burnout = True`, `use_vehicle_classes = True`, `p_passable_block_threshold = 0.50`, `flaming_residence_s = 3600.0`, `debris_clearance_s = 10800.0`.
- **`L1*` Causal MIR–TIR Anomaly Detector** (`UNSOURCED` frozen thresholds, applied identically to GOES-16, GOES-18, and GK-2A):
  - Reject cold cloud `T_tir < 260.0 K` (and invalid DQF).
  - Temporal baseline per pixel: preceding clear unflagged scans in `[t - 3600 s, t - 600 s]` (min 3 scans); `sig_t = max(0.8 K, 1.4826 * MAD(dT))`.
  - Spatial background annulus: Chebyshev radius `2..6` pixels excluding hot (`T_mir > 325 K` or `dT > 18 K`) and cloudy pixels; `sig_s = max(1.0 K, 1.4826 * MAD(dT))`, `sig_m = max(1.0 K, 1.4826 * MAD(T_mir))`.
  - Trigger if: (a) absolute `T_mir >= 355 K` & `dT >= 15 K` (day) or `T_mir >= 320 K` & `dT >= 10 K` (night), OR (b) contextual+temporal `T_mir >= 305 K` (day) / `295 K` (night), `dT - med_s >= max(6.0, 3.5 * sig_s)`, `T_mir - med_m >= max(5.0, 3.0 * sig_m)`, and (when baseline exists) `dT - med_t >= max(3.5, 3.0 * sig_t)`. (Solar zenith `< 85°` defines day, or local hour `07–19` fallback.)
  - Timestamped at scan end time (`scan_end_utc` / `observation_end_time`).
  - False-alarm audit: count detections outside a 10 km buffer of the known final perimeter / active fire cluster.
- **`L2*` Moisture / VWC Coupling:**
  - `NDII = (B02 - B06) / (B02 + B06)` from latest pre-fire MODIS `MOD09A1` (500 m); `fmc_foliar_pct = clip(60.0 + 180.0 * clip(NDII, 0.0, 0.50), 65.0, 140.0)` (`UNSOURCED`).
  - Dead-fuel EMC (`Simard 1968`, dry-basis fraction, `SOURCED`) from hourly ERA5-Land `T_2m`, `RH_2m`, blended with top-7 cm soil moisture `sm_fmc = clip(0.03 + 0.35 * SM, 0.03, 0.28)` (`UNSOURCED`): `fmc_eff = 0.6 * fmc_emc + 0.4 * sm_fmc`.
  - `m_ros = clip(rothermel_moisture_spread_multiplier(fmc_eff, m_x=m_x, fmc_ref=0.10), 0.25, 2.0)` (`SOURCED` Rothermel 1972 Eq. 52 via `src/korean_fuel_physics.py`; clamp `UNSOURCED`).
  - Scales upstream head spread speed (`v_head_eff = v_head_base * m_ros`) and `byram_intensity_kw_m` (`I_B_eff = I_B_base * m_ros`).
  - `burn_condition`: `"extreme"` (`fmc_eff < 0.08`), `"moderate"` (`0.08 <= fmc_eff < 0.14`), `"low"` (`>= 0.14`) (`UNSOURCED`).
- **`L3` Sentinel-1 SAR (10 m RTC, 3×3 boxcar speckle filter):**
  - `VH_dB = 10 log10(VH)`, `VV_dB = 10 log10(VV)`, `RVI = 4 * VH / (VV + VH)` (100 m mean around road point).
  - Pre-fire non-fuel mask: `(VH_dB < -22.0) and (RVI < 0.20)` sets `vh_default_m = min(vh, 2.0)` and `is_crown_fire = False` (never suppresses direct flame impingement or smoke).
  - Causal mid-fire change mask (`t_eval >= t_s1_pass`, Camp Fire `2018-11-09T14:15:13Z` and Eaton `2025-01-09T01:50Z` only; 0 mid-fire passes on Lahaina/Uiseong): fraction of valid pixels within 100 m with `(dVH_dB <= -2.5)` OR `(abs(dVV_dB) >= 3.0)` `>= 0.20` (`UNSOURCED`) flags causal SAR burn/damage confirmation -> caps `p_passable <= DEBRIS_P_PASSABLE_RANGE[vc][0]` (`0.15` CIV, `0.55` VAN, `0.75` ENG) and preserves `telemetry_observed = True` (`POST_FRONT_DEBRIS`) during optical/IR telemetry blackouts.
- **`L4*` 30 m Canopy Structure (`VH, CBH, CBD`) + Thermal Water Stress (`TVDI`):**
  - Sampled over 150 m buffer around each road point: `vh_eff_m = clip(p75(VH_150m), 1.5, 35.0)` (`UNSOURCED`).
  - `TVDI = clip((LST - LST_min(NDVI)) / (LST_max(NDVI) - LST_min(NDVI)), 0, 1)` (`SOURCED` Sandholt et al. 2002) from pre-fire Landsat C2 L2 `lwir11` + 30 m NDVI; `fmc_foliar_eff = clip(fmc_foliar_base * (1.15 - 0.35 * TVDI), 60.0, 130.0)`.
  - Van Wagner (1977, 1993) via `src/korean_fuel_physics.py`: computes `I_0`, `R_active`, `cfb`, `I_B_eff = clip(I_s + cfb * H * w_c * R_eff, 500.0, 50000.0)`, `is_crown_eff = (cfb >= 0.10)`, `debris_impact_margin_m = clip(2.0 * vh_eff_m, 10.0, 60.0)`.
- **Outage Resilience Stress Test (for `L3` vs `HazardMemoryV2`):**
  - On Camp Fire (`t_out = 2018-11-09 06:30 PST`, immediately after the causal `06:15 PST` S1A pass; 30/60/120 min Mode 1 & Mode 2 blackouts) and Uiseong (`t_out = 2025-03-25 19:00 KST`; 30/60/120 min), measure silent false-OPEN rate (`0%` target), stale `UNKNOWN_UNOBSERVED` count, and SAR-recovered confirmed-burnover count.
- **End-to-End Closed-Loop Routing Check (`ClosedLoop_E3_300s`):**
  - On `camp_0830`, `uiseong_1400`, and `lahaina_1500` (`n_cal = 20`, `n_oos = 10` per snapshot = 30 simulated OOS worlds per config), run `CausalClosedLoopControllerV2` across all 16 configs with `CausalFeedConfig` parameterized directly by each config's empirical `(recall, median_positive_lag_s)` on that fire and `delta_replan_s = 120` when 2-min `L1` GK-2A is active on Uiseong (else `300 s`). Clearly reported as **simulated closed-loop routing coupled to empirical satellite-layer metrics**.
- **Compute, Memory & Disk Profiling:**
  - Every `(fire, config_id)` is profiled in a **fresh isolated Python subprocess** measuring: `ingest_preprocess_s`, `update_latency_med_ms`, `update_latency_p95_ms`, `peak_rss_mb` (`resource.getrusage(RUSAGE_SELF).ru_maxrss / 1024^2` on macOS), `tracemalloc_peak_mb`, and `disk_cache_mb` (sum of exact local cache files required by active layers).

---

## 5. Primary Metrics, Pareto Frontier & Decision Rules

- **Primary safety metric:** False Negative Rate `FNR = FN / (TP + FN)` (missed blocked roads) and Blocked-Road Recall `1 - FNR` (`CIV` class primary; `VAN`/`ENG`/`CM` also logged).
- **Secondary accuracy metrics:** False Positive Rate `FPR = FP / (FP + TN)`, Specificity `1 - FPR`, Precision, F1, Brier score & Balanced Brier score on `PASS-4` `p_passable`, median and p95 warning lead time (min), and simulated OOS entrapments + throughput.
- **Pareto frontier (3 objectives, all minimize):** `(pooled_FNR, pooled_p95_latency_ms, pooled_peak_rss_mb)` — also verified using `delta_tracemalloc_mb` and per-fire.
- **Decision outputs:** (a) overall safest config (lowest pooled FNR, tie-break lowest FPR then lowest p95 latency), (b) best cost-effective config (highest FNR reduction per ms and per MB above Baseline `[]`, plus Pareto knee), and (c) layers adding overhead without measurable safety gain (drop recommendations).
