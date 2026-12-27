# Experiment 16 Pre-Registered Protocol: Implicit Backward Reachability vs. Time-Expanded Networks, Conservative Community Contraction, and Shared-Traffic Leave-By Shifts

**Branch:** `exp16-borgwardt-reachability-and-traffic-shift` (branched off `exp6-pass4-and-certbind` at `11e4212`)  
**Status:** Pre-registered and frozen PRIOR to full benchmark execution  
**Author:** Siyeong Park  
**Data Provenance Note:** `/Users/jp/Desktop/wildfire` was not reachable on this host; all benchmarks use strictly read-only cached repository datasets (`data_cache/`, `data_exp9/`, `data_exp13/`, and `/Users/jp/wildfireguardian-forecast`) loaded through the unified Experiment 13 7-fire loaders without modifying any frozen data or code.  
**Frozen Asset Anchors (Zero Diffs Required vs. `11e4212`):** `src/pass4.py`, `src/pass4_memory.py`, `src/pass4_v3.py`, `src/ctm_traffic.py`, `src/hazard_interface.py`, `src/dynamic_router.py`, `src/corridor_lift_router.py`, `research/evacuation_evidence/*`, `data_cache/`, `results/`, `results_exp6/` through `results_exp15/`.  

> **Mandatory Scientific Framing & Counterfactual Scope Statement:** All reachability leave-by times, graph-contraction speedups, multi-unit time-expanded flow bounds, hydrodynamic CTM queue multipliers, and closed-loop physical replay outcomes reported in Experiment 16 are strictly **model outputs on reconstructed fire timing in simulated scenarios**. They are mathematical and computational benchmarks of evacuation routing models and are never claims about real-world outcomes or lives saved for real people. Terminology follows Section 2.2 of `PROJECT_MASTER_CONTEXT.md`: roads are "blocked", safe periods are "time intervals", deadlines are "leave-by" times, margins are "safety buffers", uncertain escalations require "human review", and fire footprints are "burned area".

---

## 1. Scientific Motivation & Operational Question

Following the 22 December 2026 consultation with Prof. Steffen Borgwardt (CU Denver), Experiment 16 anchors WildfireGuardian on its cleanest algorithmic contribution (implicit backward reachability without materializing explicit `(node, time)` copies) and connects reachability, network simplification, and shared-capacity traffic modeling around one concrete operational question:

> "Ignoring traffic, until what clock time can each village or neighborhood safely leave, and how many minutes earlier must each village leave once everyone is sharing the road network?"

Experiment 16 is structured into three sequential, pre-registered benchmarks plus three hard verification gates (`G1`, `G2`, `G3`).

---

## 2. Step 1: Implicit Backward Reachability vs. Explicit Time-Expanded Network Speed & Memory (All 7 Fires)

### 2.1 Evaluation Corpus (All 7 Unified Exp 13 Fires Across 3 Biomes)
1. `camp_fire_2018` (`14,440` nodes, `32,722` directed edges, `147` origins, `322` shelters, `H_snap = 28,800 s`, issue `2018-11-08 08:00 PST`)
2. `palisades_2025` (`15,052` nodes, `34,433` edges, `634` origins, `8` shelters, `H_snap = 43,200 s`, issue `2025-01-07 10:30 PST`)
3. `eaton_2025` (`15,378` nodes, `35,395` edges, `1,177` origins, `8` shelters, `H_snap = 43,200 s`, issue `2025-01-07 18:15 PST`)
4. `lahaina_2023` (`3,156` nodes, `7,878` edges, `45` origins, `15` shelters, `H_snap = 28,800 s`, issue `2023-08-08 15:00 HST`)
5. `uiseong_yeongdeok_2025` (`23,158` nodes, `43,826` edges, `84` origins, `12` shelters, `H_snap = 28,800 s`, issue `2025-03-25 14:00 KST`)
6. `uljin_samcheok_2022` (`2,454` nodes, `3,655` edges, `64` origins, `5` shelters, `H_snap = 86,400 s`, issue `2022-03-04 11:30 KST`)
7. `gangneung_2023` (`1,591` nodes, `3,033` edges, `71` origins, `5` shelters, `H_snap = 28,800 s`, issue `2023-04-11 08:30 KST`)

### 2.2 Solvers Compared (Same Python 3.11 + NumPy Runtime, Zero Strawmen)
All three solvers evaluate the exact prefix-monotone permanent-blocking problem jointly across all shelters (single super-sink, respecting exact edge durations `D[e]`, edge block onsets `B[e]`, node block onsets `VBlock[u]`, shelter admission limits `A[e]` / `AN[u]`, and exact non-U-turn forbidden turns):
1. **`implicit_backward` (WildfireGuardian Core):** Max-heap backward bottleneck Dijkstra on compact static CSR/flat arrays (`O((V + E) log V)`, `O(V + E)` memory, independent of horizon `H` and time step `dt`).
2. **`explicit_ten_csr_array` (Well-Engineered Explicit TEN, Array/CSR):** Materializes the compact 1-byte-per-state `(T, N_state)` NumPy `uint8` reachability table paired with static CSR reverse topology grouped by travel-step duration, sweeping backward in exact DAG topological order `t = T - 1 .. 0`.
3. **`explicit_ten_bitpacked` (Well-Engineered Explicit TEN, Bit-Packed):** Packs all `T` time steps per state into arbitrary-precision bit vectors (`64` steps per 64-bit word equivalent) with delta-driven backward queue propagation (`dep = (delta >> d_step) & open_mask`), closely matching the best-in-class bit-vector engine in `research/evacuation_evidence/explicit.py`.

### 2.3 Sweeps, Parity Checks & 1-Core Timing Protocol
- **Horizons:** `H in {3600 s, 10800 s, 28800 s}` (clipped cleanly from each fire's snapshot blocking times and shelter limits).
- **Explicit TEN Discretizations:** `dt in {1 s, 10 s, 60 s}` (noting Borgwardt et al. `arXiv:2410.14500` uses `60 s` steps for offline scenario planning). Conservative rounding `d_step = ceil(D[e] / dt)`, `b_step = floor(b_e / dt)`, `a_step = floor(a_e / dt)`.
- **Exact Parity Verification:**
  - At `dt = 1 s`: assert `0` mismatches across ALL nodes and ALL origins between `implicit_backward`, `explicit_ten_csr_array`, and `explicit_ten_bitpacked` on all 7 fires and all 3 horizons.
  - At `dt in {10 s, 60 s}`: assert `0` mismatches between explicit TEN solvers and `implicit_backward` executed on the matching `dt`-discretized step problem, AND separately record the discretization warning-time loss relative to exact 1-second leave-by (quantifying the `dt = 60 s` uncontracted micro-segment inflation artifact).
- **1-Core Execution & Measurements (`OMP/OPENBLAS/MKL/VECLIB/NUMEXPR_NUM_THREADS=1`, `>= 5` alternating repeats):**
  - **(a) Fire-to-edge blocking interval preparation time:** Time to build `B[e]` / `VBlock[u]` from oracle hazard state AND single-tick live `PASS4G4SpottingAdapter` hazard evaluation time.
  - **(b) Cold-start network build + all-origins multi-shelter solve wall time:** Median, p95, and max across `>= 5` alternating repeats (with `tracemalloc` strictly OFF during wall-clock timing).
  - **(c) Live in-event 5-minute (`300 s`) hazard-update latency:** 10 sequential 5-minute advancing-front hazard updates comparing implicit full re-solve, implicit localized incremental upstream repair (verified `0` mismatches vs. full re-solve), bit-packed TEN re-solve, and array/CSR TEN re-solve.
  - **(d) Peak memory & avoided space-time complexity:** Traced heap peak (`tracemalloc` in dedicated isolated memory runs), process RSS delta, and exact materialized `(node, t)` state counts `N_state * T` and explicit temporal arc counts `m_TE` avoided by implicit search.

---

## 3. Step 2: Lossless Degree-2 Contraction & Conservative Inner-Community Coarsening

### 3.1 Stage 2A: Lossless Topological Degree-2 Contraction (`G_deg2`)
Iteratively contract maximal chains of intermediate degree-2 road nodes (plus optional audit of lossless dead-end degree-1 non-terminal pruning, reported cleanly so pure degree-2 contraction vs. dead-end pruning are both visible):
- **Retained Nodes:** All origins (villages), all shelters, all staging depots, all waitable nodes, all endpoints of non-U-turn forbidden turns, and all junction nodes (undirected degree `!= 2` or asymmetric one-way degree not matching `(in=1, out=1)` or bidirectional `(in=2, out=2)` over two distinct neighbors `{u, v}`).
- **Exact Chain Merge Rules:** For `e_1 = (u -> w)` and `e_2 = (w -> v)` with `u != v`:
  - `D_new = D[e_1] + D[e_2]`, `length_new = length[e_1] + length[e_2]`,
  - `B_start_new = min(B_start[e_1], V_start[w] - D[e_1], B_start[e_2] - D[e_1])` (clipped at `0` if finite; `INF_TIME` if all infinite),
  - `A_new = A[e_2]` (inherits shelter admission if `v` is a shelter),
  - `cap_vps_new = min(cap_vps[e_1], cap_vps[e_2])` (exact series throughput bottleneck),
  - Exact remapping of all incident turn restrictions `(p, e_1) -> (p, e_new)` and `(e_2, s) -> (e_new, s)`, plus constituent edge provenance `orig_edges`.
- **Hard Invariant:** `0 s` error (`100.0%` bit-exact parity) on every origin's and retained node's leave-by across all 7 fires, AND exact equality on time-expanded flow on `dt`-divisible graphs / `dt = 1 s`.

### 3.2 Stage 2B: Conservative Inner-Community Coarsening (`G_town(r)`)
Starting from lossless `G_deg2`, sweep community coarsening radius `r in {0 m, 250 m, 500 m, 1000 m}` across all 7 fires:
- **Protected Backbone (Full Segment Fidelity Retained):** All arterial/collector classes (`motorway`, `trunk`, `primary`, `secondary`, `tertiary`, and `*_link`), all edges on enumerated exit corridors (`enumerate_exit_corridors`), all early fire-front-exposed roads (`B_start[e] < 1800 s`), all shelters, all staging depots, and all nodes touching non-U-turn forbidden turns.
- **Inner-Community Clustering:** Partition non-backbone residential/local micro-street nodes within Euclidean distance `r` of their nearest eligible origin into disjoint connected community clusters `C_k` containing origin subset `O_k`.
- **Hard Conservatism Construction (Proving `leave_by_coarse(v) <= leave_by_exact(v)` for 100.0% of Origins):**
  - Remove all internal edges of `C_k` and all edges *entering* `C_k` from outside `C_k` (so outside nodes never gain spurious shortcut paths).
  - Replace `C_k` with a single cluster supernode `c_k` (`V_start[c_k] = min_{u in C_k} V_start[u]`).
  - For each boundary portal `p not in C_k` reachable internally from EVERY origin `o in O_k` via an internal witness path `P*(o -> p)` inside `C_k U {u -> p}` with no forbidden turn out of `p`:
    - `D_coarse(c_k -> p) = max_{o in O_k} D(P*(o -> p))` (round egress duration UP),
    - `B_coarse(c_k -> p) = min_{o in O_k} B_path(P*(o -> p))` where `B_path(P*) = min_i min(B_start[e_i] - tau_i, V_start[tail(e_i)] - tau_i)` (round internal block deadline DOWN),
    - `cap_vps(c_k -> p) = min_{o in O_k} min_{e in P*(o -> p)} cap_vps(e)` (conservative flow bottleneck).
- **Reported Trade-Off Curve (All 7 Fires x 4 Radii):** Node/edge count reduction, reachability and traffic-flow speedup, unsafe overestimate count (must be strictly `0`), and median / p95 / max warning minutes lost (`(L_exact(v) - L_coarse(v)) / 60`).

---

## 4. Step 3: Shared-Traffic Leave-By Shift & Closed-Loop CTM Physical Replay

### 4.1 Primary Deep-Dive Fires & 7-Fire Summary Extension
- **Primary Deep Dive:**
  - **Camp Fire 2018** (`08:00 PST`, `H = 28,800 s`, real Exp 9 ACS `67,967` pop / `36,473` active civilian vehicles at `t = 0` across `147` origins, `322` shelters, NIST TN 2252 travel-time & gridlock anchors, tested at both `cap_scale = 1.0` and Exp 15 LOFO wildfire capacity scale `cap_scale = 0.76`).
  - **Uiseong-Andong 2025** (`14:00 KST`, `H = 28,800 s`, `43,826 -> ~5k` contracted directed edges, real HRSL/MOIS demand across `84` origins, `12` shelters, `cap_scale = 1.0`).
- **Extension to Remaining 5 Exp 13 Fires:** `lahaina_2023`, `uljin_samcheok_2022`, `gangneung_2023`, `palisades_2025`, and `eaton_2025` (all evaluated with joint multi-shelter flow bounds on `G_deg2` + CTM `S1`/`S3`/`S4` leave-by shifts + closed-loop replay summary metrics).

### 4.2 Two Rigorous Traffic-Adjusted Leave-By Definitions
1. **(3A) Joint Multi-Shelter Time-Expanded Flow Min-Cut Leave-By (`L_flow`):**
   - Single super-sink `T*` connecting ALL shelters jointly (fixing the per-destination limitation in `research/evacuation_evidence`).
   - Realistic road-class capacities `edge_capacity_vps(g, e) * cap_scale` scaled to exact integers (`FLOW_SCALE = 10` decivehicles) for zero rounding loss across `dt in {10 s, 60 s}`.
   - Exact equivalence test between `G_full` and `G_deg2` (exact match on `dt`-divisible graphs + full runtime comparison on real graphs).
   - Compute BOTH:
     - **Minimax / Lexicographic Earliest-Advance Schedule (`L_flow_lex`):** Binary search minimum common advance `Delta*` to clear `F_target` (where `F_target = F_max` on `[0, H]`, and we also report the exact pre-`t=0` advance required if `F_max < D_tot`), followed by iterative residual min-cut peeling so non-bottleneck origins advance only as much as their own binding cut requires, paired with **per-corridor bottleneck attribution** naming the exact saturated road(s) in `delta^+(S_cut)`.
     - **Maximum Total-Slack Schedule (`L_flow_maxslack`):** Exact 2-stage lexicographic LP (via HiGHS `scipy.optimize.linprog`) maximizing cleared flow `F_target` first, then maximizing total departure time `sum_{o,t} t * y_{o,t}` (pushing departures as late as jointly feasible).
   - **Independent Zero-Solver-Import Verification:** Every time-expanded max-flow value and separating min-cut `(S_cut, T_cut)` is verified by a pure Python stdlib verifier checking capacity bounds, exact integer node flow conservation, source/sink balance, cut saturation, and `flow_value == cut_capacity`.
2. **(3B) Hydrodynamic CTM Queue-Spillback Leave-By (`L_CTM` across `S1`, `S3`, and `S4`):**
   - Execute frozen `run_strategy_simulation` with locked Exp 13 `RouterConfig` (`lag_safety_buffer_s = 1800.0`, `gate_hold_horizon_s = 300.0`) under:
     - `S1`: Uncoordinated static shortest-path routing,
     - `S3`: Coordinated capacity-dispersed hazard-aware civilian routing,
     - `S4`: `S3` + 2-stage probabilistic gated emergency-vehicle priority corridor (`1800 s / 300 s` safety buffer).
   - Compute exact FIFO time-dependent backward leave-by (`_backward_leave_by_td`) on realized `d_td_civ` (`L_CTM_S1`, `L_CTM_S3`, `L_CTM_S4_civ`) and `d_td_van` (`L_CTM_S4_van`), quantifying exact minutes of safe leave-by margin recovered by `S3` vs. `S1` and verifying `S4` preserves civilian clearance.

### 4.3 Closed-Loop CTM Physical Replay Verification
Using frozen `run_strategy_simulation(..., per_origin_departure_weights=...)`, replay mobilization waves constrained to finish by each village's advised deadline `L_sched(v)` (a 60-minute S-curve wave shifted to end at `L_sched(v)`, clamped to `[0, L_sched(v)]`):
- **Arm `L_free`:** Departures finish by uncapacitated free-flow leave-by `L_free(v)`.
- **Arm `L_flow`:** Departures finish by point-queue time-expanded flow leave-by `L_flow_lex(v)`.
- **Arm `L_CTM`:** Departures finish by hydrodynamic CTM leave-by (`L_CTM_S1(v)` under `S1`, and `L_CTM_S3(v)` under `S3`/`S4`).
- Measure exact arrival rate, simulated entrapped vehicles, peak network queue, spillback steps, mass conservation error (`< 1e-12`), and FIFO violations (`0`).

---

## 5. Pre-Registered Hard Verification Gates (`G1`, `G2`, `G3`)

| Gate | Requirement |
| :--- | :--- |
| **`G1` (Exactness & Zero Unsafe Rounding)** | `0` mismatches between `implicit_backward` and `dt = 1 s` explicit TEN (`csr_array` and `bitpacked`) across all 7 fires and horizons; `0` mismatches at `dt in {10 s, 60 s}` on matched step problems; `0 s` error for lossless `G_deg2` contraction on reachability (all 7 fires) and flow (`G_full` vs `G_deg2`); `0` violations of `L_coarse(v) <= L_exact(v)` across 100.0% of origins and all radii `r in {0, 250, 500, 1000}` m. |
| **`G2` (Flow Conservation, Dual Min-Cut Certificates & CTM Invariants)** | 100% of time-expanded max-flow objectives verified equal to an explicit separating min-cut capacity via a standalone zero-solver-import Python stdlib verifier (exact integer conservation, capacity bounds, and `flow == cut`); all CTM baseline and closed-loop replay runs pass `max_mass_conservation_rel_err < 1e-12` and `0` FIFO violations (CIV and VAN). |
| **`G3` (Reproducibility, Freeze & Regression)** | Comprehensive `pytest` unit and invariant suite in `tests/test_exp16_reachability_contraction_traffic.py` passes `100%`, core + existing regression tests pass, and `git diff 11e4212 -- <frozen_paths>` is strictly empty. |

---

## 6. Deliverables
1. `results_exp16/PROTOCOL_EXP16.md` (this pre-registered protocol, committed prior to full execution)
2. `src/exp16_reachability_and_traffic_shift.py`, `scripts/run_exp16_benchmark.py`, `tests/test_exp16_reachability_contraction_traffic.py`
3. `results_exp16/summary_step1_speed.json`, `results_exp16/summary_step2_contraction.json`, `results_exp16/summary_step3_traffic_leave_by.json`, `results_exp16/village_clock_time_examples.csv`
4. `results_exp16/figures/` (publication-grade 300-DPI PNG figures)
5. `results_exp16/EXP16_REPORT.md` (complete tables, NIST TN 2252 comparison, named village clock-time tables, honest limitations)
6. `context/runs/<timestamp>_antigravity_exp16-borgwardt-reachability-traffic-shift.md` and synced index via `python3 scripts/sync_context.py`.
