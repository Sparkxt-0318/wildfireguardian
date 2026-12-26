# Sub-Swarm 2 Report: Firefighter/DOT-Grade Traffic Realism and Zero-Overhead Country/Biome Dispatch Registry

**Branch:** `campaign27/sw2-traffic-biome-registry` (branched from `84a796e`)
**Scope:** Close Experiment 15 Structural Gap 4 on 5-7 lane urban freeways (Silverado 2020 I-5) with zero unsourced fire-specific constants, implement opt-in firefighter/DOT-grade traffic realism (`src/traffic_realism.py`), and add a zero-overhead Country/Biome Dispatch Registry (`src/biome_registry.py`) across `US`, `KR`, `CA`, and `AU` with strict cross-country isolation.
**Framing:** All evacuation, traffic, and timing metrics below are model outputs on reconstructed fire timing in simulated scenarios.

---

## 1. Frozen Benchmark Harness and Real-Data Provenance (Gate G0)

Every accuracy, safety, latency, and peak-memory number in this report comes from `scripts/bench_sw2_traffic_and_registry.py` (frozen before implementation at `40a50ef`, extended in Fix Round 1 with differentiated `CA`/`AU` biome compilation cases and non-finite conservation failure guards):

```bash
OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 MKL_NUM_THREADS=1 \
  python3 scripts/bench_sw2_traffic_and_registry.py \
  --suite all --variant full_realism --include-s3-s4 --n-repeats 7 \
  --out results_sw2_traffic_biome/sw2_benchmark_summary.json
```

All empirical inputs are verified real datasets with SHA-256 checksums and clean repo-relative or explicit external read-only paths in `data_sw2_traffic_biome/data_manifest.json` (27 inputs, `zero_eval_day_leakage_verified = true`, zero local scratch paths):
- **64 real Caltrans PeMS 5-minute stations** across `kincade_2019` (23 US-101 stations), `glass_2020` (23 US-101 stations), and `silverado_2020` (18 I-5 stations), paired with official pre-fire lane metadata (`data_exp14/raw/pems_meta/ca_meta.csv`) and real OpenStreetMap directional `lanes` tags (`data_exp14/*/graph.json`).
- **Strictly pre-fire day-of-week-matched routine station flow profiles** (`data_sw2_traffic_biome/*_prefire_station_routines.json`) extracted from Zenodo `7410114` workbooks with nearest-minute Excel serial rounding (`0 / 29,808` rows dropped, `0 / 9,216` corrupted 5-minute bins), using only calendar days strictly earlier than `eval_date_local` and disjoint from `all_evac_days`.
- **Verified read-only Korean KEC Dataset 148 VDS tables** (`external_readonly:wildfireguardian-forecast/research/kcf-validate/out/`) for `uiseong_yeongdeok_2025`.
- **7 unified Exp 18 wildfire scenarios** (`camp_fire_2018`, `palisades_2025`, `eaton_2025`, `lahaina_2023`, `uiseong_yeongdeok_2025`, `uljin_samcheok_2022`, `gangneung_2023`) plus 2 real biome-differentiated compilation cases (`CA_BOREAL_HIGHWAY` on `camp_fire_2018` and `AU_EUCALYPTUS_BLACKOUT` on `eaton_2025`) for 1-core alternating latency and `tracemalloc` peak-memory audits.

Gated external feeds not publicly available without credentials (Caltrans PeMS D7 2025 for `palisades_2025`/`eaton_2025`, raw KEC 15-minute VDS via `EX_API_KEY`, and Canadian/Australian highway ATR archives) are logged in `NEEDS.md` Section 10.

---

## 2. Phase 2: Closing Experiment 15 Structural Gap 4 and DOT Traffic Realism

### 2.1 Root Causes Diagnosed on 64 Real PeMS Stations

Experiment 15 Structural Gap 4 pushed Silverado 2020 I-5 `S2` speed RMSE to `59.49 km/h` median (`53.82 km/h` mean) because of four structural simplifications:
1. **Fixed 3-lane motorway proxy.** Frozen `ROAD_CLASS_LANES["motorway"] = 3.0` capped 5-7 lane urban I-5 at `4,194 vph` against `7,973-9,984 vph` pre-fire Monday routine traffic.
2. **Rural LOFO capacity ceiling applied to urban freeways.** Flat LOFO `cap_scale = 0.706` (`1,398 vph/ln`, trained on Saturday rural Sonoma US-101) sat below urban I-5's own pre-fire Monday routine throughput (`1,813 vph/ln`). Using the parameter-free, zero-leakage physical lower bound `max(cap_scale_lofo, cap_scale_routine_anchored_lofo)` preserves rural Saturday US-101 (`0.8038` Kincade, `0.7604` Glass) while lifting urban Monday I-5 to its observed pre-fire envelope (`0.8786`, `1,740 vph/ln`).
3. **Boundary-only background injection.** Injecting routine traffic only at upstream corridor ends omitted large real pre-fire mid-corridor interchange fluxes (for example Silverado NB `+2,274 vph` at SR-73 and `+1,752 vph` at I-405, SB `-1,851 vph` off-ramps, and Kincade SB `+1,847 vph` through Santa Rosa).
4. **OSM 1-lane motorway sliver artifacts.** Real OSM `raw_highway == "motorway"` graphs contain 1-lane HOV-bypass and gore slivers (such as edge `19986` on 6-lane Santa Ana Freeway I-5 two edges past `L9N`) that create artificial bottlenecks unless healed to the named freeway's median mainline lane count.

Default `full_realism` disables the unsourced multi-lane HOV slowdown cap (`enable_multilane_hov_cap=False`, `fundamental_diagram=None`), relying solely on real OSM/PeMS lanes, pre-fire mid-corridor ramps, motorway sliver healing, and `max(lofo, routine_anchored)`.

### 2.2 Out-of-Sample 64-Station Caltrans PeMS Hindcast (Before vs. After)

All metrics are strict out-of-sample model outputs on reconstructed timing across 64 stations (`9,216` 5-minute bins, `34,560` CTM steps, `2,890,425.0` simulated vehicles across `S1-S4`), with zero dropped Excel routine rows and zero unsourced fire-specific constants:

| Metric (64-Station Pooled `S2` unless noted) | Baseline (`40a50ef` / `84a796e`) | SW2 `full_realism` (Clean Winner) | Delta vs. Baseline |
|---|---:|---:|---:|
| **Silverado I-5 (18 stn) `S2` RMSE med / mean (km/h)** | `59.49` / `53.82` | **`22.59` / `20.77`** | **`-62.0%` / `-61.4%`** |
| **Silverado I-5 (18 stn) `S1` RMSE med / mean (km/h)** | `63.86` / `57.49` | **`42.00` / `40.38`** | **`-34.2%` / `-29.8%`** |
| **Pooled 64-stn `S2` RMSE med / mean (km/h)** | `14.97` / `26.38` | **`12.00` / `17.46`** | **`-19.8%` / `-33.8%`** |
| **Pooled 64-stn `S2` RMSE IQR (km/h)** | `[6.30, 45.68]` | **`[6.03, 28.71]`** | **`-37.2%` P75** |
| **US-101 (46 stn) `S2` RMSE med / mean (km/h)** | `9.70` / `15.64` | **`9.70` / `16.17`** | **`0.00` / `+0.53`** |
| **3-Fire Direction Share MAE (`dirMAE`)** | `0.0693` | **`0.0341`** | **`-50.8%`** |
| **Normalized Flow Spearman (64/64 stations)** | `+0.2995` | **`+0.4783`** | **`+59.7%`** |
| **Speed Spearman (64 stations)** | `+0.0487` | **`+0.1696`** | **`+248.3%`** |
| **Peak Min-Speed MAE (km/h)** | `30.45` | **`26.74`** | **`-12.2%`** |
| **Onset Abs Error (fixed FF, min)** | `105.0` | `130.0` (`-27.5` signed) | `+25.0` (`14/31` det) |
| **Congested-Station Precision / F1 (TP/FP/FN)** | `0.800` / `0.7143` (`20/5/11`) | **`0.933` / `0.6087` (`14/1/17`)** | **`+13.3pp` prec** |
| **G1 Max Mass Conservation Rel Error (evac / bg)** | `3.55e-14` / `2.24e-14` | **`4.18e-14` / `3.58e-14`** | **PASS (`<= 1e-12`)** |
| **G1 FIFO / Monotonicity / `S4 > S3` Regressions** | `0` / `0` / `0` | **`0` / `0` / `0`** | **PASS** |

**Per-Fire `S2` Breakdown (`baseline` vs. `full_realism`):**
- `kincade_2019` (US-101, 23 stns): RMSE `7.29 / 18.69` to **`7.29 / 17.61 km/h`**, `dirMAE` `0.0414`, `flwSp` `0.2735` to `0.3714`, `F1` `0.6250` to `0.7059` (`6 TP / 0 FP`), `S4 <= S3` PASS (`48.26 <= 48.26`, `S4` arrival rate `0.6696` vs. `S3` `0.5520`).
- `glass_2020` (US-101, 23 stns): RMSE `10.18 / 12.59` to `11.06 / 14.72 km/h`, `dirMAE` `0.0354`, `flwSp` `0.7757` to **`0.8839`**, `F1` `0.4000` to **`0.6667`** (`4 TP / 1 FP`), `S4 <= S3` PASS (`1439.86 <= 1439.86`).
- `silverado_2020` (I-5, 18 stns): RMSE `59.49 / 53.82` to **`22.59 / 20.77 km/h`** (`-62.0%` / `-61.4%`), `dirMAE` **`0.0255`**, `flwSp` `0.1977` to `0.3206`, `F1` `0.4706` (`4 TP / 0 FP`, `100.0%` precision vs. `4` baseline false positives caused by artificial 3-lane collapse), `S4 <= S3` PASS (`20.61 <= 20.61`).

**Uiseong-Andong 2025 KEC Dataset 148 VDS Check:**
- `errors = 0`, `G1 = True`, `RD1-RD8` early count `6/8` (median lead `-45.0 min`), `S2` Jungang Route 55 share `0.7002` vs. observed KEC March 25 share `0.8076` (exact parity and zero US PeMS rule contamination).

### 2.3 Opt-In Multi-Modal, Merge Spillback, and Contraflow Setup-Delay Physics

All extensions live in AST-pure Layer 3 `src/traffic_realism.py` with opt-in `traffic_realism=None` hooks in `src/dynamic_router.py` (bit-exact default parity preserved):
- **Daganzo Asymmetric Merge and Spillback (`AsymmetricMergeConfig`).** Priority-weighted proportional allocation across incoming cells at saturated merges with finite-positive boundary validation, verified to prioritize mainline outflow while conserving denied ramp demand in upstream spillback queues (`<= 1e-12` mass error). Kept strictly opt-in after `iter4`/`iter8d` showed that forcing mainline priority over unmetered rural US-101 evacuee feeder ramps degraded Glass RMSE (`13.57` to `20.42 km/h`).
- **Two-Phase DOT/Police Contraflow Setup Delay (`ContraflowTransitionSpec`).** Clearing interval (`clearing_delay_s`, keeping existing outbound lanes at full `1.00x` by default via `clearing_staging_drag=1.0`, with safety-margin gating if a caller opts into `< 1.0` drag), linear mobilization ramp (`ramp_duration_s`), steady gain (`1 + capacity_gain_frac`), linear release (`release_ramp_s`), and clean state reset on re-activation after release.
- **Multi-Modal Traffic Classes (`TrafficClass`, `MultiModalFleetSpec`).**
  - `CIV_CAR`: standard civilian passenger vehicles.
  - `TRANSIT_BUS`: `2.5` PCE, `40.0` pax/bus, first-claim hub loading, exact conserved bus species (`bus_mass_conservation_rel_err <= 1e-12`), routed separately from civilian emergency diversions so non-shelter rail hubs never create fake civilian sinks.
  - `RAIL_SHUTTLE_HUB`: headway-gated intermodal platform transfer (`2400-3600` pax/h), supporting both feeder buses and direct shelter park-and-ride transfers when `transit_bus=None` (raising `ValueError` for unreachable non-shelter hubs without feeder buses), with exact passenger conservation (`<= 1e-12`).
  - `EMERGENCY_FIRE_APPARATUS`: decoupled shoulder/counter-flow FIFO `TimeDependentTravelTimes` (slowing to blocked crawl only under `hard_fire_overlap` or `p_passable_eng < 0.50`) plus per-cell deduplicated lane-width-dependent opposing-lane capacity drag (`25%` on `<= 2`-lane narrow roads, `12%` on `2-3.5`-lane arterials, `3%` on `> 3.5`-lane divided freeways, floored at `0.50`).

---

## 3. Phase 3: Zero-Overhead Country/Biome Dispatch Registry (`src/biome_registry.py`)

Applying `principle-model-the-domain`, scattered country conditionals are replaced by an import-time compiled immutable `MappingProxyType[BiomeId, BiomeProfile]` using `@dataclass(frozen=True, slots=True)`:

| `BiomeId` | Country | Staging and Sensor Source | Isolated Domain Rules | Portal `safety buffer` |
|---|---|---|---|---:|
| `US_WUI_CANYON` | `US` | Sheriff/Genasys zones, Caltrans PeMS 5-min | Carr 2018 `1.1902` shadow evac, multi-lane freeway, single-spine canyon gate | `0 s` |
| `KR_MOUNTAIN_PINE` | `KR` | Municipal village dispatch, KEC Dataset 148 VDS | Steep `> 20 deg` Jirisan/Taebaek `Pinus densiflora` ridges, elderly non-driving village fleets, `900 s` tunnel/bridge contraflow clearing | `0 s` |
| `CA_BOREAL_HIGHWAY` | `CA` | Provincial RCMP highway, Provincial ATR | `1.35x` boreal tourist surge, long inter-town `9000 s` mobilization, sparse tower redundancy (`3600 s` blackout), canyon alley gate disabled (`collector_min_cap_vps=0.30`) | `300 s` |
| `AU_EUCALYPTUS_BLACKOUT` | `AU` | CFA/RFS Watch-and-Act, State Traffic ATR | `90 deg` cool-change wind reversal guard, `2000 m` ember corridor buffer, `5400 s` power/telecom blackout persistence | `600 s` |

**Non-Contamination Guarantees.** `BiomeProfile.__post_init__`, `dispatch_biome_profile`, `resolve_biome_for_fire`, `assert_no_cross_country_contamination`, and `AdaptiveDualMapRouter.__init__` all call one shared validator enforcing country-to-biome ownership, protocol and sensor namespaces, boolean domain flags, canonical fire ownership, and absence of US Carr `1.1902` on non-US profiles (`BiomeContaminationError` on any mismatch). `BIOME_REGISTRY` and frozen slotted profiles reject runtime mutation.

### 3.1 Contention-Free 1-Core Alternating Latency and Peak-Memory Audit (7 Native Fires + CA/AU Differentiated Paths)

Per `/pstack:benchmark-checklist`, baseline (`C4_AMR_Graph`, `biome_profile=None`) and treatment run in alternating `A/B/A/B` order under `OMP_NUM_THREADS=1` with fresh 1-to-1 routers, `tracemalloc` measured in a separate alternating pass, and `cProfile` run outside wall-clock timing to identify the CPU limiter. In addition to the 7 native US+KR fires, the benchmark evaluates real differentiated `CA_BOREAL_HIGHWAY` (`camp_fire_2018` compiled with `use_dual_canyon_gate=False`, `jam_mult_threshold=3.0`, `collector_min_cap_vps=0.30` reducing collector shortcuts `704` to `109`, and `conservative_portal_margin_s=300`) and `AU_EUCALYPTUS_BLACKOUT` (`eaton_2025` compiled with `conservative_portal_margin_s=600`):

| Benchmark Suite and Variant | Repeats (`N`) | Host Load (`1m/5m/15m`) | Baseline to Treatment Median (ms) | Median Delta | Baseline to Treatment Max (ms) | Max Delta | Peak Mem Med (KB) | Peak Mem Delta (med / sum) | Unsafe `leave-by` | `<= 2%` Gate |
|---|---:|---|---|---:|---|---:|---|---:|---|---:|
| Baseline Null (`40a50ef`, 7 fires) | 7 | `4.1 / 4.2 / 4.3` | `22.482 -> 22.289` | `-0.86%` | `79.599 -> 79.841` | `+0.30%` | `1691.2 -> 1691.2` | `0.00% / 0.00%` | `0` | **PASS** |
| `full_realism` 7 Native Fires | 7 | `8.79 / 9.00 / 9.73` | `28.194 -> 27.650` | **`-1.93%`** | `98.804 -> 99.457` | **`+0.66%`** | `1691.2 -> 1691.2` | **`-0.00% / -0.00%`** | `0` | **PASS** |
| `full_realism` Diff Biomes (`CA`/`AU`) | 7 | `8.79 / 9.00 / 9.73` | `65.961 -> 64.487` | **`-2.23%`** | `93.178 -> 91.012` | **`-2.32%`** | `3098.7 -> 3128.7` | **`+0.97% / +0.97%`** | `0` | **PASS** |
| `registry_only` 7 Native Fires | 9 | `9.77 / 9.25 / 9.72` | `27.482 -> 27.280` | **`-0.73%`** | `98.397 -> 98.697` | **`+0.30%`** | `1691.2 -> 1691.2` | **`-0.00% / -0.00%`** | `0` | **PASS** |
| `registry_only` Diff Biomes (`CA`/`AU`) | 9 | `9.77 / 9.25 / 9.72` | `68.254 -> 68.785` | **`+0.78%`** | `100.334 -> 101.791` | **`+1.45%`** | `3098.3 -> 3128.3` | **`+0.97% / +0.97%`** | `0` | **PASS** |

**Differentiated Biome Verification Details (`full_realism`, `N=7`):**
- `camp_fire_2018__CA_BOREAL_HIGHWAY`: `bundle_matches_router=True`, `arm_cfg_changed=True`, collector shortcuts `704 -> 109`, `conservative_portal_margin_s=300`, latency `38.744 -> 37.962 ms` (`-2.02%`, ranges `[37.07, 40.14]` vs. `[36.06, 39.37]`), peak memory `3064.3 -> 3085.2 KB` (`+0.68%`), `0` unsafe `leave-by` overestimates.
- `eaton_2025__AU_EUCALYPTUS_BLACKOUT`: `bundle_matches_router=True`, `conservative_portal_margin_s=600`, latency `93.178 -> 91.012 ms` (`-2.32%`, ranges `[90.20, 96.66]` vs. `[89.50, 92.76]`), peak memory `3133.1 -> 3172.2 KB` (`+1.25%`), `0` unsafe `leave-by` overestimates.

**Profile Limiter (`cProfile` on `eaton_2025`):** 1-core Python/NumPy backward `leave-by` and shortcut reachability (`solve_exp18_dual_map_leave_by` `103.082 ms`, `compute_exp18_unlocked_shortcuts` `50.800 ms`). Biome registry dispatch executes once in `AdaptiveDualMapRouter.__init__` and does not appear in the top profiler frames (`10,000` raw `dispatch_biome_profile` calls complete in `< 50 ms`).

---

## 4. Phase 4: Verification Matrix and Fix Round 1 Audit

- **Behavior and Regression Suite (`pytest tests/`):** All `20` SW2 behavior and regression tests (`tests/test_sw2_traffic_biome.py`, covering all 11 findings from `/pstack:interrogate`) and all existing repository tests pass (`279 passed, 0 failed`).
- **Frozen-Path and AST Purity Audit:** `git diff 84a796e` on `src/ctm_traffic.py`, `src/pass4*.py`, `src/hazard_interface.py`, `src/solvers.py`, `data_exp*`, and `results_exp*` is empty. AST scan confirms zero Layer 1/2 wildfire-physics imports in `src/traffic_realism.py`, `src/biome_registry.py`, `src/dynamic_router.py`, and `src/exp18_adaptive_multiepoch_synthesis.py`.
- **Fix Round 1 Root-Cause Summary (All 11 Interrogate Findings Resolved):**
  1. Rounded `_excel_serial_to_dt` to nearest minute, regenerated all 3 pre-fire station routine JSONs (`0 / 9,216` corrupted bins, `0.0 vph` max error), and updated SHA-256 hashes in `data_manifest.json`.
  2. Set default `ContraflowTransitionSpec.clearing_staging_drag=1.0` across `src/traffic_realism.py` and all 4 compiled biome profiles, plus a fire-arrival safety-margin gate on opt-in `< 1.0` drag (`S4 <= S3` holds cleanly).
  3. Restricted `is_sink=True` strictly to `end_node in shelters` and separated bus-to-rail feeder turns from civilian routing (`0.0` fake civilian shelter arrivals on non-shelter dead-end rail hubs).
  4. Deduplicated `EmergencyApparatusSpec` opposing-lane drag per `(cell_id, t_step)` using worst-case `min(drag_fac)` (`120` drag steps and `1620.0 vph` across 4 contracted edges instead of `480` compounded steps).
  5. Reset `cf_act_t[cid_c]` on contraflow re-activation after release so clearing delay and mobilization ramp always re-run.
  6. Wired `TrafficRealismConfig.ramp_profile` directly into `build_shared_dynamic_ctm_network` and `run_strategy_simulation`, enabled direct shelter park-and-ride rail transfers when `transit_bus=None`, and removed unused dead fields (`hub_loading_priority_mult`, `pax_per_feeder_bus`, `EmergencyApparatusSpec.pce`, `DEFAULT_TRAFFIC_CLASS_PARAMS`).
  7. Enforced `FundamentalDiagramConfig` speed monotonicity (`crit_slowdown_mult <= multilane_hov_max_mult` and consistent sub/super-critical cap), added `math.isfinite` and positivity boundary checks across all spec dataclasses, and made non-finite mass conservation errors fail immediately (`math.inf`).
  8. Disabled unsourced `enable_multilane_hov_cap` in default `full_realism` and marked optional HOV cap parameters `UNSOURCED`.
  9. Consolidated full country-isolation validation in `_validate_profile_country_isolation`, called by `BiomeProfile.__post_init__`, `assert_no_cross_country_contamination`, and `AdaptiveDualMapRouter.__init__` (closing all forged-profile and duck-typed bypasses).
  10. Returned compiled `router.bundle` from `get_sw2_latency_treatment` and added real `CA_BOREAL_HIGHWAY` and `AU_EUCALYPTUS_BLACKOUT` differentiated latency and peak-memory benchmarks (both `<= 2.0%` PASS).
  11. Stripped all local agent/scratch paths from `data_manifest.json` and fixed remaining wording slips (`blockage-run`, `drag time intervals`, zero em dashes).
