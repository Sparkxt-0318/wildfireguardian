# Run Record: Experiment 13 Unified 7-Fire, 3-Biome Hardened Routing and Exact MILP Rescue Benchmark

- **Date/Time (KST):** 2026-12-19 14:12
- **Agent & Model:** `antigravity` (`Gemini`)
- **Commit(s):** `a06a777` (base Exp 13 runner/protocol on `exp13-unified-7fire-benchmark`), plus Step 0 metadata, 7-fire GCP benchmark outputs, expanded report, portability fixes, and synced context commit on `exp13-unified-7fire-benchmark` (all frozen paths relative to `2ae1507` untouched; `e2fcc20` and `main` untouched)
- **Status:** `completed`

## 1. Goal
Execute the pre-registered Experiment 13 unified 7-fire, 3-biome hardened routing, `G_lift`, and exact HiGHS TD MILP rescue benchmark (`results_exp13/PROTOCOL_EXP13_UNIFIED_BENCHMARK.md`) end-to-end: pre-flight `pytest`, Step 0 public data upgrades and sibling cloud staging (`data_exp13/`), remote execution on GCP Spot VM `wfg-compute-spot` (`e2-standard-16`, `wildfireguardian-isef`), Gate `G1`-`G4` verification, expanded ISEF EAEV technical report, and shared-context sync.

## 2. What Was Tried & Audited Results
All traffic, routing, passability, queue, congestion, entrapment-exposure, leave-by, and assisted-rescue figures are strictly **model outputs on reconstructed fire timing in simulated scenarios** (`zero_per_fire_router_tuning = true`; locked `lag_safety_buffer_s = 1800.0 s`, `gate_hold_horizon_s = 300.0 s`, `G_lift` `B = 10` risk buckets, primary fleet `F = 4, C_van = 8, tau_load = 600 s`).

- **Step 0 Public Data Upgrades (`data_exp13/step0_manifest.json`):**
  - `lahaina_2023`: Official Maui County TIGERweb 2020 + ACS 5-yr (`acs2024_5yr`) mapped onto `45/45` origins across `5` tracts (`pop = 14,027`, `65+ = 2,858`, `disab = 1,575`, `zv_hh = 371`, `pickup_demand = 378`, `conservation_rel_err = 0.0`).
  - `palisades_2025`: `21/21` MPC GOES-18 `C07/C14` scans (`max_Tmir = 411.03 K`, `682` causal `L1*` anomalies) + `MOD09A1` NDII (`med = 0.0841`) + `ERA5-Land` hourly `L2*` (`3 x 3 x 72`, `RH_min = 5.0%`, `SM_med = 0.081`).
  - `uljin_samcheok_2022`: `30 m` Copernicus DEM (`960 x 560`, `-2.3` to `1,343.7 m`) + `MOD09A1` NDII (`-0.0944`) + `ERA5-Land` (`4 x 3 x 72`, `RH_min = 13.0%`); `noaa-gk2a-pds` public S3 `AMI/L1B/LA/` archive begins at `202302/`, so March 2022 transparently logged `0` scans (`empty_on_archive`, zero fabrication).
  - `gangneung_2023`: `30 m` Copernicus DEM (`450 x 390`, `-1.0` to `318.3 m`) + `MOD09A1` NDII (`-0.0780`) + `ERA5-Land` (`3 x 3 x 72`, `RH_min = 13.0%`) + **`280/280`** 2-min GK-2A `L1*` scans (`max_T38 = 373.28 K`, `187` thermal anomalies).
  - Cloud staging: `66` files (`98.78 MB`), `missing_required = []`.
- **Gate `G1` (Physical and Mathematical Invariants): `PASS` (`7/7` fires, `21/21` pairs):** `max_mass_err = 5.62e-14` (`< 1e-12`), `0` FIFO violations, `0` monotonicity violations, `0` false last-exit lockouts, `0` VAN entrapments, `168/168` (`100%`) `verify_td_trips_valid` edge-by-edge dynamic trip certifications, `0` Layer 1/2 physics imports in Layer 3, `0` frozen-file diffs vs. `2ae1507`.
- **Gate `G2` (Contention-Free 1-Core Full-Graph Latency, `g2_1core_latency_audit.json`): `PASS` (`7/7` fires):** `max_S4 = 5.8628 s` (`<= 10.0 s`, on Eaton `35,395` E / `1,177` origins; Uiseong `43,826` E was `0.5116 s` Oracle / `0.4000 s` `M03`), `max_Glift = 0.12951 s` (`129.51 ms <= 1.0 s`; Uiseong `43,826` E was `51.87 ms / 92.62 ms`). 1-core `MILP F = 4` solve wall time across `42` `S3`/`S4` solves: median `6.01 s`, p95 `11.74 s`, max `14.63 s` (`36/42 <= 10.0 s`).
- **Gate `G3` (Two-Stage Gate Safety and MILP Monotonicity): `FAIL` on 1 of 42 MILP-vs-Greedy checks (`civ_safe = PASS 100%`, `MILP S4 >= S3 = PASS 63/63`, `MILP >= Greedy = 40/42`):**
  - Civilian gating safety: **`21/21` nominal pairs and `42/42` `[-30, 0, +30] min` arrival-lag shift runs passed (`max_delta = +0.0000` veh)**; unbuffered `0 s` vs. locked `1800 s` ablation showed `+0.00` nominal entrapment cost while trimming fragile gate activations `420 -> 377` (`-10.2%`) and eliminating Exp 10's Camp Oracle `+30 m` gate over-activation (`74 -> 0` ticks).
  - Exact MILP rescue across `21` pairs: **`63/63` (`100%`)** strict `S4 >= S3` across `F in {2, 4, 8}` (`F = 2: 6,409 -> 6,577`; `F = 4: 9,529 -> 9,986`; `F = 8: 12,944 -> 13,261`), beating legacy Greedy `F = 4` (`7,127 -> 7,461`, which suffered `7/21` non-monotone `S4 < S3` dips) by **`+33.7%` (`+2,402`) in `S3`** and **`+33.8%` (`+2,525`) in `S4`**.
- **Sensor-Tier and Partial-Compliance Highlights:**
  - **Gangneung 2023 Step 0 GK-2A `M03`:** Bridged the `4.5 h` polar `VIIRS` gap and lifted `MILP F = 4` simulated rescue `+90.1%` (`91 -> 173`) in `S3` and `+117.6%` (`91 -> 198`) in `S4` at `0.0` civilian entrapment.
  - **Camp Fire `M03` vs. `VIIRS`:** Cut `S3`/`S4` peak queue `-31.7%` (`25,249 -> 17,233`) and simulated entrapment `-8.5%` (`11,975.6 -> 10,957.9`).
  - **Eaton `M03` vs. `VIIRS`:** Cut `S3`/`S4` peak queue `-8.7%` (`23,945 -> 21,871`) and lifted `MILP F = 4` rescue `+62.2% / +53.4%` (`259 -> 420` / `311 -> 477`).
  - **Lahaina 2023 (3rd biome):** `S3`/`S4` cut peak queue `-45.5%` to `-57.9%` vs. `S1` and `-28.0%` to `-43.0%` vs. `S2`, cut entrapment `-52.0%` to `-82.2%` vs. `S1` and `-27.3%` to `-35.8%` vs. `S2`, with `S4` gate `0/96` on the single-corridor coastal bottleneck.
  - **Partial compliance (`14` stress pairs, `56` mixed-CTM runs):** At `p = 0.50`, median `60.9%` peak-queue relief, `52.4%` entrapment reduction, and `67.9%` arrival gain survived (`87.0% / 77.2% / 84.3%` at `p = 0.75`).
- **GCP Spot VM Verification:** Confirmed `gcloud compute instances describe wfg-compute-spot --zone=us-central1-a --format='value(status)'` returned `TERMINATED` (auto-shutdown via `sudo shutdown -h +2` after GCS sync; zero idle billing).

## 3. What Failed / Was Rejected (Preserve Dead Ends!)
- **Pre-Registered Gate `G3` Miss on `eaton_2025 | pass4_viirs_polar` (`MILP F = 4: 259 -> 311` vs. `Greedy F = 4: 393 -> 419`):** On Eaton's `1,177`-origin grid (`793` feasible rescue origins), `solve_td_exact_fleet_milp`'s static free-flow `max_milp_villages = 80` pre-filter (`src/fleet_milp.py:2551-2595`) plus `883` dynamic lazy congestion cuts (`milp_stage2_status = -1`) restricted MILP to `41 / 44` trips inside an 80-origin foothill subset, while Greedy's full-graph scan picked uncongested outer origins (`101 / 103` trips). Preserved openly without post-hoc retuning; fix in next release by seeding `S3` with Greedy's certified schedule as `baseline_incumbent`.
- **Coarse `2 km` Geostationary Pixel Trade-Offs:** On `palisades_2025 | pass4_geo_m03` (`31,858` Last-Exit Protection activations) and `uiseong_yeongdeok_2025 | pass4_geo_m03` (`18,853`), wider `2 km` halos reduced `MILP F = 4` rescue relative to polar `VIIRS` (`847 -> 731` and `412 -> 259`), confirming the need for sub-km perimeter confirmation or `human review` before locking out exits.
- **Archive Start Boundary (`noaa-gk2a-pds`):** Public `AMI/L1B/LA/` S3 archive begins in `202302/`, leaving March 2022 `uljin_samcheok_2022` with `0` GK-2A scans.
- **GCP Orchestration Gotchas Fixed:** (1) Initial `archive-api.open-meteo.com` `30 s` read timeout resolved on single retry; (2) Ubuntu `apt` lock race vs. VM startup-script fixed with `-o DPkg::Lock::Timeout=180`; (3) non-`.git` archive VM `pytest` fixed with `python3 -m pytest ... -k 'not frozen'`; (4) headless SSH keygen fixed with `--quiet`; (5) mid-`pip install --upgrade pip` SSH drop corrupted `.venv`, fixed by explicit health check + rebuild; (6) Wi-Fi drop closed foreground SSH stdout pipe causing `BrokenPipeError` on 3 workers, resolved by launching detached `nohup` logging to a regular file with periodic GCS rsync and `sudo shutdown -h +2`.

## 4. Files Created / Modified
- `data_exp13/step0_manifest.json` & `data_exp13/lahaina_2023/{lahaina_2023_demographics_mapped.json,maui_acs_censusreporter_tracts.json,maui_tracts_2020_tigerweb.geojson}`
- `results_exp13/g2_1core_latency_audit.json`
- `results_exp13/all_7fires_unified_summary.json`
- `results_exp13/{camp_fire_2018,palisades_2025,eaton_2025,lahaina_2023,uiseong_yeongdeok_2025,uljin_samcheok_2022,gangneung_2023}/summary.json`
- `results_exp13/EXP13_UNIFIED_7FIRE_REPORT.md`
- `scripts/gcp_run_exp13.sh` & `tests/test_exp13_unified_protocol.py` (portability fixes)
- `context/runs/2026-12-19_1412_antigravity_exp13-unified-7fire-benchmark.md`, `context/IDEAS_AND_TRIALS.md`, `context/FRAMEWORK_STATE.json`, `PROJECT_MASTER_CONTEXT.md` (via `scripts/sync_context.py`)

## 5. Open Questions & Recommended Next Step
1. **Warm-Start `S3` TD MILP with Certified Greedy Incumbent:** Pass Greedy's certified trips as an optional `baseline_incumbent` into `S3` `solve_milp_deadline_rescue` (and rank candidate origins by dynamic leave-by throughput rather than static free-flow time) to close the `eaton_2025 | pass4_viirs_polar` `1/42` `G3` miss on `> 500`-origin urban grids while keeping `100%` backward compatibility.
2. **Integrate Real `WRF-SFIRE` Arrival Fields (`WRFSFIREAdapter`) and KOSIS Korean CSVs:** Connect SJSU/WIRC per-cell uncertainty bounds (`creek_tign_g.nc`) behind Layer 2 and replace `uljin_samcheok_2022` / `gangneung_2023` published MOIS totals once KOSIS CSVs are obtained.
3. **Update `scripts/gcp_run_exp13.sh` Detached Mode (Optional):** Consider adopting `nohup` + regular-file logging + periodic GCS rsync inside `gcp_run_exp13.sh` for future multi-hour Spot VM sweeps so local Wi-Fi blips cannot send `BrokenPipeError` to remote Python workers.
