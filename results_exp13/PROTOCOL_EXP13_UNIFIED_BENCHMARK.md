# Frozen Pre-Registered Protocol: Experiment 13 Unified 7-Fire, 3-Biome Hardened Routing & Rescue Benchmark

- **Protocol Version:** `exp13.protocol.v1`
- **Base Commit:** `073a292` (merged Exp 10 + Exp 11 universal mathematical hardening + Exp 12 Corridor-Lift & EAEV audits)
- **Branch:** `exp13-unified-7fire-benchmark`
- **Pre-Registration Rule:** This protocol locks the full 7-fire dataset matrix, Step 0 public data upgrades, Layer 3 routing hyperparameters, fleet configurations, stress sweeps, and hard pass/fail verification gates (`G1` through `G4`) prior to executing any Experiment 13 benchmark run. Zero per-fire Layer 3 hyperparameter tuning is permitted.
- **Model-Output Scope Note:** All traffic, routing, passability, queue, entrapment-exposure, leave-by, and assisted-rescue metrics reported under this protocol are strictly model outputs on reconstructed fire timing in simulated scenarios. They are not claims about real-world outcomes for real people.

---

## 1. Scientific Motivation & Hypothesis

Experiments 10, 11, and 12 developed and audited individual components of WildfireGuardian's decoupled 3-layer evacuation architecture on subsets of test conditions:
1. **Exp 10** introduced the 3-layer decoupled hazard-routing interface (`src/hazard_interface.py`, `src/dynamic_router.py`) and tested unbuffered routing (`lag_safety_buffer_s = 0.0`) with a greedy van dispatcher across 6 California and Korean wildfires (`12` fire-adapter pairs, `3` of which lacked geostationary `M03` satellite feeds and `2` of which lacked `30 m` DEMs).
2. **Exp 11** proved and implemented universal Stage A/B Bellman safe-escape potentials ($U^*(v), B^*(v)$), mid-transit CTM vehicle cut protection, causal graph-edge burnout cooldown (`lag_safety_buffer_s`, `gate_hold_horizon_s`), and the exact HiGHS space-time MILP rescue dispatcher (`solve_milp_deadline_rescue`).
3. **Exp 12** introduced operator-level edge-deadline buffering, Hub-and-Layer Corridor Lift (`G_lift` with `B = 10` risk buckets and $O(1)$ Pareto dominance pruning), common-cause corridor cut stranding detection, and mixed-compliance CTM simulation (`p in [0, 1]`).

**Experiment 13** executes the first single, frozen, end-to-end evaluation of the **unified hardened protocol** across **all 7 historical wildfires spanning 3 distinct fire biomes** and **all 3 sensor tiers** (including public Step 0 geostationary `M03`, `30 m` Copernicus GLO-30 DEM, and US Census ACS upgrades), with zero per-fire Layer 3 retuning.

---

## 2. Step 0 Public Data Upgrades (Strictly Causal, Keyless Official Archives)

Before running the benchmark matrix, `scripts/fetch_exp13_upgrades.py` upgrades the 4 fires that previously had incomplete public sensor or demographic parity, writing strictly to `data_exp13/` (never modifying `data_cache/`, `data_exp9/`, `results/`, or `results_exp10/`):

1. **Fire #4 (`lahaina_2023`, West Maui, HI - 3rd Biome Integration):**
   - Reuses frozen `data_cache/lahaina/` (`lahaina_graph.json`, `lahaina_arrival.npz`, `lahaina_meta.json`, `42` neighborhood origins, `15` North & South/Central Maui safe shelters, `3` MFD/MPD staging hubs, `15:00 HST` afternoon flare-up snapshot, `H = 8 h`) and cached `results_sat_ablation/sat_cache/lahaina_2023/` (`l1_goes18_radc_5min.npz`, `base_goes18_fdcc.npz`, `base_copdem30.npz`, `l2_era5_hourly.npz`, `l2_modis_ndii.npz`).
   - **Step 0 Upgrade:** Fetches official 2020 TIGERweb Maui County (`STATE='15', COUNTY='009'`) Census tract polygons and pre-fire US Census ACS 5-year (`2018-2022` via `api.census.gov`, with `api.censusreporter.org` fallback) tract tables (`B01001` total & `65+`, `B18101` disability, `B25044` zero-vehicle households) mapped onto the `42` West Maui origins with exact tract-sum conservation (`< 1e-12`).
2. **Fire #2 (`palisades_2025`, Pacific Palisades / Malibu, CA):**
   - **Step 0 Upgrade:** Fetches causal 5-minute GOES-18 ABI `C07` (`3.9 um`) + `C14` (`11.2 um`) brightness-temperature patches (`l1_goes18_radc_5min.npz`) over `[-118.62, 34.00, -118.42, 34.14]` (`2025-01-07T17:00Z` to `2025-01-08T07:30Z`) via Microsoft Planetary Computer (`goes-cmi`), plus `l2_era5_hourly.npz` and pre-fire `l2_modis_ndii.npz` (`MOD09A1`), upgrading Palisades from polar `VIIRS`-only to full `M03 [L1*+L2*]`.
3. **Fires #6 & #7 (`uljin_samcheok_2022` & `gangneung_2023`, East Coast, KR):**
   - **Step 0 Upgrade (Terrain):** Fetches `30 m` Copernicus DEM GLO-30 (`cop-dem-glo-30` via MPC TiTiler) for both Uljin-Samcheok (`[129.00, 36.92, 129.46, 37.65]`) and Gangneung (`[128.82, 37.73, 128.95, 37.85]`), eliminating the `dem=None` flat-terrain fallback in `PASS4G4SpottingAdapter`.
   - **Step 0 Upgrade (Geostationary `M03`):** Fetches Korea's official GK-2A AMI L1B LA `2-minute` (`sw038` + `ir105`) regional scans from `noaa-gk2a-pds.s3.amazonaws.com` (with automatic `noaa-himawari8`/`9` AHI `10-min` fallback if any historical prefix is absent on S3), plus `l2_era5_hourly.npz` and pre-fire `l2_modis_ndii.npz`. In particular, this directly tests whether `2-min` geostationary `L1*` closes Gangneung's `4.5 h` polar `VIIRS` overpass gap (`08:30 KST` ignition vs. `13:04 KST` first `VIIRS` pass).

---

## 3. Complete 7-Fire x 3-Biome Benchmark Matrix

| # | `fire_id` | Region & Biome | Graph Size (`N / E`) | Origins / Shelters | Scenario `(t_mob_s, occ)` | Canopy `vh_default_m` | Sensor Tiers Evaluated |
|---|---|---|---|---|---|---|---|
| 1 | `camp_fire_2018` | CA Montane Timber / Chaparral | `14,440 / 32,722` | `147 / 13` | `(3600 s, 1.8)` | `15.0 m` | Oracle, Polar VIIRS, GOES-16 `M03` |
| 2 | `palisades_2025` | CA Coastal Chaparral / Santa Ana WUI | `15,052 / 34,433` | `634 / 8` | `(5400 s, 2.6)` | `4.0 m` | Oracle, Polar VIIRS, GOES-18 `M03` |
| 3 | `eaton_2025` | CA Foothill Chaparral / Santa Ana WUI | `15,378 / 35,395` | `1,177 / 8` | `(5400 s, 2.6)` | `4.0 m` | Oracle, Polar VIIRS, GOES-18 `M03` |
| 4 | `lahaina_2023` | HI Tropical C4 Grass / Downslope Wind | `data_cache/lahaina` | `42 / 15` | `(3600 s, 2.2)` | `2.0 m` | Oracle, Polar/Anchor Baseline, GOES-18 `M03` |
| 5 | `uiseong_yeongdeok_2025` | KR Temperate Mountain *Pinus densiflora* | `23,158 / 43,826` | `84 / 94` | `(5400 s, 2.6)` | `15.0 m` | Oracle, Base Discs, GK-2A 2-min `M03` |
| 6 | `uljin_samcheok_2022` | KR Coastal Mountain *Pinus densiflora* | `2,454 / 3,655` | `64 / 5` | `(3600 s, 1.8)` | `15.0 m` | Oracle, Polar VIIRS, GK-2A/AHI `M03` |
| 7 | `gangneung_2023` | KR Coastal Pine / Urban WUI | `1,591 / 3,033` | `71 / 5` | `(5400 s, 2.2)` | `15.0 m` | Oracle, Polar VIIRS, GK-2A/AHI `M03` |

*(Note: If a keyless remote archive has zero clear-sky or valid geostationary L1B scans for a specific historical window, the runner records the exact HTTP/S3 probe provenance in `step0_manifest.json` and marks that fire's `pass4_geo_m03` status transparently without fabricating detections.)*

---

## 4. Locked Unified Layer 3 Protocol (Zero Per-Fire Retuning)

Every fire and sensor tier runs with the exact same Layer 3 hyperparameters:

1. **Core Dynamic Router (`src/dynamic_router.py`):**
   - `update_interval_s = 300`, `dt_s = 15`, `knot_step_s = 300`
   - `n_dispersion_batches = 6`, `alpha_disp = 2.5`, `gamma_disp = 2.0`, `beta_corr = 2.0`
   - `lambda_risk_s = 450.0`, `lambda_avoid_s = 180.0`, `lambda_eta_s = 300.0`, `eta_lookahead_s = 1800.0`
   - `min_dwell_s = 600`, `switch_threshold_frac = 0.15`
   - `block_threshold = 0.50`, `avoid_threshold = 0.70`, `gate_prob_threshold = 0.90`, `max_corridors = 12`, `evac_clearance_horizon_s = 7200`
   - **Locked Exp 11/13 Universal Safety Hardening:**
     - `lag_safety_buffer_s = 1800.0` (`30 min` causal safety buffer on predicted road blockages, Stage A clearance margins, Bellman Stage B safe-escape potentials $U^*, B^*$, and causal graph-edge burnout cooldown)
     - `gate_hold_horizon_s = 300.0` (`5 min` replanning time interval commitment guarantee)
2. **Routing Strategies & Corridor-Lift Audit (`src/corridor_lift_router.py`):**
   - Primary 4-strategy CTM comparison on identical `SharedDynamicCTMNetwork`: `S1` (static shortest path), `S2` (hazard-aware single path, no dispersion), `S3` (dispersed multi-corridor + hysteresis + last-exit protection), `S4` (`S3` + two-stage safety-gated emergency corridor reservation & contraflow/thermal VAN unlocks).
   - Paired Hub-and-Layer Corridor-Lift (`G_lift`, `CorridorLiftConfig(n_risk_buckets=10, lag_bound_s=1800, replan_interval_s=300)`) benchmark on every fire-tier pair: single-pass reverse routing tree latency, buffered multi-bucket backward leave-by frontier, and common-cause corridor cut stranding alerts (`detect_corridor_cut_stranding`).
   - Paired unbuffered comparator (`lag_safety_buffer_s = 0.0, gate_hold_horizon_s = 0.0`) on `S3` and `S4` to quantify the exact safety cost or gain of the locked `1800 s / 300 s` safety buffer across all 7 fires.
3. **Assisted-Rescue Fleet Dispatch (`src/dynamic_router.py` & `src/fleet_milp.py`):**
   - Primary dispatcher: **Exact HiGHS Space-Time MILP** (`solve_milp_deadline_rescue`, `baseline_incumbent` warm-start from `S3` to `S4`) coupled to `d_td_van` and `g_van`.
   - Primary fleet: `FleetConfig(F=4, C_van=8, tau_load=600, shelter_constrained=False, K=0)`.
   - Fleet-size sensitivity sweep on every fire-tier pair: `F in {2, 4, 8}` (`C_van=8, tau_load=600`) for `S3` and `S4`, plus head-to-head comparison against legacy greedy (`solve_deadline_aware_rescue`) at `F = 4`.
4. **Operational Realism & Lag-Robustness Sweeps (on Primary `pass4_geo_m03` + `historical_oracle`):**
   - **Partial Driver Compliance (`run_partial_compliance_simulation`):** `p in {0.25, 0.50, 0.75, 1.00}` fraction of `S4`-guided drivers mixed physically with `(1 - p)` unguided `S1` drivers on the same CTM cell mesh.
   - **Forecast Arrival-Lag Shift Audit:** Evaluate locked `S3` and `S4` (`lag_safety_buffer_s = 1800.0, gate_hold_horizon_s = 300.0`) when true physical road blockages occur `30 min` earlier than sensor forecast (`lag_shift_s in {-1800, 0, +1800}`), verifying `S4` entrapment never exceeds `S3`.

---

## 5. Hard Pass/Fail Verification Gates (`G1` through `G4`)

Every run is scored automatically without manual intervention:

- **Gate `G1` (Physical & Mathematical Invariants - Hard Requirement `100%`):**
  - CTM relative mass-conservation error `< 1.0e-12` on `100%` of strategy and partial-compliance runs.
  - `0` civilian or VAN FIFO travel-time violations (`fifo_violations_civ == 0`, `fifo_violations_van == 0`).
  - `0` vehicle-class passability monotonicity violations (`p_passable_civ <= p_passable_van <= p_passable_eng`).
  - `0` false last-exit lockouts when at least one physically open shelter path exists.
  - `0` VAN entrapments and `100%` independent second-pass edge-by-edge dynamic trip certification (`verify_td_trips_valid`) across all MILP rescue schedules (`F in {2, 4, 8}`).
  - Strict decoupling: `0` wildfire-physics imports (`pass4`, `spotting_kernel`, `korean_fuel_physics`, `sat_layers`) inside `src/dynamic_router.py` and `src/corridor_lift_router.py`, and `0` modifications to frozen assets vs. `2ae1507`.
- **Gate `G2` (Single-Core Real-Time Operational Latency - Hard Requirement `100%`):**
  - Measured under strict 1-core thread pinning (`OMP/OPENBLAS/MKL/VECLIB/NUMEXPR_NUM_THREADS=1`) on the **full unpruned road graph** of all 7 fires (up to Uiseong's `23,158` nodes and `43,826` edges):
    - `DynamicEvacuationRouter` (`S4` with locked `1800 s / 300 s` Stage A/B potentials) max single-tick update `<= 10.0 s`.
    - `G_lift` single-pass multi-source reverse Bucket-Layered routing (`B = 10`) max update `<= 1.0 s`.
    - Exact HiGHS TD MILP (`F = 4`) 1-core solve wall time documented per fire-tier pair (target `<= 10.0 s`).
- **Gate `G3` (Universal Two-Stage Gate & MILP Monotonicity - Hard Requirement `100%`):**
  - Civilian gating safety: `S4_entrapped_vehicles <= S3_entrapped_vehicles + 1e-6` across **100% of evaluated `(fire, sensor_tier, lag_shift)` tuples** under the locked hardened protocol.
  - Exact MILP rescue monotonicity: `MILP_S4_residents >= MILP_S3_residents` across **100% of evaluated `(fire, sensor_tier, F)` tuples**, and `MILP_residents >= Greedy_residents` at `F = 4`.
- **Gate `G4` (Routing & Geostationary Upgrade Effectiveness - Diagnostic & Scientific Audit):**
  - Report exact civilian queue, congestion multiplier, entrapment, hazard-exposure, and corridor-entropy deltas for `S3/S4` vs. `S1` and `S2` across all 7 fires and 3 biomes.
  - Quantify the exact sensor-tier delta (`pass4_geo_m03` vs. `pass4_viirs_polar` vs. `historical_oracle`), partial-compliance degradation curve (`p = 0.25 -> 1.00`), and unbuffered (`0 s`) vs. hardened (`1800 s`) safety-buffer trade-off honestly, including any regime where coarse `2 km` geostationary footprints trigger earlier conservative detours or `human review` flags.

---

## 6. Output Artifacts

1. `data_exp13/step0_manifest.json` (SHA-256 provenance of all Step 0 public data upgrades and staged inputs)
2. `results_exp13/<fire_id>/summary.json` (complete per-fire 3-tier x strategy x MILP x `G_lift` x compliance x lag-shift telemetry)
3. `results_exp13/g2_1core_latency_audit.json` (strictly 1-core pinned full-graph latency audit across all 7 fires)
4. `results_exp13/all_7fires_unified_summary.json` (unified cross-biome scorecard and `G1`–`G4` gate verification)
5. `results_exp13/EXP13_UNIFIED_7FIRE_REPORT.md` (comprehensive scientific report with full data provenance and honest limitations)
