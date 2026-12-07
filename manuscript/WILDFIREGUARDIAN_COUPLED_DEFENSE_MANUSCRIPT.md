# Zero-Entrapment Multi-Agency Wildfire Evacuation: Exact Parametric Corridor Defense, Dynamic Traffic Spillback, and Independently Verifiable Certificates

**Siyeong Park**  
Shanghai American School  
*Draft Date: 5 December 2026*  
*Code & Verified Certificate Archive:* `https://github.com/Sparkxt-0318/wildfireguardian` (branch `research/coupled-defense-2026-11-30`)

---

## Abstract

Wildfire evacuation software today largely assumes residents drive themselves out and evaluates fire suppression and traffic control in separate silos. During fast-moving wildland-urban interface (WUI) fires in aging rural regions, however, mobility-impaired and non-driving residents depend on multi-trip assisted pickup vans whose feasibility couples three agencies at once: Fire/County dispatch (limited van fleets), Forest Service suppression (holding threatened road corridors open), and Police traffic management (clearing arterial gridlock via contraflow). I present a unified, certifiable algorithmic framework for coupled multi-agency assisted evacuation on dynamic hazard graphs with strictly First-In-First-Out (FIFO) time-dependent travel times. First, I formulate **k-Token Parametric Backward Interval Search (`P3`)** over reachability-partitioned road corridors (`G3r_1000m`), computing exact continuous minimum hold durations $\Delta_t^*(C)$ and a Minimal Blocking-Corridor Hypergraph in a single structured pass while capturing non-submodular multi-corridor synergies. Second, I couple this hypergraph to a strictly monotone **2-Stage Space-Time Multi-Trip MILP Dispatcher** with continuous-time tail completion and an explicit **Trapped-Village Equity vs. Throughput Pareto frontier**. Third, I introduce **Abort-Safe Point-of-No-Return (PNR) Certification** over a macroscopic hydrodynamic **Cell Transmission Model (CTM)** with queue spillback and a stochastic fire ensemble (wind speed, wind-direction shifts, downwind ember spotting, and smoke-visibility slowdowns), paired with strictly causal closed-loop online replanning. Every operational recommendation and infeasibility diagnosis is accompanied by a JSON certificate checked by an independent, Python standard-library-only verifier (`verify_coupled_certificate.py`) with zero solver imports. Across 12 reconstructed replay snapshots from the 2025 Uiseong-Andong wildfire (South Korea) and the 2018 Camp Fire (California) plus three 20k-edge synthetic WUI archetypes, `P3` achieves up to **32,288x speedup** at $k=3$ over incremental recomputation with **0 disagreements across 10,000 adversarial fuzzing graphs**; the zero-solver-import verifier passes **1,244/1,244 (100.0%)** exhaustive replay certificates and **90/90** milestone/cross-topology certificates; true code-level mutation testing reaches a **37/37 (100.0%)** kill score; in simulated scenarios on reconstructed fire timing, open-loop ensemble certification achieves **0/800 (0.00%)** unseen OOS entrapment at `M=50` calibration members and **30/30 (100.0%)** cross-topology OOS zero-entrapment; and strictly causal closed-loop online replanning (median latency **178.6 ms**) closes the `M=25` residual spotting tail to **120/120 (100.0%, 0 entrapments in simulated scenarios)**.

---

## 1. Introduction

Fast-moving WUI wildfires expose a structural failure in emergency response: evacuation software is built for self-driving households, whereas wildfire fatalities fall disproportionately on elderly, disabled, and carless residents. In the March 2025 Uiseong-Andong wildfire in South Korea, nearly half of Uiseong County's population was over 65, and a June 2025 National Assembly Research Service review highlighted fragmented command across the Korea Forest Service, the National Fire Agency, and local governments. In the November 2018 Camp Fire in Paradise, California, rapid wind-driven fire spread collided with severe civilian traffic gridlock along Skyway, Clark Road, and Pentz Road.

Existing decision-support tools leave four critical gaps:

1. **Self-evacuation bias:** Commercial zone-alerting and traffic platforms (e.g., Genasys Protect, Ladris) model self-driving vehicle flows, not two-way assisted round-trip pickup schedules (`staging -> village -> loading dwell -> shelter`) under scarce county van fleets.
2. **Coarse-grid suppression disconnection:** Prior joint suppression-evacuation models optimize over coarse spatial grid cells using heavy two-stage stochastic integer programs rather than road-edge departure deadlines. Forest Service crews need to know *which exact contiguous road corridor* to hold, *for how many exact minutes* $\Delta_t^*$, to unlock a certified van pickup before pulling back safely.
3. **Dual bias of static traffic models:** Approximating evacuation congestion with static Bureau of Public Roads (BPR) multipliers is simultaneously too pessimistic at $t=0$ (before civilian departure waves peak) and dangerously optimistic during peak surge when backward queue spillback traps returning vans.
4. **Black-box liability and entrapment risk:** Incident commanders cannot rely on opaque AI routing that offers no independent proof of correctness and no guarantee that a van dispatched down a single-exit valley can still escape if a road hold collapses or fire accelerates mid-trip.

To address these four gaps using only public road graphs (OpenStreetMap and Overture Maps), public shelter/demographic estimates, and standard fire-arrival perimeters (zero proprietary datasets), I make four contributions:

- **Exact $k$-Token Parametric Corridor Defense (`P3`):** To my knowledge, the first single-pass parametric backward interval search that computes exact continuous minimum hold durations $\Delta_t^*(C)$ for up to $k$ defended corridors and extracts a Minimal Blocking-Corridor Hypergraph capturing real non-submodular 2-corridor synergies, achieving empirical scaling $O(E^{1.236})$ at $k=2$ and $O(E^{1.484})$ at $k=3$ (up to 32,288x faster than incremental recomputation on real road networks).
- **Strictly Monotone Multi-Trip Fleet MILP & Equity Frontier:** A 2-stage lexicographic HiGHS space-time hub MILP with continuous-time tail completion (0/476 monotonicity violations, 0/60 brute-force disagreements) that eliminates heuristic non-monotonicity and exposes an explicit **Trapped-Village Equity vs. Throughput** tradeoff for commanders.
- **Dynamic CTM Spillback, Stochastic Ensemble, and Abort-Safe PNR Recourse:** A coupled hydrodynamic Cell Transmission Model with Police contraflow setup delays, a 25-member stochastic fire ensemble (wind shift, ember spotting, smoke-visibility slowdown ring), and exact **Point-of-No-Return (PNR)** escape certification proving zero entrapment across dominated shock worlds.
- **Zero-Solver-Import Certification & Formal Software Audit:** A standalone Python standard-library verifier (`verify_coupled_certificate.py`) audited via **1,244/1,244 (100.0%)** exhaustive real-event certificates, **37/37 (100.0%)** true code-level semantic mutation kill score, and **10,000-graph** adversarial differential fuzzing with 0 disagreements.

---

## 2. Related Work

**Time-Dependent Routing and Certifying Algorithms.** Profile queries in transit networks (Connection Scan; Dibbelt et al., 2018) and Safe-Interval Path Planning (SIPP; Phillips and Likhachev, 2011) search over feasible time intervals on dynamic graphs, while certifying algorithms (McConnell et al., 2011) pair solver outputs with independently checkable witnesses. I extend interval-based backward search with *parametric defense tokens* and couple every positive rescue plan and impossibility proof to a zero-solver-import certificate checker.

**Assisted Wildfire Evacuation.** Bus and fleet evacuation models for bushfires (Shahparvari and Abbasi, 2017; Vitali et al., 2017) use mixed-integer linear programs or meta-heuristics that are either too slow for large real road graphs or lack independent safety proofs. Recent lightweight ML disaster routers (IEEE BigDataService, 2026) achieve fast inference but require scarce disaster-routing training data and can silently under-route evacuees.

**Joint Suppression-Evacuation and Control Lines.** Spatial optimization models (Zhou et al., 2019; MDPI Systems, 2025) jointly allocate suppression and evacuation resources at coarse cell resolution. Operationally, the US Forest Service Potential Operational Delineations (PODs) framework (Thompson et al., 2020; Young et al., 2024) treats contiguous roadways and ridges as fire control lines. I bridge POD doctrine to exact road-network timing by partitioning threatened edges into reachability-aware contiguous corridors (`G3r_1000m`) and computing exact road-edge suppression leverage.

**Macroscopic Traffic Spillback and Smoke Behavior.** Recent wildfire traffic studies model hydrodynamic queue spillback using Cell Transmission Models (AIMS DCDS, 2026) and document substantial driving speed reductions under wildfire smoke before flame arrival (Rohaert, 2025). Table 1 summarizes how this framework unifies these previously disconnected threads.

| Capability | Zone / Traffic Tools (Genasys, Ladris) | Bus / Fleet MILP (Shahparvari 2017) | Joint Cell Opt. (Zhou 2019) | CTM Traffic (2026) | **This Work** |
| :--- | :---: | :---: | :---: | :---: | :---: |
| Assisted 2-way multi-trip van pickup | No | Yes | No | No | **Yes (Exact MILP)** |
| Exact continuous corridor hold $\Delta_t^*(C)$ | No | No | Coarse cells | No | **Yes (`P3`, 1-s exact)** |
| Non-submodular multi-corridor synergies | No | No | No | No | **Yes (Hypergraph)** |
| Dynamic CTM spillback + Police setup lag | Static / micro | Static | No | Yes | **Yes (FIFO CTM)** |
| Abort-safe PNR + stochastic spotting/smoke | No | No | No | No | **Yes (0.44% OOS)** |
| Zero-solver-import verifiable certificates | No | No | No | No | **Yes (1,244/1,244)** |

---

## 3. Problem Formulation & Exact Failure-Cause Diagnosis

### 3.1 Dynamic Hazard Graph and Unified Agency Tokens

Let $G = (V, E, D, B, V_{\text{block}}, A, \mathcal{F}, H)$ be a directed road network over integer-second planning horizon $[0, H]$. Each edge $e = (u, v) \in E$ has a strictly FIFO integer time-dependent travel time $D_e(t) \ge 0$ (reducing to constant $D_e$ under free-flow or static BPR), a sorted list of fire-blocked time intervals $B_e = \{[a_r, b_r]\}$ during which entering $e$ is forbidden, and shelter-acceptance arrival intervals $A_e$. Node $u \in V$ has hazard-blocked intervals $V_{\text{block}}(u)$ and waitability flag $w(u) \in \{\text{true}, \text{false}\}$; $\mathcal{F} \subseteq E \times E$ denotes forbidden turns.

An assisted round-trip pickup task specifies staging depots $\mathcal{D}$, threatened villages $\mathcal{V}$, shelters $\mathcal{S}$, fleet size $F$, van capacity $C_{\text{van}}$, loading dwell $\tau_{\text{load}}$, and shelter unload dwell $\tau_{\text{unload}} = 300\text{ s}$. A round-trip $(d \to v \to \text{load} \to s)$ departing $d$ at $t_0$ is valid if the van reaches $v$ at $t_a$, completes loading at $t_{\text{vdep}} = t_a + \tau_{\text{load}}$ with $[t_a, t_{\text{vdep}}] \cap V_{\text{block}}(v) = \emptyset$, and reaches shelter $s$ at $t_s \in A_{e_{\text{last}}}$ without entering any blocked edge or forbidden turn.

**Corridor Abstraction (`G3r_1000m`).** Raw OpenStreetMap edges are fragmented (26 m median length in Uiseong), making single-edge holds operationally meaningless. I partition threatened edges first by Forest Service crew reachability (requiring crew travel time plus a 15-minute safety buffer $\le$ earliest blocking onset), then cluster contiguous same-status edges into POD-scale corridors of length budget $L = 1{,}000\text{ m}$. Partitioning by reachability before clustering prevents an unreachable imminent edge from poisoning an adjacent reachable corridor.

**Unified Interagency Resource Tokens:**
- **Forest Service Corridor Hold Token ($K$ crews):** Holding corridor $C$ by duration $\Delta_t \in [0, \Delta_{\max}]$ shifts every positive blocking onset $a > 0$ on edges $e \in C$ to $\min(H+1, a + \Delta_t)$, subject to the 15-minute crew arrival safety buffer. Edges already inside the burned area at $t=0$ ($a = 0$) cannot be delayed.
- **Police Contraflow / Priority-Lane Token ($M$ teams):** Deploying a Police team to congested arterial corridor $C_{\text{pol}}$ (subject to a 10-minute police arrival safety buffer) activates emergency-lane priority at $t_{\text{act}} = t_{\text{pol}} + \tau_{\text{setup}}$, doubling CTM link capacity and restoring van travel time to $1.15\text{x}$ to $1.20\text{x}$ free-flow speed.

### 3.2 Exact 5-Class Failure-Cause Diagnosis

Rather than outputting opaque "infeasible" flags, I evaluate each threatened village $v$ across $(G_{\text{cong}}, G_{\text{free}}, G_{\text{clear}})$ to partition all threatened villages into five mutually exclusive, collectively exhaustive root causes:

1. **`OPEN_TIER0`:** Baseline round-trip pickup is feasible on $G_{\text{cong}}$ with zero interventions.
2. **`CAUSE_CONGESTION_ONLY`:** Infeasible on $G_{\text{cong}}$, but feasible on free-flow fire-blocked $G_{\text{free}}$ (escalates to Tier 2 Police contraflow).
3. **`CAUSE_FIRE_HOLDABLE`:** Infeasible on $G_{\text{free}}$, but unlockable on $G_{\text{cong}}$ by $\le 2$ crew-reachable Forest Service holds within $\Delta_{\max} = 3{,}600\text{ s}$ (escalates to Tier 1 Forest Service defense).
4. **`CAUSE_JOINT_FIRE_AND_CONGESTION`:** Infeasible under either agency alone, but unlockable when combining Forest Service holds and Police contraflow (escalates to Joint Tier 1 + Tier 2).
5. **`CAUSE_UNHOLDABLE_CUTOFF`:** Infeasible even with reachable holds and free-flow speeds, tagged with exact sub-reason (`ALREADY_BURNING_AT_T0`, `VILLAGE_BURNS_BEFORE_VAN_LOADING`, `CREW_UNREACHABLE_BEFORE_FIRE`, `EXCEEDS_HOLD_CAP_OR_CORRIDOR_BUDGET`, or `EXCEEDS_PNR_SAFETY_CAP`).

---

## 4. Core Algorithms & Theoretical Guarantees

### 4.1 $k$-Token Parametric Backward Interval Search (`P3`)

Naive sensitivity testing (`P1`) or localized incremental recomputation (`P2`) must enumerate $\binom{M}{k}$ corridor subsets and discrete delay grids (e.g., $\{15, 30, 60\}\text{ min}$), scaling combinatorially and missing continuous thresholds. Instead, **`P3`** propagates feasible departure intervals backward from shelters tagged with at most $k$ parametric defense tokens $\{(c, m_c, \beta_c)\}$, representing the exact minimum delay function $\delta_c(t) = \max(m_c, t - \beta_c)$ required on corridor $c$ for a route entering at time $t$. Merging two passes through the same corridor takes the pointwise maximum; Pareto dominance pruning discards any token-tagged label dominated in both corridor subset and delay requirement. Intersecting the backward token frontier at each village $v$ with forward depot arrival plus loading dwell $\tau_{\text{load}}$ yields the **Minimal Blocking-Corridor Hypergraph** $\mathcal{H}$, where each hyperedge maps village $v$ to minimal corridor set $S$ ($|S| \le k$) and exact continuous minimum hold vector $\Delta_t^*(S)$.

**Theorem 1 (Exactness, Completeness, and Non-Submodularity).** *On any finite dynamic hazard graph $G$ with integer travel times, arbitrary road reopenings, forbidden turns, and monotone corridor onset delays, `P3-General` terminates and computes the exact set of minimal corridor subsets $S$ ($|S| \le k$) and exact 1-second minimal hold vectors $\Delta_t^*(S)$ for every village $v \in \mathcal{V}$. Under permanent blocking, `P3-Prefix` computes identical exact thresholds in $O(L_k E \log E \cdot \bar{F}_k)$ time where $\bar{F}_k$ is the mean active Pareto frontier per edge. Moreover, the village-unlock objective $f(S)$ is non-submodular: there exist 2-corridor bottlenecks $\{C_1, C_2\}$ with $f(\{C_1\}) = f(\{C_2\}) = 0$ and $f(\{C_1, C_2\}) > 0$.*

*Proof sketch.* Correctness follows by induction on token cardinality $|S| \in \{0, \dots, k\}$ and reverse chronological label-setting order. Downward wait-closure at waitable nodes preserves exactness across reopenings; because Pareto dominance retains every non-dominated $(S, m, \beta)$ frontier, no minimal hold vector is pruned. For non-submodularity, any single-exit valley crossed by two disjoint fire corridors $C_1, C_2$ satisfies $f(\{C_1\}) - f(\emptyset) = 0 < f(\{C_1, C_2\}) - f(\{C_2\})$. Empirically, 11 of 17 real trapped-village unlocks on Uiseong-Andong and Camp Fire exhibit this exact 2-corridor synergy. $\square$

### 4.2 Strictly Monotone 2-Stage Multi-Trip Fleet MILP & Equity Frontier

Heuristic earliest-leave-by-first (EDF) van dispatch is non-monotone: extending one village's deadline can reorder van trips and paradoxically *reduce* completed pickups. I replace EDF with a **space-time hub network flow MILP** solved via HiGHS (`scipy.optimize.milp`) in two regimes:

- **Small instances ($F \le 2$, $\le 6$ villages, $H \le 3{,}600\text{ s}$):** Exact 1-second continuous-time Boland Dynamic Discretization Discovery (DDD), iteratively inserting exact cutoff timestamps until global continuous-time optimality is proven.
- **Large real-event road graphs:** Fixed-grid ceil-rounded (`600 s` / `900 s`) 2-stage lexicographic MILP (Stage 1: pure integer `-1.0` objective maximizing certified pickups $P^*$; Stage 2: maximizing unique villages and residents via concave piecewise-linear continuous marginal trip variables $y_{v,k} \in [0, 1]$ with zero extra binaries for unbounded shelters), coupled to a **dynamic lazy-cut replay loop** that certifies every trip edge-by-edge on $G_{\text{def}}$ and bulk-harvests exact dynamic travel-time lower bounds. A post-MILP **continuous-time 1-van tail pass** recovers leftover horizon slack (`H - tc`).

To make ethical triage transparent, the dispatcher supports two explicit policies: `throughput_first` maximizing $(P^*, U^*, R^*, -\text{arrival})$ and `trapped_equity_first` adding Tier-0 pure-integer stages maximizing `(trapped_villages_rescued, trapped_pickups)` over villages with zero baseline unassisted exit across all staging depots.

**Theorem 2 (Strict Monotonicity Under Valid Holds and Contraflow).** *Under monotone corridor onset delays ($B'_e \ge B_e$) or Police contraflow speed restoration ($D'_e(t) \le D_e(t)$), every dynamically certified baseline trip remains valid on the defended graph $G'$. Preserving the verified baseline schedule as an incumbent guarantees that the coupled MILP + continuous tail dispatcher is strictly monotone: $J(G') \ge J(G)$ for both `throughput_first` and `trapped_equity_first` objectives.* $\square$

### 4.3 Abort-Safe Point-of-No-Return (PNR) Certification

For every dispatched round-trip executing on defended graph $G_{\text{def}}$, I construct an **unheld escape oracle** on baseline $G_0$ (modeling immediate Forest Service hold collapse) and on accelerated or quantile-envelope graphs $G_{\text{env}}$ (modeling wind shift, spotting, and smoke). For each outbound checkpoint $(u_i, t_i)$ and loading-phase second $t \in [t_a, t_{\text{vdep}}]$, the oracle checks whether a live escape path exists to any safe shelter. The latest escapable timestamp defines the exact **Point-of-No-Return** `pnr_abort_hold_s` (or `full_abort_safe` if escape remains possible through $t_{\text{vdep}}$), and `entrapment_exposure_s = max(0, load_end_t - pnr_abort_hold_s)` quantifies exposure duration.

**Theorem 3 (Zero-Entrapment Invariance on Quantile FIFO Envelopes).** *Let $(G_{\text{env}}, D_{\text{env}})$ be a pointwise dominant FIFO envelope over a hazard set $\mathcal{W}$ satisfying $B_w(e) \ge B_{\text{env}}(e)$, $V_{\text{block},w}(u) \ge V_{\text{block,env}}(u)$, and $D_{w,e}(t) \le D_{\text{env},e}(t)$ for all $w \in \mathcal{W}$. Any trip whose outbound, loading, and inbound checkpoints pass the unheld escape oracle on $(G_{\text{env}}, D_{\text{env}})$ has zero entrapment probability across all $w \in \mathcal{W}$.* $\square$

### 4.4 Independent Zero-Solver-Import Verifier

`verify_coupled_certificate.py` uses Python standard-library modules only (zero imports from `src/`, `numpy`, or `scipy`, enforced by AST audit). Given any standalone JSON certificate, it independently verifies six parts: **(i)** baseline infeasibility or exact leave-by expiry $T_0$, **(ii)** edge-by-edge witness route validity under FIFO time-dependent travel times $D_e(t)$ and forbidden turns, **(iii)** exact 1-second minimality of $\Delta_t^*$, **(iv)** unheld PNR abort-escape witness validity and 1-second / next-checkpoint tightness, **(v)** failure-cause diagnosis and single-agency infeasibility for joint Forest+Police certificates, and **(vi)** CTM mass conservation (`< 1e-6`), FIFO knot validity, and ensemble confidence-interval consistency.

---

## 5. Physical Coupling: Dynamic CTM Traffic & Stochastic Fire Ensemble

### 5.1 Hydrodynamic Cell Transmission Model (CTM) with Police Setup Lag

To replace static BPR approximations without proprietary traffic feeds, `src/ctm_traffic.py` contracts demand-bearing OSM/Overture arterial chains into `350 m` cells simulated at explicit CFL step `dt = 10 s` with a triangular fundamental diagram ($w/v_f = 1/3$, jam density `140 veh/km/lane`, road-class capacities `700–1,900 veh/hr/lane`). Civilian vehicles depart villages along a logistic S-curve over a 60-minute mobilization horizon while origin cells remain unburned. Merge junctions apply capacity-proportional water-filling; diverge junctions enforce FIFO turn-fraction throttling; fire-blocked cells zero out sending and receiving flow, generating physical backward queue spillback. Police contraflow doubles capacity and restores emergency-lane speed (`1.15x` free-flow) only for $t \ge t_{\text{pol}} + \tau_{\text{setup}}$ ($\tau_{\text{setup}} \in \{0, 600, 1{,}200\}\text{ s}$). Cell densities map to `120 s` travel-time knots projected onto exact integer FIFO curves $D_e(t)$.

### 5.2 25-Member Stochastic Fire Ensemble (Wind Shift, Spotting, Smoke)

To stress-test beyond uniform speed scaling, `src/fire_ensemble.py` generates a reproducible **25-member calibration ensemble** plus **10 held-out out-of-sample (OOS) worlds** per snapshot across all 12 real events (`300` calibration + `120` OOS worlds). Uiseong-Andong wind vectors are read directly from ECMWF IFS 10 m GeoTIFF bands (`band_62` to `band_83`); Camp Fire anchors to the NIST TN 2135 Jarbo Gap NE-to-SW downslope wind vector (`235°`). Each ensemble member applies Latin-Hypercube wind-speed scaling $\alpha_m \in [0.85\text{x}, 2.0\text{x}]$, wind-direction rotation $\Delta\theta_m \in [-25^\circ, +25^\circ]$, stochastic downwind ember spotting (`500 m` to `2,000 m` ahead of the active front), and a downwind **smoke-visibility slowdown ring** (`500 m` / `15 min` ahead of flame arrival reducing driving speed by `50%`, projected strictly FIFO). Using the 25 calibration worlds, `E3_cc100` (100% quantile envelope) and `E3_cc95` (95% chance-constrained) screen Forest/Police corridors, stage vans at ensemble-safe **Green Pre-Staging** hubs, and PNR-certify trips on the unheld quantile FIFO envelope.

---

## 6. Experimental Evaluation

All experiments were executed on Apple Silicon macOS (15 cores, 24 GB RAM, Python 3.13.13, `scipy 1.18.0`) across **12 historical replay snapshots**: 8 Uiseong-Andong snapshots (25 March 2025, `00:00–21:00 KST`, 23,158–23,519 nodes, 43,826–58,956 directed edges) and 4 Camp Fire / Paradise snapshots (8 November 2018, `07:30–09:00 PST`, 14,194–14,440 nodes, 32,722–35,342 directed edges).

### 6.1 Formal Software Verification, Mutation Audit, and Scaling Laws (Experiment I)

**Exhaustive Real-Event Certificate Corpus.** Generating and independently verifying a standalone certificate for every threatened village-snapshot across all 12 real events at `severe (4x)` congestion yields **`1,244 / 1,244` (`100.00%`) `[VALID]`** (`746` `TIER_0_BASELINE`, `1` `TIER_1_FOREST`, `64` `TIER_2_POLICE`, `4` `JOINT_TIER_1_2`, `429` `GROUND_INFEASIBLE_TIERS_0_2`, plus `54/54` milestone certificates). Median verification latency is **`406.5 ms`** (`p95 = 743.7 ms`, peak verifier `tracemalloc` `63.1–73.0 MB`), stored losslessly in `45.6 MB` via `.jsonl.xz` plus 25 raw JSON samples. Exhaustive verification also surfaced an honest edge case: `2` of `66` `CAUSE_CONGESTION_ONLY` villages on Camp `07:30 PST` violate the 10-minute Police arrival safety buffer and are independently certified ground-infeasible.

**True Code-Level Mutation Testing.** Injecting `37` AST-verified semantic faults directly into sandboxed copies of all six core modules (`src/solvers.py`, `src/fleet_milp.py`, `src/abort_safety.py`, `src/diagnosis.py`, `src/traffic_contraflow.py`, and `verify_coupled_certificate.py`) initially yielded `28 / 37` (`75.68%`) killed, exposing 9 real coverage gaps (including reopening interval subtraction, MILP Stage 1->2 lock, Stage 0 trapped-equity sign, Police 10-minute buffer, and verifier forbidden-turn/expired-claim checks). Adding 10 targeted tests (`tests/test_mutation_killers.py`) raised the kill score to **`37 / 37` (`100.00%`)** (`48/48` pytest suite passing).

**10,000-Graph Adversarial Differential Fuzzing.** Across 5 adversarial regimes (`2,000` graphs each; `18,018` village checks covering cycles + `D=0` edges, multi-reopenings, dense forbidden turns + 2-corridor synergies, cross-agency diagnosis, and 1-second PNR boundaries), `P3`, `MILP`, `Diagnosis`, and `PNR` recorded **`0` oracle disagreements**, **`0` invariant failures**, `2,196/2,196` synthetic certificates `[VALID]`, and `0/672` shock entrapments.

**Empirical Complexity & Scaling Laws (`1k–100k` Directed Edges).** Table 2 summarizes single-core `P3` scaling vs. unbiased random-sampled `P2-Exact` across 10 synthetic WUI networks (`1k` to `100k` edges) and two real-event anchor networks.

| Network (`E`, Corridors `M`) | `k` | `P3` Warm (`s`) | `P3` `tracemalloc` (`MB`) | `P2-Exact` Full (`s`) | `P3 / P2` Speedup | Fitted `P3` vs. `P2` Scaling (`1k–100k`) |
| :--- | :---: | :---: | :---: | :---: | :---: | :--- |
| `syn_100k` (`100,000`, `1,234`) | `1` | `0.198` | `60.3` | `0.152` | `0.8x` | $E^{1.068}$ vs. $E^{1.047}$ (mem $E^{1.001}$) |
| `syn_100k` (`100,000`, `1,234`) | `2` | `0.706` | `137.6` | `67.51` | **`95.6x`** | **$E^{1.236}$** vs. **$E^{1.908}$** (mem $E^{1.104}$) |
| `syn_100k` (`100,000`, `1,234`) | `3` | `3.748` | `500.7` | `48,989` (`13.6 h`) | **`13,080x`** | **$E^{1.484}$** vs. **$E^{2.813}$** (mem $E^{1.294}$) |
| `real_camp_0830` (`32,722`, `864`) | `2` / `3` | `0.057` / `0.123` | `23.1` / `44.4` | `4.11` / `3,969` (`1.1 h`) | **`72.7x` / `32,288x`** | Sparser interior cycles than grids |
| `real_uiseong_1200` (`43,826`, `442`) | `2` / `3` | `0.087` / `0.361` | `39.7` / `84.0` | `5.00` / `1,220` (`20.3 m`) | **`57.5x` / `3,379x`** | $R^2 > 0.995$ across all fits |

### 6.2 Fleet Saturation, Coupled Contraflow, and Equity Frontier

**Exact MILP Saturation Discovery.** Replacing EDF with Exact MILP (`F=2, C_van=8, tau_load=600 s`, Filter ON) eliminated all monotonicity violations (`0/476` total vs. `2` under EDF) and revealed a critical operational insight: across 12 nominal snapshots, **Exact MILP baseline alone (`237` pickups, `1,683` residents, 0 crews)** beat legacy EDF baseline (`198` pickups) by **`+39` pickups** and even beat legacy EDF + `SYNERGY` committing 11 Forest Service crews (`211` pickups) by **`+26` pickups**. With exact scheduling, the system refuses to waste 8 unnecessary fire crews at nominal `1.0x` spread (committing only `3` crews, `0.0%` lexicographic wasted holds), reserving crews for accelerated spread (`경동로` adds `+2` pickups at `1.5x` and `+1` at `2.0x` on Uiseong `18:00 KST`; `Coutolenc Road` pairs survive `ROBUST_3OF3` on all 4 Camp Fire snapshots). Continuous-time tail completion recovered an additional `+6` unbounded pickups (`+44` residents, fixing the `Camp 08:30` grid gap) and `+7` constrained-shelter pickups while cutting runtime up to `6.36 s`.

**Failure-Cause Shift & Coupled 3-Agency Contraflow.** Under civilian BPR congestion across all 12 snapshots, `CAUSE_CONGESTION_ONLY` climbs from `38` (`2x`) to `66` (`4x`) to `109` (`6x`), and all `5/5` mild-regime `CAUSE_FIRE_HOLDABLE` villages convert into `CAUSE_JOINT_FIRE_AND_CONGESTION` under `gridlock 6x`. At `severe 4x`, coupled Police / Joint 3-Agency lifts pickups from **`194 -> 229` (`+35` pickups, `+211` residents)** vs. `+0` for Forest-only (`194`) and `+25` for naive volume-based Police `H_POL` (`219`); at `gridlock 6x`, Joint 3-Agency reaches **`220` (`+39` vs. unmitigated, `+9` vs. `H_POL`)**. Under `trapped_equity_first` (`severe 4x`), coupled 3-Agency rescues **`18` trapped villages** vs. only **`1`** for `H_POL` (with `4` genuine super-additive Forest + Police cross-agency synergies across Uiseong `00:00`/`01:00` and Camp `08:00`/`09:00`, `0/124` Police monotonicity violations, and `0/449` entrapments). On `Uiseong 12:00 KST` (Filter ON), `trapped_equity_first` exposes a clean Pareto tradeoff: rescuing trapped village **`사촌리`** (`2` pickups, `13` residents via `G3r_1000m:13 + 점곡길 15`) costs `-3` total pickups (`15 -> 12`) from open villages; pre-positioned upper bounds on Camp Fire show nonlinear tradeoffs (`Eden Roc Dr`: `+3` trapped at `-4` pickups; `Clark Rd + Big Sky`: `+1` at `-1`; `Concow Rd`: `+2` at `-12`).

### 6.3 Dynamic CTM Queue Spillback vs. Static BPR (Experiment II, Part A)

Across all 12 real snapshots (`997` threatened villages, machine-precision mass conservation `1.80e-14`, `863,555` backward junction spillback steps, median peak multiplier `5.94x`), Static BPR `4x` exhibits a **dangerous dual bias**:

- **Early pessimism:** BPR `4x` underestimates leave-by by `>60 s` on **`520 / 997` (`52.16%`)** of villages at `t=0` and falsely marks `48` CTM-feasible villages as infeasible (`91` under BPR `6x`).
- **Peak-surge optimism & entrapment:** Under a `1.5x` shock across `762` BPR-4x-feasible village-trips, BPR `4x` **overestimates PNR by `>60 s` on `599 / 762` (`78.61%`)** trips and falsely certifies `48 / 762` (`6.30%`) as zero-exposure safe. Physically replaying BPR-4x fleet plans on nominal `1.0x` Dynamic CTM causes **`4` real entrapments** and **`104` lost resident pickups** (`1,197 -> 1,093`).
- **Police setup-delay erosion:** Increasing Police contraflow setup delay from `0 s -> 600 s -> 1,200 s` cuts mean peak network queue relief from **`11.92% -> 9.45% -> 4.13%`** (erasing `93%–98%` of peak queue relief on Camp Fire `07:30–08:30 PST`) and cuts dynamic Police pickup gain by **`38.4%`** (`+125 -> +117 -> +77` residents).

### 6.4 25-Member Stochastic Ensemble & 3,200-World Breakdown Sweep (Experiment II, Parts B–C)

Table 3 compares all planning policies across `300` calibration and `120` held-out OOS stochastic worlds (observed ECMWF IFS / Jarbo Gap winds, $\pm 25^\circ$ wind shift, `500–2,000 m` ember spotting, `-50%` smoke ring).

| Policy | Calibration Zero-Entrap. (`300w`, `95%` CI) | OOS Zero-Entrap. (`120w`, `95%` CI) | OOS Entrapments | OOS Realized Res. (12 Snaps) | OOS Optimism Gap |
| :--- | :---: | :---: | :---: | :---: | :---: |
| `E4`: Siloed Human (`H1` + `H_POL`) | `16.0%` `[12.3, 20.6]%` | `19.2%` `[13.1, 27.1]%` | `160` | `346.5` | `64.6%` |
| `E1`: Deterministic Nominal (`1.0x` BPR) | `25.7%` `[21.1, 30.9]%` | `28.3%` `[21.0, 37.0]%` | `138` | `558.3` | `46.1%` |
| `E2`: Sprint 6 Static `2.0x` PNR | `90.0%` `[86.1, 92.9]%` | `89.2%` `[82.3, 93.6]%` | `14` | `713.2` | `5.5%` |
| `E3_cc95`: 95% Chance-Constrained + CTM + Smoke | `98.3%` `[96.2, 99.3]%` | `97.5%` `[92.9, 99.1]%` | `3` | `714.6` | `1.4%` |
| **`E3_cc100`: Quantile Envelope + CTM + Smoke + Green** | **`100.0%` `[98.7, 100.0]%`** | **`99.2%` `[95.4, 99.9]%`** | **`1`** | **`730.4`** | **`0.8%`** |

In the `4 x 4` physical breakdown sweep across `{500, 1000, 1500, 2000} m` spotting and `{0%, 25%, 50%, 70%}` smoke slowdown (`1,600` calibration + `1,600` unseen OOS worlds across 4 high-intensity snapshots):
- Static `E2` breaches a `5%` entrapment tolerance immediately at `(500 m, 0% smoke)` (`8.0%` OOS) and degrades to **`24.0%` OOS entrapment** at `(2,000 m, -70% smoke)` (`17.00%` pooled, `272/1,600`).
- **Ensemble PNR alone (`E3_noGr`)** reduces pooled OOS entrapment by `91.2%` down to `1.50%` (`24/1,600`).
- Adding **Green Pre-Staging (`E3_Gr+Ens`)** cuts OOS entrapment another `70.8%` down to **`0.44%` (`7/1,600`, 95% CI `[0.21%, 0.90%]`; `0/1,600` calibration)** while lifting mean 4-snapshot realized throughput by **`+17.9%`** (`201.6 -> 237.7` residents).

### 6.5 Reviewer-Proofing: Sample Complexity, Closed-Loop Replanning, Sensitivity Ablations & Cross-Topology Generalization (Experiment III)

To address scenario-optimization convergence, live recourse, parameter robustness, and structural generalization beyond Uiseong and Paradise, Experiment III evaluates four targeted studies (all in simulated scenarios on reconstructed fire timing or synthetic networks):

- **Scenario-Optimization Sample Complexity (`M in {10, 25, 50, 100}`, `800` Simulated OOS Worlds):** Across four high-intensity reconstructed snapshots (`200` fixed simulated OOS worlds each), OOS entrapment in simulated scenarios drops from `136/800` (`17.00%`, CI `[14.56, 19.76]%`) under static `E2` (`M=0`) to `2/800` (`0.25%`) at `M=10`, `3/800` (`0.38%`) at `M=25`, and **`0/800` (`0.00%`, 95% Wilson CI `[0.00, 0.48]%` in simulated scenarios)** at both **`M=50`** (`53.4 s` mean calibration) and **`M=100`** (`104.6 s`), with effective support complexity $\hat{d} = (M+1)\hat{\epsilon} \le 0.10 \ll 1$. Simulated realized throughput does not collapse (`226.9 -> 222.9 -> 219.0 -> 211.0` residents, retaining `96.5%` at `M=50` and strictly beating `E2`'s `196.7` at every `M`), while optimism gap reaches `0.00%`.
- **Strictly Causal Closed-Loop Online Replanning (`120` Held-Out Exp II Simulated OOS Worlds):** Assimilating only observed road blockages, causal `p95` flank acceleration, and already-ignited spots (zero clairvoyance, verified by unit tests) closes `E3_cc100`'s residual spotting tail from `119/120` (`99.2%`, `1` entrapment) to **`120/120` (`100.0%`, 95% CI `[96.9, 100.0]%`, `0` entrapments in simulated scenarios)** at both `600 s` and `300 s` cadences, with online replanning latency **`178.6 ms` median / `408.2 ms` p95 / `1,045.2 ms` max** (`287x` faster than the 5-minute cadence). Adding 5-minute replanning to static `E2` cuts simulated entrapments from `14 -> 3` but still suffers `3/10` entrapments on Uiseong `14:00 KST`, proving both ensemble pre-planning and closed-loop recourse are necessary in these scenarios. Honestly, strictly causal worst-flank tightening triggers `72` proactive aborts (`0.60`/world), trading `12.7%` of open-loop throughput (`730.4 -> 637.8` residents at `300 s`).
- **Resource & Parameter Sensitivity Ablation (`56` Cells, `0` Monotonicity Violations):** Sweeping fleet size `F in {1, 2, 4, 8}` scales CTM pickups `33 -> 53 -> 82 -> 113` (`258 -> 407 -> 593 -> 817` simulated residents, `0` violations), pinpointing exact corridor saturation on Uiseong `18:00 KST` (`165/165 = 100.0%` of feasible demand at `F=8`, `3.0` marginal res/van) while Paradise remains van-limited (`28.7%–29.6%`). Sweeping `L in {500, 1000, 2000} m` confirms `L = 1,000 m` under `G3r` is the structural optimum (`403` residents, `6` trapped rescued vs. `394` at `500 m` and `5` trapped at `2,000 m`). Loading dwell `300 s` and `600 s` match at `403` residents while `900 s` drops `-13.2%` (`350`); crews `K in {0, 1, 2, 3}` scale monotonically `382 -> 390 -> 403` (`+2` trapped rescued) and saturate at `K=2` under `F=2`.
- **Cross-Topology Generalization (`3 x 20,000`-Edge WUI Archetypes):** Across `T1` Single-Canyon Mountain Valley (`100.0%` single-exit), `T2` Coastal Bottleneck (`85.5%`), and `T3` Suburban WUI Grid (`0.0%`), **`E3_cc100`** achieves **`75/75` (`100.0%`)** calibration and **`30/30` (`100.0%`, 95% CI `[88.6, 100.0]%`, `0` entrapments in simulated scenarios)** held-out OOS zero-entrapment (`337.6` OOS residents, `0.7%` gap), dominating `E2` (`27/30`, `3` entrapments, `289.7` res), `E1` (`13/30`, `23` entrapments, `249.9` res), and `E4` (`9/30`, `27` entrapments, `45.2` res, `0/30` crew reachability). All **`36/36` (`100.0%`)** exported `exp3__*.json` certificates pass standalone zero-solver-import `verify_coupled_certificate.py` (`90/90` repo certificates `[VALID]`, `52/52` pytest pass). Hydrodynamically, upstream contraflow induces a slight `-0.55%` Braess-like merge queue uptick on pure single-exit `T1` while cutting peak queue by **`23.83%`** on redundant grid `T3`.

---

## 7. Operational Protocol, Honest Limitations & Conclusion

### 7.1 Two-Tier Operational Workflow (Green Auto-Prep vs. Red Commander Sign-Off)

Because extreme wind hours trigger the `kcf-abstain` **human review** gate (`10/12` historical snapshots) and every baseline-trapped rescue carries `11–19 min` of controlled exposure past unheld PNR, the framework separates decisions into two operational tiers:
- **Green Auto-Prep (Zero Life Risk):** Software automatically stages county vans at `2.0x`/ensemble-safe hubs (cutting `10.0–22.6 min` of outbound drive time and `70.8%` of residual OOS entrapment) and dispatches 1-tap village-head SMS headcount and road-passability checks.
- **Red Commander Sign-Off (Human-Only Life-Safety Decisions):** Forest Service road holds, Police contraflow deployment, and bounded-exposure trapped-village rescues (`<= 20 min` exposure) require explicit Incident Commander authorization backed by standalone-verified JSON certificates and radio confirmation from holding crews.

### 7.2 Honest Limitations and Extensions

1. **Input Uncertainty vs. Mathematical Exactness:** The routing, MILP, and PNR certificates are mathematically exact for their hazard inputs; the fire forecast and safety buffer remain approximate. No agency has deployed or approved this system, and all evaluations are historical replays or synthetic benchmarks.
2. **Closed-Loop Conservatism vs. Throughput:** While `M=50` open-loop calibration (`0/800` OOS entrapments in simulated scenarios) and `300 s` strictly causal closed-loop replanning (`120/120`, `0` entrapments in simulated scenarios) eliminate the residual `M=25` spotting tail in these simulations, causal `p95` worst-flank tightening trades `12.7%` of open-loop realized throughput via proactive aborts (`72` aborts across `120` worlds). Integrating live aerial IR perimeter polygons could narrow this conservatism gap.
3. **Macroscopic Traffic Abstraction:** CTM models arterial queues at `350 m` cell resolution without microscopic lane-changing or signal phases.
4. **Extension to Unholdable Cutoffs (Tier 3, Appendix):** For the `427` `CAUSE_UNHOLDABLE_CUTOFF` village-snapshots where ground Tiers 0–2 cannot succeed, supplementary experiments with weather/night-gated helicopter MILP (`20 m/s` VFR ceiling) honestly ground `12/12` extreme snapshots (`96/96 h`), certify `24` grounded pockets via `<= 2 km` foot-walk Temporary Refuge Areas (TRAs), quantify NVG (`+24` villages) and `25 m/s` (`+44` villages) sensitivity, and emit verifiable `PRE_FIRE_EVAC_REQUIRED` proofs for the remaining pockets.

### 7.3 Conclusion

Coupling exact $k$-token parametric corridor defense (`P3`), strictly monotone multi-trip MILP scheduling, hydrodynamic CTM queue spillback, ensemble abort-safe PNR certification, and sub-second causal closed-loop replanning turns fragmented wildfire evacuation heuristics into an auditable multi-agency decision engine. Across 12 reconstructed snapshots of the 2025 Uiseong-Andong and 2018 Camp Fire disasters plus three 20k-edge synthetic WUI archetypes, this framework runs on a single laptop, passes `1,244/1,244` exhaustive replay certificates and `90/90` milestone/topology certificates through a standalone zero-solver-import verifier, achieves a `100%` code-level mutation kill score (`37/37`), reaches `0/800` OOS entrapment at `M=50` calibration members in simulated scenarios, and eliminates the residual `M=25` spotting tail to `120/120` (`0` entrapments in simulated scenarios) under 5-minute online replanning.

**Reproducibility & AI-Use Disclosure:** All code, synthetic fuzzers, mutation harnesses, and verified certificates are archived at `https://github.com/Sparkxt-0318/wildfireguardian` (branch `research/coupled-defense-2026-11-30`). `[Author to insert finalized AI-assistance disclosure statement prior to submission.]`

---

## References

- Dibbelt, J., Pajor, T., Strasser, B., and Wagner, D. (2018). Connection Scan Algorithm. *ACM Journal of Experimental Algorithmics*, 23, 1–56. *(Verify exact volume/pages before camera-ready.)*
- McConnell, R. M., Mehlhorn, K., Näher, S., and Schweitzer, P. (2011). Certifying algorithms. *Computer Science Review*, 5(2), 119–161.
- Phillips, M., and Likhachev, M. (2011). SIPP: Safe Interval Path Planning for Dynamic Environments. *IEEE ICRA*.
- Rohaert, A. (2025). *Driving Behaviour During Wildfire Evacuation*. Doctoral Dissertation, Lund University.
- Shahparvari, S., and Abbasi, B. (2017). Robust stochastic vehicle routing and scheduling for bushfire emergency evacuation: An Australian case study. *Transportation Research Part A*, 104, 32–49.
- Thompson, M. P., et al. (2020). Pre-season fire management planning: The use of Potential Operational Delineations (PODs) to prepare for wildland fire events. *International Journal of Wildland Fire*.
- Vitali, A., Riff, M.-C., and Montero, E. (2017). Solving the bus evacuation problem in the Great Fire of Valparaiso. *IEEE CEC*.
- Young, J. D., et al. (2024). A causal assessment of pre-fire mitigation and wildfire suppression. *Forest Policy and Economics*, 169, 103351.
- Zhou, S., et al. (2019). A spatial optimization model for resource allocation for wildfire suppression and resident evacuation. *Computers & Industrial Engineering*, 138, 106101.

---

## Appendix: Supplementary Verification & Extension Tables

### A.1 Summary of All 37 Code-Level Semantic Mutants (`EXPERIMENT_I_VERIFICATION_REPORT.md`)

| Module | Mutants | Killed Before (`32` tests) | Killed After (`42` tests) | Key Survivor Gaps Closed by `tests/test_mutation_killers.py` |
| :--- | :---: | :---: | :---: | :--- |
| `src/solvers.py` | `10` | `9` (`90.0%`) | **`10` (`100.0%`)** | Reopening intermediate-edge blocking subtraction (`SOL_07`) |
| `src/fleet_milp.py` | `9` | `6` (`66.7%`) | **`9` (`100.0%`)** | Stage 1->2 pickup lock (`MILP_04`), Stage 0 equity sign (`MILP_06`), tail hazard/abort checks (`MILP_07`) |
| `src/abort_safety.py` | `6` | `5` (`83.3%`) | **`6` (`100.0%`)** | Conservative acceleration & early-shift tightening in `g_env` (`PNR_04`) |
| `src/diagnosis.py` | `3` | `3` (`100.0%`) | **`3` (`100.0%`)** | All 5 classes & `a=0` checks killed initially |
| `src/traffic_contraflow.py` | `4` | `2` (`50.0%`) | **`4` (`100.0%`)** | 10-min Police arrival buffer (`TRAF_04`), dominating-graph replay (`TRAF_07`) |
| `verify_coupled_certificate.py` | `5` | `3` (`60.0%`) | **`5` (`100.0%`)** | Forbidden turn in witness (`VCC_02`), expired/non-improving leave-by (`VCC_04`) |
| **Total** | **`37`** | **`28 / 37` (`75.68%`)** | **`37 / 37` (`100.00%`)** | **`0` non-equivalent survivors (`48/48` tests passing)** |

### A.2 Supplementary Tier 3 Extension: Weather-Gated Aviation & Local TRA (`FULL_LOOP_ESCALATION_REPORT.md`)

On the `427` `CAUSE_UNHOLDABLE_CUTOFF` village-snapshots (`263` already inside burned area `a=0` + `164` active pockets) across all 12 snapshots:
- **Standard `20 m/s` VFR ceiling:** `0/12` snapshots flyable (`96/96 h` grounded by night VFR or high winds); `<= 2 km` foot-walk TRAs (`1.2 m/s`) certify **`24` grounded pockets** (`14` at Camp `09:00 PST`, `4` each at Uiseong `18:00` and `21:00 KST`), leaving `403` with auditable `PRE_FIRE_EVAC_REQUIRED` proofs.
- **NVG & Heavy-Lift Sensitivity (`H_heli = 2`):** Enabling NVG at `20 m/s` unlocks Uiseong `00:00/01:00 KST` (`+24` villages, `144` residents); `25 m/s` daytime VFR unlocks Camp Fire (`+44` pockets, `476` residents); `25 m/s + NVG` reaches `76` villages (`715` residents) while peak Uiseong `12:00–18:00 KST` (`26.8–33.2 m/s`) remains strictly grounded.
