# Sub-Swarm 1 Report: Physics-Informed Wildfire Arrival-Time Mapping and Sparse-Data Spot-Fire Forecasting

## 1. Executive Summary

`SW1PhysicsArrival` (`src/sw1_physics_svm_arrival.py`) replaces the isotropic 3D space-time RBF-SVM of Farguell et al. (2021, *Remote Sensing* 13(11), 2203) with a density-invariant anisotropic geodesic closing, radiative core de-blooming, downwind ember-spotting, and unclipped split-conformal arrival-interval estimator (`[T_low, T_high]`). Evaluated under strict Leave-One-Fire-Out (LOFO) cross-validation and Temporal Out-of-Sample transfer (2020 to 2021-2024) on 10 real multi-state US wildfires (716 NIROPS airborne IR perimeters, 855 detached spot-fire islands >= 300 m, 486 detached islands >= 1 km, 782,697 UTM 250 m cells, 549,046 real polar VIIRS/MODIS detections, and 96,836 real geostationary GOES detections) with zero airborne-IR label leakage and zero synthetic benchmark data:

- **Beats all five Farguell et al. (2021) published targets out-of-sample across all 10 fires (`full` regime):**
  - Sorensen `SC = 0.8833` (95% CI `[0.866, 0.901]`) vs. Farguell published `0.82` and measured `0.7312` (`[0.702, 0.760]`, `+0.152`).
  - `POD = 0.9184` (`[0.899, 0.936]`) vs. published `0.86` (`T_low = 0.9585`).
  - `FAR = 0.1418` (`[0.118, 0.166]`) vs. published `0.21` and measured `0.3892` (`[0.354, 0.424]`, `-0.247`).
  - Burned area `APE = 10.87%` (`[7.60%, 14.25%]`) vs. published `12%` and measured `98.48%` (`9.1x` lower).
  - Final burned area `MPE = 4.61%` (`[1.93%, 7.70%]`) vs. published `5%` and measured `35.33%` (`7.7x` lower).
- **Direct 2020 California overlap cohort (5 Farguell 2020 CA megafires: Creek, August Complex, North Complex, SQF Complex, Red Salmon Complex):** `T_hat` achieves `SC = 0.9051` (`[0.891, 0.923]`), `POD = 0.9368` (`0.93675` in summary JSON), `FAR = 0.1205`, `APE = 8.57%`, `MPE = 3.39%`. Even the unclipped split-conformal lower bound `T_low` beats Farguell's published `SC`, `POD`, and `FAR` on this cohort (`SC = 0.8727`, `POD = 0.9757`, `FAR = 0.2030`, `IvMAE = 72.4 h`, `SpPOD = 0.744`).
- **Sparse-detection resilience (`50%` and `75%` of detections removed):** Under `sparse_75` (only 25% of detections retained), `SW1PhysicsArrival` (`T_hat`) maintains `SC = 0.8644` (`[0.831, 0.895]`), `POD = 0.8702`, `FAR = 0.1288`, and `APE = 10.41%`, still beating Farguell's full-data published targets on `SC`, `POD`, `FAR`, and `APE`.
- **Detached spot-fire islands and monotone safety buffer propagation:** Across 855 real detached spot-fire islands (>= 300 m) and 486 long-range islands (>= 1 km), the unclipped split-conformal lower bound `T_low` achieves `SC = 0.8341`, `FAR = 0.2500`, `IvMAE = 88.2 h` (`1.9x` tighter than Farguell Polar `167.3 h`), `Spot_POD_300m = 0.652`, `Spot_POD_1000m = 0.602`, and tighter spot arrival time interval MAE (`132.7 h` full, `147.5 h` sparse-50, `160.5 h` sparse-75) than Farguell Polar (`154.6 h`, `160.1 h`, `161.4 h`). On a deterministic `20x20` (`400`-node) 4-neighbor grid evacuation sub-graph embedded over Creek Fire, `T_low <= T_hat` satisfies exact 1-Lipschitz Theorem 1 leave-by propagation relative to `T_hat` (`0` unsafe leave-by overestimates; `max_leave_by_shift = max_edge_shift = 115,670 s`).
- **Zero-shot cross-biome transfer (2025 Korea Uiseong-Andong):** `SC = 0.7872` vs. Farguell Polar `0.5149` (`+0.272`), `FAR = 0.2118` vs. `0.6533`, capturing 3/3 coastal Yeongdeok entrapment events early on both `T_hat` (`+0.35 h` to `+4.17 h`) and `T_low` (`+17.8 h` to `+25.6 h`).
- **Runtime:** Single-core warm-cache inference median latency on `creek_2020` (5 repeats) is `0.431 s` (`[0.422, 0.440] s`), `22.1x` faster than Farguell Polar (`9.537 s`) and `24.4x` faster than Farguell PlusGeo (`10.506 s`), with `0` NaNs and `0` runtime errors. Offline cold 9-fire LOFO calibration takes `~37 s` once per training fold (`58.4 s` for the full 10-fire x 3-regime + auxiliary suite).

---

## 2. Real-Data Cohort and Zero-Leakage Protocol (Gate G0)

All benchmark inputs are 100% real public observations recorded with exact URLs/paths and SHA-256 checksums in `data_sw1_env_svm/data_manifest.json` (`real_data_only_gate_g0 = true`, `locked_zip_touched = false`).

- **Airborne IR ground truth:** 10 US wildfires from Magstadt et al. (2026, CC BY 4.0) totaling 716 complete airborne IR perimeters (0 partial-scan drops below 90% coverage) and 855 detached spot-fire islands (`>= 300 m` outside the preceding IR perimeter; 486 `>= 1 km`):
  - *2020 CA overlap cohort (5 fires):* `creek_2020` (59 IR, 56 spots), `august_2020` (62 IR, 184 spots), `north_2020` (73 IR, 35 spots), `sqf_2020` (75 IR, 62 spots), `redsalmon_2020` (90 IR, 38 spots).
  - *Held-out out-of-state / out-of-year cohort (5 fires):* `cameron_2020` CO (68 IR, 66 spots), `dixie_2021` CA (75 IR, 225 spots), `cedarcreek_2022` OR (64 IR, 53 spots), `hermitspeak_2022` NM (87 IR, 82 spots), `wapiti_2024` ID (63 IR, 54 spots).
- **Satellite, weather, and terrain inputs (keyless public archives):**
  - 549,046 polar VIIRS/MODIS active-fire detections (2020 cached NASA FIRMS VIIRS S-NPP + NOAA-20 archives plus 405/405 daily NOAA HMS archives with 0 missing days).
  - 96,836 geostationary GOES detections (NOAA HMS GOES-West/East FDC plus Creek Fire GOES-17 FDCC).
  - 5,882,688 daily 1 km MODIS Terra (`MOD14A1`) and Aqua (`MYD14A1`) clear-ground pixels (`FireMask == 5`, used by Farguell baselines and Arena Candidate A), 268,253 cloud pixels (`FireMask == 4`, excluded), and static water masks (`FireMask == 3`, enforced by `SW1PhysicsArrival` and Arena models) via Microsoft Planetary Computer TiTiler.
  - Copernicus DEM GLO-30 elevation, slope, and uphill gradient vectors across all 10 US fires and Korea Uiseong.
  - Hourly Open-Meteo ERA5 10 m wind speed/direction, 2 m relative humidity, and 2 m temperature.
- **Auxiliary real checks:**
  - Angel Farguell's `creek_tign_g.nc` WRF-SFIRE reference arrival grid projected onto the 250 m UTM grid (23,654 burned cells) plus 3 timed Creek ground entrapment and road-blocked events (`CRK_E01..E03`).
  - 134 real approved timed NIFC 2018 crew-mapped `"Spot Fire"` points across 4 CONUS incidents (`MILES`, `TENMILE`, `NATCHEZ`, `STEWART CREEK`).
  - 2025 Korea `Uiseong-Andong` fire (GWIS final burned area perimeter, VIIRS/MODIS/GEO detections, ERA5, Copernicus DEM, and 3 timed Yeongdeok coastal entrapment events).
- **Leakage prevention:** Calibration runs strictly inside each 9-fire LOFO training fold (and strictly on 2020 fires for Temporal OOS 2021-2024), with content-fingerprinted calibration caches (`_fire_fingerprint`) preventing cross-regime or `fire_id` collisions. Bit-identity leakage tests (`tests/test_sw1_physics_svm_arrival.py`) verify that adversarially inverting `test_fire.ir_masks`, shifting `ir_times_s`, and injecting `spot_islands` leaves `t_arrival_s`, `t_low_s`, and `t_high_s` bit-for-bit unchanged.

---

## 3. Authoritative Benchmark Comparison (Frozen Harness)

Reproducible frozen-harness command:

```bash
/Users/jp/miniforge3/envs/wfg311/bin/python -u scripts/bench_sw1_arrival_svm.py \
  --models farguell_2021_polar farguell_2021_plusgeo cand_a_piek_svm cand_b_jump_rkhs cand_c_conformal sw1_physics_arrival \
  --repeats 5 --out results_sw1_env_svm/sw1_benchmark_summary.json
```

### 3.1 Main 10-Fire LOFO Comparison Across All Regimes

| Model | Regime | SC [95% CI] | POD | FAR | APE% | MPE% | IvMAE (h) | SpPOD 300m | Sp1k | SpMAE (h) | 1c Med |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Farguell (2021) published (2020 CA) | full | 0.820 | 0.860 | 0.210 | 12.00 | 5.00 | n/a | n/a | n/a | n/a | n/a |
| `farguell_2021_polar` | full | 0.731 [0.702, 0.760] | 0.969 | 0.389 | 98.48 | 35.33 | 167.3 | 0.828 | 0.778 | 154.6 | 9.54 s |
| `farguell_2021_plusgeo` | full | 0.712 [0.671, 0.749] | 0.965 | 0.410 | 109.85 | 38.45 | 177.2 | 0.819 | 0.766 | 176.9 | 10.51 s |
| `cand_a_piek_svm` (Arena A) | full | 0.778 [0.745, 0.809] | 0.975 | 0.335 | 69.86 | 68.38 | 100.1 | 0.656 | 0.547 | 90.9 | 0.60 s |
| `cand_b_jump_rkhs` (Arena B) | full | 0.666 [0.607, 0.725] | 0.967 | 0.418 | 861.83 | 15.35 | 557.1 | 0.901 | 0.906 | 572.9 | 0.39 s |
| `cand_c_conformal` (Arena C) | full | 0.866 [0.849, 0.885] | 0.899 | 0.151 | 14.92 | 8.77 | 165.8 | 0.268 | 0.197 | 175.4 | 0.06 s |
| `sw1_physics_arrival` (`T_hat`) | **full** | **0.883 [0.866, 0.901]** | **0.918** | **0.142** | **10.87** | **4.61** | **123.3** | 0.347 | 0.282 | 207.3 | **0.43 s** |
| `sw1_physics_arrival` (`T_low`) | **full** | **0.834** | **0.959** | 0.250 | 35.36 | 21.52 | **88.2** | 0.652 | 0.602 | **132.7** | 0.43 s |
| `farguell_2021_polar` | sparse_50 | 0.728 [0.699, 0.757] | 0.977 | 0.398 | 105.36 | 37.31 | 156.7 | 0.807 | 0.761 | 160.1 | 9.54 s |
| `cand_c_conformal` | sparse_50 | 0.804 [0.772, 0.836] | 0.760 | 0.121 | 18.39 | 18.15 | 348.0 | 0.181 | 0.112 | 307.5 | 0.06 s |
| `sw1_physics_arrival` (`T_hat`) | **sparse_50** | **0.881 [0.858, 0.904]** | **0.905** | **0.134** | **9.85** | **6.14** | **107.7** | 0.245 | 0.195 | 213.9 | **0.43 s** |
| `sw1_physics_arrival` (`T_low`) | **sparse_50** | **0.838** | **0.936** | 0.231 | 27.93 | 20.76 | **86.8** | 0.508 | 0.460 | **147.5** | 0.43 s |
| `farguell_2021_polar` | sparse_75 | 0.735 [0.706, 0.764] | 0.967 | 0.384 | 93.73 | 33.87 | 165.7 | 0.812 | 0.757 | 161.4 | 9.54 s |
| `cand_c_conformal` | sparse_75 | 0.642 [0.591, 0.690] | 0.515 | 0.100 | 42.73 | 43.63 | 673.0 | 0.087 | 0.070 | 572.8 | 0.06 s |
| `sw1_physics_arrival` (`T_hat`) | **sparse_75** | **0.864 [0.831, 0.895]** | **0.870** | **0.129** | **10.41** | **5.82** | **126.6** | 0.181 | 0.122 | 240.8 | **0.43 s** |
| `sw1_physics_arrival` (`T_low`) | **sparse_75** | **0.837** | **0.906** | 0.211 | 21.49 | 17.62 | **99.7** | 0.398 | 0.324 | **160.5** | 0.43 s |

All models recorded `0` NaN outputs and `0` runtime errors across every fire and regime.

### 3.2 Cohort Breakdown, Temporal OOS, and Auxiliary Real Benchmarks

| Evaluation Split | `farguell_2021_polar` | `cand_c_conformal` | `sw1_physics_arrival` (`T_hat`) | `sw1_physics_arrival` (`T_low`) |
|---|---|---|---|---|
| 2020 CA 5-fire cohort (`SC / POD / FAR / APE / MPE`) | `0.757 / 0.974 / 0.364 / 75.5% / 36.8%` | `0.887 / 0.923 / 0.136 / 14.1% / 9.1%` | **`0.905 / 0.937 / 0.121 / 8.57% / 3.39%`** | `0.873 / 0.976 / 0.203 / 26.5% / 15.7%` |
| Held-out OOS 5 fires (`SC / POD / FAR / APE / MPE`) | `0.705 / 0.965 / 0.415 / 121.4% / 33.8%` | `0.846 / 0.875 / 0.166 / 15.8% / 8.5%` | **`0.862 / 0.900 / 0.163 / 13.17% / 5.83%`** | `0.795 / 0.941 / 0.297 / 44.2% / 27.4%` |
| Temporal OOS `2020 -> 2021-2024` (`SC / FAR / APE / MPE`) | `0.694 / 0.426 / 136.7% / 36.0%` | `0.849 / 0.170 / 15.7% / 6.59%` | **`0.860 / 0.160 / 13.04% / 4.43%`** | `0.789 / 0.304 / 49.5% / 25.4%` |
| Creek WRF-SFIRE (`MedAE / Pearson r / MAE`) | `41.0 h / 0.836 / 117.5 h` | `17.9 h / 0.875 / 182.0 h` | **`21.0 h / 0.901`** / `246.4 h` | `t_low_cov = 0.589`, `MAE = 156.8 h` |
| Creek 20x20 grid 1-Lipschitz check (`T_low <= T_hat`) | n/a | `0 / 400` (holds vs `T_hat`) | n/a | **`0 / 400`** (`115,670 s <= 115,670 s`, holds vs `T_hat`) |
| Creek Ground Events `CRK_E01..E03` (lead time) | `+27.2 to +66.5 h` (early blur) | `0/3` early (`T_hat`), `3/3` (`T_low`) | `1/3` (`T_hat`: `-2.5, +8.1, -0.5 h`) | **`3/3` early** (`+15.5, +40.0, +18.9 h`) |
| NIFC 2018 crew spots (`134` points: recall 6h / MAE) | `0.642 / 228.7 h` | `0.582 / 182.3 h` | `0.590` / **`186.1 h`** (`-42.6 h`) | `0.590 / 212.3 h` (3/4 incidents at 100%) |
| Korea Uiseong 2025 zero-shot (`SC / POD / FAR`, traps) | `0.515 / 1.000 / 0.653` (3/3) | `0.697 / 0.565 / 0.090` (3/3) | **`0.787 / 0.786 / 0.212` (3/3)** | `3/3` early (`+17.8 to +25.6 h`) |

### 3.3 Per-Fire LOFO Performance of `sw1_physics_arrival` (`full` regime)

| Fire | Cohort | SC | POD | FAR | APE% | Final PE% | IvMAE (h) | SpPOD 300m |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| `creek_2020` | 2020 CA | 0.9073 | 0.9185 | 0.1018 | 3.59 | +0.45 | 130.6 | 0.262 |
| `august_2020` | 2020 CA | 0.9407 | 0.9577 | 0.0757 | 3.83 | +3.72 | 57.4 | 0.341 |
| `north_2020` | 2020 CA | 0.8984 | 0.9165 | 0.1129 | 7.81 | -1.57 | 137.0 | 0.650 |
| `sqf_2020` | 2020 CA | 0.8927 | 0.9552 | 0.1613 | 14.42 | +9.84 | 88.1 | 0.478 |
| `redsalmon_2020` | 2020 CA | 0.8864 | 0.9358 | 0.1511 | 13.20 | +1.37 | 115.5 | 0.364 |
| `cameron_2020` | OOS CO | 0.8651 | 0.9260 | 0.1842 | 15.39 | +10.77 | 126.3 | 0.073 |
| `dixie_2021` | OOS CA | 0.8913 | 0.9237 | 0.1291 | 11.32 | -0.33 | 120.5 | 0.371 |
| `cedarcreek_2022` | OOS OR | 0.8558 | 0.8687 | 0.1522 | 8.97 | -4.59 | 177.4 | 0.161 |
| `hermitspeak_2022` | OOS NM | 0.8607 | 0.8641 | 0.1350 | 8.22 | +0.14 | 180.8 | 0.363 |
| `wapiti_2024` | OOS ID | 0.8351 | 0.9175 | 0.2150 | 21.97 | +13.31 | 99.5 | 0.409 |

---

## 4. Arena Synthesis, Architecture, and Component Ablation

### 4.1 Three-Way Arena Lessons and Synthesis
- **Candidate A (`cand_a_piek_svm`):** Improved over Farguell (`SC 0.778 vs 0.731`, `IvMAE 100.1 h vs 167.3 h`, `0.60 s`), but smooth RBF boundaries still produced high outer-rim `FAR = 0.335` and `MPE = 68.4%`.
- **Candidate B (`cand_b_jump_rkhs`):** Proved anisotropic geodesic closing and downwind spotting protection (`SpPOD = 0.901`, `Sp1k = 0.906`, Korea `SC = 0.700`), but unconstrained global static-ROS multi-source Dijkstra allowed Day-1 fire pixels to overrun Day-30 interiors (`IvMAE = 557 h`, `APE = 862%`).
- **Candidate C (`cand_c_conformal`):** Delivered sharp full-data boundaries (`SC = 0.866`, `FAR = 0.151`, `0.06 s`) and split-conformal bounds, but its unnormalized occupancy threshold collapsed under `sparse_75` (`SC = 0.642`, `POD = 0.515`) and erased small 1-pixel detached spot islands (`SpPOD = 0.268`).
- **Synthesized `SW1PhysicsArrival` architecture:** Combines (1) Sardoy (2008) / Albini (1983) downwind ember-spotting plume scoring and footprint-aware 1 km MODIS gating, (2) multiplicity-proportional Stefan-Boltzmann FRP radiative core de-blooming (`TP` median sum-FRP `18-33 MW` vs. outer-rim bloom `FP` `6.5-9.1 MW`), (3) density-invariant anisotropic geodesic closing driven by unquantized `k=8` 2D lattice spacing with area-capped hole filling and detached spot-island preservation, (4) `3x3` gated GOES temporal anchoring + space-time `3x3` detached-at-ignition spot overpass deconvolution + causal temporal-gradient `std_t` wavefront delay, and (5) unclipped LOFO finite-sample heteroscedastic split-conformal bounds `[T_low, T_high]` (`q85_early` and `q75_late` at `alpha = 0.20`, rank `8/9`, zero clip ceiling saturation) guaranteeing `T_low <= T_hat <= T_high` and monotone 1-Lipschitz safety buffer propagation.

### 4.2 Authoritative 5-Way LOFO Component Ablation (`results_sw1_env_svm/sw1_ablation_summary.json`)

| Variant | Full SC | Full FAR | Full APE% | Full MPE% | Full SpPOD / Sp1k | T_low IvMAE (h) / SpPOD | Sparse-75 SC | Sparse-75 POD | Sparse-75 APE% |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| **`sw1_physics_arrival` (full)** | **0.883** | **0.142** | **10.87** | **4.61** | **0.347 / 0.282** | **88.2 / 0.652** | 0.864 | 0.870 | 10.41 |
| `-geodesic_closing` | 0.796 | 0.147 | 17.43 | 17.17 | 0.343 / 0.277 | 122.4 / 0.529 | **0.510** | **0.368** | **57.42** |
| `-spotting_module` | 0.883 | 0.139 | 10.56 | 4.74 | **0.275 / 0.168** | **109.9** / 0.672 | 0.862 | 0.865 | 10.61 |
| `-modis_gating` | 0.879 | 0.146 | 11.29 | **5.10** | 0.343 / 0.278 | 90.8 / 0.672 | 0.863 | 0.870 | 10.38 |
| `-anisotropic_eikonal` | 0.885 | 0.143 | 11.46 | **5.13** | 0.352 / 0.278 | 84.0 / 0.650 | 0.870 | 0.872 | 9.13 |
| `-goes_fusion` | 0.883 | 0.142 | 10.81 | 4.61 | 0.344 / 0.279 | 88.3 / 0.650 | 0.863 | 0.868 | 10.58 |

Ablation takeaways:
1. **Geodesic closing** is the dominant geometric lever (`+0.087 SC` full, `+0.354 SC` and `-47.0% APE` on `sparse_75`, `-34.2 h` on `T_low IvMAE`).
2. **Downwind ember-spotting** drives a `+26%` lift in `T_hat SpPOD` (`0.275 -> 0.347`) and `+68%` lift in long-range `Sp1k` (`0.168 -> 0.282`, and `+69%` on `sparse_75`), while slashing `T_low IvMAE` by `-21.7 h` (`109.9 -> 88.2 h`) and `-21.2 h` on `sparse_75` (`120.9 -> 99.7 h`). Disabling spotting in `T_low` exposes a tighter continuous-front envelope (`T_low SC = 0.866, FAR = 0.190, POD = 0.946`) for human review tradeoff selection.
3. **Footprint-aware 1 km MODIS gating** lowers full `FAR` (`0.146 -> 0.142`), `APE` (`11.29% -> 10.87%`), and brings `MPE` below `5%` (`5.10% -> 4.61%`).
4. **Anisotropic wind-slope-dryness Eikonal** lowers full-data `APE` (`-0.59%`), brings `MPE` below `5%` (`5.13% -> 4.61%`), and improves `T_low SpPOD` under sparse thinning (`+0.021` on `sparse_50`, `+0.017` on `sparse_75`), whereas isotropic geodesic closing slightly edges it out on `sparse_75 SC` (`0.870 vs 0.864`) and `APE` (`9.13% vs 10.41%`) because single-cell local ERA5 wind assignment becomes noisier when 75% of detections are absent.
5. **Gated `3x3` GOES anchoring** gives a small positive gain on `sparse_75` (`+0.002 POD`, `-0.17% APE`) and spot recall with zero `FAR` cost, contrasting with naive GOES inclusion in Euclidean RBF-SVM (`farguell_2021_plusgeo`, `-0.020 SC`, `+11.4% APE`).
6. **MODIS clear-ground pixels (`FireMask == 5`):** When `overpass_lag_frac == 0.0`, interpolated arrival times `t_hat >= t_nw_s` strictly exceed any pre-fire clear-ground time `< t_nw_s - 1800 s`, so `SW1PhysicsArrival` skips the redundant clear-bound pass (only invoking it when `overpass_lag_frac > 0.0`). Static MODIS `FireMask == 3` water masks remain active in `SW1PhysicsArrival`, and the 5.88M clear pixels remain active in `FarguellSVM2021` and `cand_a_piek_svm`.

---

## 5. Honest Real-Data Bounds, Limitations, and Optional Gated Datasets

- **Small-fire early-stage `APE` geometry:** Across 716 real IR perimeters, polygons `< 5 km^2` (`n = 12`, smallest `0.35 km^2` on Wapiti) remain bounded by the 375 m VIIRS pixel footprint (`~1` cell uncertainty is `25-60%` of a `1 km^2` area).
- **Sharp `T_hat` vs. `T_low` spot-fire recall tradeoff:** Farguell Polar achieves higher raw `SpPOD_300m` (`0.828`) by inflating a wide isotropic halo (`FAR = 0.389`, `APE = 98.5%`, `SpMAE = 154.6 h`). `SW1PhysicsArrival` separates the sharp perimeter estimate (`T_hat`: `FAR = 0.142`, `APE = 10.87%`, `SpPOD = 0.347`) from its unclipped conformal safety bound (`T_low`: `SC = 0.834`, `FAR = 0.250`, `SpPOD = 0.652`, `IvMAE = 88.2 h`, `SpMAE = 132.7 h`).
- **Sparse-regime conformal exchangeability:** In the frozen harness, `sparse_50` and `sparse_75` evaluate models calibrated on full-density `train_fires` against thinned `test_fire` inputs. That tests genuine out-of-distribution thinning robustness for `T_hat`, whereas strict finite-sample exchangeability for `T_low` assumes matching observation density between calibration and test fires.
- **Creek WRF-SFIRE mean vs. median MAE:** `SW1PhysicsArrival` achieves `2x` tighter median error (`21.0 h` vs. Farguell `41.0 h`) and higher Pearson correlation (`r = 0.901` vs. `0.836`), but higher mean `MAE` (`246.4 h` vs. `117.5 h`) because its tighter IR-calibrated perimeter leaves `14.8%` of WRF-SFIRE's own larger footprint unburned (each penalized by `t_end - t_true ~ 1,500 h`). Against WRF-SFIRE `T_true_WRF`, empirical cell-level `T_low <= T_true_WRF` coverage is `58.9%` (`MAE = 156.8 h`).
- **NIFC 2018 crew-mapped spot fires:** Three of four NIFC 2018 incidents reach 100% 6-hour recall on both `T_hat` and `T_low`, whereas on `MILES` (`59` crew-mapped spots), `farguell_2021_polar` reaches `18.64%` via wide spatial blur while `cand_a/b/c` and `sw1_physics_arrival` reach `6.78%` (pooled recall `0.5896` vs. `0.6418`). `SW1PhysicsArrival` cuts pooled NIFC `T_hat` arrival MAE by `-42.6 h` (`186.1 h` vs. `228.7 h`; `T_low` MAE `212.3 h`).
- **Optional gated datasets (not required for current wins, logged for future improvement):**
  1. `NASA Earthdata LAADS VNP14IMG / MOD14 L2 Swath Granules (2020-2023)` (`EARTHDATA_TOKEN`): would supply sub-daily 375 m pixel-level clear-ground/cloud swath masks in place of daily 1 km `MOD14A1/MYD14A1`.
  2. `NASA FIRMS Live NRT API Key (MAP_KEY)` and `SMAP L4 / ECOSTRESS L2 Fuel Moisture` (`EARTHDATA_TOKEN`): would supply direct live fuel moisture and real-time streaming detections beyond ERA5 RH/T VPD and historical archives.

---

## 6. Verification and Reproducibility

- **Unit, behavior, and counterexample tests (`tests/test_sw1_physics_svm_arrival.py`):** 10/10 passing in `2.92 s` (separable RBF parity `<= 1e-11`, multi-root cubic spline extraction, bit-identical zero-IR-leakage test across all models with inverted masks + shifted `ir_times_s` + fake spots, content-fingerprinted LOFO cache isolation across full vs. thinned training fires, conformal interval nesting `T_low <= T_hat <= T_high`, 1-Lipschitz Theorem 1 positive and counterexample checks, wind-reversal anisotropy symmetry, downwind spotting plume alignment, empty/zero-FRP safety, and real Creek Fire full + 75%-thinned smoke tests).
- **Full upstream regression suite (`pytest -q tests/`):** `269 passed, 0 failed`; zero frozen files modified (`git diff --name-status 84a796e`).
