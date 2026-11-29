# Exact Multi-Trip MILP Fleet Dispatch & 3-Speed Robust Corridor Envelope Report

**Experimental Workspace:** `/Users/jp/Desktop/wfg-exp-coupled-defense`  
**Corridor & Core Solver Stack:** `G3r_1000m` (Reachability-Aware 1,000 m Cut-Segments) + `P3 (k=2)` (k-Token Parametric Backward Interval Search) + Exact Multi-Trip HiGHS MILP Dispatcher  
**Real-Event Testbeds:** 12 operational snapshots — 8 Uiseong-Andong 2025 (`fire_discs` `00:00–16:00 KST`, `choi_raster` `18:00–21:00 KST`; 23,519 nodes / 58,956 edges) and 4 Camp Fire 2018 (`07:30–09:00 PST`; 14,194 nodes / 35,342 edges)

---

## Executive Summary

Two targeted upgrades were implemented, formally verified, and benchmarked on top of the `G3r_1000m + P3 (k=2)` stack:

1. **Upgrade 1 — Exact Multi-Trip MILP Fleet Dispatcher ([fleet_milp.py](file:///Users/jp/Desktop/wfg-exp-coupled-defense/src/fleet_milp.py), integrated into [fleet.py](file:///Users/jp/Desktop/wfg-exp-coupled-defense/src/fleet.py) & [baselines.py](file:///Users/jp/Desktop/wfg-exp-coupled-defense/src/baselines.py)):**
   - **Exactness & Strict Monotonicity Verified:** Matches an exhaustive brute-force multi-trip scheduling oracle on **40 / 40 small instances (`F in {1, 2}`, up to 6 villages, unbounded and constrained shelters) with 0 disagreements**, and achieves **0 monotonicity violations across 200 synthetic dynamic graphs** and **0 / 108 monotonicity violations across all 12 real-event snapshots** (vs. **2 violations** under legacy EDF).
   - **Legacy EDF Artifacts Completely Eliminated:** Both the Uiseong `00:00`/`01:00 KST` zero-hold `+1` artifact and the Uiseong `15:00`/`18:00 KST` `H3` `-1` pickup drop below baseline are eliminated (`0` occurrences).
   - **Headline Scientific Discovery (Dispatch Quality Dominates at Fleet Saturation):** Across all 12 real snapshots (`F=2, C_van=8, tau_load=600s`, crew reachability filter ON), **Exact MILP baseline dispatch alone (0 defense crews committed)** achieves **237 certified round-trip pickups** and **1,683 residents transported** — outperforming **Legacy EDF baseline (`198` pickups, `1,441` residents) by +39 pickups (+242 residents)** and even outperforming **Legacy EDF + `SYNERGY` with 11 defense crews (`211` pickups, `1,525` residents) by +26 pickups (+158 residents)**. Under exact dispatch, `F=2` vans are genuinely fleet-saturated on open villages at nominal `1.0x` fire spread across 10 of 12 snapshots; most of EDF's apparent `+13` nominal gain was an artifact of corridor holds perturbing EDF's suboptimal van ordering. With Exact MILP, coupled corridor defense commits **3 crews instead of 11** at `1.0x` (`0.0%` lexicographic wasted-hold rate; `EXACT_ILP` reaches **238 pickups, 156 villages served, 6 villages unlocked, 1,696 residents**), saving crews for accelerated spread regimes and trapped-village unlocks.
   - **Constrained-Shelter Performance:** Replacing the binary partial-load formulation on large graphs with a zero-binary pure-flow shelter trip cap (`ceil(cap_s / C_van)`, proven to drop 0 trips when `dem_v >= C_van`) yields **+2 to +5 certified pickups** over EDF baseline on 3 of 4 constrained-shelter anchors (`Uiseong 18:00`: `16 -> 18`, `Uiseong 21:00`: `16 -> 21`, `Camp 08:30`: `10 -> 12`, `Camp 09:00`: `11 -> 11`).

2. **Upgrade 2 — Active Pre-Staging + 3-Speed Robust Corridor Envelope ([robust_envelope.py](file:///Users/jp/Desktop/wfg-exp-coupled-defense/src/robust_envelope.py), benchmarked in [run_part5_robust_envelope.py](file:///Users/jp/Desktop/wfg-exp-coupled-defense/scripts/run_part5_robust_envelope.py)):**
   - **3-Speed Stress Test Across All 10 Human-Review Snapshots (`1.0x`, `1.5x`, `2.0x`):** Scaling all positive blocking timestamps $b > 0$ to $\max(1, \lfloor b / \alpha \rfloor)$ while keeping already-burned $b = 0$ unchanged reveals that **8 / 10 human-review snapshots retain at least one `ROBUST_3OF3` corridor** (15 `ROBUST_3OF3`, 8 `ROBUST_2OF3`, and 15 `FRAGILE_1OF3` candidates across human-review hours; **9 / 10** retain `ROBUST_2OF3` or better; mean 3-speed wall time **53.2 s**, max **123.5 s**).
   - **Fast-Spread Acceleration Hedges Uncovered:** When fire accelerates to `1.5x` or `2.0x`, baseline fleet pickups drop sharply (`Uiseong 18:00`: `23 -> 17 -> 14`; `Camp 08:00`: `23 -> 16 -> 14`; `Camp 09:00`: `22 -> 16 -> 13`), breaking fleet saturation and turning corridor defense back into direct certified pickup gains:
     - **Uiseong `18:00 KST`:** **`경동로 (G3r_1000m:135)`** delivers **+2 certified pickups (+10 residents)** at `1.5x` (`9.33 min` hold) and **+1 certified pickup (+15 residents)** at `2.0x` (`30.20 min` hold) — classified `ROBUST_2OF3` on **both** strict `F=2` fleet pickups and the operational envelope ($\Delta_{t,\text{robust}} = 30.20\text{ min}$).
     - **Camp Fire `08:00` & `09:00 PST`:** Paired **`Coutolenc Road`** corridors (`750+751` at `08:00`, `589+590` at `09:00`) are **`ROBUST_3OF3`** across all 4 Camp Fire snapshots and deliver **+1 certified pickup (+8 residents)** at `2.0x` for just **1.35 + 2.02 min** (`08:00`) and **0.80 + 1.42 min** (`09:00`).
   - **Green Auto-Prep vs. Red Commander Sign-Off:** Every snapshot emits a clean operational JSON packet separating zero-risk safe-zone hub van pre-staging (`2.0x`-unburned hubs, cutting **10.0–22.6 min** of outbound drive time on `Uiseong 18:00/21:00` and all 4 Camp Fire snapshots) and village-head SMS verification queues from commander-only corridor hold candidates backed by **10 new standalone-verified `robust__*.json` certificates** (**20 / 20** total certificates `[VALID]` under zero-solver-import [verify_coupled_certificate.py](file:///Users/jp/Desktop/wfg-exp-coupled-defense/verify_coupled_certificate.py)).

---

## 1. Upgrade 1: Exact Multi-Trip MILP Fleet Dispatcher vs. Legacy EDF

### 1.1 Formulation & Verification Guarantees

In [fleet_milp.py](file:///Users/jp/Desktop/wfg-exp-coupled-defense/src/fleet_milp.py), the dispatcher models multi-trip van routing directly on the dynamically defended graph $g_{\text{def}} = g.\text{apply\_defense}(\text{holds})$ as a space-time hub network flow MILP solved by HiGHS (`scipy.optimize.milp`):

- **4-Level Lexicographic Objective:** (1) maximize certified round-trip pickups $P^*$, (2) maximize unique villages served $U^*$, (3) maximize residents transported $R^*$, (4) minimize total shelter arrival time. Stage 1 uses a pure integer `-1.0` objective so HiGHS applies exact dual-bound integer rounding (`status=0` in `0.08–0.64 s`), and Stage 2 maximizes unique villages and residents via concave piecewise-linear continuous marginal trip variables $y_{v,k} \in [0, 1]$ (requiring zero extra binary variables for unbounded shelters).
- **Two Exact Regimes:**
  - *Exact Continuous-Time Boland-DDD* (`round_up=False`): Used automatically for small instances (`F <= 2`, $\le 6$ active villages, $H \le 3600\text{ s}$) or when `force_exact_continuous=True`; refines hub timestamps with exact $t_{\text{cut}}$ and dynamic detour cuts until exact 1-second continuous-time optimality is proven.
  - *Fixed-Grid Ceil-Rounded MILP + Monotone Dynamic Lazy-Cut Loop* (`round_up=True`, `grid_step_s=600` s, `900` s when `shelter_constrained=True` and $>25$ threatened villages): Replays every selected van sequence edge-by-edge on $g_{\text{def}}$ (`_dynamic_forward_with_parents` + `_dynamic_inbound_route`), bulk-harvesting exact monotone dynamic travel-time lower bounds for all active villages from every forward Dijkstra pass until 100% of returned trips are dynamically certified. Includes an exact baseline-signature shortcut (`0.0 s` when baseline has 0 cuts and identical input tables) and a verified monotonicity guard.
- **Wasted-Hold Accounting:** Reports both **lexicographic wasted holds** (corridor contributes zero improvement to `(pickups, villages_served, residents)`) and **strict pickup-only wasted holds** (corridor contributes $\le 0$ additional pickups) side by side.

#### Table 1A — Formal Verification Suite Results (`pytest -v tests` — 15 / 15 Passing)

| Verification Check | Scope & Parameters | Target | Observed Result | Source |
| :--- | :--- | :---: | :---: | :--- |
| **Brute-Force Exact Optimality** | 40 synthetic dynamic graphs (`F in {1,2}`, $\le 6$ villages, unbounded & constrained shelters) | 0 disagreements | **0 / 40 disagreements** | [test_fleet_milp.py](file:///Users/jp/Desktop/wfg-exp-coupled-defense/tests/test_fleet_milp.py) |
| **Synthetic Monotonicity** | 200 random dynamic graphs (`F in {1,2}`, adding valid holds) | 0 violations | **0 / 200 violations** | [test_fleet_milp.py](file:///Users/jp/Desktop/wfg-exp-coupled-defense/tests/test_fleet_milp.py) |
| **Real-Event Monotonicity (MILP vs EDF)** | 12 real snapshots × 9 hold evaluations (108 checks each, Filter ON) | 0 violations | **MILP: 0 / 108** vs. **EDF: 2 / 108** | [part5_exact_fleet_vs_edf.json](file:///Users/jp/Desktop/wfg-exp-coupled-defense/results/part5_exact_fleet_vs_edf.json) |
| **Dynamic Detour Lazy-Cut & Certificate** | Dynamic detour trap graph + standalone CLI verifier | 100% `[VALID]` | **PASS (`[VALID]`)** | [test_fleet_milp.py](file:///Users/jp/Desktop/wfg-exp-coupled-defense/tests/test_fleet_milp.py) |
| **Standalone Certificate CLI Audit** | 10 Part 4 + 10 Part 5B certificates (`results/certificates/*.json`) | 100% `[VALID]` | **20 / 20 `[VALID]`** | [verify_coupled_certificate.py](file:///Users/jp/Desktop/wfg-exp-coupled-defense/verify_coupled_certificate.py) |

---

### 1.2 Old EDF vs. New Exact MILP Side-by-Side Comparison (`G3r_1000m`, 12 Real Snapshots)

Source: [part5_exact_fleet_vs_edf.json](file:///Users/jp/Desktop/wfg-exp-coupled-defense/results/part5_exact_fleet_vs_edf.json) (`F=2, C_van=8, tau_load=600s, K=2`, single-core timing).

#### Table 1B — Aggregate Across All 12 Real-Event Snapshots (Crew Reachability Filter ON)

| Dispatcher | Method | Certified Pickups (vs Base) | Villages Served (Unlocked) | Residents | Leave-By Gained (min) | Crew-Min Saved vs 60m | Crews Committed | Wasted Holds Lex (Rate) | Wasted Holds Strict Pickup (Rate) | Mean Wall Time (s) | Monotonicity Violations |
| :--- | :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **Old EDF** | `BASELINE` | 198 (+0) | 143 (0) | 1,441 | 0.0 | 0.0 | 0 | 0 (0.0%) | 0 (0.0%) | 0.22 | — |
| | `COUPLED_GREEDY` | 207 (+9) | 152 (16) | 1,520 | +151.5 | 377.5 | 9 | 0 (0.0%) | 3 (33.3%) | 2.83 | 0 |
| | `COUPLED_SYNERGY` | 211 (+13) | 149 (15) | 1,525 | +254.5 | 407.8 | 11 | 0 (0.0%) | 1 (9.1%) | 2.46 | 0 |
| | `COUPLED_EXACT_ILP` | 212 (+14) | 149 (15) | 1,527 | +254.5 | 407.8 | 11 | 0 (0.0%) | 1 (9.1%) | 3.31 | 0 |
| | `H1` / `H2` | 198 / 198 (+0) | 143 / 143 (0) | 1,441 | 0.0 / 1.5 | 0.0 | 24 / 24 | 24 (100%) | 24 (100%) | 0.25 | 0 |
| | `H3_SILOED` | 197 (-1 net) | 131 (2) | 1,387 | +24.1 | 39.6 | 24 | 23 (95.8%) | 23 (95.8%) | 0.16 | **2** |
| **New MILP** | **`BASELINE`** | **237 (+0)** | **154 (0)** | **1,683** | 0.0 | 0.0 | **0** | 0 (0.0%) | 0 (0.0%) | 1.40 | — |
| | `COUPLED_GREEDY` | 238 (+1) | 154 (2) | 1,685 | +46.6 | 162.3 | 3 | **0 (0.0%)** | 2 (66.7%) | 6.97 | **0** |
| | `COUPLED_SYNERGY` | 238 (+1) | 154 (2) | 1,685 | +46.6 | 162.3 | 3 | **0 (0.0%)** | 2 (66.7%) | 8.01 | **0** |
| | **`COUPLED_EXACT_ILP`** | **238 (+1)** | **156 (6)** | **1,696** | **+46.6** | **162.3** | **3** | **0 (0.0%)** | 2 (66.7%) | 6.02 | **0** |
| | `H1` / `H2` | 237 / 237 (+0) | 154 / 154 (0) | 1,683 | 0.0 / 1.5 | 0.0 | 24 / 24 | 24 (100%) | 24 (100%) | 1.41 | **0** |
| | `H3_SILOED` | **237 (+0)** | **154 (1)** | **1,688** | +24.1 | 0.0 | 24 | 24 (100%) | 24 (100%) | 1.42 | **0** |

*Event breakdown (Filter ON):*
- **Uiseong-Andong (8 snapshots):** Old EDF `BASELINE` = `116` (`SYNERGY` = `122`, `EXACT_ILP` = `123`, `863` residents) vs. **New MILP `BASELINE` = `145` (+29 pickups, `991` residents)** and **`EXACT_ILP` = `146` (`92` villages served, `1,000` residents; mean `SYNERGY` `4.71 s`)**.
- **Camp Fire (4 snapshots):** Old EDF `BASELINE` = `82` (`SYNERGY` = `89`, `664` residents) vs. **New MILP `BASELINE` = `92` (+10 pickups, `692` residents)** and **`EXACT_ILP` = `92` (`64` villages served, `696` residents; mean `EXACT_ILP` `8.79 s`, `SYNERGY` `14.63 s`)**.

#### Table 1C — Per-Snapshot Side-by-Side Audit & Legacy Artifact Elimination (Filter ON + Filter OFF Checks)

| Snapshot | Regime | EDF Base -> Syn (`H3`) | MILP Base -> Syn -> ILP (`H3`) | Pickups Gained: MILP vs EDF Syn | MILP `SYNERGY` Corridors (Exact $\Delta_t^*$) | Wall (s): EDF vs MILP Syn | Artifact Audit |
| :--- | :---: | :---: | :---: | :---: | :--- | :---: | :--- |
| Uiseong `00:00 KST` | Routine | 12 -> 12 (12) | **14 -> 14 -> 14 (14)** | **+2** | None (0 crews) | 2.26 vs 2.42 | Filter OFF zero-hold artifact: **ELIMINATED** (14 -> 14, 0 crews) |
| Uiseong `01:00 KST` | Routine | 12 -> 12 (12) | **14 -> 14 -> 14 (14)** | **+2** | None (0 crews) | 2.28 vs 2.44 | Filter OFF zero-hold artifact: **ELIMINATED** (14 -> 14, 0 crews) |
| Uiseong `12:00 KST` | Human Review | 12 -> 13 (12) | **14 -> 15 -> 15 (14)** | **+2** | `G3r_1000m:7` (6.05m) + `45` (4.68m) | 2.01 vs 2.16 | Clean +1 pickup, 109.3 crew-min saved |
| Uiseong `14:00 KST` | Human Review | 13 -> 14 (13) | **15 -> 15 -> 15 (15)** | **+1** | None (fleet saturated) | 2.22 vs 2.43 | 0 wasted holds |
| Uiseong `15:00 KST` | Human Review | 19 -> 19 (**18, -1**) | **23 -> 23 -> 23 (23)** | **+4** | None (fleet saturated) | 2.69 vs 7.55 | EDF `H3` `-1` drop: **ELIMINATED** (`23 -> 23`) |
| Uiseong `16:00 KST` | Human Review | 13 -> 13 (13) | **14 -> 14 -> 14 (14)** | **+1** | None (fleet saturated) | 1.38 vs 3.12 | 0 wasted holds |
| Uiseong `18:00 KST` | Human Review | 18 -> 21 (**17, -1**) | **23 -> 23 -> 23 (23)** | **+2** | None at 1.0x (`경동로` wins at 1.5x/2.0x) | 3.76 vs 8.40 | EDF `H3` `-1` drop: **ELIMINATED** (`23 -> 23`) |
| Uiseong `21:00 KST` | Human Review | 17 -> 18 (18) | **28 -> 28 -> 28 (28)** | **+10** | None at 1.0x (+11 vs EDF base!) | 2.51 vs 9.10 | `EXACT_ILP` reaches 16 villages / 183 res |
| Camp `07:30 PST` | Human Review | 21 -> 22 (21) | **25 -> 25 -> 25 (25)** | **+3** | None (fleet saturated) | 2.92 vs 20.59 | +3 over EDF+defense at 0 crews |
| Camp `08:00 PST` | Human Review | 19 -> 22 (19) | **23 -> 23 -> 23 (23)** | **+1** | None at 1.0x (`Coutolenc` wins at 2.0x) | 2.56 vs 19.59 | `EXACT_ILP` reaches 176 residents |
| Camp `08:30 PST` | Human Review | 22 -> 23 (22) | **22 -> 22 -> 22 (22)** | **-1** | None (600s grid rounding — see Sec. 4) | 2.75 vs 13.19 | Honest 1-pickup grid tradeoff disclosed |
| Camp `09:00 PST` | Human Review | 20 -> 22 (20) | **22 -> 22 -> 22 (22)** | **0** | `Pentz Road (113)` (6.92m, +1 village) | 2.17 vs 5.14 | Lexicographic gain (+1 village, 0 lex wasted) |

#### Table 1D — Part 3 Joint Selection & Shelter-Capacity Anchor Comparison (`G3r_1000m`, `F=2, C_van=8, tau_load=600s`)

| Anchor Snapshot | Shelter Capacity | $K$ | EDF: Base / `G` / `S` / `ILP` (`S` wall) | MILP: Base / `G` / `S` / `ILP` (`S` wall) | MILP vs EDF Delta (`ILP`) |
| :--- | :---: | :---: | :---: | :---: | :---: |
| Uiseong `18:00 KST` | Unbounded | 1 / 2 / 3 | 18 / 18 / 18 / 18 (0.31s); `K=2,3`: 21 (3.75–6.29s) | **23 / 23 / 23 / 23** (0.68–8.37s) | **+2 to +5** |
| | **Constrained (24/sh)** | 2 | 16 / 16 / 16 / 16 (5.68s) | **18 / 18 / 18 / 18** (12.56s) | **+2** |
| Uiseong `21:00 KST` | Unbounded | 1 / 2 / 3 | 17 / 18 / 18 / 18–21 (0.35–5.77s) | **28 / 28 / 28 / 28** (1.78–9.36s) | **+7 to +10** |
| | **Constrained (24/sh)** | 2 | 16 / 17 / 17 / 18 (4.97s) | **21 / 21 / 21 / 21** (13.88s) | **+3** |
| Camp `08:30 PST` | Unbounded | 1 / 2 / 3 | 22 / 22 / 22–23 / 22–23 (0.28–4.99s) | **22 / 22 / 22 / 22** (2.30–13.98s) | 0 to -1 |
| | **Constrained (24/sh)** | 2 | 10 / 10 / 11 / 11 (5.04s) | **12 / 12 / 12 / 12** (48.94s) | **+1** |
| Camp `09:00 PST` | Unbounded | 1 / 2 / 3 | 20 / 22 / 22–23 / 22–23 (0.25–4.90s) | **22 / 22 / 22 / 22** (0.74–9.17s) | 0 to -1 |
| | **Constrained (24/sh)** | 2 | 11 / 11 / 12 / 12 (5.48s) | **11 / 11 / 11 / 11** (9.56s) | -1 |

---

## 2. Upgrade 2: Active Pre-Staging + 3-Speed Robust Corridor Envelope

### 2.1 Methodology & Dual-Lens Classification Transparency

For each snapshot, [robust_envelope.py](file:///Users/jp/Desktop/wfg-exp-coupled-defense/src/robust_envelope.py) builds 3 spread-speed scenarios ($\alpha \in \{1.0, 1.5, 2.0\}$) by scaling every positive edge/node blocking onset $b > 0$ to $\max(1, \lfloor b / \alpha \rfloor)$ while leaving already-burned areas ($b = 0$) untouched, runs the full `G3r_1000m + P3 (k=2) + Exact MILP SYNERGY` pipeline at each speed, and tracks identical physical corridor segments across all 3 speeds.

To preserve full integrity under `F=2` fleet saturation, every candidate corridor or 2-corridor pair reports **both** classifications explicitly:
- **Strict `F=2` Fleet Robustness (`fleet_robustness_class`):** requires crew reachability (15-min safety buffer) **and** strict lexicographic `(pickups, villages_served, residents)` gain under `F=2` Exact MILP.
- **Operational Corridor Envelope (`robustness_class`):** requires crew reachability (15-min safety buffer) **and** certified operational benefit via `fleet_pickup`, `trapped_unlock` (unlocking a baseline-infeasible village within 60 min), or `leave_by_extension` ($\ge 15.0\text{ min}$ total certified round-trip leave-by safety buffer gained across threatened villages, with exact $\Delta_t^*(\alpha)$ computed in closed form from `P3` hyperedges).

Across the 3 speeds: **`ROBUST_3OF3`** (passes 3/3 speeds), **`ROBUST_2OF3`** (passes 2/3 speeds — explicitly distinguishing `1.0x+1.5x` vs. `1.5x+2.0x` fast-spread acceleration hedges), **`FRAGILE_1OF3`** (passes 1/3 speeds), and **`INFEASIBLE_0OF3`** (passes 0/3). Worst-case hold duration is $\Delta_{t,\text{robust}}(C) = \max_{\alpha \in \text{passing}} \Delta_t^*(C, \alpha)$ and conservative latest safe crew pull-back time is $\min_{\alpha \in \text{passing}} (\text{earliest\_block}(C, \alpha) + \Delta_t^*(C, \alpha))$.

### 2.2 3-Speed Robust Envelope Across All 10 Human-Review Snapshots (+ 2 Routine Snapshots)

Source: [part5_robust_envelope.json](file:///Users/jp/Desktop/wfg-exp-coupled-defense/results/part5_robust_envelope.json).

#### Table 2A — 3-Speed Envelope Summary (10 Human-Review + 2 Routine Snapshots)

| Snapshot | Human Review | `1.0x` Base+Add | `1.5x` Base+Add | `2.0x` Base+Add | Envelope Counts (`3/3` / `2/3` / `1/3`) | Pre-Stage Lead `1.0x` / `2.0x` (Drive Saved at `2.0x`) | 3-Speed Wall (s) | Top Ranked Robust Corridor ($\Delta_{t,\text{robust}}$, Safe Pull-Back) |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :--- |
| Uiseong `12:00 KST` | **YES** | 14 + **1** | 11 + 0 | 9 + 0 | **2** / 0 / 3 | 11.0m / 43.4m (19.7m) | 16.6 | `G3r_1000m:7 + 45` [`FRAGILE_1OF3`, fleet 1.0x: 6.05+4.68m]; `81+추목로:90` [`ROBUST_3OF3` env, 15.0+0.02m, pb 115.9m] |
| Uiseong `14:00 KST` | **YES** | 15 + 0 | 13 + 0 | 11 + 0 | **1** / 0 / 0 | 8.0m / 8.4m (19.7m) | 18.5 | `G3r_1000m:38` [`ROBUST_3OF3`, trapped unlock at 2.0x: 3.37m; $\Delta_{t,\text{rob}}=15.0$m, pb 52.3m] |
| Uiseong `15:00 KST` | **YES** | 23 + 0 | 18 + 0 | 14 + 0 | 0 / **1** / 0 | 38.7m / 6.0m (4.7m) | 57.2 | `간평길 (242)` [`ROBUST_2OF3` (1.0x, 1.5x), $\Delta_{t,\text{rob}}=15.0$m, pb 233.1m] |
| Uiseong `16:00 KST` | **YES** | 14 + 0 | 9 + 0 | 7 + 0 | **0 / 0 / 0** | 6.9m / 5.0m (0.0m) | 17.8 | **None** (`INFEASIBLE_0OF3` — no robust corridor; execute Green Auto-Prep only) |
| **Uiseong `18:00 KST`** | **YES** | 23 + 0 | **17 + 2** | **14 + 1** | **1** / **1** / 3 | 46.8m / 78.3m (**19.7m**) | 50.9 | **`경동로 (135)` [`ROBUST_2OF3` FLEET+ENV (1.5x, 2.0x), $\Delta_{t,\text{rob}}=30.20$m, pb 264.1m]**; `추목로 (81+82)` [`ROBUST_3OF3` env] |
| **Uiseong `21:00 KST`** | **YES** | 28 + 0 | 20 + 0 | 16 + 0 | **2** / **1** / 0 | 22.8m / 18.4m (10.0m) | 60.8 | **`경동로 (97)` [`ROBUST_3OF3` env, `FRAGILE_1OF3` fleet (1.5x), $\Delta_{t,\text{rob}}=15.0$m, pb 158.9m]**; `추목로 (40+41)` [`ROBUST_3OF3` env] |
| Camp `07:30 PST` | **YES** | 25 + 0 | 17 + 0 | 14 + 0 | **3** / 0 / 3 | 0.1m / 0.3m (15.9m) | 115.0 | **`Coutolenc Rd (785+786)` [`ROBUST_3OF3`, 14.93+15.12m, pb 242.6m]**; `Clark Rd (752)+Clear Creek (771)` [`ROBUST_3OF3`] |
| **Camp `08:00 PST`** | **YES** | 23 + 0 | 16 + 0 | **14 + 1** | **2** / **3** / 2 | 6.5m / 5.7m (**22.6m**) | 123.5 | **`Coutolenc Rd (750+751)` [`ROBUST_3OF3` env + 2.0x FLEET +1 (1.35+2.02m), $\Delta_{t,\text{rob}}=14.93+15.12$m, pb 214.6m]** |
| Camp `08:30 PST` | **YES** | 22 + 0 | 23* + 0 | 21 + 0 | **2** / **2** / 1 | 7.1m / 0.1m (14.9m) | 101.2 | **`Coutolenc Rd (737+738)` [`ROBUST_3OF3`, 14.93+15.00m, pb 212.6m]**; `Neal Rd (348)` [`ROBUST_3OF3`] |
| Camp `09:00 PST` | **YES** | 22 + 0 | 16 + 0 | **13 + 1** | **2** / 0 / 3 | 6.6m / 0.1m (19.8m) | 45.6 | **`Coutolenc Rd (589+590)` [`ROBUST_3OF3` env + 2.0x FLEET +1 (0.80+1.42m), $\Delta_{t,\text{rob}}=14.93+15.00$m, pb 184.0m]** |
| *Uiseong `00:00 KST`* | *Routine* | 14 + 0 | 10 + 0 | 8 + 0 | 0 / 1 / 2 | 20.7m / 13.6m (19.7m) | 15.7 | `G3r_1000m:86` [`ROBUST_2OF3` (1.0x, 1.5x), 15.0m, pb 142.2m] |
| *Uiseong `01:00 KST`* | *Routine* | 14 + 0 | 10 + 0 | 8 + 0 | 0 / 1 / 2 | 20.7m / 13.6m (19.7m) | 15.6 | `G3r_1000m:86` [`ROBUST_2OF3` (1.0x, 1.5x), 15.0m, pb 142.2m] |

*\*Camp `08:30 PST` `1.5x` baseline rises from `22 -> 23` because the threatened-village perimeter expands from 86 to 98 neighborhoods at `1.5x`, adding 12 faster-turnaround perimeter neighborhoods into the target pool (see Section 4).*

---

### 2.3 Headline Corridor 3-Speed Survival Audit

#### Table 2B — Explicit 3-Speed Stress-Test Audit of Headline Corridors (`1.0x` / `1.5x` / `2.0x`)

| Headline Corridor (Snapshot) | Envelope Class (Fleet Class) | Speeds Passed | Crew Margin (`1.0x` / `1.5x` / `2.0x`) | Exact $\Delta_t^*$ (`1.0x` / `1.5x` / `2.0x`) | $\Delta_{t,\text{robust}}$ & Safe Pull-Back | Operational Verdict & Failure Mechanism |
| :--- | :---: | :---: | :---: | :---: | :---: | :--- |
| **`경동로 (135)`** (Uiseong `18:00`) | **`ROBUST_2OF3`** (**`ROBUST_2OF3`**) | `1.5x, 2.0x` | 461.7m / 305.8m / 227.8m | 0m / **9.33m (+2p)** / **30.20m (+1p)** | **30.20m** / 264.1m | Premier fast-spread acceleration hedge; cert [v10169](file:///Users/jp/Desktop/wfg-exp-coupled-defense/results/certificates/robust__uiseong_choi_raster_20250325T0900Z_1800KST__robust_2of3__2.0x_v10169.json) `[VALID]` |
| **`추목로 (81+82)`** (Uiseong `18:00`) | **`ROBUST_3OF3`** (`0/3` fleet) | `1.0x, 1.5x, 2.0x` | 329.3m / 216.7m / 160.4m | 14.47+15.0m / 14.45+15.0m / 14.45+15.0m | **14.47+15.0m** / 183.9m | Survives all 3 speeds: **+74.4 / +51.1 / +39.4 min** leave-by across 2 villages (saturated at `F=2`) |
| **`추목로 (40+41)`** (Uiseong `21:00`) | **`ROBUST_3OF3`** (`0/3` fleet) | `1.0x, 1.5x, 2.0x` | 158.9m / 103.5m / 75.8m | 14.47+15.0m / 14.45+15.0m / 14.45+15.0m | **14.47+15.0m** / 93.9m | Survives all 3 speeds with $>75\text{ min}$ crew margin |
| **`안동JCT8교 (33)`** (Uiseong `21:00`) | **`ROBUST_2OF3`** (`0/3` fleet) | `1.0x, 1.5x` | 127.0m / 79.4m / 55.6m | 15.35m / 15.27m / fails cap | **15.35m** / 107.6m | Survives 1.0x & 1.5x; at 2.0x leave-by gain drops below 15-min gate (11.4m) |
| **`안동JCT8교 (76)`** (Uiseong `18:00`) | `FRAGILE_1OF3` (`0/3` fleet) | `1.0x` | 304.1m / 198.0m / 145.0m | 15.33m / 15.25m (14.9m lb) / 11.73m | **15.33m** / 333.7m | Reaches all 3 speeds, but marginal leave-by gain narrows from 21.9m -> 14.9m -> 11.4m |
| **`일직점곡로 (9)+11`** (Uiseong `00:00/01:00`) | **`FRAGILE_1OF3`** (`0/3` fleet) | `1.0x` | 23.3m / **6.9m** / **-0.1m** | 10.97+10.63m (trapped) / fails / fails | 10.97+10.63m / 59.8m | **Breaks at 1.5x & 2.0x on crew safety buffer** (`6.9m < 15.0m`, `-0.1m` overtaken!) |
| **`Coutolenc Rd (750+751)`** (Camp `08:00`) | **`ROBUST_3OF3`** (`1/3` fleet `2.0x`) | `1.0x, 1.5x, 2.0x` | 391.9m / 250.1m / 179.2m | 14.93+15.12m / 14.57+15.0m / **1.35+2.02m (+1p)** | **14.93+15.12m** / 214.6m | **ROBUST_3OF3 on all 4 Camp snapshots** (`07:30–09:00`); certs [07:30](file:///Users/jp/Desktop/wfg-exp-coupled-defense/results/certificates/robust__camp_20181108_0730PST__robust_3of3__2.0x_v12450.json), [08:30](file:///Users/jp/Desktop/wfg-exp-coupled-defense/results/certificates/robust__camp_20181108_0830PST__robust_3of3__2.0x_v12450.json) `[VALID]` |
| **`Skyway (264)`** (Camp `08:00`) | **`ROBUST_2OF3`** (`0/3` fleet) | `1.5x, 2.0x` | 118.8m / 72.2m / 48.8m | 21.28m (13.6m lb) / **14.37m (19.8m)** / **10.90m (25.4m)** | **14.37m** / 80.9m | Strengthens under acceleration: extends 1 -> 2 -> 3 neighborhoods; `Skyway (249)` also `ROBUST_2OF3` at `08:30` |
| **`New Skyway (108)+Pentz (113)`** (Camp `09:00`) | **`FRAGILE_1OF3`** (`1/3` fleet `1.0x`) | `1.0x` | 40.2m / **13.9m** / **-10.2m** | 6.90+6.80m / fails / fails | 6.90+6.80m / 86.8m | **Breaks at 1.5x (`13.9m < 15.0m`) and overtaken at 2.0x (`-10.2m`)** |
| **`Clark Rd (717)+Clear Creek (736)`** (Camp `08:00`) | **`ROBUST_2OF3`** (`0/3` fleet) | `1.0x, 1.5x` | 397.1m / 263.8m / 197.1m | 15.0+0.02m / 15.0+1.65m / 0m | **15.0+1.65m** / 281.7m | `ROBUST_3OF3` at `07:30` (`752+771`), `ROBUST_2OF3` at `08:00` & `08:30` (`151+229`, 46.7+24.3m) |
| **`Clark Rd (688)+Big Sky (692)`** (Camp `09:00`) | **`INFEASIBLE_0OF3`** (`0/3` fleet) | None | **-29.0m** / **-30.9m** / **-8.7m** | (29.2+29.3m trp 7) / (31.3+31.4m trp 6) / 0 | None | Unlocks 7 neighborhoods at `1.0x` & 6 at `1.5x`, **but physically unreachable across all 3 speeds** |
| **`Concow Rd (24+57)`** (Camp `07:30`) | **`FRAGILE_1OF3`** (`0/3` fleet) | `1.0x` | 50.8m / 23.7m / 10.2m | 15.0+0.02m / fails / fails | 15.0+0.02m / 96.1m | Breaks at `1.5x` (insufficient hold gain) and `2.0x` (`10.2m < 15.0m` buffer) |

*All 10 new standalone-verified robust certificates (`[VALID]`):*
[uiseong_0000](file:///Users/jp/Desktop/wfg-exp-coupled-defense/results/certificates/robust__uiseong_fire_discs_20250324T1500Z_0000KST__robust_2of3__1.5x_v6415.json),
[uiseong_0100](file:///Users/jp/Desktop/wfg-exp-coupled-defense/results/certificates/robust__uiseong_fire_discs_20250324T1600Z_0100KST__robust_2of3__1.5x_v6415.json),
[uiseong_1200](file:///Users/jp/Desktop/wfg-exp-coupled-defense/results/certificates/robust__uiseong_fire_discs_20250325T0300Z_1200KST__robust_3of3__2.0x_v9094.json),
[uiseong_1400](file:///Users/jp/Desktop/wfg-exp-coupled-defense/results/certificates/robust__uiseong_fire_discs_20250325T0500Z_1400KST__robust_3of3__2.0x_v6415.json),
[uiseong_1500](file:///Users/jp/Desktop/wfg-exp-coupled-defense/results/certificates/robust__uiseong_fire_discs_20250325T0600Z_1500KST__robust_2of3__1.5x_v4324.json),
[uiseong_1800](file:///Users/jp/Desktop/wfg-exp-coupled-defense/results/certificates/robust__uiseong_choi_raster_20250325T0900Z_1800KST__robust_2of3__2.0x_v10169.json),
[uiseong_2100](file:///Users/jp/Desktop/wfg-exp-coupled-defense/results/certificates/robust__uiseong_choi_raster_20250325T1200Z_2100KST__robust_3of3__2.0x_v10169.json),
[camp_0730](file:///Users/jp/Desktop/wfg-exp-coupled-defense/results/certificates/robust__camp_20181108_0730PST__robust_3of3__2.0x_v12450.json),
[camp_0800](file:///Users/jp/Desktop/wfg-exp-coupled-defense/results/certificates/robust__camp_20181108_0800PST__robust_3of3__2.0x_v10430.json),
[camp_0830](file:///Users/jp/Desktop/wfg-exp-coupled-defense/results/certificates/robust__camp_20181108_0830PST__robust_3of3__2.0x_v12450.json).

---

## 3. Sample Operational Action Packets (Green Auto-Prep vs. Red Commander Sign-Off)

### 3.1 Uiseong-Andong `18:00 KST` (`choi_raster`, Human-Review Gate Triggered)

```json
{
  "snapshot_id": "uiseong_choi_raster_20250325T0900Z_1800KST",
  "human_review_required": true,
  "total_3speed_envelope_wall_s": 50.93,
  "green_auto_prep": {
    "execution_policy": "AUTO_EXECUTE_ZERO_LIFE_RISK",
    "safe_zone_van_prestaging": {
      "hubs": [
        {"name": "국립경국대학교 파워플랜트", "safe_at_2_0x": true, "recommended_vans": 1, "latest_safe_staging_time_min": 68.3, "trips_anchored_at_2_0x": 10},
        {"name": "일직초등학교", "safe_at_2_0x": true, "recommended_vans": 1, "latest_safe_staging_time_min": 68.3, "trips_anchored_at_2_0x": 2}
      ],
      "lead_time_by_speed": {
        "1.0x": {"critical_village": "관덕리", "first_critical_leave_by_min": 105.9, "prestaging_lead_time_min": 46.8, "outbound_drive_saved_min": 19.7},
        "1.5x": {"critical_village": "관덕리", "first_critical_leave_by_min": 70.0, "prestaging_lead_time_min": 10.9, "outbound_drive_saved_min": 19.7},
        "2.0x": {"critical_village": "명진리", "first_critical_leave_by_min": 124.0, "prestaging_lead_time_min": 78.3, "outbound_drive_saved_min": 19.7}
      }
    },
    "village_head_sms_verification_queue_top4": [
      {"tier": 1, "village": "명진리", "residents": 12, "leave_by_1x_2x_min": [248.5, 124.0], "linked_corridors": ["경동로 (G3r_1000m:135)"]},
      {"tier": 1, "village": "평팔리", "residents": 12, "leave_by_1x_2x_min": [317.3, 158.1], "linked_corridors": ["경동로 (G3r_1000m:135)"]},
      {"tier": 1, "village": "후평리", "residents": 13, "leave_by_1x_2x_min": [334.1, 167.0], "linked_corridors": ["경동로 (G3r_1000m:135)"]},
      {"tier": 1, "village": "구계리", "residents": 13, "leave_by_1x_2x_min": [452.0, 222.0], "linked_corridors": ["경동로 (G3r_1000m:135)"]}
    ]
  },
  "red_commander_signoff": {
    "execution_policy": "HUMAN_REVIEW_COMMANDER_SIGNOFF_REQUIRED",
    "ranked_robust_candidates": [
      {
        "rank": 1,
        "corridors": ["경동로 (G3r_1000m:135)"],
        "robustness_class": "ROBUST_2OF3",
        "fleet_robustness_class": "ROBUST_2OF3",
        "speeds_passed": ["1.5x", "2.0x"],
        "delta_t_robust_min": {"135": 30.2},
        "latest_safe_pullback_min": 264.1,
        "by_speed": {
          "1.0x": {"margin_min": 461.7, "add_pickups": 0, "note": "F=2 vans saturated (23 pickups)"},
          "1.5x": {"margin_min": 305.8, "add_pickups": 2, "add_residents": 10, "hold_min": 9.33, "mode": "fleet_pickup"},
          "2.0x": {"margin_min": 227.8, "add_pickups": 1, "add_residents": 15, "hold_min": 30.2, "mode": "fleet_pickup"}
        },
        "verified_certificate": "results/certificates/robust__uiseong_choi_raster_20250325T0900Z_1800KST__robust_2of3__2.0x_v10169.json"
      },
      {
        "rank": 2,
        "corridors": ["추목로 (G3r_1000m:81)", "추목로 (G3r_1000m:82)"],
        "robustness_class": "ROBUST_3OF3",
        "fleet_robustness_class": "INFEASIBLE_0OF3",
        "speeds_passed": ["1.0x", "1.5x", "2.0x"],
        "delta_t_robust_min": {"81": 14.47, "82": 15.0},
        "latest_safe_pullback_min": 183.9,
        "by_speed": {
          "1.0x": {"margin_min": 329.3, "leave_by_gained_min": 74.4, "mode": "leave_by_extension"},
          "1.5x": {"margin_min": 216.7, "leave_by_gained_min": 51.1, "mode": "leave_by_extension"},
          "2.0x": {"margin_min": 160.4, "leave_by_gained_min": 39.4, "mode": "leave_by_extension"}
        }
      }
    ]
  }
}
```

### 3.2 Camp Fire `08:00 PST` (`Skyway` + `Coutolenc Road` + `Neal Road`, Human-Review Gate Triggered)

```json
{
  "snapshot_id": "camp_20181108_0800PST",
  "human_review_required": true,
  "total_3speed_envelope_wall_s": 123.46,
  "green_auto_prep": {
    "execution_policy": "AUTO_EXECUTE_ZERO_LIFE_RISK",
    "safe_zone_van_prestaging": {
      "hubs": [
        {"name": "South Staging (Butte College Foundation)", "safe_at_2_0x": true, "recommended_vans": 1, "latest_safe_staging_time_min": 0.0, "trips_anchored_at_2_0x": 8},
        {"name": "Upper Ridge Seventh-day Adventist Church", "safe_at_2_0x": true, "recommended_vans": 1, "latest_safe_staging_time_min": 0.0, "trips_anchored_at_2_0x": 6}
      ],
      "lead_time_by_speed": {
        "1.0x": {"critical_village": "Genevieve Lane / Lovett Lane", "first_critical_leave_by_min": 53.0, "prestaging_lead_time_min": 6.5, "outbound_drive_saved_min": 20.5},
        "1.5x": {"critical_village": "Kilcrease Circle / Sean Court", "first_critical_leave_by_min": 50.1, "prestaging_lead_time_min": 2.0, "outbound_drive_saved_min": 26.0},
        "2.0x": {"critical_village": "ov:1184977d", "first_critical_leave_by_min": 51.8, "prestaging_lead_time_min": 5.7, "outbound_drive_saved_min": 22.6}
      }
    },
    "village_head_sms_verification_queue_top4": [
      {"tier": 1, "village": "ov:1184977d", "residents": 12, "leave_by_1x_2x_min": [103.6, 51.8], "linked_corridors": ["Coutolenc Road (750)", "Coutolenc Road (751)"]},
      {"tier": 1, "village": "Bille Road / Bowman Drive", "residents": 8, "leave_by_1x_2x_min": [117.8, 58.8], "linked_corridors": ["Clark Road (717)", "Clear Creek Cemetery Rd (736)"]},
      {"tier": 1, "village": "Kindig Drive / Montna Drive", "residents": 12, "leave_by_1x_2x_min": [155.2, 71.4], "linked_corridors": ["Coutolenc Road (750)", "Coutolenc Road (751)", "Neal Road (363)"]},
      {"tier": 1, "village": "Coutolenc Road / Doon Grade Road", "residents": 8, "leave_by_1x_2x_min": [208.9, 104.4], "linked_corridors": ["Coutolenc Road (750)", "Coutolenc Road (751)", "Bille Road (9)", "Skyway (264)"]}
    ]
  },
  "red_commander_signoff": {
    "execution_policy": "HUMAN_REVIEW_COMMANDER_SIGNOFF_REQUIRED",
    "ranked_robust_candidates": [
      {
        "rank": 1,
        "corridors": ["Coutolenc Road (G3r_1000m:750)", "Coutolenc Road (G3r_1000m:751)"],
        "robustness_class": "ROBUST_3OF3",
        "fleet_robustness_class": "FRAGILE_1OF3",
        "speeds_passed": ["1.0x", "1.5x", "2.0x"],
        "delta_t_robust_min": {"750": 14.93, "751": 15.12},
        "latest_safe_pullback_min": 214.6,
        "by_speed": {
          "1.0x": {"margin_min": 391.9, "leave_by_gained_min": 45.6, "hold_min": {"750": 14.93, "751": 15.12}, "mode": "leave_by_extension"},
          "1.5x": {"margin_min": 250.1, "leave_by_gained_min": 60.1, "hold_min": {"750": 14.57, "751": 15.0}, "mode": "leave_by_extension"},
          "2.0x": {"margin_min": 179.2, "add_pickups": 1, "add_residents": 8, "hold_min": {"750": 1.35, "751": 2.02}, "mode": "fleet_pickup"}
        }
      },
      {
        "rank": 2,
        "corridors": ["Neal Road (G3r_1000m:363)"],
        "robustness_class": "ROBUST_3OF3",
        "fleet_robustness_class": "INFEASIBLE_0OF3",
        "speeds_passed": ["1.0x", "1.5x", "2.0x"],
        "delta_t_robust_min": {"363": 16.3},
        "latest_safe_pullback_min": 97.3,
        "by_speed": {
          "1.0x": {"margin_min": 148.3, "leave_by_gained_min": 387.1, "villages_extended": 25, "hold_min": 16.3},
          "1.5x": {"margin_min": 91.1, "leave_by_gained_min": 309.2, "villages_extended": 25, "hold_min": 15.12},
          "2.0x": {"margin_min": 62.5, "leave_by_gained_min": 272.0, "villages_extended": 28, "hold_min": 11.57}
        },
        "verified_certificate": "results/certificates/robust__camp_20181108_0800PST__robust_3of3__2.0x_v10430.json"
      },
      {
        "rank": 5,
        "corridors": ["Skyway (G3r_1000m:264)"],
        "robustness_class": "ROBUST_2OF3",
        "fleet_robustness_class": "INFEASIBLE_0OF3",
        "speeds_passed": ["1.5x", "2.0x"],
        "delta_t_robust_min": {"264": 14.37},
        "latest_safe_pullback_min": 80.9,
        "by_speed": {
          "1.0x": {"margin_min": 118.8, "leave_by_gained_min": 13.6, "villages_extended": 1, "note": "below 15m extension gate"},
          "1.5x": {"margin_min": 72.2, "leave_by_gained_min": 19.8, "villages_extended": 2, "hold_min": 14.37},
          "2.0x": {"margin_min": 48.8, "leave_by_gained_min": 25.4, "villages_extended": 3, "hold_min": 10.9}
        }
      }
    ]
  }
}
```

---

## 4. Honest Failure Modes, Tradeoffs, and Next Steps

### 4.1 Disclosed Failure Modes & Tradeoffs

1. **Fixed-Grid Ceil Discretization (`600 s` / `900 s`) vs. Continuous Time on Saturated Horizons:**
   - While small instances run exact 1-second continuous-time Boland-DDD (`0/40` disagreements vs. brute force), large 14k–23k-node real graphs use ceil-rounded `600 s` space-time grids (`900 s` when `shelter_constrained=True` and $>25$ threatened villages) to prove Stage-1 optimality in `<1 s`. Rounding each shelter turnaround up by an average of `~5 min` over 11 trips/van caused MILP to trail EDF by 1 pickup on **Camp `08:30 PST` unbounded** (`22` vs. EDF+SYNERGY `23`) and **Camp `09:00 PST` constrained** (`11` vs. EDF+SYNERGY `12`), even though MILP outperformed EDF by `+26` pickups overall across all 12 snapshots.
2. **Stage-2 Lexicographic Tie-Break Time Cap & Wall-Time Overhead:**
   - Stage 1 (`max pickups`) proves `status=0` on every real snapshot, but Stage 2 (`max unique villages + residents` at fixed $P^*$) often hits its `0.25 s` cap (`status=1`) due to time-slot symmetry over 6–8 h horizons. Mean `SYNERGY` wall time rises from `2.46 s` (EDF) to `8.01 s` (MILP; `4.71 s` Uiseong, `14.63 s` Camp Fire), and full 3-speed envelopes average `53.2 s` (`15.6–60.8 s` Uiseong; `45.6–123.5 s` Camp Fire — already practical for hourly operational cycles, though tighter on 10-minute updates).
3. **Expanding Threatened-Village Perimeter Across Spread Speeds (`Camp 08:30 PST`):**
   - On `Camp 08:30 PST`, baseline pickups at `1.5x` (`23`) exceed `1.0x` (`22`) by 1 because 12 previously unthreatened perimeter neighborhoods near shelters become threatened (`86 -> 98` target villages), offering shorter turnaround cycles. Fixing the target village set across speeds (e.g., union of `2.0x` threatened villages) would make cross-speed baseline pickup curves strictly monotone.
4. **Regimes Where Zero Corridors Survive Acceleration (`Uiseong 16:00 KST` and Close-In Arterials):**
   - `Uiseong 16:00 KST` yields **0** robust or fragile corridors (`INFEASIBLE_0OF3`), confirming that some extreme wind hours cannot be rescued by road holding and must rely strictly on **Green Auto-Prep** safe-zone van pre-staging.
   - Several corridors that appear attractive at nominal `1.0x` fail the 15-minute crew arrival safety buffer under `1.5x`/`2.0x` acceleration (`일직점곡로 (9)+11`: `23.3m -> 6.9m -> -0.1m`; `Bille Road (9)`: `35.8m -> 17.6m -> 8.4m`; `New Skyway (108)`: `40.2m -> 13.9m -> -10.2m`), and `Clark Road (688)+(692)` at `09:00 PST` unlocks 7 neighborhoods mathematically but is physically unreachable across all 3 speeds (`-29.0m` margin).
5. **Strict Pickup vs. Lexicographic Wasted-Hold Divergence Under Fleet Saturation:**
   - On `Camp 09:00 PST` (`1.0x`), `Pentz Road (113)` (`6.92 min`) adds `+0` total pickups (22 -> 22) while shifting vans to serve `+1` additional unique neighborhood (`0` lexicographic wasted holds, `1` strict pickup-only wasted hold). Reporting both metrics transparently lets commanders decide whether redistributing saturated vans toward trapped villages justifies committing a defense crew.

### 4.2 Concrete Next Steps

1. **Post-MILP Continuous-Time Tail Completion & Warm-Started Stage 2:** After `_replay_dynamic` certifies a `600 s`-grid van sequence in continuous time, append a monotone exact 1-van DP tail pass on each van's leftover continuous horizon slack (`H - tc`) to recover the final `+1` trip on `Camp 08:30` / `Camp 09:00` without increasing MILP size.
2. **Trapped-Village Priority Weighting Inside the Fleet Objective:** Extend the MILP lexicographic objective with an explicit Tier-0 weight on **baseline-infeasible trapped villages** (residents with zero unassisted exit route), so that even when `F=2` vans are saturated on open villages, the coupled dispatcher explicitly weighs holding `추목로` / `Skyway` / `Coutolenc Road` to divert vans toward otherwise unreachable residents.
3. **Parallel 3-Speed Evaluation & Union Target Pool:** Evaluate the 3 speed scenarios (`1.0x`, `1.5x`, `2.0x`) across 3 worker processes (cutting worst-case Camp Fire 3-speed wall time from `123 s` to `~45 s`) and anchor the target village pool to the `2.0x` threatened set so cross-speed pickup trajectories remain strictly comparable.
