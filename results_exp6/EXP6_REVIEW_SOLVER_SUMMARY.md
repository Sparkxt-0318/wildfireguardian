# Experiment 6 Review-Solver Verification Summary (`EXP6_REVIEW_SOLVER_SUMMARY.md`)

**Branch:** `exp6-pass4-and-certbind` (frozen protocol: `results_exp6/PROTOCOL_EXP6_REVIEW_SOLVER.md`, commit `2a59d4c`; parent `d10ade4`; `main` untouched at `94b3701`)  
**Date (KST):** 2026-12-17  
**Scope & Framing Notice:** Every reported metric is strictly **model output in retrospective replay, published field-measurement comparison, or simulated scenarios** on public or read-only reconstructed inputs. No real-world operational outcome or fireground safety guarantee is claimed. Zero frozen files (`data_cache/`, `results/`, `src/korean_fuel_physics.py`, `src/pass4.py`, `src/pass4_memory.py`, `src/pass4_v3.py`, `src/solvers.py`, `src/ctm_traffic.py`, or any frozen Exp I–V script) were modified, zero constants were tuned on held-out test sets after protocol freeze, and no email reply was drafted or sent.

**External Data Reachability Note:** `/Users/jp/Desktop/wildfire` was not reachable (`No such file or directory`). All runs used existing committed caches (`data_cache/`) and existing read-only external directories (`/Users/jp/wildfireguardian-forecast/`, `/Users/jp/Desktop/wildfire-route-evidence/`, `/Users/jp/Desktop/wfg-road-lost-first/`, `/Users/jp/Desktop/wfg-software-max/`) without writing inside them.

---

## 1. Executive Gate Verdicts

All five pre-registered protocol gates in `PROTOCOL_EXP6_REVIEW_SOLVER.md` passed under the frozen parameters (`131/131` full `pytest` pass, `2` third-party/NumPy deprecation warnings, `131.56 s`).

| Gate | Review Gap | Verdict | Key Audited Metrics (Model Output) | Runtime | Artifact |
|---|---|---|---:|---:|---|
| **`A-1`** | Proofs 2 & 4 (Combustion, radiation & Korean stand coupling) | **PASS** *(7/7 checks)* | Crown $L_f$ ratio `0.4982x -> 1.6534x` (target `[0.80, 1.80]`); surface $L_f$ `2.5872x -> 2.5872x` (unchanged); RxCADRE median `\|ratio - 1\|` **`-40.29%`**, MAE **`-52.55%`** at `1200 K` (raw median ratio `-28.53%`, see note); crown peak irradiance `0.4055x -> 0.7511x` (target `[0.70, 1.25]`); $I_0$ ratio **`2.446799x`** exact | `12.08 s` | `results_exp6/exp6_fuel_physics_v2_results.json` |
| **`B-1`** | Proof 1 (Satellite arrival-time uncertainty & conformal safety buffer) | **PASS** *(2/2 checks)* | Zero causal leakage verified by perturbation test; **`0`** Theorem 1 algebraic violations across `7` real-graph buffer runs (`camp_0830`, `uiseong_1400`) and `15 × 5` synthetic runs; small-sample `n_cal` and right-censoring explicitly trigger **human review** | `4.78 s` | `results_exp6/exp6_satellite_conformal_results.json` |
| **`C-1`** | Proof 3 (`HazardMemoryV2` lattice projection) | **PASS** *(7/7 checks)* | `v1` `3 -> v2` **`0`** class-monotonicity violations (`yeongdeok_2025:2510 @ 19:10 KST` fixed across `30/60/120 min`); **`0 / 34,188`** silent false-OPENs; **`0`** burnout-cap violations; **`19,536 / 19,536` (`100.0%`)** stale **human review** flagged; bit-exact SHA-256 replay | `201.62 s` | `results_exp6/exp6_pass4_memory_v2_results.json` |
| **`C-2`** | Proof 3 (De-duplicated causal closed-loop replanning) | **PASS** *(8/8 checks)* | `0` AST violations; `4/4` bit-exact hidden-future invariance; **`0`** unburned-node self-aborts on `uiseong_1400` (down from `4/7` in `clean`); `CL_E3_default_primary` **`39/40` (`97.5%`)**, `CL_E3_green_primary` **`38/40` (`95.0%`)**, `CL_E3_default_van_art` **`39/40` (`97.5%`)**, `CL_E3_green_van_art` **`38/40` (`95.0%`)** (in simulated scenarios); all median latencies `< 1.0 ms` | `380.99 s` | `results_exp6/exp6_closed_loop_v2_results.json` |
| **`C-3`** | Proof 3 (Monotone `PASS-4 -> P3` coupling & CertBind v2) | **PASS** *(5/5 checks)* | **`0 / 43,826`** edge `T_block` monotonicity violations (`8,754` strictly separated `T_CIV < T_ENG`); **`0 / 84`** village leave-by monotonicity violations; **`9/9` (`100.0%`)** `[VALID]` CertBind v2 certificates under `--allow-entry-only` (`0/9` strict continuous occupancy) | `71.38 s` | `results_exp6/certbind_v2_pass4/` |

---

## 2. Phase A: Continuous Combustion & Radiation Physics + Korean Stand Coupling

**Code:** `src/korean_fuel_physics_v2.py` (importing constants verbatim from frozen `src/korean_fuel_physics.py`), `scripts/run_exp6_fuel_physics_v2.py`.

### 2.1 Analytical Invariants & Exact Crown-Initiation Ratio

- **Formulas:** $L_f(\text{CFB}, I_B) = (1 - \text{CFB}) L_{\text{Byram}}(I_B) + \text{CFB} L_{\text{Thomas}}(I_B)$; $T_f(\text{CFB}) = (1 - \text{CFB}) T_{\text{surf}} + \text{CFB} T_{\text{crown}}$; $E(\text{CFB}, D_f) = (1 - e^{-k D_f}) \sigma T_f(\text{CFB})^4$, with $k = 0.7\text{ m}^{-1}$, $T_{\text{surf}} = 1200\text{ K}$ ($1078\text{ K}$ sensitivity bound), $T_{\text{crown}} = 1400\text{ K}$, $\tau_{r,\text{surf}} = 12.0\text{ s}$, $\tau_{r,\text{crown}} = 50.0\text{ s}$ (opened non-Korean proxies from Frankman et al. 2013 Table 2).
- **Exact crossover:** $I_{\text{cross}} = 176.682635\text{ kW/m}$ (`abs_diff = 0.0 m`, strictly below `177 kW/m`).
- **Endpoint & monotonicity checks:** `max_err_cfb0 = 0.0 m`, `max_err_cfb1 = 0.0 m`, strict monotonicity in $I_B > 0$, strict monotonicity of $L_f$ in $\text{CFB} \in [0, 1]$ for all $I_B > 177\text{ kW/m}$, strict monotonicity of $E$ in $\text{CFB}$ and $D_f > 0$, exact $E(\text{CFB}, 0) = 0$, and exact temperature endpoints (`all True`).
- **Managed vs unmanaged *Pinus densiflora* crown-initiation threshold (`FMC_foliar = 100.0%`):**
  - Unmanaged (`CBH = 3.8 m`): $I_0 = 1247.7430\text{ kW/m}$.
  - Managed (`CBH = 6.9 m`): $I_0 = 3052.9760\text{ kW/m}$.
  - Ratio: $I_0(\text{managed}) / I_0(\text{unmanaged}) = 2.446799 = (6.9 / 3.8)^{1.5}$ (`abs_diff = 0.0`, **`2.45x`**).

### 2.2 Field-Measurement Comparison Against Exp V's 21 Published Burns

Side-by-side `model / measured` ratios (`median [min, max]`) using the exact same field inputs as `scripts/run_exp5_fuel_physics_audit.py` (`12` Frankman et al. 2013, `4` Butler et al. 2016 RxCADRE, `3` Morandini et al. 2006 shrub, `2` ICFME crown):

| Bucket | $n$ | `v1` (`1200 K, eps=1`, Byram) | `v2` Primary (`1200 / 1400 K, k=0.7`) | `v2` Low-Temp Bound (`1078 / 1400 K`) | Gate / Note |
|---|---:|---|---|---|---|
| **(a) Surface $L_f$** (Frankman) | 7 | `2.5872x [1.4308, 4.9916]` | `2.5872x [1.4308, 4.9916]` | `2.5872x [1.4308, 4.9916]` | Exact match (`CFB = 0`); RxCADRE $L/H$ (`n=4`): `3.7014x [2.0657, 4.3588]`; brush (`n=3`): `5.0716x [0.9637, 5.0716]` |
| **(b) Crown $L_f$** (Frankman) | 2 | `0.4982x [0.4602, 0.5362]` | **`1.6534x [1.6208, 1.6860]`** | `1.6534x [1.6208, 1.6860]` | Inside `[0.80, 1.80]` (Rat Creek `0.46x -> 1.62x`, Mill Creek `0.54x -> 1.69x`) |
| **(c) Thin surface $E / E_{F,\text{mean}}$** (RxCADRE) | 4 | `3.4275x [2.8678, 8.1090]` | **`2.4495x [1.8295, 3.3121]`** | `1.5953x [1.1915, 2.1570]` | Vs $E_{F,\text{max}}$: `1.8909x -> 1.4039x [0.7387, 2.0094]` (`1200 K`) |
| *(c-aux) Frankman surface $E / q_{\text{rad}}$* | 7 | `1.5677x [1.0224, 5.8790]` | `1.1465x [0.4044, 2.2266]` | `0.7466x [0.2633, 1.4501]` | Optical depth pulls Eglin 2 (`D_f=0.22 m`) `4.90x -> 0.70x` and Rombo 1 `5.88x -> 2.23x` |
| **(d) Vigorous surface/brush $E / q_{\text{rad}}$** (Frankman) | 6 | `1.0011x [0.8908, 1.3065]` | `0.9008x [0.4044, 1.1465]` | `0.5866x [0.2633, 0.7466]` | Rombo 2 thick fallback: `0.9059x`; lower bound is Ichauway 2 (`D_f=0.64 m`, `1.12x -> 0.40x`) |
| **(e) Crown peak $E / q_{\text{rad}}$** (Frankman + ICFME peak) | 3 | `0.4055x [0.3919, 0.6221]` | **`0.7511x [0.7261, 1.1526]`** | `0.7511x [0.7261, 1.1526]` | Inside `[0.70, 1.25]`; ICFME avg (`200 kW/m^2`): `0.5879x -> 1.0892x` |
| **(f) Stand-off shrub flux** (Morandini, $W = 20\text{ m}$) | 3 | `5.4137x [3.4921, 6.5165]` | `4.4729x [2.8853, 5.3841]` | `2.9130x [1.8791, 3.5064]` | `eps_v2 = 0.8262` (`D_f = 2.5 m`) |
| **(f) Stand-off shrub flux** (Morandini, $W = 3.5 L_f$) | 3 | `3.2798x [2.8027, 3.4297]` | `2.7098x [2.3157, 2.8337]` | `1.7648x [1.5081, 1.8455]` | Same `eps_v2 = 0.8262` |

**RxCADRE (`n = 4`) Per-Plot & Bias-Reduction Audit (vs `v1` fixed `117.581 kW/m^2`):**
- Plots (`E_v2` at `1200 K` / `1078 K` vs `E_F,mean`): `S5` (`D_f=0.75 m, eps=0.408`, `E_meas=14.5`): `48.025 / 31.277 kW/m^2` (`8.109x -> 3.312x / 2.157x`); `L2G HIP 1` (`1.30 m, 0.597`, `38.4`): `70.252 / 45.752` (`3.062x -> 1.830x / 1.192x`); `L2G HIP 2` (`2.30 m, 0.800`, `31.0`): `94.078 / 61.269` (`3.793x -> 3.035x / 1.976x`); `L2G HIP 3` (`1.50 m, 0.650`, `41.0`): `76.435 / 49.778` (`2.868x -> 1.864x / 1.214x`).
- **Pre-registered primary bias reductions at `1200 K`:** `median(|ratio - 1|)` `2.4275 -> 1.4495` (**`-40.29%`**, PASS vs `>= 30%`); `mean(|ratio - 1|)` **`-56.33%`**; `mean(|E_model - E_meas|)` `86.356 -> 40.972 kW/m^2` (**`-52.55%`**, PASS vs `>= 30%`); `mean ratio` **`-43.69%`**.
- **Transparent caveat on raw median ratio:** Raw `median(ratio)` drops `3.4275 -> 2.4495` (**`-28.53%`**) at `1200 K` (just below `30%`, because `L2G HIP 2` has `D_f = 2.30 m`, `eps = 0.800`, anchoring the upper half of the 4-plot median). Under the opened `1078 K` surface bound, all five metrics exceed `53%`: `-75.48%` (`median |ratio - 1|`), `-81.64%` (`mean |ratio - 1|`), `-81.71%` (MAE `15.794 kW/m^2`), `-63.33%` (`mean ratio`), and `-53.46%` (raw `median ratio`).

### 2.3 Korean Stand-Type (`임상`) Safe Separation & Steep-Slope Standoff

Evaluated at `FMC = 0.06`, `burn_condition = "extreme"`, `apply_unsourced_stand_ros_factor = False`, showing central `D_safe(7 kW/m^2)` with `[low, high]` fuel-load bounds (`W = 20 m`), `W = 375 m` reference, and Campbell–Butler 2022 steep-slope standoff $\Delta_{\text{sw}}(\theta, U) \cdot D_{\text{safe}}$ (`W = 20 m`, at $U \in \{3, 7, 12\}\text{ m/s}$):

| Stand | $R_{\text{ref}}$ (m/s) | $R_{\text{eff}}$ (m/s) | CFB | $L_f$ (m) | $D_f$ (m) | $E$ ($\text{kW/m}^2$) | $D_{\text{safe}}$ `W20` (m) `[lo, hi]` | `W375` (m) | $\theta=0^\circ$ (`3/7/12`) | $\theta=20^\circ$ (`3/7/12`) | $\theta=30^\circ$ (`3/7/12`) |
|---|---:|---:|---:|---:|---:|---:|---|---:|---|---|---|
| `PINUS_DENSIFLORA` | `0.15` | `0.198` | `0.851` | `9.00` | `8.78` | `199.5` | `39.2 [13.9, 52.1]` | `118.8` | `39.2 / 78.4 / 117.5` | `58.8 / 195.9 / 195.9` | `117.5 / 235.1 / 391.8` |
| `PINUS_DENSIFLORA` | `0.50` | `0.660` | `1.000` | `23.19` | `32.99` | `217.8` | `65.1 [55.6, 76.4]` | `254.5` | `65.1 / 130.2 / 195.3` | `97.7 / 325.6 / 325.6` | `195.3 / 390.7 / 651.1` |
| `PINUS_DENSIFLORA` | `1.00` | `1.320` | `1.000` | `36.81` | `66.00` | `217.8` | `80.4 [70.5, 93.3]` | `337.5` | `80.4 / 160.8 / 241.2` | `120.6 / 401.9 / 401.9` | `241.2 / 482.3 / 803.8` |
| `PINUS_DENSIFLORA_MANAGED` | `0.15` | `0.198` | `0.000` | `2.99` | `2.38` | `95.3` | `14.1 [13.9, 35.2]` | `20.3` | `14.1 / 28.1 / 42.2` | `21.1 / 70.3 / 70.3` | `42.2 / 84.4 / 140.6` |
| `PINUS_DENSIFLORA_MANAGED` | `0.50` | `0.660` | `1.000` | `20.16` | `33.00` | `217.8` | `61.0 [57.3, 65.5]` | `232.3` | `61.0 / 121.9 / 182.9` | `91.4 / 304.8 / 304.8` | `182.9 / 365.8 / 609.6` |
| `PINUS_DENSIFLORA_MANAGED` | `1.00` | `1.320` | `1.000` | `32.00` | `66.00` | `217.8` | `75.5 [71.2, 80.9]` | `310.6` | `75.5 / 151.0 / 226.6` | `113.3 / 377.6 / 377.6` | `226.6 / 453.1 / 755.2` |
| `MIXED_STAND` | `0.15` | `0.196` | `0.584` | `5.91` | `6.71` | `169.0` | `28.9 [18.4, 41.6]` | `69.8` | `28.9 / 57.7 / 86.6` | `43.3 / 144.3 / 144.3` | `86.6 / 173.1 / 288.6` |
| `MIXED_STAND` | `0.50` | `0.654` | `0.973` | `18.28` | `32.04` | `214.5` | `57.7 [43.7, 67.2]` | `215.4` | `57.7 / 115.4 / 173.1` | `86.6 / 288.6 / 288.6` | `173.1 / 346.3 / 577.1` |
| `MIXED_STAND` | `1.00` | `1.308` | `1.000` | `29.70` | `65.38` | `217.8` | `73.0 [62.6, 82.8]` | `296.9` | `73.0 / 146.0 / 219.0` | `109.5 / 365.0 / 365.0` | `219.0 / 438.0 / 730.0` |
| `QUERCUS_BROADLEAF` | `0.15` | `0.192` | `0.000` | `3.49` | `2.30` | `94.1` | `15.3 [12.3, 16.9]` | `23.4` | `15.3 / 30.7 / 46.0` | `23.0 / 76.7 / 76.7` | `46.0 / 92.0 / 153.4` |
| `QUERCUS_BROADLEAF` | `0.50` | `0.640` | `0.000` | `6.07` | `7.68` | `117.0` | `23.9 [19.8, 26.0]` | `50.2` | `23.9 / 47.8 / 71.7` | `35.8 / 119.5 / 119.5` | `71.7 / 143.4 / 239.0` |
| `QUERCUS_BROADLEAF` | `1.00` | `1.280` | `0.000` | `8.35` | `15.36` | `117.6` | `28.3 [23.6, 30.7]` | `68.6` | `28.3 / 56.6 / 85.0` | `42.5 / 141.6 / 141.6` | `85.0 / 169.9 / 283.2` |

- **Physical regime separation:** At moderate spread ($R_{\text{ref}} = 0.15\text{ m/s}$), unmanaged pine crosses its crown-initiation threshold ($I_s = 3176 > I_0 = 1248\text{ kW/m}$, `CFB = 0.851`, `D_safe = 39.2 m`), while managed pine stays on the surface ($I_s = 2818 < I_0 = 3053\text{ kW/m}$, `CFB = 0.0`, `D_safe = 14.1 m`, `-64.0%`, matching oak `15.3 m`). Once extreme spread reaches $R_{\text{ref}} \ge 0.50\text{ m/s}$, managed pine also crowns (`CFB = 1.0`, `61.0–75.5 m` vs unmanaged `65.1–80.4 m`), whereas oak broadleaf remains non-crowning (`23.9–28.3 m`).
- **Residence-time ($\tau_r$) sensitivity (`D_safe W20` across `10 / 30 / 50 / inf s`):** At $R_{\text{ref}} = 0.50\text{ m/s}$, optical depth is already saturated (`PINUS_DENSIFLORA`: `64.77 / 65.12 / 65.12 / 65.12 m`; managed: `60.64 / 60.96 / 60.96 / 60.96 m`; oak: `23.80 / 23.96 / 23.96 / 23.96 m`). At $R_{\text{ref}} = 0.15\text{ m/s}$, variation is modest: unmanaged `33.61 / 38.90 / 39.21 / 39.23 m`, managed `13.37 / 15.88 / 16.02 / 16.04 m`, oak `14.59 / 17.38 / 17.56 / 17.57 m`.
- **Continuous analytical blocking-time shift** $\Delta T_{\text{block}} = \Delta(\Delta_{\text{sw}} D_{\text{safe}}) / R_{\text{ref}}$ (selected representative rows, `W20` / `W375`):
  - $R_{\text{ref}} = 0.15\text{ m/s}$, $\theta = 20^\circ$, $U = 7\text{ m/s}$: managed `-` unmanaged `+13.96 / +54.72 min`; oak `-` unmanaged `+13.25 / +53.02 min`.
  - $R_{\text{ref}} = 0.15\text{ m/s}$, $\theta = 30^\circ$, $U = 12\text{ m/s}$: managed `+27.91 / +109.44 min`; oak `+26.49 / +106.03 min`.
  - $R_{\text{ref}} = 0.50\text{ m/s}$, $\theta = 30^\circ$, $U = 7\text{ m/s}$: managed `+0.83 / +4.43 min`; oak `+8.24 / +40.85 min`.
  - $R_{\text{ref}} = 1.00\text{ m/s}$, $\theta = 30^\circ$, $U = 12\text{ m/s}$: managed `+0.81 / +4.48 min`; oak `+8.68 / +44.82 min`.

### 2.4 March 2025 Korea `RD1–RD12` Road-Blocking Time Shift (`T_block`)

Across all `386` unique corridor cells (`157` ticks × `600 s`, `2025-03-25 06:00` to `2025-03-26 08:00 KST`), **`0`** cells moved earlier than unmanaged pine in any of the `16` configurations (positive shifts = later blocking):

| Discs / Upstream / Regime | Blocked (`U / M / O`) | Managed vs Unmanaged (shifted / unblocked / mean / max min) | Oak vs Unmanaged (shifted / unblocked / mean / max min) | Nonzero Corridor `RD` Shifts (`M`, `O` min) |
|---|---|---|---|---|
| `full_discs` / `none` / `cruz_wind_W20` | `385 / 385 / 382` | `3 / 0 / +0.91 / +220` | `16 / 3 / +2.17 / +220` | None |
| `full_discs` / `none` / `cruz_wind_W375` | `386 / 386 / 385` | `8 / 0 / +0.31 / +30` | `79 / 1 / +8.78 / +280` | `RD9(+10,+10), RD10(0,+20), RD11(+10,+10)` |
| `full_discs` / `none` / `moderate_0p15_W20` | `382 / 382 / 382` | `7 / 0 / +0.45 / +50` | `7 / 0 / +0.45 / +50` | None |
| `full_discs` / `none` / `moderate_0p15_W375` | `386 / 382 / 382` | `35 / 4 / +3.35 / +220` | `35 / 4 / +3.35 / +220` | None |
| `full_discs` / `wind_ellipse` / `cruz_wind_W20` | `386 / 386 / 386` | `2 / 0 / +0.05 / +10` | `34 / 0 / +1.14 / +40` | `RD3,4,7,8(0,+20), RD10(0,+10)` |
| `full_discs` / `wind_ellipse` / `cruz_wind_W375` | `386 / 386 / 386` | `29 / 0 / +1.35 / +120` | `145 / 0 / +8.13 / +200` | `RD9(+10,+10), RD10(0,+20), RD11(+10,+10)` |
| `full_discs` / `wind_ellipse` / `moderate_0p15_W20` | `386 / 386 / 386` | `18 / 0 / +0.54 / +40` | `17 / 0 / +0.52 / +40` | None |
| `full_discs` / `wind_ellipse` / `moderate_0p15_W375` | `386 / 386 / 386` | `83 / 0 / +3.29 / +160` | `82 / 0 / +3.24 / +160` | `RD3,4,7,8,10(+20,+20)` |
| `viirs_only` / `none` / `cruz_wind_W20` | `129 / 128 / 117` | `1 / 1 / +5.78 / +740` | `14 / 12 / +14.70 / +740` | None |
| `viirs_only` / `none` / `cruz_wind_W375` | `179 / 175 / 128` | `4 / 4 / +1.71 / +100` | `28 / 51 / +27.50 / +820` | None |
| `viirs_only` / `none` / `moderate_0p15_W20` | `121 / 116 / 117` | `8 / 5 / +4.66 / +100` | `9 / 4 / +5.30 / +100` | None |
| `viirs_only` / `none` / `moderate_0p15_W375` | `141 / 117 / 117` | `23 / 24 / +20.51 / +740` | `22 / 24 / +19.83 / +740` | None |
| `viirs_only` / `wind_ellipse` / `cruz_wind_W20` | `243 / 243 / 236` | `11 / 0 / +0.74 / +80` | `64 / 7 / +7.25 / +640` | `RD3,4,7,8(0,+620)` |
| `viirs_only` / `wind_ellipse` / `cruz_wind_W375` | `263 / 263 / 243` | `33 / 0 / +2.24 / +90` | `144 / 20 / +34.24 / +820` | None |
| `viirs_only` / `wind_ellipse` / `moderate_0p15_W20` | `241 / 236 / 236` | `51 / 5 / +3.52 / +80` | `48 / 5 / +3.18 / +80` | None |
| `viirs_only` / `wind_ellipse` / `moderate_0p15_W375` | `255 / 236 / 236` | `112 / 19 / +22.16 / +730` | `110 / 19 / +21.78 / +730` | `RD3,4,7,8(+620,+620)` |

*Note:* The `+620 min` `viirs_only` jumps on `RD3/4/7/8` occur when reducing standoff avoids an earlier VIIRS overpass before the `640 min` polar gap (`14:29` to `01:09 KST`), rather than representing continuous physical fire travel time.

---

## 3. Phase B: Satellite Arrival-Time Uncertainty & Conformal Safety Buffer

**Code:** `src/satellite_uncertainty.py`, `scripts/run_exp6_satellite_conformal.py`.  
**Pixel half-diagonals:** VIIRS `r_pix = 265.165 m` ($375/\sqrt{2}$), MODIS `707.1068 m`, GOES/AHI `1414.2136 m`.

### 3.1 Paired Early-Arrival Residuals & Interval-Censoring Bound Decomposition

Residual $r_i = \hat{T}_{\text{sat}}(e_i) - T_{\text{ground}}(e_i)$ (`r_i > 0` = optimistically late satellite detection / dangerous early ground arrival), compared against $B_{\text{censor}, i} = \Delta t_{\text{lag}, i} + r_{\text{pix}, i} / R_{\text{eff}, i}$:

| Series | Matched | Right-Censored | $r_i > 0$ (frac) | Med / Mean / p90 / Max $r_i$ (min) | Med $\Delta t_{\text{lag}}$ / $r_{\text{pix}}/R_{\text{eff}}$ / Bound (min) | Within / Exceeds Bound | Max Excess (min) |
|---|---:|---:|---:|---|---|---:|---:|
| `camp_rc_viirs_375` (`ROAD_CLOSED`) | `189/195` | `6` | `121` (`0.640`) | `+50.0 / +40.4 / +240.0 / +767.0` | `335.0 / 8.47 / 342.3` | `161 / 28` | `+704.95` |
| `camp_rc_viirs_rpix` (`265.17 m`) | `182/195` | `13` | `126` (`0.692`) | `+81.0 / +104.7 / +430.0 / +986.0` | `51.0 / 9.55 / 60.6` | `115 / 67` | `+927.97` |
| `camp_rc_viirs_goes` (`+GOES-16`) | `195/195` | `0` | `25` (`0.128`) | `-138.1 / -227.2 / +20.9 / +589.0` | `5.0 / 39.09 / 57.0` | `182 / 13` | `+528.45` |
| `camp_rc_M0_strict` | `98/195` | `97` | `61` (`0.622`) | `+119.0 / +19.6 / +288.2 / +368.0` | `0.0 / 7.90 / 7.9` | `37 / 61` | `+360.67` |
| `camp_rc_MR_strict` | `195/195` | `0` | `30` (`0.154`) | `-119.0 / -213.0 / +26.6 / +146.0` | `0.0 / 7.33 / 7.3` | `165 / 30` | `+140.42` |
| `camp_bo_viirs_375` (burnovers) | `19/23` | `4` | `14` (`0.737`) | `+110.0 / +10.7 / +200.0 / +245.0` | `335.0 / 7.27 / 342.3` | `17 / 2` | `+186.97` |
| `camp_bo_viirs_goes` (burnovers) | `23/23` | `0` | `6` (`0.261`) | `-45.1 / -199.1 / +76.9 / +84.9` | `5.0 / 38.77 / 43.8` | `19 / 4` | `+50.57` |
| `korea_rd_viirs_375` | `10/12` | `2` | `2` (`0.200`) | `-1419.0 / -1730.4 / +365.6 / +371.0` | `651.5 / 10.13 / 660.6` | `10 / 0` | `-280.05` |
| `korea_rd_full_discs` | `12/12` | `0` | `0` (`0.000`) | `-1112.0 / -1520.7 / -56.1 / -25.0` | `77.0 / 11.05 / 86.6` | `12 / 0` | `-54.59` |

**March 2025 Korea `RD1–RD12` Per-Corridor Residuals:**

| ID | Official (KST) | VIIRS 375 m Match (KST) | VIIRS $r_i$ (min) | VIIRS Bound (min) | Full `fire_discs` Match (KST) | Sensor | Full $r_i$ (min) | Full Bound (min) | $U$ (m/s) |
|---|---|---|---|---:|---|---|---:|---:|---:|
| `RD1` | `03-25 15:30` | `03-24 12:44` | `-1606.0` | `1409.05` | `03-24 12:44` | `FIRMS-N` | `-1606.0` | `1409.05` | `3.8` |
| `RD2` | `03-25 17:00` | `03-23 03:23` | `-3697.0` | `85.18` | `03-23 03:23` | `FIRMS-N` | `-3697.0` | `85.18` | `5.4` |
| `RD3` | `03-25 17:00` | `03-25 01:28` | `-932.0` | `670.13` | `03-25 01:28` | `FIRMS-N20` | `-932.0` | `670.13` | `6.2` |
| `RD4` | `03-25 18:00` | `03-25 01:28` | `-992.0` | `670.89` | `03-25 01:28` | `FIRMS-N20` | `-992.0` | `670.89` | `5.6` |
| `RD5` | `03-25 18:00` | `03-23 03:23` | `-3757.0` | `82.08` | `03-23 03:23` | `FIRMS-N` | `-3757.0` | `82.08` | `8.7` |
| `RD6` | `03-25 22:00` | `03-23 03:23` | `-3997.0` | `88.05` | `03-23 03:23` | `FIRMS-N` | `-3997.0` | `88.05` | `1.6` |
| `RD7` | `03-25 22:00` | `03-25 01:28` | `-1232.0` | `674.05` | `03-25 01:28` | `FIRMS-N20` | `-1232.0` | `674.05` | `1.6` |
| `RD8` | `03-26 07:55` | `03-25 01:28` | `-1827.0` | `674.05` | `03-25 01:28` | `FIRMS-N20` | `-1827.0` | `674.05` | `0.1` |
| `RD9` | `03-25 19:09` | *Censored* | `—` | `—` | `03-25 18:02` | `AHI` | `-66.5` | `30.23` | `8.5` |
| `RD10` | `03-25 18:25` | *Censored* | `—` | `—` | `03-25 18:00` | `AHI` | `-25.0` | `29.59` | `8.7` |
| `RD11` | `03-25 18:58` | `03-26 01:09` | **`+371.0`** | `651.05` | `03-25 18:02` | `AHI` | `-55.5` | `61.43` | `3.4` |
| `RD12` | `03-25 19:04` | `03-26 01:09` | **`+365.0`** | `649.21` | `03-25 18:02` | `AHI` | `-61.5` | `51.60` | `4.8` |

*Key physical insight:* In Korea `RD9–RD12` (local corridors during the `18:25–19:09 KST` afternoon wind run), zero VIIRS overpasses occurred during `15:00–21:00 KST` (`640 min` gap between `14:29` and `01:09 KST`), leaving `RD9`/`RD10` right-censored and `RD11`/`RD12` late by `+371` / `+365 min` (both strictly inside their `~650 min` interval-censoring bound). Adding geostationary `AHI` eliminates all positive lags (`-66.5` to `-25.0 min`). Similarly, on Camp Fire 2018, the initial VIIRS overpass arrived `335 min` after `06:15 PST` ignition; adding `GOES-16 FDCC` cut median residual `+50.0 -> -138.1 min` and positive-lag fraction `64.0% -> 12.8%`, though `4/23` burnovers (`BO_1`/`BO_2` `+84.92 min`, `BO_20` `+79.92 min`, `BO_3` `+64.92 min`) still exceeded the censoring bound by `16.2–50.6 min` due to early-fire smoke/pixel detection lag.

### 3.2 Split-Conformal One-Sided Safety Buffer (Zero Leakage)

Exact finite-sample rank $k = \lceil (n_{\text{cal}} + 1)(1 - \alpha) \rceil$ using rational arithmetic (`fractions.Fraction`); $q^+ = \max(0, q_{\text{raw}})$, and $q^+ = +\infty$ when $k > n_{\text{cal}}$ triggers mandatory **human review**:

| Split | $\alpha$ | $n_{\text{cal}}$ (cens) | Rank $k$ | $q^+_{1-\alpha}$ (min) | Coverage | 95% Wilson CI | False-Safe (`raw -> buf`) | Eliminated | Exceedances / Human Review |
|---|---:|---:|---:|---:|---:|---|---:|---:|---|
| `chrono50_camp_rc_viirs_375` | `0.10` | `92 (5)` | `84` | `216.00` | `82/97` (`84.54%`) | `[0.7604, 0.9040]` | `29 -> 15` | `48.28%` | `15` (under-covers; diurnal gap shift) |
| `chrono50_camp_rc_viirs_375` | `0.05` | `92 (5)` | `89` | `244.00` | `82/97` (`84.54%`) | `[0.7604, 0.9040]` | `29 -> 15` | `48.28%` | `15` (under-covers; diurnal gap shift) |
| `chrono50_camp_rc_viirs_goes` | `0.10` | `97 (0)` | `89` | `59.92` | `95/98` (`96.94%`) | `[0.9138, 0.9895]` | `5 -> 3` | `40.00%` | `3` (`W1208, W1332, W1863`) |
| `chrono50_camp_rc_viirs_goes` | `0.05` | `97 (0)` | `94` | `129.92` | `96/98` (`97.96%`) | `[0.9286, 0.9944]` | `5 -> 2` | `60.00%` | `2` (`W1332, W1863`) |
| `chrono50_camp_rc_M0_strict` | `0.10` | `53 (44)` | `49` | `310.00` | `44/45` (`97.78%`) | `[0.8843, 0.9961]` | `17 -> 1` | `94.12%` | `1` (matched-only) |
| `chrono50_camp_rc_M0_strict` | `0.05` | `53 (44)` | `52` | `364.00` | `45/45` (`100.00%`) | `[0.9214, 1.0000]` | `17 -> 0` | `100.00%` | `0` (matched-only) |
| `chrono50_camp_rc_MR_strict` | `0.10` | `97 (0)` | `89` | `40.00` | `93/98` (`94.90%`) | `[0.8861, 0.9780]` | `9 -> 5` | `44.44%` | `5` |
| `chrono50_camp_rc_MR_strict` | `0.05` | `97 (0)` | `94` | `62.00` | `93/98` (`94.90%`) | `[0.8861, 0.9780]` | `9 -> 5` | `44.44%` | `5` |
| `chrono50_camp_bo_viirs_375` | `0.10` | `8 (3)` | `9` | `+∞` | `11/11` (`100.00%`) | `[0.7412, 1.0000]` | `6 -> 0` | `100.00%` | **Human review** ($k > n$) |
| `chrono50_camp_bo_viirs_375` | `0.05` | `8 (3)` | `9` | `+∞` | `11/11` (`100.00%`) | `[0.7412, 1.0000]` | `6 -> 0` | `100.00%` | **Human review** ($k > n$) |
| `chrono50_camp_bo_viirs_goes` | `0.10` | `11 (0)` | `11` | `84.92` | `12/12` (`100.00%`) | `[0.7575, 1.0000]` | `1 -> 0` | `100.00%` | `0` |
| `chrono50_camp_bo_viirs_goes` | `0.05` | `11 (0)` | `12` | `+∞` | `12/12` (`100.00%`) | `[0.7575, 1.0000]` | `1 -> 0` | `100.00%` | **Human review** ($k > n$) |
| `xfire_camp_to_korea_viirs` | `0.10` | `208 (10)` | `189` | `244.00` | `8/10` (`80.00%`) | `[0.4902, 0.9433]` | `2 -> 2` | `0.00%` | `2` (`RD11, RD12` in 640-min gap) |
| `xfire_camp_to_korea_viirs` | `0.05` | `208 (10)` | `199` | `449.00` | `10/10` (`100.00%`) | `[0.7225, 1.0000]` | `2 -> 0` | `100.00%` | `0` (`RD9, RD10` right-censored) |
| `xfire_camp_to_korea_viirs_cens_inf` | `0.10` | `218 (10)` | `198` | `448.00` | `10/12` (`83.33%`) | `[0.5520, 0.9530]` | `4 -> 2` | `50.00%` | `2` (`RD9, RD10` censored $= +\infty$) |
| `xfire_camp_to_korea_viirs_cens_inf` | `0.05` | `218 (10)` | `209` | `+∞` | `12/12` (`100.00%`) | `[0.7575, 1.0000]` | `4 -> 0` | `100.00%` | **Human review** ($k > 208$) |
| `xfire_camp_to_korea_multisensor` | `0.10` | `218 (0)` | `198` | `39.92` | `12/12` (`100.00%`) | `[0.7575, 1.0000]` | `0 -> 0` | `—` | `0` |
| `xfire_camp_to_korea_multisensor` | `0.05` | `218 (0)` | `209` | `84.92` | `12/12` (`100.00%`) | `[0.7575, 1.0000]` | `0 -> 0` | `—` | `0` |
| `xfire_korea_to_camp_multisensor` | `0.10` | `12 (0)` | `12` | `0.00` | `187/218` (`85.78%`) | `[0.8052, 0.8980]` | `31 -> 31` | `0.00%` | `31` ($q_{\text{raw}} = -25.0$ min; non-exchangeable) |
| `xfire_korea_to_camp_multisensor` | `0.05` | `12 (0)` | `13` | `+∞` | `218/218` (`100.00%`) | `[0.9827, 1.0000]` | `31 -> 0` | `100.00%` | **Human review** ($k > n$) |
| `chrono50_korea_rd_full_discs` | `0.10 / 0.05` | `6 (0)` | `7` | `+∞` | `6/6` (`100.00%`) | `[0.6097, 1.0000]` | `0 -> 0` | `—` | **Human review** ($k > n$) |

### 3.3 Theorem 1 (1-Lipschitz Leave-By Propagation) Verification

On real graphs, `compute_oneway_latest_departure` matches frozen `eval_round_trip_all_villages` (`depot = v, tau_load = 0`) with **`0/147`** disagreements on `camp_0830` and **`0/84`** on `uiseong_1400`. Across all `7` buffered runs (`4` perturbation trials each, including the tight worst case $r = q$) and `15 × 5` synthetic graph runs, **`total_violations = 0`**:

| Snapshot / Buffer Source | $q^+$ (min) | One-Way Feasible (`hat -> buf`) | Newly Infeasible | OW Med Shift All / Shifted (`n`) (min) | RT Feasible (`hat -> buf`) | RT Med Shift All / Shifted (`n`) (min) | Violations |
|---|---:|---:|---:|---|---:|---|---:|
| `camp_0830` / VIIRS+GOES `0.10` | `59.93` | `139 -> 127` | `12` | `59.93 / 59.93 (72)` | `129 -> 89` | `59.93 / 59.93 (46)` | **`0`** |
| `camp_0830` / VIIRS+GOES `0.05` | `129.93` | `139 -> 94` | `45` | `0.00 / 129.93 (39)` | `129 -> 52` | `0.00 / 129.93 (9)` | **`0`** |
| `camp_0830` / VIIRS 375 `0.10` | `216.00` | `139 -> 71` | `68` | `0.00 / 216.00 (16)` | `129 -> 51` | `0.00 / 216.00 (8)` | **`0`** |
| `camp_0830` / `C_M0_strict` `0.10` | `310.00` | `139 -> 65` | `74` | `0.00 / 310.00 (10)` | `129 -> 46` | `0.00 / 310.00 (3)` | **`0`** |
| `uiseong_1400` / Multi-sensor `0.10` | `39.93` | `50 -> 48` | `2` | `0.00 / 39.93 (18)` | `44 -> 42` | `0.00 / 39.93 (12)` | **`0`** |
| `uiseong_1400` / Multi-sensor `0.05` | `84.93` | `50 -> 43` | `7` | `0.00 / 84.93 (13)` | `44 -> 37` | `0.00 / 84.93 (7)` | **`0`** |
| `uiseong_1400` / VIIRS 375 `0.10` | `244.00` | `50 -> 37` | `13` | `0.00 / 244.00 (7)` | `44 -> 34` | `0.00 / 244.00 (4)` | **`0`** |

*Note on shift medians:* `All` includes surviving unthreatened villages whose **leave-by** remains clamped at the horizon `H - dwell` (`0.00 min` shift), while `Shifted (n)` reports the median over threatened surviving villages with strictly positive shift (exact `q^+` in every case, confirming tight 1-Lipschitz scaling).

---

## 4. Phase C: Routing Fixes — `HazardMemoryV2`, Closed-Loop v2 & `PASS-4 -> P3` Coupling

### 4.1 C.1: Lattice-Projected `HazardMemoryV2` (`src/pass4_memory_v2.py`)

Wraps frozen `HazardMemory` and `evaluate_pass4_v3_point` with the post-update monotone lattice projection $\tilde{p}_{\text{ENG}} = p_{\text{ENG}}$, $\tilde{p}_{\text{VAN}} = \min(p_{\text{VAN}}, \tilde{p}_{\text{ENG}})$, $\tilde{p}_{\text{CIV}} = \min(p_{\text{CIV}}, \tilde{p}_{\text{VAN}})$ plus consistent monotone `blocked` flags and `speed_factor` ordering (`CIV <= VAN <= ENG`), preserving `requires_human_review`.

**12-Scenario Blackout Stress Test (`v1` frozen vs `v2` lattice, `wind_ellipse`):**

| Scenario | Prev-Blocked Outage Ticks | `v1` Mono Viol | `v2` Mono / Block-Mono Viol | `v2` Silent False-OPEN | `v2` Cap Viol | `v2` Stale Human Review | `v2` Projection Events (`CIV/VAN/ENG`) |
|---|---:|---:|---:|---:|---:|---:|---|
| `camp_mode1_30m` | `1,146` | `0` | `0 / 0` | `0` | `0` | `0 / 0` | `21` (`19/16/0`) |
| `korea_mode1_30m` | `1,296` | `0` | `0 / 0` | `0` | `0` | `0 / 0` | `41` (`33/32/0`) |
| `camp_mode1_60m` | `2,292` | `0` | `0 / 0` | `0` | `0` | `1,146 / 1,146` | `20` (`18/17/0`) |
| `korea_mode1_60m` | `2,592` | `0` | `0 / 0` | `0` | `0` | `1,296 / 1,296` | `41` (`33/32/0`) |
| `camp_mode1_120m` | `4,584` | `0` | `0 / 0` | `0` | `0` | `3,438 / 3,438` | `17` (`16/14/0`) |
| `korea_mode1_120m` | `5,184` | `0` | `0 / 0` | `0` | `0` | `3,888 / 3,888` | `38` (`30/29/0`) |
| `camp_mode2_30m` | `1,146` | `0` | `0 / 0` | `0` | `0` | `0 / 0` | `21` (`19/16/0`) |
| `korea_mode2_30m` | `1,296` | **`1`** | **`0 / 0`** | `0` | `0` | `0 / 0` | `42` (`34/33/0`) |
| `camp_mode2_60m` | `2,292` | `0` | `0 / 0` | `0` | `0` | `1,146 / 1,146` | `20` (`18/17/0`) |
| `korea_mode2_60m` | `2,592` | **`1`** | **`0 / 0`** | `0` | `0` | `1,296 / 1,296` | `42` (`34/33/0`) |
| `camp_mode2_120m` | `4,584` | `0` | `0 / 0` | `0` | `0` | `3,438 / 3,438` | `17` (`16/14/0`) |
| `korea_mode2_120m` | `5,184` | **`1`** | **`0 / 0`** | `0` | `0` | `3,888 / 3,888` | `39` (`31/30/0`) |
| **Total** | **`34,188`** | **`3`** | **`0 / 0`** | **`0`** | **`0`** | **`19,536 / 19,536`** | **`359`** |

*Note on projection events:* Only `3` of the `359` projection events involved `p_passable` inversions `> 1e-12` (the `3` `yeongdeok_2025:2510 @ 19:10 KST` Mode-2 ticks: `41->42`, `41->42`, `38->39`). The remaining `356` occur with `0` `p_passable` (`> 1e-12`) or `blocked` monotonicity violations — they are `speed_factor` clamps during `DEGRADED_SPEED` where frozen `ENG` uses a fixed `0.75` cap while `CIV`/`VAN` continuous visibility speed is `> 0.75` (verified `21/21` `speed_factor`-only on `camp_mode1_30m`, clamping e.g. `0.761–0.829 -> 0.75`).

**Exact `yeongdeok_2025:2510` Mode-2 `60 min` Trace:**

| Time (KST) | Outage | Raw `p` (`CIV / VAN / ENG`) | `v1` Frozen `p` | `v2` Lattice `p` | `v2` Status (`CIV / VAN / ENG`) | `v2` Human Review |
|---|---|---|---|---|---|---|
| `2025-03-25 18:50` | No | `0.994831 / 0.999082 / 0.999907` | `0.994831 / 0.999082 / 0.999907` | `0.994831 / 0.999082 / 0.999907` | `OPEN / OPEN / OPEN` | `F / F / F` |
| `2025-03-25 19:00` | Yes | `0.347878 / 0.658352 / 0.996260` | `0.347878 / 0.658352 / 0.996260` | `0.347878 / 0.658352 / 0.996260` | `BLOCKED / OPEN / OPEN` | `F / F / F` |
| `2025-03-25 19:10` | Yes | `0.001564 / 0.005997 / 0.036427` | **`0.200000 / 0.220000 / 0.036427`** *(inv!)* | **`0.036427 / 0.036427 / 0.036427`** | `PERSISTENT / PERSISTENT / BLOCKED` | `T / T / F` |
| `2025-03-25 19:20` | Yes | `0.999859 / 0.999975 / 0.999997` | `0.200000 / 0.220000 / 0.250000` | `0.200000 / 0.220000 / 0.250000` | `PERSISTENT / PERSISTENT / PERSISTENT` | `T / T / T` |

- **Full 26-h non-blackout Korea `RD1–RD12` (`386` cells × `157` ticks):** `0` `p_passable` monotonicity violations, `0` `blocked` monotonicity violations, `56` projection events, `12/12` `CIV` corridors detected.
- **Deterministic replay SHA-256 (Mode-2 `60 min`, 2 identical runs):**
  - Camp: `badafa828dd6753e3a1dd2425caefb62589aea814e341a05f9e88458ed6faa22` (`match = True`).
  - Korea: `c65a3bf288d37e1c3a86bf191114e3ba05885d29aa76b3c4582194ddf39d889b` (`match = True`).

### 4.2 C.2: De-Duplicated Closed-Loop Replanning (`scripts/run_exp6_closed_loop_v2.py`)

Reuses the exact received-only `CausalTelemetryFeed` and `40` held-out OOS simulated worlds (`4` snapshots × `10` worlds, `n_cal = 20`, `300 s` cadence) from `scripts/run_exp6_closed_loop_clean.py`, replacing stacked global scaling with the Residual Innovation Bound $\alpha_{\text{eff}}(t) = \max(\alpha_{E3}, \hat{\alpha}_{\text{obs}}(t))$ (using robust median over non-spot received blocks; planning-time $\alpha_{E3}$ = `1.9875` Camp `08:30`, `1.9531` Uiseong `14:00`, `1.9486` Lahaina `15:00`, `1.9597` Lahaina `15:20`), restricting `900 m` anomaly cones strictly to `E3`-envelope residual innovations (`e_ts < b_esc0` or `b_esc0 > H`), and gating proactive aborts on downstream corridor reach.

- **Zero-clairvoyance AST check:** **PASS** (`0` violations across `CausalClosedLoopControllerV2`, helper functions, and `CausalTelemetryFeed`).
- **Hidden-future invariance (`t_cut = 1800 s`, `6` ticks, `+25` new profiled edges):** **PASS (`4/4`)** (`camp_0830` `6700 -> 6725`, `uiseong_1400` `27114 -> 27139`, `lahaina_1500` `1068 -> 1093`, `lahaina_1520` `1066 -> 1091`, all `first_diff = null`).
- **Pooled 40-world simulated OOS results (all numbers are model output in simulated scenarios on reconstructed fire timing):**

| Policy | `clean` ZE (`/40`) | **`v2` ZE (`/40`)** | `v2` 95% Wilson CI | Entrapments (`clean -> v2`) | Unburned Self-Aborts (`v2`) | Mean Assisted Res/World (`clean -> v2`) | Proactive / Reactive (`v2`) | Med / p95 Latency (ms) |
|---|---:|---:|---|---:|---:|---:|---:|---:|
| `E3_default_causal_noreplan` | — | `39/40` (`97.5%`) | `[0.8712, 0.9956]` | `— -> 1` | `0` | `— -> 48.00` | `0 / 2` | `0.40 / 115.92` |
| **`CL_E3_default_primary`** | `34/40` (`85.0%`) | **`39/40` (`97.5%`)** | `[0.8712, 0.9956]` | `6 -> 1` | **`0`** | `34.30 -> 47.80` | `0 / 3` | `0.41 / 117.35` |
| **`CL_E3_default_van_art`** | `37/40` (`92.5%`) | **`39/40` (`97.5%`)** | `[0.8712, 0.9956]` | `4 -> 2` | `1` *(see note)* | `41.00 -> 47.60` | `1 / 2` | `0.30 / 106.82` |
| `CL_E3_default_full_delayed` | — | `39/40` (`97.5%`) | `[0.8712, 0.9956]` | `— -> 1` | `0` | `— -> 47.80` | `0 / 3` | `0.46 / 118.03` |
| `E3_green_causal_noreplan` | `38/40` (`95.0%`) | `38/40` (`95.0%`) | `[0.8350, 0.9862]` | `4 -> 4` | `0` | `54.25 -> 54.25` | `0 / 2` | `0.41 / 116.19` |
| **`CL_E3_green_primary`** | `34/40` (`85.0%`) | **`38/40` (`95.0%`)** | `[0.8350, 0.9862]` | `7 -> 3` | **`0`** | `41.92 -> 53.85` | `0 / 2` | `0.87 / 118.17` |
| **`CL_E3_green_van_art`** | `36/40` (`90.0%`) | **`38/40` (`95.0%`)** | `[0.8350, 0.9862]` | `5 -> 4` | `0` | `45.70 -> 54.25` | `0 / 2` | `0.36 / 106.78` |
| `CL_E3_green_full_delayed` | `35/40` (`87.5%`) | `38/40` (`95.0%`) | `[0.8350, 0.9862]` | `6 -> 3` | `0` | `39.33 -> 53.85` | `0 / 2` | `0.94 / 119.39` |

- **Per-snapshot zero-entrapment (`/10`):**
  - `camp_0830`: `9/10` across all `8` policies (mean simulated residents `58.4–61.6`; `CL_E3_green_primary` reduced entrapments `2 -> 1` vs `E3_green_causal_noreplan` and raised mean simulated residents `60.8 -> 61.6` by avoiding the `w0 van 0 loading_burn` at `node 11600, t=11445`).
  - `uiseong_1400`: **`10/10`** across all `8` policies (`0` entrapments, **`0`** unburned self-aborts vs `4/7` in `clean`, mean simulated residents `28.0` default / `25.0` green; median latency `103.5–106.6 ms`).
  - `lahaina_1500`: `10/10` across all `4` default policies (`80.0` res); `9/10` across all `4` green policies (`115.2` noreplan/`van_art`, `112.8` `primary`/`full_delayed`; `2` entrapments in `w1`).
  - `lahaina_1520`: **`10/10`** across all `8` policies (`24.0` default / `16.0` green).
- **Remaining simulated entrapment records (`v2`):**
  - On `CL_E3_green_primary` (`3` total, all physical true-world encounters, `0` unburned self-aborts): `camp_0830 w0 van 1 abort_node` (`node 11712, edge 26595, t=1544, true_V_burned=True`), `lahaina_1500 w1 van 0 outbound_node` (`node 543, edge 1293, t=657, true_V_burned=True`), and `lahaina_1500 w1 van 1 outbound_edge` (`node 386, edge 1705, t=848, true_V_burned=False`).
  - On `CL_E3_default_van_art` (`2` total, both in `camp_0830 w0`): `van 1 abort_node` (`node 11712, t=1544`) plus **`1` unburned-node self-abort** (`van 0 loading_no_causal_escape`, `node 12951, t=8100, true_V_burned=False`), reported transparently.

### 4.3 C.3: Monotone `PASS-4 -> P3` Coupling & CertBind v2 Smoke Test

Evaluated on Uiseong-Andong `2025-03-25T05:00:00+00:00` (`14:00 KST`, `source="fire_discs"`, `H = 28,800 s`, `1,656` unique grid cells × `49` 10-min ticks, $\tau = 0.50$, `81` `HazardMemoryV2` projection events):

- **Cell monotonicity:** `0` violations across `1,656 × 49 = 81,144` `(cell, tick)` triples.
- **Edge blocking-time monotonicity ($T_{\text{block}, c}(e) = \inf\{t : \tilde{p}_c(e, t) < 0.50\}$):** **`0 / 43,826`** violations (`T_CIV <= T_VAN <= T_ENG` everywhere). Edges blocked within `H`: `CIV = 42,133`, `VAN = 42,127`, `ENG = 42,083`. Strictly separated edges: `T_CIV < T_VAN = 6,289`, `T_VAN < T_ENG = 4,162`, `T_CIV < T_ENG = 8,754`.
- **Village baseline feasibility & leave-by monotonicity (`/84`):** `CIV = 37`, `VAN = 52`, `ENG = 53`; **`0 / 84`** monotonicity violations (`T_0_CIV <= T_0_VAN <= T_0_ENG`).
- **CertBind v2 certificates (`results_exp6/certbind_v2_pass4/manifest.json`, binding `fire_discs.json` and `graph.json` SHA-256 hashes, verified via `scripts/verify_coupled_certificate_v2.py` CLI):** **`9/9` (`100.0%`) `[VALID]`** under `--allow-entry-only`; `0/9` under strict continuous occupancy (consistent with frozen `src/solvers.py` entry-time-tight witness semantics, identical to Exp 6 Part 1A).

| Certificate ID | Class | Tier | Cause | $T_0$ (s) | $T_1$ (s) | Holds (`cid: s`) | Exact Min $\Delta$ | Size (KB) | CLI Entry-Time (`ms`) | CLI Continuous |
|---|---|---|---|---:|---:|---|---|---:|---|---|
| `uiseong_1400_pass4_civ_v6415` | `CIV` | `TIER_0_BASELINE` | `OPEN_TIER0` | `3803` | `3803` | `{}` | — | `278.5` | **PASS** (`444.17`) | FAIL |
| `uiseong_1400_pass4_civ_v5143` | `CIV` | `TIER_0_BASELINE` | `OPEN_TIER0` | `3936` | `3936` | `{}` | — | `280.2` | **PASS** (`428.54`) | FAIL |
| `uiseong_1400_pass4_civ_v6114` | `CIV` | `TIER_0_BASELINE` | `OPEN_TIER0` | `4079` | `4079` | `{}` | — | `278.5` | **PASS** (`450.00`) | FAIL |
| `uiseong_1400_pass4_van_v14831` | `VAN` | `TIER_1_FOREST_PASS4` | `CAUSE_FIRE_HOLDABLE` | *infeas.* | `5238` | `{'325': 15}` | `True` | `282.2` | **PASS** (`578.30`) | FAIL |
| `uiseong_1400_pass4_van_v6415` | `VAN` | `TIER_0_BASELINE` | `OPEN_TIER0` | `3803` | `3803` | `{}` | — | `281.5` | **PASS** (`450.41`) | FAIL |
| `uiseong_1400_pass4_van_v5143` | `VAN` | `TIER_0_BASELINE` | `OPEN_TIER0` | `4063` | `4063` | `{}` | — | `281.3` | **PASS** (`431.88`) | FAIL |
| `uiseong_1400_pass4_eng_v14831` | `ENG` | `TIER_1_FOREST_PASS4` | `CAUSE_FIRE_HOLDABLE` | *infeas.* | `5238` | `{'325': 15}` | `True` | `284.2` | **PASS** (`589.65`) | FAIL |
| `uiseong_1400_pass4_eng_v9094` | `ENG` | `TIER_0_BASELINE` | `OPEN_TIER0` | `2808` | `2808` | `{}` | — | `282.4` | **PASS** (`433.09`) | FAIL |
| `uiseong_1400_pass4_eng_v6415` | `ENG` | `TIER_0_BASELINE` | `OPEN_TIER0` | `3803` | `3803` | `{}` | — | `283.5` | **PASS** (`436.45`) | FAIL |

*(Every diagnosis cause was confirmed by the standalone stdlib verifier; notice `v5143` shifts from `T_0 = 3936 s` for `CIV` to `4063 s` for `VAN`, and `v14831` is unlocked on `VAN` and `ENG` via an exact 1-s minimal `15 s` hold on corridor `325`.)*

---

## 5. Honest Caveats & Preserved Limitations

1. **External folder unavailable:** `/Users/jp/Desktop/wildfire` was not present on disk (`No such file or directory`); `load_uiseong_andong_snapshot` used existing committed/read-only cache files cleanly.
2. **Non-Korean residence-time proxies:** $\tau_{r,\text{surf}} = 12.0\text{ s}$ and $\tau_{r,\text{crown}} = 50.0\text{ s}$ come from opened North American measurements (Frankman et al. 2013 Table 2). Sensitivity over `10–inf s` shows `<= 0.35 m` spread at `R_ref = 0.50 m/s` (saturated optical depth) and `<= 5.6 m` at `R_ref = 0.15 m/s`.
3. **RxCADRE raw median ratio vs pre-registered bias metrics:** At `1200 K`, `median(|ratio - 1|)` dropped `-40.29%` and MAE dropped `-52.55%`, while raw `median(ratio)` dropped `-28.53%` (`-53.46%` at `1078 K`). Surface $L_f$ over-prediction (`2.587x` Frankman, `3.701x` RxCADRE) and Morandini stand-off flux over-prediction (`4.473x` at `W = 20 m`, `2.710x` at `W = 3.5 L_f`) remain conservative because Byram's surface formula and the solid-flame view factor are preserved. On Ichauway 2 (`D_f = 0.64 m`), finite optical depth lowers `E / q_rad` to `0.404x`.
4. **Non-exchangeability & small-sample conformal limits:** Split-conformal coverage guarantees assume exchangeability. Polar VIIRS diurnal revisit shifts caused `chrono50_camp_rc_viirs_375` (`82/97 = 84.54%`) and `xfire_camp_to_korea_viirs` (`8/10 = 80.00%` at $\alpha = 0.10$, missing `RD11`/`RD12` inside the `640 min` polar gap) to under-cover nominal `90%`. Conversely, calibrating on `12` Korean corridor-level records (`RD1–RD8` expressways touched 15–66 h prior to official blocking) yielded `q^+ = 0.0 min` at $\alpha = 0.10$ and covered only `187/218` (`85.78%`) on Camp point observations. When `n_cal` is too small (`k > n_cal`), $q^+ = +\infty$ properly escalates to **human review**.
5. **HazardMemoryV2 `speed_factor` clamps & C.2 residual single unburned self-abort:** `356/359` projection events in C.1 were `speed_factor`-only clamps (not probability inversions). In C.2, `CL_E3_default_van_art` still recorded `1` unburned-node self-abort (`camp_0830 w0 van 0, node 12951, t=8100`), and `3` physical encounters remain in `CL_E3_green_primary` (one on Camp `w0`, two on Lahaina `w1`) — expected under a `300 s` delayed-telemetry causal feed without future-world detours.
6. **Entry-time vs continuous-occupancy witness semantics:** All `9/9` C.3 certificates verify `[VALID]` under `--allow-entry-only` (matching frozen `src/solvers.py`) and `0/9` under strict continuous occupancy. Replacing entry-time-tight witnesses with continuous-occupancy-tight witnesses requires an unfrozen solver pass outside this run's scope.
7. **Korea `RD1–RD12` discretization:** Because `fire_discs.json` includes `2 km` AHI discs and `10-min` ticks, small continuous stand-type differences are masked at the corridor level (`RD1–RD8`), while crossing the `640 min` VIIRS gap produces `+620 min` step jumps under `viirs_only`.
8. **Retrospective / simulated scope only:** All results remain replay-only model outputs on `2–3` historical fires and `21` published burns; neither Korea's official spread system (`산불확산예측시스템`) nor an independent human reviewer has checked these outputs.

---

## 6. Verification & Added Files

- **Full `pytest` suite:** `/Users/jp/miniforge3/bin/python3 -m pytest -q` → **`131 passed, 2 warnings in 131.56s`** (`115` existing + `16` new tests in `tests/test_exp6_review_solver.py`).
- **New files (committed on `exp6-pass4-and-certbind`):**
  - Protocol (`2a59d4c`): `results_exp6/PROTOCOL_EXP6_REVIEW_SOLVER.md`
  - Source: `src/korean_fuel_physics_v2.py`, `src/satellite_uncertainty.py`, `src/pass4_memory_v2.py`
  - Benchmarks: `scripts/run_exp6_fuel_physics_v2.py`, `scripts/run_exp6_satellite_conformal.py`, `scripts/run_exp6_pass4_memory_v2.py`, `scripts/run_exp6_closed_loop_v2.py`
  - Tests: `tests/test_exp6_review_solver.py`
  - Artifacts: `results_exp6/exp6_fuel_physics_v2_results.json`, `results_exp6/exp6_satellite_conformal_results.json`, `results_exp6/exp6_pass4_memory_v2_results.json`, `results_exp6/exp6_closed_loop_v2_results.json`, `results_exp6/certbind_v2_pass4/` (`manifest.json` + `9` `.cert_v2.json.xz`), `results_exp6/EXP6_REVIEW_SOLVER_SUMMARY.md`
  - Handoff log: `context/runs/2026-12-17_0254_antigravity_exp6-review-solver.md`
