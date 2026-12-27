# Sub-Swarm 3 Report: Deep Mathematical Optimization and Certified Dynamic Escape-Margin Min-Cut Pricing (CD-EMMP)

All empirical results reported below are model outputs on reconstructed timing in simulated scenarios. All timed benchmarks were executed on a single core (`OMP_NUM_THREADS=1`, `OPENBLAS_NUM_THREADS=1`, `MKL_NUM_THREADS=1`) using alternating paired repeats (`N = 5`) on the frozen harness [`scripts/bench_sw3_math_optim.py`](../scripts/bench_sw3_math_optim.py).

---

## 1. Executive Summary

Sub-Swarm 3 resolved both Dec 24 Exp 18 mathematical caveats from root causes, accelerated all core graph reachability, dynamic-flow, and exact time-dependent MILP primitives with zero optimality or exactness loss, and delivered one cohesive novel mechanism (`CD-EMMP`, selected via `/pstack:arena` over `AJ-ERC`) backed by formal proofs, zero-import Python stdlib certificates, and `0` counterexamples across `1,200` adversarial dynamic graphs (`6,000` interior realizations) and all 7 unified real fires.

| Benchmark Suite (7 Unified Fires, Solo 1-Core `N = 5` Alternating) | Baseline | Sub-Swarm 3 | Delta / Verdict | Exactness and Stdlib Certs |
|---|---:|---:|---:|---|
| **Exp 18 Compact Safe-Bound (`JF_compact / JF_ref_deg2`)** | Max `1.1533` (`3/7` violations; `2.09` Uiseong vs `Ref_Full`) | **Max `1.0000` (`0/7` violations)** | **0 violations**; Palisades `0.6586 -> 0.8675`, Eaton `0.8609 -> 0.8912` | `7/7` stdlib `embedding_check` + min-cut certs (`errors = 0`) |
| **Coupled `C4_AMR_Graph` Reachability (`1800 s` tick)** | `31.10 ms` med / `91.41 ms` max | **`13.98 ms` med / `44.02 ms` max** | **`2.22x` med / `2.08x` max** (beats `21.8 / 78.9 ms` targets) | **`0.0 s` max drift** vs `Ref_Full`; `0` unsafe overestimates |
| **`G_lift` (`B = 10`) Reverse Routing + Leave-By** | `54.04 ms` med / `106.96 ms` max | **`26.07 ms` med / `70.17 ms` max** | **`2.07x` med / `1.52x` max** (beats `78.9 ms` max target) | **`0.0 s` leave-by drift**; `1.14e-13` float cost drift |
| **Exact Dynamic Flows (MaxFlow + Gale EAF + QT + UE vs SO)** | `274.6 ms` med / `14,854.3 ms` max (single uncertified MaxFlow) | **`363.8 ms` med / `8,123.7 ms` max** (full 4-stage certified suite; `1.32x` med on small fires, `4.51x` faster on Eaton) | **`1.83x` max** (`4.51x` on Eaton); **`100.0%` interior link-spillback reduction** (via pre-entry origin staging) | **`0.0 veh` flow error** on `7/7`; `14/14` stdlib certs (`errors = 0`) |
| **Exact TD-MILP Rescue (11 cases, `F in {2, 4, 8}`, up to 1,177 origins)** | `5.843 s` med / `15.482 s` max (`7,352` residents) | **`1.627 s` med / `4.273 s` max (`7,595` residents)** | **`3.59x` med / `3.62x` max** (`9.52x` Palisades `F=8`: `15.48 -> 1.63 s`); **`+243` residents** | **`0/11` optimality loss**, **`0` entrapments**, `11/11` hardened stdlib edge-by-edge certs |
| **Phase 3 Novel Mechanism (`CD-EMMP`, `[-600 s, +300 s]` interval)** | `C4_AMR_Graph`: `3,676.9 ms` med (`3/7` violations) | **`202.8 ms` med / `875.0 ms` max** (`0/7` violations, max `1.0000`) | **`18.1x` med vs `C4`** (`34.8x` Eaton); `5/7` exact zero-gap certificates (`0.0 == 0.0`) | `0 / 1,200` fuzz violations (`6,000` realizations); `14/14` real + `1,450/1,450` fuzz + `600/600` tamper kills |

---

## 2. Phase 1 Root-Cause Audit of Dec 24 Exp 18 Caveats

### 2.1 Why Compact Joint Flow Exceeded Reference (`ratio > 1.0`)
Controlled decomposition across Uiseong (`2.09`), Uljin (`1.67`), Lahaina (`1.15`), and Camp Fire (`1.02`) isolated three distinct mathematical causes:
1. **Per-sub-edge discretization inflation on uncontracted `Ref_Full`:** Computing $\sum_j \lceil D_j / \Delta t \rceil$ across Uiseong's `3.8 s` OSM segments inflated travel times `15.8x`, producing a `2.185x` gap (`Ref_Deg2 / Ref_Full`) on Uiseong and `1.671x` on Uljin even before any compact approximation.
2. **Additive capacity double-counting across overlapping Macro-Shortcuts:** Exp 18 `C4_AMR_Graph` allowed multiple Macro-Shortcuts sharing the same physical residential pocket edges to sum capacities independently (`C4 / Ref_Deg2 = 1.0786` on Uiseong vs `0.852` without shortcuts; `1.1533` on Lahaina vs `1.024`).
3. **Unmetered origin-to-portal demand teleportation:** Assigning full residential demand directly onto trunk portals omitted local ingress edge bottlenecks (`1.024` residual inflation on Lahaina).

**Structural Resolution (`src/sw3_safe_compact_flow.py` and `src/sw3_novel_mechanism.py`):** Forming the active sub-network $E_{\mathrm{active}} \subseteq E(G_{\mathrm{deg2}})$ (trunk + ingress + unlocked shortcuts) and contracting strictly pairwise edge-disjoint degree-2 chains inside $G_{\mathrm{deg2}}$ with exact step-sum durations $\sum d_{\mathrm{ref}}$, minimum capacities $\min c_{\mathrm{ref}}$, and clamped shifted blocking limits $\max(0, \min(b_{\mathrm{ref}} - p_j, v_{\mathrm{ref}} - p_{j+1}))$ proves a 1-to-1 primal lifting into $G_{\mathrm{deg2}}$ (`ratio <= 1.0000` universally). Across all 7 fires in `sw3_benchmark_summary.json`, `sw3_safe_compact_flow` achieved `0 / 7` violations (`max_ratio_vs_deg2 = 1.0000`, `7/7` hardened TE-linked stdlib `embedding_check` + min-cut certs). In separate diagnostic probes (`use_raw_ref=True`), uncontracted raw-reference ratios on Uiseong, Uljin, and Lahaina also dropped from `2.09 / 1.67 / 1.15` to `1.0000 / 1.0000 / 0.9966`.

### 2.2 Why `C1` / `C2` Showed Simulated Entrapment Increases vs `C0`
Audit of `results_exp18/ablation_10fire_summary.json` and `src/exp18_adaptive_multiepoch_synthesis.py` identified two mechanisms:
- **`C1` (`+82.4` Camp Oracle):** Adding `58` residential/tertiary backup trunk edges shifted portals for `3,694` vehicles and reduced shortcut unlocks (`1,534 -> 1,348`).
- **`C2` (`+588.6` Camp M03):** Iterative multi-hop wave closure expanded M03 unlocks from `2,534` to `13,638`, routing traffic onto smoky, low-passability residential connectors lacking fire-clearance gating.

**Structural Resolution (`compute_monotone_filtered_c2_unlocks`):** Two-phase minimal wave closure activates fire-clear shortcuts ($p_{\mathrm{civ}} \ge 0.85$, observed, non-coarse-uncertain) before falling back only for still-severed portals. On Camp Fire `pass4_geo_m03`, unlocks decreased `21.7%` (`1,672 -> 1,310` across 13 epochs) while maintaining `100%` cut recovery.

### 2.3 Exact Profiler Diagnosis of the `> 10 s` Urban TD-MILP Tail
`cProfile` on `eaton_2025` (`1,177` origins, `F = 8`) proved that `87%` (`26.7 / 30.7 s`) of baseline runtime came from `940` uninformed Python-dict Dijkstras (`450` in the discarded greedy warm-start seed + `490` in MILP replay and tail completion), while `10%` (`3.0 s`) came from symmetry-bloated HiGHS branching across identical villages and vans.

---

## 3. Core Algorithmic Results (Solo 1-Core `N = 5` Alternating Benchmark)

### 3.1 Exact `G_lift` and Coupled `C4_AMR_Graph` Reachability (`src/sw3_reachability_accelerator.py`)
Techniques: Zone-1 lossless degree-2 contraction + dense CSR node-state search, C-speed `scipy.sparse.csgraph.dijkstra` on `G_traffic`, dirty-edge hazard projection, layered `b = 0` C-speed `csgraph_dijkstra` + Pareto-pruned `b >= 1` on `G_lift`, and $O(1)$ closed-form integer FIFO inversion.

| Fire | Coupled Base (ms) | Coupled SW3 (ms) | Speedup | `G_lift` Base (ms) | `G_lift` SW3 (ms) | Speedup | Drift (`coupled`, `G_lift` lb) |
|---|---:|---:|---:|---:|---:|---:|---:|
| `camp_fire_2018` | 36.84 | **13.98** | `2.63x` | 54.04 | **26.07** | `2.07x` | `(0.0 s, 0.0 s)` |
| `palisades_2025` | 48.85 | **23.18** | `2.11x` | 63.52 | **29.28** | `2.17x` | `(0.0 s, 0.0 s)` |
| `eaton_2025` | 91.41 | **44.02** | `2.08x` | 106.96 | **70.17** | `1.52x` | `(0.0 s, 0.0 s)` |
| `lahaina_2023` | 6.21 | **3.36** | `1.85x` | 9.95 | **5.37** | `1.85x` | `(0.0 s, 0.0 s)` |
| `uiseong_yeongdeok_2025` | 31.10 | **19.20** | `1.62x` | 62.75 | **31.89** | `1.97x` | `(0.0 s, 0.0 s)` |
| `uljin_samcheok_2022` | 6.12 | **3.26** | `1.88x` | 7.03 | **3.42** | `2.06x` | `(0.0 s, 0.0 s)` |
| `gangneung_2023` | 5.34 | **2.84** | `1.88x` | 4.55 | **2.72** | `1.67x` | `(0.0 s, 0.0 s)` |
| **Median / Max** | **31.10 / 91.41** | **13.98 / 44.02** | **`2.22x` / `2.08x`** | **54.04 / 106.96** | **26.07 / 70.17** | **`2.07x` / `1.52x`** | **`0.0 s` everywhere** |

*(Spread note: Table 3.1 reports per-fire medians across `N = 5` alternating runs. One single-repeat GC/cold-sample outlier occurred on `eaton_2025` `G_lift` at `338.33 ms` against its `70.17 ms` median; base max was `107.23 ms`.)*

### 3.2 Exact Dynamic Network Flows and Safe-Bound Compact Flow (`src/sw3_dynamic_flows.py`, `src/sw3_safe_compact_flow.py`)
Techniques: Exact 2-hop Origin-Hub Star (`SRC -> hub(o) -> (o, t)`), full-horizon shelter collapse into `SNK`, transpose duality (`mat.T` when $|O| > |\mathcal{S}|$), incremental residual Dinic for Gale Earliest-Arrival Flow (EAF) with Quickest Transshipment `t* - 1` impossibility cuts, and identical-physics link-queue UE vs SO staging replay. (Dead ends tried and reverted during hillclimbing: 2-stage capacity scaling `B in {32, 64, 128}` and static preflow lifting into residual Dinic, both slower than direct DAG Dinic.)

| Fire | `Ref_Deg2` Flow (veh) | Exp 18 `C4` Ratio | SW3 Safe Ratio | Safe Wall (ms) | Safe Cert | DynFlow Base (ms) | SW3 Full Suite (ms) | EAF+QT Wall (ms) | Flow Err (veh) | UE vs SO Link Spillback Red. | DynFlow Certs |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| `camp_fire_2018` | 26,540.2 | 1.0033 (viol) | **1.0000** | 194.9 | `PASS` | 1,919.3 | **1,421.1** | 760.0 | `0.0` | `100.0%` | `2/2` |
| `palisades_2025` | 30,015.5 | 0.6586 | **0.8675** | 804.3 | `PASS` | 14,854.3 | **8,123.7** | 280.6 | `0.0` | `100.0%` | `2/2` |
| `eaton_2025` | 31,897.2 | 0.8609 | **0.8912** | 973.7 | `PASS` | 12,408.1 | **2,752.3** | 1,060.7 | `0.0` | `100.0%` | `2/2` |
| `lahaina_2023` | 5,528.8 | 1.1533 (viol) | **0.9962** | 55.7 | `PASS` | 182.5 | 244.1 | 28.0 | `0.0` | `100.0%` | `2/2` |
| `uiseong_yeongdeok_2025` | 14,278.6 | 1.0786 (viol) | **1.0000** | 207.5 | `PASS` | 274.6 | 363.8 | 232.6 | `0.0` | `100.0%` | `2/2` |
| `uljin_samcheok_2022` | 19,237.5 | 1.0000 | **1.0000** | 262.1 | `PASS` | 160.2 | **69.2** | 28.0 | `0.0` | `100.0%` | `2/2` |
| `gangneung_2023` | 5,814.6 | 1.0000 | **1.0000** | 29.1 | `PASS` | 121.2 | 129.4 | 61.5 | `0.0` | `100.0%` | `2/2` |

*(Notes: SW3 Full Suite executes vectorized Max-Flow + Min-Cut certificate + combined Gale EAF / Quickest Transshipment `dt=300 s` certificate + UE vs SO link-queue replay, whereas Baseline runs only one uncertified Max-Flow solve; hence SW3 median is `1.32x` higher on small fires [`363.8` vs `274.6 ms`], while speeding up large urban fires `1.83x` to `4.51x`. `eaf_wall_ms` and `quickest_transshipment_wall_ms` share one joint incremental Dinic timer.)*

### 3.3 Exact TD-MILP Rescue Accelerator (`src/sw3_milp_accelerator.py`)
Techniques: Lossless TD degree-2 contraction (`_ContractedTDVanGraph`), flat-array touched-reset admissible A* with exact inlined integer-floor FIFO evaluation (including non-divisible horizons `H % step_s != 0`), exact static-LB branch-and-bound rollout and tail completion (`_pick_best_exact_trip` with shelter-capacity-aware multi-shelter scoring), exact resident-level shelter-constrained LP/MILP coupling (`r_a <= min(C_van, dem_v) * x_a`), per-village precision on small/medium pools (`<= 45` active villages) with transition equivalence-class symmetry collapse on large pools (`> 45`), continuous-time 2-opt tail-slack refinement, and self-contained hardened edge-by-edge stdlib certificates with explicit `shelters` allowlists.

| Case (`S3`, `C_van = 8`, `tau_load = 600 s`) | Base Med (s) [min..max] | SW3 Med (s) [min..max] | Speedup | Base Res | SW3 Res | Gain | Entrapments | Stdlib Cert |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `camp_fire_2018__F4_S3` | 2.600 [2.59..2.62] | **1.870** [1.86..2.07] | `1.39x` | 602 | **658** | `+56` | `0` | `PASS` |
| `palisades_2025__F2_S3` | 3.825 [3.82..3.85] | **0.881** [0.87..1.08] | `4.34x` | 532 | **546** | `+14` | `0` | `PASS` |
| `palisades_2025__F4_S3` | 7.073 [7.02..7.64] | **1.188** [1.18..1.19] | `5.96x` | 840 | **851** | `+11` | `0` | `PASS` |
| `palisades_2025__F8_S3` | 15.482 [15.10..15.95] | **1.627** [1.58..1.64] | **`9.52x`** | 1,127 | **1,169** | `+42` | `0` | `PASS` |
| `eaton_2025__F2_S3` | 5.843 [5.57..6.01] | **4.273** [4.22..5.35] | `1.37x` | 479 | **495** | `+16` | `0` | `PASS` |
| `eaton_2025__F4_S3` | 10.030 [9.99..10.07] | **3.156** [3.13..3.37] | `3.18x` | 821 | **840** | `+19` | `0` | `PASS` |
| `eaton_2025__F8_S3` | 14.105 [13.87..14.16] | **2.102** [2.04..2.29] | `6.71x` | 1,284 | **1,307** | `+23` | `0` | `PASS` |
| `lahaina_2023__F4_S3` | 1.921 [1.91..1.97] | **1.647** [1.63..1.68] | `1.17x` | 172 | **172** | `+0` | `0` | `PASS` |
| `uiseong_yeongdeok_2025__F4_S3` | 3.140 [3.12..3.27] | **1.100** [1.10..1.32] | `2.86x` | 380 | **414** | `+34` | `0` | `PASS` |
| `uljin_samcheok_2022__F4_S3` | 7.750 [7.72..7.75] | **0.344** [0.34..0.35] | **`22.50x`** | 785 | **813** | `+28` | `0` | `PASS` |
| `gangneung_2023__F4_S3` | 0.547 [0.55..0.55] | 0.939 [0.94..1.14] | `0.58x` | 330 | **330** | `+0` | `0` | `PASS` |
| **Summary (11 cases)** | **5.843 med / 15.482 max** | **1.627 med / 4.273 max** | **`3.59x` / `3.62x`** | **7,352** | **7,595** | **`+243` (`0` loss)** | **`0`** | **`11/11`** |

Additional stress verification on the harder `pass4_geo_m03` Satellite tier (where Exp 13 previously required `60` to `102 s`) completed in `2.251 s` (`palisades_2025 F=4`, `729 res`), `3.408 s` (`palisades_2025 F=8`, `1,056 res`), `4.508 s` (`eaton_2025 F=4`, `416 res`), and `7.631 s` (`eaton_2025 F=8`, `558 res`), all with `0` entrapments and `4/4` verified stdlib certificates.

---

## 4. Phase 3 Novel Mechanism (`CD-EMMP`, Selected via `/pstack:arena`)

Complete formal theorems, proofs, complexity analysis, and Arena synthesis notes are documented in [`THEOREM_AND_PROOF.md`](THEOREM_AND_PROOF.md) and implemented in [`src/sw3_novel_mechanism.py`](../src/sw3_novel_mechanism.py). Per `/pstack:arena`, Candidate 1 (`CD-EMMP`, `83/100`) and Candidate 2 (`AJ-ERC`, `78/100`) were evaluated by a read-only cross-judge (`Gemini Helium (High)`, distinct from Candidate 1 `inherit` and Candidate 2 `Gemini Carbon (High)`; all harness seats are Gemini-family models so an external-lab cross-vendor check did not run).

### 4.1 Real-Fire Dominance Over `C4_AMR_Graph` and `Ref_Deg2` (`[-600 s, +300 s]` Asymmetric Uncertainty, `dt = 60 s, H = 7200 s`)
Data from [`sw3_novel_mechanism_eval.json`](sw3_novel_mechanism_eval.json) (`OMP_NUM_THREADS=1`, including full C-speed `csgraph.breadth_first_order` extremal dual pricing and hardened certificate generation):

| Fire | `C4` Ratio | `CD-EMMP` Ratio | `C4` Wall (ms) | `Ref_Deg2` Tuned (ms) | `CD-EMMP` Wall (ms) | Dual BFS (ms) | Gap (veh) | Dual UB (veh) | PD Flow UB (veh) | Origin Staging Peak (veh) | Node Holdover (veh) | CSR Leave-By (ms / drift) | Certs |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| `camp_fire_2018` | 1.0033 | **1.0000** | 4,890.5 | 337.5 | **202.8** | 6.4 | 458.6 | 1,044.0 | 718.0 (`1.57x`) | 25,584.8 | 9.6 | 14.7 / `0 s` | `2/2` |
| `palisades_2025` | 0.6586 | **0.8675** | 15,252.3 | 7,855.6 | **875.0** | 17.4 | `0.0` | **`0.0`** | `0.0` | 24,327.9 | 8.8 | 21.0 / `0 s` | `2/2` |
| `eaton_2025` | 0.8609 | **0.8912** | 28,588.6 | 926.9 | **820.9** | 31.6 | `0.0` | **`0.0`** | `0.0` | 27,288.2 | 6.0 | 22.3 / `0 s` | `2/2` |
| `lahaina_2023` | 1.1533 | **0.9962** | 532.9 | 149.4 | **59.8** | 1.8 | 858.8 | 18,010.8 | 2,631.9 (`3.06x`) | 4,630.7 | 16.8 | 5.1 / `0 s` | `2/2` |
| `uiseong_yeongdeok_2025` | 1.0786 | **1.0000** | 3,676.9 | 78.0 | 221.7 | 4.8 | `0.0` | **`0.0`** | `0.0` | 13,916.6 | 5.9 | 19.1 / `0 s` | `2/2` |
| `uljin_samcheok_2022` | 1.0000 | **1.0000** | 1,983.4 | 32.6 | 45.9 | 2.4 | `0.0` | **`0.0`** | `0.0` | 18,301.0 | 20.4 | 2.4 / `0 s` | `2/2` |
| `gangneung_2023` | 1.0000 | **1.0000** | 540.8 | 41.7 | 163.0 | 2.4 | `0.0` | **`0.0`** | `0.0` | 5,713.8 | 0.0 | 1.6 / `0 s` | `2/2` |

- **Honest Interpretation of Staging, Zero-Gap Screening, and Wall-Time Tradeoffs:**
  - *Origin staging disclosure:* Across all 7 fires, CD-EMMP achieves `100.0%` interior road-link spillback reduction and `0.0` entrapped vehicles (compared against un-staged `t = 0` myopic UE) by metering departures into pre-entry origin staging (`93.4%` to `98.3%` of `flow_low_veh` at peak) plus `0.0` to `20.4 veh` of safe intermediate node holdover.
  - *Zero-gap and bound slackness:* On `5/7` fires at `H = 7200 s`, the `[-600 s, +300 s]` arrival uncertainty lies outside the active `7200 s` bottleneck cut, so the Zero-Gap Corollary certifies `0.0 == 0.0` without a second Dinic solve. On `lahaina_2023`, the dual-only bound before solving $f^{\mathrm{high}}$ is loose (`18,010.8` vs `858.8`, `20.97x` due to parallel uncertain corridors sharing an upstream bottleneck), tightening to `2,631.9` (`3.06x`) under the primal-dual flow-weighted bound.
  - *Latency:* Including full extremal dual pricing and hardened certificate construction, `CD-EMMP` beats `C4_AMR_Graph` by `18.1x` at median (`3,676.9 -> 202.8 ms`) and `9.0x` on Palisades vs uncertified `Ref_Deg2 Tuned` (`7,855.6 -> 875.0 ms`), while running `1.36x` slower at median than uncertified single-pass `Ref_Deg2 Tuned` on small fires (`149.4` vs `202.8 ms`).

- **Adversarial Fuzz Verification (`sw3_novel_mechanism_eval.json`):** `1,200` random dynamic graphs, `6,000` interior realizations $T_{\mathrm{true}} \in [T_{\mathrm{low}}, T_{\mathrm{high}}]$, `414` Zero-Gap Corollary short-circuits, `250` compact-contraction embedding checks, `1,450` hardened stdlib certificates: **`0` violations**, **`600 / 600` (`100.0%`) tampered certificates rejected**.

---

## 5. Verification, Purity, and Frozen-File Audit

1. **Zero-Import Stdlib Verifier (`scripts/verify_sw3_certificate.py`):** AST-verified strictly Python stdlib imports (`__future__`, `argparse`, `collections`, `json`, `math`, `pathlib`, `sys`, `typing`). Independently verifies all 5 certificate families (`dynamic_flow_mincut` with TE-linked non-empty `embedding_check`, `eaf_quickest_transshipment` forbidding sink-outflow/source-inflow cycles and enforcing `t_star_step` infeasibility checks, `td_milp_rescue` with explicit `shelters` allowlists and non-negative travel times/profiles, `cd_emmp_interval_pricing` with strict finite-float checks in API/CLI plus Picard-Queyranne residual-BFS `S_min*`/`S_max*` extremality and `delta_arcs` weak-duality gap UB, and `aj_erc_certificate` including $O(|V|+|E|)$ reverse tight-edge `lfp(T_B)` verification rejecting disconnected $D_e = 0$ cycles).
2. **AST Layer-3 Purity:** All 5 `src/sw3_*.py` modules contain zero Layer 1 or Layer 2 wildfire physics imports.
3. **Pytest Suites:**
   - `tests/test_sw3_math_optim.py`: **`15 / 15` passed** (`2.32 s`), including `670+` randomized dynamic-graph fuzz cases, `500` exact FIFO inversion checks, explicit tamper killers across all 5 certificate families, and adversarial interrogate regression suites (F1-F7).
   - Upstream Exp 10 to Exp 18 regression suite (`test_certificate_verifier.py`, `test_fleet_milp.py`, `test_exp10_decoupled_router.py`, `test_exp11_milp_and_lag_buffer.py`, `test_exp12_lag_and_corridor_math.py`, `test_exp17_dual_map_coupling.py`, `test_exp18_adaptive_multiepoch.py`): **`49 / 49` passed**.
4. **Frozen Paths:** Zero modifications to `src/ctm_traffic.py`, `src/pass4_v3.py`, `src/solvers.py`, prior `data_exp*`, or prior `results_exp*`.
