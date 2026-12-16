# Frozen Protocol: Experiment 6 Review-Solver Verification (`PROTOCOL_EXP6_REVIEW_SOLVER.md`)

**Branch:** `exp6-pass4-and-certbind` (base `main` untouched at `94b3701`; parent `d10ade4`)  
**Frozen prior to:** Writing or running implementation benchmarks for Phases A, B, and C.  
**Purpose:** Pre-register equations, data sources, constant provenance, train/calibration/test splits, invariant definitions, and PASS/FAIL gates addressing the four open technical gaps raised in the 27 Nov 2026 technical review (Proofs 1–4). No email reply is drafted or sent. No constant or threshold is tuned on held-out test sets after execution.

**Scope & Framing Notice:** Every reported metric is strictly **model output in retrospective replay or simulated scenarios** on public or read-only reconstructed inputs. No claim of real-world operational outcomes or safety is made. Terminology follows project standards strictly: roads are **blocked**, temporal spans are **time intervals**, and `leave-by`, `safety buffer`, `burned area`, and `human review` are used consistently.

**External Data Reachability Note:** `/Users/jp/Desktop/wildfire` is not present on disk in this environment (`No such file or directory`). All data reads use existing committed repository caches (`data_cache/`) and existing read-only external directories (`/Users/jp/wildfireguardian-forecast/`, `/Users/jp/Desktop/wildfire-route-evidence/`, `/Users/jp/Desktop/wfg-road-lost-first/`, `/Users/jp/Desktop/wfg-software-max/`) without modifying any of them.

**Immutability Guardrails:** Never modify `data_cache/`, `results/`, `src/korean_fuel_physics.py`, `src/pass4.py`, `src/pass4_memory.py`, `src/pass4_v3.py`, `src/solvers.py`, `src/ctm_traffic.py`, or any frozen Exp I–V script. All new code is placed in additive `*_v2.py` or `exp6_*` modules and all new outputs in `results_exp6/`.

---

## Phase A: Continuous Combustion & Radiation Physics + Korean Stand Coupling (Proofs 2 & 4)

**Modules:** `src/korean_fuel_physics_v2.py`, `scripts/run_exp6_fuel_physics_v2.py`  
**Output JSON:** `results_exp6/exp6_fuel_physics_v2_results.json`

### A.1 Frozen Equations & Constants (Zero Post-Hoc Tuning)
Imported verbatim from frozen `src/korean_fuel_physics.py` (and `campbell_butler_delta` from `src/pass4.py`):

1. **Continuous CFB-Blended Flame Length** ($\text{CFB} \in [0, 1]$, $I_B \ge 0$):
   $$L_f(\text{CFB}, I_B) = (1 - \text{CFB}) \cdot L_{\text{Byram}}(I_B) + \text{CFB} \cdot L_{\text{Thomas}}(I_B)$$
   - $L_{\text{Byram}}(I_B) = 0.0775\, I_B^{0.46}$ (Andrews & Rothermel 1982; Rothermel 1991, opened).
   - $L_{\text{Thomas}}(I_B) = 0.0266\, I_B^{2/3}$ (Rothermel 1991, opened).
   - Exact crossover intensity: $I_{\text{cross}} = (0.0775 / 0.0266)^{1 / (2/3 - 0.46)} \approx 176.6826\text{ kW/m}$.
   - Analytical invariants: exact recovery at $\text{CFB}=0$ (Byram) and $\text{CFB}=1$ (Thomas); strictly increasing in $I_B > 0$ for all $\text{CFB} \in [0,1]$; strictly increasing in $\text{CFB} \in [0,1]$ for all $I_B > 177\text{ kW/m}$ (since $177 > I_{\text{cross}}$).

2. **Finite-Optical-Depth CFB-Blended Emissive Power** ($\text{CFB} \in [0, 1]$, $D_f \ge 0$):
   $$T_f(\text{CFB}) = (1 - \text{CFB})\, T_{\text{surf}} + \text{CFB}\, T_{\text{crown}}$$
   $$E(\text{CFB}, D_f) = \left(1 - e^{-k D_f}\right) \sigma\, T_f(\text{CFB})^4$$
   - $\sigma = 5.670374419 \times 10^{-11}\text{ kW m}^{-2}\text{ K}^{-4}$ (exact SI/CODATA 2018).
   - $k = 0.7\text{ m}^{-1}$ (Butler 2014, *IJWF* 23(3), p. 299 Fig. 3 caption; range $0.2\text{--}1.0\text{ m}^{-1}$ p. 300, opened).
   - $T_{\text{surf}} = 1200.0\text{ K}$ primary (Cohen & Butler 1998 p. 83; Butler 2014 Table 1, opened), with $T_{\text{surf,low}} = 1078.0\text{ K}$ sensitivity bound (Butler et al. 2016 Table 5 p. 85, opened).
   - $T_{\text{crown}} = 1400.0\text{ K}$ (Butler 2010 p. 5, opened).
   - Flame depth $D_f$: measured field $D_f$ when provided; otherwise $D_f = R_{\text{eff}} \cdot \tau_r(\text{CFB})$ where $\tau_r(\text{CFB}) = (1 - \text{CFB})\,\tau_{r,\text{surf}} + \text{CFB}\,\tau_{r,\text{crown}}$, with $\tau_{r,\text{surf}} = 12.0\text{ s}$ (median of $n=7$ surface burns in Frankman et al. 2013 Table 2, opened; compare Butler et al. 2016 p. 7 RxCADRE S5 $12.3\text{ s}$ / L2G $10.0\text{ s}$) and $\tau_{r,\text{crown}} = 50.0\text{ s}$ (Frankman et al. 2013 Table 2 Mill Creek crown burn, opened; non-Korean proxy, with $\tau_r \in \{10, 30, 50\}\text{ s}$ and optically thick $D_f = \infty$ sensitivity reported).
   - Analytical invariants: exact $E = 0$ at $D_f = 0$; strictly increasing in $D_f > 0$ (prior to float64 saturation) and in $\text{CFB} \in [0, 1]$ whenever $T_{\text{crown}} > T_{\text{surf}}$ and $D_f > 0$.

### A.2 Field Validation Against Exp V's 21 Published Burns
Exact same field inputs as `scripts/run_exp5_fuel_physics_audit.py` ($H = 18{,}608\text{ kJ/kg}$):
- 12 Frankman et al. (2013) Table 2 burns (7 Surface: $\text{CFB}=0$; 3 Brush: $\text{CFB}=0$; 2 Crown: $\text{CFB}=1$). For Rombo 2 where $D_f$ is blank in Table 2, primary v2 uses measured $R \cdot \tau_r = 0.16 \times 40.0 = 6.40\text{ m}$ from the same Table 2 row (opened), and optically thick $D_f = \infty$ ($\varepsilon = 1$) is reported alongside.
- 4 Butler et al. (2016) RxCADRE 2012 low-intensity surface plots ($\text{CFB}=0$, measured $D_f \in \{0.75, 1.30, 2.30, 1.50\}\text{ m}$), evaluated at both $T_{\text{surf}} = 1200\text{ K}$ (primary) and $1078\text{ K}$ (sensitivity bound) against measured $E_{F,\text{mean}}$ (and $E_{F,\text{max}}$).
- 3 Morandini et al. (2006) stand-off shrub distances ($d \in \{5, 10, 15\}\text{ m}$, $L_f = 2.5\text{ m}$, $z_r = 1.0\text{ m}$, $D_f = 2.5\text{ m}$ per `run_exp5_fuel_physics_audit.py`, $\text{CFB}=0$; both $W = 20\text{ m}$ and $W = 3.5 L_f$, and both $1200\text{ K}$ and $1078\text{ K}$).
- 2 ICFME crown fire benchmarks (average $200.0$ and peak $290.0\text{ kW/m}^2$, $\text{CFB}=1$, $D_f = 21.5\text{ m}$ midpoint of $18\text{--}25\text{ m}$ flames).

Compare side-by-side `v1` (Byram $L_f$, fixed $T_f = 1200\text{ K}$, $\varepsilon = 1.0$) vs `v2` (primary $T_{\text{surf}} = 1200\text{ K}$, $T_{\text{crown}} = 1400\text{ K}$, $k = 0.7\text{ m}^{-1}$, plus $1078\text{ K}$ sensitivity) median and range of `model / measured` ratios for:
(a) surface flame length (Frankman $n=7$ surface; plus RxCADRE $n=4$ and brush $n=3$),  
(b) crown flame length (Frankman $n=2$ Rat/Mill Creek),  
(c) thin surface emissive power (RxCADRE $n=4$ $E / E_{F,\text{mean}}$),  
(d) vigorous surface/brush irradiance (Frankman $n=6$: Ichauway 1–3, Rombo 2, Leadore 1–2),  
(e) crown peak irradiance (Frankman Rat/Mill Creek + ICFME peak, $n=3$; plus ICFME average reported explicitly),  
(f) stand-off shrub flux (Morandini $n=3$).

### A.3 Korean Stand-Type (`임상`) Steep-Slope Standoff & Korea `RD1–RD12` Shift
- Stands: `PINUS_DENSIFLORA`, `PINUS_DENSIFLORA_MANAGED`, `MIXED_STAND`, `QUERCUS_BROADLEAF` (`apply_unsourced_stand_ros_factor=False`).
- Grid: $R_{\text{ref}} \in \{0.15, 0.50, 1.00\}\text{ m/s}$, $\theta \in \{0^\circ, 20^\circ, 30^\circ\}$ ($\text{slope\%} = 100 \tan\theta \in \{0.0\%, 36.4\%, 57.7\%\}$), $U \in \{3.0, 7.0, 12.0\}\text{ m/s}$ (Campbell–Butler 2022 Light / Moderate / High wind bins, `burn_condition="extreme"`), $\text{FMC} = 0.06$ (dry spring, central fuel bounds; `low`/`high` and $W \in \{20, 375\}\text{ m}$ reported).
- Compute exact $D_{\text{safe}}(7\text{ kW/m}^2)$ and $\Delta_{\text{sw}}(\theta, U) \cdot D_{\text{safe}}(7\text{ kW/m}^2)$.
- Verify exact analytical ratio $I_0(\text{managed}, \text{central}) / I_0(\text{unmanaged}, \text{central}) = (6.9 / 3.8)^{1.5} \approx 2.4468$ ($2.45\times$).
- Quantify road-blocking time shift $\Delta T_{\text{block}}(e)$ on March 2025 Korea `RD1–RD12` (`load_korea_dataset()`, 386 unique cells, exact KMA ASOS coords, `fire_discs.json` at 10-min ticks `2025-03-25 06:00` to `2025-03-26 08:00 KST`, both `none` and `wind_ellipse` upstream fronts, using local $R_{\text{eff}} = \max(0.40, 0.10 U)$ and $W = 20\text{ m}$ + $W = 375\text{ m}$ sensitivity) when switching between `PINUS_DENSIFLORA`, `PINUS_DENSIFLORA_MANAGED`, and `QUERCUS_BROADLEAF`, alongside continuous analytical $\Delta T_{\text{block}} = \Delta(\Delta_{\text{sw}} D_{\text{safe}}) / R_{\text{eff}}$ to separate true physical standoff differences from 2 km AHI / 10-min discretization.

### Pass Criterion (`A-1`)
1. Exact CFB limit recovery (abs diff `<= 1e-12`) and strict monotonicity in $I_B > 0$, $\text{CFB} \in [0, 1]$ (for all $I_B > 177\text{ kW/m}$), and $D_f > 0$.
2. Crown flame-length median ratio moves from `~0.50x` into `[0.80x, 1.80x]` without degrading surface flame-length ratio (`v2` matches `v1` at `CFB = 0`).
3. RxCADRE thin-surface emissive power bias drops by `>= 30%` vs fixed `1200 K, eps = 1.0`. Pre-registered primary bias metric: relative reduction in `median(|E_model / E_meas - 1|)` and `mean(|E_model - E_meas|)` (also reporting raw `median ratio` and `mean ratio` reductions transparently at both `1200 K` and `1078 K`).
4. Crown peak irradiance median ratio moves from `0.41x` into `[0.70x, 1.25x]`.
5. Analytical $I_0$ ratio matches $(6.9/3.8)^{1.5}$ within `1e-9` and Korea `RD1–RD12` stand-type shifts are reported for both corridor-level and cell-level `T_block(e)`.

---

## Phase B: Satellite Arrival-Time Uncertainty & Conformal Safety Buffer (Proof 1)

**Modules:** `src/satellite_uncertainty.py`, `scripts/run_exp6_satellite_conformal.py`  
**Output JSON:** `results_exp6/exp6_satellite_conformal_results.json`

### B.1 Empirical Early-Arrival Residual Extraction & Bound Decomposition
Paired residual definition:
$$r_i = \hat{T}_{\text{sat}}(e_i) - T_{\text{ground}}(e_i)$$
where $r_i > 0$ means satellite arrival was optimistically late (dangerous early ground arrival).

Read-only datasets paired (zero modification):
1. **Camp Fire 2018 (`load_camp_dataset()`):** 195 NIST `ROAD_CLOSED` observations (`test1_road_state.csv`) and 23 NIST TN 2252 burnover initiations (`burnovers_tn2252.csv`), paired against:
   - **VIIRS 375 m** (`wfg-road-lost-first/fires/camp_2018/inputs/detections.csv`, S-NPP + NOAA-20, matching radius `375.0 m` primary, plus `265.17 m` sensitivity; truncated at `2018-11-11 00:00 UTC`).
   - **VIIRS 375 m + GOES-16 FDCC 2,000 m** (`wfg-road-lost-first/raw/camp_2018/goes/goes16_fdcc_pixels_bbox.csv`, `kept=1`, `scan_end_utc`, radius `2000.0 m`) — multi-sensor polar+geostationary analog to Korea `fire_discs.json`.
   - **Strict 375 m field arrival** (`C_M0_strict` / `C_MR_strict` from `test1_road_state.csv`, for comparison against the earlier KCF arrival field).
2. **March 2025 Korea `RD1–RD12` (`load_korea_dataset()`):** 12 officially recorded corridor road-blocking timestamps, paired against:
   - **VIIRS 375 m only** (`fire_discs.json` filtered to `r_m <= 500 m`, i.e., `375 m` FIRMS-N/N20; unmatched corridors right-censored and reported honestly).
   - **Full `fire_discs.json`** (VIIRS 375 m + MODIS 1,000 m + AHI 2,000 m, `5,138` discs, `dist <= r_m`).

For each matched event, decompose against the theoretical interval-censoring bound:
$$B_{\text{censor}, i} = \Delta t_{\text{lag}, i} + \frac{r_{\text{pix}, i}}{R_{\text{eff}, i}}$$
- $\Delta t_{\text{lag}, i}$: exact observed preceding overpass gap (or time since fire ignition if matched on the initial overpass: Camp ignition `2018-11-08 06:15 PST`; Korea `fire_discs` earliest stamp `2025-03-22 04:22 UTC`), with distinct overpasses clustered within `<= 15 min` for polar VIIRS swaths (and exact per-scan cadence for GOES/AHI).
- $r_{\text{pix}} = 375 / \sqrt{2} \approx 265.165\text{ m}$ for VIIRS (and matched sensor $1000/\sqrt{2}$ for MODIS, $2000/\sqrt{2}$ for GOES/AHI when multi-sensor; both sensor-specific and VIIRS-reference bounds reported).
- $R_{\text{eff}, i} = \max(0.40, 0.10\, U_i)$ using strictly causal local wind at $T_{\text{ground}, i}$ (plus fixed $R_{\text{eff}} = 0.50\text{ m/s}$ sensitivity).
- Report exact excess $r_i - B_{\text{censor}, i}$ (capturing occlusion/smoke/offset beyond revisit + pixel quantization).

### B.2 Split-Conformal One-Sided Safety Buffer & 1-Lipschitz Leave-By Verification
- Exact finite-sample split-conformal upper quantile on calibration residuals $r_1, \dots, r_n$ at $\alpha \in \{0.10, 0.05\}$:
  $$k = \lceil (n + 1)(1 - \alpha) \rceil, \qquad q_{1-\alpha} = \begin{cases} r_{(k)} & \text{if } k \le n, \\ +\infty & \text{if } k > n \text{ (mandatory human review).} \end{cases}$$
  Non-negative safety buffer $q^+_{1-\alpha} = \max(0, q_{1-\alpha})$ (never shifts a blocking time later).
- Strictly causal / zero-leakage splits:
  1. Camp Fire chronological 50/50 split (sorted by `(t_ground, obs_id)` ascending; cal = earlier half, test = later half) for VIIRS `ROAD_CLOSED`, VIIRS+GOES `ROAD_CLOSED`, `C_M0_strict`, `C_MR_strict`, and VIIRS+GOES / VIIRS burnovers.
  2. Fire-grouped cross-fire split: Calibrate on Camp Fire 2018 -> test on March 2025 Korea `RD1–RD12` (VIIRS -> VIIRS, and VIIRS+GOES -> full `fire_discs`), plus reverse Korea -> Camp (explicitly flagging $q_{1-\alpha} = +\infty$ when $k > n$).
  3. Korea chronological 50/50 split (`n_cal = 6`, explicitly documenting finite-sample $k > n$ **human review** trigger).
- Report on each held-out split: `n_cal`, `n_test`, `q_{1-alpha}` (raw and clamped, minutes), empirical coverage (`r_i <= q^+`), exact 95% Wilson CI, baseline false-safe count (`r_i > 0`), residual false-safe count (`r_i > q^+`), false-safe risk eliminated (`1 - miss_buf / miss_raw`), and whether **human review** is triggered (including extreme wind / revisit-gap exceedances).
- **Theorem 1 (1-Lipschitz Leave-By Propagation):** On `camp_0830` and `uiseong_1400` real graphs (plus synthetic dynamic graphs), evaluate:
  1. Exact static-duration one-way backward leave-by $t^*_{\text{oneway}}(v)$ under $\hat{B}$ vs $B^{(q)} = \max(0, \hat{B} - q)$ vs bounded perturbation $B^{\text{true}} \ge \max(0, \hat{B} - q)$ (and matching `VBlock`): verify $t^*_{\text{true}}(v) \ge t^*_{\text{buf}}(v)$ and, whenever $t^*_{\text{hat}}(v) \ge q$, $t^*_{\text{true}}(v) \ge t^*_{\text{hat}}(v) - q$.
  2. Exact round-trip leave-by (`eval_round_trip_all_villages`) under $G^{(q)}$ vs $G^{\text{true}}$: verify $t^*_{\text{true}}(v) \ge t^*_{\text{buf}}(v)$ (and report median leave-by shift in minutes and number of villages becoming infeasible at $t_0 = 0$).

### Pass Criterion (`B-1`)
1. Zero causal leakage verified by test (perturbing held-out test residuals leaves $q_{1-\alpha}$ bit-exact identical).
2. Theorem 1 (1-Lipschitz leave-by propagation) holds with `0` algebraic violations across all evaluated villages.
3. Honest reporting of small-sample coverage, 95% Wilson CIs, non-stationarity / revisit-gap effects, and all cases where exceedances trigger **human review**.

---

## Phase C: Routing Fixes — `HazardMemoryV2`, Closed-Loop De-Duplication & `PASS-4 -> P3` Coupling (Proof 3)

### C.1 Lattice-Projected `HazardMemoryV2`
**Modules:** `src/pass4_memory_v2.py`, `scripts/run_exp6_pass4_memory_v2.py`  
**Output JSON:** `results_exp6/exp6_pass4_memory_v2_results.json`

- Wraps `evaluate_pass4_v3_point` (from `src/pass4_v3.py`) and frozen `HazardMemory` (from `src/pass4_memory.py`) without modifying either.
- Post-update conservative monotone lattice projection at each `(segment_id, t_eval_s)`:
  $$\tilde{p}_{\text{ENG}} = p_{\text{ENG}}, \qquad \tilde{p}_{\text{VAN}} = \min(p_{\text{VAN}}, \tilde{p}_{\text{ENG}}), \qquad \tilde{p}_{\text{CIV}} = \min(p_{\text{CIV}}, \tilde{p}_{\text{VAN}})$$
  with consistent monotone `blocked` flags (`b_ENG = ev_ENG.blocked`, `b_VAN = ev_VAN.blocked or b_ENG or (p_tilde_VAN < tau)`, `b_CIV = ev_CIV.blocked or b_VAN or (p_tilde_CIV < tau)`), `p_blocked = 1 - p_tilde`, `speed_factor = 0.0` if newly blocked (preserving `CIV <= VAN <= ENG`), status set to `PERSISTENT_HAZARD` (if unobserved) or `BLOCKED` (if observed) when newly blocked, and `requires_human_review` preserved (`or`'d, never cleared).
- Re-run all 12 blackout scenarios from `scripts/run_exp6_pass4_v3.py` (Camp 218 sites & Korea 386 sites × Modes 1 & 2 × `30 / 60 / 120 min`, `wind_ellipse`), plus baseline side-by-side `HazardMemory` v1 check to verify exact before/after at `yeongdeok_2025:2510 @ 19:10 KST`, plus full Korea `RD1–RD12` (`157` ticks) non-blackout monotonicity check, and 2-run deterministic replay SHA-256 verification.

**Pass Criterion (`C-1`):** `0` class-monotonicity violations across all ticks (specifically verifying `yeongdeok_2025:2510 @ 19:10 KST` is fixed), `0` silent false-OPENs under blackout, `0` burnout-cap violations, `100%` stale human-review flagging, and bit-exact deterministic replay SHA-256.

### C.2 De-Duplicated Closed-Loop Replanning
**Module:** `scripts/run_exp6_closed_loop_v2.py`  
**Output JSON:** `results_exp6/exp6_closed_loop_v2_results.json`

- Keeps the **exact** received-only `CausalTelemetryFeed`, `CausalFeedTopology`, ground-truth simulator, AST zero-clairvoyance check, hidden-future invariance check, and 40 held-out OOS worlds (`camp_0830`, `uiseong_1400`, `lahaina_1500`, `lahaina_1520` × `n_oos = 10`, `n_cal = 20`, `delta_replan_s = 300`, `base_seed = 7026000 + idx_s * 1000`) from `scripts/run_exp6_closed_loop_clean.py`.
- Two pre-registered controller fixes (no post-hoc tuning on OOS):
  1. **Residual Innovation Bound (eliminating double-counted uncertainty stacking):**
     - Planning-time `alpha_e3` is the `E3` calibration envelope's peak speed multiplier (`max_m wind_speed_mult` from the `n_cal = 20` calibration worlds, strictly `t = 0`).
     - Observed causal spread ratio `hat_alpha_obs(t)` is the robust **median** of `b_nom[e] / e_ts[e]` over received blocked edges with `e_ts >= 60`, `b_nom in [60, H]`, and `e_ts >= 0.5 * b_esc0[e]` (excluding isolated far-ahead spot ignitions from inflating the global front-speed scalar), clipped to `[1.0, 2.8]`.
     - Effective global speed multiplier:
       $$\alpha_{\text{eff}}(t) = \max\left(\alpha_{E3},\, \hat{\alpha}_{\text{obs}}(t)\right)$$
       (removing the extra `* 1.05` multiplier and preventing global scaling when `hat_alpha_obs(t) <= alpha_E3`). Only when `alpha_eff(t) > alpha_E3` are unblocked `b_nom` / `v_nom` times globally compressed by `1 / alpha_eff(t)` via `min(b_obs, floor(b_nom / alpha_eff(t)))`.
     - Anomaly/spot-front projection (`900 m` elliptical cone) is triggered **strictly on envelope-residual innovations** (`e_ts >= 30` and `(b_esc0[e] > H or e_ts < b_esc0[e])`), rather than `e_ts < 0.70 * b_nom[e]` (which falsely flagged already-anticipated `E3` acceleration). Directly received blocked edges and burned nodes are always stamped immediately into `b_obs` / `v_obs`.
  2. **Downstream-Corridor-Reach Gating for Proactive Aborts:**
     - An `OUTBOUND` or `LOADING` van triggers a proactive abort check **only** when a downstream element of its active remaining trip (remaining `outbound_edges`, `village`, remaining `inbound_edges`, or any corridor shared by those edges) has experienced a **newly observed block / overrun hold / `E3`-residual innovation** (`b_obs[e] < b_esc0[e]` or `v_obs[u] < v_esc0[u]` or speed slowdown on a route edge or `cid` overrun, plus `e` / `u` directly received), rather than triggering global unburned-node aborts from unrelated distant edges.
     - Additionally, `EscapeOracleTD` / `g_obs_esc` rebuilds are skipped strictly when `(b_obs, v_obs, w_obs)` are bit-for-bit unchanged (`np.array_equal`), preserving exact semantics while cutting redundant rebuilds.
- Evaluate all 6 closed-loop policies (`primary`, `van_art`, `full_delayed` × `default`, `green`) plus `E3_default_causal_noreplan` and `E3_green_causal_noreplan` (and `E1`/`E2`/`E3` optimistic comparators).

**Pass Criterion (`C-2`):** Eliminate the 4/7 false-alarm unburned-node self-aborts on `uiseong_1400`, lifting `CL_E3_default_primary` and `CL_E3_green_primary` from `34/40` (`85.0%`) to `>= 36/40` (`90.0%`), keeping `CL_E3_default_van_art` and `CL_E3_green_van_art` `>= 36/40` (`90.0%`), median latency `< 1.0 s`, `0` AST violations, and `4/4` bit-exact hidden-future invariance.

### C.3 Monotone `PASS-4` Threshold Coupling Smoke Test into `P3`
- Included in `scripts/run_exp6_pass4_memory_v2.py` (certificates in `results_exp6/certbind_v2_pass4/`).
- Snapshot: Uiseong-Andong `2025-03-25T05:00:00+00:00` (`14:00 KST`, `source="fire_discs"`, `H = 28,800 s`, `tau_load = 600 s`).
- Evaluate `PASS-4 v3` (`wind_ellipse`, `use_slope_wind=True`) + `HazardMemoryV2` across all `1,656` unique road grid cells at 10-min ticks `t in [0, H]` (`49` ticks) using `fire_discs.json` and exact KMA ASOS wind, with live-feed heartbeat `telemetry_last_update_s = t` whenever causal discs exist (so the smoke test measures live passability coupling rather than artificially gating the entire 8-h interval between infrequent scans). Map cell passabilities to every edge via `p_tilde_c(e, t) = min_{cell in e} p_tilde_c(cell, t)`.
- Threshold at `tau = 0.50`: $T_{\text{block}, c}(e) = \inf\{t : \tilde{p}_c(e, t) < \tau\}$ (`INF_TIME` if never `< tau`).
- Verify `T_block_CIV(e) <= T_block_VAN(e) <= T_block_ENG(e)` for all `43,826` edges (`0` violations), build `G_CIV`, `G_VAN`, `G_ENG` with `G3r_1000m` corridors, run `solve_p3_parametric(..., k=2, max_delta=3600)`, verify village baseline leave-by monotonicity (`T_0_CIV(v) <= T_0_VAN(v) <= T_0_ENG(v)`), export `>= 9` CertBind v2 certificates (`3` per class) with external trusted `manifest.json` binding `fire_discs.json` and `graph.json`, and verify `100%` `[VALID]` via `scripts/verify_coupled_certificate_v2.py --manifest ... --allow-entry-only`.

**Pass Criterion (`C-3`):** `0 / 43,826` edge blocking-time monotonicity violations, `0` village leave-by monotonicity violations, and `100%` `[VALID]` CertBind v2 certificates (`>= 9/9`).

---

## Tests, Summary & Commit
- `tests/test_exp6_review_solver.py`: comprehensive unit & invariant tests covering Phases A, B, and C. Run full `pytest` (`115+` existing + all new tests must pass).
- `results_exp6/EXP6_REVIEW_SOLVER_SUMMARY.md`: exact tables, PASS/FAIL per gate, honest caveats, strict terminology.
- Handoff log: `context/runs/2026-12-17_HHMM_antigravity_exp6-review-solver.md`.
- Commit only new files as `Siyeong Park <noreply@example.com>` on `exp6-pass4-and-certbind`; leave `main` at `94b3701` and all uncommitted Dec 16 Codex files untouched.
