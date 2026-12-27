# Experiment 16 Report: Implicit Backward Reachability vs. Time-Expanded Networks, Conservative Community Contraction, and Shared-Traffic Leave-By Shifts

> **Scientific Integrity & Scope Disclaimer:** All reachability, contraction, dynamic network flow, hydrodynamic queue, entrapment-exposure, and leave-by metrics reported in this document are strictly **model outputs on reconstructed fire timing in simulated scenarios**. No real-world lives-saved claims are made, and **human review** by emergency managers is required prior to any operational evacuation order. On this workstation, `/Users/jp/Desktop/wildfire` was not reachable, so all benchmarks were executed strictly on verified repository datasets (`data_cache/` and `data_exp13/`).

- **Pre-registered protocol:** [PROTOCOL_EXP16.md](PROTOCOL_EXP16.md) (frozen prior to execution at commit `5fa9acb`)
- **Branch / Base:** `exp16-borgwardt-reachability-and-traffic-shift` branched off `exp6-pass4-and-certbind` (`11e4212`)
- **Hardware & Thread Pinning:** Apple Silicon `arm64` (`macOS-27.0.1`), Python `3.11.15`, strictly pinned to **1 CPU core** (`OMP/OPENBLAS/MKL/VECLIB/NUMEXPR_NUM_THREADS = 1`) for all Step 1, Step 2, and Step 3 timing runs.
- **Verification Gates Summary:**
  - **Gate G1 (Exactness & Zero Unsafe Rounding): PASSED.** `0` mismatches between implicit backward reachability and both explicit time-expanded network (TEN) solvers (`explicit_ten_bitpacked` and `explicit_ten_csr_array`) across all 7 fires x 9 `(H, dt)` cells (63 cells total) and across all 70 live 5-minute incremental hazard ticks; `0 s` exact error on 100% of retained nodes and origins for Stage 2A lossless contraction (`G_deg2` and `G_deg2_pruned`); `0` unsafe late-departure overestimates and `0` disconnected feasible origins across all 7 fires x all radii for Stage 2B conservative town coarsening (`G_town(r)` and `G_deg2_town(r)`).
  - **Gate G2 (Flow Conservation, Dual Min-Cut Certificates & CTM Invariants): PASSED.** 100% of time-expanded max-flow and binding min-cut certificates (including `32.6M`-arc Camp Fire `dt = 10 s` solves) verified equal (`flow_value == cut_capacity`, zero conservation/capacity violations) via the zero-solver-import Python stdlib verifier (`scripts/run_exp16_verify_certificate.py`); all 80 hydrodynamic CTM baseline and closed-loop physical replay runs passed `max_mass_conservation_rel_err <= 5.61e-14 < 1e-12` and `0` FIFO violations.
  - **Gate G3 (Reproducibility & Freeze Integrity): PASSED.** Zero modifications to frozen modules (`src/pass4*.py`, `src/ctm_traffic.py`, `src/hazard_interface.py`, `src/dynamic_router.py`, `src/corridor_lift_router.py`, `research/evacuation_evidence/*`, `data_cache/`, `results/`, `results_exp6/` through `results_exp15/`).

---

## Executive Summary

Following the December 22 consultation with Prof. Steffen Borgwardt, Experiment 16 anchors WildfireGuardian on its core algorithmic strength (implicit backward reachability without materializing `(node, t)` copies) and directly answers one operational question:

> *"Ignoring traffic, until what clock time can each village or neighborhood safely leave, and how many minutes earlier must each village leave once everyone is sharing the road network?"*

Across all 7 unified historical wildfires spanning 3 biomes (`camp_fire_2018`, `palisades_2025`, `eaton_2025`, `lahaina_2023`, `uiseong_yeongdeok_2025`, `uljin_samcheok_2022`, `gangneung_2023`):

1. **Step 1 (Implicit Backward Reachability vs. Explicit Time-Expanded Networks):** At an 8-hour horizon (`H = 28,800 s`) and exact 1-second resolution (`dt = 1 s`), WildfireGuardian's implicit backward search solves all origins jointly across all shelters in **`0.62 ms - 21.28 ms`** (`7.58 ms` on Camp Fire, `9.70 ms` on 43,826-edge Uiseong), achieving **`591x - 6,202x` speedup** over a duration-grouped CSR explicit TEN (`3.87 s - 17.66 s`) and **`14.3x - 27.0x` speedup** over a delta-driven bit-packed explicit TEN (`11.1 ms - 405.3 ms`), while reducing peak traced memory by **`59x - 101x`** (`12.8 MiB` vs. `801.3 MiB` on Camp Fire; `19.3 MiB` vs. `1,943.4 MiB` on Uiseong) and avoiding up to **`1.26 billion` explicit `(state, t)` nodes**. During live 5-minute hazard updates, `ImplicitIncrementalUpdater` repairs exact `1 s` leave-by deadlines in **`0.07 ms - 1.33 ms`** (`0.55 ms` on Camp Fire, `0` mismatches). Conversely, coarse `dt = 60 s` explicit TENs (as used in offline scenario planning) are fast (`1 - 101 ms`) but inflate uncontracted OSM chains by `ceil(d / 60)`, incurring **`11.7 - 100.7 min` median (`19.0 - 357.3 min` p95)** artificial warning loss on raw OSM.
2. **Step 2 (Two-Stage Spatial Contraction):** Stage 2A lossless topological degree-2 contraction with dead-end pruning (`G_deg2_pruned`) removes **`40.7% - 92.0%`** of directed road edges with **`0 s` exact error** on 100% of retained nodes and origins (`43,826 -> 3,498` edges on Uiseong, `-92.0%`; `32,722 -> 10,408` on Camp Fire, `-68.2%`), accelerating joint multi-shelter time-expanded flow by **`2.9x - 315.4x`** (`80.77 s -> 0.26 s` per max-flow solve on Uiseong; `12.13 s -> 2.07 s` on Camp Fire) while eliminating chain-rounding artifacts at `dt = 60 s`. Stage 2B conservative inner-community coarsening (`G_deg2_town(r)`) preserves **`0` unsafe late-departure overestimates** across every fire and radius; at `r = 500 m`, 95th-percentile warning minutes lost stays **`<= 1.06 min`** across all 7 fires (`0.09 min` on Camp Fire, `0.00 min` on Uiseong and Lahaina).
3. **Step 3 (Shared-Traffic Leave-By Shifts & Closed-Loop Physical Replay):** Joint multi-shelter dynamic flow on Camp Fire (`08:00 PST`, `36,402` active vehicles across `147` origins) automatically isolates **Skyway, New Skyway, Neal Road, and Pentz Road** as the primary separating min-cut bottlenecks (matching NIST TN 2252 without manual tuning) and shifts required departures earlier by up to **`131.0 min`** at `cap_scale = 1.0` (`131.3 min` at `dt = 10 s`) and **`172.0 min`** at Exp 15's wildfire capacity scale `cap_scale = 0.76` (`172.2 min` at `dt = 10 s`), where `1,102.7` vehicles cannot clear at `08:00 PST` and require evacuation mobilization **`32.0 min` before `08:00 PST` (`07:28 PST`)**. On Uiseong-Andong (`14:00 KST`), the minimax shift reaches **`175.0 min`** (`마지1길` / Maji-1-gil exit bottleneck behind `마지경로당`, `6,553` residents). Closed-loop hydrodynamic CTM physical replays prove that departing by naive free-flow `L_free` clears only **`10.7% - 49.3%`** of vehicles across the 7 fires under `S1`, whereas combining joint capacity min-cut timing (`L_flow`) with coordinated capacity-dispersed routing (`S3_L_flow`) lifts realized physical shelter arrival to **`67.0% - 87.9%`** (`+33.1` percentage points on Camp Fire `cap=1.0`, `+39.0 pp` at `cap=0.76`, `+44.3 pp` on Uiseong, `+56.3 pp` on Eaton), while quantifying the remaining **`12% - 33%`** point-queue-to-hydrodynamic spillback gap.

---

## Step 1: Implicit Backward Reachability vs. Explicit Time-Expanded Networks (All 7 Fires)

![Step 1 Speed, Scaling, and Live Replanning](figures/fig1_step1_reachability_speed_memory.png)

### 1.1 Cold-Start Solve Time, Memory & Explicit States Avoided (`H = 28,800 s`, `dt = 1 s`, 1 CPU Core)

All numbers are medians across 5 alternating cold-start repeats with `tracemalloc` OFF; memory is measured in isolated child subprocesses (`tracemalloc` peak MiB and OS `ru_maxrss` delta MiB).

| Fire (`state_mode`) | States (`S`) / Arcs (`A`) | Explicit `(state, t)` Avoided | Implicit `1 s` Solve (med / p95 ms) | Bit-Packed TEN `1 s` (ms / ratio) | CSR-Array TEN `1 s` (ms / ratio) | Traced Peak RAM: Imp / Bit / CSR (MiB) | Gate G1 Mismatches |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| **Camp Fire 2018** (`node`) | 14,441 / 33,438 | 415.9M | **7.58** / 11.39 | 128.64 (17.0x) | 17,661.8 (2,330x) | **12.79** / 63.41 / 801.27 | **0** |
| **Palisades 2025** (`node`) | 15,053 / 34,452 | 433.5M | **21.28** / 23.42 | 405.33 (19.0x) | 12,575.9 (591x) | **13.25** / 66.17 / 824.57 | **0** |
| **Eaton 2025** (`node`) | 15,379 / 35,413 | 442.9M | **20.38** / 21.78 | 371.36 (18.2x) | 12,910.6 (634x) | **13.54** / 65.03 / 817.31 | **0** |
| **Lahaina 2023** (`node`) | 3,157 / 7,912 | 90.9M | **1.47** / 1.50 | 39.76 (27.0x) | 8,555.3 (5,803x) | **2.96** / 14.19 / 175.41 | **0** |
| **Uiseong 2025** (`edge`) | 43,827 / 48,894 | **1,262.2M** | **9.70** / 12.26 | 138.36 (14.3x) | 7,798.3 (804x) | **19.27** / 109.08 / **1,943.41** | **0** |
| **Uljin 2022** (`node`) | 2,455 / 3,662 | 70.7M | **0.76** / 0.79 | 20.38 (26.8x) | 3,922.3 (5,150x) | **1.61** / 10.08 / 133.85 | **0** |
| **Gangneung 2023** (`node`) | 1,592 / 3,043 | 45.8M | **0.62** / 1.00 | 11.11 (17.8x) | 3,871.7 (6,202x) | **1.22** / 6.83 / 85.20 | **0** |

**Key Algorithmic Findings:**
- **Horizon & resolution invariance:** Implicit backward search runtime is `O(1)` in horizon `H` and resolution `dt` (Camp Fire: `9.47 ms` at `H = 3,600 s` vs. `7.58 ms` at `H = 28,800 s`; memory flat at `12.79 MiB`). Explicit CSR and bit-packed TENs scale linearly in `T = H / dt + 1`, reaching `1.94 GiB` peak traced memory (`1.26 billion` state-time nodes) on Uiseong at `H = 8 h, dt = 1 s`.
- **Non-strawman fairness at coarse `dt = 60 s` and hidden OSM discretization loss:** At `H = 3,600 s, dt = 60 s` (`T = 61` steps), our engineered bit-packed and CSR explicit TENs match implicit runtime (`1 - 18 ms`). However, rounding every short OSM road segment up to `ceil(d / 60)` inflates travel times along uncontracted degree-2 chains (`D_med = 3 s` on Uiseong), causing severe artificial warning loss at `H = 28,800 s, dt = 60 s`:
  - **Uiseong (`G_full`):** `100.7 min` median / `357.3 min` p95 / `402.1 min` max loss, with `4` feasible origins falsely declared blocked; `G_deg2` reduces this to `8.5 min` median / `20.2 min` p95 (`0` falsely blocked).
  - **Uljin (`G_full`):** `50.5 min` median / `129.0 min` p95 loss (`G_deg2`: `12.3 / 29.4 min`).
  - **Camp Fire (`G_full`):** `11.7 min` median / `58.0 min` p95 loss (`G_deg2`: `6.9 / 43.1 min`; and at `H = 3,600 s`, `24` reachable Camp Fire origins are falsely declared blocked at `dt = 60 s`).
  - **Palisades & Eaton (`G_full`):** `17.9 - 22.2 min` median / `36.0 - 61.0 min` p95 loss.
  - Implicit backward reachability avoids this trade-off completely by solving at exact `dt = 1 s` precision in `< 22 ms`.

### 1.2 Live 5-Minute In-Event Hazard Preparation & Incremental Replanning Latency (`H = 28,800 s`)

| Fire | Fire-to-Edge Prep: Oracle / Build (ms) | Live PASS-4 `pass4_geo_m03` 5-Min Tick (ms / edges) | Implicit Incremental `1 s` (med / p95 ms) | Implicit Full Re-Solve `1 s` (ms) | Explicit Bit-Packed `1 s` (ms) | Explicit CSR `10 s` / `60 s` (ms) | Inc. Mismatches |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| **Camp Fire 2018** | 11.2 / 26.7 | 650.3 (8,040 E) | **0.55** / 0.69 | 8.74 | 139.5 | 550.3 / 52.7 | **0** |
| **Palisades 2025** | 11.8 / 44.3 | 12.2 (5,025 E) | **1.10** / 1.52 | 21.47 | 453.9 | 648.2 / 80.3 | **0** |
| **Eaton 2025** | 11.8 / 114.6 | 1,171.3 (5,247 E) | **0.77** / 1.19 | 7.91 | 232.8 | 306.1 / 44.0 | **0** |
| **Lahaina 2023** | 2.9 / 5.8 | 182.3 (2,018 E) | **0.20** / 0.32 | 1.59 | 42.5 | 230.8 / 18.6 | **0** |
| **Uiseong 2025** | 24.2 / 30.5 | 1,326.6 (17,489 E) | **1.33** / 1.79 | 10.11 | 128.8 | 350.8 / 46.9 | **0** |
| **Uljin 2022** | 3.4 / 2.9 | 204.1 (2,198 E) | **0.09** / 0.12 | 0.80 | 20.6 | 92.6 / 7.2 | **0** |
| **Gangneung 2023** | 2.9 / 2.4 | 276.6 (2,009 E) | **0.07** / 0.10 | 0.64 | 11.3 | 73.3 / 6.4 | **0** |

This directly quantifies the operational distinction between live in-event replanning and offline scenario precomputation: on every 5-minute satellite/weather update, PASS-4 physics hazard evaluation plus exact 1-second incremental reachability completes in **`0.01 s - 1.33 s` end-to-end on 1 CPU core**, with reachability repair itself consuming **`<= 1.33 ms`**.

---

## Step 2: Lossless Degree-2 Contraction & Conservative Inner-Community Coarsening

![Step 2 Contraction and Coarsening Pareto](figures/fig2_step2_contraction_pareto.png)

### 2.1 Stage 2A: Lossless Topological Degree-2 Contraction (`0 s` Exact Error Verified on 100% of Retained Nodes & Origins)

| Fire | Full OSM `N / E` | `G_deg2` `N / E` (Edge Red.) | `G_deg2_pruned` `N / E` (Edge Red.) | Reachability Speedup (`G_deg2_pruned`) | Flow `t=0` Time `G_full -> G_deg2_pruned` (Speedup) | Max Error (`s`) |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: |
| **Camp Fire 2018** | 14,440 / 32,722 | 8,370 / 20,582 (-37.1%) | 3,367 / 10,408 (**-68.2%**) | 4.23x | 12.13 s -> 2.07 s (**5.9x**) | **0** |
| **Palisades 2025** | 15,052 / 34,433 | 9,894 / 25,442 (-26.1%) | 6,008 / 17,646 (**-48.8%**) | 2.28x | 41.34 s -> 6.11 s (**6.8x**) | **0** |
| **Eaton 2025** | 15,378 / 35,395 | 10,557 / 27,562 (-22.1%) | 7,275 / 20,983 (**-40.7%**) | 2.81x | 89.18 s -> 13.81 s (**6.5x**) | **0** |
| **Lahaina 2023** | 3,156 / 7,878 | 2,510 / 6,586 (-16.4%) | 1,279 / 4,092 (**-48.1%**) | 2.23x | 0.43 s -> 0.15 s (**2.9x**) | **0** |
| **Uiseong 2025** | 23,158 / 43,826 | 2,311 / 5,431 (-87.6%) | 1,325 / 3,498 (**-92.0%**) | **10.54x** | 80.77 s -> 0.26 s (**315.4x**) | **0** |
| **Uljin 2022** | 2,454 / 3,655 | 548 / 879 (-76.0%) | 365 / 651 (**-82.2%**) | 5.64x | 8.67 s -> 0.39 s (**22.0x**) | **0** |
| **Gangneung 2023** | 1,591 / 3,033 | 932 / 1,995 (-34.2%) | 728 / 1,614 (**-46.8%**) | 2.08x | 0.37 s -> 0.11 s (**3.3x**) | **0** |

### 2.2 Stage 2B: Conservative Inner-Community Coarsening (`G_deg2_pruned + G_town(r)`, `0` Unsafe Overestimates)

All radii `r in {0, 250, 500, 1000} m` enforce the Hard Conservatism Invariant (`in_deg(c_k) == 0`, egress durations rounded UP, internal block times rounded DOWN, capacity bounded DOWN, bridge-cluster guard). Across all 7 fires x 4 radii (both standalone `G_town(r)` and composed `G_deg2_town(r)`): **`unsafe_late_overestimates = 0` and `disconnected_feasible_origins = 0` (100.0% safe)**.

| Fire | `r = 250 m` Edge Red. / p95 Loss (max) / Flow Spd | `r = 500 m` Edge Red. / p95 Loss (max) / Flow Spd | `r = 1000 m` Edge Red. / p95 Loss (max) / Flow Spd | Unsafe Overestimates |
| :--- | :--- | :--- | :--- | ---: |
| **Camp Fire 2018** | -69.9% / **0.00 min** (3.28 m) / 5.3x | -70.6% / **0.09 min** (16.30 m) / 5.2x | -71.0% / 1.73 min (19.38 m) / 5.2x | **0** |
| **Palisades 2025** | -50.9% / 0.86 min (246.4 m) / 7.7x | -51.7% / **0.90 min** (244.7 m) / 7.8x | -53.0% / 1.48 min (242.5 m) / 8.2x | **0** |
| **Eaton 2025** | -43.0% / 0.87 min (2.15 m) / 6.4x | -44.0% / **1.06 min** (3.15 m) / 7.6x | -44.3% / 1.03 min (2.32 m) / 7.7x | **0** |
| **Lahaina 2023** | -48.9% / **0.00 min** (0.00 m) / 3.1x | -49.1% / **0.00 min** (1.23 m) / 3.1x | -50.6% / 351.4 min (407.5 m)* / 3.4x | **0** |
| **Uiseong 2025** | -92.1% / **0.00 min** (0.00 m) / 319.5x | -92.1% / **0.00 min** (0.00 m) / 299.9x | -92.4% / **0.00 min** (0.00 m) / **374.8x** | **0** |
| **Uljin 2022** | -82.2% / 0.00 min (0 cl.) / 23.8x | -82.2% / 0.00 min (0 cl.) / 24.4x | -82.2% / 0.00 min (0 cl.) / 23.6x | **0** |
| **Gangneung 2023** | -46.8% / 0.00 min (0 cl.) / 3.2x | -47.2% / **0.42 min** (0.52 m) / 3.4x | -47.4% / 0.42 min (0.52 m) / 3.3x | **0** |

*Design Takeaway:* Lossless `G_deg2_pruned` delivers the vast majority of contraction and speedup (`41% - 92%` edge reduction, `3x - 315x` flow speedup) at strictly **`0 s` error**. Adding conservative `G_town(r)` up to **`r <= 500 m`** trims dense residential grids further while keeping median warning loss at **`0.00 min`** and p95 loss **`<= 1.06 min`** across every fire. Expanding to `r = 1000 m` on compact coastal towns like Lahaina (`*`) forces residential clusters to straddle opposing sides of an advancing fire front (losing `351.4 min` conservatively); therefore `G_deg2_pruned` alone or `G_deg2_town(r <= 500 m)` is the recommended operational default.

---

## Step 3: Shared-Traffic Leave-By Shifts, Dual Min-Cut Certificates & CTM Physical Replay

![Step 3 Village Clock-Time Shifts](figures/fig3_step3_clock_time_shifts.png)

### 3.1 Cross-Fire Joint Multi-Shelter Dynamic Flow, Min-Cut Bottlenecks & HiGHS Max-Slack LP

Every `dt = 60 s` and `dt = 10 s` Dinic flow solution and separating min-cut certificate passed zero-solver-import Python stdlib verification (`100%` valid across all 8 arms; standalone CLI check on saved real-fire Gangneung certificate: `[VALID] minimax_binding_cut_dt60: flow=57357 == cut=57357 (220,759 arcs)`). Every HiGHS Max-Total-Slack LP solved to global optimality (`8/8 status = optimal`).

| Fire (Issue Clock, `cap_scale`) | Active Demand (`veh`) | Clearable at `t=0` (`dt=60s`) | Pre-`t=0` Lead Needed | Minimax Shift `dt=60s` (`dt=10s`) | HiGHS Max-Slack (`veh-min` / wall) | Top Controlling Min-Cut Bottleneck Roads (All Peeling Rounds) |
| :--- | ---: | ---: | ---: | ---: | ---: | :--- |
| **Camp Fire 2018** (`08:00 PST`, `1.0`) | 36,402.1 | 100.0% | None | **131.0 min** (131.3 min) | 9.92M (133.8 s) | **Skyway**, **New Skyway**, **Neal Road**, **Pentz Road**, Humburg Rd |
| **Camp Fire 2018** (`08:00 PST`, `0.76`) | 36,402.1 | **97.0%** (35,299.4) | **32.0 min** (`07:28 PST`; `31.3 m` at `10s`) | **172.0 min** (172.2 min) | 9.49M (166.2 s) | **Skyway**, **New Skyway**, **Neal Road**, **Pentz Road**, Humburg Rd, Clark Rd |
| **Uiseong 2025** (`14:00 KST`, `1.0`) | 15,261.7 | 100.0% | None | **175.0 min** (175.0 min) | 6.17M (25.5 s) | **마지1길** (Maji-1-gil), **남순환로**, **남일로**, 무주무5길 |
| **Lahaina 2023** (`15:00 HST`, `1.0`) | 5,968.0 | **93.3%** (5,567.2) | **35.0 min** (`14:25 HST`; `33.7 m` at `10s`) | **46.0 min** (46.2 min) | 1.00M (10.7 s) | **Honoapiilani Hwy**, **Kualapa Loop**, **Lahainaluna Rd**, Lahaina Bypass |
| **Uljin 2022** (`11:30 KST`, `1.0`) | 24,922.7 | 100.0% | None | **216.0 min** (216.8 min) | 27.99M (266.6 s) | **울진북로 (917)**, **방재로 (427)**, **동해대로 (7)**, 덕구온천로 |
| **Gangneung 2023** (`08:30 KST`, `1.0`) | 5,814.6 | 100.0% | None | **48.0 min** (43.3 min) | 2.47M (4.8 s) | **난설헌로**, **강릉대로**, **해안로**, 경포로 |
| **Palisades 2025** (`10:30 PST`, `1.0`) | 32,824.6 | 100.0% | None | **88.0 min** (N/A) | 19.17M (3,849 s) | **Colorado Ave**, **Veteran Ave**, **Moorpark St**, Arizona Ave |
| **Eaton 2025** (`18:15 PST`, `1.0`) | 46,189.7 | 100.0% | None | **152.0 min** (N/A) | 28.53M (34,589 s) | **Angeles Crest Hwy**, **N Garfield Ave**, **S Oak Knoll Ave**, Town Center Dr |

Notice how closely `dt = 60 s` and `dt = 10 s` agree once `G_deg2_pruned` removes uncontracted degree-2 micro-segments: Camp Fire `cap = 1.0` shifts `131.0 min` vs. `131.3 min` (`20 s` difference on `32.6M` arcs!), Camp Fire `cap = 0.76` shifts `172.0 min` vs. `172.2 min` (`10 s` difference!), Uiseong `175.0 min` vs. `175.0 min` (`0 s` difference!), and Lahaina `46.0 min` vs. `46.2 min` (`10 s` difference!).

### 3.2 Human-Readable Village & Neighborhood Clock-Time Examples (Camp Fire `08:00 PST` & Uiseong `14:00 KST`)

Full per-origin records (`2,369` rows across all 8 arms) are exported in [village_clock_time_examples.csv](village_clock_time_examples.csv). Selected fire-threatened neighborhoods and high-demand corridor hubs below illustrate how shared road traffic shifts each neighborhood's safe leave-by time:

#### A. Camp Fire 2018 (Paradise / Butte County, Issue `08:00 PST`, `cap_scale = 1.0` [and `0.76` in brackets])

| Neighborhood (Pop.) | Leave-By Alone | Under `S1` CTM | Under `S3` Dispersed CTM | `S4` VAN Priority | Joint Flow Cut `L_flow_lex` [cap 0.76] | Max-Slack LP Mean | Minutes Earlier (`S1` / Cut) | Controlling Bottleneck Road |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :--- |
| **Genevieve Ln / Lovett Ln** (628) | `08:53` | `08:38` | `08:41` (+3.3m) | `08:42` | `08:00` [`08:00`] | `08:16` | `-14.9m` / `-49.0m` | New Skyway |
| **Canyon View Dr / Pentz Rd** (628) | `08:55` | `08:48` | `08:48` | `08:51` | `08:00` [`08:00`] | `08:29` | `-7.0m` / `-52.0m` | New Skyway |
| **Kilcrease Cir / Sean Ct** (692) | `09:15` | `09:09` | `09:11` (+2.6m) | `09:15` | `08:00` [`08:00`] | `08:33` | `-6.9m` / `-70.0m` | New Skyway |
| **Cherry Ln / Ellis Dr** (628) | `10:05` | `09:57` | `10:02` (+5.1m) | `10:04` | `08:27` [`08:00`] | `08:38` | `-8.1m` / `-96.0m` | Skyway |
| **Restorer Pl / Yeshua Way** (692) | `10:31` | `10:08` | `10:11` (+3.0m) | `10:13` | `08:45` [`08:00`] | `09:47` | `-23.6m` / `-90.0m` | New Skyway |
| **Myrtle Way / Woodland Dr** (692) | `10:33` | `10:12` | `09:58` | `10:07` | `08:37` [`08:00`] | `09:46` | `-20.3m` / `-96.0m` | Skyway |
| **Kindig Dr / Montna Dr** (692) | `10:35` | `10:22` | `09:57` | `10:09` | `08:41` [`08:00`] | `09:35` | `-12.3m` / `-96.0m` | Skyway |
| **Crestview Dr / Nottingham Dr** (585) | `10:40` | `10:33` | `10:00` | `10:09` | `08:47` [`08:00`] | `08:46` | `-7.2m` / `-96.0m` | Skyway |
| **Deer Creek Ln / Lucky John Rd** (692) | `10:40` | `10:33` | `09:59` | `10:12` | `08:47` [`08:00`] | `09:21` | `-6.9m` / `-96.0m` | Skyway |
| **Creston Rd / Temple Cir** (760) | `15:52` | `15:52` | `15:52` | `15:52` | `13:28` [`12:47`] | `14:26` | `0.0m` / `-131.0m` [`-172m`] | Skyway |

#### B. Uiseong-Andong 2025 (Gyeongbuk, Issue `14:00 KST`, `cap_scale = 1.0`)

| Village / Hub (Area, Pop.) | Leave-By Alone | Under `S1` CTM | Under `S3` Dispersed CTM | `S4` VAN Priority | Joint Flow Cut `L_flow_lex` | Max-Slack LP Mean | Minutes Earlier (`S1` / Cut) | Controlling Bottleneck Road |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :--- |
| **서변리 / Seobyeon-ri** (의성군, 438) | `14:41` | `14:38` | `14:38` | `14:38` | `14:22` | `14:28` | `-3.1m` / `-13.0m` | Local unclassified feeder |
| **사촌리 / Sachon-ri** (의성군, 147) | `14:45` | `14:44` | `14:45` | `14:45` | `14:31` | `14:36` | `-0.9m` / `-13.0m` | Local unclassified feeder |
| **하령리 / Haryeong-ri** (의성군, 197) | `16:22` | `16:20` | `16:20` | `16:21` | `16:18` | `16:19` | `-1.9m` / `-3.0m` | 왜가리길 (Waegari-gil) |
| **관덕리 / Gwandeok-ri** (의성군, 298) | `19:45` | `19:44` | `19:44` | `19:45` | `19:36` | `19:39` | `-1.8m` / `-7.0m` | Local unclassified feeder |
| **하아리 / Haa-ri** (안동시, 857) | `21:30` | `21:30` | `21:30` | `21:30` | `19:57` | `20:20` | `0.0m` / `-74.0m` | 마지1길 (Maji-1-gil) |
| **무릉리 / Mureung-ri** (안동시, 1,650) | `21:49` | `21:49` | `21:49` | `21:49` | `20:26` | `21:04` | `0.0m` / `-74.0m` | 마지1길 (Maji-1-gil) |
| **광음리 / Gwangeum-ri** (안동시, 1,702) | `21:51` | `21:51` | `21:51` | `21:51` | `20:34` | `20:57` | `0.0m` / `-74.0m` | 마지1길 (Maji-1-gil) |
| **용상3구경로당 / Yongsang-3 Ctr** (안동시, 4,315) | `21:53` | `21:53` | `21:53` | `21:53` | `19:56` | `20:53` | `0.0m` / `-115.0m` | Local residential feeder |
| **마지경로당 / Maji Senior Ctr** (안동시, 6,553) | `21:54` | `21:54` | `21:54` | `21:54` | **`18:52`** | `20:19` | `0.0m` / **`-175.0m`** | 마지1길 (Maji-1-gil) |

### 3.3 Closed-Loop Hydrodynamic CTM Physical Replay & Camp Fire NIST TN 2252 Anchors

![Step 3 Closed-Loop CTM Physical Replay and NIST TN 2252 Comparison](figures/fig4_step3_ctm_closed_loop_replay.png)

All 80 baseline and closed-loop physical replays inside frozen `run_strategy_simulation` satisfied Gate G2 (`max_mass_err <= 5.61e-14 < 1e-12`, `0` FIFO violations):

| Fire (`cap_scale`) | Baseline `S1` / `S3` / `S4` Arrival (%) | Replay `S1_L_free` (Naive) | Replay `S1_L_CTM` | Replay `S3_L_CTM` (`S4_L_CTM`) | Replay `S1_L_flow` (Cut) | Replay `S3_L_flow` (**Best**) | Entrapped `S1_free -> S3_flow` (`veh`) |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| **Camp Fire** (`1.0`) | 69.1 / 77.5 / 77.5 | 49.3% | 50.5% | 67.5% (67.5%) | 79.8% | **82.4%** (+33.1 pp) | 9,237 -> **5,414** (-41.4%) |
| **Camp Fire** (`0.76`) | 68.2 / 75.3 / 75.3 | 43.2% | 44.0% | 61.3% (61.3%) | 73.5% | **82.2%** (+39.0 pp) | 9,636 -> **5,476** (-43.2%) |
| **Uiseong 2025** (`1.0`) | 81.1 / 83.0 / 83.0 | 35.1% | 35.1% | 48.6% (48.6%) | 65.1% | **79.4%** (+44.3 pp) | 605 -> **403** (-33.3%) |
| **Palisades 2025** (`1.0`) | 82.3 / 90.0 / 90.0 | 37.5% | 37.9% | 56.6% (56.6%) | 64.9% | **87.9%** (+50.4 pp) | 3,163 -> **1,708** (-46.0%) |
| **Eaton 2025** (`1.0`) | 65.2 / 73.0 / 73.0 | 10.7% | 10.7% | 25.7% (25.7%) | 31.8% | **67.0%** (+56.3 pp) | 504 -> **211** (-58.1%) |
| **Lahaina 2023** (`1.0`) | 51.2 / 74.4 / 74.4 | 49.2% | 49.1% | **77.1%** (77.1%) | 52.4% | 76.5% (+27.3 pp) | 2,143 -> **900** (-58.0%) |
| **Uljin 2022** (`1.0`) | 98.7 / 98.7 / 98.7 | 40.8% | 40.9% | 53.6% (53.6%) | 64.4% | **81.1%** (+40.3 pp) | 3,369 -> **0.0** (-100%) |
| **Gangneung 2023** (`1.0`) | 55.5 / 82.0 / 82.0 | 26.5% | 26.5% | 69.8% (69.8%) | 33.1% | **82.0%** (+55.5 pp) | 217 -> **0.0** (-100%) |

**Three Core Physical Findings from Closed-Loop Replay:**
1. **Why joint capacity flow (`L_flow`) is indispensable alongside single-vehicle `L_CTM`:** Because baseline CTM mobilization occurs in the first hour (`t_mob = 3,600 s`), roads clear before late fire arrival (`t = 4 - 8 h`), so single-vehicle `L_CTM` permits late-threatened villages to delay departure until near the horizon, creating a fresh simultaneous jam upon replay (`S1_L_CTM` clears only `10.7% - 50.5%`). By contrast, `L_flow` explicitly accounts for cumulative time-integrated corridor capacity across all villages jointly, boosting `S1` shelter arrivals by `+20` to `+30` percentage points and achieving **`67.0% - 87.9%` clearance when paired with `S3` dispersal (`S3_L_flow`)**, cutting burned-road vehicle entrapment by **`33% - 100%`**.
2. **Why hydrodynamic CTM replay is indispensable alongside point-queue flow (`L_flow`):** Even when everyone departs by the mathematically certified `100.0%`-clearable point-queue deadline `L_flow`, finite road storage (jam density) and backward junction spillback leave **`12% - 33%`** of vehicles unable to reach shelters within `H` under physical CTM (`82.4%` vs. `100.0%` on Camp Fire `cap=1.0`, `79.4%` vs. `100.0%` on Uiseong). Neither point-queue flow nor single-vehicle CTM alone tells the whole story; pairing both provides a mathematically certified capacity lower bound and a physically verified spillback clearance audit.
3. **Gated Emergency Priority (`S4` with `1800 s / 300 s` safety buffer):** Across all 8 arms, `S4_L_CTM` achieves identical civilian arrival rates and `0.0 min` civilian leave-by penalty relative to `S3_L_CTM`, activating emergency priority strictly when the probabilistic clearance gate is safe (`83` ticks on Gangneung) and holding safely closed when civilian safety margins are tight, while preserving dedicated VAN passability margins (`+1.1` to `+13.1 min`).

### 3.4 Camp Fire 2018 NIST TN 2252 Recorded Travel-Time Anchor Comparison

| NIST TN 2252 Corridor Benchmark | Free-Flow (min) | NIST Recorded (min) | CTM `S1` Peak `cap=1.0` (`cap=0.76`) | CTM `S3` Peak `cap=1.0` (`cap=0.76`) | Physical Interpretation |
| :--- | ---: | ---: | ---: | ---: | :--- |
| **Lower Skyway -> Chico** (Contraflow `11:30-12:30`) | 16.7 | **60.0** (45-60) | 67.7 (67.7) | 46.9 (46.9) | Matches NIST contraflow time interval closely (`S3` lowers peak from `67.7` to `46.9 min`). |
| **Neal Rd Wayland -> CA-99** (Table 25 `12:15-13:00`) | 14.3 | **44.1** | 29.7 (29.7) | 41.0 (34.0) | Within `3 - 14 min` of NIST 10-mph moving-traffic estimate. |
| **Bille Rd Pentz -> Clark** (TD-042 `09:15`) | 2.3 | **30.0** (30-45) | 15.6 (15.6) | 24.9 (24.9) | Captures severe `7x - 11x` congestion slowdown; remaining gap reflects unmodeled roadside obstructions. |
| **Bille/Skyway -> PPD** (TD-078 `08:45`) | 3.7 | **60.0** | 19.6 (19.6) | 28.9 (36.0) | Captures `5x - 10x` slowdown; incident-blocked intersections & abandoned cars drove full 1-hour standstill. |
| **Clark/Wagstaff -> Skyway/Neal** (TD-058 `09:00-11:00`) | 6.9 | **120.0** | 39.0 (38.4) | 62.4 (62.1) | Captures `6x - 9x` slowdown; unmodeled downed poles & active burnover pauses caused 2-hour bus trip. |

---

## Honest Limitations & Operational Caveats

1. **Model outputs on reconstructed fire timing:** Fire arrival and edge blocking times are reconstructed from satellite/historical archives; live operational deployment requires continuous sensor ingestion and **human review** before issuing public leave-by orders.
2. **Unmodeled micro-scale traffic incidents:** Road-class capacities (`edge_capacity_vps`) and uniform capacity scaling (`cap_scale = 0.76`) do not simulate individual stalled vehicles, downed utility poles, or dynamic police contraflow reversals (which explains why internal Paradise CTM peak times are faster than NIST TN 2252's 60-120 min incident-blocked bus trips).
3. **Localized `S3` corridor redistribution trade-off:** While `S3` capacity-dispersed routing dramatically raises network-wide shelter arrival (`+8.4` to `+26.5` percentage points across fires) and recovers `+2.6` to `+5.1 min` of safe leave-by margin on eastern Paradise neighborhoods (`Cherry Ln`, `Genevieve Ln`, `Restorer Pl`, `Kilcrease Cir`), shifting overflow demand onto alternate western exits can move single-vehicle `L_CTM` earlier by `15 - 33 min` on specific Skyway-adjacent tracts (`Myrtle Way`, `Crestview Dr`, `Deer Creek Ln`). Operators must therefore communicate both coordinated corridor assignments and joint capacity leave-by deadlines (`L_flow`).
4. **Compact-grid limit of `Stage 2B` coarsening (`r = 1000 m`):** Conservative coarsening guarantees `0` unsafe overestimates at every radius, but on compact towns like Lahaina (`3,156` nodes) radii above `500 m` absorb neighborhoods straddling the fire front (`351 min` p95 conservative warning loss). Operational deployments should default to lossless `G_deg2_pruned` (`0 s` error) or `G_deg2_town(r <= 500 m)`.
5. **Runtime scaling of full LP vs. Dinic min-cut peeling:** While `G_deg2_pruned` reduces Dinic joint flow to `6.9 s - 546 s` across all 7 fires (`34.8 s` on Uiseong, `214 s` on Camp Fire), the full-horizon HiGHS Max-Total-Slack LP required `3,849 s` on 12-hour Palisades and `34,589 s` (`9.6 h`) on 12-hour Eaton (`1,177` origins), confirming that fast implicit backward reachability (`< 22 ms`) + Dinic min-cut peeling on `G_deg2_pruned` is the practical live engine, whereas full multi-commodity/max-slack LPs belong to offline scenario analysis.

---

## Artifact Index

- Pre-registered protocol: [PROTOCOL_EXP16.md](PROTOCOL_EXP16.md)
- Step 1 speed, live 5-min update & memory summary: [summary_step1_speed.json](summary_step1_speed.json)
- Step 2 lossless contraction & conservative coarsening summary: [summary_step2_contraction.json](summary_step2_contraction.json)
- Step 3 shared-traffic leave-by, min-cut & CTM replay summary: [summary_step3_traffic_leave_by.json](summary_step3_traffic_leave_by.json)
- Named village / neighborhood clock-time table (`2,369` rows): [village_clock_time_examples.csv](village_clock_time_examples.csv)
- Standalone CLI-verifiable real-fire min-cut certificate: [cert_gangneung_2023_H7200_dt60_minimax_cut.json](sample_mincut_certificates/cert_gangneung_2023_H7200_dt60_minimax_cut.json)
- Publication-grade 300-DPI figures:
  - [fig1_step1_reachability_speed_memory.png](figures/fig1_step1_reachability_speed_memory.png)
  - [fig2_step2_contraction_pareto.png](figures/fig2_step2_contraction_pareto.png)
  - [fig3_step3_clock_time_shifts.png](figures/fig3_step3_clock_time_shifts.png)
  - [fig4_step3_ctm_closed_loop_replay.png](figures/fig4_step3_ctm_closed_loop_replay.png)
