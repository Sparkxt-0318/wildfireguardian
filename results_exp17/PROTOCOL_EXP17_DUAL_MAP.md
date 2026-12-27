# Experiment 17 Pre-Registered Protocol: Dual-Map Multi-Resolution Evacuation Architecture (`G_detail` Coupled to `G_traffic` via Gateway Portals)

**Branch:** `exp17-dual-map-gateway-portal-ablation` (branched off `exp6-pass4-and-certbind` at `11e4212`)  
**Status:** Pre-registered and frozen PRIOR to full multi-fire benchmark execution  
**Author:** Siyeong Park  
**Data Provenance Note:** `/Users/jp/Desktop/wildfire` was not reachable on this host; all benchmarks use strictly read-only cached repository datasets (`data_cache/`, `data_exp9/`, `data_exp13/`, `data_exp14/`, `data_exp15/`, `results_sat_ablation/`, and sibling read-only forecast caches) loaded through the unified Experiment 13 and Experiment 14/15 loaders without modifying any frozen data or code. `/Users/jp/wildfireguardian-keys/keys.env` was checked and no external API keys are required for this benchmark.  
**Frozen Asset Anchors (Zero Diffs Required vs. `11e4212`):** `src/pass4.py`, `src/pass4_memory.py`, `src/pass4_v3.py`, `src/ctm_traffic.py`, `src/hazard_interface.py`, `src/dynamic_router.py`, `src/corridor_lift_router.py`, `research/evacuation_evidence/*`, `data_cache/`, `results/`, `results_exp6/` through `results_exp16/`.

> **Mandatory Scientific Framing & Counterfactual Scope Statement:** All leave-by times, compression ratios, multi-shelter time-expanded flow bounds, hydrodynamic Cell Transmission Model (CTM) queue and arrival metrics, mid-corridor fire-cut resilience counts, residential side-street exposure figures, assisted-rescue pickup totals, and empirical detector hindcasts reported in Experiment 17 are strictly **model outputs on reconstructed fire timing in simulated scenarios**. They evaluate algorithmic and modeling trade-offs and are never claims about real-world outcomes or lives saved for real people. Terminology strictly follows Section 2.2 of `PROJECT_MASTER_CONTEXT.md`: roads are "blocked", safe periods are "time intervals", deadlines are "leave-by" times, margins are "safety buffers", uncertain escalations require "human review", and fire footprints are "burned area".

---

## 1. Scientific Question & Operational Hypothesis

Following the 22 December 2026 consultation with Prof. Steffen Borgwardt (CU Denver) and Experiment 16's lossless contraction results, Experiment 17 tests whether wildfire evacuation spatial representation can be cleanly decoupled into **two bidirectionally coupled maps**:

1. **Fine Routing & Rescue Map (`G_detail`):** Retains `100%` of directed OSM edges, turn restrictions (`forbidden`), local fire-blocking time intervals (`B`, `VBlock`), shelter admission time intervals (`A`, `AN`), and door-to-door assisted-rescue pickup locations.
2. **Macroscopic Traffic Skeleton (`G_traffic`):** An ultra-compact contracted skeleton linked to `G_detail` through **Neighborhood Gateway Portals `{p}`** (boundary intersections where single-community residential pockets meet the shared escape skeleton) where congestion, hydrodynamic CTM queue spillback, dispersed routing, and joint multi-shelter time-expanded flows are solved.

**Core Research Question:** Across urban grids, WUI canyon bottlenecks, and rural mountain valleys, **which `G_traffic` construction is superior in general**: naive GIS road-class filtering (`Arm_0_OSM_Tag`), pure shared-trunk portals with zero residential cut-throughs (`Arm_A_Pure_Trunk`), shared trunk plus min-cut-capacitated residential macro-shortcuts (`Arm_B_Macro_Shortcuts`), or fire-gated conditional hybrid bypasses (`Arm_C_Conditional_Hybrid`)?

---

## 2. Bidirectional 3-Step Dual-Map Coupling Loop

Keep `G_detail` strictly identical across all arms. Link `G_detail` and `G_traffic` through Gateway Portals `{p}` via a deterministic 3-step loop executed at each routing tick:

1. **Step 1 — Upward Aggregation (`G_detail -> G_traffic`):**
   - Partition `G_detail \ E_trunk` into edge-connected **Neighborhood Pockets `{K_m}`** separated by trunk vertices `V_trunk`. Each pocket `K_m` touches `V_trunk` at its boundary Gateway Portals `P(K_m) subset V_trunk`.
   - For each origin `o in O`, identify its reachable Gateway Portals `P(o) subset P(K(o))` (or `{o}` if `o in V_trunk`), its exact/conservative internal egress time `tau_int(o, p)` and `tau_int_max(o)` on `G_detail[E(K(o))]`, and each portal's merge/metering capacity `q_portal(p)` (bounded by incident pocket boundary street capacities and downstream trunk saturation).
   - Aggregate active remaining origin vehicle demand upward to `{p}` for `G_traffic` traffic/flow evaluation.

2. **Step 2 — Traffic & Flow Solve (on `G_traffic`):**
   - Solve on compact degree-2-contracted `G_traffic`:
     - Exact implicit backward reachability under free-flow or fixed FIFO time-dependent travel times `d_td_traffic` -> exact latest safe portal-entry deadline `T_portal*(p)` and per-outgoing-edge turn-safe deadlines at every contracted node, interpolated losslessly in `O(|E_trunk|)` to every intermediate `u in V_trunk`.
     - Dynamic dispersed congestion routing (`S1`, `S2`, `S3`, `S4`, using the locked Exp 13 `RouterConfig`: `lag_safety_buffer_s = 1800.0`, `gate_hold_horizon_s = 300.0`, `gate_prob_threshold = 0.90`, `n_dispersion_batches = 6`, zero per-fire tuning) on `G_traffic`.
     - Joint all-shelters time-expanded max-flow / min-cut bound (Dinic max-flow with lexicographic minimax advance, matching Exp 16 conventions) on `G_traffic` vs. `G_detail`.

3. **Step 3 — Downward Virtual-Shelter Projection (`G_traffic -> G_detail`):**
   - Run exact implicit backward reachability on full `G_detail` treating Gateway Portals `{p}` (with per-incoming-edge turn-legal closing deadlines `A_virt(e_in) <= T_portal*(p)`) as **virtual shelters**, returning an exact street-level leave-by time `L_dual(v)` and optimal portal choice `p*(v)` for every node `v in G_detail`.
   - **Mathematical Conservatism Invariant (Theorem):** Because every super-edge `a` in `G_traffic` (both contracted homogeneous degree-2 trunk chains and residential Macro-Shortcuts) maps to an explicit turn-legal edge sequence `orig_edges(a)` in `G_detail` with `D_traffic(a, t) >= D_detail(orig_edges(a), t)` and exact chain-shifted earliest blocking onset `B_traffic[a] = min_k (B_detail[e_k] - sum_{r < k} D[e_r])` (and intermediate `VBlock` bounds, plus exact boundary forbidden-turn preservation), every route feasible in `G_detail -> {p} -> G_traffic -> S` expands to a valid fire-safe, turn-legal route in `G_detail`. Therefore:
     $$L_{\text{dual}}(v) \le L_{\text{full}}(v) \qquad \forall v \in V(G_{\text{detail}})$$
     holds with **0.0% unsafe late-departure overestimates** on both free-flow and fixed FIFO travel-time profiles across all four arms.

---

## 3. Head-to-Head `G_traffic` Variants (vs. Uncontracted `Ref_Full`)

All arms share the exact same `G_detail`, origin demands, shelter sets, locked Layer 3 `RouterConfig`, and causal `EdgeHazardState` streams:

| Arm | Construction Rule | Residential Cut-Throughs | Contraction |
| :--- | :--- | :--- | :--- |
| **`Ref_Full`** | Uncontracted full `G_detail` (`100%` of directed edges and `SharedDynamicCTMNetwork` reference mesh). | Unrestricted (`G_detail`) | None (reference) |
| **`Arm_0_OSM_Tag`** | Naive GIS filter retaining only `edge_classes in {"motorway", "trunk", "primary", "secondary"}` (and shelters incident to those edges). | None | Homogeneous degree-2 chains |
| **`Arm_A_Pure_Trunk`** | Topological multi-origin shared escape skeleton: non-residential edges carrying flow from `>= 2` distinct origins across free-flow + spatial shelter-sector + arterial-preferring dispersed escape trees + enumerated exit corridors (+ monitored PeMS/background paths when active), plus bidirectional trunk counterparts and minimal cut-edges/bridges required so `100%` of shelter-reachable origins reach a shelter-connected trunk portal. Neighborhood interiors attach strictly as one-way portal injectors. | `0` shortcut arcs | Homogeneous degree-2 chains (preserving portals, shelters, depots, branch junctions, monitored edges) |
| **`Arm_B_Macro_Shortcuts`** | Identical trunk to `Arm_A_Pure_Trunk`, plus precomputed **Macro-Shortcut super-arcs `(p_i -> p_j)`** across multi-portal residential pockets (`|P(K_m)| >= 2`, bridging distinct trunk segments / cut trunk super-edges, capped at up to `k_sc = 3` nearest distinct cross-segment portals per representative portal + direct cross-trunk residential connectors). Each super-arc carries exact shortest internal travel time `D_sc`, saturation capacity strictly capped by the **exact directed internal street min-cut capacity `q_ij`** on `G_detail[E(K_m)]` (Dinic max-flow), and exact conservative chain-shifted blocking time `B_sc` (and dynamic `min` hazard passability along `edges_sc`). | Always open (min-cut capped) | Homogeneous degree-2 chains on trunk + super-arcs |
| **`Arm_C_Conditional_Hybrid`** | Identical graph topology to `Arm_B_Macro_Shortcuts`, but **fire-gated**: during normal and purely congested operations, all Macro-Shortcut super-arcs remain locked (routing identically to `Arm_A_Pure_Trunk`, zero arterial rat-running). A pocket's Macro-Shortcut `(p_i -> p_j)` **dynamically unlocks if and only if** (1) at least one edge on its bridged main `G_traffic` trunk path `P_trunk(p_i, p_j)` becomes fire-blocked (`t >= B[e]` or confirmed `p_passable_civ < 0.50` / `hard_fire_overlap`) OR portal `p_i` loses trunk shelter reachability while `p_j` remains reachable, AND (2) the shortcut itself is unblocked. | Fire-gated emergency bypass only | Same as `Arm_B` |

---

## 4. Benchmark Corpus & Four Objective Evaluation Axes

### 4.1 Evaluation Corpus (10 Historical Wildfires)
- **All 7 Unified Exp 13 Fires** across 3 biomes and 3 road-network topologies, evaluated under **both** `HistoricalOracleAdapter` (`historical_oracle`) and geostationary/satellite tier (`pass4_geo_m03`):
  1. `camp_fire_2018` (CA, WUI canyon / ridge bottleneck, `32,722 E`)
  2. `palisades_2025` (CA, coastal WUI canyon / grid, `34,433 E`)
  3. `eaton_2025` (CA, suburban urban grid + foothill WUI, `35,395 E`)
  4. `lahaina_2023` (HI, compact coastal bottleneck grid, `7,878 E`)
  5. `uiseong_yeongdeok_2025` (KR, rural mountain valley, `43,826 E`)
  6. `uljin_samcheok_2022` (KR, coastal mountain highway valley, `3,655 E`)
  7. `gangneung_2023` (KR, compact coastal pine / urban WUI, `3,033 E`)
- **All 3 External Exp 14/15 California PeMS Detector Fires** (`64` matched 5-minute Caltrans PeMS stations under locked Exp 15 `A3_full_physical_hindcast` — LOFO wildfire FD + pre-fire routine background flow + staggered historical zone waves convolved with Carr 2018 departure kernel):
  8. `kincade_2019` (`13,684 E`, `23` PeMS stations)
  9. `glass_2020` (`13,336 E`, `23` PeMS stations)
  10. `silverado_2020` (`25,036 E`, `18` PeMS stations)

### 4.2 Four Pre-Registered Evaluation Axes
1. **Axis 1 — Compression & Single-Core Live Speed (`OMP_NUM_THREADS=1`, Contention-Free, 5 Repeats):**
   - Node, edge, and CTM-cell compression ratios (`|V_traffic|/|V_detail|`, `|E_traffic|/|E_detail|`, `|C_traffic|/|C_full|`).
   - Full coupled update latency (`Upward Aggregation + G_traffic Routing/Reachability + Downward G_detail Virtual-Shelter Projection`) median / p95 / max across all 7 fires (target `< 50 ms` median, hard Gate G2 `< 100 ms`).
   - Joint multi-shelter time-expanded Dinic max-flow runtime speedup on `G_traffic` (`Arm_A`, `Arm_B`) vs. full `G_detail` (at matched `dt = 60 s` / `H = 7,200 s` or snapshot horizon).
2. **Axis 2 — Leave-By Fidelity & Strict Conservatism Invariant:**
   - Per-origin leave-by `L_dual(v)` vs. exact full-network `L_full(v)` on BOTH free-flow (`D_free`) and fixed congested FIFO travel-time profiles (`d_td_ref`): report median, p95, and max absolute deviation (minutes), disconnected-origin counts, and verify **0.0% unsafe late-departure overestimates (`L_dual(v) <= L_full(v)`)** across all origins and all 4 arms.
3. **Axis 3 — Mid-Corridor Fire-Cut Resilience & Residential Rat-Running Audit:**
   - **Controlled Mid-Corridor Arterial Cut Sweep:** Across all 7 fires, block up to `25` high-demand trunk segments bridging multi-portal pockets (both at `t_cut = 0` and mid-evacuation `t_cut = 1800 s`) while keeping adjacent residential pocket streets unburned. Measure **false origin disconnections** (reachable in `Ref_Full` yet severed in `Arm_X`), severed vehicle demand, and recovery percentage of `Arm_B` and `Arm_C` over `Arm_A` and `Arm_0`.
   - **Residential Side-Street Rat-Running Audit:** Under identical-physics `Ref_Full` CTM replay (`S2` and `S3`), quantify through-traffic `veh-hours`, hazard-weighted exposure (`p_civ < 0.70`), high-risk exposure (`p_civ < 0.50` or burned), and stranded vehicles inside narrow residential shortcut streets in `Arm_B` vs. `Arm_A` and `Arm_C`.
4. **Axis 4 — Identical-Physics Full-Network CTM Replay (`Ref_Full`) & 64-Station PeMS Hindcast (ZERO Self-Scoring!):**
   - **No Self-Scoring Fairness Rule:** Project every arm's (`Arm_0`, `Arm_A`, `Arm_B`, `Arm_C`) dynamic cohort routes back onto the **exact same uncontracted physical `Ref_Full` CTM network** (expanding every trunk super-edge and every residential Macro-Shortcut into its exact underlying physical `G_detail` street edges!). Unroutable severed cohorts remain explicitly accounted for in origin buffers (zero hidden fallback masking, exact mass conservation `< 1e-12`).
   - Compare across `S1`, `S2`, `S3`, `S4` (both `historical_oracle` and `pass4_geo_m03`): horizon shelter arrival rate, peak network queue, simulated entrapped vehicles, residential side-street exposure, and **`S4` Exact HiGHS TD-MILP assisted-rescue pickups (`F = 4`, `C_van = 8`, `tau_load = 600 s`)** routed door-to-door on full `G_detail` using congested trunk times and certified edge-by-edge via `verify_td_trips_valid` (zero van entrapments).
   - Replay `Ref_Full` and all 4 arms on the 3 external California PeMS fires under locked Exp 15 `A3` (all `64/64` matched stations unfiltered, zero cherry-picking) and compare directional flow-share MAE, speed RMSE (all 64 stations and 46 3-lane US-101 stations), flow Spearman, and fixed-FF congestion onset error.
   - Synthesize an objective, data-backed **Winner Verdict Matrix** answering which `G_traffic` variant (`Arm_A`, `Arm_B`, or `Arm_C`) is superior in general and by road-network topology (Urban Grid vs. WUI Canyon vs. Rural Mountain Valley).

---

## 5. Hard Verification Gates (`G1`, `G2`, `G3`)

| Gate | Requirement | Pass Criterion |
| :--- | :--- | :--- |
| **`G1` (Exactness, Conservation & Zero Unsafe Overestimates)** | Exact FIFO, CTM mass conservation, vehicle monotonicity, van rescue safety, and conservative portal leave-by bound. | `0` FIFO violations (`CIV` & `VAN`); CTM replay mass conservation error `< 1e-12` (evacuee & background); `0` `CIV <= VAN <= ENG` monotonicity violations; `0` van entrapments on `G_detail` (`100%` `verify_td_trips_valid`); `100.0%` (`0` violations) of `L_dual_cons(v) <= L_full(v)` on free-flow and fixed FIFO profiles across all fires and arms. |
| **`G2` (Single-Core Live Latency)** | Contention-free 1-core (`OMP_NUM_THREADS=1`) coupled `G_traffic <-> G_detail` routing update latency across all 7 fires. | `< 0.10 s` (`100 ms`) across all 7 fires (targeting `< 0.05 s` / `50 ms` median). |
| **`G3` (Clean Isolation & Regression Tests)** | Full unit & invariant test suite + strict frozen-path immutability. | `100%` pass in `tests/test_exp17_dual_map_coupling.py` + existing regression checks; `git diff 11e4212 -- <all_frozen_paths>` strictly empty. |

---

## 6. Pre-Registered Deliverables
1. `results_exp17/PROTOCOL_EXP17_DUAL_MAP.md` (this file, committed prior to full benchmark execution)
2. `src/exp17_dual_map_coupling.py`, `scripts/run_exp17_*.py`, `tests/test_exp17_dual_map_coupling.py`
3. `results_exp17/dual_map_7fire_summary.json`, `results_exp17/pems_3fire_dual_map_hindcast.json`, `results_exp17/midtown_cut_resilience_audit.json`
4. `results_exp17/figures/` (publication-grade 300-DPI PNG figures)
5. `results_exp17/EXP17_DUAL_MAP_REPORT.md` (complete 4-arm comparison tables, topology-by-topology Winner Verdict Matrix, honest failure modes)
6. `context/runs/<timestamp>_antigravity_exp17-dual-map-gateway-portal.md`, updated `context/IDEAS_AND_TRIALS.md` & `context/FRAMEWORK_STATE.json`, and synced index via `python3 scripts/sync_context.py`.
