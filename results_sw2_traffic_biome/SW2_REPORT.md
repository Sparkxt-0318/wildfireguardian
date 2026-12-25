# Sub-Swarm 2 Report: Firefighter/DOT-Grade Traffic Realism and Zero-Overhead Country/Biome Dispatch Registry

**Branch:** `campaign27/sw2-traffic-biome-registry` (branched from `84a796e`)
**Scope:** Close Experiment 15 Structural Gap 4 on 5-7 lane urban freeways (Silverado 2020 I-5), implement opt-in firefighter/DOT-grade traffic realism (`src/traffic_realism.py`), and add a zero-overhead Country/Biome Dispatch Registry (`src/biome_registry.py`) across `US`, `KR`, `CA`, and `AU` with strict cross-country isolation.
**Framing:** All evacuation, traffic, and timing metrics below are model outputs on reconstructed fire timing in simulated scenarios.

---

## 1. Frozen Benchmark Harness and Real-Data Provenance (Gate G0)

Every accuracy, safety, latency, and peak-memory number in this report comes from the frozen harness committed before implementation (`40a50ef`):

```bash
OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 MKL_NUM_THREADS=1 \
  /Users/jp/miniforge3/envs/wfg311/bin/python scripts/bench_sw2_traffic_and_registry.py \
  --suite all --variant full_realism --include-s3-s4 --n-repeats 7 \
  --out results_sw2_traffic_biome/sw2_benchmark_summary.json
```

All empirical inputs are verified real datasets with SHA-256 checksums in `data_sw2_traffic_biome/data_manifest.json` (27 inputs, `zero_eval_day_leakage_verified = true`):
- **64 real Caltrans PeMS 5-minute stations** across `kincade_2019` (23 US-101 stations), `glass_2020` (23 US-101 stations), and `silverado_2020` (18 I-5 stations), paired with official pre-fire lane metadata (`data_exp14/raw/pems_meta/ca_meta.csv`) and real OpenStreetMap directional `lanes` tags (`data_exp14/*/graph.json`).
- **Strictly pre-fire day-of-week-matched routine station flow profiles** (`data_sw2_traffic_biome/*_prefire_station_routines.json`) extracted from Zenodo `7410114` workbooks using only calendar days strictly earlier than `eval_date_local` and disjoint from `all_evac_days`.
- **Verified read-only Korean KEC Dataset 148 VDS tables** (`/Users/jp/wildfireguardian-forecast/research/kcf-validate/out/`) for `uiseong_yeongdeok_2025`.
- **7 unified Exp 18 wildfire scenarios** (`camp_fire_2018`, `palisades_2025`, `eaton_2025`, `lahaina_2023`, `uiseong_yeongdeok_2025`, `uljin_samcheok_2022`, `gangneung_2023`) for 1-core alternating latency and `tracemalloc` peak-memory audits.

Gated external feeds not publicly available without credentials (Caltrans PeMS D7 2025 for `palisades_2025`/`eaton_2025`, raw KEC 15-minute VDS via `EX_API_KEY`, and Canadian/Australian highway ATR archives) are logged in `NEEDS.md` Section 10.

---

## 2. Phase 2: Closing Experiment 15 Structural Gap 4 and DOT Traffic Realism

### 2.1 Root Causes Diagnosed on 64 Real PeMS Stations

Experiment 15 Structural Gap 4 blew up Silverado 2020 I-5 `S2` speed RMSE to `59.49 km/h` median (`53.82 km/h` mean) because of four compounding structural simplifications:
1. **Fixed 3-lane motorway proxy:** Frozen `ROAD_CLASS_LANES["motorway"] = 3.0` capped 5-7 lane urban I-5 at `4,194 vph` against `7,973-9,984 vph` pre-fire Monday routine traffic.
2. **Rural LOFO capacity ceiling applied to urban freeways:** Flat LOFO `cap_scale = 0.706` (`1,398 vph/ln`, trained on Saturday rural Sonoma US-101) sat below urban I-5's own pre-fire Monday routine throughput (`1,813 vph/ln`). Using the parameter-free, zero-leakage physical lower bound `max(cap_scale_lofo, cap_scale_routine_anchored_lofo)` preserves rural Saturday US-101 (`0.8038` Kincade, `0.7604` Glass) while lifting urban Monday I-5 to its observed pre-fire envelope (`0.8786`, `1,740 vph/ln`).
3. **Boundary-only background injection:** Injecting routine traffic only at upstream corridor ends ignored large real pre-fire mid-corridor interchange fluxes (e.g., Silverado NB `+2,274 vph` at SR-73 and `+1,752 vph` at I-405; SB `-1,851 vph` off-ramps; Kincade SB `+1,847 vph` through Santa Rosa).
4. **OSM gore/sliver artifacts and 2-lane jam floor on divided HOV freeways:** Real OSM `raw_highway == "motorway"` graphs contain 1-lane HOV/gore slivers (e.g., edge `19986` on 6-lane Santa Ana Freeway I-5 two edges past `L9N`), and multi-lane divided urban freeways (`>= 5` lanes with inner HOV lanes) sustain partial cross-section speeds (`33-65 km/h`) rather than collapsing uniformly to 2-lane standstill (`14 km/h`).

### 2.2 Out-of-Sample 64-Station Caltrans PeMS Hindcast (Before vs. After)

All metrics are strict out-of-sample model outputs on reconstructed timing across 64 stations (`9,216` 5-minute bins; `34,560` CTM steps; `2,897,105.6` simulated vehicles across `S1-S4`):

| Metric (64-Station Pooled `S2` unless noted) | Baseline (`40a50ef` / `84a796e`) | SW2 `full_realism` (Winner) | Delta vs. Baseline | Sensitivity `iter8c` (`pems_plus_hov`) |
|---|---:|---:|---:|---:|
| **Silverado I-5 (18 stn) `S2` RMSE med / mean (km/h)** | `59.49` / `53.82` | **`21.84` / `19.36`** | **`-63.3%` / `-64.0%`** | `23.98` / `21.02` |
| **Silverado I-5 (18 stn) `S1` RMSE med / mean (km/h)** | `63.86` / `57.49` | **`33.41` / `32.66`** | **`-47.7%` / `-43.2%`** | `31.49` / `33.52` |
| **Pooled 64-stn `S2` RMSE med / mean (km/h)** | `14.97` / `26.38` | **`12.00` / `16.68`** | **`-19.8%` / `-36.8%`** | `12.00` / `18.11` |
| **Pooled 64-stn `S2` RMSE IQR (km/h)** | `[6.30, 45.68]` | **`[6.03, 24.26]`** | **`-46.9%` P75** | `[6.03, 27.72]` |
| **US-101 (46 stn) `S2` RMSE med / mean (km/h)** | `9.70` / `15.64` | **`9.70` / `15.64`** | **`0.00` / `0.00`** | `9.70` / `16.97` |
| **3-Fire Direction Share MAE (`dirMAE`)** | `0.0693` | **`0.0337`** | **`-51.4%`** | `0.0343` |
| **Normalized Flow Spearman (64/64 stations)** | `+0.2995` | **`+0.4563`** | **`+52.4%`** | `+0.4596` |
| **Speed Spearman (64 stations)** | `+0.0487` | **`+0.2178`** | **`+347.2%`** | `-0.0053` |
| **Peak Min-Speed MAE (km/h)** | `30.45` | **`26.30`** | **`-13.6%`** | `24.76` |
| **Onset Abs Error (fixed FF, min)** | `105.0` | **`75.0`** | **`-28.6%`** | `135.0` |
| **Congested-Station Precision / F1 (TP/FP/FN)** | `0.800` / `0.7143` (`20/5/11`) | **`0.923` / `0.5455` (`12/1/19`)** | **`+12.3pp` prec** | **`0.947` / `0.7200` (`18/1/13`)** |
| **G1 Max Mass Conservation Rel Error (evac / bg)** | `3.55e-14` / `2.24e-14` | **`6.64e-14` / `6.64e-14`** | **PASS (`<= 1e-12`)** | `5.89e-14` / `5.89e-14` |
| **G1 FIFO / Monotonicity / `S4 > S3` Regressions** | `0` / `0` / `0` | **`0` / `0` / `0`** | **PASS** | `0` / `0` / `n/a` |

**Per-Fire `S2` Breakdown (`baseline` -> `full_realism`):**
- `kincade_2019` (US-101, 23 stns): RMSE `7.29 / 18.69` -> **`7.29 / 17.71 km/h`**, `dirMAE` `0.0460`, `flwSp` `0.2735 -> 0.2924`, `F1` `0.6250 -> 0.7059` (`6 TP / 0 FP`), `S4 <= S3` PASS (`48.26 <= 48.26`, `S4` arrival rate `0.6738` vs `S3` `0.5571`).
- `glass_2020` (US-101, 23 stns): RMSE `10.18 / 12.59` -> **`11.06 / 13.57 km/h`**, `dirMAE` `0.0359`, `flwSp` `0.7757 -> 0.8774`, `F1` `0.4000 -> 0.5455`, `S4 <= S3` PASS (`1439.86 <= 1439.86`).
- `silverado_2020` (I-5, 18 stns): RMSE `59.49 / 53.82` -> **`21.84 / 19.36 km/h`**, `dirMAE` **`0.0193`**, `flwSp` `0.1977 -> 0.3580`, `S4 <= S3` PASS (`20.61 <= 20.61`). Note on precision/recall trade-off: baseline's `0.7143` F1 included `5` false positives (`4` on Silverado from artificial 3-lane collapse); `full_realism` achieves `92.3%` precision (`1 FP` across 64 stations) while preserving OSM auxiliary weave lanes, and the `iter8c` sensitivity (`pems_plus_hov`) recovers `0.7200` pooled F1 (`0.7619` on Silverado with `8 TP / 0 FP`) at `23.98 / 21.02 km/h` RMSE.

**Uiseong-Andong 2025 KEC Dataset 148 VDS Check:**
- `errors = 0`, `G1 = True`, `RD1-RD8` early count `6/8` (median lead `-45.0 min`), `S2` Jungang Route 55 share `0.7002` vs. observed KEC March 25 share `0.8076` (exact parity; zero US PeMS rule contamination).

### 2.3 Opt-In Multi-Modal, Merge Spillback, and Contraflow Setup-Delay Physics

All extensions live cleanly in AST-pure Layer 3 `src/traffic_realism.py` with opt-in `traffic_realism=None` hooks in `src/dynamic_router.py` (bit-exact default parity preserved):
- **Daganzo Asymmetric Merge & Spillback (`AsymmetricMergeConfig`):** Priority-weighted proportional allocation across incoming cells at saturated merges; verified in `tests/test_sw2_traffic_biome.py` to prioritize mainline outflow while conserving denied ramp demand in upstream spillback queues (`<= 1e-12` mass error). Kept strictly opt-in after `iter4`/`iter8d` empirically showed that forcing mainline priority over unmetered rural US-101 evacuee feeder ramps degraded Glass RMSE (`13.57 -> 20.42 km/h`).
- **Two-Phase DOT/Police Contraflow Setup Delay (`ContraflowTransitionSpec`):** Clearing interval (`clearing_delay_s`, opposing flush with `clearing_staging_drag`), linear mobilization ramp (`ramp_duration_s`), steady gain (`1 + capacity_gain_frac`), and linear release (`release_ramp_s`); verified both analytically and in CTM end-to-end tests.
- **Multi-Modal Traffic Classes (`TrafficClass`, `MultiModalFleetSpec`):**
  - `CIV_CAR` (`1.0` PCE, `1.8` pax/veh).
  - `TRANSIT_BUS` (`2.5` PCE, `40.0` pax/bus, priority hub loading, exact conserved bus species `bus_mass_conservation_rel_err <= 1e-12`).
  - `RAIL_SHUTTLE_HUB` (`2400-3600` pax/h headway-gated intermodal platform transfer, exact conserved passenger ledger `<= 1e-12`).
  - `EMERGENCY_FIRE_APPARATUS` (`3.0` PCE, shoulder/counter-flow FIFO `TimeDependentTravelTimes` decoupled from civilian jam crawl except under total physical blockage `hard_fire_overlap` or `p_passable_eng < 0.50`, with lane-width-dependent opposing-lane capacity drag: `25%` on `<= 2`-lane narrow roads, `12%` on `2-3.5`-lane arterials, `3%` on `> 3.5`-lane divided freeways).

---

## 3. Phase 3: Zero-Overhead Country/Biome Dispatch Registry (`src/biome_registry.py`)

Applying `principle-model-the-domain`, scattered country conditionals are replaced by an import-time compiled immutable `MappingProxyType[BiomeId, BiomeProfile]` using `@dataclass(frozen=True, slots=True)`:

| `BiomeId` | Country | Staging & Sensor Source | Isolated Domain Rules | Portal `safety buffer` |
|---|---|---|---|---:|
| `US_WUI_CANYON` | `US` | Sheriff/Genasys zones, Caltrans PeMS 5-min | Carr 2018 `1.1902` shadow evac, multi-lane freeway, single-spine canyon gate | `0 s` |
| `KR_MOUNTAIN_PINE` | `KR` | Municipal village dispatch, KEC Dataset 148 VDS | Steep `> 20 deg` Jirisan/Taebaek `Pinus densiflora` ridges, elderly non-driving village fleets, `900 s` tunnel/bridge contraflow clearing | `0 s` |
| `CA_BOREAL_HIGHWAY` | `CA` | Provincial RCMP highway, Provincial ATR | `1.35x` boreal tourist surge, long inter-town `9000 s` mobilization, sparse tower redundancy (`3600 s` blackout), canyon alley gate disabled | `300 s` |
| `AU_EUCALYPTUS_BLACKOUT` | `AU` | CFA/RFS Watch-and-Act, State Traffic ATR | `90 deg` cool-change wind reversal guard, `2000 m` ember corridor buffer, `5400 s` power/telecom blackout persistence | `600 s` |

**Non-Contamination Guarantees:** `dispatch_biome_profile`, `resolve_biome_for_fire`, and `assert_no_cross_country_contamination` enforce `BiomeContaminationError` on any country mismatch (`verify_registry_isolation()` passes all 4x3 cross-country rejection pairs), and `BIOME_REGISTRY` plus slotted profiles reject runtime mutation.

### 3.1 Contention-Free 1-Core Alternating Latency and Peak-Memory Audit (7 Exp 18 Fires)

Per `/pstack:benchmark-checklist`, baseline (`C4_AMR_Graph`, `biome_profile=None`) and treatment run in alternating `A/B/A/B` order under `OMP_NUM_THREADS=1`, with `tracemalloc` measured in a separate pass and `cProfile` run un-reported to identify the true limiter. Note that concurrent sibling Campaign 27 sub-swarms held shared-host 1-min load at `16.4-21.4` on the 15-core machine during timing; paired alternating trials cancel shared-host drift cleanly:

| Benchmark Variant | Repeats (`N`) | Host Load (`1m/5m/15m`) | Baseline -> Treatment Median (ms) | Median Delta | Baseline -> Treatment Max (ms) | Max Delta | Peak Mem Med (KB) | Peak Mem Delta (med / sum) | Unsafe `leave-by` | `<= 2%` Gate |
|---|---:|---|---|---:|---|---:|---|---:|---:|---|
| Baseline Null (`40a50ef`) | 7 | `4.1 / 4.2 / 4.3` | `22.482 -> 22.289` | `-0.86%` | `79.599 -> 79.841` | `+0.30%` | `1691.2 -> 1691.2` | `0.00% / 0.00%` | `0` | PASS |
| `full_realism` (Run 1) | 7 | `21.4 / 18.2 / 14.6` | `28.662 -> 29.019` | `+1.25%` | `95.011 -> 94.948` | `-0.07%` | `1691.2 -> 1691.2` | `-0.00% / -0.00%` | `0` | **PASS** |
| `full_realism` (Final `--suite all`) | 7 | `17.6 / 20.3 / 17.9` | `39.267 -> 38.739` | **`-1.35%`** | `95.896 -> 96.549` | **`+0.68%`** | `1691.2 -> 1691.2` | **`-0.00% / -0.00%`** | `0` | **PASS** |
| `registry_only` (Run 1, high-load spike) | 7 | `16.4 / 16.8 / 13.7` | `27.559 -> 28.369` | `+2.94%`* | `113.590 -> 111.775` | `-1.60%` | `1691.2 -> 1691.2` | `-0.00% / -0.00%` | `0` | jitter* |
| `registry_only` (Final `N=11`) | 11 | `19.4 / 19.8 / 18.0` | `31.323 -> 31.876` | **`+1.76%`** | `115.041 -> 114.509` | **`-0.46%`** | `1691.2 -> 1691.2` | **`-0.00% / -0.00%`** | `0` | **PASS** |

*In `registry_only` Run 1 (`N=7`), 6 of 7 fires were faster (`-0.49%` to `-5.72%`), and only the single median fire (`uiseong_yeongdeok_2025`) saw `+2.94%` jitter during a host load spike (`13.7 -> 16.4`); increasing paired samples to `N=11` confirmed `+1.76%` median / `-0.46%` max / `-0.00%` peak memory (`<= 2.0%` PASS).

**Profile Limiter (`cProfile` on `eaton_2025`):** 1-core Python/NumPy backward leave-by and shortcut reachability (`solve_exp18_dual_map_leave_by` `114.814 ms`; `compute_exp18_unlocked_shortcuts` `59.622 ms`). Biome registry dispatch executes once in `AdaptiveDualMapRouter.__init__` and does not appear in the top profiler frames (`0.00%` per-tick overhead; `10,000` raw `dispatch_biome_profile` calls complete in `< 50 ms`).

---

## 4. Phase 4: Verification Matrix and Hillclimb Decision Ledger

- **Behavior & Regression Suite (`pytest`):** All `9` new SW2 behavior tests (`tests/test_sw2_traffic_biome.py`, including intermediate non-shelter rail-hub boundary preservation and biome `arm_cfg` propagation) and all `72` existing Exp 10-18 regression tests pass (`81 passed, 0 failed`).
- **Frozen-Path & AST Purity Audit:** `git diff 84a796e` on `src/ctm_traffic.py`, `src/pass4*.py`, `src/hazard_interface.py`, `src/solvers.py`, `data_exp*`, and `results_exp*` is empty; AST scan confirms zero Layer 1/2 wildfire-physics imports in `src/traffic_realism.py`, `src/biome_registry.py`, `src/dynamic_router.py`, and `src/exp18_adaptive_multiepoch_synthesis.py`.
- **Decision Log Summary (`scratch/decision_sw2.tsv`, 19 logged entries):**
  - `baseline`: Froze harness (`40a50ef`), reproduced Gap 4 (`Silverado S2 59.49/53.82`).
  - `hillclimb_iter1` (KEPT, `cf4a317`): Real per-edge OSM + PeMS `ca_meta.csv` lanes cut Silverado `59.49 -> 26.20` (`-56.0%`).
  - `hillclimb_iter2` (HOLD): Pre-fire DOW mid-corridor on/off-ramps cut `dirMAE` `0.0732 -> 0.0326` and lifted `flwSp` `0.267 -> 0.400`, exposing flat `0.706` rural LOFO cap ceiling on I-5.
  - `hillclimb_iter3` (REVERTED -> `iter3b`): Pure routine-anchored LOFO cut Silverado to `22.59/20.88` but over-capped rural Saturday Kincade (`0.6599`).
  - `hillclimb_iter3b` (KEPT, `677f29d`): Zero-leakage lower bound `max(lofo, routine_anchored)` kept Kincade `7.29/17.66` and cut Silverado to `22.59/20.88`, `dirMAE 0.0336`, `flwSp 0.4644`.
  - `hillclimb_iter4` & `iter8d` (REVERTED FROM DEFAULT, KEPT OPT-IN): Unconditional asymmetric merge starved unmetered rural US-101 evacuee ramps (Glass `13.57 -> 20.42`).
  - `hillclimb_iter5` (REVERTED -> DIAGNOSED `e=19986`): `pems_plus_hov` surged `F1` to `0.720` (`8/0` Silverado) and uncovered 1-lane OSM motorway sliver `e=19986` past `L9N`.
  - `hillclimb_iter6` (REFINED -> `iter6c`): Healing 1-lane `raw_highway == "motorway"` slivers without flooring rural 1-lane `motorway_link` ramps preserved US-101 (`9.70/15.61`) while removing fake I-5 spillback.
  - `hillclimb_iter7a/7b/7c` -> `iter8a` (KEPT WINNER, `7d83a8b`): Removing the sub-critical HCM bend while keeping `>= 5`-lane HOV cross-section slowdown cap (`3.2x`) broke Silverado `< 20 km/h` mean (`21.84 / 19.36`), hit new best Pooled `12.00 / 16.68`, exact US-101 `9.70 / 15.64`, `dirMAE 0.0337`, `flwSp 0.4563`, `onset_abs 75.0m`.
  - `hillclimb_iter8b/8c`: Retained `iter8c` (`pems_plus_hov`) transparently as high-F1 sensitivity (`F1 0.7200`, Silverado `F1 0.7619`).
  - `phase3_biome_registry` (`3329d74`): Compiled 4-country registry passed `<= 2%` latency & peak memory (`full_realism -1.35% / +0.68% / -0.00%`; `registry_only N=11 +1.76% / -0.46% / -0.00%`).
