# 48-Hour GIScience 2027 Environmental-Mapping Diagnostic — GO / KILL Scorecard

- **Branch:** `giscience-env-mapping-diagnostics` (branched cleanly off `84a796e`, `exp18-adaptive-multiepoch-cartography`)
- **Scope & Integrity Guardrails:** Strictly analytical, real-data-only, zero retuning, zero synthetic data, zero modifications to `main`, `src/`, or any `results_exp*` directory.
- **Model-Output Framing Notice:** All road-passability, leave-by, escape-margin shrinkage, queue, simulated-entrapment, corridor-ordering, and assisted-rescue figures evaluated here are strictly **model outputs on reconstructed fire timing and archival telemetry in simulated scenarios**. They do not represent real-world operational outcomes or claims about what would have happened to real residents.
- **Primary Artifacts (under `results_giscience_diag/`):**
  - Test 1 JSON & scripts: [`test1_spatial_scale_maup.json`](test1_spatial_scale_maup.json), [`run_test1_spatial_scale_maup.py`](run_test1_spatial_scale_maup.py), [`plot_test1_figure.py`](plot_test1_figure.py)
  - Test 1 300-DPI figure: [`fig_diag1_scale_maup_tradeoff.png`](fig_diag1_scale_maup_tradeoff.png) / [`fig_diag1_scale_maup_tradeoff.pdf`](fig_diag1_scale_maup_tradeoff.pdf)
  - Test 2 JSON, enriched 1,712-origin CSV & scripts: [`test2_landscape_covariates.json`](test2_landscape_covariates.json), [`test2_origins_1712_covariates.csv`](test2_origins_1712_covariates.csv), [`run_test2_landscape_covariates.py`](run_test2_landscape_covariates.py), [`plot_test2_figure.py`](plot_test2_figure.py)
  - Test 2 300-DPI figure: [`fig_diag2_biome_covariate_attribution.png`](fig_diag2_biome_covariate_attribution.png) / [`fig_diag2_biome_covariate_attribution.pdf`](fig_diag2_biome_covariate_attribution.pdf)

---

## Executive GO / KILL Decision Scorecard

| Diagnostic Test | Pre-Specified KEEP Criterion | Verified Real-Data Result (`84a796e`) | Strict Verdict | Immediate GIScience 2027 Manuscript Action |
|---|---|---|---|---|
| **Test 1 — Spatial-Scale & MAUP Footprint Sensitivity** (`n = 7` fires; Exp 12 drift `n = 6`) | Clean monotonic threshold (`p < 0.05`) relating sensor-to-basin scale ratio (`2000 m / span`) to `M03` false-block rate, `±1.5 km` geolocation drift sensitivity, and `M03` lead-time gain over polar `VIIRS` | **1 of 3 primary 7-fire hypotheses passes (`p < 0.05`):**<br>• **1A `M03` false-block rate (`n = 7`):** **FAIL** (`Spearman ρ = +0.393, p = 0.383` origin-basin; `ρ = +0.286, p = 0.535` full-eval; `M03 − VIIRS ΔFPR ρ = +0.214, p = 0.645`).<br>• **1B Exp 12 `±1.5 km` geolocation drift (`n = 6`):** **PASS** (corridor-order `1 − mean τ`: **`ρ = +0.928, p = 0.0077`**, `Kendall τ = +0.828, p = 0.0217`; pairwise inversion rate: **`ρ = +0.812, p = 0.0499`**, `Pearson r = +0.816, p = 0.0476`; `S4` regression triggers exclusively above `scale_ratio > 0.20` / `span < 10 km`, Gangneung `+2.64%` demand, `r = +0.952, p = 0.0034`).<br>• **1C `M03` lead-time gain vs. polar `VIIRS` (`n = 7`):** **FAIL on all 7 fires** (`ρ = -0.595, p = 0.159` censored med; `ρ = -0.607, p = 0.148` censored mean); significant only after excluding Uljin's pre-2023 archive gap (`n = 6: ρ = -0.943, p = 0.0048`) and heavily confounded by polar overpass timing gaps (reversing sign on Exp 13 `MILP S4` gain: `ρ = +0.786, p = 0.0362`). | **KILL** as a unified 3-outcome MAUP trade-off pillar (**KEEP Sub-Test 1B ONLY** as a compact operational safety threshold) | **Drop** the proposed "MAUP false-block vs. lead-time scale law" section. **Keep** only a concise operational caveat / single table row: when `2000 m / span > 0.20` (`span < 10 km`), `±1.5 km` geolocation uncertainty causes severe corridor-order inversion (`1 − τ = 0.501`, `S4` regression `+2.64%`), mandating sub-km confirmation or **human review**. |
| **Test 2 — Cross-Biome Landscape-Covariate Attribution** (`n = 1,712` Pillar 3 origins across 7 fires / 3 biomes) | Strict cross-fire Leave-One-Fire-Out (LOFO) `AUC ≥ 0.80` (Regime I vs. Regime II) **OR** `R² ≥ 0.50` (escape-margin shrinkage `Δ_total`, min) with physically interpretable drivers | **Decisive FAIL on EVERY model & feature set under strict LOFO:**<br>• **Regime I vs. II LOFO classification (`n = 1,711`):** Best primary pooled LOFO `AUC = 0.4547` (`DecisionTree d3`, `95% CI [0.388, 0.530]`); `LogReg = 0.2402` (`[0.195, 0.292]`), `RF d4 = 0.3465`, `GBDT d2 = 0.2700`; macro 6-fire `AUC = 0.530–0.613` (even with biome one-hots: pooled `0.295`, macro `0.730`; parsimonious 4-feature core: pooled `0.548`, macro `0.679`).<br>• **Escape-margin shrinkage LOFO regression (`n = 1,712`):** `Ridge R² = -4.799`, `RF R² = -1.812`, `GBDT R² = -1.803` (best across all ablations `-0.505`).<br>• **Spatial-CV trap exposed:** Leaky random 5-fold CV reaches `AUC = 0.924` (`RF`) / `0.826` (`LogReg`) and `R² = +0.843` (`RF`), collapsing under LOFO; **4 of 12 covariates flip sign** between pooled and within-fire fixed-effects partial `r` (max within-fire `|r| = 0.226`). | **KILL** (Hard Kill) | **Remove** all claims that static local DEM/ERA5/NDII/topology covariates predict cross-fire evacuation regimes or escape-margin shrinkage. **Pivot** the negative finding into a brief methodological justification (3–4 sentences): static pixel-level GIS susceptibility overlays cannot replace dynamic backward-reachability + min-cut flow computation because escape-margin shrinkage is an emergent, non-local ratio of upstream demand to downstream fire-timed highway throat capacity. |

---

## Detailed Audit — Test 1: Spatial-Scale & MAUP Footprint Sensitivity

### 1.1 Exact Basin Geometry, Compactness & Multi-Sensor Scale Ratios (`n = 7` Unified Fires)

Basin span is computed directly from each fire's Exp 13 active evacuation-origin coordinates as the exact 2D convex-hull diameter (`origin_basin_span_km`, primary), alongside burned-road convex-hull diameter (`burned_span_km`) and full road-network diameter (`net_span_km`) for sensitivity verification. Compactness is quantified via the Polsby–Popper isoperimetric quotient ($4\pi A / P^2$) and undirected road density inside the origin convex hull (`km / km²`).

| Fire (Biome) | Origin Span (km) | Burned Span (km) | Net Span (km) | GEO Ratio (`2000 m / span`) | VIIRS Ratio (`375 m / span`) | CopDEM Ratio (`30 m / span`) | GEO Pixel Area Share (`4 km² / A_ori`) | Polsby-Popper (`Origin`) | Road Density (`km/km²`) | `M03` Origin-Basin FPR (`All-Eval`) | `M03 − VIIRS` `ΔFPR` (`Origin`) | Exp 12 `±1.5 km` Sat `1 − τ` (`Inv`) | Exp 12 `S4` Reg (`% dem`) | `M03 vs VIIRS` Cens. Lead Gain (`Med / Mean`, min) | Exp 13 `MILP S4` `M03 vs VIIRS` (%) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| **Gangneung (2023)** (KR Pine) | **6.60** | 4.60 | 15.61 | **0.3031** | 0.05683 | 0.00455 | 0.1573 | 0.742 | 2.28 | 0.764 (0.380) | +0.625 | **0.501 (0.200)** | **2.639%** | 0.0 / 1.1\* | **+117.6%** |
| **Lahaina (2023)**‡ (Maui Grass) | **9.88** | 7.73 | 34.47 | **0.2025** | 0.03796 | 0.00304 | 0.1072 | 0.486 | 4.34 | 0.786 (0.092) | +0.341 | N/A | N/A | 0.0 / 1.9‡ | +5.5% |
| **Eaton (2025)** (CA Foothill) | **17.57** | 13.96 | 30.89 | **0.1138** | 0.02135 | 0.00171 | 0.0389 | 0.629 | 8.54 | 0.670 (0.362) | +0.378 | **0.334 (0.085)** | 0.000% | 170.0 / 168.8 | +17.7% |
| **Palisades (2025)** (CA Canyon) | **20.57** | 17.17 | 31.68 | **0.0972** | 0.01823 | 0.00146 | 0.0220 | 0.825 | 2.49 | 0.134 (0.057) | +0.106 | **0.256 (0.062)** | 0.000% | 10.0 / 44.5 | −12.3% |
| **Camp (2018)** (CA Canyon) | **27.78** | 25.86 | 56.11 | **0.0720** | 0.01350 | 0.00108 | 0.0091 | 0.817 | 1.88 | 0.638 (0.320) | +0.471 | **0.333 (0.140)** | 0.000% | 230.0 / 210.4 | +1.1% |
| **Uiseong (2025)** (KR Pine) | **31.99** | 30.34 | 32.89 | **0.0625** | 0.01172 | 0.00094 | 0.0078 | 0.868 | 1.43 | 0.818 (0.810) | +0.808 | **0.000 (0.000)** | 0.000% | **405.0 / 337.5** | **−37.1%** |
| **Uljin (2022)**† (KR Pine) | **76.11** | 48.54 | 81.48 | **0.0263** | 0.00493 | 0.00039 | 0.0029 | 0.387 | 0.37 | 0.031 (0.018) | −0.001 | **0.000 (0.000)** | 0.000% | 5.0 / 31.8† | −3.0% |

*\*Gangneung `pass4_viirs_polar` in Exp 13 included the `08:30 KST` KFS ignition seed (`150 m`), causing all `138` nearby oracle-burned edges to flag immediately even while polar `VIIRS` had a `4.5 h` overpass blind time interval (bridged by 2-min GK-2A to lift `MILP S4` `+117.6%`).*  
*†Uljin March 2022 predates the public `noaa-gk2a-pds` `202302/` archive (`0` GK-2A L1 scans; `M03` adds `L2*` moisture + CopDEM only).*  
*‡Lahaina afternoon fire had `0` polar `VIIRS` overpasses (Exp 13 non-GEO baseline used 24 FSRI ground anchors) and has only `1` exit corridor (not evaluated in Exp 12).*

### 1.2 Exact Regression & Correlation Summary (`GEO Scale Ratio = 2000 m / Origin-Basin Span`)

| Outcome Metric | `n` | Spearman `ρ` | Spearman `p` | Kendall `τ` | Kendall `p` | Pearson `r` (`R²`) | Pearson `p` | `log10(x)` OLS `p` | Gate (`p < 0.05`) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|:---:|
| **1A. Origin-basin `M03` edge-tick FPR** | 7 | +0.3929 | 0.3833 | +0.3333 | 0.3813 | +0.5149 (0.265) | 0.2370 | 0.1383 | **FAIL** |
| **1A. Full-eval-network `M03` edge-tick FPR** | 7 | +0.2857 | 0.5345 | +0.2381 | 0.5619 | −0.0058 (0.000) | 0.9901 | 0.8900 | **FAIL** |
| **1A. `M03 − VIIRS` origin-basin `ΔFPR`** | 7 | +0.2143 | 0.6445 | +0.1429 | 0.7726 | +0.2566 (0.066) | 0.5787 | 0.4798 | **FAIL** |
| **1A. Exp 13 `M03` LEP activations / origin-tick** | 7 | +0.1786 | 0.7017 | +0.1429 | 0.7726 | +0.2070 (0.043) | 0.6560 | 0.4522 | **FAIL** |
| **1B. Exp 12 `±1.5 km` Sat `1 − mean τ`** | 6 | **+0.9276** | **0.0077** | **+0.8281** | **0.0217** | +0.7989 (0.638) | 0.0566 | **0.0235** | **PASS** |
| **1B. Exp 12 `±1.5 km` Sat mean inv. rate** | 6 | **+0.8117** | **0.0499** | +0.6901 | 0.0558 | **+0.8161 (0.666)** | **0.0476** | **0.0452** | **PASS** |
| **1B. Exp 12 `±1.5 km` Pooled first-blocked flip** | 6 | +0.7945 | 0.0590 | +0.6445 | 0.0795 | **+0.9497 (0.902)** | **0.0037** | **0.0339** | **PASS (OLS)** |
| **1B. Exp 12 `±1.5 km` Max `S4` reg. (`% dem`)** | 6 | +0.6547 | 0.1583 | +0.5774 | 0.1432 | **+0.9517 (0.906)** | **0.0034** | 0.0727 | **Threshold** |
| **1C. `M03 vs VIIRS` censored lead gain (med, min)** | 7 | −0.5946 | 0.1591 | −0.4880 | 0.1287 | −0.4452 (0.198) | 0.3168 | 0.5189 | **FAIL** |
| **1C. `M03 vs VIIRS` censored lead gain (mean, min)** | 7 | −0.6071 | 0.1482 | −0.5238 | 0.1361 | −0.5201 (0.271) | 0.2314 | 0.4285 | **FAIL** |
| **1C. `M03 vs VIIRS` lead gain (GEO-active `n = 6` excl. Uljin)** | 6 | **−0.9429** | **0.0048** | **−0.8667** | **0.0167** | −0.7590 (0.576) | 0.0801 | — | **Subset only** |
| **1C. Exp 13 `MILP S4` `M03 vs VIIRS` gain (%)** | 7 | **+0.7857** | **0.0362** | +0.6190 | 0.0691 | **+0.8486 (0.720)** | **0.0158** | 0.0937 | **Confounded** |

### 1.3 Honest Failure Analysis for Test 1

1. **Why 1A (`M03` False-Block Rate) Fails (`p = 0.383`–`0.645`):** Static `2000 m / span` does not control `M03` false-block rate across fires because active-fire scan volume and **burned area** fraction overwhelm basin width. **Uiseong-Andong** (`32.0 km` span, `scale_ratio = 0.0625`) has the *highest* `M03` false-block rate (`0.818` origin-basin / `0.810` full-eval; `+0.800` over `VIIRS`) because `20,844` 2-min GK-2A detections plus `12 km` downwind spotting covered `48.7%` of evaluated roads; conversely, **Palisades** (`20.6 km`, `0.0972`) has only `0.134` origin-basin FPR (`682` GOES-18 detections, `17.3%` burned-edge fraction). Independent historical road-report FPR from `results_sat_ablation/` (`n = 4`: Camp `1.000`, Eaton `0.802`, Lahaina `0.549`, Uiseong `0.433`) is likewise non-monotonic in `2000 m / span`. Neither Polsby–Popper compactness (`p = 0.215`–`0.482`) nor road density (`p = 0.645`–`0.879`) rescues 1A.
2. **Why 1C (`M03` Lead-Time Gain over Polar `VIIRS`) Is Confounded (`p = 0.148`–`0.159` on `n = 7`):** Two external factors dominate lead-time gain over basin scale: (i) random orbital overpass coincidence (`4.5 h` polar blind time interval on Gangneung, `10.7 h` afternoon gap on Uiseong, `55 min` FDCC dropout on Camp, vs. `0` pre-2023 GK-2A archive scans on Uljin), and (ii) non-VIIRS ground seeds (`KFS` ignitions on Gangneung/Uljin, 24 `FSRI` anchors on Lahaina) included in Exp 13's `pass4_viirs_polar` tier. Consequently, stream edge-level lead gain correlates *negatively* with `scale_ratio` on the 6 GEO-active fires (`ρ = -0.943, p = 0.0048`), while downstream Exp 13 `MILP S4` rescue gain correlates *positively* (`ρ = +0.786, p = 0.0362`, driven by Gangneung's `+117.6%` unobserved-gap rescue vs. Uiseong's `-37.1%` 2 km VAN-halo penalty). Presenting 1C as a "spatial-scale law" would not survive GIScience peer review.
3. **What Survives Cleanly (Sub-Test 1B Only):** Exp 12's `±1.5 km` spatial geolocation perturbation directly scales against `2000 m / span` across all 6 Exp 12 fires (`1 − τ` Spearman `ρ = +0.928, p = 0.0077`; `inv_rate` `ρ = +0.812, p = 0.0499`), invariant across `origin_basin_span`, `burned_span`, `geo_pixel_area_share`, and `corridor_spacing` (`p = 0.0077`–`0.0244`). Physically, when `scale_ratio > 0.20` (`span < 10 km`), a `1.5 km` offset exceeds half the spacing between parallel exits, inverting corridor blockage order (`1 − τ = 0.501`) and triggering `S4` civilian entrapment regression (`+2.64%` demand on Gangneung vs. `0.00%` on all 5 wider basins). Keep **1B only** as a crisp operational `human review` gating rule; **KILL** the broader MAUP false-block/lead-time trade-off claim.

---

## Detailed Audit — Test 2: Cross-Biome Landscape-Covariate Attribution

### 2.1 Covariate Provenance & 100% Coverage Across All `1,712` Feasible Origins

Every feasible Pillar 3 origin in `results_exp18/vulnerability_regimes_1712_origins.csv` (`112` Regime I, `1,599` Regime II, `1` Regime III) was joined with 100% non-missing real data (zero synthetic imputation, zero future fire-timing leakage):
- **Topography (500 m & 1,000 m radius + ~80 m resolution-harmonized sensitivity check):** Native ~30 m DEMs on Lahaina (`30.4 m` CopDEM GLO-30), Gangneung (`29.5 m` CopDEM GLO-30), and Uiseong (`30.7 m` KoreaTerrainDEM z=12); Exp 13 cached ~75–90 m DEM grids on Camp (`71.3 × 92.6 m`), Palisades (`76.8 × 92.6 m`), Eaton (`76.7 × 92.6 m`), and Uljin (`72.9 × 84.6 m`). Harmonizing all 7 DEMs to ~80 m changed LOFO AUC by `< 0.01`, confirming zero DEM-resolution artifact.
- **Fuel / Dryness & Wind:** Pre-fire MODIS `MOD09A1` `NDII` (500 m, all 7 fires), Exp 13 physical canopy scale `fuel_vh_m` (`2.0 / 4.0 / 15.0 m`), and bilinearly interpolated `ERA5` hourly 10 m peak wind speed (`m/s`), minimum 2 m RH (`%`), and 0–7 cm soil moisture over each fire's simulation time interval (`l2_era5_hourly.npz`, all 7 fires).
- **Fire-Front Distance (`t = 0` Causal Only):** Euclidean distance from each origin to `snap.fire_head_xy` (`dist_to_ignition_km`) and nearest `t ≤ 0` oracle-blocked road edge (`dist_to_front_t0_km`; earliest `t = 2,916 s` edge on Uljin).
- **Static Topological Exit Redundancy:** Exact edge-disjoint exit count (`exit_edge_connectivity`, unit-capacity Dinic max-flow to super-shelter) and static road min-cut capacity (`exit_min_cut_cap_vps`, veh/s) computed on lossless degree-2 contracted `G_deg2_pruned`, plus static shortest road distance to nearest shelter (`shortest_exit_dist_km`).

### 2.2 Strict 7-Fold LOFO Classification (Regime I vs. Regime II, `n = 1,711`) vs. Leaky Random 5-Fold CV

| Feature Set | Model | Random 5-Fold CV AUC *(Leaky!)* | Strict LOFO Pooled AUC (`95% CI`) | Strict LOFO Macro-6 AUC | LOFO PR-AUC | LOFO Bal. Acc | Per-Fire LOFO AUC (`Camp / Pal / Lah / Uis / Ulj / Gng`; Eaton has 0 R-I) | Gate (`≥ 0.80`) |
|---|---|---:|---:|---:|---:|---:|---|:---:|
| **`F1` Primary (12 landscape + topology)** | `Logistic (L2, bal)` | 0.8261 | **0.2402** `[0.195, 0.292]` | 0.5805 | 0.0474 | 0.2684 | `0.500 / 0.553 / 0.581 / 0.465 / 0.645 / 0.739` | **FAIL** |
| **`F1` Primary (12 landscape + topology)** | `Logistic (C=0.1, bal)` | — | **0.2442** `[0.197, 0.299]` | 0.6038 | 0.0483 | 0.2773 | `0.511 / 0.558 / 0.519 / 0.643 / 0.645 / 0.746` | **FAIL** |
| **`F1` Primary (12 landscape + topology)** | `Decision Tree (d3)` | — | **0.4547** `[0.388, 0.530]` | 0.5302 | 0.0963 | 0.3613 | `0.430 / 0.663 / 0.500 / 0.640 / 0.516 / 0.433` | **FAIL** |
| **`F1` Primary (12 landscape + topology)** | `Random Forest (d4)` | 0.9236 | **0.3465** `[0.288, 0.412]` | 0.5401 | 0.0609 | 0.3761 | `0.362 / 0.737 / 0.515 / 0.764 / 0.105 / 0.758` | **FAIL** |
| **`F1` Primary (12 landscape + topology)** | `GBDT (d2)` | 0.9255 | **0.2700** `[0.230, 0.312]` | 0.6117 | 0.0431 | 0.3769 | `0.395 / 0.754 / 0.388 / 0.833 / 0.492 / 0.808` | **FAIL** |
| **`F1b` Harmonized ~80 m DEM** | `Random Forest (d4)` | — | **0.3528** `[0.293, 0.420]` | 0.5472 | 0.0761 | 0.3581 | `0.369 / 0.752 / 0.549 / 0.733 / 0.153 / 0.727` | **FAIL** |
| **`F2` Primary + Biome One-Hot** | `Logistic (L2, bal)` | — | **0.2952** `[0.239, 0.355]` | 0.7298 | 0.0604 | 0.5177 | `0.672 / 0.737 / 0.532 / 0.795 / 0.839 / 0.804` | **FAIL** |
| **`F3` Landscape Env Only (no topology)** | `Random Forest (d4)` | — | **0.4779** `[0.408, 0.550]` | 0.5515 | 0.0770 | 0.5063 | `0.518 / 0.684 / 0.237 / 0.609 / 0.702 / 0.560` | **FAIL** |
| **`F4` Distance & Topology Only** | `Logistic (L2, bal)` | — | **0.5329** `[0.465, 0.599]` | 0.5033 | 0.0951 | 0.5257 | `0.418 / 0.601 / 0.472 / 0.461 / 0.629 / 0.439` | **FAIL** |
| **`F5` Primary + `log1p(vehicles)`** | `Random Forest (d4)` | — | **0.2909** `[0.245, 0.341]` | 0.5745 | 0.0426 | 0.3724 | `0.418 / 0.700 / 0.549 / 0.767 / 0.266 / 0.746` | **FAIL** |
| **Parsimonious 4-Feature Core** (`slope>20, wind, dist_ign, conn`) | `Logistic (C=0.1, bal)` | — | **0.5484** `[0.479, 0.618]` | 0.6788 | 0.1072 | 0.5582 | `0.534 / 0.588 / 0.641 / 0.733 / 1.000 / 0.577` | **FAIL** |

*Including the single Regime III origin (`Palisades [6616]`, `n = 1,712`) gives identical `pooled LOFO AUC = 0.2400` (`Logistic F1`). Every single individual feature also fails (`max pooled LOFO AUC = 0.6586` for `shortest_exit_dist_km`, `macro-6 = 0.4240`).*

### 2.3 Escape-Margin Shrinkage (`delta_total_min`, `n = 1,712`): LOFO Regression & Partial Correlations

| Model (`F1` Primary 12 Features) | Random 5-Fold CV `R²` (`RMSE`) *(Leaky!)* | Strict 7-Fold LOFO `R²` (`RMSE`) | Strict LOFO Spearman `ρ` | Gate (`R² ≥ 0.50`) |
|---|---:|---:|---:|:---:|
| `Ridge (alpha = 10)` | `+0.5024` (`41.12 min`) | **`−4.7993`** (`140.40 min`) | −0.5275 | **FAIL** |
| `Random Forest (depth 4)` | `+0.8433` (`23.07 min`) | **`−1.8120`** (`97.76 min`) | −0.7375 | **FAIL** |
| `GBDT (depth 2)` | `+0.8425` (`23.13 min`) | **`−1.8027`** (`97.60 min`) | −0.7388 | **FAIL** |

**Simpson's Paradox in Partial Correlations (`delta_total_min`, `n = 1,712`):**

| Covariate | Bivariate Spearman `ρ` (`p`) | Pooled Partial `r` (`p`) | Within-Fire FE Partial `r` (`p`) | Behavior Across Fire Fixed Effects |
|---|---:|---:|---:|---|
| `shortest_exit_dist_km` | −0.2922 (`4.7e-35`) | −0.0684 (`4.7e-03`) | **−0.2260 (`4.5e-21`)** | Consistent negative (longer exit drive -> smaller margin gap), modest (`R²_part = 5.1%`) |
| `era5_peak_wind_mps` | −0.3239 (`4.2e-43`) | +0.0127 (`6.0e-01`) | **−0.2208 (`3.6e-20`)** | Masked in pool; negative within fire (`R²_part = 4.9%`) |
| `elev_m` | +0.4879 (`4.6e-103`) | +0.4561 (`3.9e-88`) | **+0.2105 (`2.0e-18`)** | Consistent positive (upland canyon origins face larger throat shrinkage), modest (`R²_part = 4.4%`) |
| `log1p_origin_vehicles` *(demog.)* | −0.1304 (`6.2e-08`) | +0.1096 (`5.9e-06`) | **+0.1782 (`1.5e-13`)** | Positive within fire (`R²_part = 3.2%`) |
| `dist_to_ignition_km` | −0.2424 (`2.6e-24`) | **+0.3442 (`1.7e-48`)** | **−0.1391 (`8.9e-09`)** | **SIGN FLIP** (between-fire vs. within-fire Simpson's paradox) |
| `dist_to_front_t0_km` | −0.5808 (`5.6e-155`) | **−0.3239 (`7.4e-43`)** | **+0.1272 (`1.5e-07`)** | **SIGN FLIP** (between-fire vs. within-fire Simpson's paradox) |
| `modis_ndii` | −0.0027 (`9.1e-01`) | **−0.1745 (`4.2e-13`)** | **+0.1156 (`1.8e-06`)** | **SIGN FLIP** |
| `exit_min_cut_cap_vps` | +0.1240 (`2.7e-07`) | +0.0229 (`3.5e-01`) | −0.0696 (`4.1e-03`) | Negligible (`R²_part = 0.5%`) |
| `era5_rh_min_pct` | +0.4925 (`2.7e-105`) | **−0.1099 (`5.6e-06`)** | **+0.0595 (`1.4e-02`)** | **SIGN FLIP** |
| `slope_gt20_pct_500m` | −0.3874 (`2.0e-62`) | +0.0336 (`1.7e-01`) | −0.0521 (`3.2e-02`) | Collapses near zero (`R²_part = 0.3%`) |
| `exit_edge_connectivity` | +0.2100 (`1.6e-18`) | −0.0286 (`2.4e-01`) | −0.0323 (`1.8e-01`) | Null (`p = 0.184`) |
| `elev_relief_500m` | −0.3710 (`5.2e-57`) | −0.3787 (`4.0e-59`) | −0.0182 (`4.6e-01`) | **Collapses to null** (`p = 0.455`) once fire FE controlled |
| `fuel_vh_m` | −0.2442 (`1.1e-24`) | −0.2449 (`1.2e-24`) | N/A *(fire-constant)* | Collinear with fire fixed effects |

### 2.4 Honest Failure Analysis for Test 2

1. **Why LOFO Pooled AUC Drops Below 0.50 (`0.24–0.45`) and LOFO `R²` Is Strongly Negative (`-4.80` to `-1.80`):** Held-out fire calibrations invert systematically across biomes and fire configurations:
   - **Eaton (`0/794 = 0.0%` Regime I):** Trained on the other 6 fires, `F1 Logistic` predicts `mean P(Regime I) = 0.712` (`788/794` positive) because Eaton's foothill origins sit close to ignition under dry Santa Ana air — yet `383` inner origins were already blocked at `t = 0`, leaving all `794` feasible origins outside the `t = 0` footprint and dominated by `46,187`-vehicle Pasadena corridor-throat queueing (`median Δ_total = 165.8 min`).
   - **Lahaina (`26/44 = 59.1%` Regime I):** Trained on CA + KR fires, `F1 Logistic` predicts `mean P(Regime I) = 0.000` (`0/44` positive) because Lahaina's coastal origins have low elevation, high tropical RH (`37%`), and `fuel_vh = 2.0 m` — the opposite of CA/KR mountain patterns.
   - **Gangneung (`5/57 = 8.8%` Regime I):** Predicted `mean P(Regime I) = 1.000` (`57/57` positive) due to the highest ERA5 sustained wind (`15.8 m/s`) and shortest ignition distance (`< 4 km`).
2. **Physical Root Cause (Non-Local Network Emergence):** Escape-margin shrinkage (`L_free − L_flow`) is governed by the **global network ratio** of cumulative upstream evacuation demand to fire-timed downstream highway min-cut capacity, relative to the fire's arrival clock — not by local terrain slope, elevation relief, or single-origin exit degree. A flat urban foothill block (`slope = 0%`, `exit_edge_connectivity = 4`) still suffers `166 min` of shrinkage if `46,000` upstream vehicles funnel through 6 shared arterials (`Eaton`), whereas a coastal road with `1` highway corridor (`Lahaina`) stays Regime I when fire reaches town in `< 30 min` before large-basin queues build.

---

## Locked GIScience 2027 Manuscript Scope Recommendation

Based strictly on these two 48-hour real-data diagnostics (`commit 84a796e`):

1. **DO NOT pivot the GIScience 2027 manuscript toward static environmental-mapping regression or a 3-outcome MAUP trade-off law.** Both Test 1 (as a full false-block + lead-time MAUP law) and Test 2 (cross-fire landscape-covariate attribution) **FAIL** their pre-specified statistical gates under strict out-of-sample / 7-fire scrutiny.
2. **LOCK the GIScience 2027 manuscript squarely on its verified algorithmic & cartographic core (`Exp 16` + `Exp 17` + `Exp 18`):**
   - Exact `1-s` implicit backward reachability (`0.6–21.3 ms`, `591×–6,202×` faster than CSR explicit TENs, `0` unsafe overestimates),
   - Adaptive multi-epoch dual-map synthesis (`C4_AMR_Graph`, `0.00e+00` AMR drift, `21.8 ms` median 1-core latency, `0/55,514` mid-corridor cut disconnections),
   - The 3-Model Diagnostic Bracket (`L_free`, `L_flow`, `L_CTM_dual`) mapping escape-margin shrinkage across 7 fires / 3 biomes.
3. **Retain ONLY two tightly scoped, verified methodological remarks from this diagnostic:**
   - **From Test 1B (KEEP — 1 paragraph / compact threshold rule):** `±1.5 km` geolocation drift monotonically disrupts corridor blockage ordering with `2000 m / span` (`Spearman ρ = +0.928, p = 0.0077`; `inv_rate ρ = +0.812, p = 0.0499`), triggering `S4` civilian entrapment regression once `scale_ratio > 0.20` (`span < 10 km`, Gangneung), which provides a quantitative spatial-scale trigger for mandatory **human review** / sub-km confirmation.
   - **From Test 2 (Negative-Result Motivation — 3–4 sentences):** Explicitly note that static local GIS covariates (`CopDEM`, `ERA5`, `MODIS NDII`, static road min-cut degree) fail strict cross-fire LOFO (`AUC = 0.24–0.45`, `R² ≤ -0.50`) despite deceptive random 5-fold CV (`AUC = 0.92`, `R² = 0.84`) — proving empirically why dynamic coupled reachability and network-flow computation is indispensable for wildfire evacuation risk mapping.
