# Experiment 8 Protocol: Calibrated Probabilistic Spotting Kernel & 4-Baseline Historical Benchmark

- **Status:** FROZEN (committed prior to implementing `src/spotting_kernel.py` or executing any benchmark)
- **Branch:** `exp8-spotting-kernel` (branched from `exp6-pass4-and-certbind` at `0aecd34883a3d700fd9bc20276d1709961b272e8`)
- **Base Frozen Assets (Untouched):** `src/pass4.py`, `src/pass4_memory.py`, `src/pass4_v3.py`, `data_cache/`, `results/`, commit `e2fcc20`
- **Date (KST):** 2026-12-18

> **Scientific Framing:** All replay outputs produced under this protocol are **model outputs on reconstructed timing** using retrospective or causal archival inputs, not claims about real-world outcomes for people. This work evaluates **an analytic kernel calibrated to physics models**, not a real-time 3-D computational fluid dynamics simulation.

---

## 1. Scope & Physics Architecture (Chain-of-Models Factorisation)

### 1.1 Expected Ember Landings
For a road-adjacent target cell $c$ with center $\mathbf{x}_c$ and receptive area $A_c$ ($\text{m}^2$) evaluated at timestamp $t_{\text{eval}}$ over a forecast/update **time interval** $\Delta t$ (s), the expected number of arriving firebrands from strictly causal active sources $s$ ($t_s \le t_{\text{eval}}$, age $\tau_s = t_{\text{eval}} - t_s \le \tau_{\text{res}}$) is:

$$N_c = \iint \dot{N}_{\text{src}}(s)\, K(\mathbf{x}_c - \mathbf{s}; U, I)\, dA_s\, dt \approx \sum_{s:\, 0 \le t_{\text{eval}} - t_s \le \tau_{\text{res}}} \dot{N}_{\text{src}}(s)\, A_s\, \phi(\tau_s)\, K(\mathbf{x}_c - \mathbf{s}; U, I)\, A_c\, \Delta t$$

where:
- $\dot{N}_{\text{src}}(s) = n_0 \cdot (I_s / I_{\text{ref}})^{\gamma_I}$ ($\text{embers}\cdot\text{m}^{-2}\cdot\text{s}^{-1}$) scales with active source intensity $I_s$ (Byram fireline intensity in $\text{kW/m}$, reference $I_{\text{ref}} = 10{,}000\text{ kW/m}$, $\gamma_I = 0.5$ [`CALIBRATED/UNSOURCED`]) and active flaming area $A_s$ ($\text{m}^2$). In live operation, active sources would be updated by GOES-18/19 NGFS or GK-2A AMI; in Tier 1 historical replay, only strictly causal observed detections/reports ($t_s \le t_{\text{eval}}$) are admitted.
- $\phi(\tau_s) \in [0, 1]$ is the flaming burnout factor from `src/pass4.py` (`flaming_burnout_multiplier`, $\tau_{\text{res}} = 3600\text{ s}$ nominal, matching PASS-4).
- $K(\mathbf{r}; U, I)$ ($\text{m}^{-2}$) is a 2-D normalized areal landing density ($\iint_{\mathbb{R}^2} K(\mathbf{r})\, dA = 1$) evaluated at displacement $\mathbf{r} = \mathbf{x}_c - \mathbf{s}$ with Euclidean distance $r = \|\mathbf{r}\|$ and heading offset $\Delta\theta = \text{atan2}(x_\perp, x_\parallel) \in [-\pi, \pi]$ relative to the downwind unit vector $\hat{\mathbf{u}} = (\sin\theta_{\text{to}}, \cos\theta_{\text{to}})$, $\theta_{\text{to}} = (\text{wind\_from\_deg} + 180^\circ) \bmod 360^\circ$.
- No internal front-advection logic is permitted inside `src/spotting_kernel.py`. Any future observation ($t_s > t_{\text{eval}}$) must raise `ValueError` in strict causality mode (default `strict_causality=True`).

### 1.2 Directional Factor (Crosswind Spread)
To preserve exact 2-D probability normalization, Gaussian crosswind spread in the downwind plume, isotropic calm-wind behavior ($U \to 0$), and smooth non-zero turbulent dispersion across all bearings (downwind > crosswind > upwind at equal distance $r > 0$), both kernels share a von Mises angular factor:

$$h(\Delta\theta; \kappa_\theta) = \frac{\exp(\kappa_\theta \cos\Delta\theta)}{2\pi I_0(\kappa_\theta)}, \qquad \kappa_\theta(U) = \kappa_{\theta,\max} \frac{U}{U + U_\kappa}$$

For small $|\Delta\theta|$, $\cos\Delta\theta \approx 1 - \frac{1}{2}(x_\perp / x_\parallel)^2$, so $h(\Delta\theta) / r$ reduces directly to the Gaussian crosswind density $\mathcal{N}(x_\perp; 0, \sigma_y^2)$ with $\sigma_y = x_\parallel / \sqrt{\kappa_\theta}$. Computed in pure NumPy using `np.i0` for $\kappa_\theta \le 50$ and the log-asymptotic expansion $\ln I_0(\kappa) = \kappa - \frac{1}{2}\ln(2\pi\kappa) + \ln(1 + \frac{1}{8\kappa} + \frac{9}{128\kappa^2})$ for $\kappa_\theta > 50$ to prevent overflow. Nominal $U_\kappa = 3.0\text{ m/s}$ [`UNSOURCED`].

### 1.3 Primary Landing Kernel: Wind-Oriented Sardoy (2008) / ELMFIRE Lognormal
In polar coordinates $(r, \Delta\theta)$:

$$K_{\text{Sardoy}}(r, \Delta\theta; U, I) = \frac{1}{r}\, f_{\text{LN}}(r; \mu, \sigma)\, h(\Delta\theta; \kappa_\theta(U)), \qquad f_{\text{LN}}(r; \mu, \sigma) = \frac{1}{r\,\sigma\sqrt{2\pi}} \exp\!\left(-\frac{(\ln r - \mu)^2}{2\sigma^2}\right)$$

with:

$$\mu(U, I) = \mu_0 + \beta_U \ln\!\left(\frac{\max(U, U_{\min})}{U_{\text{ref}}}\right) + \beta_I \ln\!\left(\frac{\max(I, I_{\min})}{I_{\text{ref}}}\right)$$

- $U_{\text{ref}} = 10.0\text{ m/s}$, $U_{\min} = 0.5\text{ m/s}$, $I_{\text{ref}} = 10{,}000\text{ kW/m}$, $I_{\min} = 50\text{ kW/m}$.
- Scaling exponents: $\beta_U = 0.75$ (bounded between Albini 1983 surface scaling $0.6$ and Sardoy et al. 2007 scaling $0.9$ summarized in Koo et al. 2010), $\beta_I = 0.15$ (bounded between Sardoy 2007 $0.10$ and Albini 1983 $0.25$) [`CALIBRATED/LITERATURE-BOUNDED`].
- Note on Perryman et al. (2013) / Pagnini & Mentrelli (2014): the dimensionless shape parameter in the wind-driven regime ($\text{Fr} > 1$) is robust at $\sigma \approx 0.71\text{–}0.83$, whereas the raw printed $\mu$ formula has an unresolved unit mismatch (see `research/kcf-spot/LITERATURE.md` in the forecast repo) because Sardoy (2008) and Perryman (2013) full texts are paywalled. We therefore do **not** apply the unverified raw Perryman $\mu$ intercept; instead, $\mu_0$ and $\sigma$ are anchored to the ELMFIRE/Sardoy lognormal structure, constrained against the Storey et al. (2020a) empirical maximum-spotting-distance distribution, and calibrated strictly on the calibration fires.

### 1.4 Comparator Physics Kernel: Speer, Quaife & Sun (2026) Exponential Survival
Derived from the 1-D steady-state Fokker-Planck advection-diffusion-burnout equation $D G'' - U G' - \lambda_b G = 0$, the downwind survival probability is:

$$S(r) = \exp(-\kappa r), \qquad \kappa(U, I) = \frac{2 \lambda_b(I)}{U + \sqrt{U^2 + 4 D \lambda_b(I)}}, \qquad \lambda_b(I) = \lambda_{b,0} \left(\frac{\max(I, I_{\min})}{I_{\text{ref}}}\right)^{-\gamma_{b,I}}$$

with radial PDF $f_{\text{Speer}}(r) = \kappa \exp(-\kappa r)$ and 2-D normalized areal density $K_{\text{Speer}}(r, \Delta\theta) = \frac{1}{r} \kappa \exp(-\kappa r) h(\Delta\theta; \kappa_\theta(U))$. Defaults: $\gamma_{b,I} = 0.25$, $D = 500\text{ m}^2/\text{s}$ [`UNSOURCED`]; $\lambda_{b,0}$ calibrated on calibration fires only. Note: the Speer, Quaife & Sun (2026) PDF was referenced via abstract/summary rather than full-text extraction; specific parameter values are therefore tagged `CALIBRATED/UNSOURCED` and the full paper is tracked in `NEEDS.md`.

### 1.5 Per-Ember Ignition Probability & Landing State
$$p_c = m_{\text{LFM}} \cdot f_{\text{state}}(r, U) \cdot P_{\text{ign}}(\text{FMC}_{\text{dead}}, U_{\text{fuel}}, T_{\text{fuel}}, \text{fuel\_class})$$

1. **Sardoy (2008) flaming-on-landing fraction $f_{\text{state}}$:** Flaming brands land near the source while charring/glowing brands dominate long distances with lower ignition efficiency:
   $$f_{\text{flame}}(r, U) = \exp\!\left(-\frac{r}{\lambda_{\text{flame}} \cdot (\max(U, U_{\min}) / U_{\text{ref}})}\right), \qquad f_{\text{state}}(r, U) = f_{\text{flame}}(r, U) + (1 - f_{\text{flame}}(r, U))\, w_{\text{char}}$$
   with $\lambda_{\text{flame}} = 400.0\text{ m}$, $w_{\text{char}} = 0.25$ [`UNSOURCED` qualitative parameterization; Sardoy 2008 PDF paywalled].
2. **Primary $P_{\text{ign}}$ — Schroeder (1969) / NFDRS (Bradshaw et al. 1983) [`SOURCED`]:**
   For 1-h fine dead fuel moisture $M = \text{FMC}_{\text{dead}}$ (%) and fuel temperature $T_f$ ($^\circ\text{C}$):
   $$Q_{\text{ig}} = 144.51 - 0.266 T_f - 0.00058 T_f^2 - 0.01 T_f M + 18.54\,(1 - e^{-0.151 M}) + 6.4 M$$
   $$\chi = \frac{344.0 - Q_{\text{ig}}}{10.0}, \qquad P_{\text{ign}}^{\text{Schroeder}} = \text{clip}\!\left(\frac{0.0000185\,\max(\chi, 0)^{3.66} - 0.00232}{0.99767},\; 0,\; 1\right)$$
   Where only ambient $T$ ($^\circ\text{C}$) and RH (%) are available (Korea ECMWF IFS), $M$ is computed using Simard (1968) equilibrium moisture content [`SOURCED`].
3. **Comparator $P_{\text{ign}}$ — Ellis (2015) wind-dependent logistic litter ignition [`UNSOURCED` coefficients; PDF paywalled]:**
   $$P_{\text{ign}}^{\text{Ellis}}(M, U_{\text{fuel}}) = \frac{1}{1 + \exp(-(c_0 + a_M M + b_U U_{\text{fuel}}))}$$
   with $a_M < 0$, $b_U > 0$ (flaming: $c_0 = 2.8, a_M = -0.35, b_U = 0.35$; glowing: $c_0 = 1.6, a_M = -0.40, b_U = 0.45$; effective $P_{\text{ign}}$ weighted by $f_{\text{flame}}$ and $1 - f_{\text{flame}}$ when combined). Because Ellis (2015, doi:10.1071/WF14048) is paywalled, these coefficients are explicitly tagged `UNSOURCED` and logged in `NEEDS.md`.
4. **Fuel classes & Korean *Pinus densiflora* caveat:**
   - **No validated firebrand ignition curve exists for Korean *Pinus densiflora*.** The `"korean_pinus_densiflora"` class therefore carries an explicit nominal multiplier `1.00` with a wide uncertainty band **`[0.45, 1.60]`**, `m_x_dead_pct = 30.0` (band `[25.0, 35.0]`), and flag `is_validated = False` [`UNSOURCED`]. Similarly, `"korean_quercus_broadleaf"` uses multiplier `0.75` (band `[0.35, 1.30]`, `is_validated = False`).
   - Other classes: `"fine_dead_default"` (`1.00`, `m_x = 25%`), `"grass"` (`1.05`, `m_x = 15%`), `"chaparral_shrub"` (`0.90`, `m_x = 20%`), `"timber_litter"` (`1.00`, `m_x = 25%`), `"wui_mixed"` (`0.85`, `m_x = 25%`, `is_validated = False`).
5. **Live fuel moisture (LFM) receptivity mask (STRICT):**
   LFM is applied **strictly as a binary receptivity mask** and is **never** multiplied into $P_{\text{ign}}$:
   $$m_{\text{LFM}} = \mathbb{I}\!\left[\text{is\_receptive\_fuel} \;\land\; (\text{FMC}_{\text{dead}} < M_{x,\text{dead}}) \;\land\; (\text{LFM} \le \text{LFM}_{\text{ext}})\right]$$
   where $\text{LFM}_{\text{ext}} = 120.0\%$ default [`UNSOURCED`], and if $\text{LFM}$ is omitted (`None`) only the first two clauses apply.

### 1.6 Road-Segment Spot-Fire Probability & Uncertainty Band
$$P_{\text{spot}, c} = 1 - \exp(-N_c\, p_c) = -\text{expm1}(-N_c\, p_c)$$

- **Poisson independence limitation:** Assuming independent single-ember ignitions underestimates ignition probability under tandem or clustered ember showers (Tian et al. 2025, *Int. J. Wildland Fire* 34(6), `10.1071/WF24133`).
- **Uncertainty band:** Each evaluation supports propagating parameter uncertainty across $(\mu, \sigma, \dot{N}_{\text{src}}, P_{\text{ign}})$ (and $(\lambda_b, D)$ for Speer) to output `(q05, q50, q95)` quantiles:
  - $\Delta\mu \in [-0.30, +0.30]$, $\Delta\sigma \in [-0.15, +0.15]$ (evaluated via a 5-point deterministic ensemble: nominal + 4 corner perturbations),
  - $\dot{N}_{\text{src}}$ multiplicative factor in $[0.50, 2.00]$ (log-uniform / 3-point),
  - $P_{\text{ign}}$ multiplicative factor from the fuel-class band (e.g., `[0.45, 1.60]` for Korean *P. densiflora*; `[0.75, 1.25]` for default fine dead fuels),
  - combined via exact outer product (`5 × 3 × 3 = 45` deterministic draws, weighted or equally spaced, taking empirical 5th/50th/95th percentiles) so uncertainty quantification runs in milliseconds on 43,826 edges.

### 1.7 Coupling with PASS-4 v3
Without modifying `src/pass4.py`, `src/pass4_memory.py`, or `src/pass4_v3.py`, `couple_pass4_v3_with_spotting` combines a `PASS4Evaluation` and class-independent $P_{\text{spot}, c}$:

$$p_{\text{passable,total}} = p_{\text{passable,v3}} \cdot (1 - P_{\text{spot}, c})$$

Because $1 - P_{\text{spot}, c} \in [0, 1]$ is identical across vehicle classes (`CIV`, `VAN`, `ENG`) and `PASS-4 v3` satisfies $p_{\text{CIV}} \le p_{\text{VAN}} \le p_{\text{ENG}}$, coupled passability strictly preserves $p_{\text{CIV,total}} \le p_{\text{VAN,total}} \le p_{\text{ENG,total}}$ and monotonic blocking. `UNKNOWN_UNOBSERVED` evaluations remain `blocked=True` with `requires_human_review=True`. Segments whose uncertainty interval `[q05, q95]` crosses the blocking threshold also set `requires_human_review=True`.

---

## 2. Two-Tier Input Evaluation (Avoiding "Prediction on a Prediction")

1. **Tier 1 (Observation -> Observation):** Strictly causal observed active-fire sources ($t_s \le t_{\text{eval}}$) + observed/reanalysis station wind and weather -> spotting kernel -> scored against real historical road-blockage and passable-road timestamps.
2. **Tier 2 (Forecast -> Observation):** Forecasted fire front -> same frozen spotting kernel -> scored against the exact same observed road-blockage logs to quantify forecast-stacking degradation.
   - *Availability note:* Pre-generated `c651` `HAZARD.json` packets on disk cover only 1-h intervals (`0..3600 s`) at `2025-03-23 01Z`, `2025-03-24 09Z`, `2025-03-25 17Z` (Uiseong) and `2025-03-25 19Z/23Z`, `2025-03-26 08Z` (Yeongdeok), which do not overlap the `RD1–RD12` blockage timestamps (`2025-03-25 06:30–13:00Z`), and no external agency forecast archive (NIFoS, WRF-SFIRE) exists on disk for the evaluation fire timestamps (logged in `NEEDS.md`). Therefore, Tier 2 uses the repository's existing standalone causal kinematic wind-ellipse front propagator (`src/pass4_v3.propagate_fire_front_upstream(..., mode="wind_ellipse")`) issued at fixed forecast lead `L = 60 min` prior to `t_eval` (using only fire observations with $t_s \le t_{\text{eval}} - L$), sampling the propagated ellipse centers as forecasted active sources, plus evaluating `c651` packet timestamps separately where spatial overlap permits. This is explicitly labeled as a causal kinematic wind-ellipse forecast comparator, not an agency spread forecast.

---

## 3. Calibration vs. Hold-Out Fire Split

Zero parameter tuning is allowed on any hold-out fire.

| Fire | Role | Road-Blockage / Passable Source | Causal Active-Fire Source (Tier 1) | Weather / Fuel Inputs | Hold-Out / Notes |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **Camp Fire 2018** | Calibration | `kcf-camp/out/test1_road_state.csv` (`195` `ROAD_CLOSED`, `23` `ROAD_PASSABLE`) + `burnovers_tn2252.csv` (`23` burnover sites) | `kcf-camp/data/observations_dedup.csv` (`1,596` `FIRE_ARRIVAL` -> `784` strict after exact `500 m / ±60 min` hold-out) | `rlf_camp_2018.json` hourly 10-m wind; regime `FMC=5%`, `T=18°C` (no local RH/temp/gust file on disk; logged in `NEEDS.md`) | Exact `500 m / ±60 min` hold-out matching `score_tests12.py`; `15-min` primary tolerance |
| **Uiseong-Andong 2025** | Calibration | `kcf-roadcut/validation.json` `RD1–RD8` restricted strictly to `uiseong_andong_2025` grid cells + hourly pre-blocking open checkpoints (`06:00 KST` to `t_rec - 30 min`) | `kcf-replay/fire_discs.json` (`5,138` VIIRS/MODIS/AHI discs, $t_s \le t_{\text{eval}}$) | Exact KMA ASOS hourly wind/gust (`136, 276, 277, 278`) + `KFS_01` ECMWF IFS `T_2m, RH_2m` -> Simard EMC | Yeongdeok-side Route 30 cells excluded from calibration; `KFS_01` `375 m` TOA raster for FSS |
| **Yeongdeok 2025** | Hold-out (zero tuning) | `kcf-roadcut/validation.json` `RD9–RD12` (`4` local roads) + hourly pre-blocking open checkpoints (`06:00 KST` to `t_rec - 30 min`) | `kcf-replay/fire_discs.json` ($t_s \le t_{\text{eval}}$) | Exact KMA ASOS hourly wind/gust + `KFS_01` ECMWF IFS `T_2m, RH_2m` | `KFS_01` `375 m` TOA eastern columns (`x >= 1,121,250`) for FSS |
| **Uljin-Samcheok 2022** | Hold-out (zero tuning) | **MISSING** — Route 7 & Donghae Expressway timestamped blockage log not present on disk (logged in `NEEDS.md`; zero fabricated timestamps) | `kcf-spot/DATA/firms/viirs-{snpp,jpss1}_2022_Republic_of_Korea.csv` (`2,221` rows) | `kcf-spot/WORK/wind/KFS_02.json` hourly wind/gust; regime `FMC=8%`, `T=12°C` (logged in `NEEDS.md`) | Spatial FSS only against `KFS_02_pswt_ok_toa.tif` (`375 m`) |
| **Lahaina 2023** | Hold-out (zero tuning) | `wfg-road-lost-first/fires/lahaina_2023/inputs/events.csv` (`22` geocoded timestamped `cause_fire=yes` `ROAD_BLOCKED`, `1` `BURNOVER`, `3` `ENTRAPMENT`) + 30-min pre-blocking open checkpoints (`15:00 HST` to `t_rec - 60 min`) | `wfg-road-lost-first/fires/lahaina_2023/inputs/points.csv` (`168` FSRI Appendix 6.13 timed points) | `rlf_lahaina_2023.json` hourly 10-m wind (ERA5 `~9 m/s`); regime `FMC=5%`, `T=30°C` (logged in `NEEDS.md`) | Primary `500 m / ±60 min` hold-out (`39/168` kept); sensitivity `250 m / ±30 min` (`97/168` kept) due to compact 2 km town extent |
| **Palisades 2025** | Hold-out (qualitative / sparse) | `wfg-road-lost-first/fires/palisades_2025/inputs/events.csv` (`1` `ROAD_BLOCKED`, `1` `BURNOVER`, `3` `ENTRAPMENT` with `cause_fire=yes`; `4` `unclear`; `5` `cause_fire=no` traffic-only) | `detections.csv` (`2,227` VIIRS) + `points.csv` (`2`) | `rlf_palisades_2025.json` hourly 10-m wind; regime `FMC=5%`, `T=20°C` (logged in `NEEDS.md`) | Sparse VIIRS revisit & small fire-caused `n`; reported primarily as qualitative/diagnostic check |

*Active-source area convention in replay:* Point observations and 375 m VIIRS discs use $A_s = 375^2 = 140{,}625\text{ m}^2$. Coarse MODIS (`1000 m`) and AHI (`2000 m`) discs represent sub-pixel active fires (Hall et al. 2023; Li et al. 2020) rather than solid filled flame sheets, so they are assigned $A_s = \min(\pi r_s^2,\, 4 \times 375^2)$ (`562,500 m²` cap) [`UNSOURCED` sub-pixel assumption].

---

## 4. Calibration Procedure (Calibration Fires Only)

Parameters calibrated strictly on Camp Fire 2018 + Uiseong-Andong 2025 (zero access to hold-out fires):
- **Primary Sardoy/ELMFIRE lognormal:** grid search over:
  - $\mu_0 \in \{4.8, 5.2, 5.6, 6.0, 6.4\}$ (reference medians $121, 181, 270, 403, 602\text{ m}$ at $U = 10\text{ m/s}, I = 10\text{ MW/m}$),
  - $\sigma \in \{0.75, 0.90, 1.05\}$,
  - $\kappa_{\theta,\max} \in \{4.0, 8.0, 16.0\}$,
  - $n_0 \in \{10^{-6}, 3\times 10^{-6}, 10^{-5}, 3\times 10^{-5}, 10^{-4}, 3\times 10^{-4}, 10^{-3}, 3\times 10^{-3}, 10^{-2}\}\text{ embers}\cdot\text{m}^{-2}\cdot\text{s}^{-1}$,
  - `dt = 3600.0 s` (1-h hazard accumulation interval), `A_c = 375^2 m^2` (standard 375 m road cell).
- **Comparator Speer exponential:** same `kappa_theta_max` and `n_0` grid over $\lambda_{b,0} \in \{0.005, 0.015, 0.030, 0.060\}\text{ s}^{-1}$.
- **Selection objective (strictly proper scoring rule):** minimize pooled calibration balanced Brier score (equal weight on Camp Fire 2018 and Uiseong-Andong 2025) evaluated on point-in-time `P_block(t_obs)` (no label-dependent time-interval peaking), subject to the Storey et al. (2020a) single-fire maximum-distance sanity check (`0.3 <= mean_max_km <= 2.5` and `1.0 <= p95_max_km <= 10.0` under `n = 13` spots).
- **Operating threshold $\tau^*$:** selected on Camp Fire 2018 calibration ROC curve as the highest threshold achieving recall `>= 0.80` (`>= 156/195`) — also reporting threshold sweeps over $\tau \in \{0.01, 0.02, 0.05, 0.10, 0.15, 0.20, 0.25, 0.30, 0.40, 0.50, 0.60, 0.70, 0.80, 0.90\}$.

---

## 5. Four Head-to-Head Baselines

- **B1 — Fire arrival only:** Direct causal fire presence in the road cell (`M0` on Camp Fire; raw disc overlap `dist <= r_s` on Korea/Lahaina/Palisades). Binary `P_block in {0, 1}`.
- **B2 — Existing static isotropic safety buffer:** Exact `MR` from `kcf-camp/model.py` (`R5 = 3,800 m`, `R8 = 5,000 m`, piecewise-linear travel `(0,0) -> (300 min, 3800 m) -> (480 min, 5000 m)`, permanent once crossed). Camp Fire reference: `170/195` blockages caught, median `118.8 min` (~119 min) early, `22/23` (`95.7%`) passable roads falsely blocked. On Korea, both fixed `MR` (`3.8/5.0 km`) and adaptive-spread `MEASURED` (`run_exp6_pass4_v2.py`) are reported, with fixed `MR` as the uniform cross-fire B2 reference and `MEASURED` as the Korea-specific comparator. Binary `P_block in {0, 1}`.
- **B3 — Albini deterministic maximum-distance downwind wedge:** Albini (1983) surface-fire $D_{\max}(U, I, H)$ using verified `firelab/behave` `src/behave/spot.cpp` equations ($I = 10\text{ MW/m}$, $H = 10\text{ m}$; sensitivity $I = 30\text{ MW/m}$), flagging any road cell within $r \le r_s + D_{\max}$ and $|\Delta\theta| \le 22.5^\circ$ of an active causal source ($\tau_s \le \tau_{\text{res}}$), or direct overlap $r \le r_s$. Binary `P_block in {0, 1}`.
- **B4 — Proposed calibrated spotting kernel × $P_{\text{ign}}$:**
  - `B4_standalone`: `P_block = 1 - (1 - B1) * (1 - P_spot,c)` (Sardoy/ELMFIRE lognormal primary + Speer exponential comparator + Ellis $P_{\text{ign}}$ comparator).
  - `B4_coupled_v3`: `p_passable_total = p_passable_v3 * (1 - P_spot,c)`, `P_block = 1 - p_passable_total` using frozen `src/pass4_v3.py` (`upstream_mode="none"`, `VehicleClass.CIV`, plus `VAN`/`ENG` monotonicity check).

---

## 6. Metrics, Sensitivity Checks & Hard Failure Gates

### 6.1 Metrics
- False-block rate on passable roads at `>= 80%` recall (`>= 156/195` on Camp Fire), plus Wilson 95% CI.
- **Brier score** and **Brier Skill Score (BSS)** vs. B2 ($\text{BSS} = 1 - \text{BS}_{\text{B4}} / \text{BS}_{\text{B2}}$), always computed on single point-in-time `P_block(t_obs)` (never label-dependent interval extrema) to keep the scoring rule strictly proper.
- 5-bin reliability diagrams and Expected Calibration Error (ECE).
- ROC-AUC and PR-AUC (where both classes are present).
- **Fractions Skill Score (FSS)** (Roberts & Lean 2008) on 375 m grids at neighborhood widths `1 cell (375 m)`, `3 cells (1,125 m ≈ 1 km)`, and `5 cells (1,875 m ≈ 2 km)` for Uiseong-Andong 2025, Yeongdeok 2025, Uljin-Samcheok 2022, and Camp Fire 2018.
- Median + IQR lead time (`t_obs - t_first_blocked`) before observed blockage (minutes).
- Burnover-site recall (Camp Fire `23` NIST TN 2252 sites; Lahaina `LAH-E015` + `3` entrapments; Palisades `E09` + `3` entrapments).
- Bootstrap 95% CIs (`B = 1,000`, fixed seed `42`): by report within each fire and pooled across fires (plus cluster/fire-level bootstrap across hold-out fires).

### 6.2 Interval-Censored Timestamp Uncertainty
Observations are treated as interval-censored `[t_obs - tol, t_obs + tol]`. Primary scoring uses `tol = 15 min`; sensitivity checks run at `tol in {5, 30, 60} min`.
- For **thresholded recall** at tolerance `tol`: a blocked event is a `HIT` if the model blocks within `[t_obs - tol, t_obs + tol]` (or `C_first <= t_obs + tol` for permanent-latching / cumulative variant, reported alongside instantaneous state).
- For **thresholded false-block rate** at tolerance `tol`: a passable event is a `FALSE_BLOCK` if blocked at `t_obs` (and also report `min` over `[t_obs - tol, t_obs + tol] >= tau` and `C_first <= t_obs - tol` for exact parity with `kcf-camp/score_tests12.py`).
- Proper probabilistic scores (Brier, BSS, AUC, ECE) always evaluate strictly at `t_obs`.

### 6.3 Hard Failure Gates (Reported Honestly as PASS/FAIL)
- **Gate (a):** **FAIL** if B4's false-block rate on Camp Fire passable roads (`n = 23`) is **NOT strictly lower** than B2's `22/23` (`95.7%`, i.e., `<= 21/23`) at `>= 80%` recall (`>= 156/195`).
- **Gate (b):** **FAIL** if BSS vs. B2 is `<= 0` on hold-out fires (evaluated both per quantitative hold-out fire — Yeongdeok 2025 and Lahaina 2023 — and pooled; any `<= 0` is reported honestly as FAIL).
- **Gate (c):** **FAIL** if evaluating all road segments exceeds **`10.0 seconds`** per forecast update on **1 CPU core** (`OMP/OPENBLAS/MKL/VECLIB/NUMEXPR_NUM_THREADS=1`) for the Uiseong-Andong-scale graph (`23,158` nodes, `43,826` edges).

---

## 7. Scientific Honesty & Claims Guardrail
1. Label all replay outputs as **model outputs on reconstructed timing**.
2. **Never** claim real-time satellite detection of individual spot fires.
3. **Never** claim causal attribution of a specific historical road blockage to ember spotting.
4. **Never** claim a validated Korean pine (*Pinus densiflora*) ignition curve.
5. **Never** describe this model as "a physics model running in under 10 s"; state **"an analytic kernel calibrated to physics models"**.
6. Cite Storey et al. (2020a, *IJWF* 29:459–472) accurately for the `0.9 km` mean / `3.9 km` 95th percentile max-spot numbers and Storey et al. (2020b, *Fire* 3(2):10) for multi-modal distance distributions.
7. Exact repository terminology throughout: `"blocked"` (never `"closed"` or `"cut off"` in prose), `"time interval"`, `"safety buffer"`, `"human review"`, `"burned area"`.

---

## Amendment 1 (Pre-Benchmark, 2026-12-18) — Emission-Flux Grid Dimensional Scale
During unit-test dimensional verification of `src/spotting_kernel.py` (**prior to writing or executing any benchmark script or viewing any fire score**), we noted that for a single 375 m source cell over $\Delta t = 3600\text{ s}$, $A_s \Delta t = 375^2 \times 3600 = 5.0625 \times 10^8\text{ m}^2\cdot\text{s}$. At $n_0 = 10^{-4}\text{ embers}\cdot\text{m}^{-2}\cdot\text{s}^{-1}$, a single cell emits $\sim 5.06 \times 10^4$ embers/h, saturating $P_{\text{spot}} = 1 - \exp(-\lambda_c)$ to $1.0$ even at the lower end of the original grid ($10^{-6}\text{ m}^{-2}\text{s}^{-1}$ gives $\sim 506$ embers/cell-h). Consistent with Storey et al. (2020a)'s order of magnitude ($\sim 13$ spots per fire snapshot), the calibration grid for $n_0$ in Section 4 is shifted/extended prior to benchmarking to:
$$n_0 \in \{10^{-11}, 3\times 10^{-11}, 10^{-10}, 3\times 10^{-10}, 10^{-9}, 3\times 10^{-9}, 10^{-8}, 3\times 10^{-8}, 10^{-7}, 3\times 10^{-7}, 10^{-6}, 3\times 10^{-6}, 10^{-5}\}\text{ embers}\cdot\text{m}^{-2}\cdot\text{s}^{-1}$$
All other protocol rules, splits, baselines, metrics, and hard failure gates remain unchanged.
