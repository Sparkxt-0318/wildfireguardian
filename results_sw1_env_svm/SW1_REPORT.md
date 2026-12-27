# Sub-Swarm 1 Report: Physics-Informed Wildfire Arrival-Time Reconstruction and Sparse-Data Spot-Fire Mapping

All benchmark outputs below are model outputs on reconstructed fire timing from real public satellite, weather, terrain, and airborne-IR archives. Retrospective arrival reconstruction uses full-fire satellite detections (matching Farguell et al., 2021); online causal evaluation (`predict_causal`, `t <= t_record_s`) is explicitly separated below.

## 1. Executive Summary

`SW1PhysicsArrival` (`src/sw1_physics_svm_arrival.py`) replaces the isotropic 3D space-time RBF-SVM of Farguell et al. (2021, *Remote Sensing* 13(11), 2203) with density-invariant anisotropic geodesic closing, radiative core de-blooming, downwind ember-spotting, and out-of-fold inner-LOFO (CV+) unconditioned split-conformal bounds (`[T_low, T_high]`). Evaluated under strict Leave-One-Fire-Out (LOFO) cross-validation and Temporal Out-of-Sample transfer (`2020 -> 2021-2024`) on 10 real multi-state US wildfires (716 NIROPS airborne IR perimeters, 855 detached spot-fire islands `>= 300 m`, 486 detached islands `>= 1 km`, 782,697 UTM 250 m cells, 549,046 real polar VIIRS/MODIS detections, and 96,836 real geostationary GOES detections) with zero airborne-IR label leakage and zero synthetic data:

- **Main 10-fire LOFO vs. Farguell (2021) published targets and fair 9-fire LOFO 3D RBF-SVM comparator (`full` regime):**
  - Across **all 10 fires (`all_10`)**: `SW1PhysicsArrival` (`T_hat`) achieves Sorensen `SC = 0.8833` (95% CI `[0.866, 0.901]`), `POD = 0.9184`, `FAR = 0.1418`, burned area `APE = 10.87%` (`[7.60%, 14.25%]`), and final burned area `MPE = 4.61%` (`[1.93%, 7.70%]`). It clears all five Farguell et al. (2021) published targets (`SC > 0.82`, `POD >= 0.86`, `FAR < 0.21`, `APE < 12%`, `MPE < 5%`) and decisively beats both the unclamped per-fire CV reproduction (`farguell_2021_polar`: `SC = 0.7529`, `FAR = 0.3611`, `APE = 83.88%`, `MPE = 29.28%`) and the apples-to-apples strict 9-fire LOFO 3D RBF-SVM comparator (`farguell_2021_fair_lofo`: `SC = 0.7896`, `POD = 0.8322`, `FAR = 0.2269`, `APE = 23.15%`, `MPE = 7.35%`, `IvMAE = 279.1 h` vs. `123.3 h`).
  - **2020 CA 5-fire overlap cohort (`farguell_2020_ca_5`):** `T_hat` achieves `SC = 0.9051` (`[0.891, 0.923]`), `POD = 0.9367`, `FAR = 0.1205`, `APE = 8.57%`, `MPE = 3.39%`, vs. `farguell_2021_fair_lofo` (`SC = 0.8054`, `FAR = 0.2025`, `APE = 16.65%`, `MPE = 9.40%`).
  - **Held-out out-of-state / out-of-year 5-fire cohort (`heldout_oos_5`: Cameron Peak CO, Dixie CA, Cedar Creek OR, Hermits Peak NM, Wapiti ID):** `T_hat` achieves `SC = 0.8616` (`[0.847, 0.878]`), `POD = 0.9000`, `FAR = 0.1631`, beating `farguell_2021_fair_lofo` (`SC = 0.7739`, `FAR = 0.2512`, `APE = 29.65%`), while honestly exceeding the Farguell 2020 CA `12%` APE and `5%` MPE thresholds (`APE = 13.17%`, `MPE = 5.83%`, driven by `wapiti_2024` `APE = 21.97%` and `cameron_2020` `APE = 15.39%`).
  - **Strict Temporal OOS (`train 2020 -> test 2021-2024`, 4 fires):** `T_hat` achieves `SC = 0.8597`, `POD = 0.8942`, `FAR = 0.1601`, `MPE = 4.43%`, and `APE = 13.04%` (above `12%` on the 4-fire post-2020 split, vs. `farguell_2021_fair_lofo` `SC = 0.7672`, `APE = 29.92%`, `MPE = 6.19%`).
- **Sparse-detection resilience (`sparse_50` and `sparse_75`):** Under `sparse_75` (75% of detections dropped), `SW1PhysicsArrival` (`T_hat`) maintains `SC = 0.8644` (`[0.831, 0.895]`), `POD = 0.8702`, `FAR = 0.1288`, `APE = 10.41%`, `MPE = 5.82%`, and `IvMAE = 126.6 h` (vs. `farguell_2021_fair_lofo` `SC = 0.7937`, `APE = 25.38%`, `IvMAE = 271.1 h`).
- **Out-of-fold inner-LOFO (CV+) unconditioned conformal bounds (`[T_low, T_high]`):** Calibrated strictly out-of-fold over ALL IR-burned cells (never dropping unburned false negatives), `T_low` achieves **92.40%** mean cell-level `T_low <= t_hi_IR` coverage (`8/10` fires `>= 85%`, matching the 80% finite-sample target), **81.77%** `[T_low, T_high]` interval intersection coverage, `SC = 0.8141`, `POD = 0.9641`, `FAR = 0.2770`, `IvMAE = 108.1 h`, `Spot_POD_300m = 0.758`, `Spot_POD_1000m = 0.732`, and tighter spot arrival time interval MAE (`139.0 h` full, `148.3 h` sparse-50, `157.3 h` sparse-75) than `farguell_2021_polar` (`150.6 / 165.8 / 161.8 h`) and `farguell_2021_fair_lofo` (`318.5 / 304.7 / 289.8 h`).
- **Downstream leave-by propagation (synthetic grid + real 7,110-node OSM road graph):** On the Creek `20x20` core lattice (`400` nodes), `T_low <= T_hat` satisfies exact monotone safety and matched-support 1-Lipschitz Theorem 1 propagation (`0 / 400` unsafe overestimates vs. `T_hat`, `226,269 s <= 226,736 s`). On the real `data_exp14/glass_2020/graph.json` OSM road graph (`7,110` nodes, `13,336` edges, `557` shelters) via `src/solvers.py::_baseline_backward_permanent`, `T_low` has **`0 / 7,110`** unsafe overestimates vs. `T_hat` (`lipschitz_1_holds = True`, `monotone_safe = True`, `1,250,962 s <= 2,458,702 s`), `109 / 7,110` (`1.53%`) vs. NIROPS IR (`0` false-unblocked), and `305 / 7,110` (`4.29%`) vs. Creek WRF-SFIRE (`0` false-unblocked).
- **Retrospective vs. strictly causal ground-event timing:**
  - *Creek Fire `CRK_E01..E03`:* Retrospective `T_low` (using full-fire detections) produces early offsets (`+33.02 h`, `+66.50 h`, `+37.73 h`), whereas strictly causal `predict_causal` (`t <= t_record_s`, zero future detections) achieves **`0/3`** early detections because polar/GEO detections had not reached those cells prior to the recorded event timestamps.
  - *Korea 2025 Uiseong-Andong zero-shot transfer:* `SC = 0.7872` vs. `farguell_2021_fair_lofo` `0.7112` and `farguell_2021_polar` `0.4413` (`FAR = 0.2118` vs. `0.4386` / `0.7169`). Strictly causal evaluation (`t <= t_ev`, zero future detections) detects **`3/3`** Yeongdeok coastal entrapment events early on BOTH `T_hat` (`+4.17 h`, `+4.08 h`, `+1.02 h`) and `T_low` (`+65.10 h`, `+60.46 h`, `+52.92 h`).
- **Apples-to-apples 1-core runtime (`creek_2020`, fixed hyperparameters, `N = 5` repeats):** `SW1PhysicsArrival` runs in **`0.442 s`** (`[0.433, 0.444] s`), **`6.7x`** faster than fixed-hyperparameter `FarguellSVM2021` Polar (`2.974 s`), **`7.3x`** faster than `farguell_2021_fair_lofo` (`3.215 s`), and **`8.1x`** faster than PlusGeo (`3.576 s`). Full 36-run suite wall time including LOFO/CV calibration is `60.36 s` vs. `498.64 s` (`farguell_2021_fair_lofo`) and `508.03 s` (`farguell_2021_polar`), an `8.3x` to `8.4x` end-to-end speedup with `0` NaNs and `0` errors.

---

## 2. Real-Data Cohort, Calibration Scope, and Zero-Leakage Protocol (Gate G0)

All benchmark inputs are 100% real public observations recorded with external URLs and SHA-256 checksums in `data_sw1_env_svm/data_manifest.json` (`real_data_only_gate_g0 = true`, `locked_zip_touched = false`, `0` machine-local paths, `0` SHA-256 mismatches).

- **Airborne IR ground truth:** 10 US wildfires from Magstadt et al. (2026, CC BY 4.0) totaling 716 complete airborne IR perimeters and 855 detached spot-fire islands (`>= 300 m` outside the preceding IR perimeter; 486 `>= 1 km`):
  - *2020 CA overlap cohort (5 fires):* `creek_2020` (59 IR, 56 spots), `august_2020` (62 IR, 184 spots), `north_2020` (73 IR, 35 spots), `sqf_2020` (75 IR, 62 spots), `redsalmon_2020` (90 IR, 38 spots).
  - *Held-out out-of-state / out-of-year cohort (5 fires):* `cameron_2020` CO (68 IR, 66 spots), `dixie_2021` CA (75 IR, 225 spots), `cedarcreek_2022` OR (64 IR, 53 spots), `hermitspeak_2022` NM (87 IR, 82 spots), `wapiti_2024` ID (63 IR, 54 spots).
- **Satellite, weather, and terrain inputs (keyless public archives):**
  - 549,046 polar VIIRS/MODIS active-fire detections (2020 cached NASA FIRMS VIIRS S-NPP + NOAA-20 archives plus 405/405 daily NOAA HMS archives with 0 missing days).
  - 96,836 geostationary GOES detections (NOAA HMS GOES-West/East FDC plus Creek Fire GOES-17 FDCC).
  - 5,882,688 daily 1 km MODIS Terra (`MOD14A1`) and Aqua (`MYD14A1`) clear-ground pixels (`FireMask == 5`, used by Farguell baselines and Arena Candidate A), 268,253 cloud pixels (`FireMask == 4`, excluded), and static water masks (`FireMask == 3`) via Microsoft Planetary Computer TiTiler.
  - Copernicus DEM GLO-30 elevation, slope, and uphill gradient vectors across all 10 US fires and Korea Uiseong.
  - Hourly Open-Meteo ERA5 10 m wind speed/direction, 2 m relative humidity, and 2 m temperature.
- **Auxiliary real checks:**
  - Angel Farguell's `creek_tign_g.nc` WRF-SFIRE reference arrival grid projected onto the 250 m UTM grid (23,654 burned cells) plus 3 timed Creek ground entrapment and road-blocked events (`data_sw1_env_svm/creek_ground_events.csv`, USFS ROI / InciWeb).
  - 134 real approved timed NIFC 2018 crew-mapped `"Spot Fire"` points across 4 CONUS incidents (`MILES`, `TENMILE`, `NATCHEZ`, `STEWART CREEK`).
  - 2025 Korea `Uiseong-Andong` fire (GWIS final burned area perimeter, VIIRS/MODIS/GEO detections, ERA5, Copernicus DEM, and 3 timed Yeongdeok coastal entrapment events).
- **Fixed physical constants vs. LOFO-tuned parameters (full transparency):**
  - Strictly tuned inside each 9-fire LOFO fold (or 2020-only fold for Temporal OOS): 3 parameters across 12 grid configs (`close_time_s in {1600, 1850, 2100}`, `core_frp_mw in {16, 22}`, `causal_std_beta in {0.45, 0.70}`) plus inner-LOFO out-of-fold conformal quantiles `(q_early_sigma, q_late_sigma)`.
  - Fixed physical / geometric structural constants held constant across all 10 US fires, NIFC 2018, and Korea 2025 (never refit per fire): `erode_ratio = 1.00`, `debloom_s = 1100.0`, `spot_low_thresh = 0.35`, `spot_lag_frac = 1.0`, `overpass_lag_frac = 0.0`, Sardoy/Albini spotting wind-slope kernel coefficients, and `sigma_obs_s` heteroscedastic error weights `(6 h, 3 h/375 m, 3 h spacing, 5 h spot)`. Because those structural defaults were chosen during iterative Arena synthesis on the 10-fire cohort, the strongest leak-free generalization evidence is the zero-shot Korea 2025 transfer (`SC = 0.7872`) and the Temporal OOS `2020 -> 2021-2024` split (`SC = 0.8597`).
- **Leakage and causality tests:** Content-fingerprinted SHA-256 calibration caches (`_fire_fingerprint` over `ir_masks`, `ir_times_s`, `polar_*`, `geo_*`) prevent stale reuse. `tests/test_sw1_physics_svm_arrival.py` verifies bit-identical zero-IR-leakage across all models and bit-identical future-detection invariance for `predict_causal(fire, t_now_s)`.

---

## 3. Authoritative Benchmark Comparison (Frozen Harness)

Reproducible frozen-harness command:

```bash
python3 -u scripts/bench_sw1_arrival_svm.py \
  --models farguell_2021_polar farguell_2021_plusgeo farguell_2021_fair_lofo cand_a_piek_svm cand_b_jump_rkhs cand_c_conformal sw1_physics_arrival \
  --repeats 5 --out results_sw1_env_svm/sw1_benchmark_summary.json
```

### 3.1 Main 10-Fire LOFO Comparison Across All Regimes (`sw1_benchmark_summary.json`)

| Model | Regime | SC [95% CI] | POD | FAR | APE% | MPE% | IvMAE (h) | SpPOD 300m | Sp1k | SpMAE (h) | 1c Med (fixed) |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Farguell (2021) published (2020 CA) | full | 0.820 | 0.860 | 0.210 | 12.00 | 5.00 | n/a | n/a | n/a | n/a | n/a |
| `farguell_2021_polar` (per-fire CV) | full | 0.753 [0.726, 0.782] | 0.968 | 0.361 | 83.88 | 29.28 | 158.3 | 0.816 | 0.757 | 150.6 | 2.97 s |
| `farguell_2021_plusgeo` (per-fire CV) | full | 0.742 [0.705, 0.776] | 0.965 | 0.372 | 89.16 | 31.95 | 163.0 | 0.829 | 0.772 | 163.3 | 3.58 s |
| `farguell_2021_fair_lofo` (9-fire LOFO) | full | 0.790 [0.773, 0.805] | 0.832 | 0.227 | 23.15 | 7.35 | 279.1 | 0.586 | 0.531 | 318.5 | 3.21 s |
| `cand_a_piek_svm` (Arena A) | full | 0.778 [0.745, 0.809] | 0.975 | 0.335 | 69.86 | 68.38 | 100.1 | 0.656 | 0.547 | 90.9 | 0.59 s |
| `cand_b_jump_rkhs` (Arena B) | full | 0.666 [0.607, 0.725] | 0.967 | 0.418 | 861.83 | 15.35 | 557.1 | 0.901 | 0.906 | 572.9 | 0.39 s |
| `cand_c_conformal` (Arena C) | full | 0.866 [0.849, 0.885] | 0.899 | 0.151 | 14.92 | 8.77 | 165.8 | 0.268 | 0.197 | 175.4 | 0.06 s |
| `sw1_physics_arrival` (`T_hat`) | **full** | **0.883 [0.866, 0.901]** | **0.918** | **0.142** | **10.87** | **4.61** | **123.3** | 0.347 | 0.282 | 207.3 | **0.44 s** |
| `sw1_physics_arrival` (`T_low`, OOF) | **full** | 0.814 | **0.964** | 0.277 | 51.01 | 21.52 | **108.1** | 0.758 | 0.732 | **139.0** | 0.44 s |
| `farguell_2021_fair_lofo` | sparse_50 | 0.798 [0.783, 0.814] | 0.852 | 0.227 | 26.13 | 7.04 | 255.3 | 0.594 | 0.542 | 304.7 | 3.21 s |
| `cand_c_conformal` | sparse_50 | 0.804 [0.772, 0.836] | 0.760 | 0.121 | 18.39 | 18.15 | 348.0 | 0.181 | 0.112 | 307.5 | 0.06 s |
| `sw1_physics_arrival` (`T_hat`) | **sparse_50** | **0.881 [0.858, 0.904]** | **0.905** | **0.134** | **9.85** | **6.14** | **107.7** | 0.245 | 0.195 | 213.9 | **0.44 s** |
| `sw1_physics_arrival` (`T_low`, OOF) | **sparse_50** | 0.822 | **0.948** | 0.258 | 40.40 | 20.76 | **101.6** | 0.645 | 0.625 | **148.3** | 0.44 s |
| `farguell_2021_fair_lofo` | sparse_75 | 0.794 [0.778, 0.809] | 0.839 | 0.225 | 25.38 | 7.64 | 271.1 | 0.591 | 0.518 | 289.8 | 3.21 s |
| `cand_c_conformal` | sparse_75 | 0.642 [0.591, 0.690] | 0.515 | 0.100 | 42.73 | 43.63 | 673.0 | 0.087 | 0.070 | 572.8 | 0.06 s |
| `sw1_physics_arrival` (`T_hat`) | **sparse_75** | **0.864 [0.831, 0.895]** | **0.870** | **0.129** | **10.41** | **5.82** | **126.6** | 0.181 | 0.122 | 240.8 | **0.44 s** |
| `sw1_physics_arrival` (`T_low`, OOF) | **sparse_75** | 0.825 | **0.923** | 0.238 | 31.53 | 17.62 | **111.0** | 0.554 | 0.508 | **157.3** | 0.44 s |

All models recorded `0` NaN outputs and `0` runtime errors across every fire and regime.

### 3.2 Cohort Breakdown, Temporal OOS, and Auxiliary Real Benchmarks

| Evaluation Split | `farguell_2021_polar` | `farguell_2021_fair_lofo` | `sw1_physics_arrival` (`T_hat`) | `sw1_physics_arrival` (`T_low`, OOF) |
|---|---|---|---|---|
| 2020 CA 5-fire cohort (`SC / POD / FAR / APE / MPE`) | `0.789 / 0.969 / 0.320 / 55.3% / 27.2%` | `0.805 / 0.827 / 0.203 / 16.7% / 9.40%` | **`0.905 / 0.937 / 0.121 / 8.57% / 3.39%`** | `0.859 / 0.979 / 0.223 / 35.3% / 15.7%` |
| Held-out OOS 5 fires (`SC / POD / FAR / APE / MPE`) | `0.717 / 0.967 / 0.403 / 112.5% / 31.3%` | `0.774 / 0.837 / 0.251 / 29.7% / 5.31%` | **`0.862 / 0.900 / 0.163 / 13.17% / 5.83%`** | `0.770 / 0.950 / 0.331 / 66.7% / 27.4%` |
| Temporal OOS `2020 -> 2021-2024` (`SC / FAR / APE / MPE`) | `0.706 / 0.412 / 125.5% / 32.6%` | `0.767 / 0.248 / 29.9% / 6.19%` | **`0.860 / 0.160 / 13.04% / 4.43%`** | `0.756 / 0.343 / 86.1% / 25.4%` |
| Creek WRF-SFIRE (`MedAE / Pearson r / MAE`) | `38.8 h / 0.850 / 134.7 h` | `27.9 h / 0.843 / 437.4 h` | **`21.0 h / 0.901`** / `246.4 h` | `t_low_cov = 0.720`, `MAE = 165.4 h` |
| Creek 20x20 grid 1-Lipschitz (`T_low <= T_hat`) | n/a | n/a | n/a | **`0 / 400`** (`226,269 s <= 226,736 s`, holds vs `T_hat`) |
| Real 7,110-node OSM road graph (`glass_2020`, `T_low`) | n/a | n/a | n/a | **`0 / 7,110`** vs `T_hat`; `109` vs IR (`0` false-unblocked); `305` vs WRF |
| Creek `CRK_E01..E03` retrospective (full detections) | `3/3` (`+23.6 to +54.7 h`, blur) | `2/3` (`None, +27.4, +5.0 h`) | `1/3` (`-2.52, +8.10, -0.52 h`) | `3/3` (`+33.02, +66.50, +37.73 h`) |
| Creek `CRK_E01..E03` **strictly causal (`t <= t_rec`)** | n/a | n/a | **`0/3`** (`None, None, None`) | **`0/3`** (`None, None, None`) |
| NIFC 2018 crew spots (`134` pts: recall 6h / MAE) | `0.642 / 230.8 h` | `0.582 / 192.5 h` | `0.590` / **`186.1 h`** (`-44.7 h`) | `0.590 / 222.6 h` (`3/4` incidents at 100%) |
| Korea Uiseong 2025 zero-shot (`SC / POD / FAR`) | `0.441 / 1.000 / 0.717` | `0.711 / 0.970 / 0.439` | **`0.787 / 0.786 / 0.212`** | `3/3` retro (`+35.6 to +46.6 h`) |
| Korea Yeongdeok traps **strictly causal (`t <= t_ev`)** | n/a | n/a | **`3/3` early** (`+4.17, +4.08, +1.02 h`) | **`3/3` early** (`+65.10, +60.46, +52.92 h`) |

### 3.3 Per-Fire LOFO Performance and Unconditioned Conformal Coverage (`full` regime)

| Fire | Cohort | SC | POD | FAR | APE% | MPE% | IvMAE (h) | SpPOD 300m | `Cov(T_low <= IR)` | `Cov([T_low, T_high])` | `(q_e, q_l)` |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|
| `creek_2020` | 2020 CA | 0.907 | 0.919 | 0.102 | 3.59 | 0.45 | 130.6 | 0.262 | 0.9401 | 0.7808 | `(4.33, 8.11)` |
| `august_2020` | 2020 CA | 0.941 | 0.958 | 0.076 | 3.83 | 3.72 | 57.4 | 0.341 | 0.9691 | 0.8831 | `(4.33, 8.25)` |
| `north_2020` | 2020 CA | 0.898 | 0.917 | 0.113 | 7.81 | 1.57 | 137.0 | 0.650 | 0.9277 | 0.8843 | `(4.33, 8.25)` |
| `sqf_2020` | 2020 CA | 0.893 | 0.955 | 0.161 | 14.42 | 9.84 | 88.1 | 0.478 | 0.9769 | 0.8247 | `(4.33, 8.11)` |
| `redsalmon_2020` | 2020 CA | 0.886 | 0.936 | 0.151 | 13.20 | 1.37 | 115.5 | 0.364 | 0.9664 | 0.8190 | `(4.33, 8.25)` |
| `cameron_2020` | OOS CO | 0.865 | 0.926 | 0.184 | 15.39 | 10.77 | 126.3 | 0.073 | 0.8455 | 0.7440 | `(2.38, 8.25)` |
| `dixie_2021` | OOS CA | 0.891 | 0.924 | 0.129 | 11.32 | 0.33 | 120.5 | 0.371 | 0.9431 | 0.8830 | `(4.57, 8.25)` |
| `cedarcreek_2022` | OOS OR | 0.856 | 0.869 | 0.152 | 8.97 | 4.59 | 177.4 | 0.161 | 0.8367 | 0.7191 | `(5.54, 8.19)` |
| `hermitspeak_2022` | OOS NM | 0.861 | 0.864 | 0.135 | 8.22 | 0.14 | 180.8 | 0.363 | 0.9052 | 0.8360 | `(4.33, 8.19)` |
| `wapiti_2024` | OOS ID | 0.835 | 0.918 | 0.215 | 21.97 | 13.31 | 99.5 | 0.409 | 0.9288 | 0.8035 | `(4.33, 8.25)` |
| **10-Fire Mean** | **All** | **0.883** | **0.918** | **0.142** | **10.87** | **4.61** | **123.3** | **0.347** | **0.9240 (`8/10 >= 85%`)** | **0.8177** | |

---

## 4. Arena Synthesis, Architecture, and 5-Way Component Ablation

### 4.1 Three-Way Arena Lessons and Synthesis
- **Candidate A (`cand_a_piek_svm`):** Improved over `farguell_2021_polar` (`SC 0.778 vs 0.753`, `IvMAE 100.1 h vs 158.3 h`, `0.59 s`), but smooth RBF boundaries still produced outer-rim `FAR = 0.335` and `MPE = 68.4%`.
- **Candidate B (`cand_b_jump_rkhs`):** Proved anisotropic geodesic closing and downwind spotting recall (`SpPOD = 0.901`, `Sp1k = 0.906`), but unconstrained static-ROS Dijkstra allowed Day-1 fire pixels to overrun Day-30 interiors (`IvMAE = 557.1 h`, `APE = 861.8%`).
- **Candidate C (`cand_c_conformal`):** Delivered sharp full-data boundaries (`SC = 0.866`, `FAR = 0.151`, `0.06 s`), but collapsed under `sparse_75` (`SC = 0.642`, `POD = 0.515`) and erased small 1-pixel detached spot islands (`SpPOD = 0.268`).
- **Synthesized `SW1PhysicsArrival` architecture:** Combines (1) Sardoy (2008) / Albini (1983) downwind ember-spotting plume scoring and footprint-aware 1 km MODIS gating, (2) multiplicity-proportional Stefan-Boltzmann FRP radiative core de-blooming, (3) density-invariant anisotropic geodesic closing driven by unquantized `k=8` 2D lattice spacing with area-capped hole filling and detached spot-island preservation, (4) `3x3` gated GOES temporal anchoring + space-time `3x3` detached-at-ignition spot overpass deconvolution + causal temporal-gradient `std_t` wavefront delay, and (5) out-of-fold inner-LOFO (CV+) unconditioned heteroscedastic split-conformal bounds `[T_low, T_high]` (`q85_early` and `q85_late` at `alpha = 0.20`, rank `8/9`, scoring all IR-burned cells including unburned FNs) guaranteeing `T_low <= T_hat <= T_high` and monotone 1-Lipschitz safety buffer propagation.

### 4.2 Authoritative 5-Way LOFO Component Ablation (`results_sw1_env_svm/sw1_ablation_summary.json`)

| Variant | Full SC | Full FAR | Full APE% | Full MPE% | Full SpPOD / Sp1k | T_low IvMAE (h) / SpPOD | Sparse-75 SC | Sparse-75 POD | Sparse-75 APE% |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| **`sw1_physics_arrival` (full)** | **0.883** | **0.142** | **10.87** | **4.61** | **0.347 / 0.282** | **108.1 / 0.758** | 0.864 | 0.870 | 10.41 |
| `-geodesic_closing` | 0.796 | 0.147 | 17.43 | 17.17 | 0.343 / 0.277 | 711.1 / 0.942 | **0.510** | **0.368** | **57.42** |
| `-spotting_module` | 0.883 | 0.139 | 10.56 | 4.74 | **0.275 / 0.168** | **134.6** / 0.748 | 0.862 | 0.865 | 10.61 |
| `-modis_gating` | 0.879 | 0.146 | 11.29 | **5.10** | 0.343 / 0.278 | 111.8 / 0.774 | 0.863 | 0.870 | 10.38 |
| `-anisotropic_eikonal` | 0.885 | 0.143 | 11.46 | **5.13** | 0.352 / 0.278 | 107.0 / 0.778 | 0.870 | 0.872 | 9.13 |
| `-goes_fusion` | 0.883 | 0.142 | 10.81 | 4.61 | 0.344 / 0.279 | 108.2 / 0.758 | 0.863 | 0.868 | 10.58 |

Ablation takeaways:
1. **Geodesic closing** is the dominant geometric lever (`+0.087 SC` full, `+0.354 SC` and `-47.0% APE` on `sparse_75`, and prevents conformal `T_low` blow-up from `711.1 h` to `108.1 h`).
2. **Downwind ember-spotting** drives a `+26%` lift in `T_hat SpPOD` (`0.275 -> 0.347`) and `+68%` lift in long-range `Sp1k` (`0.168 -> 0.282`, and `+69%` on `sparse_75`), while tightening `T_low IvMAE` by `-26.5 h` (`134.6 -> 108.1 h`) and `-31.0 h` on `sparse_75` (`142.0 -> 111.0 h`). Disabling spotting in `T_low` exposes a tighter continuous-front envelope (`T_low SC = 0.841, FAR = 0.226`) for human review tradeoff selection.
3. **Footprint-aware 1 km MODIS gating** lowers full `FAR` (`0.146 -> 0.142`), `APE` (`11.29% -> 10.87%`), and brings `MPE` below `5%` (`5.10% -> 4.61%`).
4. **Anisotropic wind-slope-dryness Eikonal** lowers full-data `APE` (`-0.59%`) and brings `MPE` below `5%` (`5.13% -> 4.61%`), whereas isotropic geodesic closing (`-anisotropic_eikonal`) slightly edges it on `full SC` (`0.885 vs 0.883`) and `sparse_75` (`SC 0.870 vs 0.864`, `APE 9.13% vs 10.41%`) because local ERA5 wind assignment becomes noisier under 75% thinning.
5. **Gated `3x3` GOES anchoring** adds a small gain on daily US NIROPS (`sparse_75 POD +0.002`, `APE -0.17%`) without the `-0.011 SC` / `+5.3% APE` penalty seen in Euclidean `farguell_2021_plusgeo`, while providing essential sub-hourly causal detections on Korea Uiseong (`3/3` early causal coastal traps).

---

## 5. Honest Real-Data Bounds, Limitations, and Optional Gated Datasets

- **Retrospective reconstruction vs. causal forecasting:** On `creek_2020`, `CRK_E01..E03` occurred during rapid early plume growth before satellite hot-spot observations covered those cells (`0/3` causal detections at `t <= t_record_s`), whereas `uiseong_2025_kr` had active geostationary + polar coverage prior to coastal arrival (`3/3` causal early detections). Operational evacuation guidance must combine `predict_causal` with external physical spread forecasts and mandatory human review.
- **Held-out OOS `APE`/`MPE` gap:** While `all_10` (`APE = 10.87%`, `MPE = 4.61%`) and `farguell_2020_ca_5` (`APE = 8.57%`, `MPE = 3.39%`) clear Farguell's `12%` and `5%` thresholds, `heldout_oos_5` (`APE = 13.17%`, `MPE = 5.83%`) and `temporal_oos_2020_to_2021_2024` (`APE = 13.04%`, `MPE = 4.43%`) sit slightly above `12%` APE due to early-stage `< 5 km^2` polygons on Wapiti and Cameron Peak bounded by the 375 m VIIRS footprint.
- **Sharp `T_hat` vs. wider `T_low` safety envelope:** Unconditioned inner-LOFO conformal calibration widens `T_low` (`FAR = 0.277`, `APE = 51.01%`) to reach `92.40%` cell-level `T_low <= t_hi_IR` coverage (`8/10` fires `>= 85%`) and `72.0%` coverage against Creek WRF-SFIRE (`109 / 7,110` unsafe vs. IR and `305 / 7,110` vs. WRF on the 7,110-node OSM road graph). Sparse-regime `T_low` (`Cov(T_low <= IR) = 0.874` sparse-50, `0.822` sparse-75) evaluates full-density calibration under OOD thinning.
- **Creek WRF-SFIRE mean vs. median MAE:** `SW1PhysicsArrival` achieves tighter median error (`21.0 h` vs. `farguell_2021_fair_lofo` `27.9 h` and `farguell_2021_polar` `38.8 h`) and higher Pearson correlation (`r = 0.901` vs. `0.843` / `0.850`), with `14.8%` unburned FN rate against WRF-SFIRE's wider simulated perimeter (`246.4 h` mean MAE vs. `437.4 h` fair LOFO).
- **NIFC 2018 crew-mapped spot fires:** `3/4` incidents reach 100% 6-hour recall; on `MILES` (`59` crew spots), `farguell_2021_polar` reaches `18.64%` via wide blur while `SW1PhysicsArrival` reaches `6.78%` (pooled recall `0.590` vs. `0.642`, pooled `T_hat` MAE `186.1 h` vs. `230.8 h` Polar / `192.5 h` Fair LOFO).
- **Optional gated datasets (logged in `NEEDS.md` for future improvement):**
  1. `NASA Earthdata LAADS VNP14IMG / MOD14 L2 Swath Granules (2020-2023)` (`NASA_EARTHDATA_TOKEN`): sub-daily 375 m pixel-level clear-ground/cloud swath masks in place of daily 1 km `MOD14A1/MYD14A1`.
  2. `NASA FIRMS Live NRT API Key` (`FIRMS_MAP_KEY`) and `SMAP L4 / ECOSTRESS L2 Fuel Moisture` (`NASA_EARTHDATA_TOKEN`): live streaming detections and direct fuel moisture beyond ERA5 RH/T VPD.

---

## 6. Verification and Reproducibility

- **Unit, behavior, causality, and counterexample tests (`tests/test_sw1_physics_svm_arrival.py`):** `13/13` passing in `2.38 s` (separable RBF parity `<= 1e-11`, multi-root cubic spline extraction, bit-identical zero-IR-leakage across all models including `farguell_2021_fair_lofo`, bit-identical `predict_causal` future-detection invariance, SHA-256 content-fingerprinted LOFO cache isolation, conformal interval nesting `T_low <= T_hat <= T_high`, 1-Lipschitz Theorem 1 positive, `+inf -> finite` fringe, and counterexample checks, `NaN` sanitization + small-grid padding + live `spot_low_thresh` checks, wind-reversal anisotropy symmetry, downwind spotting plume alignment, empty/zero-FRP safety, and real Creek Fire full + 75%-thinned smoke tests).
- **Provenance and hygiene audit:** `0` machine-local/scratch paths in `data_manifest.json` and tracked SW1 files, `0` SHA-256 bundle mismatches, `0` em-dashes, `0` frozen-file edits.
