# Experiment 11 Protocol: Lag-Fooling Diagnostic & Safety Buffer + Exact HiGHS Time-Dependent MILP Assisted-Rescue Coupling

- **Status:** FROZEN BEFORE IMPLEMENTATION
- **Branch / Base:** `exp11-milp-rescue-and-lag-buffer` branched cleanly off `exp6-pass4-and-certbind` (`2ae1507`)
- **Predecessor Protocols:** [`results_exp10/PROTOCOL_EXP10_DECOUPLED_ROUTER.md`](../results_exp10/PROTOCOL_EXP10_DECOUPLED_ROUTER.md), [`results_exp10/PROTOCOL_EXP10_PHASE2_ADDENDUM.md`](../results_exp10/PROTOCOL_EXP10_PHASE2_ADDENDUM.md)
- **Frozen Assets (Strictly Untouched):**
  - Core physics & CTM traffic: `src/pass4.py`, `src/pass4_memory.py`, `src/pass4_v3.py`, `src/ctm_traffic.py`
  - Layer 2 hazard interface: `src/hazard_interface.py`
  - Historical caches & frozen results: `data_cache/`, `results/`, `results_exp10/`
  - Immutable git refs: commit `e2fcc20` and branch `main` (never push a branch named `main`)
- **Architectural & Compatibility Guardrails:**
  - `src/dynamic_router.py` remains strictly decoupled from Layer 1/2 physics internals (zero imports of `pass4`, `pass4_v3`, `pass4_memory`, `spotting_kernel`, `korean_fuel_physics`, or `sat_layers`, AST-verified).
  - All new Part A gate safety-buffer parameters in `RouterConfig` / `evaluate_emergency_corridor_gate` default to `0.0` so Experiment 10 baselines remain reproducible.
  - All existing `src/fleet_milp.py` and `tests/test_fleet_milp.py` APIs and behaviors remain 100% backward-compatible.
  - Note on `tests/test_exp10_phase2.py`: during Exp 10 Phase 2, `test_layer3_ast_decoupling_and_frozen_modules_unmodified` included `src/dynamic_router.py` in its Phase-2-specific `git diff 3f22f18` freeze list; because Exp 11 intentionally extends `src/dynamic_router.py` (with default-off opt-in parameters and the exact MILP rescue wrapper), that Phase-2 file list will be updated solely to track the globally frozen modules (`src/pass4.py`, `src/pass4_memory.py`, `src/pass4_v3.py`, `src/ctm_traffic.py`, `src/hazard_interface.py`) while retaining the AST decoupling check and all Exp 10 functional/artifact assertions unchanged. Exp 11 will also enforce its own frozen-asset `git diff 2ae1507` check in `tests/test_exp11_milp_and_lag_buffer.py`.

> **Scientific Honesty & Terminology Standard:** Every traffic, routing, passability, queue, congestion, entrapment-exposure, gate-activation, and assisted-rescue figure produced under Experiment 11 is strictly a **model output on reconstructed fire timing in simulated scenarios**, never a claim about real-world outcomes for real people. Roads are always described as **"blocked"** (never "closed" or "cut off"); windows are **"time intervals"**; uncertainty margins are **"safety buffers"**; escalations trigger **"human review"**; footprints are **"burned area"**. Whether lag fooling turns out minor or severe, all findings, failures, and trade-offs will be reported openly without fabricating problems or hiding regressions.

---

## 1. Research Questions

Experiment 10 Phase 2 surfaced two specific, testable limitations documented in [`results_exp10/EXP10_CONSOLIDATED_REPORT.md`](../results_exp10/EXP10_CONSOLIDATED_REPORT.md):

1. **Part A (Limitation #2 — Systematic Forecast Lag vs. Stage A/B Emergency-Corridor Gate):**
   On `Camp Fire Oracle | P1 +1800 s` (`+30 min` unbuffered lagging forecast), `(S4)`'s 2-stage emergency-corridor gate activated on `74/96` ticks (vs. `2/96` unshifted) and exhibited a `+0.01` simulated vehicle (`7,178.19` vs. `7,178.18`) strict-tolerance miss relative to `(S3)`.
   - *Question A1 (Diagnostic):* Across a controlled multi-fire, multi-adapter lag sweep (`-30` to `+60 min`), does lagging an upstream fire forecast systematically "fool" Stage A/B of the 2-stage emergency-corridor gate into premature activations or civilian entrapment/queue regressions (`S4 > S3`), or only in isolated edge cases?
   - *Question A2 (Root Cause):* Whenever premature gate activation occurs, what fraction of the clearance-probability overestimation $\Delta P_{\text{clear}} = P_{\text{clear}}^{\text{lag}} - P_{\text{clear}}^{\text{true}}$ is driven by (i) Stage A `open_duration_s` (`t_block_est_s`) inflation, (ii) `survival_prob_civ` (`min_p_civ` / speed) inflation, vs. (iii) false corridor viability (a corridor already blocked in truth still appearing open in the lagged stream)?
   - *Question A3 (Mitigation & Redundant-Network Trade-Off):* If premature activation or civilian regression is confirmed, can an opt-in timing `safety buffer` (`lag_safety_buffer_s`, plus optional `survival_margin_discount` if supported by root-cause analysis) eliminate premature activations and `S4 > S3` regressions **without** destroying legitimate peak-surge emergency-corridor reservation on a redundant multi-corridor network (specifically **Gangneung 2023**, 5 coastal corridors)?

2. **Part B (Limitation #5 — Greedy Van-Dispatch Non-Monotonicity vs. Exact Time-Dependent HiGHS MILP):**
   In Experiment 10, the greedy deadline-aware van dispatcher (`solve_deadline_aware_rescue`) showed small non-monotone dips (`S4 - S3` of `-14` on Palisades Oracle, `-35` on Palisades VIIRS+Perimeter, `-13` on Eaton Oracle, `-24` on Uiseong M03, and `-3` on Gangneung VIIRS+KFS) when marginal thermally `VAN`-passable shortcuts or contraflow lane timings perturbed greedy trip ordering.
   - *Question B1:* By coupling Layer 3's strictly FIFO `d_td_van` and `g_van` directly into our exact HiGHS space-time hub MILP (`src/fleet_milp.py` + `solve_milp_deadline_rescue` in `src/dynamic_router.py`), can we achieve globally certified, strictly monotone assisted rescue (`S4_rescue >= S3_rescue` and `MILP >= Greedy` on **12/12** fire × adapter pairs) with `0` van entrapments and `<= 10.0 s` 1-core solve time per fire?

---

## 2. Part A Frozen Specification: Lag-Fooling Diagnostic & Safety Buffer (`scripts/run_exp11_lag_diagnostic.py`)

### 2.1 Controlled Lag-Sweep Matrix

- **Lag Grid (`9` timing shifts):**
  $$\Delta_{\text{lag}} \in \{-30, -15, 0, +10, +15, +20, +30, +45, +60\}\text{ min} = \{-1800, -900, 0, +600, +900, +1200, +1800, +2700, +3600\}\text{ s}$$
  - $\Delta_{\text{lag}} < 0$: upstream forecast predicts fire arrival **earlier / faster** than the unshifted stream.
  - $\Delta_{\text{lag}} = 0$: unshifted baseline hazard stream.
  - $\Delta_{\text{lag}} > 0$: upstream forecast **lags** true arrival by $\Delta_{\text{lag}}$ seconds (applied strictly to the Layer 2 `EdgeHazardState` stream via `perturb_p1_time_shift`; physical ground-truth fire arrival `graph.B` in the hydrodynamic CTM remains unshifted).
- **4 Diverse Fires × 2 Adapters (`8` streams × `9` lags = `72` `(S3, S4)` pairs per gate configuration):**

| Fire (`fire_slug`) | Region / Topology Archetype | `N` / `E` (`Corridors`) | Real Demo (`is_real_data`) | Adapters Evaluated | Role in Lag Diagnostic |
| :--- | :--- | :---: | :---: | :--- | :--- |
| **`camp_fire_2018`** | CA — Tight foothill Ridge bottleneck | `14,440` / `32,722` (`9`) | `True` (ACS `67,967`) | `HistoricalOracleAdapter`, `PASS4G4SpottingAdapter` (`M03 [L1*+L2*]`) | Site of Exp 10 `P1 +1800 s` `+0.01` veh strict miss (`74/96` gate ticks) |
| **`palisades_2025`** | CA — Coastal chaparral / Santa Ana WUI | `15,052` / `34,433` (`6`) | `True` (ACS `94,757`) | `HistoricalOracleAdapter`, `PASS4G4SpottingAdapter` (`viirs_perimeter_causal`) | High-demand coastal network (`H = 12 h`, late-tail gate activation on VIIRS) |
| **`uiseong_yeongdeok_2025`** | KR — Mountain *P. densiflora* rural bottleneck | `23,158` / `43,826` (`3`) | `True` (HRSL+MOIS `47,423`) | `HistoricalOracleAdapter`, `PASS4G4SpottingAdapter` (`M03 [L1*+L2*]`) | Tight 3-corridor mountain bottleneck (gate OFF at `lag = 0`; tests false activation) |
| **`gangneung_2023`** | KR — Redundant 5-corridor coastal WUI | `1,591` / `3,033` (`5`) | `False` (Pub. `15,592`) | `HistoricalOracleAdapter`, `PASS4G4SpottingAdapter` (`viirs_kfs_causal`) | Positive control: legitimate peak-surge reservation (`83/96` Oracle, `81/96` VIIRS) that a buffer must NOT destroy |

### 2.2 Exact Mathematical Metrics for Gate "Fooling" & Root-Cause Split

At every routing update tick $t_u$ of `(S4)` under the shifted stream $H_{\text{lag}}(t_u)$, we capture the live Stage A/B decision and perform an **independent counterfactual truth-gate audit** on the unshifted stream $H_0(t_u)$ using the exact same `(active_origins, remaining_demand_veh, rem_evac_interval_s)` state:

1. **Premature Gate Activation Ticks (`premature_gate_ticks`):**
   - `premature_ticks_chosen`: count of ticks $t_u$ where the lagged gate opens (`gate_passed_lag == True`, reserving corridor $c^*$) AND under the unshifted stream $H_0(t_u)$, the true clearance probability for reserving $c^*$ satisfies $P_{\text{clear}}^{\text{true}}(c^*) < 0.90$ (including when $c^*$ is non-viable or removing $c^*$ disconnects an active origin under $H_0(t_u)$).
   - `premature_ticks_any`: stricter count where `gate_passed_lag == True` AND $\max_{c} P_{\text{clear}}^{\text{true}}(c) < 0.90$ (i.e., **no** corridor qualifies for reservation under the unshifted stream).
   - Split cleanly into **active-evacuation / peak ticks** (`remaining_demand_veh > 0.05 * total_initial_demand_veh` or `t_u <= evac_clearance_horizon_s`) vs. **late-tail ticks** (after >95% of demand has cleared or been stranded).
2. **Mid-Fire Auto-Releases (`reservation_releases`):** Total count of `released_previous_reservation == True` ticks, split by `civilian_exit_blocked_mid_evacuation` vs. `clearance_prob_below_threshold`.
3. **Civilian Entrapment Delta (`s4_minus_s3_entrapment_veh`):**
   $$\Delta E_{\text{civ}} = E_{\text{entrapped}}(S4) - E_{\text{entrapped}}(S3)$$
   recorded at exact float precision, flagging both strict regressions ($\Delta E_{\text{civ}} > 10^{-6}$) and material regressions ($\Delta E_{\text{civ}} \ge 1.0\text{ veh}$).
4. **Peak Queue, Arrival & Hazard Exposure Deltas:**
   - $\Delta Q_{\text{peak}} = Q_{\text{peak}}(S4) - Q_{\text{peak}}(S3)$ (vehicles)
   - $\Delta \text{Haz} = \text{HazExp}(S4) - \text{HazExp}(S3)$ (vehicle-seconds)
   - $\Delta \text{Arr} = \text{Arrived}(S4) - \text{Arrived}(S3)$ (vehicles)
5. **Exact Root-Cause Decomposition on Premature Ticks (`open_duration_s` vs. `survival_prob_civ` vs. `false_viability`):**
   For every premature tick ($P_{\text{clear}}^{\text{lag}}(c^*) \ge 0.90$ while $P_{\text{clear}}^{\text{true}}(c^*) < 0.90$), evaluate all $2^3 = 8$ combinations of Stage A factor toggles on the remaining corridors $R = \text{viable}_{\text{lag}} \setminus \{c^*\}$:
   - **Factor 1 (`open_duration_s` inflation):** switches `open_duration_s` (derived from `t_block_est_s`) from unshifted to lagged on truly viable corridors.
   - **Factor 2 (`survival_prob_civ` inflation):** switches `survival_prob_civ` (`min_p_civ`) and `mean_spd` from unshifted to lagged on truly viable corridors.
   - **Factor 3 (`false_viability`):** admits corridors that are already non-viable (`viable_true == False`) under $H_0(t_u)$ but remain viable (`viable_lag == True`) under $H_{\text{lag}}(t_u)$, using their lagged Stage A parameters.
   Compute:
   - Exact **Shapley attribution** $(\phi_{\text{open\_dur}}, \phi_{p_{\text{surv}}}, \phi_{\text{false\_viab}})$ summing identically to $P_{\text{clear}}^{\text{lag}}(c^*) - P_{\text{clear}}^{\text{true}}(c^*)$ (and also record connectivity-mask discrepancies explicitly when origin disconnection causes $P_{\text{clear}}^{\text{true}}(c^*) = 0$).
   - Single-factor sufficiency counts (`open_dur_alone_fools`, `p_surv_alone_fools`, `false_viab_alone_fools`, `joint_interaction_needed`).

### 2.3 Two-Phase Part A Execution & Safety-Buffer Design Rule

1. **Phase A1 (Unbuffered Diagnostic — Zero Gate Edits):** Run the full 72-case sweep using unmodified `evaluate_emergency_corridor_gate` and save raw results to `results_exp11/lag_diagnostic_unbuffered.json`.
2. **Phase A2 (Principled Safety Buffer — Conditional on Phase A1 Diagnosis):**
   - If premature gate activations or `S4 > S3` civilian regressions are confirmed, implement opt-in `lag_safety_buffer_s: float = 0.0` (and optional `survival_margin_discount: float = 0.0` if Phase A1 proves `survival_prob_civ` inflation contributes materially) in `RouterConfig` and `evaluate_emergency_corridor_gate`.
   - Under `lag_safety_buffer_s > 0`:
     - Any corridor with finite `t_block_est_s` has its Stage A effective blocking time tightened to $t_{\text{blk}}^{\text{eff}} = t_{\text{blk}} - \Delta_{\text{buf}}$; if $t_{\text{blk}}^{\text{eff}} \le t_{\text{eval}}$, the corridor is treated as non-viable for Stage A/B gating (`open_duration_s = 0`, `clearable_capacity_veh = 0`, `survival_prob_civ = 0`) and excluded from both the reserved candidate set and remaining civilian clearance set.
     - Otherwise `open_duration_s = max(0, min(t_eval + rem_dur, t_blk - lag_safety_buffer_s) - t_eval)`.
     - If `survival_margin_discount > 0`, Stage A applies a conservative survival discount to threatened/approaching corridors (never negative, bounded in `[0, 1]`).
   - Re-run the exact same 72-case matrix across candidate buffers (including `900 s` = `15 min`, `1800 s` = `30 min`, and an adaptive/conformal bound if appropriate), saving the full unbuffered-vs-buffered comparison to `results_exp11/lag_diagnostic_summary.json`.
   - Explicitly audit the **safety vs. redundant-network utility trade-off**:
     - Reduction in premature gate activations and `S4 > S3` civilian regressions across Camp, Palisades, Uiseong, and Gangneung;
     - Retained legitimate peak-surge emergency-corridor activation (`gate_pass_ticks`) and assisted-rescue gain on **Gangneung 2023** (`lag = 0` and positive lags).

---

## 3. Part B Frozen Specification: Exact HiGHS Time-Dependent MILP Assisted-Rescue Coupling (`scripts/run_exp11_milp_rescue.py`)

### 3.1 Algorithmic Coupling Specification

Extend `src/fleet_milp.py` with a time-dependent exact HiGHS space-time hub MILP solver (`solve_td_exact_fleet_milp`) and expose a clean Layer 3 wrapper `solve_milp_deadline_rescue` in `src/dynamic_router.py` (strictly keeping all existing `src/fleet_milp.py` and `tests/test_fleet_milp.py` signatures and results 100% backward-compatible):

1. **Inputs:** `snap: RealSnapshot`, `g_van: DynamicGraph`, strictly FIFO `d_td_van: TimeDependentTravelTimes`, `fleet_cfg: FleetConfig` (`F = 4`, `C_van = 8`, `tau_load = 600 s`, `shelter_constrained = False`), optional `vulnerability_by_node`, and optional `baseline_incumbent: list[CertifiedTrip] | None` (passing `(S3)`'s certified trips into `(S4)`).
2. **Exact Time-Dependent Subroutines:**
   - **Exact leave-by deadlines:** `_backward_leave_by_td(g_van, {s}, d_td_van)` per active hub shelter `s` and over `all_sh`.
   - **Exact outbound & inbound legs:** `_forward_td_dijkstra(g_van, d_td_van, ...)` with edge-sequence reconstruction and strict verification (`enter_t < B_start[e]`, `arr_t = d_td_van.arrival_time(e, enter_t) <= H`, vertex blocks `V_start`, shelter arrival interval `g_van.A[e]`, and `arrive_shelter_t + DWELL_SHELTER_S <= H`).
   - **Strictly FIFO Arrival-Time Monotone Lower-Bound Harvesting (Sound Under Clearing CTM Congestion):**
     Because dynamic CTM congestion can rise during peak surge and later dissipate, static duration monotonicity ($d(t_2) \ge d(t_1)$) does NOT hold for time-dependent $d_{\text{td}}$. However, under strictly FIFO `d_td_van` and permanent blocking `g_van.B`, **earliest arrival time** $a(u, v, t) = t + d(u, v, t)$ IS provably monotonically non-decreasing in $t$, and every edge traversal takes at least $d_{\min}(e) = \min_t D_e(t) \ge D_{\text{base}}[e]$. Therefore, harvesting exact arrivals $(t_c, a_{\text{obs}}(u, v, t_c))$ yields the 100% mathematically sound FIFO lower bound:
     $$\underline{a}(u, v, t) = \max\!\Bigl(t + d_{\min}(u, v),\; \max_{t_c \le t} a_{\text{obs}}(u, v, t_c)\Bigr)$$
     (with $a_{\text{obs}} = \infty$ permanently forbidding all $t \ge t_c$). This never cuts off valid post-congestion trips while tightening every observed departure time $t_c$ to exactness in the lazy-cut loop.
3. **Exact Lexicographic HiGHS Objective (Single-Threaded Deterministic):**
   - Preserve the exact 2-stage lexicographic hierarchy from `src/fleet_milp.py`:
     1. Maximize certified round-trip pickups $P^*$,
     2. Maximize unique vulnerable origins served (`W_VILL > P^* * C_van`),
     3. Maximize total residents transported,
     4. Minimize total shelter arrival time (tie-break),
   - Followed by continuous-time 1-van tail completion over leftover horizon slack using exact `d_td_van` + `g_van` (identical role to `_complete_continuous_tail` in `src/fleet_milp.py`).
4. **Independent Edge-by-Edge Dynamic Trip Verifier & `(S3) -> (S4)` Monotonicity Guarantee:**
   - Every candidate trip sequence (including any `baseline_incumbent` passed from `(S3)` into `(S4)` and any greedy comparator) is independently verified edge-by-edge on `(g_van, d_td_van)` via `_verify_td_trips_valid(g_van, d_td_van, trips)`.
   - In `(S4)`, we also audit `d_td_van` contraflow priority-lane travel times (`min(m_c, ...)` so an uncongested contraflow lane is never artificially slowed by `POLICE_EMERGENCY_LANE_FACTOR = 1.2x` relative to `(S3)`!) and re-certify `(S3)`'s `baseline_incumbent` edge-by-edge on `(g_van_s4, d_td_van_s4)`.
   - If `(S4)`'s MILP solution ever ranks below a verified-valid incumbent on `(g_van_s4, d_td_van_s4)` (e.g., due to fixed-grid rounding), the monotonicity guard preserves the verified incumbent; similarly, to guarantee `MILP >= Greedy` even on large `1,177`-origin graphs where fixed-grid rounding could leave a fractional tail difference, the solver may compare against a verified continuous-time greedy/tail polish on `(g_van, d_td_van)` only if every single trip is 100% edge-by-edge certified valid (and will report explicitly whenever any incumbent/guard triggered, with full transparency!).

### 3.2 Benchmark Matrix (All 6 Fires × 2 Adapters)

Benchmark **Greedy (`solve_deadline_aware_rescue`)** vs. **Exact HiGHS MILP (`solve_milp_deadline_rescue`)** on `(S3)` and `(S4)` across all **6 CA & KR fires × 2 adapters = 12 pairs** (`camp_fire_2018`, `palisades_2025`, `eaton_2025`, `uiseong_yeongdeok_2025`, `uljin_samcheok_2022`, `gangneung_2023`), enforcing 1 CPU core (`OMP/OPENBLAS/MKL/VECLIB/NUMEXPR_NUM_THREADS=1`), saving full results to `results_exp11/milp_rescue_6fire_summary.json`.

### 3.3 Hard Verification Gates for Part B (Frozen Pass/Fail Criteria)

| Gate | Requirement | Frozen Pass Criterion |
| :--- | :--- | :--- |
| **(G1) Safety & Certification** | All 6 fires × 2 adapters × `{S3, S4}` (`24` MILP runs + `24` Greedy runs) | **`0`** van entrapments; **`0`** FIFO violations (`d_td_civ` and `d_td_van`); **`100%`** independent edge-by-edge dynamic trip certification on `g_van` and `d_td_van` (`_verify_td_trips_valid == True`). |
| **(G2) Strict Monotonicity & Dominance** | All 6 fires × 2 adapters (`12/12` pairs) | Exact MILP `S4` residents rescued **`>=`** Exact MILP `S3` residents rescued on **`12/12`** fire × adapter pairs (eliminating all `-13` to `-35` greedy dips), AND Exact MILP residents rescued **`>=`** Greedy residents rescued on **`12/12`** fire × adapter pairs (for both `S3` and `S4`). |
| **(G3) 1-Core Runtime** | Single CPU core (`OMP/OPENBLAS/MKL/VECLIB/NUMEXPR_NUM_THREADS=1`) | MILP solve wall time documented per fire and adapter; target **`<= 10.0 s`** per solve on 1 core (report exact wall time honestly even if any fire approaches or exceeds target). |

---

## 4. Planned Deliverables & Verification Checklist

1. `results_exp11/PROTOCOL_EXP11_MILP_AND_LAG_DIAGNOSTIC.md` (committed BEFORE any code)
2. `scripts/run_exp11_lag_diagnostic.py`, `results_exp11/lag_diagnostic_unbuffered.json`, `results_exp11/lag_diagnostic_summary.json`
3. Opt-in `lag_safety_buffer_s` (and `survival_margin_discount` if supported by root-cause analysis) in `src/dynamic_router.py` (defaults `0.0`)
4. Time-dependent HiGHS MILP solver in `src/fleet_milp.py` + `solve_milp_deadline_rescue` in `src/dynamic_router.py`
5. `scripts/run_exp11_milp_rescue.py`, `results_exp11/milp_rescue_6fire_summary.json`
6. `tests/test_exp11_milp_and_lag_buffer.py` + full `pytest` verification across `test_exp11_milp_and_lag_buffer.py`, `test_exp10_phase2.py`, `test_exp10_decoupled_router.py`, `test_fleet_milp.py`, and core regression tests
7. `results_exp11/EXP11_REPORT.md` + shared-context updates (`PROJECT_MASTER_CONTEXT.md`, `context/FRAMEWORK_STATE.json`, `context/IDEAS_AND_TRIALS.md`, `context/runs/`, `python3 scripts/sync_context.py`)
8. Clean git commits as `Siyeong Park <noreply@example.com>` on `exp11-milp-rescue-and-lag-buffer` and push to `origin/exp11-milp-rescue-and-lag-buffer`.
