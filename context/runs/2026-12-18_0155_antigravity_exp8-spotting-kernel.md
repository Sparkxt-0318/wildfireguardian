# Run Record: Experiment 8 — Calibrated Probabilistic Spotting Kernel & 4-Baseline Historical Benchmark

- **Date/Time (KST):** 2026-12-18 01:55
- **Agent & Model:** `antigravity` (`Gemini`)
- **Commit(s):** `7637ce0` (frozen protocol `results_exp8/PROTOCOL_EXP8_SPOTTING.md`), `7ef4fc2` (pre-benchmark Amendment 1, `src/spotting_kernel.py`, `tests/test_spotting_kernel.py`), plus benchmark, report, and handoff commit on `exp8-spotting-kernel` (branched from `exp6-pass4-and-certbind` at `0aecd34`)
- **Status:** `completed`

## 1. Goal
Build and benchmark a strictly causal, vectorized, pure-NumPy probabilistic wildfire spotting kernel (`src/spotting_kernel.py`) with chain-of-models factorisation (Sardoy 2008 / ELMFIRE lognormal primary, Speer, Quaife & Sun 2026 exponential survival comparator, Schroeder 1969 / Ellis 2015 ignition probability, strict binary LFM receptivity mask, uncertainty quantiles, and PASS-4 v3 coupling), calibrate it strictly on Camp Fire 2018 + Uiseong-Andong 2025, evaluate head-to-head against B1/B2/B3 across calibration and unseen hold-out fires (Tier 1 & Tier 2), verify all 3 hard failure gates, and open a PR against `research/coupled-defense-2026-11-30` without touching frozen files or disturbing the main working tree (`exp7-radiant-heat-g4`).

## 2. What Was Tried & Audited Results
All reported numbers are **model outputs on reconstructed timing** using **an analytic kernel calibrated to physics models** (no claims about real-world outcomes, real-time satellite detection of individual spot fires, causal attribution of specific road blockages to spotting, or a validated Korean *Pinus densiflora* ignition curve). Full tables are in `results_exp8/EXP8_SPOTTING_REPORT.md` and `results_exp8/exp8_spotting_results.json`.

- **Frozen Protocol & Pre-Benchmark Amendment (`7637ce0`, `7ef4fc2`):** Committed `results_exp8/PROTOCOL_EXP8_SPOTTING.md` prior to implementing solver code. Added pre-benchmark Amendment 1 extending `ember_flux_n0` down to `1e-11..1e-5 m^-2 s^-1` after unit-test dimensional verification (`A_s * dt = 375^2 * 3600 = 5.06e8 m^2 s`) prior to writing or running any benchmark.
- **Calibration (Camp Fire 2018 + Uiseong-Andong 2025 west `RD1–RD8` only; zero hold-out tuning):**
  - Primary Sardoy/ELMFIRE + Schroeder: `mu_0 = 5.6` (median `270 m` at `10 m/s, 10 MW/m`), `sigma = 1.05`, `kappa_theta_max = 4.0`, `ember_flux_n0 = 3e-6 m^-2 s^-1` (Camp balanced Brier `0.27773` vs. B2 `0.55518`; Storey 2020a sanity check `mean max = 2.01 km`, `p95 = 4.77 km` at `n = 13` spots).
  - Speer exponential comparator: `speer_lambda_b0 = 0.005 s^-1`, `kappa_theta_max = 4.0`, `ember_flux_n0 = 3e-7 m^-2 s^-1`.
  - Ellis comparator: `ember_flux_n0 = 1e-6 m^-2 s^-1`.
  - Camp Fire operating threshold at `>= 80%` recall (`156/195`): `tau* = 0.8706` (cumulative-latching `±15 min`), `tau_pt = 0.0736` (point-in-time).
- **Hard Failure Gates:**
  - **Gate (a) — `PASS`:** Camp Fire passable-road false-block rate at `>= 80%` recall (`156/195`) is strictly lower than B2 `MR`'s `22/23` (`95.7%`, `[79.0, 99.2]%`): **`16/23` (`69.6%`, `[49.1, 84.4]%`)** cumulative `±15 min` (median lead `125.0 min`, IQR `213.8 min`, vs. B2 `118.8 min`), **`15/23` (`65.2%`)** point-in-time, **`10/23` (`43.5%`)** interval-censored `±15 min`, and **`15/23` (`65.2%`)** coupled `PASS-4 v3` `CIV` (`13/23 = 56.5%` class-matched). Note partial Wilson CI overlap due to small `n = 23`.
  - **Gate (b) — `FAIL` (strict per-fire `B2_MR`):** On unseen **Yeongdeok 2025** (`RD9–RD12`, `4/51`), `B2_MR` achieved `BS = 0.00000` (missing the `18:00 KST` hourly checkpoint by `2.5 min`), making `BSS = 1 - 0.00268 / 0.00000 = -inf` (degenerate zero denominator), even though `B4` tied `B2_MR` on `4/4` hits, `0/51` false blocks, `ROC-AUC = 1.0000`, `PR-AUC = 1.0000`, and achieved **`BSS = +0.9509`** (`[+0.9311, +0.9905]`) vs. Korea-specific `B2_MEASURED` (`BS = 0.05455`, `3/51` FB). Positive BSS holds on **Lahaina 2023** (`BSS = +0.3976`, `[+0.2390, +0.5339]`; Speer **`+0.6472`**), **Palisades 2025** sparse (`BSS = +0.2500`, `n = 12`), **pooled quantitative hold-out** `YD+LAH` (`n = 230`, **`BSS = +0.3954`**, `[+0.2479, +0.5322]`, equal-fire ratio BSS **`+0.3904`**), and **pooled all hold-out** (`n = 242`, **`BSS = +0.3869`**).
  - **Gate (c) — `PASS`:** 1-core runtime (`OMP/OPENBLAS/MKL/VECLIB/NUMEXPR_NUM_THREADS=1`) on the real `uiseong_andong_2025/graph.json` (`23,158` nodes, `43,826` edges) at peak real `1,983` active sources: **`2.6484 s` median** (`2.6822 s` max) raw deterministic, **`5.1573 s` median** (`5.2609 s` max) raw with 45-draw UQ, and **`0.2016 s` median** cell-deduplicated (`1,656` cells → scatter) with UQ.
- **Coupling & Burnover Recall:** `0` `CIV <= VAN <= ENG` monotonicity violations across all `218` Camp Fire, `175` Lahaina, and `12` Palisades evaluations (plus `150` randomized unit-test trials). Coupled `PASS-4 v3 × B4` (`tau = 0.50`) catches `20/23` Camp Fire burnovers at `t0` (`18/23` at `t0 - 30 min`).
- **Tier 2 (60-min causal kinematic wind-ellipse forecast -> Observation):** Recall and balanced Brier degraded markedly relative to Tier 1: Camp Fire `ROC 0.6650 -> 0.5707`, `balBS 0.27773 -> 0.35088`; Yeongdeok recall `4/4 -> 2/4`, `balBS 0.00145 -> 0.23955`; Lahaina recall `8/22 -> 2/22`, `balBS 0.31976 -> 0.43198`.
- **Unit & Regression Tests:** `48/48` `pytest` passing across `tests/test_spotting_kernel.py` (`15`), `tests/test_pass4_v2.py` (`23`), and `tests/test_pass4_v3.py` (`10`).

## 3. What Failed / Was Rejected (Preserve Dead Ends!)
- **Initial `ember_flux_n0` scale (`1e-4..1e-2`):** Saturated `P_spot = 1.0` on a single 375 m cell because `A_s * dt = 5.06e8 m^2 s`; caught in unit tests and fixed via pre-benchmark Amendment 1 (`1e-11..1e-5`).
- **Strict per-fire `Gate (b)` on Yeongdeok vs. `B2_MR`:** `BS_B2_MR = 0.0` produced `-inf` BSS (zero denominator); preserved honestly as `FAIL` rather than re-defining the gate post hoc.
- **OR-ing permanent `B1` on Uiseong-Andong `RD1–RD8`:** Coarse `1–2 km` MODIS/AHI discs from March 24 keep `B1 = 1.0` on all `114/114` pre-blocking expressway hours (`BS = 0.93443`), completely masking `P_spot` in `1 - (1 - B1)(1 - P_spot)`. Active-fire `B4_Sardoy_spot_only` without permanent `B1` drops `BS` to `0.31348` (`BSS = +0.6645`, `ROC = 0.7144`).
- **Base-rate shift (Camp `89.4%` pos -> Lahaina `12.6%` pos):** `B4_Sardoy` calibrated on balanced Brier over-predicted `[0.8, 1.0]` on Lahaina (`mean_p = 0.9694` vs. empirical `0.2353`, `ECE = 0.2136`); `B4_Speer` transferred much more cleanly (`BSS = +0.6472`, `ECE = 0.1079`). On raw Brier alone, `B1` (`0.12571`) beats `B4_Sardoy` (`0.22373`) on Lahaina simply by missing `20/22` blockages.
- **Missing Uljin-Samcheok 2022 road-blockage log & station weather:** Route 7 / Donghae Expressway timestamped blockage log is absent from disk (only spatial FSS on `KFS_02_pswt_ok_toa.tif` was evaluated), along with local RH/temp/LFM/gusts on US fires and Uljin, continuous hourly agency forecasts for Tier 2, and paywalled PDFs (`Sardoy 2008`, `Ellis 2015`, `Speer et al. 2026`, `Tian et al. 2025`). All logged in `NEEDS.md`.

## 4. Files Created / Modified
- `results_exp8/PROTOCOL_EXP8_SPOTTING.md` (frozen protocol + pre-benchmark Amendment 1)
- `src/spotting_kernel.py` (pure-NumPy vectorized spotting kernel + PASS-4 v3 coupling)
- `tests/test_spotting_kernel.py` (15 unit, invariance, tail, coupling, and 1-core runtime tests)
- `scripts/run_exp8_spotting_benchmark.py` (4-baseline Tier 1/Tier 2 benchmark, FSS, and 1-core runtime harness)
- `results_exp8/exp8_spotting_results.json` & `results_exp8/EXP8_SPOTTING_REPORT.md`
- `NEEDS.md` (Section 4: missing Exp 8 datasets, weather, forecasts, and paywalled PDFs)
- `context/runs/2026-12-18_0155_antigravity_exp8-spotting-kernel.md`, `context/IDEAS_AND_TRIALS.md`, `PROJECT_MASTER_CONTEXT.md` (auto-synced run index)
- *Untouched:* `src/pass4.py`, `src/pass4_memory.py`, `src/pass4_v3.py`, `data_cache/`, `results/`, commit `e2fcc20`, main working tree (`exp7-radiant-heat-g4`), and all parallel worktrees.

## 5. Open Questions & Recommended Next Step
1. Acquire the verified **Uljin-Samcheok 2022** Route 7 & Donghae Expressway blockage CSV/JSON and **local RAWS/KMA RH/temp/gust** records listed in `NEEDS.md` Section 4.
2. Replace `1 - (1 - B1)(1 - P_spot)` permanent `B1` masking on coarse-disc Korean expressways with direct **PASS-4 v3 burnout-aware coupling** (`p_passable_v3 * (1 - P_spot)`), and investigate why **Speer exponential** outperformed Sardoy lognormal under the Camp → Lahaina base-rate shift (`BSS +0.6472` vs. `+0.3976`).
3. Apply **prior-odds / prevalence recalibration** (or train on multi-fire incidence-matched samples) before using `B4` probabilities directly as calibrated operational thresholds.
