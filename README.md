# WildfireGuardian: Multi-Sensing Wildfire Arrival, Escape-Margin Cartography & Evacuation Operations

An open, real-data-only research framework spanning **satellite fire-arrival reconstruction, first-order radiative road-tenability screening, cross-biome topological escape-margin cartography, and coupled traffic/rescue operations** across 14 historical wildfires in 5 biomes, 4 countries (US, South Korea, Canada, Australia), and 3 geostationary satellite constellations (`GOES-16/18/19`, `GK-2A`, `Himawari-9`).

> **Scientific Framing & Disclosure:** All routing, CTM, leave-by, flow, and rescue-dispatch evaluations are **model outputs on reconstructed fire timing in simulated scenarios**. `SW1PhysicsArrival` is an observation-driven, physics-guided satellite arrival-time estimator (not a 2-way coupled fire-atmosphere simulator), and `PASS-4 v3 G4` is a first-order radiative/smoke road-tenability screening model. All experiments enforce a strict zero-synthetic-data provenance gate (`G0`).

## Research Architecture: Two Coupled Tracks

### Track A — Environmental Mapping & Multi-Sensing (GIScience 2027)
1. **Multi-Constellation Satellite Fusion (`M03 [L1*+L2*]`)** (`research/sat-ablation-2026-12-18`, `45ebee4`): `2^4 = 16` factorial ablation fusing 2-min `GK-2A` / 10-min `GOES-16/18` / 10-min `Himawari-9` geostationary scans with 375 m polar `VIIRS`. Cuts pooled missed-fire FNR by **84.6%** (`0.1135 -> 0.0175`), achieves **0 / 34,188** silent false-OPENs, and flags **10/12** extreme hours for **human review**.
2. **Physics-Guided Arrival-Time & Spot-Fire Reconstruction (`SW1PhysicsArrival`)** (`campaign27/sw1-env-svm-spotting`, `dbe2210`): Replaces isotropic 3D space-time RBF-SVM (Farguell et al., 2021) with density-invariant anisotropic geodesic closing, radiative core de-blooming, downwind ember-spotting, and out-of-fold inner-LOFO split-conformal **safety buffers** (`[T_low, T_high]`).
   - **10-Fire US LOFO Benchmark** (`716` NIROPS airborne IR perimeters, `855` detached spot islands `>= 300 m`, `549,046` polar + `96,836` GOES detections, `5.88M` MODIS clear-ground pixels): `SC = 0.8833`, `POD = 0.9184`, `FAR = 0.1418`, burned area `APE = 10.87%`, `MPE = 4.61%`, beating both Farguell (2021) published targets and the apples-to-apples strict 9-fire LOFO 3D RBF-SVM comparator (`SC = 0.7896`, `APE = 23.15%`).
   - **2020 CA 5-Fire Overlap:** `SC = 0.9051`, `POD = 0.9367`, `FAR = 0.1205`, `APE = 8.57%`, `MPE = 3.39%`.
   - **Sparse-Detection Resilience (`sparse_75`, 75% detections removed):** `SC = 0.8644`, `POD = 0.8702`, `FAR = 0.1288`, `APE = 10.41%`.
   - **Zero-Shot Korea Transfer (`Uiseong-Andong 2025`):** `SC = 0.7872` vs. `0.7112` (fair LOFO SVM) / `0.4413` (polar SVM), capturing `3/3` Yeongdeok coastal entrapment events early under strictly causal `t <= t_ev` (`+1.02 h` to `+4.17 h`).
   - **Conformal Safety & Speed:** `92.40%` inner-LOFO `T_low` coverage, `Spot_POD_300m = 0.758`, exact 1-Lipschitz Theorem 1 **leave-by** propagation on a real 7,110-node OSM road graph (`glass_2020`, `0 / 7,110` unsafe overestimates), running in **`0.442 s`** on 1 CPU core (`6.7x–7.3x` faster than fixed-HP SVM).
3. **First-Order Radiant-Heat Road-Blocking Screening (`PASS-4 v3 G4`)** (`exp7-radiant-heat-g4`, `97c2d8e`): `76` audited physical constants, `21` field burns, `AS 3959` tilted-wide flame geometry (`2.5 / 7.0 / 12.5 kW/m^2` for civilian / van / engine classes), asymmetric `[0.50, 0.70)` avoidance band for **human review**, `CopDEM 30 m` terrain, and Korean *Pinus densiflora* parameters (`D_safe` reduced `64%`, `39.2 -> 14.1 m`, in managed pine at `0.15 m/s`).
4. **Global 14-Fire, 5-Biome Escape-Margin Atlas** (`exp19-global-zero-shot-5biome`, `601b40c`, building on `exp18` `84a796e`): Zero-shot expansion across 5 biomes (CA Chaparral/Timber, Korean Mountain Pine, Hawaiian Coastal Grid, Canadian Boreal/Subalpine `jasper_2024`, Australian Dry Sclerophyll `pomonal_2024` with `Himawari-9 AHI` `66/66` scans) covering **`2,804` feasible origins**, **`1,133,853` residents**, and **`42/42` stdlib-verified min-cut certificates**:
   - **Regime I (Fire-Front Limited):** `6.10%` (`171` origins; Lahaina `59.09%`, Jasper `18.8%`, Pomonal `14.9%`).
   - **Regime II (Corridor-Throat Limited):** `93.83%` (`2,631` origins; e.g., `Yellowhead Highway 16` = `90.35%` of Jasper cut capacity; `Sloane Street` = `87.0%` of Pomonal cut capacity).
   - **Regime III:** `0.07%` (`2` origins).
5. **Spatial-Scale & Methodological Negative Proofs** (`giscience-env-mapping-diagnostics`, `d133ba0`):
   - **Test 1B (Geolocation-Scale Threshold):** When `2000 m / basin_span > 0.20` (`span < 10 km`, e.g., Gangneung `6.60 km`), `±1.5 km` geostationary drift drives corridor-order inversion (`n = 6`, Spearman `rho = +0.928, p = 0.0077`), establishing a concrete operational threshold for sub-km sensing or **human review**.
   - **Test 2 (The Spatial-CV Trap):** Static landscape-covariate ML (`n = 1,712` origins) achieves `AUC = 0.924` (`R^2 = +0.843`) under leaky random 5-fold CV, then collapses to `AUC = 0.4547` (`R^2 = -4.799`, `4/12` covariates flipping sign) under strict Leave-One-Fire-Out testing — proving static overlays cannot substitute for dynamic arrival + network-cut cartography.

### Track B — Traffic Calibration, Evacuation Flow & Assisted Rescue (Paper 2 & ISEF 2027)
- **Traffic Grounding & 4-Country Biome Dispatch (`SW2`)** (`campaign27/sw2-traffic-biome-registry`, `f535884`): PeMS loop calibration cutting Silverado I-5 RMSE by **62.0%** (`59.49 -> 22.59 km/h`), pooled 64-station RMSE `14.97 -> 12.00 km/h`, `dirMAE -50.8%`, KEC VDS parity, and `US/KR/CA/AU` Biome Dispatch Registry.
- **Evacuation Flow & Rescue Van Optimization (`SW3`)** (`campaign27/sw3-math-flow-milp`, `ba3d984`): Arena-selected `CD-EMMP`, HiGHS TD-MILP rescue van routing solved in **`2.23 s max`** (down from `16.99 s`, `+231` simulated pickups, `0` mid-road fire waits), `C4_AMR_Graph` reachability (`15.8 ms` median, `14/14` fires `< 100 ms` on 1 core), and Gale EAF & QT (`14/14` stdlib certificates).
- **Prospective 2027 WUI Forecast Suite (`SW4`)** (`campaign27/sw4-prospective-2027`, `e626054`): SHA-256 sealed prospective forecasts across **13 real US + Korean WUI basins** (`2,788` origins, `39` min-cut certificates, `55` real observational inputs).
- **Unified Audit & Stress Harness (`SW5`)** (`campaign27/sw5-stress-audit-harness`, `6349e3a`): Automated `G0–G5` pre-PR gate, 7-axis adversarial stress matrix, and Firefighter operational audit.

## Repository Branch Map (All Pushed to `origin`)

| Branch | Commit | Scope & Primary Artifacts |
| :--- | :--- | :--- |
| `campaign27/sw1-env-svm-spotting` | `dbe2210` | `src/sw1_physics_svm_arrival.py`, `results_sw1_env_svm/SW1_REPORT.md`, 10-fire LOFO + Korea zero-shot benchmarks |
| `exp19-global-zero-shot-5biome` | `601b40c` | `src/satellite/himawari9_ahi_reader.py`, `results_exp19/global_14fire_5biome_summary.json`, 14-fire 5-biome atlas |
| `giscience-env-mapping-diagnostics` | `d133ba0` | `results_giscience_diag/` (`Test 1B` geolocation-scale cliff & `Test 2` Spatial-CV trap + 300-DPI figures) |
| `exp18-adaptive-multiepoch-cartography` | `84a796e` | `C4_AMR_Graph` adaptive multi-epoch cartography & 3-biome Pillar 3 figures (`results_exp18/figures/`) |
| `research/sat-ablation-2026-12-18` | `45ebee4` | `M03 [L1*+L2*]` `2^4 = 16` satellite constellation ablation (`results_sat_ablation/`) |
| `exp7-radiant-heat-g4` | `97c2d8e` | `PASS-4 v3 G4` physical radiant-heat thresholds & tilted-wide flame geometry (`src/pass4_v3.py`) |
| `campaign27/sw2-traffic-biome-registry` | `f535884` | PeMS loop calibration, KEC VDS parity, 4-country Biome Dispatch Registry |
| `campaign27/sw3-math-flow-milp` | `ba3d984` | `CD-EMMP`, HiGHS TD-MILP rescue routing, Gale EAF & QT proofs (10 interrogate fixes resolved) |
| `campaign27/sw4-prospective-2027` | `e626054` | SHA-256 sealed prospective 2027 forecasts for 13 US + Korean WUI basins |
| `campaign27/sw5-stress-audit-harness` | `6349e3a` | Unified `G0–G5` pre-PR gate, 7-axis stress matrix, Firefighter operational audit |

## Physical Scope & Honest Limitations

- **Observation-driven arrival vs. coupled fire-atmosphere physics:** `SW1` solves an inverse arrival-time estimation problem conditioned on observed satellite detections (`t <= t_now`), using coarse `ERA5` winds rather than 2-way coupled fire-atmosphere LES (`WRF-SFIRE` / `ERF-LSFIRE`). It does not simulate pyrogenic indrafts, vorticity-driven lateral spread, or 3D turbulent ember burnout.
- **First-order radiative road-tenability screening:** `PASS-4 v3 G4` captures vegetation radiant heat, tilted-wide flame geometry, and basic smoke/slope flags, but omits 3D turbulent convective plume impingement, outdoor turbulent smoke-visibility extinction, and urban structure-to-structure conflagration (which accounts for residual false negatives in dense urban WUI fires such as Lahaina).
- **External traffic portal gates:** Historical Caltrans PeMS District 7 (`palisades_2025`, `sandy_2026`) and KEC historical VDS (`sancheong_2025`) feeds require authenticated portal credentials and fail closed (`BLOCKED_EXTERNAL_AUTH` in `results_exp19/NEEDS.md`) rather than substituting synthetic traffic.

## Quick-Start Verification

```bash
# Run core test suite on your checked-out branch
pytest -v tests

# Verify standalone min-cut / corridor certificates (Python stdlib only, zero solver imports)
python3 verify_coupled_certificate.py results/certificates/*.json

# Inspect a specific finalized track without modifying main
git checkout campaign27/sw1-env-svm-spotting   # SW1 arrival & spotting (dbe2210)
git checkout exp19-global-zero-shot-5biome     # Exp 19 14-fire 5-biome atlas (601b40c)
git checkout giscience-env-mapping-diagnostics # Test 1B & Test 2 negative proofs (d133ba0)
```
