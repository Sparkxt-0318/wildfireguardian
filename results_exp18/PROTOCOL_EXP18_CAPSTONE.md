# Experiment 18 Pre-Registered Protocol (Capstone): Adaptive Multi-Epoch Dual-Map Synthesis (`Arm_C+` & `AMR-Graph`) and 3-Regime Environmental Escape-Margin Cartography

**Branch:** `exp18-adaptive-multiepoch-cartography` (branched off `exp17-dual-map-gateway-portal-ablation` at `6f95d40`; read-only upstream Exp 16 building blocks `src/exp16_reachability_and_traffic_shift.py` and `scripts/run_exp16_verify_certificate.py` imported unmodified from `8b047d6`)  
**Status:** Pre-registered and frozen PRIOR to full multi-fire benchmark execution  
**Author:** Siyeong Park  
**Data & Environment Provenance Note:** `/Users/jp/Desktop/wildfire` was checked and is not reachable on this host; all benchmarks run strictly on read-only cached repository datasets (`data_cache/`, `data_exp9/`, `data_exp13/`, `data_exp14/`, `data_exp15/`, `results_sat_ablation/`) loaded through the locked Experiment 13 and Experiment 14/15 loaders. `/Users/jp/wildfireguardian-keys/keys.env` was checked (empty; no external API keys are required for this benchmark).  
**Frozen Asset Anchors (Strict Zero-Diff Immutability vs. `6f95d40` / `8b047d6`):** `src/pass4.py`, `src/pass4_memory.py`, `src/pass4_v3.py`, `src/ctm_traffic.py`, `src/hazard_interface.py`, `src/dynamic_router.py`, `src/corridor_lift_router.py`, `src/exp16_reachability_and_traffic_shift.py`, `src/exp17_dual_map_coupling.py`, `research/evacuation_evidence/*`, `data_cache/`, `results/`, `results_exp6/` through `results_exp17/`.

> **Mandatory Scientific Framing & Counterfactual Scope Statement:** All leave-by times, compression ratios, multi-shelter time-expanded flow bounds, hydrodynamic Cell Transmission Model (CTM) queues, shelter arrival rates, residential side-street rat-running and exposure metrics, mid-corridor fire-cut recovery counts, assisted-rescue pickups, and 3-regime vulnerability classifications in Experiment 18 are strictly **model outputs on reconstructed fire timing in simulated scenarios**. They evaluate algorithmic and environmental-infrastructure trade-offs and are never claims about real-world outcomes or lives saved for real people. Terminology strictly follows Section 2.2 of `PROJECT_MASTER_CONTEXT.md`: roads are "blocked" (never "closed" or "cut off"), safe periods are "time intervals" (not "windows"), deadlines are "leave-by" times, margins are "safety buffers", uncertain or congestion-activated escalations require "human review", and fire footprints are "burned area".

---

## 1. Scientific Mission

Experiment 18 is the final algorithmic and cartographic capstone prior to GIScience 2027 manuscript preparation (*"GeoAI and Multi-Sensing for a Sustainable Future"*). It addresses two linked objectives:

1. **Resolve the four residual structural gaps identified in Experiment 17 (`EXP17_DUAL_MAP_REPORT.md` Section 7)** through a strict factor-by-factor additive ablation (`C0 -> C1 -> C2 -> C3 -> C4_AMR`) evaluated on identical-physics uncontracted `Ref_Full` CTM replay (zero self-scoring) across all **10 historical wildfires** (7 unified Exp 13 fires under `historical_oracle` and `pass4_geo_m03`, plus 3 external Exp 14/15 California PeMS detector fires spanning `64/64` matched 5-minute stations under locked `A3`), selecting the single sharpest Pareto-optimal architecture and dropping any component that does not earn its complexity.
2. **Synthesize Experiments 16, 17, and 18 into 3-Regime Environmental Escape-Margin Cartography** by combining exact 1-second implicit free-flow reachability (`L_free`), contracted joint multi-shelter Dinic time-expanded flow (`L_flow`), and the winning sharpened dual-map hydrodynamic CTM solver (`L_CTM_dual`) across all `1,712` feasible communities/origins spanning 3 biomes (Temperate Mountain Pine in South Korea, Chaparral/Timber Foothill Canyons in California, and Tropical Coastal Dry Grassland in Maui).

---

## 2. Pre-Registered Factorial Ablation (`C0` -> `C1` -> `C2` -> `C3` -> `C4_AMR`)

All configurations use identical `G_detail`, identical locked Exp 13 `RouterConfig` (`lag_safety_buffer_s = 1800.0`, `gate_hold_horizon_s = 300.0`, `gate_prob_threshold = 0.90`, `n_dispersion_batches = 6`, zero per-fire parameter tuning), and identical causal `EdgeHazardState` streams. Every arm's routes are expanded onto the **exact same master uncontracted `Ref_Full` CTM network** spanning the union of all edges touched by `Ref_Full`, `Arm_B`, and `C0..C4_AMR`.

### 2.1 Additive Configurations

1. **`C0` (`Arm_C_Conditional_Hybrid` — Exp 17 Baseline):**
   - Static `t = 0` topological shared trunk (`_discover_topological_shared_trunk`), 1-hop fire-gated Macro-Shortcut unlocking (`_arm_c_unlocked_shortcuts`), standard `DualMapDynamicRouter`.
2. **`C1` (`C0` + Multi-Epoch Post-Burn Backup Trunk Union & Off-Trunk Shelter Connectors):**
   - Extends `E_trunk^{(0)}` with a deterministic, zero-per-fire-tuning **multi-epoch post-burn backup trunk union**:
     - Select `K_epoch = 4` causal fire-blocking epochs `{tau_1, ..., tau_4}` from the quantiles (`0.25, 0.50, 0.75, 0.90`) of finite trunk-blocking times `0 < B[e] < H` on `E_trunk^{(0)}` (falling back to `{0.25H, 0.50H, 0.75H, 0.90H}` when fewer than 4 distinct trunk blocking times exist).
     - At each epoch `tau_k`, compute the arterial-preferring post-burn escape tree on `G_detail` over edges open at `tau_k` (`B[e] > tau_k`, `VBlock[u] > tau_k`). For every origin `o` that remains shelter-reachable on `G_detail` at `tau_k` yet is severed from shelters on the current `E_trunk` at `tau_k`, union the surviving post-burn backup path's non-residential backbone (plus minimal shelter-access connector edges if needed to keep `o` connected on `E_trunk` at `tau_k`, and bidirectional non-residential reverse edges) into `E_trunk`.
     - **Off-trunk shelter-feeder connectors:** For discrete shelter sets (`|sh_list| <= 32`) or any shelter that serves as the nearest unburned shelter to at least one origin at `t = 0` or any epoch `tau_k`, attach its shortest arterial-preferring connector from `V_trunk` into `E_trunk` so off-trunk shelters (e.g., Palisades' 5 off-trunk shelters) remain active on `G_traffic` without pulling in unused perimeter tracks (e.g., Camp Fire's 322 boundary nodes).
   - *Target check:* Eliminate Uljin's `481.7 min` (`10`-origin) post-burn backup-highway conservative tail (`p95 < 5 min`) and recover Palisades' off-trunk shelter joint TE flow ratio while adding `< 3%–5%` extra edges to `G_traffic`.
3. **`C2` (`C1` + Multi-Hop Connected-Component Shortcut Unlocking):**
   - Replaces `Arm_C`'s 1-hop `trunk_reach[v]` test with an exact **`O(|V_t| + |E_t|)` (`< 0.5 ms`) iterative connected-component reachability closure**:
     - Initialize `reach` as the set of `G_traffic` nodes able to reach `shelters_traffic` on currently open trunk-only edges (`~trunk_blk`).
     - Iteratively unlock every unblocked candidate Macro-Shortcut `(u_t -> v_t)` with `(not reach[u_t]) and reach[v_t]` and expand `reach` backward over open trunk edges from newly unlocked `u_t` until convergence.
   - *Target check:* Reduce Uiseong's `59` 2-hop mid-corridor fire-cut false disconnections to **`0 / 55,514` (`100.0%` recovery across all `175` controlled cuts at both `t_cut = 0 s` and `t_cut = 1800 s`)** with **`0` extra unlocked shortcuts / `0` extra rat-running** when trunks are intact.
4. **`C3` (`C2` + Dual Fire-OR-Severe-Canyon-Bottleneck Gate with Lag-Buffered `M03` Confirmation — `Arm_C+`):**
   - Universal topological and physical gate (zero per-fire tuning) unlocking pre-vetted Macro-Shortcuts when **either**:
     - **(a) Confirmed Fire Severance (with 2-Tick Halo Persistence):**
       - Immediate (`0`-tick lag) multi-hop connected-component reachability unlock whenever a portal loses all confirmed-open trunk paths to shelters (preserving `100%` cut safety), **OR**
       - Persistent bridged-trunk fire blockage: at least one edge on `bridged_trunk_edges` has been fire-blocked (`B_traffic <= t_eval` or `hard_fire_overlap` or confirmed `p_passable_civ < block_threshold` with `not coarse_uncertainty_only`) for `>= 2` consecutive routing ticks (or static-horizon blocked when `t_eval is None`), preventing coarse `2 km` `M03 S2` single-tick halo false unlocks, while requiring the shortcut itself to be fire-clear (`p_civ >= avoid_threshold` when `t_eval` live, or unblocked in static mode).
     - **(b) Single-Spine Canyon Congestion Collapse (Escalating to `human review`):**
       - Sub-basin exit bottleneck holds: `n_viable_corridors <= 2` **OR** aggregate viable exit-corridor capacity over the remaining mobilization/evacuation clearance interval is below remaining demand (`viable_cap_to_rem_demand < 1.0`), **AND**
       - Sustained upstream/bridged trunk CTM slowdown exceeds critical jam threshold (`max/mean live_traffic_mult >= 2.5x` free-flow on `bridged_trunk_edges` for `>= 2` consecutive ticks, or `>= 3.5x` immediate severe jam on a fire-threatened spine), **AND**
       - Active fire-entrapment pressure on the jammed spine (bridged trunk or its containing corridor has finite causal blocking ETA `t_blk_est` within the evacuation clearance lookahead `<= t_eval + 7200 s` or the shortcut exits a fire-threatened ridge pocket whose `p_from` has a threatened trunk exit) while the shortcut itself is fire-clear (`p_civ >= avoid_threshold`, `t_blk_sc > t_blk_trunk` or unburned) and meets collector/connector capacity grade (`min_cut_cap_vps >= 0.24` vps, excluding narrow `service`/`track`/`path` dead-end alleys on multi-corridor urban grids).
       - Whenever Condition (b) unlocks any shortcut, set `requires_human_review = True` and log `congestion_unlock_ticks`.
   - *Target check:* Recover Camp Fire's single-spine Oracle `S3` arrival rate toward `Arm_B` / `Ref_Full` (`~88%–90%` vs. `75.2%` in `C0`) while suppressing Camp Fire `M03 S2` halo rat-running (`774.5 veh-h` in `C0`) and preserving `Arm_C`'s `90%–97%` residential rat-running reduction across Urban Grids (`Eaton`, `Lahaina`, `Gangneung`), `Palisades`, and Rural Valleys (`Uiseong`, `Uljin`).
5. **`C4_AMR` (`C3` + Spatial Adaptive Mesh Refinement across 3 Concurrent Zones on One Map — `AMR-Graph` + `AMR-CTM`):**
   - Dynamically partitions the unified road network at each CTM and routing step into three coupled spatial regimes:
     - **Zone 1 (Threat-Front & Pickup Interiors):** Full `100%`-street `G_detail` implicit `1-s` virtual-shelter reachability + door-to-door `S4` HiGHS TD-MILP rescue van routing.
     - **Zone 2 (Active Queue / Merge Bottlenecks on `G_traffic` / `Ref_Full`):** Full `10-s` hydrodynamic Daganzo CTM spillback executed strictly on active cells (`n > 0`, active cohort/background entry cells, and immediate downstream neighbors receiving nonzero sending flow).
     - **Zone 3 (Dormant / Zero-Flow Outer Super-Arcs):** Analytical free-flow bypass (`S = 0`, `mult = 1.0`, zero exposure) on empty outer cells (`n == 0` and zero active upstream inflow), waking cells automatically the exact 10-second step flow enters.
   - *Target check:* Preserve **exact** CTM mass conservation (`< 1e-12`) and **`< 1e-9` numerical drift** (arrival, entrapment, queue, and FIFO travel-time parity) vs. dense `C3` while measuring wall-clock CTM + coupled routing speedup and recording the 3-zone spatial snapshot at peak evacuation.

### 2.2 Pre-Registered 5-Metric Pareto Scorecard & Objective Model Selection

Compare `C0`, `C1`, `C2`, `C3`, `C4_AMR`, `Arm_B`, and `Ref_Full` across:
1. **`M1` (`Ref_Full` `S3` Clearance):** 7-fire mean `S3` arrival rate & Camp Fire single-spine `S3` arrival (Oracle & `M03`) + `S4` door-to-door MILP rescues (`F = 4`).
2. **`M2` (Residential Rat-Running & Hazard Exposure):** Pooled `S2`/`S3` shortcut rat-running (`veh-h`), non-single-spine rat-running reduction vs. `Arm_B`, and Camp `M03 S2` halo rat-running.
3. **`M3` (Leave-By Fidelity & Conservatism):** `0` unsafe overestimates across all 10 fires (`G1`), Uljin 24h p95 leave-by deviation, Palisades off-trunk shelter joint TE flow ratio, and extra `G_traffic` edge overhead (`%`).
4. **`M4` (`175`-Cut Resilience):** False origin disconnections across all `175` controlled mid-corridor cuts (`t_cut = 0 s` and `1800 s`, `55,514` reachable origin-cut checks).
5. **`M5` (1-Core Live Speed & AMR Speedup):** Contention-free 1-core (`OMP_NUM_THREADS=1`, 5 repeats) coupled update latency (`< 100 ms` Gate `G2`, target `< 30 ms` median) + `AMR-CTM` wall-clock speedup and numerical drift (`< 1e-9`).

**Pruning Rule:** Any sub-step `C1..C4` that fails to strictly improve the Pareto frontier or violates a hard gate is dropped from the selected sharpened winner and documented transparently.

---

## 3. Pillar 3: Multi-Model Diagnostic Bracket & 3-Regime Cartography

Using the winning sharpened architecture + Exp 16's contracted joint multi-shelter Dinic flow (`L_flow`, verified via `scripts/run_exp16_verify_certificate.py`) + exact 1-second implicit free-flow reachability (`L_free`), run the **3-Model Diagnostic Bracket** across all 7 unified fires spanning 3 biomes:
- **Temperate Mountain Pine (South Korea):** `uiseong_yeongdeok_2025`, `uljin_samcheok_2022`, `gangneung_2023`
- **Chaparral / Timber Foothill Canyons (California):** `camp_fire_2018`, `palisades_2025`, `eaton_2025`
- **Tropical Coastal Dry Grassland (Maui):** `lahaina_2023`

For every feasible community/origin (`L_free(o) >= 0`, `1,712` origins across the 7 fires):
- Compute `L_free(o)` (exact `1-s` implicit backward reachability on `G_detail`),
- Compute `L_flow(o)` (Exp 16 contracted `G_deg2_pruned` joint multi-shelter Dinic lexicographic min-cut peeling at `dt = 60 s`, plus per-origin controlling bottleneck road),
- Compute `L_CTM_dual(o) = min(L_CTM_base(o), L_CTM_sync(o))` via the winning dual-map solver (`solve_dual_map_leave_by` on `d_td_civ` from baseline `S3` and deadline-synchronized `S3_L_flow` physical `Ref_Full` replays, reporting both `L_CTM_base` and `L_CTM_sync` transparently in the CSV).
- Define:
  - $\Delta_{\text{throat}}(o) = \max(0, L_{\text{free}}(o) - L_{\text{flow}}(o))$
  - $\Delta_{\text{spill}}(o) = \max(0, L_{\text{flow}}(o) - \max(0, L_{\text{CTM,dual}}(o)))$ (if `L_CTM_dual(o) >= 0`, or full `L_flow(o)` if CTM spillback renders a flow-feasible origin infeasible)
- Classify every feasible origin into **3 mutually exclusive, collectively exhaustive vulnerability regimes**:
  1. **Regime III — Queue-Spillback & Merge-Gridlock Limited:** `(L_flow - L_CTM_dual) > max(15 min, L_free - L_flow)` (or `L_CTM_dual < 0` with `L_flow >= 15 min`), OR combined shift `(L_free - min(L_flow, L_CTM_dual)) >= 15 min` with $\Delta_{\text{spill}} > \Delta_{\text{throat}}$ -> mitigated by `S3` corridor dispersal & `Arm_C+` dynamic gating.
  2. **Regime II — Corridor-Throat Capacity Limited:** Not Regime III, AND `(L_free - L_flow) >= 15 min` (or combined shift `>= 15 min` with $\Delta_{\text{throat}} \ge \Delta_{\text{spill}}$) -> mitigated by contraflow & staggered zone lead times.
  3. **Regime I — Fire-Front / Topographic-Standoff Limited:** Combined traffic shift `< 15 min` (fire/smoke blocks the road before traffic queues dominate) -> mitigated by early `M03` multi-sensor warning & roadside fuel thinning.

---

## 4. Hard Verification Gates (`G1`, `G2`, `G3`)

| Gate | Requirement | Pass Criterion |
| :--- | :--- | :--- |
| **`G1` (Exactness, Conservation & Zero Unsafe Overestimates)** | FIFO strictness, CTM mass conservation, AMR parity, vehicle monotonicity, van rescue safety, and conservative leave-by bound. | `0` FIFO violations (`CIV`/`VAN`); `Ref_Full` CTM replay mass conservation error `< 1e-12` (evacuee & background); `AMR-CTM` vs. dense `C3` arrival/mass/queue drift `< 1e-9`; `0` `CIV <= VAN <= ENG` violations; `0` van entrapments (`100%` edge-certified MILP); `0` unsafe late-departure overestimates (`L_dual(v) <= L_full(v)`) across all 10 fires, 175 cuts, and randomized fuzz graphs. |
| **`G2` (1-Core Live Speed)** | Contention-free 1-core (`OMP_NUM_THREADS=1`, 5 repeats) coupled routing + leave-by update across all 7 fires. | `< 100 ms` across all 7 fires (`< 30 ms` median target). |
| **`G3` (Clean Isolation & Pytest Suite)** | Full Exp 18 unit/invariant/fuzz tests + regression suite + frozen-path immutability. | `100%` pass in `tests/test_exp18_adaptive_multiepoch.py` + Exp 17 & core regression checks; AST Layer 3 purity; `git diff 6f95d40` across all frozen paths strictly empty. |

---

## 5. Pre-Registered Deliverables

1. `results_exp18/PROTOCOL_EXP18_CAPSTONE.md` (this file, committed first)
2. `src/exp18_adaptive_multiepoch_synthesis.py`, `scripts/run_exp18_*.py`, `tests/test_exp18_adaptive_multiepoch.py`
3. `results_exp18/ablation_10fire_summary.json`, `results_exp18/vulnerability_regimes_1712_origins.csv`
4. `results_exp18/figures/fig1_escape_margin_shrinkage_maps.(png|pdf)`, `fig2_three_biome_vulnerability_regimes.(png|pdf)`, `fig3_exp18_ablation_pareto.(png|pdf)`, `fig4_amr_spatial_zones_and_latency.(png|pdf)` (`300 DPI` PNG + vector PDF)
5. `results_exp18/EXP18_CAPSTONE_REPORT.md`
6. `context/runs/<timestamp>_antigravity_exp18-adaptive-multiepoch-cartography.md`, updated `context/IDEAS_AND_TRIALS.md` & `context/FRAMEWORK_STATE.json`, and synced index via `python3 scripts/sync_context.py`.
