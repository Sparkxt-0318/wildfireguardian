# Run Record: 48-Hour GIScience 2027 Environmental-Mapping Diagnostic (Tests 1 & 2)

- **Date/Time (KST):** 2026-12-25 20:40
- **Agent & Model:** `antigravity` (`Gemini`)
- **Commit(s):** `giscience-env-mapping-diagnostics` (branched cleanly off `84a796e`, `exp18-adaptive-multiepoch-cartography`; commit hash recorded on branch)
- **Status:** `completed`

## 1. Goal
Run two strictly analytical, real-data-only, zero-retuning environmental-mapping diagnostics on verified Exp 12 / Exp 13 / Exp 18 outputs (`commit 84a796e`) under `results_giscience_diag/` to render a strict GO / KILL decision on whether to expand the GIScience 2027 manuscript into (1) a 7-fire spatial-scale / MAUP footprint trade-off law and (2) cross-biome static landscape-covariate attribution for the 1,712 Pillar 3 origins.

## 2. What Was Tried & Audited Results
All metrics below are strictly **model outputs on reconstructed fire timing and archival telemetry in simulated scenarios** (`0` modifications to `main`, `src/`, or any `results_exp*` directory; zero synthetic data; zero retuning).

- **Test 1 — Spatial-Scale & MAUP Footprint Sensitivity (`results_giscience_diag/test1_spatial_scale_maup.json`, `fig_diag1_scale_maup_tradeoff.{png,pdf}`):**
  - Computed exact 2D convex-hull origin-basin spans (`origin_basin_span_km`), burned-road spans, network spans, Polsby-Popper compactness, undirected road density, and multi-sensor scale ratios (`2000 m / span` GEO, `375 m / span` VIIRS, `30 m / span` CopDEM) across all 7 unified fires: Gangneung `6.60 km` (`0.3031`), Lahaina `9.88 km` (`0.2025`), Eaton `17.57 km` (`0.1138`), Palisades `20.57 km` (`0.0972`), Camp `27.78 km` (`0.0720`), Uiseong `31.99 km` (`0.0625`), Uljin `76.11 km` (`0.0263`).
  - **Sub-Test 1B (Exp 12 `±1.5 km` Geolocation Drift Sensitivity, `n = 6` Exp 12 fires; Lahaina has 1 exit corridor) — PASS (`p < 0.05`):**
    - Satellite corridor-order loss (`1 − mean Kendall τ`): Spearman `ρ = +0.9276` (`p = 0.0077`), Kendall `τ = +0.8281` (`p = 0.0217`), `log10(x)` OLS `R² = 0.761` (`p = 0.0235`).
    - Satellite mean pairwise inversion rate: Spearman `ρ = +0.8117` (`p = 0.0499`), Pearson `r = +0.8161` (`p = 0.0476`), `log10(x)` OLS `p = 0.0452`.
    - Pooled first-blocked flip rate: Pearson `r = +0.9497` (`p = 0.0037`).
    - `S4` simulated civilian entrapment regression triggers strictly above `2000 m / span > 0.20` (`span < 10 km`): Gangneung `+2.639%` demand vs. `0.000%` on all 5 wider basins (`Pearson r = +0.9517, p = 0.0034`). Robust across `origin_basin_span`, `burned_span`, `geo_pixel_area_share`, and `corridor_spacing` (`p = 0.0077`–`0.0244`).
  - **Verdict for Test 1:** **KILL** as a unified 3-outcome MAUP trade-off pillar (**KEEP Sub-Test 1B ONLY** as a compact operational `human review` / sub-km confirmation threshold for `2000 m / span > 0.20`).

- **Test 2 — Cross-Biome Landscape-Covariate Attribution (`results_giscience_diag/test2_landscape_covariates.json`, `test2_origins_1712_covariates.csv`, `fig_diag2_biome_covariate_attribution.{png,pdf}`):**
  - Joined all `1,712` feasible Pillar 3 origins (`112` Regime I, `1,599` Regime II, `1` Regime III) with 100% non-missing real data: local DEM slope (`% > 20°`, 500 m & 1,000 m radii + ~80 m resolution-harmonized sensitivity check), elevation relief, pre-fire MODIS `MOD09A1` NDII, `fuel_vh_m`, bilinearly interpolated hourly ERA5 10 m peak wind / min 2 m RH / 0–7 cm soil moisture, causal `t = 0` distance to ignition and front, exact contracted-graph Dinic unit-capacity `exit_edge_connectivity` and `exit_min_cut_cap_vps`, and static `shortest_exit_dist_km`.
  - **Verdict for Test 2:** **HARD KILL** — every model and feature subset fails both the LOFO `AUC >= 0.80` gate and the LOFO `R² >= 0.50` gate decisively; keep only 3–4 sentences of negative-result motivation exposing the spatial-CV trap.

## 3. What Failed / Was Rejected (Preserve Dead Ends!)
- **Test 1A (`M03` False-Block Rate vs. `2000 m / span`, `n = 7`) — FAIL:** Origin-basin edge-tick FPR Spearman `ρ = +0.3929` (`p = 0.3833`), Pearson `r = +0.5149` (`p = 0.2370`); full-eval-network FPR `ρ = +0.2857` (`p = 0.5345`); `M03 − VIIRS` `ΔFPR` `ρ = +0.2143` (`p = 0.6445`); Exp 13 `M03` LEP activations `ρ = +0.1786` (`p = 0.7017`). Active scan volume and burned-edge fraction dominate basin width (Uiseong `32.0 km` has `0.818` origin-basin FPR from `20,844` GK-2A detections & `48.7%` burned edges vs. Palisades `20.6 km` at `0.134`). Historical road-report FPR (`results_sat_ablation/`, `n = 4`) is also non-monotonic (Camp `1.000`, Eaton `0.802`, Lahaina `0.549`, Uiseong `0.433`).
- **Test 1C (`M03` Lead-Time Gain over Polar `VIIRS`, `n = 7`) — FAIL / Confounded:** Censored edge lead gain fails on all 7 fires (`ρ = -0.5946, p = 0.1591` median; `ρ = -0.6071, p = 0.1482` mean). Excluding Uljin's pre-2023 GK-2A archive gap yields `n = 6: ρ = -0.9429` (`p = 0.0048`), but downstream Exp 13 `MILP S4` gain reverses sign (`ρ = +0.7857, p = 0.0362`, driven by Gangneung's `+117.6%` bridging a `4.5 h` VIIRS blind time interval vs. Uiseong's `-37.1%` 2 km VAN halos) and `pass4_viirs_polar` includes KFS/FSRI ground seeds.
- **Test 2 Cross-Fire LOFO Regime I vs. Regime II Classification (`n = 1,711`) — HARD FAIL (`<< 0.80`):**
  - Primary `F1` (12 landscape + topology): `Logistic (L2, bal)` pooled LOFO `AUC = 0.2402` (`[0.195, 0.292]`, macro-6 `0.5805`), `Decision Tree (d3)` `0.4547` (`[0.388, 0.530]`, macro-6 `0.5302`), `Random Forest (d4)` `0.3465` (macro-6 `0.5401`), `GBDT (d2)` `0.2700` (macro-6 `0.6117`).
  - All ablations fail: `F1b` ~80 m harmonized DEM (`RF 0.3528`), `F2` + biome one-hot (`LogReg` pooled `0.2952`, macro-6 `0.7298`), `F3` env-only (`RF 0.4779`), `F4` dist+topology (`LogReg 0.5329`), `F5` + `log1p(vehicles)` (`RF 0.2909`), parsimonious 4-feature core (`0.5484`, macro-6 `0.6788`), best single feature `shortest_exit_dist_km` (`0.6586`, macro-6 `0.4240`).
  - Root cause: severe cross-fire domain inversion — Eaton (`0.0%` true R-I) gets `71.2%` mean predicted `P(R-I)`, Lahaina (`59.1%` true R-I) gets `0.0%`, Gangneung (`8.8%` true R-I) gets `100.0%`.
- **Test 2 Cross-Fire LOFO Escape-Margin Shrinkage Regression (`delta_total_min`, `n = 1,712`) — HARD FAIL (`<< 0.50`):** `Ridge R² = -4.7993` (`RMSE = 140.40 min`), `RF R² = -1.8120` (`97.76 min`), `GBDT R² = -1.8027` (`97.60 min`); best across all ablations `-0.5048`.
- **Spatial-CV Trap & Simpson's Paradox:** Leaky random 5-fold CV reaches `AUC = 0.9236` (`RF`) / `0.9255` (`GBDT`) / `0.8261` (`LogReg`) and `R² = +0.8433` (`RF`) / `+0.5024` (`Ridge`) purely by memorizing fire-level environmental fingerprints. Between pooled partial `r` and within-fire fixed-effects partial `r`, **4 of 12 covariates flip sign** (`dist_to_ignition_km`: `+0.344 -> -0.139`; `dist_to_front_t0_km`: `-0.324 -> +0.127`; `modis_ndii`: `-0.175 -> +0.116`; `era5_rh_min_pct`: `-0.110 -> +0.060`), `elev_relief_500m` collapses to null (`-0.379 -> -0.018, p = 0.455`), and max within-fire partial `|r|` is `0.226` (`shortest_exit_dist_km`, `5.1%` partial variance).

## 4. Files Created / Modified
- `results_giscience_diag/DIAGNOSTIC_VERDICT.md` — full GO / KILL scorecard, tables, exact p-values, and honest failure notes
- `results_giscience_diag/run_test1_spatial_scale_maup.py`, `results_giscience_diag/plot_test1_figure.py`, `results_giscience_diag/test1_spatial_scale_maup.json`, `results_giscience_diag/fig_diag1_scale_maup_tradeoff.{png,pdf}`
- `results_giscience_diag/run_test2_landscape_covariates.py`, `results_giscience_diag/plot_test2_figure.py`, `results_giscience_diag/test2_landscape_covariates.json`, `results_giscience_diag/test2_origins_1712_covariates.csv`, `results_giscience_diag/fig_diag2_biome_covariate_attribution.{png,pdf}`
- `context/runs/2026-12-25_2040_antigravity_giscience-env-mapping-diagnostics.md`, `context/IDEAS_AND_TRIALS.md`, `PROJECT_MASTER_CONTEXT.md` (via `scripts/sync_context.py`)

## 5. Open Questions & Recommended Next Step
- Lock the GIScience 2027 manuscript scope strictly on the verified algorithmic + cartographic core (`Exp 16` + `Exp 17` + `Exp 18`: 1-s implicit backward reachability, `C4_AMR_Graph` dual-map synthesis, and 3-Model Diagnostic Bracket).
- Include ONLY (a) Sub-Test 1B's operational geolocation-drift gating threshold (`2000 m / span > 0.20` -> mandatory sub-km confirmation / `human review`) and (b) 3–4 sentences citing Test 2's spatial-CV trap as empirical motivation for why static pixel-level GIS covariates cannot replace dynamic coupled reachability and network-flow modeling.
