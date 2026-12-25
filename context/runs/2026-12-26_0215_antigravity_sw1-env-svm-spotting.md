# Run Record: Sub-Swarm 1 Physics-Informed Wildfire Arrival Reconstruction and Sparse-Data Spot-Fire Mapping

- **Date/Time (KST):** 2026-12-26 02:15
- **Agent & Model:** `antigravity`
- **Commit(s):** `3bbd99a..9309bc9` on `campaign27/sw1-env-svm-spotting` (rebased cleanly onto `campaign27/sw3-math-flow-milp` @ `ba3d984`)
- **Status:** `completed`

## 1. Goal
Beat Farguell et al. (2021, Remote Sensing 13(11), 2203) out-of-sample across 10 real multi-state US wildfires, crack sparse-data detached spot-fire arrival mapping, and calibrate leak-free asymmetric split-conformal bounds (`[T_low, T_high]`) with monotone 1-Lipschitz propagation into downstream leave-by deadlines.

## 2. What Was Tried & Audited Results
All outputs are model outputs on reconstructed fire timing from 100% real public satellite, weather, terrain, and airborne-IR archives (`data_sw1_env_svm/data_manifest.json`, `0` machine-local paths, `0` SHA-256 mismatches, `0` synthetic inputs). Frozen benchmark (`scripts/bench_sw1_arrival_svm.py`, 10 real US NIROPS fires, 716 IR perimeters, 855 detached spot islands >= 300 m, 486 >= 1 km, 782,697 UTM 250 m cells, 549,046 polar + 96,836 GOES detections, `0` errors / `0` NaNs):
- **Main 10-fire strict LOFO (`all_10`, `full` regime):** `SW1PhysicsArrival` (`T_hat`) achieved Sorensen **`SC = 0.8833`** (`[0.866, 0.901]`), **`POD = 0.9184`**, **`FAR = 0.1418`**, **`APE = 10.87%`**, **`MPE = 4.61%`**, and `IvMAE = 123.3 h`, beating all five Farguell (2021) published targets (`SC > 0.82`, `POD >= 0.86`, `FAR < 0.21`, `APE < 12%`, `MPE < 5%`), unclamped per-fire CV `farguell_2021_polar` (`SC = 0.7529`, `FAR = 0.3611`, `APE = 83.88%`, `MPE = 29.28%`), and the fair 9-fire LOFO 3D RBF-SVM comparator `farguell_2021_fair_lofo` (`SC = 0.7896`, `POD = 0.8322`, `FAR = 0.2269`, `APE = 23.15%`, `MPE = 7.35%`, `IvMAE = 279.1 h`).
- **Cohort & Temporal OOS splits:**
  - `farguell_2020_ca_5` (Creek, August, North, SQF, Red Salmon): `SC = 0.9051`, `POD = 0.9367`, `FAR = 0.1205`, `APE = 8.57%`, `MPE = 3.39%`.
  - `heldout_oos_5` (Cameron Peak CO, Dixie CA, Cedar Creek OR, Hermits Peak NM, Wapiti ID): `SC = 0.8616`, `POD = 0.9000`, `FAR = 0.1631`, while honestly exceeding Farguell 2020 CA `12%/5%` thresholds on `APE = 13.17%` and `MPE = 5.83%` (still beating `farguell_2021_fair_lofo` `SC = 0.7739`, `APE = 29.65%`).
  - `temporal_oos_2020_to_2021_2024`: `SC = 0.8597`, `POD = 0.8942`, `FAR = 0.1601`, `MPE = 4.43%`, `APE = 13.04%`.
- **Sparse-detection resilience (`sparse_75`, 75% dropped):** `T_hat` retained `SC = 0.8644`, `POD = 0.8702`, `FAR = 0.1288`, `APE = 10.41%`, `MPE = 5.82%`, `IvMAE = 126.6 h` (vs. `farguell_2021_fair_lofo` `SC = 0.7937`, `APE = 25.38%`, `IvMAE = 271.1 h`).
- **Out-of-fold inner-LOFO (CV+) unconditioned conformal bounds (`[T_low, T_high]`):** Mean cell-level `T_low <= t_hi_IR` coverage **`92.40%`** (`8/10` fires `>= 85%`), `[T_low, T_high]` intersection **`81.77%`**, `T_low` `SpPOD 300m = 0.758`, `Sp1k = 0.732`, `SpMAE = 139.0 h` (tighter than `farguell_2021_polar` `150.6 h` and `farguell_2021_fair_lofo` `318.5 h`), Creek WRF-SFIRE `t_low` coverage `72.0%`.
- **Downstream leave-by propagation:** `0 / 400` unsafe overestimates vs. `T_hat` on Creek `20x20` lattice (`lipschitz_1_holds = True`) and **`0 / 7,110`** unsafe overestimates vs. `T_hat` on the real `data_exp14/glass_2020/graph.json` OSM road graph (`109 / 7,110` vs. NIROPS IR with `0` false-unblocked; `305 / 7,110` vs. Creek WRF-SFIRE with `0` false-unblocked).
- **Retrospective vs. strictly causal (`t <= t_record_s`) ground events & Korea transfer:** On Creek `CRK_E01..E03`, retrospective `T_low` gives `+33.0 to +66.5 h` whereas strictly causal `predict_causal` gives **`0/3`** early detections (honest separation of reconstruction vs. online forecasting). On Korea Uiseong 2025 zero-shot transfer, `SC = 0.7872` (vs. `0.7112` fair LOFO / `0.4413` polar) and strictly causal `predict_causal` (`t <= t_ev`) captures **`3/3`** Yeongdeok coastal entrapments early (`T_hat`: `+4.17, +4.08, +1.02 h`; `T_low`: `+65.10, +60.46, +52.92 h`).
- **Apples-to-apples 1-core latency (`creek_2020`, fixed hyperparameters, `N = 5`):** `0.442 s` (`[0.433, 0.444] s`), `6.7x` faster than fixed-hyperparameter Farguell Polar (`2.974 s`) and `7.3x` faster than `farguell_2021_fair_lofo` (`3.215 s`), and `8.3x-8.4x` faster end-to-end (`60.36 s` vs. `498.64-508.03 s`).
- **5-Way LOFO ablations (`sw1_ablation_summary.json`):** Geodesic closing is the dominant lever (`full SC 0.883 -> 0.796`, `sparse_75 SC 0.864 -> 0.510`); spotting lifts `Sp1k` `+68%` (`0.168 -> 0.282`); MODIS gating cuts `MPE` `5.10% -> 4.61%`; anisotropic Eikonal cuts full `APE`/`MPE` (`11.46 -> 10.87%`, `5.13 -> 4.61%`) while isotropic slightly edges `sparse_75 SC` (`0.870 vs 0.864`).
- **Adversarial Interrogation & Fix Round 1 (`9309bc9`):** Resolved all 7 `/pstack:interrogate` findings (causal `predict_causal` separation, unclamped `FarguellSVM2021` + fair 9-fire LOFO comparator + fixed-hyperparam latency, `+inf -> finite` 1-Lipschitz matched-support + real 7,110-node OSM road graph check, out-of-fold inner-LOFO unconditioned conformal calibration, upfront `heldout_oos_5` & fixed-constant disclosure, vendored `creek_ground_events.csv` + 0 local paths, `NaN` sanitization + small-grid padding + live `spot_low_thresh` + SHA-256 fingerprint). `13/13` SW1 unit tests PASS.

## 3. What Failed / Was Rejected (Preserve Dead Ends!)
- **Arena Candidate A (`cand_a_piek_svm`):** Smooth RBF boundaries still caused outer-rim `FAR = 0.335` and `MPE = 68.38%`.
- **Arena Candidate B (`cand_b_jump_rkhs`):** Unconstrained static-ROS multi-source Dijkstra let Day-1 fire pixels overrun Day-30 interiors (`APE = 861.8%`, `IvMAE = 557.1 h`).
- **Arena Candidate C (`cand_c_conformal`):** Unnormalized occupancy threshold collapsed under `sparse_75` (`SC = 0.642`, `POD = 0.515`) and erased small spot islands (`SpPOD = 0.268`).
- **Dead `enable_modis_clear` flag and conditioned-only conformal scoring:** Removed dead no-op `enable_modis_clear` parameter and replaced conditioned-on-detected residual calibration (`6/10` unconditioned fire coverage) with out-of-fold inner-LOFO unconditioned scoring over all IR-burned cells (`8/10` fires `>= 85%`, `92.40%` cell coverage).

## 4. Files Created / Modified
- `src/sw1_physics_svm_arrival.py`, `src/sw1_physics_ops.py`, `src/sw1_cand_a_piek_svm.py`, `src/sw1_cand_b_jump_rkhs.py`, `src/sw1_cand_c_conformal.py`
- `scripts/fetch_sw1_real_data.py`, `scripts/bench_sw1_arrival_svm.py`, `tests/test_sw1_physics_svm_arrival.py`
- `data_sw1_env_svm/data_manifest.json`, `data_sw1_env_svm/nifc_2018_spot_fires.json`, `data_sw1_env_svm/creek_ground_events.csv`
- `results_sw1_env_svm/SW1_REPORT.md`, `results_sw1_env_svm/sw1_benchmark_summary.json`, `results_sw1_env_svm/sw1_ablation_summary.json`, `results_sw1_env_svm/arena_3candidates.json`, `results_sw1_env_svm/baseline_farguell.json`

## 5. Open Questions & Recommended Next Step
Run full hardened `scripts/wfg_campaign_gate.py` (Gates G0 through G5) on the rebased HEAD before pushing and opening ready stacked PR 5 off PR 250 (`campaign27/sw3-math-flow-milp`). Gated keys recommended to operator: `NASA_EARTHDATA_TOKEN` (`VNP14IMG`/`MOD14` 375 m swath clear masks, SMAP L4 / ECOSTRESS L2 fuel moisture) and `FIRMS_MAP_KEY`.
