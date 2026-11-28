# Morning Decision Report: Coupled Wildfire Corridor Defense & Multi-Trip Assisted Evacuation

**Experiment Repository:** `/Users/jp/Desktop/wfg-exp-coupled-defense`  
**Core Algorithm:** *k-Token Parametric Backward Interval Search + Minimal Blocking-Corridor Hypergraph coupled to Multi-Trip Assisted Pickup*  
**Real-Event Testbeds:** Uiseong-Andong Wildfire (25 March 2025, 8 snapshots across `fire_discs` and `choi_raster`) and Camp Fire / Paradise (8 November 2018, 4 snapshots from NIST TN 2135 arrival field on Overture 2026-10-21.0 road network)  
**Environment Note:** `/Users/jp/wildfireguardian-keys/keys.env` was not reachable on this host; no external API keys were required because all runs used read-only local data from `/Users/jp/Desktop/wildfire`, read-only reference files from `/Users/jp/wildfireguardian-forecast`, and anonymous public Overture Maps S3 parquet partitions.

---

## 1. Executive Summary

### Top 2 Recommended Algorithm Architectures

1. **Recommended Production Architecture — `G3r_1000m + P3 (k=2) + Hypergraph-Aware SYNERGY + Crew Reachability + Extreme-Regime Gate`:**
   - **Corridor Abstraction (`G3r_1000m`):** Contiguous fire-front cut-segments with 1,000 m length budget, partitioned by crew reachability status before clustering to prevent unreachable imminent edges from poisoning adjacent reachable corridors. Compresses raw OSM/Overture edges by **16.7×** on rural Uiseong-Andong (`484` mean corridors) and **3.4×** on suburban Paradise (`860` mean corridors), outperforming `G1`, `G2`, `G4a`, `G4b`, and unpartitioned `G3_1000m`.
   - **Core Solver (`P3`, k=2):** Single-pass k-Token Parametric Backward Interval Search with exact forward-backward round-trip coupling (`depot -> village -> loading dwell -> shelter`). Computes exact minimum hold durations $\Delta_t^*(C)$ for all $k \in \{1, 2\}$ corridor sets in **38–110 ms** single-core on 23k-node road graphs.
   - **Joint Fleet-Crew Selector (`SYNERGY`):** Hypergraph-guided marginal + 2-corridor synergy pair selector with multi-ordering certified dynamic dispatch and wasted-hold pruning. Runs in **2.53 s** mean wall time per snapshot and **matched `EXACT_ILP` on certified pickups across 42/42 (100%) Part 3 benchmark instances** while beating `GREEDY` by **+26.1%** additional pickups (`+29` vs `+23` with crew reachability ON) and cutting wasted holds by **66%** (`12.5%` vs `36.8%`).
   - **Operational Defendability Gates:** Enforces the 15-minute crew reachability safety buffer before fire arrival and separates `kcf-abstain` extreme-regime hours for mandatory **human review**.

2. **Recommended Offline / Certification Architecture — `G3r_1000m + P3 (k=2) + EXACT_ILP (HiGHS)` + `verify_coupled_certificate.py`:**
   - Uses the identical `G3r_1000m` hypergraph and `P3 (k=2)` front end, replacing `SYNERGY` with HiGHS MILP + bounded branch-and-bound on the compressed hypergraph (8 s per-snapshot time cap; mean runtime **4.14 s**).
   - Matches `SYNERGY` on certified pickups across all 42 Part 3 rows and improves tie-breaking (+1 village unlocked, +16.8 crew-minutes saved in the filter-OFF suite). Pairs with the standalone stdlib-only [verify_coupled_certificate.py](file:///Users/jp/Desktop/wfg-exp-coupled-defense/verify_coupled_certificate.py) (zero solver imports) to produce independently checkable proof certificates for every recommended hold.

### Verdict: Does P3 Cleanly Beat P2 and P1?

**Yes — decisively at $k=2$ and on exactness, with one bounded memory tradeoff:**

- **Exactness (0/2,400 Disagreements):** Tested against a pure exhaustive state-space brute-force oracle ([src/oracle.py](file:///Users/jp/Desktop/wfg-exp-coupled-defense/src/oracle.py)) across **2,400 random dynamic graphs** (**4,192** village queries spanning permanent blocking, road reopenings, late shelters, forbidden turns, and forced 2-corridor bottlenecks), **P3-General (2,400/2,400)**, **P3-Prefix (1,200/1,200)**, and **P2-Exact (2,400/2,400)** achieved **0 disagreements** ([oracle_verification.json](file:///Users/jp/Desktop/wfg-exp-coupled-defense/results/oracle_verification.json)). All **300/300** synthetic certificates passed standalone verification and **90/90 (100%)** adversarial mutant certificates were rejected.
- **Speed at $k=2$ (350× to 2,860× faster than P2; >140,000× faster than P1):**
  - On Uiseong-Andong `12:00 KST` (`G3_1000m`, 433 corridors, 93,528 pairs): **P3 takes 0.074 s cold / 0.110 s warm** vs **P2-Exact 38.1 s** (~350–525× slower), **P2-Discrete 46.9 s**, and **P1-Discrete 16,039 s (~4.5 hours projected)**.
  - On Camp Fire `09:00 PST` (`G3_1000m`, 856 corridors, 365,940 pairs): **P3 takes 0.047 s cold / 0.046 s warm** vs **P2-Exact 130.0 s** (**2,856× slower**), **P2-Discrete 138.7 s**, and **P1-Discrete 69,875 s (~19.4 hours projected)**.
  - On Camp Fire `09:00 PST` (`G2`, 2,382 corridors, 2.84M pairs): **P3 finishes exact $k=2$ in 0.038 s**.
- **Speed at $k=1$:** P3 (`27–36 ms`) and P2-Exact (`22–31 ms`) are effectively tied (both **140×–5,300× faster than P1**), while P3 returns the complete continuous leave-by curve and minimal hypergraph in a single backward pass.
- **Discretization Gap Eliminated:** Across 17 real trapped-village unlocks, **11/17** require 2-corridor synergy, **4/17** need holds $\le 25$ minutes (down to `2.18 min` and `5.72 min`), **1/17** (`Concow Road`, `62.6 min`) is **completely missed** by P1's `{15, 30, 60}` min grid, and discrete rounding wastes **109.37 crew-minutes** across those 16 grid-feasible unlocks alone.
- **Memory Tradeoff (Honest Caveat):** Peak Python `tracemalloc` heap for P3 is **14.7–40.1 MiB** vs **2.6–3.2 MiB** for P2 (a 5–13× multiplier from holding active $k$-token Pareto label frontiers in Python dictionaries). Under 45 MiB is negligible on modern hardware, though a compiled C++/Rust implementation would shrink it further.

### Headline Real-Event Bake-Off Result (`K=2` crews, `F=2` vans, `C_van=8`, `tau_load=600s`, Crew Reachability Filter ON)

| Event (Snapshots) | Method | Certified Pickups (vs Base) | Villages Unlocked | Leave-By Gained (min) | Crew-Min Saved vs 60m | Wasted Holds (Rate) |
| :--- | :--- | :---: | :---: | :---: | :---: | :---: |
| **Uiseong-Andong** (8 snaps, Base=116) | **Coupled `SYNERGY` / `EXACT_ILP`** | **123 (+7)** | **3** | **+172.6** | **170.5** | **0 / 5 (0.0%)** |
| Uiseong-Andong (8 snaps) | Coupled `GREEDY` | 120 (+4) | 3 | +98.2 | 117.0 | 0 / 3 (0.0%) |
| Uiseong-Andong (8 snaps) | `H1` Nearest-Fire Triage | 116 (+0) | 0 | +1.0 | 0.0 | 16 / 16 (100.0%) |
| Uiseong-Andong (8 snaps) | `H2` Village-Entrance Triage | 116 (+0) | 0 | +0.5 | 0.0 | 16 / 16 (100.0%) |
| Uiseong-Andong (8 snaps) | `H3` Siloed Agencies | 115 (-1 net, +1 best snap) | 2 | +22.2 | 39.6 | 15 / 16 (93.8%) |
| **Camp Fire** (4 snaps, Base=82) | **Coupled `SYNERGY` / `EXACT_ILP`** | **90 (+8)** | **14** | **+105.8** | **237.4** | **1 / 6 (16.7%)** |
| Camp Fire (4 snaps) | Coupled `GREEDY` | 89 (+7) | 15 | +77.3 | 260.6 | 3 / 6 (50.0%) |
| Camp Fire (4 snaps) | `H1` Nearest-Fire Triage | 82 (+0) | 0 | +0.0 | 0.0 | 8 / 8 (100.0%) |
| Camp Fire (4 snaps) | `H2` Village-Entrance Triage | 82 (+0) | 0 | +0.4 | 0.0 | 8 / 8 (100.0%) |
| Camp Fire (4 snaps) | `H3` Siloed Agencies | 82 (+0) | 0 | +1.0 | 0.0 | 8 / 8 (100.0%) |

Across both wildfires combined (12 real snapshots, filter ON), the coupled hypergraph algorithm achieves **+15 additional certified round-trip pickups**, **17 villages unlocked**, **+278.4 minutes** of certified leave-by time gained, and **407.8 crew-minutes saved** vs 60-minute holds with only **1/11 (9.1%)** marginal wasted holds — while `H1` and `H2` both achieve **+0 additional pickups** with **24/24 (100%) wasted holds**, and `H3` achieves **-1 net pickups** with **23/24 (95.8%) wasted holds**. All **10/10** exported real-event certificates passed independent CLI verification via [verify_coupled_certificate.py](file:///Users/jp/Desktop/wfg-exp-coupled-defense/verify_coupled_certificate.py).

---

## 2. Full Comparison Tables

### 2.1 Part 1: Corridor Abstraction Comparison (`G1` to `G4` + `G3r_1000m`)

Evaluated over 8 real-event snapshots (4 Uiseong-Andong: `00:00`, `12:00`, `15:00` `fire_discs` + `21:00` `choi_raster`; 4 Camp Fire: `07:30`, `08:00`, `08:30`, `09:00 PST`) with `K=2, F=2, C_van=8, tau_load=600s`, crew reachability filter ON. Source: [part1_corridors.json](file:///Users/jp/Desktop/wfg-exp-coupled-defense/results/part1_corridors.json).

#### Table 1A — Uiseong-Andong (4 Snapshots, 23,158 nodes / 43,826 directed edges; rural tree-like valleys)

| Strategy | Mean Corridors | Compression vs G1 | Median Length (m) | Mean Crew-Reachable (%) | Sum Trapped Unlocked (k=1) | Sum Trapped Synergy (k=2 only) | Sum Add. Pickups (`K=2`) | Sum Wasted Holds | Mean P3 (`k=2`) Time (ms) |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `G1` (Single OSM edge) | 8,085.8 | 1.0× | 26 | 56.4% | 0 | 0 | +2 | 0 | 39.7 |
| `G2` (Topological super-edges) | 1,028.5 | 8.0× | 117 | 46.1% | 2 | 1 | **+5** | 0 | 51.2 |
| `G3_250m` | 1,601.8 | 5.0× | 223 | 55.2% | 1 | 0 | +3 | 0 | 51.2 |
| `G3_500m` | 858.5 | 9.4× | 459 | 54.2% | 1 | 2 | +3 | 0 | 59.2 |
| `G3_1000m` | 473.5 | 17.0× | 890 | 53.9% | 1 | 2 | +3 | 0 | 70.0 |
| `G3_2000m` | 295.8 | 27.2× | 916 | 49.0% | 1 | 3 | +2 | 0 | 98.0 |
| **`G3r_1000m` (Reachability-aware)** | **484.2** | **16.7×** | **846** | **54.0%** | **1** | **2** | **+4** | **0** | **98.5** |
| `G4a` (Static bridges) | 41.2 | 204.7× | 691 | 73.7% | 1 | 0 | +4 | 0 | 25.5 |
| `G4b` (Dynamic bridges) | 67.5 | 121.1× | 461 | 78.1% | 2 | 0 | +4 | 0 | 27.6 |

#### Table 1B — Camp Fire / Paradise (4 Snapshots, 14,440 nodes / 32,722 directed edges; suburban multi-exit grid)

| Strategy | Mean Corridors | Compression vs G1 | Median Length (m) | Mean Crew-Reachable (%) | Sum Trapped Unlocked (k=1) | Sum Trapped Synergy (k=2 only) | Sum Add. Pickups (`K=2`) | Sum Wasted Holds | Mean P3 (`k=2`) Time (ms) |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `G1` (Single OSM edge) | 2,921.8 | 1.0× | 101 | 92.1% | 4 | 3 | +6 | 0 | 41.6 |
| `G2` (Topological super-edges) | 2,384.2 | 1.2× | 123 | 92.1% | 7 | 0 | +6 | 0 | 82.4 |
| `G3_250m` | 1,780.2 | 1.6× | 216 | 91.6% | 4 | 3 | +6 | 0 | 44.0 |
| **`G3_500m`** | **1,191.0** | **2.5×** | **401** | **91.0%** | **4** | **3** | **+8** | **0** | **47.9** |
| **`G3_1000m`** | **854.8** | **3.4×** | **367** | **90.9%** | **6** | **10** | **+8** | **1** | **55.5** |
| `G3_2000m` | 666.8 | 4.4× | 268 | 90.9% | 13 | 3 | +8 | 1 | 73.6 |
| **`G3r_1000m` (Reachability-aware)** | **859.5** | **3.4×** | **360** | **91.3%** | **6** | **10** | **+8** | **1** | **125.3** |
| `G4a` (Static bridges) | 105.8 | 27.7× | 118 | 87.5% | 4 | 0 | +1 | 0 | 27.6 |
| `G4b` (Dynamic bridges) | 250.8 | 11.7× | 130 | 92.6% | 5 | 0 | +1 | 2 | 29.4 |

**Key Takeaways from Part 1:**
- `G1` fails due to severe edge fragmentation (26 m median on OSM Uiseong: holding one 26 m segment leaves adjacent edges blocked, yielding `0` trapped village unlocks on Uiseong and `+0` pickups at `21:00 KST`).
- `G2` compresses rural chains (`8.0×`) well but barely compresses suburban grids (`1.2×` on Paradise, `2,384` corridors) and misses the 7-neighborhood Clark Rd unlock at `09:00 PST`.
- `G4a`/`G4b` excel on rural tree-like valleys (`121×–205×` compression, `26–28 ms` runtime, `+4` pickups on Uiseong) but collapse on multi-exit suburban grids (`+1` total across 4 Camp Fire snapshots, `+0` on `08:00`, `08:30`, `09:00 PST`) because redundant suburban streets are rarely single-edge graph bridges until multiple exits are already blocked simultaneously.
- **`G3r_1000m`** (and `G3_500m`) combine high cross-topology pickup performance (`+12` total pickups across both events for `G3r_1000m`, `+11` for `G3_500m` and `G3_1000m`) with operational POD-scale hold segments (`360–846 m` median). Specifically, on Uiseong `00:00 KST`, unpartitioned `G3_1000m` and `G3_2000m` suffered from *reachability poisoning* (merging an unreachable edge with a reachable edge disqualified the whole corridor, dropping gain from `+1` to `+0`), which `G3r_1000m` cleanly eliminated (`12 -> 13 (+1)`).

---

### 2.2 Part 2: Oracle Verification, Solver Runtime/Memory (`P1` vs `P2` vs `P3`), and Discretization Gap

#### Table 2A — Exhaustive Brute-Force Oracle Verification ([oracle_verification.json](file:///Users/jp/Desktop/wfg-exp-coupled-defense/results/oracle_verification.json))

| Verification Suite | Graphs / Items Tested | Village Queries | Synergy / Edge Cases Found | Disagreements / Failures |
| :--- | :---: | :---: | :---: | :---: |
| Regime A: Permanent Blocking (`P3-Prefix`, `P3-General`, `P2-Exact`, `P1/P2-Discrete`) | 600 graphs | ~1,048 | Monotone fire arrival & waiting | **0** |
| Regime B: Road Reopenings, Waiting & Late Shelters (`P3-General`, `P2-Exact`) | 600 graphs | ~1,048 | Non-monotone blocking intervals | **0** |
| Regime C: Forced 2-Corridor Bottlenecks (`P3-Prefix`, `P3-General`, `P2-Exact`) | 600 graphs | ~1,048 | **1,206** synergy-only villages, **53** multi-point 2D Pareto frontiers | **0** |
| Regime D: Adversarial (Forbidden Turns, $a=0$ Imminent Blocks, Multi-Trip Loops) | 600 graphs | ~1,048 | Turn-prohibition + wait-closure checks | **0** |
| **Total Oracle Benchmark** | **2,400 graphs** | **4,192** | `P3-General` 2,400, `P3-Prefix` 1,200, `P2-Exact` 2,400, `P1/P2-Disc` 800 | **0 disagreements** |
| Standalone Certificate Checker (`verify_coupled_certificate.py`) — Valid Certs | 300 synthetic + 10 real | — | Checks (i) base expiry/infeasibility, (ii) witness route, (iii) 1-s minimality | **0 failures (310/310)** |
| Standalone Certificate Checker — Adversarial Mutant Certs | 90 mutants | — | Perturbed $\Delta_t^* - 1$, fake routes, wrong $T_0$, invalid dwell | **90/90 caught (100%)** |

#### Table 2B — Single-Core Runtime (Cold & Warm) and Peak Memory: `P1` vs `P2` vs `P3`

All timings measured single-core (`OMP_NUM_THREADS=1`), un-instrumented cold subprocesses (`cold`), median of warm trials (`warm`), and isolated `tracemalloc` peak heap (`peak MiB`). Entries marked `*` are projected linearly from measured candidate subsets where full enumeration would take minutes to hours. Source: [part2_solvers_benchmark.json](file:///Users/jp/Desktop/wfg-exp-coupled-defense/results/part2_solvers_benchmark.json).

| Benchmark Case (Nodes / Corridors / Pairs) | Method | $k$ | Cold Wall Time (s) | Warm Median Time (s) | Peak Mem (MiB) | Speedup of `P3` vs Method (Warm) |
| :--- | :--- | :---: | :---: | :---: | :---: | :---: |
| **Uiseong 12:00 KST `G4b`** (23k / 67 / 2,211) | `P1_discrete` | 1 | 3.8676 | 3.8509 | 3.22 | 145× |
| | `P2_discrete` | 1 | 0.0276 | 0.0266 | 3.15 | 1.0× |
| | `P2_exact` | 1 | 0.0226 | 0.0223 | 3.15 | 0.84× |
| | **`P3_parametric`** | **1** | **0.0279** | **0.0266** | **20.26** | **1.0×** |
| | `P1_discrete` | 2 | 385.85* | 386.86* | 3.23 | 13,816× |
| | `P2_discrete` | 2 | 1.7656* | 1.7442* | 3.15 | 62.3× |
| | `P2_exact` | 2 | 0.6548* | 0.6291* | 3.15 | 22.5× |
| | **`P3_parametric`** | **2** | **0.0293** | **0.0280** | **21.49** | **1.0×** |
| **Uiseong 12:00 KST `G3_1000m`** (23k / 433 / 93,528) | `P1_discrete` | 1 | 24.54* | 24.83* | 3.23 | 697× |
| | `P2_discrete` | 1 | 0.0489 | 0.0481 | 3.16 | 1.35× |
| | `P2_exact` | 1 | 0.0323 | 0.0313 | 3.16 | 0.88× |
| | **`P3_parametric`** | **1** | **0.0364** | **0.0356** | **24.67** | **1.0×** |
| | `P1_discrete` | 2 | 16,152.8* | 16,038.7* | 3.23 | 146,072× |
| | `P2_discrete` | 2 | 47.65* | 46.90* | 3.16 | 427× |
| | `P2_exact` | 2 | 38.82* | 38.07* | 3.16 | 347× |
| | **`P3_parametric`** | **2** | **0.0738** | **0.1098** | **40.09** | **1.0×** |
| **Uiseong 21:00 KST `choi` `G3_1000m`** (23k / 442 / 97,461) | `P1_discrete` | 1 | 21.20* | 21.42* | 2.90 | 659× |
| | `P2_exact` | 1 | 0.0278 | 0.0278 | 2.84 | 0.86× |
| | **`P3_parametric`** | **1** | **0.0323** | **0.0325** | **25.02** | **1.0×** |
| | `P2_discrete` | 2 | 50.57* | 49.48* | 2.84 | 529× |
| | **`P3_parametric`** | **2** | **0.0577** | **0.0935** | **35.77** | **1.0×** |
| **Camp 08:30 PST `G4b`** (14k / 249 / 30,876) | `P1_discrete` | 1 | 16.15* | 16.24* | 2.79 | 591× |
| | `P2_exact` | 1 | 0.0246 | 0.0250 | 2.64 | 0.91× |
| | **`P3_parametric`** | **1** | **0.0286** | **0.0275** | **14.74** | **1.0×** |
| | `P2_discrete` | 2 | 171.07* | 169.55* | 2.69 | 5,887× |
| | **`P3_parametric`** | **2** | **0.0299** | **0.0288** | **15.53** | **1.0×** |
| **Camp 09:00 PST `G3_1000m`** (14k / 856 / 365,940) | `P1_discrete` | 1 | 56.17* | 54.57* | 2.79 | 1,825× |
| | `P2_discrete` | 1 | 0.0373 | 0.0357 | 2.71 | 1.19× |
| | `P2_exact` | 1 | 0.0284 | 0.0271 | 2.69 | 0.91× |
| | **`P3_parametric`** | **1** | **0.0310** | **0.0299** | **15.88** | **1.0×** |
| | `P1_discrete` | 2 | 68,973.4* | 69,874.6* | 2.79 | 1,535,706× |
| | `P2_discrete` | 2 | 140.22* | 138.75* | 2.71 | 3,049× |
| | `P2_exact` | 2 | 135.12* | 129.96* | 2.69 | 2,856× |
| | **`P3_parametric`** | **2** | **0.0467** | **0.0455** | **22.38** | **1.0×** |
| **Camp 09:00 PST `G2`** (14k / 2,382 / 2,835,771) | `P1_discrete` | 1 | 148.79* | 153.36* | 2.83 | 5,252× |
| | `P2_exact` | 1 | 0.0296 | 0.0290 | 2.69 | 0.99× |
| | **`P3_parametric`** | **1** | **0.0305** | **0.0292** | **15.54** | **1.0×** |
| | **`P3_parametric`** | **2** | **0.0381** | **0.0381** | **19.89** | **1.0×** |

#### Table 2C — Exact $\Delta_t^*$ vs Discrete `{15, 30, 60}` min Grid (17 Real Trapped-Village Unlocks)

| Metric Across 17 Sampled Real Trapped-Village Unlocks | Value | Representative Examples |
| :--- | :---: | :--- |
| Unlocks requiring 2-corridor synergy ($k=2$) | **11 / 17 (64.7%)** | `사촌리`, `Concow Rd / Jeffrey Pine Ln`, `Kakini Rd`, 7 Clark Rd neighborhoods |
| Unlocks requiring short holds ($\le 25$ min) | **4 / 17 (23.5%)** | `Kilcrease Cir` (`2.18 min`), `관덕리` (`6.05 min`), `사촌리` (`6.23 + 5.72 min`), `Eden Roc Dr` (`23.73 min`) |
| Unlocks **completely missed** by `{15, 30, 60}` min grid | **1 / 17 (5.9%)** | `Concow Rd / Jeffrey Pine Ln` at Camp `08:30 PST` (`62.60 min + 47.20 min`) |
| Median exact minimum hold $\Delta_t^*$ | **29.20 min** | `Clark Rd` 7-neighborhood synergy (`29.20 + 29.32 min`) |
| Total crew-minutes wasted by `{15, 30, 60}` rounding | **109.37 crew-min** | `Kakini Rd` (`33.77 + 18.37 min` rounded to `60 + 30 min`, wasting **37.87 crew-min**) |

---

### 2.3 Part 3: Multi-Trip Fleet Coupling, Joint Selection, and Defendability Filters

Source: [part3_fleet_sensitivity.json](file:///Users/jp/Desktop/wfg-exp-coupled-defense/results/part3_fleet_sensitivity.json) (`G3_1000m`).

#### Table 3A — Joint Selection Aggregate Across 7 Representative Snapshots × $K \in \{1, 2, 3\}$ (42 Instances, `F=2, C_van=8, tau_load=600s`)

| Crew Reachability Filter | Algorithm | Sum Certified Pickups (Base=363) | Additional Pickups vs Base | Villages Unlocked | Residents Transported | Wasted Holds / Crews Committed | Crew-Min Saved vs 60m | Mean Solve Time (s) |
| :--- | :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **ON** (21 rows) | `GREEDY` | 386 | +23 | 38 | 2,837 | 7 / 19 (36.8%) | 843.1 | 3.11 |
| **ON** (21 rows) | **`SYNERGY`** | **392** | **+29** | **40** | **2,870** | **3 / 24 (12.5%)** | **994.6** | **2.53** |
| **ON** (21 rows) | **`EXACT_ILP`** | **392** | **+29** | **40** | **2,870** | **3 / 24 (12.5%)** | **994.6** | **4.14** |
| **OFF** (21 rows) | `GREEDY` | 389 | +26 | 44 | 2,861 | 7 / 19 (36.8%) | 843.1 | 3.30 |
| **OFF** (21 rows) | `SYNERGY` | 395 | +32 | 46 | 2,894 | 3 / 24 (12.5%) | 994.6 | 2.63 |
| **OFF** (21 rows) | **`EXACT_ILP`** | **395** | **+32** | **47** | **2,896** | **3 / 24 (12.5%)** | **1,011.4** | **4.34** |

**Exact Instances Where `SYNERGY` & `EXACT_ILP` Strictly Beat `GREEDY` (Real Non-Submodular Fleet Synergies, Filter ON):**
- **Uiseong `21:00 KST` (`choi_raster`, $K=3$):** Base `17` -> `GREEDY` `19 (+2)` vs **`SYNERGY`/`EXACT_ILP` `21 (+4)`**.
- **Camp `08:00 PST` ($K=3$):** Base `19` -> `GREEDY` `22 (+3)` vs **`SYNERGY`/`EXACT_ILP` `23 (+4)`**.
- **Camp `08:30 PST` ($K=2$):** Base `22` -> `GREEDY` `22 (+0, 2 wasted)` vs **`SYNERGY`/`EXACT_ILP` `23 (+1, 0 wasted)`**.
- **Camp `09:00 PST` ($K=3$):** Base `20` -> `GREEDY` `22 (+2, 1 wasted)` vs **`SYNERGY`/`EXACT_ILP` `23 (+3, 0 wasted)`**.
- *(Plus Uiseong `18:00 KST` `choi_raster` in Part 4, $K=2$: Base `18` -> `GREEDY` `18 (+0)` vs **`SYNERGY`/`EXACT_ILP` `21 (+3, 0 wasted)`**!)*

#### Table 3B — Multi-Trip Fleet Parameter Sensitivity Sweeps (`SYNERGY`, Crew Filter ON)

Anchored at `F=2, C_van=8, tau_load=600s, shelter_constrained=False, K=2` across 4 anchor snapshots (`Uiseong 21:00 KST choi`, `Uiseong 12:00 KST discs`, `Camp 08:30 PST`, `Camp 09:00 PST`):

| Sweep Parameter | Setting | Uiseong 21:00 `choi` Base -> Coupled (Add, Res, Sav) | Uiseong 12:00 `discs` Base -> Coupled (Add, Res, Sav) | Camp 08:30 PST Base -> Coupled (Add, Res, Sav) | Camp 09:00 PST Base -> Coupled (Add, Res, Sav) |
| :--- | :--- | :---: | :---: | :---: | :---: |
| **Fleet Size $F$** | `F=1` | 8 -> 10 (**+2**, 76, 88.8m) | 6 -> 6 (+0, 46, 0m) | 11 -> 12 (**+1**, 88, 61.2m) | 8 -> 10 (**+2**, 76, 100.4m) |
| | `F=2` (anchor) | 17 -> 19 (**+2**, 126, 39.6m) | 12 -> 13 (**+1**, 90, 37.2m) | 22 -> 23 (**+1**, 168, 61.2m) | 20 -> 22 (**+2**, 164, 100.4m) |
| | `F=3` | 26 -> 30 (**+4**, 200, 50.6m) | 16 -> 16 (+0, 112, 0m) | 30 -> 31 (**+1**, 228, 61.2m) | 27 -> 30 (**+3**, 224, 59.7m) |
| | `F=5` | 46 -> 50 (**+4**, 322, 48.1m) | 21 -> 21 (+0, 131, 0m) | 40 -> 41 (**+1**, 316, 91.7m) | 35 -> 37 (**+2**, 276, 57.8m) |
| **Van Capacity $C_{\text{van}}$** | `C_van=4` | 17 -> 19 (**+2**, 76, 39.6m) | 13 -> 15 (**+2**, 60, 23.3m) | 23 -> 26 (**+3**, 104, 7.0m) | 23 -> 25 (**+2**, 100, 100.4m) |
| | `C_van=12` | 17 -> 21 (**+4**, 186, 64.6m) | 10 -> 11 (**+1**, 108, 37.2m) | 20 -> 21 (**+1**, 200, 49.0m) | 18 -> 19 (**+1**, 188, 59.7m) |
| **Loading Dwell $\tau_{\text{load}}$** | `300 s` | 22 -> 27 (**+5**, 188, 49.9m) | 13 -> 14 (**+1**, 97, 42.7m) | 18 -> 22 (**+4**, 168, 0.0m) | 24 -> 25 (**+1**, 184, 39.9m) |
| | `900 s` | 16 -> 18 (**+2**, 130, 58.8m) | 11 -> 13 (**+2**, 88, 27.2m) | 18 -> 20 (**+2**, 148, 0.0m) | 19 -> 21 (**+2**, 156, 54.7m) |
| **Shelter Capacity** | `Constrained (F=2)` | 16 -> 18 (**+2**, 109, 52.2m) | 11 -> 11 (+0, 84, 0m) | 10 -> 11 (**+1**, 88, 101.7m) | 11 -> 12 (**+1**, 84, 85.9m) |
| | `Constrained (F=5)` | 37 -> 43 (**+6**, 254, 48.7m) | 23 -> 23 (+0, 131, 0m) | 19 -> 20 (**+1**, 160, 26.4m) | 19 -> 20 (**+1**, 156, 46.4m) |
| **Defense Crews $K$** | `K=1` | 17 -> 18 (**+1**, 124, 39.6m) | 12 -> 13 (**+1**, 90, 37.2m) | 22 -> 22 (+0, 164, 39.9m) | 20 -> 22 (**+2**, 160, 59.7m) |
| | `K=3` | 17 -> 21 (**+4**, 143, 70.4m) | 12 -> 13 (**+1**, 90, 37.2m) | 22 -> 23 (**+1**, 172, 144.7m) | 20 -> 23 (**+3**, 168, 130.0m) |

**Operational Insights from Fleet Sensitivity:**
- **Shelter congestion amplifies corridor defense value:** On Uiseong `21:00 KST` (`F=5`), constraining shelter capacities cuts baseline pickups from `46 -> 37`, forcing vans onto longer secondary corridors — where holding strategic corridors recovers **+6 additional pickups** (and **+7 villages unlocked**) vs `+4` unbounded.
- **Smaller vans (`C_van=4`) and shorter dwell (`300 s`) raise trip cadence**, multiplying the marginal pickup gain of holding critical corridors (`+5` on Uiseong `21:00 KST` at `300 s`; `+4` on Camp `08:30 PST` at `300 s`).
- **Extreme-Regime Gate & Crew Reachability Filter Impact:**
  - The 15-minute crew reachability filter disqualifies **16–64%** of corridors on Uiseong-Andong (`158/443 = 35.7%` reachable at `00:00 KST` to `371/442 = 83.9%` at `21:00 KST`) and **3–22%** on Camp Fire (`819/848 = 96.6%` at `07:30 PST` to `668/856 = 78.0%` at `09:00 PST`). Without it, `H1` dispatches crews to corridors blocked in `0.0–3.9 min` (physically unreachable before fire arrival!).
  - The `kcf-abstain` extreme-regime gate classifies Uiseong `00:00` and `01:00 KST` (`w850 = 13.7–14.7 m/s`, abstain score `0.012–0.016 > 0.0107`) as **routine / automated-eligible**, and flags all 6 Uiseong afternoon/evening snapshots (`12:00–21:00 KST`, `w850 = 23.4–33.2 m/s`, score `0.000–0.0045`) and all 4 Camp Fire morning-run snapshots (`07:30–09:00 PST`, Jarbo Gap NE gusts >22 m/s, >11 km in 90 min) as **human review required**.

---

### 2.4 Part 4: Real-Event Human-Commander Bake-Off (`Coupled` vs `H1`, `H2`, `H3`)

Sources: [part4_bakeoff_uiseong.json](file:///Users/jp/Desktop/wfg-exp-coupled-defense/results/part4_bakeoff_uiseong.json) and [part4_bakeoff_camp.json](file:///Users/jp/Desktop/wfg-exp-coupled-defense/results/part4_bakeoff_camp.json) (`G3_1000m`, `F=2, C_van=8, tau_load=600s, K=2`).

#### Table 4A — Aggregate Bake-Off Stratified by Extreme-Regime Gate and Crew Reachability Filter

| Event & Regime Stratum (Snapshots) | Reachability Filter | Method | Pickups (vs Base) | Villages Unlocked | Residents | Leave-By Gained (m) | Crew-Min Saved | Wasted Holds (Rate) |
| :--- | :---: | :--- | :---: | :---: | :---: | :---: | :---: | :---: |
| **Uiseong All** (8 snaps, Base=116) | **ON** | **`COUPLED_SYNERGY` / `ILP`** | **123 (+7)** | **3** | **863** | **+172.6** | **170.5** | **0 / 5 (0.0%)** |
| | ON | `COUPLED_GREEDY` | 120 (+4) | 3 | 858 | +98.2 | 117.0 | 0 / 3 (0.0%) |
| | ON | `H1_NEAREST_FIRE` | 116 (+0) | 0 | 837 | +1.0 | 0.0 | 16 / 16 (100.0%) |
| | ON | `H2_VILLAGE_ENTRANCE` | 116 (+0) | 0 | 837 | +0.5 | 0.0 | 16 / 16 (100.0%) |
| | ON | `H3_SILOED_AGENCIES` | 115 (-1 net) | 2 | 783 | +22.2 | 39.6 | 15 / 16 (93.8%) |
| **Uiseong All** (8 snaps, Base=116) | **OFF** | `COUPLED_SYNERGY` / `ILP` | 125 (+9)* | 7* | 879 | +172.6 | 170.5 | 0 / 5 (0.0%) |
| | OFF | `H1` / `H2` / `H3` | 116 / 116 / 115 | 0 / 0 / 2 | 837 / 837 / 783 | 0.0 / 0.5 / 22.2 | 0 / 0 / 39.6 | 100% / 100% / 93.8% |
| **Uiseong Routine Gate ON** (2 snaps: `00:00, 01:00`, Base=24) | **ON** | `COUPLED` vs `H1`/`H2`/`H3` | 24 (+0) vs 24 (+0) | 0 vs 0 | 168 vs 168 | 0.0 vs 0.0 | 0.0 vs 0.0 | **0/0 (0%)** vs **4/4 (100%)** |
| **Uiseong Human-Review Gate ON** (6 snaps: `12:00–21:00`, Base=92) | **ON** | **`COUPLED_SYNERGY` / `ILP`** | **99 (+7)** | **3** | **695** | **+172.6** | **170.5** | **0 / 5 (0.0%)** |
| | ON | `H1` / `H2` / `H3` | 92 / 92 / 91 | 0 / 0 / 2 | 669 / 669 / 615 | 1.0 / 0.5 / 22.2 | 0 / 0 / 39.6 | 100% / 100% / 91.7% |
| **Camp Fire All** (4 snaps, all Human-Review, Base=82) | **ON** | **`COUPLED_SYNERGY` / `ILP`** | **90 (+8)** | **14** | **668** | **+105.8** | **237.4** | **1 / 6 (16.7%)** |
| | ON | `COUPLED_GREEDY` | 89 (+7) | 15 | 668 | +77.3 | 260.6 | 3 / 6 (50.0%) |
| | ON | `H1_NEAREST_FIRE` | 82 (+0) | 0 | 604 | +0.0 | 0.0 | 8 / 8 (100.0%) |
| | ON | `H2_VILLAGE_ENTRANCE` | 82 (+0) | 0 | 604 | +0.4 | 0.0 | 8 / 8 (100.0%) |
| | ON | `H3_SILOED_AGENCIES` | 82 (+0) | 0 | 604 | +1.0 | 0.0 | 8 / 8 (100.0%) |
| **Camp Fire All** (4 snaps, Base=82) | **OFF** | `COUPLED_SYNERGY` / `ILP` | 90 (+8) | 14 | 668 | +105.8 | 237.4 | 1 / 6 (16.7%) |
| | OFF | `H1` / `H2` / `H3` | 82 / 82 / 82 | 0 / 0 / 0 | 604 / 604 / 604 | 0.0 / 0.4 / 1.0 | 0 / 0 / 0 | 100% / 100% / 100% |

*\*Honest disclosure on Uiseong `filter_OFF` (`+9` vs `+7`): the `+2` difference (`00:00` and `01:00 KST`) came from zero-hold EDF dispatch tie-break reordering (`0` crews committed) rather than corridor holding — see Section 4, Failure Mode #3.*

#### Table 4B — Per-Snapshot Breakdown Across All 12 Real-Event Snapshots (Crew Filter ON)

| Snapshot | Regime Flag | Base Pickups | `GREEDY` | `SYNERGY` / `ILP` | `H1` | `H2` | `H3` | Coupled Corridors Held (Exact $\Delta_t^*$) |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :--- |
| Uiseong `00:00 KST` (`discs`) | Routine | 12 | 12 (+0) | 12 (+0) | 12 (+0, w=2) | 12 (+0, w=2) | 12 (+0, w=2) | None committed (0 wasted; `G3r_1000m` recovers +1) |
| Uiseong `01:00 KST` (`discs`) | Routine | 12 | 12 (+0) | 12 (+0) | 12 (+0, w=2) | 12 (+0, w=2) | 12 (+0, w=2) | None committed (0 wasted) |
| Uiseong `12:00 KST` (`discs`) | Human Review | 12 | 13 (+1) | **13 (+1)** | 12 (+0, w=2) | 12 (+0, w=2) | 12 (+0, w=2) | `G3_1000m:208` (**22.82 min**) |
| Uiseong `14:00 KST` (`discs`) | Human Review | 13 | 14 (+1) | **14 (+1)** | 13 (+0, w=2) | 13 (+0, w=2) | 13 (+0, w=2) | `G3_1000m:179` (**19.83 min**, unlocks `창길리`) |
| Uiseong `15:00 KST` (`discs`) | Human Review | 19 | 19 (+0) | 19 (+0) | 19 (+0, w=2) | 19 (+0, w=2) | 18 (-1, w=2) | None committed (0 wasted; fire burns villages at $t=0$) |
| Uiseong `16:00 KST` (`discs`) | Human Review | 13 | 13 (+0) | 13 (+0) | 13 (+0, w=2) | 13 (+0, w=2) | 13 (+0, w=2) | None committed (0 wasted) |
| Uiseong `18:00 KST` (`choi`) | Human Review | 18 | 18 (+0) | **21 (+3)** | 18 (+0, w=2) | 18 (+0, w=2) | 17 (-1, w=2) | **`추목로 (163)` (32.97m) + `추목로 (164)` (33.50m)** |
| Uiseong `21:00 KST` (`choi`) | Human Review | 17 | 19 (+2) | **19 (+2)** | 17 (+0, w=2) | 17 (+0, w=2) | 18 (+1, w=1) | **`안동JCT8교 (73)` (20.40m)** (unlocks `평팔리`, `신흥리`) |
| Camp `07:30 PST` | Human Review | 21 | 23 (+2) | **23 (+2)** | 21 (+0, w=2) | 21 (+0, w=2) | 21 (+0, w=2) | **`Clark Road (71)` (32.13m)** (4 neighborhoods) |
| Camp `08:00 PST` | Human Review | 19 | 22 (+3) | **22 (+3)** | 19 (+0, w=2) | 19 (+0, w=2) | 19 (+0, w=2) | **`Skyway (304)` (12.17m)** (5 neighborhoods) |
| Camp `08:30 PST` | Human Review | 22 | 22 (+0, w=2) | **23 (+1)** | 22 (+0, w=2) | 22 (+0, w=2) | 22 (+0, w=2) | **`Coutolenc Rd (774)` (29.35m) + `(775)` (29.42m)** |
| Camp `09:00 PST` | Human Review | 20 | 22 (+2, w=1) | **22 (+2, w=1)** | 20 (+0, w=2) | 20 (+0, w=2) | 20 (+0, w=2) | **`Arlene Way (187)` (0.32m) + `Skyway (260)` (19.27m)** |

---

## 3. Concrete Geographic Case Studies (Uiseong-Andong & Camp Fire)

Every certificate listed below has been independently verified (`[VALID]`) by the zero-solver-import CLI [verify_coupled_certificate.py](file:///Users/jp/Desktop/wfg-exp-coupled-defense/verify_coupled_certificate.py).

### Case Study 1 — Uiseong-Andong `18:00 KST` (`choi_raster`): Real Non-Submodular 2-Corridor Fleet Synergy on `추목로`
- **Geography & Fire State:** Anisotropic directional fire arrival forecast (`choi_raster`, `w850 = 26.8 m/s`, flagged for human review). Two consecutive ~1 km segments of **`추목로`** (`G3_1000m:163`, 930 m, earliest blocked `337.7 min`; `G3_1000m:164`, 989 m, earliest blocked `337.8 min`) form a paired bottleneck linking rural villages around Iljik/Andong to `일직초등학교` and `국립경국대학교 파워플랜트`.
- **Why Human Triage & Single-Corridor Greedy Fail:** Holding either segment of `추목로` alone yields **0** additional certified pickups — so **`COUPLED_GREEDY` stalls at `18 (+0)`**. Meanwhile `H1` holds `충효로 (23)` + `금소길 (25)` (`+0`, 2/2 wasted), `H2` holds `충효로 (145)` + `G3_1000m:232` (`+0`, 2/2 wasted), and `H3` holds `G3_1000m:50` + `충효로 (145)` (`17`, **-1** vs baseline, 2/2 wasted).
- **Coupled Synergy Solution:** Jointly holding **`추목로 (163)` for $\Delta_t^* = 32.97\text{ min}$ (1,978 s)** and **`추목로 (164)` for $\Delta_t^* = 33.50\text{ min}$ (2,010 s)** completes **21 (+3)** certified round-trip pickups (+74.4 min leave-by gained, **53.5 crew-minutes saved** vs two 60-min holds, **0/2 wasted holds**).

### Case Study 2 — Uiseong-Andong `21:00 KST` (`choi_raster`): 20.4-Minute Hold on `안동JCT8교`
- **Geography & Exact Hold:** Corridor **`안동JCT8교 (G3_1000m:73)`** (999.9 m, earliest blocked at `138.3 min`) guards the shelter approach for `평팔리` and `신흥리`.
- **Coupled vs Human Triage:** Holding **`안동JCT8교` for just $\Delta_t^* = 20.40\text{ min}$ (1,224 s)** — using only **1 of 2** available crews and saving **39.6 crew-minutes** vs a 60-min hold — enables both vans to execute round-trip #3 to `평팔리 -> 일직초등학교` (`depart_village = 148.2` & `157.4 min`), achieving **19 (+2)** pickups (+12 residents, 2 villages unlocked, 0/1 wasted). With `K=3`, `SYNERGY`/`EXACT_ILP` climb to **21 (+4)** vs `GREEDY` `19 (+2)`. `H1` (`충효로`, `G3_1000m:28`) and `H2` (`G3_1000m:159`, `신평길`) achieve **17 (+0, 2/2 wasted)**; `H3` picks `안동JCT8교` by road-length luck plus wasted `놉실로` but only manages **18 (+1, 1/2 wasted)** under siloed van dispatch.
- **Verified Certificate:** [uiseong_choi_raster_20250325T1200Z_2100KST__coupled__andong_jct8_v5406.json](file:///Users/jp/Desktop/wfg-exp-coupled-defense/results/certificates/uiseong_choi_raster_20250325T1200Z_2100KST__coupled__andong_jct8_v5406.json) — independently confirms `평팔리` baseline expires at exact $T_0 = 8{,}238\text{ s}$ (137.3 min), and holding corridor `73` by `1,224 s` certifies round-trip departure at `9,442 s` arriving at shelter `7176` at `10,441 s`.

### Case Study 3 — Uiseong-Andong `12:00 KST` & `14:00 KST` (`fire_discs`): Sub-10-Minute Synergy on `일직점곡로` & Short Fleet Holds
- **Exact 2-Corridor Trapped-Village Synergy (`12:00 KST`):** Village **`사촌리`** (Uiseong-gun, 13 elderly residents) has infeasible baseline round-trip pickup and cannot be unlocked by holding any single corridor. `P3 (k=2)` discovers that holding **`일직점곡로 (G3_1000m:39)` for only $\Delta_t^* = 6.23\text{ min}$ (374 s)** AND **`G3_1000m:141` for $\Delta_t^* = 5.72\text{ min}$ (343 s)** unlocks `사촌리` — saving **18.05 crew-minutes** relative to a 15-minute discrete grid!
- **Verified Exact-Minimal Certificates:** [uiseong_fire_discs_20250325T0300Z_1200KST__synergy2__v8726.json](file:///Users/jp/Desktop/wfg-exp-coupled-defense/results/certificates/uiseong_fire_discs_20250325T0300Z_1200KST__synergy2__v8726.json) (and routine-regime certificates at `00:00` and `01:00 KST`: [0000KST](file:///Users/jp/Desktop/wfg-exp-coupled-defense/results/certificates/uiseong_fire_discs_20250324T1500Z_0000KST__synergy2__v8726.json), [0100KST](file:///Users/jp/Desktop/wfg-exp-coupled-defense/results/certificates/uiseong_fire_discs_20250324T1600Z_0100KST__synergy2__v8726.json)) pass checks (i), (ii), and (iii) exact 1-second minimality (`373 s` or `342 s` makes `사촌리` infeasible again).
- **Fleet Dispatch (`12:00` & `14:00 KST`):** Single-crew holds of **`22.82 min`** (`G3_1000m:208` at `12:00 KST`, saving `37.2` crew-min) and **`19.83 min`** (`G3_1000m:179` at `14:00 KST`, unlocking `창길리`, saving `40.2` crew-min) deliver `+1` certified pickup each while `H1` (`서산영덕고속도로`, `경북대로`), `H2`, and `H3` waste `2/2` holds on every snapshot.

### Case Study 4 — Camp Fire `09:00 PST`: `Clark Road` 7-Neighborhood 2-Corridor Synergy & Operational Reachability Tradeoff
- **Real 7-Neighborhood Non-Submodular Synergy:** During the 09:00 PST morning run into Paradise, `P3 (k=2)` identifies that holding **`Clark Road (G3_1000m:3)`** alone unlocks **0** southern Paradise neighborhoods and holding **`Clark Road (G3_1000m:7)`** alone unlocks **0**, whereas holding **both** segments for **$\Delta_t^* = 29.20\text{ min}$ (1,752 s)** and **$\Delta_t^* = 29.32\text{ min}$ (1,759 s)** unlocks **7 trapped neighborhoods simultaneously**: `Adobe Lane / Minner Mountain Road`, `Circle J Lane / Circle J Road`, `Cole Miller Road / Stoney Brook Lane`, `Dry Creek Road / Good View Drive`, `Clear Creek Cemetery Road`, `Airport Road / Carousel Way`, and residential cluster `ov:03c14bbe`.
- **Verified Exact-Minimal Certificate:** [camp_20181108_0900PST__synergy2__clark_rd_v11024.json](file:///Users/jp/Desktop/wfg-exp-coupled-defense/results/certificates/camp_20181108_0900PST__synergy2__clark_rd_v11024.json) independently proves (i) baseline infeasibility, (ii) valid delayed round-trip (`depot 9285@0 -> Adobe Ln 11024@2570..load..3170 -> shelter 10755@3572`), and (iii) exact 1-second minimality (`1,751 s` or `1,758 s` fails).
- **Why the Crew Reachability Filter Matters Here:** `Clark Road (3)` is blocked only `5.7 min` after the `09:00 PST` issue time — failing the 15-minute crew arrival safety buffer. Without the filter, `H2` recklessly assigns a crew to `Clark Road (3)` (and only one segment of the pair -> `+0` pickups!). With the filter ON, Coupled pivots to reachable **`Arlene Way (187)` (`0.32 min` = 19 s)** + **`Skyway (260)` (`19.27 min`)** to achieve **22 (+2)** pickups (4 neighborhoods unlocked, `100.4` crew-min saved; **23 (+3)** at `K=3`), while `H1` (`Vera Mar Ct`, `Deer Haven Ct`), `H2` (`Deer Haven Ct`, `Suffolk Ln`), and `H3` (`Doon Grade Rd`, `Honey Run Rd`) all finish at **20 (+0, 2/2 wasted)**.

### Case Study 5 — Camp Fire `08:30 PST`: `Coutolenc Road` Synergy Beats Both Human Triage and Coupled Greedy (+ 62.6-Min Grid Miss on `Concow Road`)
- **Non-Submodular Fleet Synergy:** At `08:30 PST`, `COUPLED_GREEDY` selects `Clark Road (205)` (`15.45 min`) + `Skyway (283)` (`20.10 min`) and gets **22 (+0) pickups (2/2 wasted holds)**; `H1`, `H2`, and `H3` likewise get **22 (+0, 2/2 wasted)**. `COUPLED_SYNERGY` & `EXACT_ILP` jointly hold **`Coutolenc Road (G3_1000m:774)` (`29.35 min` = 1,761 s)** + **`Coutolenc Road (G3_1000m:775)` (`29.42 min` = 1,765 s)** to achieve **23 (+1)** certified pickups (+60.1 min leave-by gained, **61.2 crew-min saved**, 0/2 wasted holds) — verified in [camp_20181108_0830PST__coupled__v12450.json](file:///Users/jp/Desktop/wfg-exp-coupled-defense/results/certificates/camp_20181108_0830PST__coupled__v12450.json) ($T_0 = 23{,}661\text{ s} \to 25{,}426\text{ s}$).
- **Exactness Beyond Discrete Grids:** On the same snapshot, `P3` certifies that **`Concow Road (7) + Concow Road (41)`** requires exact holds of **`62.60 min` (3,756 s) + `47.20 min` (2,832 s)** to unlock `Concow Road / Jeffrey Pine Lane` ([camp_20181108_0830PST__synergy2__v14170.json](file:///Users/jp/Desktop/wfg-exp-coupled-defense/results/certificates/camp_20181108_0830PST__synergy2__v14170.json)) — an unlock **invisible** to P1's `{15, 30, 60}` min grid. Meanwhile **`Clark Road (49)`** needs only **`2.18 min`** to unlock `Kilcrease Circle` and **`Bille Road (19)`** needs **`23.73 min`** to unlock `Eden Roc Drive`.

### Case Study 6 — Camp Fire `08:00 PST` & `07:30 PST`: 12.17-Minute Hold on `Skyway` & `Concow Road` Synergy
- **Camp `08:00 PST`:** Holding just **1 corridor** — **`Skyway (G3_1000m:304)` for $\Delta_t^* = 12.17\text{ min}$ (730 s)** — delivers **22 (+3)** certified pickups (+28 residents, 5 neighborhoods unlocked along `Kindig Dr` and `Coutolenc Rd`, **47.8 crew-min saved**, 0/1 wasted), verified in [camp_20181108_0800PST__coupled__v12503.json](file:///Users/jp/Desktop/wfg-exp-coupled-defense/results/certificates/camp_20181108_0800PST__coupled__v12503.json). Separately, `Concow Road (31 + 63)` yields an exact 2-corridor synergy (`27.23 min + 11.83 min`) unlocking `Concow Road / Jeffrey Pine Lane` ([camp_20181108_0800PST__synergy2__v14170.json](file:///Users/jp/Desktop/wfg-exp-coupled-defense/results/certificates/camp_20181108_0800PST__synergy2__v14170.json)) and `Kakini Road` (`33.77 + 18.37 min`, saving 37.9 crew-min vs discrete holds). `H1`, `H2`, and `H3` all get **19 (+0, 2/2 wasted)**.
- **Camp `07:30 PST`:** Single-crew hold on **`Clark Road (G3_1000m:71)` (`32.13 min` = 1,928 s)** delivers **23 (+2)** pickups (4 neighborhoods unlocked, `27.9` crew-min saved, 0/1 wasted), verified in [camp_20181108_0730PST__coupled__v13357.json](file:///Users/jp/Desktop/wfg-exp-coupled-defense/results/certificates/camp_20181108_0730PST__coupled__v13357.json). `H1` (`Skyway Rd`), `H2` (`Apple Creek Dr`, `Jack Dale Way`), and `H3` (`Doon Grade Rd`, `Honey Run Rd`) all finish at **21 (+0, 2/2 wasted)**.

---

## 4. Honest Failures, Bottlenecks, and Edge Cases Discovered

1. **Corridor Abstraction Failure Modes (`G1`, `G2`, `G4a`/`G4b`, and Unpartitioned `G3`):**
   - `G1` failed on OSM Uiseong (median edge length `26 m`) because holding a single short OSM segment does not hold the adjacent segment 25 m away (`0` trapped unlocks across all 4 Uiseong snapshots).
   - `G2` collapsed on Paradise (`1.2×` compression) because suburban intersections break degree-2 chains every ~120 m.
   - `G4a`/`G4b` bridges collapsed on Paradise (`+1` total across 4 snapshots, `+0` on 3 of 4) because suburban grids fail via multi-corridor cut-sets rather than single-edge bridges.
   - Unpartitioned `G3_1000m`/`G3_2000m` suffered **reachability poisoning** on Uiseong `00:00 KST`: clustering an already-imminent unreachable edge with a reachable neighbor disqualified the whole corridor under the 15-min buffer (`+1 -> +0`). Adding the reachability-aware partition (`G3r_1000m` in [src/corridors.py](file:///Users/jp/Desktop/wfg-exp-coupled-defense/src/corridors.py)) fixed this cleanly.

2. **Isotropic Fire Discs vs Directional Physics (Why Uiseong `15:00` & `16:00 KST` Yielded `+0`):**
   - On Uiseong `15:00` and `16:00 KST` (`fire_discs`), 14 villages were trapped yet Coupled yielded `+0` additional pickups (and wisely committed `0` crews, `0` wasted holds). Inspection showed that isotropic radial discs enveloped those village nodes themselves or blocked incident edges at $t = 0$ (`a == 0`, already within the burned area at issue time, which by physical monotonicity cannot be delayed). By contrast, directional `choi_raster` arrival fields (`18:00` and `21:00 KST`) produced actionable 2–6 hour corridor lead times yielding `+3` and `+2` pickups (`+4` at `K=3`).

3. **Multi-Trip EDF Dispatch Non-Monotonicity & The Uiseong `00:00`/`01:00 KST` `filter_OFF` Artifact:**
   - Earliest-leave-by-first (EDF) multi-trip scheduling is non-monotone: extending one village's leave-by deadline can reorder van priority and paradoxically *reduce* completed pickups (this caused `H3_SILOED_AGENCIES` to score **-1** below baseline on Uiseong `15:00` and `18:00 KST`).
   - We mitigated this in [src/fleet.py](file:///Users/jp/Desktop/wfg-exp-coupled-defense/src/fleet.py) by evaluating three certified priority orderings (`current_lb`, `baseline_lb`, `slack_turnaround`) and pruning any corridor with `exact_min_hold == 0`.
   - **Honest residual artifact:** On Uiseong `00:00` and `01:00 KST` with `filter_OFF`, testing an unreachable corridor perturbed the `current_lb` ordering and uncovered a valid 13-pickup schedule requiring **0 seconds** of corridor holding (`corridors=[]`, `crews_committed=0`), creating an apparent `+1` gain over the `12`-pickup baseline! That proves baseline EDF itself was 1 pickup suboptimal on those two routine snapshots. All reported headline numbers with `filter_ON` (`+7` Uiseong, `+8` Camp Fire) involve strictly positive, independently certified corridor holds (`exact_min_hold > 0`).

4. **Strict Wasted-Hold Metric Nuance (`Camp 09:00 PST`, `w = 1/2`):**
   - At Camp `09:00 PST`, holding `Arlene Way (187)` (`0.32 min`) alone delivered `+2` pickups (`20 -> 22`, 3 neighborhoods unlocked, 160 residents); adding `Skyway (260)` (`19.27 min`) kept pickups at `22 (+0 marginal pickups)` while unlocking a 4th neighborhood and transporting `+4` additional residents (`160 -> 164`). Under our strict pickup-count wasted-hold definition, `Skyway (260)` was counted as `1` wasted hold (`1/6 = 16.7%` across Camp Fire), even though it moved 4 more residents.

5. **Algorithmic Bugs Caught & Fixed by the Brute-Force Oracle During Overnight Development:**
   - **Downward wait-closure bug at village nodes:** Early pilot testing against `src/oracle.py` flagged 2/200 graphs where all outgoing edges from a waitable village `v` were blocked at second `t` but open at `t+1`; missing wait-closure at `v` caused `P3_general` to under-report feasibility. Fixing downward wait-closure in [src/solvers.py](file:///Users/jp/Desktop/wfg-exp-coupled-defense/src/solvers.py) and [verify_coupled_certificate.py](file:///Users/jp/Desktop/wfg-exp-coupled-defense/verify_coupled_certificate.py) eliminated every discrepancy (**0/2,400** disagreements).
   - **Upward wait-closure off-by-one (`a-1` vs `b-1`)** in standalone verifier fixed and verified against 300 synthetic + 90 mutant + 10 real certificates.
   - **Corridor-dependent `threatened_villages` leakage:** Early Part 1 runs accidentally filtered target villages by `hg.pareto_unlock_by_village`, making `base_pickups` vary across G1–G4. Removing that dependency made `base_pickups` 100% invariant across all 9 corridor abstractions.
   - **`select_exact_ilp` incumbent re-pruning:** Fixed incumbent preservation so `EXACT_ILP >= SYNERGY >= GREEDY` holds across 42/42 instances.

6. **Remaining Engineering Bottlenecks:**
   - **P3 Python Memory Footprint (`15–40 MiB` vs `3 MiB` for P2):** Driven by Python object overhead on Pareto label lists during $k=2$ propagation; straightforward to cut ~8× in C++/Rust/Cython if targeting edge devices.
   - **Fleet Evaluation Bottleneck (~2.5–4.3 s vs ~0.05 s for P3):** `P3` takes `<0.11 s`, so **>95%** of end-to-end runtime sits in repeated dynamic Dijkstra schedule certification during fleet-corridor search (`select_synergy` / `select_exact_ilp`). An exact multi-trip MILP/CP-SAT fleet dispatcher over precomputed shortest-path tables would simultaneously remove the EDF non-monotonicity artifact and cut dispatch latency.

---

## 5. Morning Algorithm Design Decisions for You

Please decide on the following 6 items when you review this report:

1. **Corridor Abstraction Standard (`G3r_1000m` vs `G3_500m` vs Hybrid `G3r + G4b`):**
   - *Recommendation:* Standardize on **`G3r_1000m`** (reachability-partitioned 1 km fire-front cut-segments) as the primary operational unit across both rural and suburban topologies, with `G4b` kept as a fast diagnostic overlay for rural valley bridge identification. Confirm if you want `L = 1000 m` or `L = 500 m` (Camp Fire had `0` wasted holds at `500 m` vs `1` marginal at `1000 m`, at the cost of 1.4× more corridors).

2. **Primary Joint Selector (`SYNERGY` vs `EXACT_ILP` vs Exact Multi-Trip Dispatcher):**
   - *Recommendation:* Use **`SYNERGY`** (`2.5 s`, matched `EXACT_ILP` on 42/42 pickup counts) for interactive/tactical refresh and **`EXACT_ILP`** (`4.1 s`) for formal offline audits — AND prioritize replacing the EDF heuristic inside `certify_schedule` with a fast **exact multi-trip MILP / CP-SAT van scheduler** to eliminate EDF non-monotonicity completely (fixing the `00:00`/`01:00 KST` zero-hold baseline gap).

3. **Objective Function & Wasted-Hold Definition (Pickups Only vs Lexicographic Pickups + Residents + Villages):**
   - *Decision Needed:* Should a crew hold that adds `+0` pickups but unlocks a new village and moves `+4` additional residents (as on Camp `09:00 PST` `Skyway`) count as useful or wasted? Choosing a clear lexicographic objective `(pickups, villages_unlocked, residents_transported, -crew_minutes)` will align pruning, ILP scoring, and reporting metrics.

4. **Handling Hold-Cap Thresholds (`max_hold_s = 3600 s` vs `5400 s`):**
   - *Observation:* On Camp `08:30 PST`, `Concow Road` required `62.6 min` (`3,756 s`), just over a 60-min cap. Decide whether Forest Service hold caps should remain strictly `60 min` or allow `90 min` for high-priority multi-village arteries under explicit human review.

5. **Extreme-Regime Gate Policy (`kcf-abstain` Human-Review Hours):**
   - *Observation:* All `12:00–21:00 KST` Uiseong hours and all `07:30–09:00 PST` Camp Fire hours trigger the extreme-regime human-review gate — which is also where nearly all high-value corridor holds occur (`+7` Uiseong, `+8` Camp Fire). Decide how the product UX should present coupled corridor recommendations during flagged hours (e.g., *advisory-only candidate list with mandatory commander sign-off and attached verifiable certificate*, rather than suppressing output).

6. **Path to Production / Upstream Integration (`wildfireguardian`):**
   - *Decision Needed:* Once you finalize Decisions 1–5, confirm whether to (a) port `P3-Prefix` + `G3r_1000m` into a compiled Cython/Rust module for `<10 ms` runtime and `<5 MiB` RAM, and (b) open a clean PR integrating the coupled module and standalone `verify_coupled_certificate.py` into `wildfireguardian` (keeping this experimental repo untouched as the benchmark baseline).

---

### Verification & Artifact Index
- **Unit Tests:** `tests/` — 9/9 passing (`pytest -v tests`).
- **Oracle Benchmark:** [results/oracle_verification.json](file:///Users/jp/Desktop/wfg-exp-coupled-defense/results/oracle_verification.json) (2,400 graphs, 0 disagreements).
- **Part 1 Corridors:** [results/part1_corridors.json](file:///Users/jp/Desktop/wfg-exp-coupled-defense/results/part1_corridors.json) ([scripts/run_part1_corridors.py](file:///Users/jp/Desktop/wfg-exp-coupled-defense/scripts/run_part1_corridors.py)).
- **Part 2 Solvers:** [results/part2_solvers_benchmark.json](file:///Users/jp/Desktop/wfg-exp-coupled-defense/results/part2_solvers_benchmark.json) ([scripts/run_part2_algorithms.py](file:///Users/jp/Desktop/wfg-exp-coupled-defense/scripts/run_part2_algorithms.py)).
- **Part 3 Fleet & Filters:** [results/part3_fleet_sensitivity.json](file:///Users/jp/Desktop/wfg-exp-coupled-defense/results/part3_fleet_sensitivity.json) ([scripts/run_part3_fleet.py](file:///Users/jp/Desktop/wfg-exp-coupled-defense/scripts/run_part3_fleet.py)).
- **Part 4 Bake-Off:** [results/part4_bakeoff_uiseong.json](file:///Users/jp/Desktop/wfg-exp-coupled-defense/results/part4_bakeoff_uiseong.json), [results/part4_bakeoff_camp.json](file:///Users/jp/Desktop/wfg-exp-coupled-defense/results/part4_bakeoff_camp.json) ([scripts/run_part4_bakeoff.py](file:///Users/jp/Desktop/wfg-exp-coupled-defense/scripts/run_part4_bakeoff.py)).
- **Standalone Certificate Verifier & 10 Real-Event Certificates:** [verify_coupled_certificate.py](file:///Users/jp/Desktop/wfg-exp-coupled-defense/verify_coupled_certificate.py) + `results/certificates/*.json` (10/10 `[VALID]`).
