# Experiment 8 Report: Calibrated Probabilistic Spotting Kernel & 4-Baseline Historical Benchmark

- **Protocol:** `results_exp8/PROTOCOL_EXP8_SPOTTING.md` (frozen at `7637ce0`, pre-benchmark Amendment 1 at `7ef4fc2`)
- **Branch:** `exp8-spotting-kernel` (branched from `exp6-pass4-and-certbind` at `0aecd34`)
- **Structured Output:** `results_exp8/exp8_spotting_results.json`
- **Model Scope:** `src/spotting_kernel.py` is **an analytic kernel calibrated to physics models** (pure NumPy, strictly causal `fire_t_s <= t_eval_s`, zero internal front advection). Frozen `src/pass4.py`, `src/pass4_memory.py`, `src/pass4_v3.py`, `data_cache/`, and `results/` were left completely untouched.

> **Scientific Honesty Notice:** All numbers below are **model outputs on reconstructed timing** using retrospective or causal archival inputs, not claims about real-world outcomes for people. This work does **not** claim real-time satellite detection of individual spot fires, causal attribution of any specific historical road blockage to ember spotting, or a validated ignition curve for Korean *Pinus densiflora*.

---

## 1. Executive Summary & Hard Failure Gates

| Hard Failure Gate | Criterion | Verdict | Verified Evidence (Tier 1 unless noted) |
| :--- | :--- | :---: | :--- |
| **Gate (a): Camp Fire False-Block Rate** | Strictly `< 22/23` (`95.7%`) passable roads falsely blocked at `>= 80%` recall (`>= 156/195`) | **PASS** | **`16/23` (`69.6%`, CI `[49.1, 84.4]%`)** cumulative-latching at `±15 min` (`156/195`, `tau* = 0.8706`, median lead `125.0 min` vs. B2 `118.8 min`); **`15/23` (`65.2%`)** point-in-time (`tau = 0.0736`); **`10/23` (`43.5%`)** interval-censored `±15 min` (`tau = 0.1645`); **`15/23` (`65.2%`)** coupled `PASS-4 v3` `CIV` (`13/23 = 56.5%` class-matched). *Caveat: `n = 23` is small; Wilson 95% CIs partially overlap B2's `[79.0, 99.2]%`.* |
| **Gate (b): Hold-Out BSS vs. B2** | `BSS > 0` on hold-out fires (per quantitative hold-out fire and pooled) | **FAIL** *(strict per-fire `B2_MR`)* | **Yeongdeok 2025 vs. `B2_MR`:** `BS_B4 = 0.00268` vs. `BS_B2_MR = 0.00000` → **`BSS = -inf`** (degenerate zero denominator; `B2_MR` missed the `18:00 KST` checkpoint by `2.5 min`, while `B4` assigned soft probability `~0.26` to 2 approaching-fire checkpoints and still scored `4/4` hits, `0/51` false blocks, `ROC = 1.0000`, `PR = 1.0000`). **Passes pooled & other hold-outs:** Yeongdeok vs. Korea `B2_MEASURED` **`BSS = +0.9509`** (`[+0.9311, +0.9905]`); Lahaina 2023 **`BSS = +0.3976`** (`[+0.2390, +0.5339]`); Palisades 2025 (sparse, `n = 12`) **`BSS = +0.2500`** (`[-0.0000, +1.0000]`); pooled quantitative hold-out (Yeongdeok + Lahaina, `n = 230`) **`BSS = +0.3954`** (`[+0.2479, +0.5322]`, equal-fire ratio BSS **`+0.3904`**); pooled all hold-out (`n = 242`) **`BSS = +0.3869`** (`[+0.2389, +0.5108]`). |
| **Gate (c): 1-Core Runtime (43,826 edges)** | `<= 10.0 s` per update on 1 CPU core (`23,158` nodes, `43,826` edges) | **PASS** | Raw `43,826` edge midpoints (no deduplication, peak real `1,983` active sources): **`2.6484` s** median (`2.6822` s max) deterministic; **`5.1573` s** median (`5.2609` s max) with 45-draw uncertainty quantification. Cell-deduplicated (`1,656` cells → edge scatter) with UQ: **`0.2016` s** median. |

---

## 2. Calibrated Parameters (Calibration Fires Only)

Parameters were calibrated strictly on **Camp Fire 2018** (`195` reported blocked, `23` reported passable, strict `500 m / ±60 min` hold-out leaving `784/1,596` fire-arrival points) and **Uiseong-Andong 2025** (`RD1–RD8` restricted strictly to `uiseong_andong_2025` grid cells, excluding Yeongdeok-side Route 30 cells) by minimizing equal-weighted pooled **balanced Brier score** (Protocol §4 + pre-benchmark Amendment 1), subject to the Storey et al. (2020a) single-fire maximum-distance sanity check (`0.3–2.5 km` mean max, `1.0–10.0 km` 95th percentile at `n = 13` spots/fire). **Zero parameters were tuned on any hold-out fire.**

| Model | Calibrated Parameters | Cal. Balanced Brier (Camp / Uiseong) | Storey (2020a) Tail Check (`n = 13` spots) |
| :--- | :--- | :---: | :--- |
| **B4 Primary (Sardoy/ELMFIRE + Schroeder)** | `mu_0 = 5.6` (median `270 m` at `10 m/s, 10 MW/m`), `sigma = 1.05`, `kappa_theta_max = 4.0`, `ember_flux_n0 = 3e-6 m^-2 s^-1` | `0.27773` / `0.50000`* | Mean max `2.01 km`, median `1.51 km`, p90 `3.94 km`, p95 `4.77 km` (Storey 2020a ref: `0.9 km` mean, `3.9 km` p95) |
| **B4 Comparator (Speer Exp. + Schroeder)** | `speer_lambda_b0 = 0.005 s^-1`, `kappa_theta_max = 4.0`, `ember_flux_n0 = 3e-7 m^-2 s^-1` | `0.28804` / `0.50000`* | — |
| **B4 Comparator (Sardoy + Ellis)** | Same geometry as primary, `ember_flux_n0 = 1e-6 m^-2 s^-1` | obj `0.38932` | Same as primary |

*\*On Uiseong-Andong `RD1–RD8`, `B1` permanent raw-disc overlap from coarse `1–2 km` MODIS/AHI discs is already `1.0` on all `114/114` pre-blocking expressway hours from March 24, so `1 - (1 - B1)(1 - P_spot) = 1.0` (balanced Brier `0.50000`). See Section 3 for the standalone active-fire spotting score (`B4_Sardoy_spot_only`), which removes permanent `B1` masking and achieves `BS = 0.31348` (`BSS = +0.6645`).*

**Operating Thresholds (from Camp Fire calibration at `>= 80%` recall = `156/195`):**
- Cumulative-latching `±15 min` (primary cross-fire threshold, exact parity with permanent `B2_MR`): `tau* = 0.8706` (`0.870596`).
- Instantaneous point-in-time: `tau_pt = 0.0736` (`0.073573`).

---

## 3. Four-Baseline Comparison Across All Evaluated Fires (Tier 1)

All probabilistic metrics (Brier, balanced Brier, BSS vs. `B2_MR`, ROC-AUC, PR-AUC, ECE) are evaluated at the **exact single point-in-time `t_obs`** (no label-dependent time-interval extrema). Bootstrap 95% CIs use `B = 1,000` (seed `42`).

### 3.1 Calibration Fires

| Fire (`n_pos / n_neg`) | Baseline / Model | Brier `[95% CI]` | Bal. Brier | BSS vs. `B2_MR` `[95% CI]` | ROC-AUC | PR-AUC | Recall (pt) | False-Block (pt) |
| :--- | :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **Camp Fire 2018** (`195 / 23`, cal) | **B1 (`M0`)** | `0.73394` `[0.6789, 0.7936]` | `0.44861` | `-2.0769` `[-3.1256, -1.4423]` | `0.5514` | `0.9048` | `37/195` (`19.0%`) | `2/23` (`8.7%`) |
| | **B2 (`MR`)** | `0.23853` `[0.1835, 0.2891]` | `0.55518` | `0.0000` | `0.4448` | `0.8842` | `165/195` (`84.6%`)* | `22/23` (`95.7%`) |
| | **B3 (Albini)** | `0.79358` `[0.7385, 0.8486]` | `0.46276` | `-2.3269` `[-3.5000, -1.6499]` | `0.5372` | `0.9020` | `23/195` (`11.8%`) | `1/23` (`4.3%`) |
| | **B4 (Sardoy+Schroeder)** | `0.33930` `[0.2894, 0.3922]` | **`0.27773`** | `-0.4224` `[-0.9097, -0.0939]` | **`0.6650`** | **`0.9339`** | `156/195` (`80.0%`)† | `15/23` (`65.2%`)† |
| | B4 (Speer+Schroeder) | `0.36809` `[0.3201, 0.4213]` | `0.28804` | `-0.5431` `[-1.0802, -0.2045]` | `0.6482` | `0.9342` | `156/195` (`80.0%`)‡ | `15/23` (`65.2%`)‡ |
| | B4 (Sardoy+Ellis) | `0.29874` `[0.2486, 0.3494]` | `0.27863` | `-0.2524` `[-0.6877, +0.0391]` | `0.6659` | `0.9347` | — | — |
| | B4 Coupled `PASS-4 v3` (`CIV`) | `0.27804` `[0.2374, 0.3226]` | `0.25620` | `-0.1656` `[-0.5578, +0.0963]` | `0.6701` | `0.9372` | `118/195` (`60.5%`) at `0.50` | `5/23` (`21.7%`) at `0.50` |
| | B4 Coupled `PASS-4 v3` (`CM`) | `0.26955` `[0.2299, 0.3132]` | **`0.21596`** | `-0.1300` `[-0.5051, +0.1244]` | **`0.7319`** | **`0.9490`** | `118/195` (`60.5%`) at `0.50` | `3/23` (`13.0%`) at `0.50` |
| **Uiseong-Andong 2025** (`8 / 114`, cal) | **B1 / B2 (`MR` & `MEASURED`)** | `0.93443` `[0.8853, 0.9754]` | `0.50000` | `0.0000` | `0.5000` | `0.0656` | `8/8` (`100.0%`) | `114/114` (`100.0%`) |
| | **B3 (Albini)** | `0.31967` `[0.2377, 0.3934]` | `0.28728` | `+0.6579` `[+0.5789, +0.7456]` | `0.7127` | `0.1210` | `6/8` (`75.0%`) | `37/114` (`32.5%`) |
| | **B4 (with perm. `B1`)** | `0.93443` `[0.8853, 0.9754]` | `0.50000` | `0.0000` | `0.5000` | `0.0656` | `8/8` (`100.0%`) | `114/114` (`100.0%`) |
| | B4 (`spot_only`, no perm. `B1`) | **`0.31348`** `[0.2344, 0.3870]` | **`0.28512`** | **`+0.6645`** `[+0.5863, +0.7501]` | **`0.7144`** | **`0.1256`** | — | — |

*\*At `tol = 15 min`, `B2_MR` reproduces the exact frozen reference `170/195` (`87.2%`), `22/23` (`95.7%`), median lead `118.8 min`. †At `tau_pt = 0.0736` (at `tau = 0.50`: `105/195`, `5/23`; cumulative `±15 min` at `tau* = 0.8706`: `156/195`, `16/23`). ‡At `tau_pt = 0.0958`.*

*Note on Camp Fire raw vs. balanced Brier:* Because `89.4%` (`195/218`) of Camp Fire reports are blocked, `B2_MR` gets raw `BS = 0.23853` despite worse-than-random discrimination (`ROC = 0.4448`, `22/23` passable roads falsely blocked). Calibrating `B4` on **balanced Brier** (Protocol §4) cuts balanced Brier in half (`0.55518 → 0.27773`) and raises `ROC-AUC` from `0.4448` to `0.6650` (and `0.7319` coupled class-matched), at the cost of higher raw Brier (`0.33930`) on the positive-heavy sample.

### 3.2 Unseen Hold-Out Fires (Zero Parameter Tuning)

| Fire (`n_pos / n_neg`) | Baseline / Model | Brier `[95% CI]` | Bal. Brier | BSS vs. `B2_MR` `[95% CI]` | ROC-AUC | PR-AUC | Recall (`tau*`) | False-Block (`tau*`) |
| :--- | :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **Yeongdeok 2025** (`4 / 51`, hold-out) | **B1 (raw disc)** | `0.00000` `[0.0000, 0.0000]` | `0.00000` | `0.0000` | `1.0000` | `1.0000` | `4/4` (`100.0%`) | `0/51` (`0.0%`) |
| | **B2 (`MR`)** | `0.00000` `[0.0000, 0.0000]` | `0.00000` | `0.0000` | `1.0000` | `1.0000` | `4/4` (`100.0%`) | `0/51` (`0.0%`) |
| | B2 (`MEASURED`) | `0.05455` `[0.0000, 0.1273]` | `0.02941` | `-inf` | `0.9706` | `0.5714` | `4/4` (`100.0%`) | `3/51` (`5.9%`) |
| | **B3 (Albini)** | `0.03636` `[0.0000, 0.0909]` | `0.01961` | `-inf` | `0.9804` | `0.6667` | `4/4` (`100.0%`) | `2/51` (`3.9%`) |
| | **B4 (Sardoy+Schroeder)** | `0.00268` `[0.0000, 0.0064]` | `0.00145` | **`-inf`** (`+0.9509` vs. `MEASURED`) | **`1.0000`** | **`1.0000`** | **`4/4` (`100.0%`)** | **`0/51` (`0.0%`)** |
| | B4 (`spot_only`, no perm. `B1`) | `0.00948` `[0.0002, 0.0258]` | `0.04818` | `-inf` | `1.0000` | `1.0000` | — | — |
| | B4 (Speer+Schroeder) | `0.00516` `[0.0000, 0.0118]` | `0.00278` | `-inf` | `1.0000` | `1.0000` | — | — |
| | B4 (Sardoy+Ellis) | `0.00897` `[0.0000, 0.0214]` | `0.00484` | `-inf` | `1.0000` | `1.0000` | — | — |
| **Lahaina 2023** (`22 / 153`, hold-out, `500 m / 60 min`) | **B1 (direct)** | `0.12571` `[0.0800, 0.1771]` | `0.46108` | `+0.6615` `[+0.4900, +0.8000]` | `0.5389` | `0.1597` | `2/22` (`9.1%`) | `2/153` (`1.3%`) |
| | **B2 (`MR`)** | `0.37143` `[0.2914, 0.4400]` | `0.34863` | `0.0000` | `0.6514` | `0.1801` | `15/22` (`68.2%`) | `58/153` (`37.9%`) |
| | **B3 (Albini)** | `0.17714` `[0.1200, 0.2343]` | `0.50995` | `+0.5231` `[+0.3272, +0.6819]` | `0.4900` | `0.1241` | `1/22` (`4.5%`) | `10/153` (`6.5%`) |
| | **B4 (Sardoy+Schroeder)** | `0.22373` `[0.1666, 0.2828]` | **`0.31976`** | **`+0.3976`** `[+0.2390, +0.5339]` | `0.6635` | `0.2447` | `8/22` (`36.4%`) | `23/153` (`15.0%`) |
| | B4 (Speer+Schroeder) | `0.13103` `[0.0897, 0.1732]` | `0.32614` | **`+0.6472`** `[+0.5206, +0.7539]` | **`0.6817`** | **`0.2741`** | — | — |
| | B4 (Sardoy+Ellis) | `0.23823` `[0.1796, 0.3030]` | `0.31479` | `+0.3586` `[+0.2058, +0.4954]` | `0.6674` | `0.2521` | — | — |
| | B4 Coupled `PASS-4 v3` | `0.22411` `[0.1672, 0.2831]` | `0.32079` | `+0.3966` `[+0.2379, +0.5329]` | `0.6505` | `0.1998` | `11/22` (`50.0%`) at `0.50` | `32/153` (`20.9%`) at `0.50` |
| **Palisades 2025** (`5 / 7`, sparse hold-out) | **B1 (direct)** | `0.25000` `[0.0000, 0.5000]` | `0.24286` | `+0.2500` `[-1.3667, +1.0000]` | `0.7571` | `0.6167` | `4/5` (`80.0%`) | `2/7` (`28.6%`) |
| | **B2 (`MR`)** | `0.33333` `[0.0833, 0.5833]` | `0.28571` | `0.0000` | `0.7143` | `0.5556` | `5/5` (`100.0%`) | `4/7` (`57.1%`) |
| | **B3 (Albini)** | `0.25000` `[0.0000, 0.5000]` | `0.21429` | `+0.2500` `[+0.0000, +1.0000]` | `0.7857` | `0.6250` | `5/5` (`100.0%`) | `3/7` (`42.9%`) |
| | **B4 (Sardoy+Schroeder)** | `0.25000` `[0.0000, 0.5000]` | `0.21429` | **`+0.2500`** `[-0.0000, +1.0000]` | `0.7429` | `0.5821` | `5/5` (`100.0%`) | `3/7` (`42.9%`) |
| | B4 (Speer+Schroeder) | `0.24913` `[0.0003, 0.4991]` | `0.21359` | `+0.2526` `[-0.0017, +0.9983]` | `0.8000` | `0.6583` | — | — |
| **Uljin-Samcheok 2022** | — | — | — | — | — | — | **Road log missing** | **See Section 6 (FSS)** |

*Pooled hold-out (Yeongdeok + Lahaina, `n = 230`):* `B4_Sardoy` `BS = 0.17087` vs. `B2_MR` `0.28261` → **`BSS = +0.3954`** (report-bootstrap 95% CI `[+0.2479, +0.5322]`, equal-fire ratio-of-means BSS **`+0.3904`**, fire-cluster bootstrap 95% CI `[+0.3904, +0.3976]` with `252` of `1,000` draws having `B2_MR` denominator `0`, `ROC = 0.7444`, `PR = 0.3740`). `B4_Speer` achieves `BS = 0.10093`, **`BSS = +0.6429`** (`[+0.5063, +0.7559]`, `ROC = 0.7578`, `PR = 0.4109`).

*Honest Lahaina diagnosis:* On Lahaina, `B1` (`BS = 0.12571`, `2/22` hits) and `B3` (`BS = 0.17714`, `1/22` hits) show lower *raw* Brier than `B4_Sardoy` (`0.22373`) strictly because `87.4%` (`153/175`) of checkpoints are negative (predicting mostly zeros achieves `BS ≈ 0.126` while missing `91%–95%` of blockages). `B4_Sardoy` and `B4_Speer` beat `B1`, `B2_MR`, and `B3` on **balanced Brier**, **ROC-AUC**, and **PR-AUC**. Note also that `B4_Sardoy` over-predicted in the `[0.8, 1.0]` bin on Lahaina (`mean_p = 0.9694` vs. empirical `0.2353`, `n = 34`) due to the base-rate shift from Camp Fire (`89.4%` positive) to Lahaina pre-blocking checkpoints (`12.6%` positive); `B4_Speer` calibrated much more tightly on Lahaina (`ECE = 0.1079` vs. `0.2136`). Under Lahaina's compact `250 m / ±30 min` hold-out sensitivity (`97/168` fire points kept instead of `40/168`), `B4_Sardoy` reaches `18/22` (`81.8%`) recall with `51/153` (`33.3%`) false blocks (`ROC = 0.7917`, `BSS = +0.2272`) vs. `B2_MR`'s `20/22` and `81/153` (`52.9%`). Under the `2.5×` Hurricane Dora gust sensitivity (`500 m / 60 min`), `B4_Sardoy` recall rises `8/22 → 12/22` (`54.5%`) with `31/153` (`20.3%`) false blocks (`BSS = +0.3211`, `ROC = 0.6736`).

---

## 4. Tier 1 vs. Tier 2 (Forecast-Stacking Degradation)

Tier 2 issues a causal kinematic wind-ellipse front (`src/pass4_v3.propagate_fire_front_upstream`, `60-min` lead, using only observations with `t_s <= t_eval - 3600 s` and shifting `B1` strictly back to `t_eval - 3600 s`) and feeds it into the identical frozen `B4` kernel. *(Not an agency spread forecast; missing hourly NIFoS/WRF-SFIRE/`c651` archives are logged in `NEEDS.md`.)*

| Fire | Tier 1 BS / Bal. BS | Tier 2 (60 m) BS / Bal. BS | Tier 1 → Tier 2 Recall (`tau*`) | Tier 1 → Tier 2 ROC-AUC |
| :--- | :---: | :---: | :---: | :---: |
| **Camp Fire 2018** | `0.33930` / `0.27773` | `0.35723` / `0.35088` (`+0.0732` bal.) | `79/195` (T1; T2 scored via BS/ROC) | `0.6650 → 0.5707` (`-0.0943`) |
| **Yeongdeok 2025** | `0.00268` / `0.00145` | `0.03484` / `0.23955` (`+0.2381` bal.) | `4/4 → 2/4` (`-50.0 pp`) | `1.0000 → 1.0000` |
| **Lahaina 2023** | `0.22373` / `0.31976` | `0.11629`* / `0.43198` (`+0.1122` bal.) | `8/22 → 2/22` (`-27.3 pp`) | `0.6635 → 0.6936` |
| **Palisades 2025** | `0.25000` / `0.21429` | `0.16667`* / `0.17143` | `5/5 → 4/5` (`-20.0 pp`) | `0.7429 → 0.8286` |

*\*Raw Brier falls on negative-heavy Lahaina (`87.4%` negative) because 60-min forecast lag suppresses alerts (`FB 23/153 → 1/153`), while recall drops sharply (`8/22 → 2/22`) and balanced Brier degrades by `+0.1122`.*

---

## 5. Lead Times, Burnover Recall, Tolerance Sensitivity & Reliability

### 5.1 Camp Fire 2018 Tolerance Sensitivity (`5, 15, 30, 60 min`) & Lead Time

| Tolerance | `B1 (M0)` Hits / FB | `B2 (MR)` Hits / FB | `B4` Cum. (`tau* = 0.871`) Hits / FB | `B4` Cum. Med. Lead (IQR) | `B4` IC (`tau*`) Hits / FB at `t` |
| :---: | :---: | :---: | :---: | :---: | :---: |
| `5 min` | `37/195` / `2/23` | `165/195` / `22/23` | `155/195` / `16/23` | `125.0 min` (`213.8`) | `84/195` / `3/23` |
| **`15 min`** | `37/195` / `2/23` | `170/195` / `22/23` | **`156/195` / `16/23`** | **`125.0 min` (`213.8`)** | `90/195` / `3/23` |
| `30 min` | `37/195` / `2/23` | `177/195` / `22/23` | `157/195` / `16/23` | `125.0 min` (`213.8`) | `110/195` / `3/23` |
| `60 min` | `37/195` / `2/23` | `186/195` / `20/23` | `160/195` / `15/23` | `125.0 min` (`213.8`) | `136/195` / `3/23` |

*Other fire lead times (median [IQR], `B4` at `tau*` vs. `B2_MR`):* Yeongdeok `51.0 [13.0]` min vs. `58.5 [14.9]` min; Lahaina `74.0 [121.5]` min (`n = 15`) vs. `105.8 [212.7]` min (`n = 22`); Palisades `107.0 [14.0]` min vs. `108.0 [9.3]` min.

*Camp Fire `FMC_dead` sensitivity:* `3%` (`BS = 0.30848`, `ROC = 0.6657`, `15/23` FB at 80% recall), `5%` (`0.33930`, `0.6650`, `15/23`), `8%` (`0.39126`, `0.6680`, `15/23`).

### 5.2 Burnover & Entrapment Recall
- **Camp Fire 2018 (`23` NIST TN 2252 sites, per-site `500 m / ±60 min` hold-out):** `B4` coupled `PASS-4 v3` (`tau = 0.50`) catches **`20/23`** at `t0` and **`18/23`** at `t0 - 30 min`; standalone `B4` (`tau* = 0.871`) catches `16/23` at `t0`, `11/23` at `t0 - 30 min`, `9/23` at `t0 - 60 min` (vs. `B1_M0` `9/23`, `B2_MR` `16/23` blocked / `21/23` blocked-or-unsafe at `t0`, `B3_Albini` `6/23`).
- **Lahaina 2023 (`1` burnover + `3` entrapments = `4`):** `B1` `1/4`, `B2_MR` `2/4`, `B3` `0/4`, `B4` (`tau*`) `1/4` (`2/4` under `2.5×` gust, `3/4` under `250 m` hold-out), `B4` coupled `PASS-4 v3` (`0.50`) **`2/4`** (`4/4` under `250 m` hold-out).
- **Palisades 2025 (`1` burnover + `3` entrapments = `4`):** `B1` `3/4`, `B2_MR` `4/4`, `B3` `4/4`, `B4` (`tau*`) `4/4`, `B4` coupled `PASS-4 v3` `4/4`.

### 5.3 PASS-4 v3 Coupling Monotonicity & Korean Pine Uncertainty Band
- **Exact `CIV <= VAN <= ENG` violations:** **`0/218`** (Camp Fire), **`0/175`** (Lahaina), **`0/12`** (Palisades), plus `0/150` randomized trials in `pytest`.
- **Korean *Pinus densiflora* explicit uncertainty band (`[0.45, 1.60]` multiplier, `is_validated = False`):** On Camp Fire, median `q95 - q05` width is `0.3670`. On Yeongdeok hold-out, `RD9` spans `[0.1095, 0.7777]` (nominal `0.3886`) and `RD10` spans `[0.8451, 1.0000]` (nominal `0.9997`), crossing the `0.50` decision threshold on `RD9` and flagging **human review** automatically.

### 5.4 5-Bin Reliability Diagrams (`B4_Sardoy_Schroeder`)

| Bin | Camp Fire (`n`, mean `p`, emp.) | Pooled Hold-Out `YD+LAH` (`n`, mean `p`, emp.) |
| :---: | :---: | :---: |
| `[0.0, 0.2)` | `71`, `0.0591`, `0.8169` | `170`, `0.0144`, `0.0529` |
| `[0.2, 0.4)` | `27`, `0.3001`, `0.9259` | `8`, `0.2894`, `0.0000` |
| `[0.4, 0.6)` | `22`, `0.5106`, `0.7727` | `6`, `0.4831`, `0.5000` |
| `[0.6, 0.8)` | `13`, `0.7043`, `1.0000` | `8`, `0.7348`, `0.2500` |
| `[0.8, 1.0]` | `85`, `0.9878`, `0.9647` | `38`, `0.9726`, `0.3158` |

---

## 6. Spatial Fractions Skill Score (FSS) at 375 m, 1 km, and 2 km

Evaluated on newly burned cells over 3-h intervals (`1×1 = 375 m`, `3×3 = 1,125 m ≈ 1 km`, `5×5 = 1,875 m ≈ 2 km`):

| Fire (intervals) | `B1` (`375 / 1125 / 1875 m`) | `B2` (`375 / 1125 / 1875 m`) | `B3` Albini (`375 / 1125 / 1875 m`) | `B4` prob (`375 / 1125 / 1875 m`) | `B4` bin `tau*` (`375 / 1125 / 1875 m`) |
| :--- | :---: | :---: | :---: | :---: | :---: |
| **Camp Fire 2018** (`5`, cal) | `0.054 / 0.092 / 0.126` | `0.235 / 0.254 / 0.266` | `0.070 / 0.113 / 0.147` | **`0.310 / 0.378 / 0.435`** | `0.200 / 0.278 / 0.350` |
| **Uiseong-Andong 2025** (`5`, cal) | `0.071 / 0.077 / 0.080` | `0.062 / 0.065 / 0.066` | `0.038 / 0.050 / 0.056` | `0.042 / 0.058 / 0.067` | `0.038 / 0.052 / 0.061` |
| **Yeongdeok 2025** (`5`, hold-out) | `0.163 / 0.187 / 0.201` | `0.070 / 0.072 / 0.073` | `0.113 / 0.138 / 0.154` | `0.104 / 0.130 / 0.156` | `0.077 / 0.106 / 0.133` |
| **Uljin-Samcheok 2022** (`6`, hold-out, VIIRS-only FSS) | `0.169 / 0.192 / 0.198` | `0.065 / 0.070 / 0.072` | **`0.273 / 0.340 / 0.356`** | `0.177 / 0.190 / 0.193` | `0.203 / 0.238 / 0.248` |

---

## 7. Single-Core Runtime Benchmark (Uiseong-Andong Graph)

Measured in an isolated subprocess with `OMP/OPENBLAS/MKL/VECLIB/NUMEXPR_NUM_THREADS=1` on `uiseong_andong_2025/graph.json` (`23,158` nodes, `43,826` directed edges, `1,656` unique 375 m road cells) at the peak real 1-h active-source snapshot (`1,983` active sources in `fire_discs.json`), plus a synthetic `1,000`-source test:

| Workload | Median (s) | Max (s) | Gate (`<= 10.0 s`) |
| :--- | :---: | :---: | :---: |
| Sardoy raw `43,826` edges, peak real `1,983` sources (det.) | **`2.6484`** | `2.6822` | **PASS** |
| Sardoy raw `43,826` edges, peak real `1,983` sources (45-draw UQ) | **`5.1573`** | `5.2609` | **PASS** |
| Sardoy cell-deduplicated (`1,656` cells → scatter, UQ) | **`0.2016`** | `0.2031` | **PASS** |
| Speer raw `43,826` edges, peak real `1,983` sources (det.) | **`2.6929`** | `2.7476` | **PASS** |
| Sardoy raw `43,826` edges, `1,000` synthetic sources (det. / UQ) | `1.2700` / `2.3126` | — | **PASS** |

---

## 8. Key Limitations & Missing Datasets (`NEEDS.md`)
1. **Uljin-Samcheok 2022 road-blockage log missing:** Route 7 and Donghae Expressway timestamped blockage logs are not on disk (only spatial FSS on `KFS_02_pswt_ok_toa.tif` was run).
2. **Explicit passable-road reports missing on hold-out fires:** Only Camp Fire 2018 has explicit paired `ROAD_PASSABLE` rows (`n = 23`); Yeongdeok, Lahaina, and Palisades rely on deduplicated pre-blocking open checkpoints (`30–60 min` prior to earliest reported blockage).
3. **Missing local station RH, temperature, LFM, and gusts** on Camp, Lahaina, Palisades, and Uljin (ERA5/Open-Meteo 10-m wind underestimates Jarbo Gap, Hurricane Dora, and Santa Ana gusts).
4. **Poisson independence limitation:** `1 - exp(-N_c p_c)` underestimates ignition probability under tandem/clustered ember showers (Tian et al. 2025, `10.1071/WF24133`).
5. **Unvalidated Korean *Pinus densiflora* ignition curve** and paywalled primary PDFs (`Sardoy 2008`, `Ellis 2015`, `Speer et al. 2026`, `Tian et al. 2025`) — exact coefficients tagged `UNSOURCED` in `src/spotting_kernel.py` and tracked in `NEEDS.md`.
6. **Base-rate shift between calibration and hold-out:** Balancing Camp Fire (`89.4%` positive) during calibration improved discrimination (`ROC-AUC`) and balanced Brier across all fires, but caused `B4_Sardoy` to over-predict probabilities in the `[0.8, 1.0]` bin on Lahaina (`12.6%` positive); `B4_Speer` (`BSS = +0.6472`, `ECE = 0.1079`) handled that shift more cleanly.
