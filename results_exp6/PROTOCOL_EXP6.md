# Experiment 6 Frozen Evaluation Protocol: Audit Remediation (CertBind v2, Zero-Clairvoyance Closed-Loop, Deterministic HiGHS) + PASS-4 & Empirical R-a Spread Rate

**Branch:** `exp6-pass4-and-certbind` (branched from `main` at `21aa785`)  
**Status:** FROZEN BEFORE ANY BENCHMARK EXECUTION  
**Scope Rule:** All reported numbers are strictly **model output in simulated/replay scenarios** on public or read-only reconstructed inputs. No claim of real-world outcomes, "lives saved", "first", or "independently verified" is permitted.

---

## 1. Frozen Isolation, Paths & Terminology Rules

1. **Read-Only Inputs Only:** Existing files in `data_cache/`, `results/`, `src/`, `scripts/`, `tests/`, and `verify_coupled_certificate.py` are NEVER modified. All new outputs live under `results_exp6/`. All new code lives in new files (`scripts/verify_coupled_certificate_v2.py`, `src/deterministic_milp.py`, `scripts/run_exp6_closed_loop_clean.py`, `src/pass4.py`, `src/empirical_spread_v.py`, `scripts/run_exp6_pass4_and_certbind.py`, `tests/test_exp6_pass4_and_certbind.py`).
2. **Permitted Read-Only Data Sources:**
   - Local workspace `data_cache/` and `results/` (read-only).
   - `/Users/jp/wildfireguardian-forecast/` (Korea road graphs `uiseong_andong_2025`, `yeongdeok_2025`, `places.geojson`, `research/kcf-defend/roadnames.json`, `research/kcf-replay/fire_discs.json`, `research/kcf-gust/work/kma_asos_hourly.json`, `planner/public/kcf-scene/data/terrain.js`, `research/kcf-roadcut/validation_table.csv`, `research/kcf-validate/out/vds/`).
   - `/Users/jp/Desktop/wildfire-route-evidence/_work/wildfireguardian/research/kcf-camp/` (Camp Fire `195` blocked / `23` passable road-state observations `data/observations_dedup.csv`, `data/classes_final.csv`, `data/burnovers_tn2252.csv`, `out/test1_road_state.csv`, `out/tests12.json`).
   - `/Users/jp/Desktop/wfg-software-max/` (`work/F-b/gofer_arrival/*.npz` — 19 allowlisted calibration/dev GOFER fires only, 5,088 sealed H-test records excluded; `cache/F-b/wind/rlf_camp_2018.json`).
   - `/Users/jp/Desktop/wfg-road-lost-first/fires/{camp_2018,creek_2020,palisades_2025,eaton_2025}/` (4 held-out RLF test fires).
   - Never access `/Users/jp/Desktop/wildfire` or `/Users/jp/wildfireguardian-keys/keys.env`.
3. **Mandatory Terminology:** Use `"blocked"` (never `"closed"` or `"cut off"`, except when quoting verbatim raw CSV schema labels like `"ROAD_CLOSED"`), `"time interval"` (never `"window"`), `"leave-by"`, `"safety buffer"`, `"human review"`, `"burned area"`.
4. **Baseline Preservation:** Existing `67/67` `pytest` tests must remain passing with zero modifications to existing test or source files.

---

## 2. Part 1 Protocol — Closing the Three Audit Findings

### 2.1 Part 1A: `CertBind v2` (`scripts/verify_coupled_certificate_v2.py`)

**Design Requirements:**
- **Zero solver / third-party imports:** Pure Python standard library only; zero `src.*`, `numpy`, `scipy`, `importlib`, `subprocess`, `exec`, or `eval` (verified by AST test).
- **Schema `wfg-coupled-defense-cert-v2`:** Extends v1 verification with:
  1. **SHA-256 Input-Artifact Binding (`input_binding` + external trusted manifest):**
     - Binds canonical SHA-256 of embedded graph inputs (`H`, `n_nodes`, `edges`, `D_free`, `B`, `W`, `VBlock`, `A`, `AN`, `corridors`, `police_corridors`, `D_td`), canonical SHA-256 of `D_td_defended`, canonical SHA-256 of `meta` + `exp2_physics_ensemble` summary claims, AND SHA-256 digests of raw source artifact files on disk (`data_cache/*` or graph/fire source files).
     - Strict v2 mode REJECTS certificates lacking valid `input_binding` or failing any manifest / on-disk SHA-256 check.
  2. **Physical & Structural Invariants (enforced even prior to manifest check):**
     - `D_td[e][k] >= D_free[e]` and `D_td_defended[e][k] >= D_free[e]` for every edge `e` and knot `k` (rejects physically impossible sub-free-flow travel times).
     - Mandatory non-empty `active_police_corridors` and non-empty `graph.police_corridors[pid]` on all Tier-2 Police / Joint certificates.
     - Independent 5-class diagnosis cause re-derivation (`OPEN_TIER0`, `CAUSE_CONGESTION_ONLY`, `CAUSE_FIRE_HOLDABLE`, `CAUSE_JOINT_FIRE_AND_CONGESTION`, `CAUSE_UNHOLDABLE_CUTOFF`), rejecting hard-coded cause mismatches.
     - Continuous traversal & intermediate node hazard occupancy check across `[t_enter, t_exit]` (rejecting routes passing through burning intermediate nodes or entering edges that ignite mid-traversal when strict occupancy is enabled).
     - Time-dependent `D_td` support in the non-permanent general backward solver (fixing v1 latent bug `07a`/`07b`).
  3. **Independent CTM Mass-Conservation Replay:**
     - Parses embedded cell-level conservation step snapshots (`ctm_trace`: `cell_n_before`, `cell_inflow`, `cell_outflow`, `cell_n_after`, `n_jam`, `origin_buf_sum`, `cum_injected`, `cum_arrived`) in pure Python stdlib.
     - Independently verifies per-cell balance `|n_after[c] - (n_before[c] + inflow[c] - outflow[c])| <= 1e-9`, capacity bounds `0 <= n_after[c] <= n_jam[c] + 1e-6`, monotone cumulative injection/arrival, and network-wide mass conservation `|(sum(n_after) + origin_buf_sum + cum_arrived) - cum_injected| / max(1.0, cum_injected) <= 1e-6`, rejecting any discrepancy with claimed `max_mass_conservation_rel_err`.

**Frozen Tamper Test Suite (5 Core Self-Consistent Audit Cases + 3 Extended Cases):**
- **T1 (`05a`):** All positive fire-block onsets delayed `+1,800 s`, `expires_at_T0` recomputed self-consistently.
- **T2 (`05b`):** `D_td_defended` erased (empty profiles), `police_corridors` removed, self-consistent witness rebuilt.
- **T3 (`05c`):** `police_corridors` deleted on a Tier-2 Police certificate while retaining `D_td_defended`.
- **T4 (`05d`):** Fire blocks erased on held corridor edges, holds dropped, relabelled `TIER_0_BASELINE` with recomputed `T_0`.
- **T5 (`05e`):** `D_td_defended` set to `1 s` on every edge (below `D_free`), self-consistent witness rebuilt.
- **T6 (`06`):** `meta` event/scenario/village relabelled, ensemble inflated to `10000/10000`, `max_mass_conservation_rel_err` set to `0.0`.
- **T7 (CTM mass leak):** `cell_n_after[0]` perturbed by `+50.0` vehicles while claiming `max_mass_conservation_rel_err = 1e-15`.
- **T8 (`07b`):** 2-second temporary block `[[5, 6]]` added on unused edge and `T_0` inflated to static-`D` value.
- **Control (`07a`):** 2-second temporary block `[[5, 6]]` added on unused edge with unchanged true `T_0` and updated manifest hash -> must PASS.

**Frozen Pass/Fail Thresholds (Part 1A):**
- `P1A-1`: `100%` of valid CertBind v2 certificates (`>= 9` certificates across Camp, Uiseong `fire_discs`, and Lahaina covering Tier 0, Tier 1, Tier 2 Police + CTM traces) PASS `[VALID]`.
- `P1A-2`: `5/5` (`100%`) core self-consistent tampered certificates (`T1`–`T5`) are **REJECTED** (`[INVALID]`).
- `P1A-3`: `3/3` (`100%`) extended tamper cases (`T6`–`T8`) are **REJECTED** (`[INVALID]`) and `07a` control PASSES.
- `P1A-4`: Automated AST check passes with zero non-stdlib imports in `scripts/verify_coupled_certificate_v2.py`.

---

### 2.2 Part 1B: Zero-Clairvoyance Closed-Loop Replanning (`scripts/run_exp6_closed_loop_clean.py`)

**Strict Causality Isolation Contract:**
- Separate `TrueWorldEnv` (hidden ground-truth simulator) from `CausalClosedLoopController` (replanning controller).
- At each telemetry tick `t_tel` (cadence `300 s`), `TrueWorldEnv` passes ONLY a `CausalObservation` containing:
  - Edges with `B_true <= t_tel` (and their observed arrival time `<= t_tel`),
  - Nodes with `V_true <= t_tel`,
  - Observed current edge travel-time slowdown at `t_tel`,
  - Public nominal forecast wind direction `(wx_nom, wy_nom)` (known at `t = 0`, NOT `wm.spec.wx/wy`).
- `CausalClosedLoopController` has ZERO references to `esc_oracle_true`, `wm`, `wm.spec`, `B_true`, `V_true`, `W_true`, `spot_ignitions_s`, `spot_xy`, or true wind.
- **Proactive AND Reactive Aborts:** All escape routes (both proactive at telemetry ticks and reactive upon encountering a physically blocked edge) are computed strictly via `oracle_obs = EscapeOracleTD(g_obs_esc, sh_set, d_obs)` updated solely with causal observations `<= t_cur`. `TrueWorldEnv` then physically executes the planned escape path edge-by-edge on the true world; if an escape route hits an unforeseen true-world fire block, the van re-observes locally (bounded retries) or is physically entrapped.
- **Equal-Staging Fairness Check:** Evaluate `E1`, `E2`, `E3_cc100`, and `CL_E3_clean` from identical staging depots (default depots AND green-hub staging reported side-by-side) across 4 snapshots (`Camp 08:30 PST`, `Uiseong 14:00 KST fire_discs`, `Lahaina 15:00 HST`, `Lahaina 15:20 HST`; `10` OOS worlds per snapshot = `40` simulated worlds). Report zero-entrapment worlds (95% Wilson CI), entrapments, realized assisted residents, safe aborts, and median/p95 replanning latency.

**Frozen Pass/Fail Thresholds (Part 1B):**
- `P1B-1`: Automated AST static check reports `0` forbidden clairvoyant symbol references in `CausalClosedLoopController` and its helpers, AND rejects a planted leaky controller referencing `esc_oracle_true` or `spec.wx`.
- `P1B-2`: `CL_E3_clean` achieves `>= 90%` zero-entrapment worlds on the 40 simulated OOS worlds with median replanning latency `< 1.0 s`, with zero clairvoyance and full honest reporting of any residual entrapments or resident trade-offs.

---

### 2.3 Part 1C: Deterministic HiGHS Solver Reproducibility (`src/deterministic_milp.py`)

**Method:**
- Scoped context manager wrapping `src.fleet_milp.milp` (without modifying frozen `src/fleet_milp.py`) to strip wall-clock `time_limit` and enforce deterministic HiGHS options: `node_limit=2000`, `random_seed=42`, `threads=1`, `presolve=True`, `mip_rel_gap=cfg_gap`.
- Representative benchmark subset: `Camp 08:30 PST`, `Uiseong 14:00 KST (fire_discs)`, `Lahaina 15:00 HST`, `Lahaina 15:20 HST` under both `E1` (nominal) and `E2`/`E3` (envelope) configurations, solved across `5` independent repeated runs (including one run under concurrent background CPU stress).

**Frozen Pass/Fail Thresholds (Part 1C):**
- `P1C-1`: `5/5` repeated runs produce identical SHA-256 digests of serialized trip schedules, `0` differing objective tuples, and `0` differing `mip_node_count` values across all representative instances.

---

## 3. Part 2 Protocol — PASS-4 Multi-Mechanism Road-Passability Engine & Empirical R-a `v`

### 3.1 Part 2A: `PASS-4` (`src/pass4.py`)

**Four Physical Mechanisms & Frozen Parameter Table (Zero Tuning on Test Fires):**

| Mechanism | Equation / Rule | Frozen Parameters | Provenance |
|---|---|---|---|
| **(a) Directional Slope-Wind Thermal Flux** | Byram $I_B = H w_{\text{eff}} R$, regime $L_f$ (Byram surface; Thomas crown), $\varepsilon(D_f)=1-e^{-0.7 D_f}$, directional Campbell–Butler $\Delta(\sigma_{\text{eff}}, U_{\text{eff}}, \text{burn}) \in [0.8, 10.0]$, uphill convective attachment $D_{\text{conv}}=2.5 L_f \cdot \mathbf{1}[\sigma_{\text{eff}}>30\%]$, directional base $\text{SSD}_{\text{base}} = 8 \cdot \text{VH} \cdot \Delta_{\text{dir}}$ for $\cos\theta_w > 0$ (drops to flat/backing $\Delta \in [0.8, 1.0]$ upwind/downhill) | $\Delta$ exact Table 1 (Campbell et al. 2022); $q_{\text{crit,CIV}}=7.0\text{ kW/m}^2$, $\alpha=0.7\text{ m}^{-1}$, $\sigma>30\%$ attachment | **SOURCED:** Campbell et al. (2022, Table 1 p. 3), Cohen & Butler (1998, p. 84), Butler (2014, pp. 296–301), Won et al. (2006), Song et al. (2026). **UNSOURCED:** `VH_default=15.0 m` (Camp/Korea pine central), `q_crit_VAN=12.0 kW/m²`, `q_crit_ENG=25.0 kW/m²`, thermal scale multipliers `(CIV=1.0, VAN=0.65, ENG=0.25)` |
| **(a') Directional Front Advection (Observation-Driven Mode)** | From active fire observations $(\mathbf{x}_f, t_f)$ within causal age $\tau = t - t_f \in [0, \tau_{\text{adv}}]$, project directional elliptical front advance with downwind rate $v_{\text{head}} = 0.10 \cdot U_{10}$ (Cruz & Alexander 2019 10% wind rule, floored at `0.4 m/s`), flank rate $0.35\, v_{\text{head}}$, backing rate $0.15\, v_{\text{head}}$ | 10% wind rule ($v_{\text{head}} = 0.10 U_{10}$), flank ratio `0.35`, back ratio `0.15`, max observation advection horizon `tau_adv = 90 min` | **SOURCED:** 10% wind rule (Cruz & Alexander 2019). **UNSOURCED:** flank/back aspect ratios (`0.35`/`0.15`), `tau_adv = 90 min` |
| **(b) Downwind Smoke Visibility Attenuation** | Ground-level Gaussian puff along downwind axis $(x_\parallel > 0, y_\perp)$ using Class D neutral dispersion $\sigma_y(x)=0.08 x/\sqrt{1+10^{-4}x}$, $\sigma_z(x)=0.06 x/\sqrt{1+1.5\times 10^{-3}x}$, emission source $Q_s$ from active front segment, Koschmieder visibility $V_{\text{vis}} = 3.0 / (\sigma_{\text{sp}} C + k_{\text{bg}})$ | $\sigma_{\text{sp}} = 4.5\text{ m}^2/\text{g}$, $Q_s = 1200\text{ g/s}$ (scaled by wind/burn intensity), $H_{\text{eff}} = \max(8, 35 - 1.5 U_{10})\text{ m}$, $V_{\text{crit,CIV}} = 50\text{ m}$, $V_{\text{crit,VAN}} = 25\text{ m}$, $V_{\text{crit,ENG}} = 10\text{ m}$ | **UNSOURCED** (standard Briggs Class D / Koschmieder engineering forms; primary Briggs 1973 & biomass $\sigma_{\text{sp}}$ PDFs not opened in `sources/`, tagged explicitly in code) |
| **(c) Finite Burnout Reopening** | Active flaming persists for $\tau_{\text{res}}$ after local arrival; then transitions to `POST_FRONT_DEBRIS` for $\tau_{\text{debris}}$ before `OPEN` | Active flaming $\tau_{\text{res}} = 60\text{ min}$ (`CIV`/`VAN`), `30 min` (`ENG` peak passage); post-front debris duration $\tau_{\text{debris,CIV}} = 180\text{ min}$ (blocked for unescorted `CIV`, reopened at `0.5x` speed for escorted `VAN` and `0.75x` for `ENG`) | **UNSOURCED** (engineering parameters motivated by NIST TN 2252 Table 36 Skyway transit & KEC March 2025 reopening; sensitivity reported) |
| **(d) Vehicle-Class Separation + Expressway TCP** | Separate passability decisions for `CIV`, `VAN`, `ENG`; on `motorway`/`trunk` corridors, any `CIV`-blocked segment propagates `TCP_SPAN` across the enclosing expressway corridor for `CIV` only | 3 classes (`CIV`, `VAN`, `ENG`); motorway/trunk TCP propagation for `CIV` | Operational KEC interchange-blocking rule (`kcf-roadcut`/`kcf-validate`) |

**Deterministic Class-Matching Rule for Camp Fire's 23 `ROAD_PASSABLE` Reports (Frozen Prior to Scoring):**
Each of the 23 placed `ROAD_PASSABLE` reports is evaluated under ALL three vehicle classes (`CIV`, `VAN`, `ENG`) individually (raw 23-row specificity per class) AND under a deterministic text-rule class match:
- Assigned **`CIV_CLEAR`** if text contains any of `("traffic full speed", "traffic flowing", "clears up", "burned over already", "is safe", "past peak")` AND does NOT contain `("driving through flames", "drove through fire", "drove through flames", "engine")`.
- Assigned **`ENG_RESPONDER`** otherwise (all responder / active-flame passages through fire/embers/burning vehicles).

**Benchmarks & Metrics:**
1. **Camp Fire 2018 (`kcf-camp` strict 500 m / ±60 min holdout, `195` blocked / `23` passable + `23` burnovers):**
   - Compare `Baseline M0` (cell-contact permanent), `Baseline MR` (isotropic `3.8–5.0 km` permanent buffer), and `PASS-4` (plus ablations: `M1` thermal+slope-wind+directional advection, `M2` +smoke, `M3` +burnout, `M4` full `PASS-4` per vehicle class).
   - Metrics: sensitivity on 195 blocked reports (95% Wilson CI), specificity on 23 passable reports per vehicle class (`CIV`, `VAN`, `ENG`) and class-matched (95% Wilson CI), false-block hours across Nov 8–9 at the 23 passable report locations, and burnover recall on 23 NIST TN 2252 burnovers (`at t` and `at t-30`).
2. **March 2025 Korea (`RD1–RD12` from `kcf-roadcut/validation_table.csv` + `kcf-replay/fire_discs.json` + real Mapzen zoom-12 DEM `terrain.js` + real KMA ASOS hourly wind):**
   - Compare `Baseline MEASURED` (isotropic California buffer, permanent) and `Baseline Raw-Disc` (unbuffered permanent) against `PASS-4` (`CIV`, `VAN`, `ENG`) over the 25–26 March 2025 timeline (`25 Mar 06:00 KST` to `26 Mar 08:00 KST`).
   - Metrics: `RD1–RD12` detection rate (overall, expressways `RD1–RD8`, local roads `RD9–RD12`), per-road timing error (`model - recorded`, min), **expressway false-block hours** during pre-blocking open hours (`25 Mar 06:00 KST` to official blocking time), per-class breakdown, and dominant physical mechanism counts.

**Frozen Pass/Fail Thresholds (Part 2A):**
- `P2A-1 (Camp Fire)`: `PASS-4` (`CIV`) achieves blocked-road sensitivity `>= 0.75` on the 195 blocked reports, `PASS-4` (`ENG`) specificity on the 23 passable reports is `>= 0.50` (vs `MR` `0.043`), class-matched specificity is `>= 0.55`, AND `PASS-4` reduces false-block hours relative to `MR`.
- `P2A-2 (Korea RD1–RD12)`: `PASS-4` (`CIV`) detects `>= 10/12` road blocks (including `>= 3/4` local mountain roads `RD9–RD12` within `[-120, +30] min` of recorded time) AND reduces expressway (`RD1–RD8`) pre-blocking false-block hours by `>= 50%` vs permanent `MEASURED` baseline.

---

### 3.2 Part 2B: Empirical Estimation of R-a Maximum Spread Rate `v` (`src/empirical_spread_v.py`)

**Strict Holdout Split (Zero Leakage):**
- **Calibration/Dev Fires (`N = 19` GOFER v0.2 allowlisted fires ONLY — `allowlist_log.json` confirms 5,088 non-allowlisted / sealed H-test records were never decoded):**
  - `FIT` (`9` fires): `Antelope`, `August_Complex`, `Dixie`, `McCash`, `Monument`, `North_Complex`, `Red_Salmon_Complex`, `River_Complex`, `SQF_Complex`.
  - `H-dev` (`10` fires): `Beckwourth_Complex`, `Bobcat`, `CZU_Lightning_Complex`, `Glass`, `July_Complex`, `KNP_Complex`, `LNU_Lightning_Complex`, `Slater_and_Devil`, `Tamarack`, `Zogg`.
- **Held-Out Test Fires (`N = 4` RLF fires — NEVER accessed during `v` estimation):**
  - `camp_2018`, `creek_2020`, `palisades_2025`, `eaton_2025`.

**Pre-Registered Empirical Estimator for `v_emp`:**
- For each calibration fire $f \in \text{FIT} \cup \text{H-dev}$ and each active 1-hour step $t \to t + 1\text{ h}$ where known burned area $\{A \le t\}$ and new burned cells $\{A = t + 1\}$ are both non-empty:
  - Compute nearest-point planar distance $d(c, P_t) = \max(0.0, d_{\text{center}}(c, P_t) - 375.0\text{ m})$ via 2-D Euclidean distance transform on the 375 m EPSG:3310 grid.
  - Separate-ignition filter: exclude connected components of newly burned cells whose minimum distance to $P_t$ exceeds `15.0 km` in 1 hour (distinct multi-complex lightning ignitions; unfiltered and `5.0 km`-filtered estimates are reported alongside as sensitivity diagnostics).
  - Compute per-fire peak 1-h spread rate $v_{\max, f}$ (km/h).
- **Internal validation:** Fit `v_fit` on the 9 `FIT` fires (`max` over `FIT`), check per-fire and per-hour exceedance on the 10 `H-dev` fires.
- **Primary Empirical Bound `v_emp`:** Exchangeable fire-level finite-sample conformal upper bound at $\alpha = 0.05$ over all $N = 19$ calibration/dev fires (`rank = ceil((N + 1) * (1 - 0.05)) = 19`, i.e., empirical maximum of $v_{\max, f}$ across the 19 fires, with leave-one-fire-out cross-validation stability reported).
- **Held-Out R-a Verification:** Run exact R-a `perimeter_bound` tightening on the 4 held-out RLF test fires at `v_emp` vs assumed `v = 10.0 km/h` (and full sensitivity sweep), reporting cells tightened, median gain, contradictions (`E' > U`), independent `ROAD_BLOCKED` coverage miss rate (with 10,000-draw fire-cluster bootstrap 95% CI, seed `20261208`), and shared-source coverage miss rate.

**Frozen Pass/Fail Thresholds (Part 2B):**
- `P2B-1 (Zero-Leakage)`: `v_emp` estimated solely from the 19 GOFER FIT+H-dev fires (`0` test or sealed fires read).
- `P2B-2 (Held-Out Coverage)`: Pooled coverage miss on independent `ROAD_BLOCKED` events across the 4 held-out RLF test fires (`n >= 20`) is `<= 5.0%`.
- `P2B-3 (Monotonicity & Tightening Utility)`: `0` cells moved earlier (`E' >= E` for `100%` of cells) AND `>= 50%` of cells originally at `E = t0` are strictly tightened (`E' > E`).

---

## 4. Failure Policy

Any criterion that fails its frozen threshold is recorded explicitly as **`FAIL`** in `results_exp6/EXP6_MORNING_SUMMARY.md` and `context/IDEAS_AND_TRIALS.md`. Thresholds and physical parameters are NOT re-tuned on test fires after results are computed.
