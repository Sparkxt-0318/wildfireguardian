# Experiment 11 Report — Lag-Fooling Safety Buffer & Exact HiGHS Time-Dependent MILP Assisted Rescue

**Branch:** `exp11-milp-rescue-and-lag-buffer` (branched off Exp 10 Phase 2 base `2ae1507`; protocol frozen prior to implementation at commit `38af865`)  
**Frozen Protocol:** [`results_exp11/PROTOCOL_EXP11_MILP_AND_LAG_DIAGNOSTIC.md`](PROTOCOL_EXP11_MILP_AND_LAG_DIAGNOSTIC.md)  
**Primary Artifacts:**
- Part A Unbuffered Diagnostic: [`results_exp11/lag_diagnostic_unbuffered.json`](lag_diagnostic_unbuffered.json)
- Part A Buffered Comparison: [`results_exp11/lag_diagnostic_summary.json`](lag_diagnostic_summary.json)
- Part B 6-Fire × 2-Adapter MILP Benchmark: [`results_exp11/milp_rescue_6fire_summary.json`](milp_rescue_6fire_summary.json)

> **Scientific Framing & Disclaimer:** All traffic, routing, corridor-gating, queue, simulated entrapment, hazard-exposure, and assisted-rescue figures in this report are strictly **model outputs on reconstructed fire timing in simulated scenarios**. They do not represent measured field outcomes or claims about what would have happened to real people. Mathematical exactness (exact HiGHS optimality on the constructed MILP, zero FIFO violations, and independent edge-by-edge route certification) is strictly distinct from physical fireground safety, which remains subject to upstream fire-arrival error and requires **human review**.

---

## 1. Executive Summary

Experiment 11 investigated and resolved two open limitations documented in Experiment 10 Phase 2 (`results_exp10/EXP10_CONSOLIDATED_REPORT.md`):

1. **Part A — Limitation #2 (Upstream Lag Fooling of the 2-Stage Emergency-Corridor Gate):**
   - **Controlled Unbuffered Diagnostic (`72` cases = `4` fires × `2` adapters × `9` lags `[-30, -15, 0, +10, +15, +20, +30, +45, +60]` min):** Lag fooling is **real, systematic, and bidirectional** (affecting both late `+` lags and early `-` lags), producing **`217` premature chosen-corridor ticks** (`28` during active evacuation peak), **`93` premature any-corridor ticks** (`28` peak), **`64` mid-fire automatic releases**, and **`4/72` strict `S4 > S3` civilian entrapment regressions** (`3` material `>= 1.0` veh: Camp Fire Oracle `+30m` `+0.01`, `+45m` `+4.00`, `+60m` `+3.90`; and Gangneung VIIRS `-30m` **`+18.20` veh** and **`+71.05` veh** peak queue).
   - **Root-Cause Diagnosis:** Exact 3-factor Shapley attribution and controlled ablations identified three distinct causes: (i) a latent `rem_orig_dem` zero-key bug in `src/dynamic_router.py` that prematurely dropped remaining civilian demand to `0` once origin buffers drained (`3/4` entrapment regressions on Camp Fire Oracle), (ii) positive-lag `t_block_est_s` inflation keeping already-blocked corridors falsely viable (`208/217` premature ticks; **`99.98%`** pooled Shapley share from `open_duration` + `false_viability` vs. **`0.02%`** from `survival_prob_civ`), and (iii) negative-lag premature burnout reopening during Gangneung's `4.5 h` polar VIIRS gap (`9/217` premature ticks, driving `+18.20` veh entrapment).
   - **Principled Two-Sided Timing Safety Buffer (`lag_safety_buffer_s`, opt-in default `0.0`):** Combining the demand-accounting fix with a two-sided Stage A **safety buffer** (pre-arrival tightening `t_blk_eff = t_blk - lag_safety_buffer_s` plus post-blocking burnout cooldown `t_eval - corridor_last_blocked_t <= lag_safety_buffer_s`) at **`buf_30m` (`1800 s`, recommended Pareto knee)** eliminates **`100%` (`4/72 -> 0/72`) of `S4 > S3` civilian entrapment regressions** (`max dEnt = +0.00`, `max dPeakQ = +0.00`), eliminates **`100%` (`43 -> 0`) of `prem_any` ticks across all `56` cases with `|lag| <= 30 min`** (`93 -> 13` across all `72` cases, `-86.0%`), and **preserves Gangneung 2023 `lag = 0` Oracle reservation `100%` (`83/96` ticks, `12/12` peak)** while retaining `66/96` ticks (`6/12` peak) on Gangneung VIIRS. A conformal `60 min` buffer (`buf_60m_conf`, `3600 s`) reaches **`0/72` `prem_any` and `0/72` `prem_peak`** across the entire `[-30, +60]` min sweep, with the honest trade-off of trimming Gangneung VIIRS `lag = 0` peak ticks (`12 -> 0`).

2. **Part B — Limitation #5 (Exact HiGHS Time-Dependent MILP Assisted-Rescue Coupling):**
   - Coupled Layer 3's strictly FIFO `d_td_van` and vehicle-class `g_van` into a new exact time-dependent HiGHS space-time hub MILP (`src/fleet_milp.py::solve_td_exact_fleet_milp`, exposed in Layer 3 as `src/dynamic_router.py::solve_milp_deadline_rescue`, AST-verified zero Layer 1/2 physics imports), using strictly FIFO arrival-time monotone lower bounds (`lb_arr(u, v, t) = max(t + d_min(u, v), max_{tc <= t} arr_obs(u, v, tc))`, sound even when CTM rush-hour congestion later dissipates) and verified `(S3) -> (S4)` incumbent recertification.
   - Also diagnosed and fixed an uncongested contraflow slowdown bug in `src/dynamic_router.py` (`mv = min(m_c, ...)` so `S4` emergency priority lanes never artificially penalize uncongested `1.0x` roads by `1.2x` relative to `S3`; zero effect on civilian CTM).
   - **All 3 Hard Gates Passed (`12/12` fire × adapter pairs across all 6 CA & KR fires on 1 CPU core):**
     - **(G1) `12/12` PASS:** `0` van entrapments, `0` FIFO violations, `100%` independent edge-by-edge dynamic trip certification (`verify_td_trips_valid`), and `12/12` successful `(S3) -> (S4)` incumbent recertification.
     - **(G2) `12/12` PASS:** Strict monotonicity `MILP S4 >= MILP S3` on **`12/12` pairs** (`0` dips, eliminating both Exp 10's `-13` to `-35` pre-fix greedy dips and the remaining `3/12` post-fix greedy dips) AND `MILP >= Greedy` on **every single fire × adapter pair** in both `S3` and `S4`. Pooled across all `12` pairs, certified simulated rescues rose from **`4,487 -> 6,506` (`+2,019`, `+45.0%`) in `S3`** and **`4,845 -> 6,853` (`+2,008`, `+41.4%`) in `S4`** with the exact same `F = 4` van fleet.
     - **(G3) `12/12` PASS:** Single-core (`OMP/OPENBLAS/MKL/VECLIB/NUMEXPR_NUM_THREADS=1`) MILP wall time was **`4.05 s` median** and **`8.86 s` maximum** across all `24` `(S3, S4)` solves (every fire `<= 10.0 s`).

---

## 2. Part A — Lag-Fooling Diagnostic & Safety-Buffer Evaluation

### 2.1 Unbuffered vs. Buffered Aggregate Matrix (`72` Cases: `4` Fires × `2` Adapters × `9` Lags `[-30m..+60m]`)

All metrics below are model outputs on reconstructed fire timing in simulated scenarios (`100%` CTM mass conservation `<= 1e-13`, `0` FIFO violations, `0` monotonicity violations, `all_invariants_ok = True` across all `5 × 72 = 360` buffered/unbuffered runs):

| Gate Configuration | `lag_safety_buffer_s` | Strict Demand Fix | Gate-Pass Ticks | Premature Chosen (`prem_ch`) | Premature Peak (`prem_pk`) | Premature Any (`prem_any`) | Mid-Fire Releases | Strict `S4 > S3` Entrapment Cases | Material (`>= 1` veh) Cases | Max `S4 - S3` Entrapment (veh) | Max `S4 - S3` Peak Queue (veh) |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **`unbuffered_0m`** (Exp 10 baseline) | `0 s` | `False` | `2,527` | `217` | `28` | `93` | `64` | **`4 / 72`** | **`3 / 72`** | **`+18.20`** | **`+71.05`** |
| **`demand_fix_0m`** (demand-bug ablation) | `0 s` | `True` | `1,905` | `166` | `37` | `75` | `49` | `1 / 72` | `1 / 72` | `+10.87` | `+71.05` |
| **`buf_15m`** | `900 s` | `True` | `1,817` | `115` | `15` | `34` | `48` | `1 / 72` | `1 / 72` | `+32.02` | `+0.00` |
| **`buf_30m`** **(Recommended Pareto Knee)** | **`1800 s`** | **`True`** | **`1,750`** | **`87`** | **`4`** | **`13`** | **`34`** | **`0 / 72`** | **`0 / 72`** | **`+0.00`** | **`+0.00`** |
| **`buf_60m_conf`** (Conformal 60m upper bound) | `3600 s` | `True` | `1,671` | `72` | **`0`** | **`0`** | **`16`** | **`0 / 72`** | **`0 / 72`** | **`+0.00`** | **`+0.00`** |

**Within-buffer slice (`|lag| <= 30 min`, `56` cases across `-30, -15, 0, +10, +15, +20, +30 min`):**
- `unbuffered_0m`: `102` `prem_ch` (`17` peak), **`43` `prem_any` (`17` peak)**.
- `buf_15m`: `48` `prem_ch` (`9` peak), `13` `prem_any` (`9` peak).
- **`buf_30m`:** **`0` `prem_peak`, `0` `prem_any` (`100%` elimination of all `43` `prem_any` and `17` `prem_peak` ticks within `|lag| <= 30 min`!)**, `0/56` regressions; the remaining `30` `prem_ch` ticks are strictly zero-demand late-tail ticks where an alternate corridor was truly open (`prem_any = 0`, `dEnt = +0.00`).
- All `13` remaining `prem_any` ticks (`4` peak) under `buf_30m` occur **strictly at lags exceeding the buffer** (`+45m` and `+60m` > `30m`), and drop to **`0`** once the buffer covers `60 min` (`buf_60m_conf`).

### 2.2 Per-Fire × Adapter Premature-Tick & Regression Audit (All 9 Lags Pooled)

Format: `prem_ch / prem_any (prem_pk)` across the `9` lags per `(fire, adapter)`:

| Fire | Adapter | `unbuffered_0m` | `demand_fix_0m` | `buf_15m` | `buf_30m` | `buf_60m_conf` | Notes |
| :--- | :--- | :---: | :---: | :---: | :---: | :---: | :--- |
| **Camp Fire 2018** | `historical_oracle` | `65 / 35 (0)` [`+4.00` veh] | `3 / 3 (0)` [`+0.00`] | `0 / 0 (0)` | **`0 / 0 (0)`** | **`0 / 0 (0)`** | Demand fix clears `3/3` Camp regressions (`+0.01`, `+4.00`, `+3.90`); `buf >= 15m` hits `0/0`. |
| **Camp Fire 2018** | `pass4_g4_spotting_m03` | `0 / 0 (0)` | `0 / 0 (0)` | `0 / 0 (0)` | `0 / 0 (0)` | `0 / 0 (0)` | Zero false activations across all lags. |
| **Palisades 2025** | `historical_oracle` | `30 / 30 (0)` | `30 / 30 (0)` | `19 / 19 (0)` | `9 / 9 (0)` | **`0 / 0 (0)`** | Exact timing-buffer cutoff: `0` prem for all `lag <= buf`. |
| **Palisades 2025** | `pass4_g4_spotting_viirs` | `45 / 0 (0)` | `45 / 0 (0)` | `41 / 0 (0)` | `38 / 0 (0)` | `36 / 0 (0)` | Zero-demand tail polar-VIIRS unseen-overpass residual (`prem_any = 0`, `dEnt = +0.00`). |
| **Uiseong-Andong 2025** | `historical_oracle` | `0 / 0 (0)` | `0 / 0 (0)` | `0 / 0 (0)` | `0 / 0 (0)` | `0 / 0 (0)` | 3-corridor mountain bottleneck naturally safe (`0/1,728` activations). |
| **Uiseong-Andong 2025** | `pass4_g4_spotting_m03` | `0 / 0 (0)` | `0 / 0 (0)` | `0 / 0 (0)` | `0 / 0 (0)` | `0 / 0 (0)` | Naturally safe (`0/1,728` activations). |
| **Gangneung 2023** | `historical_oracle` | `19 / 19 (19)` | `19 / 19 (19)` | `9 / 9 (9)` | **`4 / 4 (4)`** | **`0 / 0 (0)`** | `buf_30m` clears `+10..+30m` (`0/0`), leaves `4` peak ticks only at `+45/+60m`. |
| **Gangneung 2023** | `pass4_g4_spotting_viirs` | `58 / 9 (9)` [`+18.20` veh] | `69 / 23 (18)` [`+10.87`] | `46 / 6 (6)` [`+32.02`] | **`36 / 0 (0)`** [`+0.00`] | **`36 / 0 (0)`** [`+0.00`] | Two-sided burnout cooldown eliminates `-30m/-15m` regressions; `36` late-tail `prem_any=0` VIIRS gap ticks remain. |

### 2.3 Three-Mechanism Root-Cause Decomposition (Shapley Attribution)

Pooled across all `217` unbuffered premature chosen-corridor ticks (where exact 3-factor Shapley counterfactual decomposition over `{open_duration_s, survival_prob_civ, false_viability}` was computed against the unshifted ground-truth hazard stream):
1. **Latent `rem_orig_dem` zero-key bug (`src/dynamic_router.py:1945–1953`):** Once all origin queues drained (`w_rem == 0`), `rem_orig_dem` retained `{origin: 0.0}` keys (`bool(rem_orig_dem) == True`, `sum == 0.0`), bypassing the `in_net_active_veh` fallback and collapsing `remaining_demand_veh` from `~15,929` veh to `0.0` veh at `t = 4,800–6,900 s` on Camp Fire Oracle. Fixing this alone (`strict_in_network_demand=True`, auto-enabled whenever `lag_safety_buffer_s > 0` while preserving `False` at `0.0` for Exp 10 reproducibility) eliminated `3/4` unbuffered entrapment regressions (`Camp Oracle +30m/+45m/+60m`: `+0.01`, `+4.00`, `+3.90 -> +0.00`).
2. **Positive-lag `t_block_est_s` inflation (`208/217` premature ticks):** Under positive arrival-time lag, lagged `t_block_est_s = t_true + lag` kept already-blocked corridors viable in Stage A (`c*_true_viable = False`). Exact Shapley attribution confirmed **`49.99%` `open_duration_s` + `49.99%` `false_viability` = `99.98%`** vs. only **`0.02%` `survival_prob_civ`**. This proves that a **timing safety buffer** (`lag_safety_buffer_s`), rather than a `survival_margin_discount`, is the physically correct Stage A defense.
3. **Negative-lag premature burnout reopening (`9/217` premature ticks, worst civilian impact `+18.20` veh entrapment / `+71.05` veh peak queue):** During Gangneung 2023's `4.5 h` polar VIIRS overpass gap (`08:30 -> 13:04 KST`), an early `-30 min` shift pushed the `3,600 s` ignition burnout threshold earlier (`t = 2,100 s`), prematurely reopening `4` corridors that were still blocked in truth. Adding a **post-blocking burnout cooldown** (`t_eval - corridor_last_blocked_t[cid] <= lag_safety_buffer_s`) to Stage A completely eliminated this failure mode (`+18.20 -> -7.32` veh at `-30m`, `+0.00` at `-15m` under `buf_30m`).
4. **Honest Irreducible Residual (Unseen Polar-VIIRS Overpasses):** On `Palisades VIIRS` (`36` ticks) and `Gangneung VIIRS` (`36` ticks) in the zero-demand late tail (`remaining_demand_veh = 0`), a delayed polar satellite overpass has not yet arrived in the feed (`p_passable_civ = 1.0`, `t_block_est_s = None`). Because no Layer 3 timing buffer can anticipate an unseen polar overpass with `t_block_est_s = None`, these `72` `prem_ch` ticks remain under `buf_60m_conf` — though every single one has `prem_any = 0` (an unblocked alternate corridor existed), `prem_pk = 0`, and `S4 - S3` entrapment `= +0.00`. Closing this residual requires geostationary cadence (`M03 [L1*+L2*]`) or numerical fire-spread forecasts (`WRF-SFIRE`) upstream, not further Layer 3 tightening.

### 2.4 Redundant-Network Preservation Check (Gangneung 2023 at `lag = 0`)

| Buffer Config | Gangneung Oracle (`lag=0`) Gate Ticks (Peak) | Oracle Releases | Oracle `S4 - S3` Entrapment | Oracle Greedy Rescue (`S3 -> S4`) | Gangneung VIIRS (`lag=0`) Gate Ticks (Peak) | VIIRS Releases | VIIRS `S4 - S3` Entrapment |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `unbuffered_0m` | `83 / 96` (`12`) | `0` | `+0.00` | `83 -> 239 (+156)` | `81 / 96` (`12`) | `2` | `+0.00` |
| `demand_fix_0m` | `83 / 96` (`12`) | `0` | `+0.00` | `83 -> 239 (+156)` | `77 / 96` (`12`) | `2` | `+0.00` |
| `buf_15m` (`900 s`) | `83 / 96` (`12`) | `0` | `+0.00` | `83 -> 239 (+156)` | `72 / 96` (`9`) | `3` | `+0.00` |
| **`buf_30m` (`1800 s`)** | **`83 / 96` (`12`)** | **`0`** | **`+0.00`** | **`83 -> 239 (+156)`** | **`66 / 96` (`6`)** | **`2`** | **`+0.00`** |
| `buf_60m_conf` (`3600 s`) | `83 / 96` (`12`) | `0` | `+0.00` | `83 -> 239 (+156)` | `59 / 96` (`0`) | `1` | `+0.00` |

**Trade-off Verdict:** **`lag_safety_buffer_s = 1800.0 s` (`30 min`)** is the clear Pareto knee: it achieves `0/72` entrapment regressions across the full `[-30m, +60m]` sweep, `0/56` `prem_any` within `|lag| <= 30 min`, `100%` preservation of Gangneung Oracle's emergency corridor reservation (`83/96`, `12/12` peak), and retains `50%` of Gangneung VIIRS peak-surge ticks (`6/12`, `66/96` total), whereas `buf_60m_conf` eliminates all `12/12` Gangneung VIIRS peak ticks at `lag = 0`.

### 2.5 Pre-Merge Universal Mathematical Generalization Audit & Hardening

Before merging onto `exp6-pass4-and-certbind`, Stage A and Stage B in `src/dynamic_router.py` were audited for universal graph-topological generality beyond the 4 tested historical fires, closing three potential overfitting gaps while preserving `RouterConfig()` default (`0.0`) bit-for-bit compatibility:
1. **Subdivision-Invariant Bellman Safe-Escape Potentials (`U*(v)` & `B*(v)`):** Stage B's topological cut test previously evaluated raw `civ_blk`, leaving corridors and unenumerated local bridges that failed the Stage A timing buffer (`t_blk - lag_safety_buffer_s <= t_eval + hold_horizon_s`) or burnout cooldown open in the reverse-BFS connectivity check. Stage B now computes two exact, OSM-subdivision-invariant Bellman potentials via reverse Dijkstra from `shelters` (minimum free-flow seconds on buffered-unsafe edges `U*(v)` and Pollack widest bottleneck safe-until deadline `B*(v)` via `_reverse_widest_safe_horizon`), vetoing any candidate corridor `c*` that strictly increases `U*(w)` or strictly decreases `B*(w)` for any active origin or connected mid-transit CTM node while remaining `0`-cost / `+inf`-deadline invariant when switching between redundant buffered-safe corridors.
2. **Post-Mobilization Mid-Transit CTM Vehicle Cut Protection (`in_network_occupied_nodes` & `occupied_nodes_by_corridor`):** Once origin departure waves finish (`t > 3600 s`, `active_origins == []`), `_verify_all_origins_connected(graph, [], ...)` previously evaluated `all([]) == True` vacuously while vehicles remained in transit inside CTM cells. `run_strategy_simulation` now passes occupied open non-sink CTM cell endpoints into Stage B (exempting divided-motorway cells already inside a viable candidate corridor `c*` from `c*` itself while protecting cross-corridor diversions), preventing mid-transit topological stranding.
3. **Graph-Edge Burnout Cooldown, Responder Burnout Cooldown, & Replan Hold Horizon (`gate_hold_horizon_s`):** `DynamicEvacuationRouter` now tracks causal burnout cooldowns across all graph edges (`_edge_last_blocked_t` and `_edge_last_emg_blocked_t`, preventing premature burnout reopening on unenumerated bridges, `c*` candidates, contraflow lanes, and thermal emergency shortcuts) and supports opt-in sample-and-hold commitment across replanning intervals via `RouterConfig.gate_hold_horizon_s` (verified in `test_universal_stage_ab_mathematical_invariants`).

---

## 3. Part B — Exact HiGHS Time-Dependent MILP Assisted-Rescue Coupling

### 3.1 Algorithmic Design & FIFO Soundness Proof

Coupling Layer 3's dynamic CTM travel times (`d_td_van: TimeDependentTravelTimes`) into `src/fleet_milp.py` required solving three subtle algorithmic issues that do not appear in static travel-time graphs:

1. **FIFO Arrival-Time Monotone Lower Bounds (Fixing Duration Non-Monotonicity):** Under dynamic CTM traffic, road travel *duration* can decrease after rush-hour congestion clears, which would invalidate a static duration lower bound `max_{tt <= t} d(tt)`. However, under strictly FIFO travel times (`t_1 <= t_2 => arr(t_1) <= arr(t_2)`) and permanent fire blocking, **arrival time** is provably non-decreasing in departure time. Thus, for every observed dynamic TD-Dijkstra arrival `(t_c, arr_obs)`,
   $$\mathrm{lb\_arr}(u, v, t) = \max\!\Big(t + d_{\min}(u, v),\; \max_{t_c \le t} \mathrm{arr\_obs}(u, v, t_c)\Big)$$
   is a **100% sound lower bound** for all `t >= t_c`. Exact continuous-time Boland-DDD verification against exhaustive brute force (`solve_td_brute_force_multi_trip`) on `15` random rising-and-clearing FIFO congestion graphs achieved **`15/15` (`0` disagreements)** on `(pickups, unique_origins, residents_transported)` with `0` entrapments.
2. **Heterogeneous Sub-Capacity Demand & Sparse Local Hub Dispatch (`<= 8.86 s` on 1 Core):** On Palisades (`594/634` origins have `< 8` residents, median `2`) and Eaton (`1,125/1,177` origins have `< 8` residents, median `2`), maximizing trip count blindly in Stage 1 risks trading `8`-resident hubs for `2`-resident curbside origins. For large fixed-grid graphs with sub-capacity origins (`round_up=True`), Stage 1 uses continuous concave piecewise-linear variables `y_{v,k} in [0, 1]` (`0` extra integer variables, pure-integer objective preserving HiGHS dual-bound cutoff) to maximize exact integer `residents_transported` `R*` directly, followed by Stage 2 maximizing `(unique_origins, pickups, -arrival)`. Keeping up to `8` shelter hubs and `80` high-throughput origins with sparse local hub-to-village arcs (`local_vs + top-8 external` for `|V| > 55`), early-wave exact landing timestamps (`t_land0 < 3600 s`), and single-target `stop_first=True` replay keeps HiGHS compact (`~4k–6k` arcs) and fast (`4.05 s` median, `8.86 s` max on 1 core).
3. **Uncongested Contraflow Slowdown Fix (`src/dynamic_router.py:2381`) & Incumbent Monotonicity:** While diagnosing `(S3) -> (S4)` incumbent recertification, we discovered that `S4`'s `knot_contraflow_edges` branch set `mv = max(1.0, POLICE_EMERGENCY_LANE_FACTOR / spd_v) = 1.2` even when an edge was uncongested (`m_c = 1.0`), making `S4` emergency vehicles `20%` slower than `S3` on uncongested contraflow links. Bounding `mv = min(m_c, ...)` restored `d_td_van_s4 <= d_td_van_s3` on all non-gated scenarios (zero change to civilian CTM) and yielded **`12/12` successful `(S3) -> (S4)` incumbent recertifications**.

### 3.2 6-Fire × 2-Adapter 1-Core Benchmark: Greedy vs. Exact HiGHS TD MILP (`F = 4, C_van = 8, tau_load = 600 s`)

All runs executed sequentially on a single CPU core (`OMP/OPENBLAS/MKL/VECLIB/NUMEXPR_NUM_THREADS=1`) from `scripts/run_exp11_milp_rescue.py` (`results_exp11/milp_rescue_6fire_summary.json`). Numbers are model outputs on reconstructed fire timing in simulated scenarios:

| Fire (Nodes / Edges / Origins) | Adapter | Greedy `S3` Res (Trips, Orig) | Greedy `S4` Res (Trips, Orig) | Greedy `S4 - S3` | MILP `S3` Res (Trips, Orig) | MILP `S4` Res (Trips, Orig) | MILP `S4 - S3` | MILP vs. Greedy (`S3`, `S4`) | MILP 1-Core Wall (`S3` / `S4`) | Recert / Guard | Gates `G1/G2/G3` |
| :--- | :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **Camp Fire 2018** (`14.4k / 32.7k / 147`) | `historical_oracle` | `401` (`52`, `22`) | `439` (`56`, `27`) | `+38` | **`565`** (`82`, `31`) | **`628`** (`83`, `41`) | **`+63`** | `+164`, `+189` | `3.49 s` / `2.21 s` | `T / F` | `PASS` |
| **Camp Fire 2018** | `pass4_g4_spotting_m03` | `228` (`29`, `15`) | `235` (`30`, `15`) | `+7` | **`455`** (`69`, `26`) | **`537`** (`72`, `32`) | **`+82`** | `+227`, `+302` | `4.97 s` / `8.19 s` | `T / F` | `PASS` |
| **Palisades 2025** (`15.1k / 34.4k / 634`) | `historical_oracle` | `576` (`95`, `68`) | `587` (`98`, `71`) | `+11` | **`848`** (`133`, `84`) | **`855`** (`135`, `85`) | **`+7`** | `+272`, `+268` | `3.58 s` / `3.69 s` | `T / F` | `PASS` |
| **Palisades 2025** | `pass4_g4_spotting_viirs` | `703` (`110`, `65`) | `691` (`105`, `61`) | **`-12`** | **`839`** (`135`, `86`) | **`853`** (`133`, `84`) | **`+14`** | `+136`, `+162` | `6.14 s` / `4.57 s` | `T / F` | `PASS` |
| **Eaton 2025** (`15.4k / 35.4k / 1,177`) | `historical_oracle` | `710` (`115`, `96`) | `716` (`117`, `97`) | `+6` | **`846`** (`124`, `103`) | **`861`** (`127`, `106`) | **`+15`** | `+136`, `+145` | `3.60 s` / `4.05 s` | `T / T` | `PASS` |
| **Eaton 2025** | `pass4_g4_spotting_m03` | `386` (`81`, `69`) | `393` (`81`, `71`) | `+7` | **`418`** (`61`, `50`) | **`517`** (`74`, `61`) | **`+99`** | `+32`, `+124` | `8.86 s` / `8.76 s` | `T / F` | `PASS` |
| **Uiseong-Andong 2025** (`23.2k / 43.8k / 84`) | `historical_oracle` | `311` (`40`, `33`) | `370` (`47`, `36`) | `+59` | **`384`** (`59`, `28`) | **`396`** (`60`, `30`) | **`+12`** | `+73`, `+26` | `2.58 s` / `2.82 s` | `T / F` | `PASS` |
| **Uiseong-Andong 2025** | `pass4_g4_spotting_m03` | `232` (`29`, `24`) | `229` (`29`, `24`) | **`-3`** | **`262`** (`37`, `22`) | **`285`** (`41`, `23`) | **`+23`** | `+30`, `+56` | `6.65 s` / `5.81 s` | `T / F` | `PASS` |
| **Uljin-Samcheok 2022** (`2.5k / 3.7k / 64`) | `historical_oracle` | `424` (`59`, `21`) | `424` (`59`, `21`) | `+0` | **`813`** (`117`, `52`) | **`813`** (`117`, `57`) | **`+0`** | `+389`, `+389` | `6.02 s` / `3.17 s` | `T / F` | `PASS` |
| **Uljin-Samcheok 2022** | `pass4_g4_spotting_viirs` | `344` (`47`, `17`) | `344` (`47`, `17`) | `+0` | **`655`** (`85`, `41`) | **`687`** (`93`, `49`) | **`+32`** | `+311`, `+343` | `7.08 s` / `6.78 s` | `T / F` | `PASS` |
| **Gangneung 2023** (`1.6k / 3.0k / 71`) | `historical_oracle` | `83` (`11`, `11`) | `330` (`58`, `57`) | `+247` | **`330`** (`58`, `57`) | **`330`** (`58`, `57`) | **`+0`** | `+247`, `+0` | `0.52 s` / `0.57 s` | `T / F` | `PASS` |
| **Gangneung 2023** | `pass4_g4_spotting_viirs` | `89` (`13`, `13`) | `87` (`13`, `13`) | **`-2`** | **`91`** (`13`, `13`) | **`91`** (`13`, `13`) | **`+0`** | `+2`, `+4` | `0.25 s` / `0.27 s` | `T / F` | `PASS` |
| **POOLED TOTAL (`12` Pairs)** | — | **`4,487`** | **`4,845`** | `3 dips` | **`6,506`** | **`6,853`** | **`0 dips`** | **`+2,019 (+45.0%)`**, **`+2,008 (+41.4%)`** | **`4.05 s` med / `8.86 s` max** | **`12/12 recert`** | **`12/12 ALL PASS`** |

*Note on Greedy pre-fix vs. post-fix comparison:* In Exp 10 Phase 2 (before fixing the uncongested contraflow `1.2x` slowdown at `src/dynamic_router.py:2381`), Greedy suffered `-13` to `-35` dips across Palisades Oracle (`-14`), Eaton Oracle (`-13`), Uiseong M03 (`-24`), and Eaton M03 (`-35`). Fixing the contraflow bug eliminated several artificial slowdowns for Greedy as well, yet Greedy still suffered `3/12` non-monotone dips (`Palisades VIIRS -12`, `Uiseong M03 -3`, `Gangneung VIIRS -2`) because greedy urgency scoring is fundamentally non-monotone when marginal thermal corridors open. Exact HiGHS TD MILP eliminated **`100%` of dips (`0/12`)** AND rescued **`+2,008` to `+2,019` more simulated residents** than the already-improved Greedy dispatcher! Notably, HiGHS natively beat `(S3)` on `11/12` pairs without triggering the monotonicity safety guard (`grd=False`), and on `Eaton Oracle` (`grd=True`) recertification + tail completion lifted `S4` cleanly from `846 -> 861 (+15)`.

---

## 4. Honest Trade-Offs & Recommended Deployment Settings

1. **Recommended Layer 3 Defaults for Real-World / WRF-SFIRE Deployment:**
   - **Emergency-Corridor Gate:** Enable `lag_safety_buffer_s = 1800.0` (`30 min`, automatically enabling `strict_in_network_demand = True`) for geostationary (`GOES`/`GK-2A` `M03`) and numerical fire-spread (`WRF-SFIRE`) feeds whose arrival-time uncertainty stays within `±30 min`. Under polar-only satellite feeds (`VIIRS` with `4–6 h` overpass gaps), escalate to **`lag_safety_buffer_s = 3600.0`** (`60 min`) and mandatory **human review**, accepting the honest trade-off of fewer peak-surge reservations during sparse-telemetry gaps. Keep `RouterConfig.lag_safety_buffer_s = 0.0` as the code default so Exp 10 baselines remain bit-for-bit reproducible.
   - **Assisted-Rescue Dispatch:** Use `solve_milp_deadline_rescue` (`src/dynamic_router.py` -> `src/fleet_milp.py::solve_td_exact_fleet_milp`) in place of `solve_deadline_aware_rescue` for all `(S3)`/`(S4)` rescue planning, passing `(S3)`'s certified trips as `baseline_incumbent` into `(S4)`.
2. **Honest Remaining Limitations:**
   - **Polar-VIIRS unseen-overpass residual:** No purely Layer 3 timing buffer can anticipate a road blockage whose polar satellite overpass has not yet occurred (`t_block_est_s = None`); upstream continuous sensing (`M03`) or `WRF-SFIRE` coupling remains essential.
   - **Fixed-grid heuristic scaling on massive graphs (`634–1,177` origins):** While exact continuous-time Boland-DDD (`force_exact_continuous=True`) matches brute force `15/15` on small graphs, county-scale graphs cap the MILP candidate pool to `80` origins / `8` hubs (`<= 8.86 s` on 1 core) plus continuous-time tail completion, trading formal global optimality over all `1,177` origins for real-time 1-core tractability.
   - **Throughput vs. threatened-first equity trade-off:** Maximizing total certified residents (`R*`) rescues `+41%` to `+45%` more simulated residents than Greedy, and visits more unique origins on `8/12` pairs, but on `Uiseong` (`30` vs `36` origins) and `Eaton M03` (`61` vs `71` origins) concentrates trips on full-van (`8`-resident) hubs before sparse `2`-resident outliers; integrating a configurable vulnerability/equity tier weight inside `solve_td_exact_fleet_milp` is a clean future extension.
   - **Data scope:** Uljin 2022 and Gangneung 2023 remain `is_real_data = False` (published MOIS summaries pending KOSIS CSV), and CTM traffic remains simulated without measured evacuation CCTV/GPS counts.

---

## 5. Verification & Frozen-Asset Integrity

- **AST Layer 3 Decoupling:** Verified via `tests/test_exp11_milp_and_lag_buffer.py::test_layer3_ast_decoupling_and_exp11_frozen_assets` — `src/dynamic_router.py` maintains **zero** Layer 1/2 wildfire physics imports (`pass4`, `pass4_v3`, `pass4_memory`, `spotting_kernel`, `korean_fuel_physics`, `sat_layers`).
- **Frozen Assets Untouched:** `git diff --name-only 2ae1507` confirms zero modifications to `src/pass4.py`, `src/pass4_memory.py`, `src/pass4_v3.py`, `src/ctm_traffic.py`, `src/hazard_interface.py`, `data_cache/`, `results/`, `results_exp10/`, commit `e2fcc20`, or branch `main`.
- **Unit & Regression Suite:** Full `pytest` across `test_exp11_milp_and_lag_buffer.py`, `test_exp10_phase2.py`, `test_exp10_decoupled_router.py`, `test_fleet_milp.py`, and all 11 core regression test files — **`103/103` passed (`100.0%`, `0` failed, `0` skipped, `126.18 s`)**.
