# Experiment 9 Frozen Protocol: Real-Data Traffic & Multi-Fire Grounding Pipeline

- **Status:** Frozen prior to execution (Phase 0)
- **Branch / Base:** `exp9-real-data-traffic-grounding` branched cleanly from `exp6-pass4-and-certbind` (`0aecd34`) in an isolated git worktree
- **Date Frozen (KST):** 2026-12-18
- **Author:** Siyeong Park
- **Frozen Artifacts (Never Modified):** `src/pass4.py`, `src/pass4_memory.py`, `src/data_loader.py`, `src/ctm_traffic.py`, `src/pass4_v3.py`, `data_cache/`, `results/`, commit `e2fcc20` and all ancestors, remote branch `Main`, and all read-only sibling repositories (`wildfireguardian-forecast`, `wfg-road-lost-first`, `wfg-software-max`, `wildfire-route-evidence`).
- **Output & Data Isolation:** All newly fetched real-world datasets live strictly under `data_exp9/` (with large raw archives placed under `data_exp9/raw/` and excluded from git via `.gitignore`; compact processed files and SHA-256 provenance manifests are tracked). All experiment outputs live strictly under `results_exp9/`.

---

## 1. Objective

Replace synthetic/proxy demand and uncalibrated Cell Transmission Model (CTM) assumptions with real public demographic, weather, road-network, and historical evacuation travel-time or road-blockage evidence across six historical wildfire incidents spanning California and South Korea, checkpointing and committing each completed fire independently:

1. **Stage 1 (Start First):** Camp Fire 2018 — Paradise / Magalia / Concow, Butte County, CA (2018-11-08)
2. **Stage 2a:** Palisades Fire 2025 — Pacific Palisades / Malibu / Santa Monica, Los Angeles County, CA (2025-01-07)
3. **Stage 2b:** Eaton Fire 2025 — Altadena / Pasadena, Los Angeles County, CA (2025-01-07)
4. **Stage 3a:** Uiseong–Andong & Yeongdeok 2025 — North Gyeongsang, South Korea (2025-03-25 to 2025-03-26)
5. **Stage 3b:** Uljin–Samcheok 2022 — North Gyeongsang / Gangwon, South Korea (2022-03-04 to 2022-03-05)
6. **Stage 3c:** Gangneung 2023 — Gangwon, South Korea (2023-04-11)

---

## 2. Scientific Honesty & Terminology Rules

- **Model Outputs vs. Real Observations:** Every CTM travel time, queue metric, PASS-4 v3 passability evaluation, and fleet dispatch metric is a **model output on reconstructed fire timing in simulated scenarios**, never a claim about what happened to real people or what officials should have done.
- **Separation of Inputs and Counterfactuals:** Real observed inputs and documented historical benchmarks (Census counts, weather stations/reanalysis, OpenStreetMap geometry, satellite/perimeter detections, documented road-blockage records, NIST/AAR travel-time milestones) are strictly separated from simulated counterfactual interventions (e.g., contraflow activation or crew holds).
- **Zero Fabrication:** Never fabricate traffic counts, detector speeds, blockage timestamps, weather observations, or demographic totals. Where an endpoint requires credentials, a login wall, or is missing/real-time-only, log the exact URL, HTTP status, and required credential in `NEEDS.md` and proceed immediately without blocking.
- **Mandatory Non-Blocking Network Guard:** Every HTTP request enforces a strict timeout of `<= 30 s` and never stalls on login walls, CAPTCHAs, or missing API keys.
- **Primary-Source Verification:** Every numerical benchmark cited from external reports is checked against an opened local or fetched primary source; any unverified parameter or proxy assumption is labeled explicitly.
- **Standardized Terminology:** Roads are `"blocked"` (never `"closed"` or `"cut off"` in protocol/report prose; direct verbatim quotes or upstream CSV values are preserved only inside tagged source records). Time spans are `"time interval"`. Also use `"leave-by"`, `"safety buffer"`, `"human review"`, and `"burned area"`.

---

## 3. Standardized Per-Fire Pipeline & Schema

### 3.1 Real Demographics Overlay
- **United States (`src/real_demographics_us.py`):**
  - Supports `api.census.gov` when `CENSUS_API_KEY` is provided in environment or `keys.env`, and directly consumes official keyless US Census Bureau HTTPS bulk archives (`www2.census.gov/programs-surveys/acs/summary_file/`) plus official US Census Bureau TIGERweb REST services (`tigerweb.geo.census.gov`) for 2010 and 2020 Decennial `POP100`/`HU100` counts and tract polygons.
  - Pre-fire vintage selection to prevent post-fire displacement leakage:
    - **Camp Fire 2018:** 2010 Decennial + ACS 5-year 2014–2018 (Butte County, FIPS `06007`), plus 2020 Decennial recorded separately for post-fire comparison only (not used as pre-fire evacuation demand).
    - **Palisades 2025 & Eaton 2025:** 2020 Decennial + ACS 5-year 2019–2023 (Los Angeles County, FIPS `06037`).
  - Variables extracted per tract: total population (`B01001_001E` / `B01003_001E`), age 65+ population (sum of `B01001_020E..025E` and `B01001_044E..049E`), civilian noninstitutionalized population with a disability (sum of `B18101` "With a disability" age-sex cells), and zero-vehicle occupied housing units (`B25044_003E + B25044_010E`, plus total occupied housing units `B25044_001E`).
  - **Opt-In Spatial Overlay (Exact Mass Conservation):** Each origin cluster is assigned to its enclosing Census tract polygon (or nearest tract polygon within `<= 500 m` for boundary points; recorded explicitly). Within each tract containing `m_t >= 1` origins, tract population, 65+ count, disability count, and zero-vehicle households are distributed equally (`1 / m_t`) across the `m_t` origins so the sum across mapped origins equals the exact sum across occupied Census tracts (relative conservation error `< 1e-12`). Unmapped tracts outside the evacuation origin footprint are logged separately so total tract vs. assigned footprint population is fully transparent.
  - **Assisted-Pickup Demand Derivation (Real-Data Overlay):** For comparison against the frozen proxy (`pop_total = 180.0`, hash-assigned `8–16`), the real-data overlay computes `demand_residents = max(2, int(round(zero_veh_rate * r65 + 0.10 * max(0.0, disability_count - zero_veh_rate * r65))))` capped at `min(max(4, int(round(pop_total * 0.25))), 60)` — transparently parameterized from real tract zero-vehicle share, 65+ count, and disability count, with every assumption flagged as a model parameter (since no real individual-level evacuation registry is public). For exact `data_cache/` compatibility, `data_cache/paradise_meta.json` is never modified; the overlay returns a new `RealSnapshot` / demand dictionary in memory.
- **South Korea:**
  - **Uiseong–Andong & Yeongdeok 2025:** Reuse verified local HRSL population (`population.csv`) and MOIS 65+ elderly counts (`per_place_real.csv`).
  - **Uljin–Samcheok 2022 & Gangneung 2023:** Query public population sources if reachable without a key; otherwise use strictly labeled transparent eup/myeon/dong published census counts (only if fetched from an opened primary source) or explicitly mark demand as `PROXY_PENDING_KEY` and log the exact KOSIS/MOIS endpoint in `NEEDS.md`.

### 3.2 Hydrodynamic CTM Calibration Grid
- Frozen `src/ctm_traffic.py` (`build_ctm_network`, `run_ctm_simulation`, `CTM_DT_S = 15`, `TD_KNOT_STEP_S = 300`, `PERSONS_PER_EVAC_VEHICLE = 2.2`) is reused unmodified.
- Vehicle occupancy `occ` in `{1.8, 2.2, 2.6}` persons/vehicle is passed without mutating `src/ctm_traffic.py` by scaling `village_pop_eff[v] = pop[v] * (PERSONS_PER_EVAC_VEHICLE / occ)` so `village_pop_eff[v] / PERSONS_PER_EVAC_VEHICLE == pop[v] / occ` (matching `max(1.0, ...)` floor).
- Mobilization time `t_mob` in `{1800, 2700, 3600, 5400}` s (12 `(t_mob, occ)` combinations per fire), evaluated in parallel across CPU cores via `concurrent.futures.ProcessPoolExecutor`.
- **Proxy Baseline:** For each US fire, also run an uncalibrated proxy baseline (`pop_total = 180.0` per origin, `t_mob = 3600 s`, `occ = 2.2`). For Korean fires with real HRSL demand, run the uncalibrated default (`t_mob = 3600 s`, `occ = 2.2`) alongside the 12-point grid (and a flat-population proxy comparison where informative).
- **Mandatory CTM Invariants:** Every simulation must report `max_mass_conservation_rel_err < 1e-12` and verify strict FIFO monotonicity (`t + D_e(t)` non-decreasing across all knots and sampled seconds) on every profiled edge.
- **Corridor Travel-Time Computation:** Given a time-dependent FIFO profile `d_td` and a named corridor's ordered evacuation path (from upstream origin anchor to downstream safe exit anchor via shortest free-flow path on `g`), evaluate exact time-dependent traversal time `T_corr(t_dep)` across departure knots `t_dep` in `[0, H]`, both without fire-cutoff stoppage (pure congestion multiplier against free-flow) and tracking the earliest fire-blocked edge along the corridor. Report free-flow time, peak simulated traversal time, peak multiplier (`T_peak / T_free`), mean multiplier during the mobilization/peak time interval, and peak-time timestamp.
- **Calibration Scoring Against Documented Benchmarks:**
  - Where quantitative corridor evacuation travel times exist in primary sources (e.g., Camp Fire NIST TN 2252), compute signed error, `MAE` (min), `RMSE` (min), and `max_abs_err` (min) across all matched benchmark corridors; select the best `(t_mob, occ)` minimizing `RMSE` (tie-break: lower `MAE`, then closer to default `(3600, 2.2)`).
  - Where only gridlock onset / duration or blockage-onset milestones exist (no numeric origin-to-destination travel time in primary sources), score gridlock-onset / blockage-onset timing residuals explicitly and record `travel_time_mae_min = null` rather than inventing target travel times.

### 3.3 PASS-4 v3 Legacy vs. G4 Physical Radiant-Heat Comparison
- Because this branch is rooted at `exp6-pass4-and-certbind` (`0aecd34`), `src/pass4_v3.py` is kept untouched to avoid merge conflicts with `exp7-radiant-heat-g4` (`97c2d8e`).
- An opt-in standalone module `src/exp9_pass4_g4.py` wraps frozen `src/pass4_v3.py` primitives and delegates directly to `PASS4V3Config.g4_asymmetric_physical` if present, otherwise mirrors commit `97c2d8e` exactly:
  - **Legacy PASS-4 v3:** `PASS4V3Config()` defaults (`Q_CRIT_KW_M2`, vertical `max(20.0, 3.5 * L_f)` flame width, hard block `p_passable < 0.50`, `human_review` band `[0.35, 0.65]`).
  - **G4 Physical Radiant-Heat + Asymmetric Avoidance:** `Q_CRIT = {CIV: 2.5, VAN: 7.0, ENG: 12.5} kW/m^2`, tilted-wide solid-flame flux (`max(100.0, 5.0 * L_f)`, max tilt `45 deg`, `tilt_deg = min(45.0, 2.0 * eff_wind)` for downwind receivers), and asymmetric `[0.50, 0.70)` avoidance / `human review` band (`requires_human_review = True` without hard-blocking last exits).
- On every fire, evaluate both Legacy and G4 across all three vehicle classes (`CIV`, `VAN`, `ENG`) on documented road-blockage / passable benchmark observations (and/or sampled corridor segments across the active fire time interval) and report: `n_eval`, `blocked_count`, `blocked_rate`, `avoid_review_count` (unblocked with `0.50 <= p_passable < 0.70`), `human_review_count`, sensitivity / specificity (where labeled passable controls exist), and legacy-to-G4 flip counts.

### 3.4 Fleet Rescue Comparison (Simulated Scenarios)
- On each fire where `solve_fleet_schedule_td` is tractable (`<= 60 s` per configuration), compare uncalibrated proxy CTM vs. real-data calibrated CTM (and free-flow reference) using a fixed `FleetConfig` (`F = 4` vans, capacity `8` residents/van, `tau_load = 600 s`, shelter capacity relaxed or matched consistently across arms so demand-vs-congestion effects are clean — exact config stored in `summary.json`). Report `total_demand_residents`, `picked_up_residents`, `trips_completed`, `villages_served`, `ctm_peak_queue_vehicles`, `ctm_fire_stranded_vehicles`, and `wall_s`.

### 3.5 Standardized `summary.json` Schema
Every completed fire saves `results_exp9/<fire_id>/summary.json` containing the required top-level keys:
- `schema_version`: `"exp9.v1"`
- `fire_id`: string
- `display_name`: string
- `region`: `"CA"` or `"KR"`
- `event_date_local`: string
- `local_tz`: string
- `generated_utc`: ISO-8601 UTC string
- `model_output_disclaimer`: explicit statement separating model outputs from observed facts
- `data_provenance`: `{ "real_inputs": [...], "proxy_or_modeled_inputs": [...], "gated_or_missing_in_needs": [...], "files": [...] }`
- `network_stats`: `{ "n_nodes": int, "n_edges": int, "crs": str, "n_origins": int, "n_shelters": int, "key_corridors_found": [...] }`
- `demographics`: `{ "source": str, "is_real_data": bool, "proxy_total_pop": float, "real_total_pop": float | null, "elderly_65_plus": float | null, "disability_pop": float | null, "zero_vehicle_households": float | null, "occupied_households": float | null, "conservation_rel_err": float | null, "details": {...} }`
- `ctm_calibration`: `{ "snapshot_label": str, "horizon_s": int, "dt_s": int, "max_mass_conservation_rel_err_all": float, "all_strictly_fifo": bool, "proxy_baseline": {...}, "sweep": [...], "best_config": {...}, "benchmark_metric_type": str, "benchmarks": [...] }`
- `fleet_comparison`: `{ "executed": bool, "config": {...}, "proxy_ctm": {...} | null, "real_calibrated_ctm": {...} | null, "notes": str }`
- `pass4_v3_comparison`: `{ "legacy": {...}, "g4_physical": {...}, "deltas": {...}, "by_corridor_or_event": [...], "notes": str }`
- `limitations`: list of strings
