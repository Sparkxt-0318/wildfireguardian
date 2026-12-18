# Run Record: Experiment 12 — Operator-Level Edge Buffering, Hub-and-Layer Corridor Lift & EAEV Technical Audits

- **Date/Time (KST):** 2026-12-19 04:16
- **Agent & Model:** `antigravity` (`Gemini`)
- **Commit(s):** Isolated branch `exp12-corridor-lift-and-eaev-audits` in worktree `/Users/jp/Desktop/wfg-exp12-worktree` rooted at `2ae1507` (pending final commit; sibling `/Users/jp/Desktop/wfg-exp-coupled-defense` and all frozen paths `src/pass4.py`, `src/pass4_memory.py`, `src/pass4_v3.py`, `src/ctm_traffic.py`, `src/hazard_interface.py`, `src/dynamic_router.py`, `data_cache/`, `results/` untouched)
- **Status:** `completed`

## 1. Goal
Work strictly inside an isolated git worktree (`exp12-corridor-lift-and-eaev-audits` off `2ae1507`, 1 CPU core pinned) to: (1) write and pass 3 deterministic mathematical counterexample unit tests (`tests/test_exp12_lag_and_corridor_math.py`), (2) implement opt-in `src/corridor_lift_router.py` (operator-level edge-deadline buffering, epoch-end forward pruning, Hub-and-Layer Corridor Lift `G_lift` with Bucket-Layered FIFO TD-Dijkstra `B <= 10` and $O(1)$ dominance pruning, common-cause corridor cut-stranding detection, and mixed-compliance CTM) and benchmark 1-core speed on Uiseong (`43,826` edges) and Camp Fire (`32,722` edges), and (3) run two reproducible `EAEV` technical audit sweeps across all 6 CA+KR fires (`Attacks #4, #1, #6`) writing atomic JSONs and report under `results_exp12/`.

## 2. What Was Tried & Audited Results
All traffic, routing, passability, queue, entrapment-exposure, corridor-ordering, and assisted-rescue figures are strictly **model outputs on reconstructed fire timing in simulated scenarios** (1 CPU core: `OMP/OPENBLAS/MKL/VECLIB/NUMEXPR_NUM_THREADS=1`).

- **Step 1 — Deterministic Mathematical Counterexample Unit Tests (`tests/test_exp12_lag_and_corridor_math.py`, `8/8` pass):**
  1. `test_gate_dissipation_lag_amplification`: Under strictly FIFO queue dissipation ($\theta'(\tau) = -0.75 \in (-1, 0)$), `120 s` downstream forecast lag amplifies $4\times$ to `480 s` at the origin; post-hoc subtraction (`L(u) - 120 = 779 s`) arrives at `1094 s >= 1005 s` (entrapped by `89 s`), whereas operator-level edge-deadline buffering ($\tilde{T}_e = \hat{T}_e - 120$ inside backward leave-by) yields exact 1-s-tight `L_tilde(0) = 419 s` with `0` entrapments across all `t in [0, 419]` (and verified multiplicative $4\times$ amplification across a 2-hop chain).
  2. `test_replan_window_ctm_surge_spillback`: On a merge-diverge arterial with mid-epoch buffered tributary blockage (`t = 120 s`) driving a FIFO CTM surge (`120 s -> 480 s`), epoch-start checking (`t_k = 0`) commits onto Route A and entraps every departure across `t = 232..300 s` (`69` s), whereas epoch-end forward pruning (`t_k + 300 s`) prunes Route A at `t_k = 0` and routes onto Route B with `0` entrapments across all `301` integer seconds in `[0, 300]`.
  3. `test_correlated_corridor_lift_and_cut_stranding`: Verified bit-exact CTM cell-subdivision invariance (`1` cell vs `20` cells: identical risk bucket, exact corridor risk `-ln(0.85) = 0.162519`, arrival `300 s` for `B in {8, 9, 10}`, vs naive additive `20×` inflation `3.2504` picking the riskier `P = 0.55` corridor), AND verified common-cause corridor cut-stranding detection on both single-corridor cuts behind 2 local feeder branches (`0.40` vs naive `0.16`, triggering certified VAN rescue `16/16` res, `0` van entrapments) and correlated 2-corridor ridge cuts (`0.45` vs naive `0.04`).
  4. Verified AST Layer 3 decoupling of `src/corridor_lift_router.py` (zero Layer 1/2 physics imports), operator lag-buffer monotonicity, partial-compliance conservation/FIFO/endpoint parity, frozen-file immutability vs `2ae1507`, and all Exp 12 artifact invariants.
- **Step 2 — 1-Core County-Scale Corridor-Lift Benchmark (`results_exp12/corridor_lift_benchmark.json`):**
  - **Uiseong-Andong 2025 (`23,158` N / `43,826` E, `3` corr -> `G_lift`: `24,106` N `+4.09%`, `45,716` E `+4.31%`, build `0.0097 s`):**
    - `B = 10` reverse all-origins: **`0.0149 s` med / `0.0156 s` max** (Oracle), **`0.0202 s` / `0.0221 s`** (`M03`).
    - `B = 10` exact backward leave-by: **`0.0211 s` / `0.0223 s`** (Oracle), **`0.0239 s` / `0.0275 s`** (`M03`).
    - Cut-stranding `@1800s`: `0.075 s` (`39/84` Oracle; `48/84` `M03`).
    - Real-graph cell-subdivision risk distortion eliminated: up to **`142.56×`** on passable `중앙고속도로 (C1)` (`339` edges, `min_p_civ = 0.665`) and **`339.0×`** overall on `M03`.
  - **Camp Fire 2018 (`14,440` N / `32,722` E, `9` corr -> `G_lift`: `14,628` N `+1.30%`, `33,080` E `+1.09%`, build `0.0117 s`):**
    - `B = 10` reverse all-origins: **`0.0139 s` / `0.0141 s`** (Oracle), **`0.0170 s` / `0.0170 s`** (`M03`).
    - `B = 10` exact backward leave-by: **`0.0191 s` / `0.0193 s`** (Oracle), **`0.0227 s` / `0.0230 s`** (`M03`).
    - Cut-stranding `@1800s`: `0.231 s` (`12/147` Oracle), `0.220 s` (`27/147` `M03`).
    - Real-graph distortion eliminated: up to **`12.39×`** on passable `Clark Road (C1)` (`33` edges, `min_p_civ = 0.892`, `M03`).
- **Step 3a — Sweep 1 Partial-Compliance (`EAEV` Attack #4, `results_exp12/partial_compliance_sweep.json`, 60 runs across 6 CA+KR fires × 2 adapters × `p in {0.00, 0.25, 0.50, 0.75, 1.00}`):**
  - **Gate `(G1)`:** `100%` PASS (`0` FIFO, max mass err **`5.61e-14`**, `0` monotonicity, `0` false lockouts, `0` van entrapments, `0.0` injected-demand diff).
  - **Pooled retention vs full `S4` (`p = 1.00` vs `p = 0.00`):** At `p = 0.25`, median `34.3%` clearance / `25.3%` entrapment / `31.1%` peak-queue relief retained; at **`p = 0.50`**, median **`73.1%` clearance / `53.2%` entrapment / `61.1%` peak-queue relief** retained (up to `78.2%` Palisades Oracle, `88.5%` Gangneung, `100.0%` Uljin VIIRS); at `p = 0.75`, **`87.4%` / `77.2%` / `88.6%`**.
- **Step 3b — Sweep 2 Corridor Point-of-Impact & Sub-Pixel Ignition Perturbations (`EAEV` Attacks #1 & #6, `results_exp12/perturbation_poi_subpixel_sweep.json`, 180 full CTM+rescue sims + 96 ordering audits across 6 CA+KR fires × 2 adapters):**
  - **Gate `(G1)`:** `100%` PASS across all 72 perturbed `S3`/`S4` cases + 36 `S4_buf` runs (`0` FIFO, max mass err **`8.67e-15`**, `0` monotonicity, `0` false lockouts, `0` van entrapments).
  - **`±1.5 km` spatial ordering variance:** Pooled median Kendall's $\tau = 0.8533$, mean pairwise inversion rate `7.21%`, first-blocked preserved `79.2%` (`38/48`) vs. $\tau = 1.0000$ on uniform timing delays; sharp geometric inversions on tightly spaced ridge/coastal grids (`Camp Fire Oracle cross -1.5 km`: $\tau = -0.1543$, `17/36` inversions; `Gangneung Oracle cross -1.5 km`: $\tau = -0.4082$, `1/4` first-blocked preserved).
  - **`S4` vs `S3` strict safety:** `67/72` (`93.06%`) strict safe (`+0.00` veh); `S4_buf` `31/36` (`86.1%`) strict safe while cutting entrapment dramatically on Uljin (`-39.4` to `-225.8` veh), Palisades (`-14.1` to `-245.9` veh), Uiseong (`-5.8` to `-124.7` veh), Eaton `M03` (`-21.6` veh), and Camp Oracle `+60m` (`-621.8` veh).
- **Tests (`pytest`):** **`105/105`** core + Exp 10 + Exp 12 regression tests passed in `100.50 s` (`8/8` new Exp 12 tests; `0` failed, `0` skipped). Full discovery (`220` passed, `1` skipped prior to adding 2 final artifact tests -> `222` passed) had only 4 pre-existing worktree/old-base checks (`0aecd34` diff checks and gitignored `data_cache/` lookups).

## 3. What Failed / Was Rejected (Preserve Dead Ends!)
- **HUB-layer `max(1, ceil(r_e / step))` quantization on short OSM segments (caught & fixed during benchmark):** Initial `compute_lifted_risk_buckets` quantized every non-corridor 50 m residential edge inside a wide `M03` smoke halo (`p = 0.96`) up to `w_b = 1` bucket, saturating `B = 10` before origins reached exit corridors (dropping Uiseong `M03` routed origins to `4/84`). Fixed via `350 m` length-normalized nearest-bucket quantization for HUB feeders while preserving exact single-entry `ceil` buckets on `KIND_CORR_ENTRY`, restoring full routing (`34` Uiseong / `52` Camp Fire `M03` routed origins) at `17–20 ms`.
- **`5/72` unbuffered `S4` vs `S3` strict misses in Sweep 2 (preserved openly):**
  1. `Camp Fire Oracle +30m` (`+0.01` veh) & `+60m` (`+3.90` veh): unbuffered late forecasts inflated Stage A open duration (`74–77/96` ticks).
  2. `Gangneung ±1.5 km` (`Oracle cross +1.5 km: +187.06` veh, `cross -1.5 km: +2.44` veh; `VIIRS cross +1.5 km: +90.39` veh): on a compact `~3 km` urban coastal network, a `1.5 km` spatial geolocation error caused `S4` to reserve the physically clear corridor while misjudging the physically burning corridor as open. Proves dedicated emergency corridor reservation on compact urban networks (`span <= 5 km`) must require sub-km confirmation or **human review**.
- **`5/36` `S4_buf` global-`eta_term` over-diversion cases (preserved openly):** Globally subtracting `lag_bound` from `t_block_est_s` inside *soft civilian `eta_term` penalties* on saturated Camp Fire (`Oracle +15/+30m`, `M03 +30/+60m`) and Palisades (`VIIRS +30m`) bottlenecks prematurely diverted vehicles onto slower detours (`+44` to `+916` veh vs `S3`). Proves operator-level lag buffering should apply to hard leave-by & Stage A gating checks rather than blindly inflating soft civilian ETA weights across coarse footprints.
- **Sub-linear partial-compliance retention on tight canyons:** On `Camp Fire Oracle`, `p = 0.50` retained only `32.6%` clearance / `33.6%` entrapment reduction (vs `78.2%` Palisades Oracle, `88.5%` Gangneung) because unguided drivers still saturated the shared Paradise canyon bottlenecks until `p >= 0.75`.

## 4. Files Created / Modified
- `src/corridor_lift_router.py` (opt-in Layer 3 operator buffering, `G_lift`, Bucket-Layered FIFO TD-Dijkstra, cut-stranding detector, partial-compliance CTM simulator; AST-decoupled)
- `tests/test_exp12_lag_and_corridor_math.py` (`8` deterministic counterexample, decoupling, partial-compliance, frozen-file, and artifact verification tests)
- `scripts/run_exp12_eaev_audits.py` (1-core benchmark + 6-fire partial-compliance and POI/sub-pixel perturbation audit harness with atomic JSON persistence)
- `results_exp12/corridor_lift_benchmark.json`
- `results_exp12/partial_compliance_sweep.json`
- `results_exp12/perturbation_poi_subpixel_sweep.json`
- `results_exp12/EXP12_CORRIDOR_LIFT_AND_EAEV_REPORT.md`
- `context/runs/2026-12-19_0416_antigravity_exp12-corridor-lift-eaev-audits.md`, `context/IDEAS_AND_TRIALS.md`, `context/FRAMEWORK_STATE.json`, `PROJECT_MASTER_CONTEXT.md` (via `scripts/sync_context.py`)

## 5. Open Questions & Recommended Next Step
1. **Separate Stage A gating buffer from soft civilian `eta_term`:** Wire operator-level lag buffering directly into Stage A `open_duration_s` and leave-by feasibility checks without shifting coarse-footprint soft `eta_term` penalties, and gate `S4` corridor reservation on compact urban networks (`span <= 5 km`) behind sub-km confirmation or `human review`.
2. **Coordinate branch integration:** Keep `exp12-corridor-lift-and-eaev-audits` isolated until sibling `exp11-milp-rescue-and-lag-buffer` completes, then reconcile cleanly onto `exp6-pass4-and-certbind` / target release branch.
