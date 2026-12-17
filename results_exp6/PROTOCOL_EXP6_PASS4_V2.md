# Experiment 6 Frozen Protocol Addendum: PASS-4 v2 (Probabilistic Traversability & Conservative Hazard Persistence Under Telemetry Outages)

**Branch:** `exp6-pass4-and-certbind`  
**Parent Protocol:** `results_exp6/PROTOCOL_EXP6.md` (`f806acb`)  
**Status:** FROZEN PRIOR TO IMPLEMENTATION AND BENCHMARK EXECUTION  
**Scope Rule:** All reported numbers are strictly **model output in retrospective replay scenarios** on public or read-only reconstructed inputs. No claim of real-world outcomes, "lives saved", "first", or "independently verified" is permitted.

---

## 1. Purpose & Remediation Scope

This addendum freezes exact equations, constants (tagged `SOURCED` vs `UNSOURCED`), telemetry-dropout stress scenarios, and pass/fail criteria for **PASS-4 v2**, extending Part 2A of `PROTOCOL_EXP6.md` with:

1. **Bug Fix 1 (Conservative Missing / Future-Only / Timed-Out Telemetry):** Eliminates silent `OPEN` outputs when `fire_t_s` is empty, all fire observations lie in the future (`fire_t_s > t_eval_s`), a corridor segment list is empty, or live telemetry has timed out. Introduces `PassabilityStatus.UNKNOWN_UNOBSERVED`, `PassabilityStatus.PERSISTENT_HAZARD`, `HazardMechanism.TELEMETRY_GAP`, explicit `telemetry_observed: bool`, and `requires_human_review: bool`.
2. **Bug Fix 2 (Decoupled Combustion Physics vs Vehicle-Class Tolerance):** Replaces class-dependent flaming residence durations (`3600 s` vs `1800 s`) with a single fuel/fire-governed physical flaming residence duration $\tau_{\text{res}} = 3600.0\text{ s}$ and smooth physical intensity burnout curve $\phi_{\text{burn}}(\tau)$ identical across `CIV`, `VAN`, and `ENG`. Vehicle classes differ strictly through physical tolerance thresholds (`Q_CRIT_KW_M2`, `THERMAL_SSD_MULT`, `CONV_REACH_MULT`, `VIS_CRIT_M`, and post-front debris passage). Applies the direct flame impingement floor $2.0\, L_f$ uniformly to all vehicle classes so class monotonicity holds unconditionally.
3. **Upgrade #1 (Continuous Probabilistic Traversability):** Extends `PASS4Evaluation` with continuous `p_passable` $\in [0.0, 1.0]$ and `p_blocked = 1.0 - p_passable`, plus component probabilities (`p_thermal`, `p_smoke`, `p_debris`), computed smoothly from dimensionless physical safety margins across Mechanisms (a)–(c) while maintaining deterministic binary compatibility.
4. **Upgrade #4 (Spatial-Temporal Hazard Persistence Under Telemetry Outages):** Adds `HazardMemory` (`src/pass4_memory.py`, re-exported from `src/pass4.py`) to track road-segment hazard state across time, enforce a physically bounded burnout and debris-clearance envelope during power/cellular/satellite outages or packet drops, prohibit any dropout from increasing `p_passable` faster than physical burnout permits, and prohibit silent clearing to `OPEN` without live clearance confirmation (flagging `PERSISTENT_HAZARD` or `UNKNOWN_UNOBSERVED` for **human review**).

---

## 2. Frozen Constants & Provenance Audit (`SOURCED` vs `UNSOURCED`)

No parameter below may be tuned on Camp Fire 2018 or March 2025 Korea after execution.

| Constant | Frozen Value | Unit | Provenance |
|---|---|---|---|
| `CAMPBELL_BUTLER_2022_DELTA` | Exact $3 \times 3 \times 4$ Table 1 ($\Delta \in [0.8, 10.0]$) | dimensionless | **SOURCED:** Campbell, Dennison, Thompson & Butler (2022, *Fire* 5(1):5, Table 1 p. 3 — opened) |
| `Q_CRIT_KW_M2[CIV]` | `7.0` | $\text{kW/m}^2$ | **SOURCED:** Cohen & Butler (1998, Table 1 p. 84 — opened); Butler (2014, Table 1 p. 301 — opened) |
| `Q_CRIT_KW_M2[VAN]` | `12.0` | $\text{kW/m}^2$ | **UNSOURCED:** engineering sheltered-transit assumption |
| `Q_CRIT_KW_M2[ENG]` | `25.0` | $\text{kW/m}^2$ | **UNSOURCED:** engineering cab-protected apparatus assumption |
| `THERMAL_SSD_MULT` | `CIV: 1.00, VAN: 0.65, ENG: 0.25` | dimensionless | `CIV: 1.00` **SOURCED** (Campbell et al. 2022 Eq. 1 $\text{SSD}=8\cdot\text{VH}\cdot\Delta$); `VAN`/`ENG` **UNSOURCED** |
| `CONV_REACH_MULT` | `CIV: 1.00, VAN: 0.80, ENG: 0.50` | dimensionless | `CIV: 1.00` **SOURCED** (Butler 2014 pp. 296–297); `VAN`/`ENG` **UNSOURCED** |
| `UPHILL_CONVECTIVE_SLOPE_PCT` | `30.0` | % | **SOURCED:** Butler (2014, pp. 296–297 — opened) |
| `CONVECTIVE_ATTACH_LF_MULT` | `2.5` | $\times L_f$ | **SOURCED:** Butler (2014, pp. 296–297: 2–3 flame lengths — opened) |
| `DIRECT_IMPINGEMENT_LF_MULT` | `2.0` | $\times L_f$ | **UNSOURCED:** direct flame-contact safety floor applied identically to all vehicle classes |
| `FLAME_ABSORPTION_COEFF_M1` | `0.7` | $\text{m}^{-1}$ | **SOURCED:** Butler (2014, Fig. 3 p. 299 — opened) |
| `DEFAULT_FLAME_TEMP_K` / `FLAME_TEMP_HIGH_K` | `1200.0` / `1400.0` | K | **SOURCED:** Cohen & Butler (1998, p. 83); Butler (2010, p. 5 — opened) |
| `BYRAM_FLAME_COEFF`, `BYRAM_FLAME_EXP` | `0.0775`, `0.46` | SI | **SOURCED:** Andrews & Rothermel (1982, Eq. 3 p. 12 — opened) |
| `THOMAS_FLAME_COEFF`, `THOMAS_FLAME_EXP` | `0.0266`, `2/3` | SI | **SOURCED:** Rothermel (1991, pp. 8 & 11 — opened) |
| `WIND_SPREAD_RULE_FRAC` | `0.10` | dimensionless | **SOURCED:** Cruz & Alexander (2019) 10% open-wind rule |
| `FLANK_SPREAD_RATIO` / `BACK_SPREAD_RATIO` | `0.35` / `0.15` | dimensionless | **UNSOURCED:** elliptical front aspect ratios |
| `MIN_HEAD_SPREAD_MPS` / `DEFAULT_ADVECT_HORIZON_S` | `0.40` / `5400.0` | m/s, s | **UNSOURCED:** calm-wind floor and 90-min advection cap |
| `SMOKE_MASS_SCATTER_M2_G`, `SMOKE_BG_EXTINCTION_M1`, `SMOKE_BASE_EMISSION_G_S`, `SMOKE_FREE_VIS_M` | `4.5`, `3.0e-4`, `1200.0`, `300.0` | $\text{m}^2/\text{g}$, $\text{m}^{-1}$, g/s, m | **UNSOURCED:** Briggs Class D / Koschmieder engineering parameters frozen in `PROTOCOL_EXP6.md` |
| `VIS_CRIT_M` | `CIV: 50.0, VAN: 25.0, ENG: 10.0` | m | **UNSOURCED:** vehicle-class visibility blocking thresholds |
| `FLAMING_RESIDENCE_S` ($\tau_{\text{res}}$) | `3600.0` (60 min, **all classes**) | s | **UNSOURCED:** physical fuel/WUI flaming residence duration (decoupled from vehicle class) |
| `FLAMING_PEAK_FRAC` | `0.25` (15 min peak plateau) | fraction of $\tau_{\text{res}}$ | **UNSOURCED:** peak flaming plateau before burnout decay |
| `FLAMING_BURNOUT_MIN_REL` ($\phi_{\min}$) | `0.15` | dimensionless | **UNSOURCED:** relative flaming intensity at $\tau = \tau_{\text{res}}$ |
| `DEBRIS_CLEARANCE_S` ($\tau_{\text{debris}}$) | `10800.0` (180 min) | s | **UNSOURCED:** post-front debris / downed-line clearance timescale |
| `DEBRIS_IMPACT_MARGIN_M` | `30.0` ($2 \times \text{VH}$) | m | **UNSOURCED:** roadside tree-fall / direct burnover debris zone |
| `VAN_DEBRIS_SPEED_FACTOR` / `ENG_DEBRIS_SPEED_FACTOR` | `0.50` / `0.75` | dimensionless | **UNSOURCED:** post-front escorted van and apparatus speed factors |
| `LOGISTIC_SCALE_SSD` ($\kappa_{\text{ssd}}$) | `3.0` | dimensionless | **UNSOURCED:** smooth separation-margin transition slope |
| `LOGISTIC_SCALE_FLUX` ($\kappa_{\text{flux}}$) | `2.5` | dimensionless | **UNSOURCED:** smooth log heat-flux margin slope |
| `LOGISTIC_SCALE_VIS` ($\kappa_{\text{vis}}$) | `2.5` | dimensionless | **UNSOURCED:** smooth log visibility margin slope |
| `DEBRIS_P_PASSABLE_RANGE` | `CIV: (0.15, 0.45)`, `VAN: (0.55, 0.90)`, `ENG: (0.75, 0.95)` | probability | **UNSOURCED:** linear post-front debris passability ramp over $u \in [0, 1]$ |
| `P_PASSABLE_BLOCK_THRESHOLD` ($p_{\text{crit}}$) | `0.50` | probability | **UNSOURCED:** symmetric binary blocking boundary |
| `HUMAN_REVIEW_PROB_BAND` | `(0.35, 0.65)` | probability | **UNSOURCED:** marginal probability band triggering human review |
| `TELEMETRY_TIMEOUT_S` ($\tau_{\text{stale}}$) | `1800.0` (30 min) | s | **UNSOURCED:** live-feed staleness threshold without heartbeat |
| `UNOBSERVED_P_PASSABLE` | `0.25` | probability | **UNSOURCED:** conservative default passability when telemetry is absent (`< 0.50`, requires human review) |
| `UNCONFIRMED_CLEARANCE_P_CAP` | `CIV: 0.20, VAN: 0.22, ENG: 0.25` | probability | **UNSOURCED:** upper bound on `p_passable` for previously hazardous segments during unconfirmed telemetry blackout (all `<= UNOBSERVED_P_PASSABLE = 0.25 < 0.50`, guaranteeing `PERSISTENT_HAZARD <= UNKNOWN_UNOBSERVED` and unconditional `CIV <= VAN <= ENG` monotonicity) |
| `HAZARD_LATCH_P_THRESHOLD` | `0.85` | probability | **UNSOURCED:** threshold below which `HazardMemory` records a non-trivial hazard observation |

---

## 3. Exact Mathematical Specification

### 3.1 Physical Flaming Burnout Decay (Vehicle-Class Independent)

For any strictly causal fire observation $i$ ($t_{f,i} \le t_{\text{eval}}$) with age $\tau_i = t_{\text{eval}} - t_{f,i} \ge 0$:
- When `use_burnout=False`, $\phi_{\text{burn}}(\tau_i) = 1.0$ and all causal sources remain active.
- When `use_burnout=True`, source $i$ is actively flaming iff $\tau_i \le \tau_{\text{res}}$ (identical across `CIV`, `VAN`, `ENG`), with smooth non-increasing intensity multiplier:
  $$\phi_{\text{burn}}(\tau_i) = \begin{cases} 1.0, & 0 \le \tau_i \le \tau_{\text{peak}}, \\ \exp\!\left(-\lambda_b (\tau_i - \tau_{\text{peak}})\right), & \tau_{\text{peak}} < \tau_i \le \tau_{\text{res}}, \\ 0.0, & \tau_i > \tau_{\text{res}}, \end{cases}$$
  where $\tau_{\text{peak}} = 0.25\,\tau_{\text{res}}$ and $\lambda_b = \frac{-\ln(\phi_{\min})}{\tau_{\text{res}} - \tau_{\text{peak}}}$.
- Source-$i$ effective physical quantities (identical across all vehicle classes):
  - $I_{B,i} = I_{B,0} \cdot \phi_{\text{burn}}(\tau_i)$,
  - $L_{f,i} = \text{regime\_flame\_length\_m}(I_{B,i},\, \text{is\_crown} \land U_{10} \ge 4.5)$,
  - $Q_{s,i} = Q_{s,0} \cdot \phi_{\text{burn}}(\tau_i)$ (Gaussian-puff smoke emission rate),
  - $\text{SSD}_{\text{eff},i} = 8 \cdot \text{VH} \cdot \Delta_i \cdot \sqrt{\phi_{\text{burn}}(\tau_i)}$ (equals exact Campbell–Butler Eq. 1 during peak flaming $[0, \tau_{\text{peak}}]$),
  - $D_{\text{conv},i} = 2.5\, L_{f,i} \cdot \mathbf{1}[\sigma_{\text{eff},i} > 30\%]$,
  - $q_{\text{rad},i} = \text{solid\_flame\_radiant\_flux}(\max(1.0, d_{\text{front},i}),\, L_{f,i},\, \max(20.0, 3.5 L_{f,i}),\, T_f,\, \varepsilon(D_f))$,
  - $q_{\text{eff},i} = q_{\text{rad},i} \cdot \max(1.0, \Delta_i / 1.5)$ when `use_slope_wind=True`, else $q_{\text{rad},i}$.

### 3.2 Continuous Probabilistic Traversability (`p_passable` & `p_blocked`)

Let $\sigma(z) = (1 + e^{-z})^{-1}$ denote the standard logistic function. For vehicle class $c \in \{\text{CIV}, \text{VAN}, \text{ENG}\}$ (with effective class `CIV` if `use_vehicle_classes=False`):

1. **Mechanism (a) — Thermal Survival Probability $p_{\text{thermal}} \in [0, 1]$:**
   For each active flaming source $i$:
   $$d_{\text{therm},i}(c) = \max\!\left(2.0\, L_{f,i},\; \text{SSD}_{\text{eff},i} \cdot m_{\text{SSD}}(c),\; D_{\text{conv},i} \cdot m_{\text{conv}}(c)\right)$$
   $$z_{\text{ssd},i}(c) = \kappa_{\text{ssd}} \cdot \frac{d_{\text{front},i} - d_{\text{therm},i}(c)}{\max(25.0,\, d_{\text{therm},i}(c))}, \qquad z_{\text{flux},i}(c) = \kappa_{\text{flux}} \cdot \ln\!\left(\frac{Q_{\text{crit}}(c)}{\max(10^{-3},\, q_{\text{eff},i})}\right)$$
   $$p_{\text{thermal}}(c) = \min_{i \in \text{active}} \sigma\!\left(\min(z_{\text{ssd},i}(c),\, z_{\text{flux},i}(c))\right)$$
   (or $1.0$ if no active flaming sources exist).

2. **Mechanism (b) — Smoke Visibility Survival Probability $p_{\text{smoke}} \in [0, 1]$:**
   When `use_smoke=True` and active flaming sources exist, compute Koschmieder visibility $V_{\text{vis}}$ from the summed Briggs Class D downwind Gaussian-puff concentration using per-source emission $Q_{s,i}$, then:
   $$z_{\text{vis}}(c) = \kappa_{\text{vis}} \cdot \ln\!\left(\frac{\max(1.0,\, V_{\text{vis}})}{V_{\text{crit}}(c)}\right), \qquad p_{\text{smoke}}(c) = \sigma(z_{\text{vis}}(c))$$
   (otherwise $V_{\text{vis}} = 10000\text{ m}$ and $p_{\text{smoke}} = 1.0$).

3. **Mechanism (c) — Post-Front Debris Survival Probability $p_{\text{debris}} \in [0, 1]$:**
   When `use_burnout=True`, a causal source $i$ physically impacted the roadway if its flaming-lifetime reach enters the roadside debris zone:
   $$d_i - r_i - v_{\text{dir},i} \cdot \min(\tau_i,\, \tau_{\text{res}},\, \tau_{\text{adv}}) \le \text{DEBRIS\_IMPACT\_MARGIN\_M}.$$
   If any causal source satisfies this impact condition, let $\tau_{\text{last}}$ be the minimum age among impacting sources. If $\tau_{\text{last}} \le \tau_{\text{res}} + \tau_{\text{debris}}$, define clearance progress $u = \text{clip}((\tau_{\text{last}} - \tau_{\text{res}}) / \tau_{\text{debris}}, 0, 1)$ and:
   $$p_{\text{debris}}(c) = p_{\text{deb},0}(c) + \left(p_{\text{deb},1}(c) - p_{\text{deb},0}(c)\right) u,$$
   with $(p_{\text{deb},0}, p_{\text{deb},1}) = (0.15, 0.45)$ for `CIV`, $(0.55, 0.90)$ for `VAN`, and $(0.75, 0.95)$ for `ENG`. Otherwise $p_{\text{debris}} = 1.0$.

4. **Combined Traversability & Deterministic Binary Compatibility:**
   $$p_{\text{passable}}(c) = \text{clip}\!\left(p_{\text{thermal}}(c) \cdot p_{\text{smoke}}(c) \cdot p_{\text{debris}}(c),\; 0.0,\; 1.0\right), \qquad p_{\text{blocked}}(c) = 1.0 - p_{\text{passable}}(c).$$
   Hard physical blocking holds if $p_{\text{thermal}} \le 0.50$, $p_{\text{smoke}} < 0.50$, or post-front debris applies to `CIV` ($p_{\text{debris}} < 0.50$). Combined deterministic blocking is:
   $$\text{blocked} = \left(p_{\text{passable}} < p_{\text{crit}}\right) \lor \text{hard\_physical\_block}, \qquad p_{\text{crit}} = 0.50.$$
   For a multi-segment corridor (`evaluate_corridor_tcp`), corridor traversability uses the subdivision-invariant bottleneck bound $p_{\text{corridor}} = \min_k p_{\text{passable},k}$.

5. **Conservative Missing / Future-Only / Stale Telemetry Rule:**
   If `len(fire_t_s) == 0`, no causal observations satisfy `fire_t_s <= t_eval_s`, `telemetry_alive=False`, or `telemetry_last_update_s is not None and (t_eval_s - telemetry_last_update_s) > TELEMETRY_TIMEOUT_S`:
   - `status = PassabilityStatus.UNKNOWN_UNOBSERVED`, `dominant_mechanism = HazardMechanism.TELEMETRY_GAP`,
   - `telemetry_observed = False`, `requires_human_review = True`, `blocked = True`, `speed_factor = 0.0`,
   - `p_passable = UNOBSERVED_P_PASSABLE (0.25)`, `p_blocked = 0.75`.
   Passing a non-causal `telemetry_last_update_s > t_eval_s` raises `ValueError`.

### 3.3 `HazardMemory` Spatial-Temporal Persistence Rules (Upgrade #4)

`HazardMemory` tracks per-`(segment_id, vehicle_class)` state across chronological evaluations (`t_eval_s` monotonically non-decreasing per key):

1. **Hazard Latching & Origin Clock:** Whenever a live evaluation observes a hazard (`blocked=True`, `status in {BLOCKED, POST_FRONT_DEBRIS, DEGRADED_SPEED}`, or `p_passable < HAZARD_LATCH_P_THRESHOLD`), or an external hazard report is logged via `record_reported_hazard(segment_id, t_obs_s, ...)`, `HazardMemory` anchors `hazard_origin_t_s` to the impacting fire/report timestamp `latest_impact_source_t_s` (advancing only when a newer physical source or report arrives, preventing artificial clock resets during healthy live feeds) and stores `p_hazard_0`, `mechanism`, `was_blocked`, and `last_live_t_s`.
2. **Physically Bounded Burnout Envelope $p_{\text{cap}}(\Delta t, c)$:** For elapsed time $\Delta t = \max(0, t_{\text{eval}} - t_{\text{origin}})$:
   - Peak plateau ($0 \le \Delta t \le \tau_{\text{peak}}$): $p_{\text{cap}} = p_{\text{hazard},0}$ (no increase permitted).
   - Flaming burnout ($\tau_{\text{peak}} < \Delta t \le \tau_{\text{res}}$): linear ramp from $p_{\text{hazard},0}$ to $\max(p_{\text{hazard},0}, p_{\text{end\_flame}}(c))$, where $p_{\text{end\_flame}} = (0.15, 0.55, 0.75)$ for thermal/TCP hazards (`CIV`/`VAN`/`ENG`) and $0.85$ for smoke-only hazards.
   - Post-front debris ($\tau_{\text{res}} < \Delta t \le \tau_{\text{res}} + \tau_{\text{debris}}$): linear ramp to $(0.45, 0.90, 0.95)$ for thermal/debris hazards (and $1.0$ for smoke-only under live confirmation).
   - Beyond $\tau_{\text{res}} + \tau_{\text{debris}}$: $p_{\text{cap}} = 1.0$ under confirmed live telemetry.
3. **Dropout / Outage Conservative Clamping:**
   - **Under live telemetry with partial packet drops (`telemetry_observed=True`):** If an active fire packet drops out so `raw_eval.p_passable > p_cap`, `HazardMemory` caps output `p_passable = min(raw_eval.p_passable, p_cap)`, preserving `PERSISTENT_HAZARD` / `blocked=True` whenever `p_passable < 0.50` and flagging `requires_human_review = True`.
   - **Under feed blackout or timeout (`telemetry_observed=False` or silence $> \tau_{\text{stale}}$ without clearance confirmation):**
     - If the segment has an unconfirmed prior hazard: output `status = PassabilityStatus.PERSISTENT_HAZARD`, `blocked = True`, `telemetry_observed = False`, `requires_human_review = True`, `speed_factor = 0.0`, and `p_passable = min(p_cap, UNCONFIRMED_CLEARANCE_P_CAP[c])` ($\le 0.20 / 0.22 / 0.25 < 0.50$). **Silent transition to `OPEN` is impossible.**
     - If the segment had no prior hazard and feed silence exceeds $\tau_{\text{stale}}$: output `status = PassabilityStatus.UNKNOWN_UNOBSERVED`, `dominant_mechanism = HazardMechanism.TELEMETRY_GAP`, `blocked = True`, `telemetry_observed = False`, `requires_human_review = True`, `p_passable = min(last_live_p, UNOBSERVED_P_PASSABLE)`.
   - **Explicit Human Clearance:** `confirm_human_clearance(segment_id, t_clear_s)` clears persisted hazard records upon verified human review.

---

## 4. Benchmark Design & Telemetry-Dropout Stress Scenarios

### 4.1 Retrospective Replay Benchmarks (Read-Only Inputs)

1. **Camp Fire 2018 (`kcf-camp`):**
   - `195` placed `ROAD_CLOSED` (blocked) + `23` placed `ROAD_PASSABLE` observations from `test1_road_state.csv` (`218` total), using strict `500 m / ±60 min` held-out `FIRE_ARRIVAL` inputs (`784` rows from `observations_dedup.csv` + `classes_final.csv`), hourly 10-m wind from `rlf_camp_2018.json` (UTC converted to PST = UTC-8; flat-terrain fallback `road_slope_pct = 0.0` as no local Camp DEM is cached), plus `23` NIST TN 2252 burnover sites (`burnovers_tn2252.csv`).
   - False-block hours scored on the fixed hourly grid `2018-11-08 07:00 PST` to `2018-11-09 23:00 PST` across all `23` passable locations (`41 h × 23 = 943` site-hours).
   - Frozen deterministic text-rule class match for the `23` passable reports inherited verbatim from `PROTOCOL_EXP6.md` Section 3.1.
2. **March 2025 Korea (`RD1–RD12`):**
   - `12` road-blocking records (`RD1–RD8` expressways Route 30 / Route 55; `RD9–RD12` local mountain roads Route 34 / Local 911) from `kcf-roadcut/validation_table.csv`, `kcf-replay/fire_discs.json` (strictly causal `t_disc <= t_eval`), real Mapzen zoom-12 DEM (`planner/public/kcf-scene/data/terrain.js`), real KMA ASOS hourly wind (`kcf-gust/work/kma_asos_hourly.json`, nearest live station among Andong 136, Cheongsong 276, Yeongdeok 277, Uiseong 278), and `kcf-defend/roadnames.json` + region road graphs (`uiseong_andong_2025`, `yeongdeok_2025`).
   - Evaluated every `10 min` from `2025-03-25 06:00 KST` to `2025-03-26 08:00 KST` (`157` steps/corridor). Expressway pre-blocking false-block hours scored from `2025-03-25 06:00 KST` up to each record's `recorded_kst` (reporting both full `RD1–RD8` total and deduplicated unique-corridor totals). Hourly Brier/calibration evaluated from `06:00 KST` through `recorded_kst` (excluding a `±30 min` boundary buffer for open labels, with unbuffered sensitivity reported alongside).

### 4.2 Models Compared & Component Ablation Table

- **Models:** (1) Frozen binary baseline (`M0` / `MR` on Camp; `MEASURED` / `Raw-Disc` on Korea), (2) Naive PASS-4 (stateless, missing data -> `OPEN`, no `HazardMemory`, coupled draft `tau_res`), (3) PASS-4 v2 (decoupled `tau_res`, continuous `p_passable`, conservative `UNKNOWN_UNOBSERVED`, conservative `HazardMemory`, vehicle classes `CIV`/`VAN`/`ENG`).
- **Component Ablations:** (i) Full PASS-4 v2, (ii) `-slope_wind`, (iii) `-smoke`, (iv) `-burnout`, (v) `-vehicle_classes`, (vi) `-hazard_persistence` (under blackout/packet-drop stress).

### 4.3 Telemetry-Dropout Stress Scenarios (Deterministic Seed `20261214`)

Evaluated chronologically across the Camp Fire (218 road locations, 10-min steps across peak fire `2018-11-08 07:30–16:00 PST`) and March 2025 Korea (`RD1–RD12`, 10-min steps `2025-03-25 14:00–2025-03-26 02:00 KST`):

1. **Sustained Blackouts (`B in {30, 60, 120} min`):**
   - **Mode 1 (Total Feed Drop):** Live fire feed drops empty (`telemetry_alive=False`, empty observation buffer) during `[t_outage, t_outage + B]` anchored at active-fire onset (`Camp: 2018-11-08 09:00 PST` and `10:30 PST`; `Korea: 2025-03-25 17:30 KST` and `19:00 KST`).
   - **Mode 2 (Frozen Pre-Blackout Buffer Aging Out):** Live feed stalls at `t_outage` (`telemetry_last_update_s = t_outage`, only observations `<= t_outage` remain cached) across `[t_outage, t_outage + B]`.
2. **Random Packet Drops (`p_drop in {0.25, 0.50}`, seed `20261214`):**
   - At each 10-min evaluation tick, each active fire detection packet in the live buffer is independently dropped with probability `p_drop`.
3. **Primary Blackout Metric:** **Silent False-OPEN Rate** = fraction of previously blocked segment-ticks during the blackout/drop interval that silently revert to `status == OPEN` (`blocked == False`) without live clearance confirmation.

---

## 5. Frozen Pass/Fail Criteria

| Criterion | Metric & Frozen Threshold |
|---|---|
| **`V2-1` (Bug Fixes & Invariants)** | Empty/future-only/timed-out input -> `UNKNOWN_UNOBSERVED` (`telemetry_observed=False`, `requires_human_review=True`, `blocked=True`, `0` silent `OPEN`); identical `tau_res = 3600 s` across `CIV`/`VAN`/`ENG`; `0` vehicle-class monotonicity violations; `0` burnout monotonicity violations; `0` causality leaks. |
| **`V2-2` (Camp Fire Replay)** | `PASS-4 v2 (CIV)` sensitivity `>= 0.75` on `195` blocked reports; `PASS-4 v2 (ENG)` specificity `>= 0.50` and class-matched specificity `>= 0.55` on `23` passable reports; lower false-block hours than `MR`; lower Brier score AND balanced Brier score (class-matched `p_passable`) than binary `MR`. |
| **`V2-3` (Korea `RD1–RD12` Replay)** | `PASS-4 v2 (CIV)` detects `>= 10/12` road blocks (`>= 3/4` local roads `RD9–RD12` within `[-120, +30] min`); reduces expressway (`RD1–RD8`) pre-blocking false-block hours by `>= 50%` vs `MEASURED`; lower Brier score than `MEASURED`. |
| **`V2-4` (Telemetry-Dropout Resilience)** | **`0.0%` silent false-OPEN rate** on previously blocked segments across all blackout durations (`30 / 60 / 120 min`, Modes 1 & 2) and packet-drop rates (`25% / 50%`) on both Camp Fire and Korea; `0` burnout-rate cap violations; `100%` human-review flagging during stale blackouts (`silence > 30 min`). |
| **`V2-5` (Regression & Determinism)** | `67/67` existing `pytest` tests + `100%` of new `tests/test_pass4_v2.py` pass; bit-for-bit identical deterministic replay (`0` SHA-256 diffs). |

**Failure Policy:** Any criterion failing its frozen threshold is reported verbatim as **`FAIL`** in `results_exp6/EXP6_PASS4_V2_SUMMARY.md` and `context/IDEAS_AND_TRIALS.md`. No parameter or threshold is tuned after benchmark execution.
