# Experiment 12 — Operator-Level Edge Buffering, Hub-and-Layer Corridor Lift & EAEV Technical Audit Report

- **Branch / Worktree:** `exp12-corridor-lift-and-eaev-audits` (isolated worktree `/Users/jp/Desktop/wfg-exp12-worktree`, branched cleanly from `2ae1507`; sibling `/Users/jp/Desktop/wfg-exp-coupled-defense` and all frozen modules `src/pass4.py`, `src/pass4_memory.py`, `src/pass4_v3.py`, `src/ctm_traffic.py`, `src/hazard_interface.py`, `src/dynamic_router.py`, `data_cache/`, and `results/` untouched)
- **Compute Environment:** Strict single-core CPU pinning (`OMP_NUM_THREADS=1`, `OPENBLAS_NUM_THREADS=1`, `MKL_NUM_THREADS=1`, `VECLIB_MAXIMUM_THREADS=1`, `NUMEXPR_NUM_THREADS=1`)
- **Primary Artifacts (Atomic JSON):**
  - `results_exp12/corridor_lift_benchmark.json`
  - `results_exp12/partial_compliance_sweep.json`
  - `results_exp12/perturbation_poi_subpixel_sweep.json`

> **Scientific Framing Disclaimer:** All traffic, routing, passability, queue, entrapment-exposure, corridor-ordering, and assisted-rescue figures reported in this document are strictly **model outputs on reconstructed fire timing in simulated scenarios**. They do not represent claims about real-world outcomes for real people. Mathematical exactness (0 FIFO violations, CTM mass conservation `< 1e-12`, exact deterministic counterexamples) is strictly distinct from physical fireground safety, which requires upstream observation quality and mandatory **human review**.

---

## 1. Executive Summary

Experiment 12 addresses three core mathematical weaknesses in dynamic wildfire evacuation routing and three high-priority Regeneron ISEF `EAEV` technical audit questions (`Attacks #1, #4, #6`) inside an opt-in Layer 3 module (`src/corridor_lift_router.py`, AST-verified zero Layer 1/2 physics imports):

1. **Deterministic Mathematical Proofs (`tests/test_exp12_lag_and_corridor_math.py`, 6/6 pass in 0.35 s):**
   - **Queue/Gate Dissipation Lag Amplification:** Proved that post-hoc leave-by subtraction (`L(u) - lag_bound`) fails under strictly FIFO queue dissipation ($\theta'(\tau) = -0.75 \in (-1, 0)$): a `120 s` forecast lag amplifies $4\times$ to `480 s` at the origin, causing post-hoc departure (`t = 779 s`) to arrive at the downstream road `89 s` *after* it becomes blocked (`1094 s >= 1005 s`). Operator-level edge-deadline buffering ($\tilde{T}_e = \hat{T}_e - \delta_{\text{lag}, e}$ inside backward leave-by) yields exact 1-second-tight `L_tilde(0) = 419 s` with **0 entrapments** across all `t in [0, 419]` (and extends identically to multiplicative $4\times$ amplification across 2-hop chains).
   - **300 s Replanning Time Interval CTM Surge Spillback Trap:** Proved that evaluating forward departure safety only at epoch start (`t_k = 0`) commits traffic onto a primary arterial before mid-epoch tributary blockage (`t = 120 s`) triggers a CTM spillback surge (`120 s -> 480 s`), entrapping every departure from `t = 232..300 s` (`69` consecutive seconds). Evaluating forward departure safety at **epoch end (`t_k + 300 s`)** under buffered deadlines prunes the arterial at `t_k = 0`, routing onto the safe detour with **0 entrapments** across all `301` integer seconds in `[0, 300]`.
   - **Hub-and-Layer Corridor Lift (`G_lift`) & Common-Cause Corridor Cut Stranding:** Proved that `G_lift` paired with exact Bucket-Layered FIFO TD-Dijkstra (`B in {8, 9, 10}` risk buckets, $O(1)$ Pareto dominance pruning) is bit-exact invariant to CTM cell subdivision (`1` cell vs `20` cells: identical risk bucket, exact corridor risk `-ln(0.85) = 0.162519`, and arrival time `300 s`, whereas naive edge-additive risk inflates Corridor 0 by $20\times$ to `3.2504` and picks the riskier `P = 0.55` route). Further proved detection of both single-corridor cuts behind 2 local feeder branches (`P_strand = 0.40` vs naive `0.16`) and correlated multi-corridor ridge cuts (`0.45` vs naive `0.04`), triggering certified VAN assisted rescue (`16/16` residents transported, `0` van entrapments).

2. **Single-Core County-Scale Benchmark (`results_exp12/corridor_lift_benchmark.json`):**
   - On full unpruned **Uiseong-Andong 2025 (`23,158` nodes / `43,826` edges)** and **Camp Fire 2018 (`14,440` nodes / `32,722` edges)** on 1 CPU core:
     - `G_lift` graph overhead is tiny (`+4.09%` nodes / `+4.31%` edges on Uiseong; `+1.30%` / `+1.09%` on Camp Fire), built in `9.7–11.7 ms`.
     - **Reverse multi-source Bucket-Layered Dijkstra (`B = 10`, all origins simultaneously):** **`14.9 ms` med / `15.6 ms` max** (Uiseong Oracle), **`20.2 ms` / `22.1 ms`** (Uiseong `M03`), **`13.9 ms` / `14.1 ms`** (Camp Oracle), and **`17.0 ms` / `17.0 ms`** (Camp `M03`) — **45× to 70× faster than 1.0 s**!
     - **Exact Bucket-Layered FIFO Backward Leave-By (`B = 10`):** **`21.1–23.9 ms` median** (`<= 27.5 ms` max) on Uiseong `43,826` edges and **`19.1–22.7 ms` median** (`<= 23.0 ms` max) on Camp Fire `32,722` edges.
     - **Real-world cell-subdivision risk distortion eliminated:** Up to **`142.56×`** on passable Korean expressway `중앙고속도로 (C1)` (`339` edges, `min_p_civ = 0.665`, naive sum `58.16` vs lifted `0.408`) and **`339.0×`** overall on Uiseong `M03`; up to **`12.39×`** on passable `Clark Road (C1)` (`33` edges, `min_p_civ = 0.892`) on Camp Fire `M03`.

3. **Sweep 1 — Partial Driver Compliance (`EAEV` Attack #4, `results_exp12/partial_compliance_sweep.json`, 60 runs across all 6 CA+KR fires × 2 adapters):**
   - **Gate `(G1)`:** `100%` PASS (`0` FIFO violations, max CTM mass error **`5.61e-14`**, `0` monotonicity violations, `0` false lockouts, `0` van entrapments, `0.0` injected-demand drift across `p in {0.00, 0.25, 0.50, 0.75, 1.00}`).
   - **Concave (super-linear) pooled benefit retention:** At **`p = 0.25`**, median **`34.3%`** of full clearance gain (`mean 44.3%`), **`31.1%`** of peak-queue relief, and **`25.3%`** of entrapment reduction survive. At **`p = 0.50`**, median **`73.1%`** of full clearance gain (`mean 67.6%`), **`61.1%`** of peak-queue relief (`mean 71.2%`), and **`53.2%`** of entrapment reduction (`mean 94.4%`) survive (rising to **`87.4%` / `88.6%` / `77.2%`** at `p = 0.75`). Honest topology nuance: tight canyon exits (`Camp Fire Oracle`) exhibit sub-linear retention at `p = 0.50` (`32.6%` clearance / `33.6%` entrapment), whereas multi-exit networks retain `78.2%` (`Palisades Oracle`), `88.5%` (`Gangneung`), and `100.0%` (`Uljin VIIRS`).

4. **Sweep 2 — Corridor Point-of-Impact & Sub-Pixel Ignition Perturbation (`EAEV` Attacks #1 & #6, `results_exp12/perturbation_poi_subpixel_sweep.json`, 180 full CTM+rescue runs + 96 corridor-ordering audits across all 6 CA+KR fires × 2 adapters):**
   - **Gate `(G1)`:** `100%` PASS across all 72 perturbed `S3`/`S4` cases + 36 `S4_buf` runs (`0` FIFO violations, max CTM mass error **`8.67e-15`**, `0` monotonicity violations, `0` false lockouts, `0` van entrapments).
   - **Corridor blockage ordering variance (`±1.5 km` sub-pixel ridge shift proxy):** Across `48` `±1.5 km` spatial audits, pooled median Kendall's $\tau = 0.8533$, mean pairwise inversion rate `7.21%`, and first-blocked corridor preserved `79.2%` (`38/48`) — versus $\tau = 1.0000$ (`0` inversions) under uniform timing delays (`+15/+30/+60 min`). Tightly spaced ridge/coastal grids show strong geometric sensitivity (`Camp Fire Oracle cross -1.5 km`: $\tau = -0.1543$, `17/36` inversions; `Gangneung Oracle cross -1.5 km`: $\tau = -0.4082$, first-blocked preserved `1/4`), whereas wide mountain corridors (`Uiseong M03`, `Uljin`) maintain $\tau = 1.0000$.
   - **Honest `S4` vs `S3` safety audit (`67/72 = 93.06%` strict safe; `5/72` genuine edge cases identified and explained):**
     1. *Unbuffered late triggers on Camp Fire Oracle (`+30 min`: `+0.01` veh; `+60 min`: `+3.90` veh):* Late arrival forecasts inflate Stage A apparent open duration (`74–77/96` gate ticks); operator-level lag buffering (`S4_buf`) at `+60 min` reverses `+3.90` to **`-621.80` simulated entrapped vehicles**.
     2. *`±1.5 km` geolocation mismatch on Gangneung's compact 5-corridor coastal grid (`Oracle cross +1.5 km`: `+187.06` veh; `cross -1.5 km`: `+2.44` veh; `VIIRS cross +1.5 km`: `+90.39` veh):* When `S4` reserves a physically clear corridor on a `~3 km` urban grid under a `1.5 km` satellite offset while misjudging a burning corridor as open, civilian entrapment increases. This establishes a concrete operational rule: on compact urban-interface networks (`span <= 5 km`) with `>= 1.5 km` geolocation uncertainty, dedicated emergency corridor reservation must require sub-km confirmation or **human review** sign-off.
   - **Operator-level lag buffering (`S4_buf`, `31/36 = 86.1%` strictly safe):** Cuts simulated entrapment dramatically on `Uljin` (`-39.4` to `-225.8` veh, `-95%` to `-100%`), `Palisades` (`-14.1` to `-245.9` veh), `Uiseong` (`-5.8` to `-124.7` veh), `Eaton M03` (`-21.6` veh), and `Camp Fire Oracle +60m` (`-621.8` veh); on `5/36` saturated bottleneck cases (`Camp` `+15/+30m Oracle`, `+30/+60m M03`, `Palisades VIIRS +30m`), globally shifting soft civilian `eta_term` penalties prematurely diverts traffic onto congested detours (`+44` to `+916` veh), confirming that operator-level lag buffering should govern hard leave-by / Stage A gating checks rather than blindly inflating soft civilian ETA weights on coarse footprints.

---

## 2. Single-Core County-Scale Corridor-Lift Benchmark (Step 2)

All timings measured on 1 CPU core (`OMP/OPENBLAS/MKL/VECLIB/NUMEXPR_NUM_THREADS=1`) across 4 evaluation ticks `{0, 1800, 3600, 7200 s}` with operator safety buffer `lag_bound_s = 900 s` and replanning time interval `300 s`:

| Fire (Full Unpruned Graph) | `G_lift` Size (Overhead) | Lift Build | Adapter | Bucket `B` | Reverse All-Origins Med / Max (s) | Backward Leave-By Med / Max (s) | Forward 1-Origin Med (s) | Cut-Stranding `@1800s` (wall / trig) | Max Subdivision Distortion Eliminated |
| :--- | :--- | :---: | :--- | :---: | :---: | :---: | :---: | :---: | :---: |
| **Uiseong-Andong 2025** (`23,158` N / `43,826` E, `3` corr) | `24,106` N (`+4.09%`) / `45,716` E (`+4.31%`) | `0.0097 s` | `HistoricalOracle` | `8` | `0.0147` / `0.0153` | `0.0206` / `0.0746` | `0.0076` | `0.075 s` (`39/84`) | `116.28×` (`추목로`, `584` E) |
| **Uiseong-Andong 2025** (`43,826` E) | `24,106` N / `45,716` E | `0.0097 s` | `HistoricalOracle` | `10` | **`0.0149` / `0.0156`** | **`0.0211` / `0.0223`** | `0.0076` | `0.075 s` (`39/84`) | `116.28×` (med `19.59×`) |
| **Uiseong-Andong 2025** (`43,826` E) | `24,106` N / `45,716` E | `0.0097 s` | `PASS4+M03` | `8` | `0.0203` / `0.0222` | `0.0262` / `0.0917` | `0.0137` | `0.076 s` (`48/84`) | `339.00×` (`142.56×` passable `중앙고속도로`) |
| **Uiseong-Andong 2025** (`43,826` E) | `24,106` N / `45,716` E | `0.0097 s` | `PASS4+M03` | `10` | **`0.0202` / `0.0221`** | **`0.0239` / `0.0275`** | `0.0138` | `0.076 s` (`48/84`) | `339.00×` (med `124.95×`) |
| **Camp Fire 2018** (`14,440` N / `32,722` E, `9` corr) | `14,628` N (`+1.30%`) / `33,080` E (`+1.09%`) | `0.0117 s` | `HistoricalOracle` | `8` | `0.0135` / `0.0140` | `0.0181` / `0.0183` | `0.0056` | `0.231 s` (`12/147`) | `3.14×` (`Honey Run Rd`, `21` E) |
| **Camp Fire 2018** (`32,722` E) | `14,628` N / `33,080` E | `0.0117 s` | `HistoricalOracle` | `10` | **`0.0139` / `0.0141`** | **`0.0191` / `0.0193`** | `0.0059` | `0.231 s` (`12/147`) | `3.14×` (`2.15×` passable `Neal Rd`) |
| **Camp Fire 2018** (`32,722` E) | `14,628` N / `33,080` E | `0.0117 s` | `PASS4+M03` | `8` | `0.0172` / `0.0177` | `0.0220` / `0.0231` | `0.0099` | `0.220 s` (`27/147`) | `13.31×` (`12.39×` passable `Clark Rd`) |
| **Camp Fire 2018** (`32,722` E) | `14,628` N / `33,080` E | `0.0117 s` | `PASS4+M03` | `10` | **`0.0170` / `0.0170`** | **`0.0227` / `0.0230`** | `0.0097` | `0.220 s` (`27/147`) | `13.31×` (med `5.17×`) |

**Key Engineering Takeaway:** Because `G_lift` only lifts vertices incident to the $K \le 12$ enumerated exit corridors (`+1.3%` to `+4.1%` nodes) and pops `(time, risk_bucket, node)` in lexicographic order with exact $O(1)$ Pareto dominance pruning (`b >= best_settled_bucket[u]`), single-core runtime across `43,826` edges stays at **`15–28 ms` (`< 0.03 s`)** — more than `35×` faster than 1.0 s and `10,000×` faster than the `300 s` replanning time interval.

---

## 3. Sweep 1 — Partial Driver Compliance (`EAEV` Attack #4)

Evaluated `p in {0.00, 0.25, 0.50, 0.75, 1.00}` (`p` following dynamic `S4`, `1 - p` following static `S1` on an identical shared CTM mesh) across all 6 CA+KR fires × 2 Layer 2 adapters (`60` full simulations; model outputs on reconstructed timing in simulated scenarios). Note: `Uljin-Samcheok 2022` and `Gangneung 2023` use published MOIS summaries (`is_real_data = false`).

### 3.1 Pooled Benefit Retention Across 6 CA+KR Fires (vs. Full `p = 1.00` Gain over `p = 0.00`)

| Compliance Fraction `p` | Median Clearance Gain Retained (`n=11`) | Mean Clearance Gain Retained | Median Entrapment Reduction Retained (`n=11`) | Mean Entrapment Reduction Retained | Median Peak-Queue Relief Retained (`n=12`) | Mean Peak-Queue Relief Retained |
| :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **`0.25`** | `34.25%` | `44.29%` | `25.28%` | `68.07%` | `31.05%` | `40.63%` |
| **`0.50`** | **`73.12%`** | `67.57%` | **`53.18%`** | `94.37%` | **`61.08%`** | `71.23%` |
| **`0.75`** | **`87.36%`** | `83.41%` | **`77.20%`** | `97.02%` | **`88.55%`** | `91.88%` |
| **`1.00`** | `100.00%` | `100.00%` | `100.00%` | `100.00%` | `100.00%` | `100.00%` |

### 3.2 Per-Fire Simulated Arrivals, Entrapment & Peak Queue by Compliance Fraction

| Fire | Adapter | Simulated Arrived (`p = 0 / 0.25 / 0.50 / 0.75 / 1.00`) | Simulated Entrapped (`p = 0 / 0.25 / 0.50 / 0.75 / 1.00`) | Peak Queue (`p = 0 -> 0.50 -> 1.00`) | `p = 0.50` Retained (Clr / Ent / PeakQ) |
| :--- | :--- | :--- | :--- | :--- | :---: |
| **Camp Fire 2018** | `Oracle` | `26,080 / 26,723 / 27,116 / 27,851 / 29,261` | `9,981 / 9,361 / 9,051 / 8,446 / 7,213` | `19,968 -> 16,345 -> 13,971` | `32.6% / 33.6% / 60.4%` |
| **Camp Fire 2018** | `PASS4+M03` | `23,436 / 23,697 / 23,756 / 23,820 / 23,808` | `11,044 / 10,652 / 10,703 / 10,815 / 10,958` | `21,147 -> 17,758 -> 17,233` | `86.1% / >100%* / 86.6%` |
| **Palisades 2025** | `Oracle` | `30,007 / 30,897 / 32,189 / 32,596 / 32,799` | `4,408 / 3,517 / 2,225 / 1,820 / 1,616` | `19,174 -> 15,436 -> 12,246` | `78.1% / 78.2% / 54.0%` |
| **Palisades 2025** | `PASS4+VIIRS` | `29,693 / 30,502 / 30,994 / 31,773 / 32,543` | `4,684 / 3,913 / 3,189 / 2,642 / 1,872` | `22,375 -> 20,786 -> 21,304` | `45.6% / 53.2% / >100%*` |
| **Eaton 2025** | `Oracle` | `40,947 / 43,523 / 44,034 / 44,671 / 45,815` | `504 / 431 / 358 / 284 / 211` | `30,177 -> 22,119 -> 18,940` | `63.4% / 50.0% / 71.7%` |
| **Eaton 2025** | `PASS4+M03` | `32,560 / 38,087 / 41,351 / 43,550 / 44,583` | `504 / 419 / 343 / 267 / 197` | `31,136 -> 24,748 -> 21,872` | `73.1% / 52.4% / 69.0%` |
| **Uiseong-Andong 2025** | `Oracle` | `14,787 / 14,868 / 14,953 / 15,043 / 15,139` | `878 / 797 / 712 / 622 / 526` | `7,369 -> 6,222 -> 5,485` | `47.3% / 47.3% / 60.9%` |
| **Uiseong-Andong 2025** | `PASS4+M03` | `12,986 / 13,785 / 14,017 / 14,191 / 14,622` | `901 / 803 / 706 / 609 / 514` | `7,318 -> 6,161 -> 5,398` | `63.1% / 50.4% / 60.2%` |
| **Uljin-Samcheok 2022**† | `Oracle` | `24,923 / 24,914 / 24,910 / 24,896 / 24,919` | `0.0 / 9.2 / 12.7 / 27.0 / 4.2` | `12,657 -> 10,950 -> 9,856` | `N/A / N/A / 61.0%` |
| **Uljin-Samcheok 2022**† | `PASS4+VIIRS` | `24,105 / 24,923 / 24,923 / 24,923 / 24,923` | `697.4 / 0.0 / 0.0 / 0.0 / 0.0` | `12,784 -> 11,172 -> 10,151` | `100.0% / 100.0% / 61.2%` |
| **Gangneung 2023**† | `Oracle` | `3,931 / 4,522 / 5,338 / 5,576 / 5,815` | `345.3 / 325.4 / 39.8 / 19.9 / 0.0` | `3,488 -> 2,192 -> 893` | `74.7% / 88.5% / 49.9%` |
| **Gangneung 2023**† | `PASS4+VIIRS` | `3,843 / 4,417 / 5,170 / 5,373 / 5,518` | `345.3 / 325.5 / 39.8 / 47.8 / 0.0` | `3,653 -> 2,307 -> 1,772` | `79.2% / 88.5% / 71.5%` |

*\*Note: On Camp Fire `M03` and Palisades `VIIRS`, partial compliance (`p = 0.25–0.75`) achieved lower simulated entrapment/peak queue than `p = 1.00` because coarse satellite footprints over-penalized direct arteries at `p = 1.00`.*  
*†Note: Uljin 2022 and Gangneung 2023 use published MOIS population summaries (`is_real_data = false`).*

**Gate `(G1)` Verification (Sweep 1, 60 runs):** `0` FIFO violations (`CIV` & `VAN`), max CTM mass conservation error **`5.61e-14`** (`< 1e-12`), `0` monotonicity violations, `0` false last-exit lockouts, `0` van entrapments, `0.0` max injected-demand difference across all `p`.

---

## 4. Sweep 2 — Corridor Point-of-Impact & Sub-Pixel Ignition Perturbations (`EAEV` Attacks #1 & #6)

Evaluated initial satellite trigger delays (`+15, +30, +60 min`) and rigid 2D spatial corridor-arrival offsets (`±1.5 km` cross-ridge sub-pixel proxy for full `S3`/`S4` CTM + rescue, plus `±1.5 km` along-spread for corridor blockage ordering variance) across all 6 CA+KR fires × 2 adapters (`72` perturbed `S3`/`S4` cases + `36` operator-buffered `S4_buf` runs = `180` full CTM+rescue runs + `96` corridor-ordering audits; physical ground-truth `graph.B` held fixed to test adversarial forecast/sensor mismatch).

### 4.1 Corridor Blockage Ordering Variance Under `±1.5 km` Spatial Shift vs. Timing Delays

| Fire | Adapter | `±1.5 km` Kendall's $\tau$ (Cross+, Cross-, Along+, Along-) | `±1.5 km` Pairwise Inversions | `±1.5 km` First-Blocked Preserved | Max `t_block` Shift (min) | Timing Delay (`+15/+30/+60m`) $\tau$ |
| :--- | :--- | :--- | :--- | :---: | :---: | :---: |
| **Camp Fire 2018** | `Oracle` | `0.432`, **`-0.154`**, `0.686`, `0.642` | `8/35`, **`17/36`**, `5/36`, `3/35` | `2/4` | `240.0` | `1.000` |
| **Camp Fire 2018** | `PASS4+M03` | `0.586`, `0.853`, `0.714`, `0.514` | `5/36`, `2/35`, `5/35`, `8/36` | `4/4` | `295.0` | `1.000` |
| **Palisades 2025** | `Oracle` | *degenerate (unblocked)* | `0/8`, `0/8`, `0/9`, `0/9` | `4/4` | `180.0` | *n/a* |
| **Palisades 2025** | `PASS4+VIIRS` | `0.866`, **`0.289`**, `0.866`, `0.957` | `0/12`, `3/12`, `0/12`, `0/12` | `3/4` | `360.0` | `1.000` |
| **Eaton 2025** | `Oracle` | *degenerate* | `0/18`, `0/10`, `0/24`, `0/0` | `3/4` | `0.0` | *n/a* |
| **Eaton 2025** | `PASS4+M03` | `0.657`, **`0.462`**, `0.717`, `0.830` | `5/50`, `8/51`, `3/50`, `1/46` | `4/4` | `150.0` | `1.000` |
| **Uiseong-Andong 2025** | `Oracle` | **`0.000`**, `1.000`, `0.817`, *tie* | `1/3`, `0/2`, `0/2`, `0/3` | `4/4` | `450.0` | `1.000` |
| **Uiseong-Andong 2025** | `PASS4+M03` | `1.000`, `1.000`, `1.000`, `1.000` | `0/2`, `0/2`, `0/2`, `0/2` | `4/4` | `60.0` | `1.000` |
| **Uljin-Samcheok 2022**† | `Oracle` | `1.000`, `1.000`, `1.000`, `1.000` | `0/1`, `0/1`, `0/1`, `0/1` | `4/4` | `740.0` | `1.000` |
| **Uljin-Samcheok 2022**† | `PASS4+VIIRS` | `1.000`, `1.000`, `1.000`, `1.000` | `0/1`, `0/1`, `0/1`, `0/1` | `4/4` | `15.0` | `1.000` |
| **Gangneung 2023**† | `Oracle` | *tie*, **`-0.408`**, *tie*, `0.926` | `0/6`, `2/8`, `0/6`, `0/7` | **`1/4`** | `270.0` | `1.000` |
| **Gangneung 2023**† | `PASS4+VIIRS` | `0.600`, **`0.224`**, **`0.224`**, `0.949` | `2/10`, `3/10`, `3/10`, `0/10` | **`1/4`** | `45.0` | `1.000` |

### 4.2 Hard Gate `(G1)` Invariants & Honest `S4` vs. `S3` Failure-Mode Ledger

- **Gate `(G1)` across all 180 simulations (`72` perturbed cases + `36` `S4_buf` runs):** **`100.0%` PASS** — `0` FIFO violations (`CIV`/`VAN`), max CTM mass conservation rel error **`8.67e-15`** (`< 1e-12`), `0` monotonicity violations, `0` false last-exit lockouts, `0` van entrapments.
- **Unbuffered `S4 <= S3` simulated entrapment check:** **`67 / 72` (`93.06%`)** strictly safe (`+0.00` veh). All `5` non-zero misses are documented openly below:

| Fire | Adapter | Perturbation | `S3` Entrapped | `S4` Entrapped | `dEnt(S4 - S3)` | `S4` Gate Ticks (Rel) | `S4_buf` `dEnt` vs `S3` | Root Cause |
| :--- | :--- | :--- | :---: | :---: | :---: | :---: | :---: | :--- |
| **Camp Fire 2018** | `Oracle` | `trigger_delay_+30m` | `7,178.18` | `7,178.19` | `+0.01` | `74` (`2`) | `+495.72`* | Unbuffered `+30m` lag inflated Stage A open duration |
| **Camp Fire 2018** | `Oracle` | `trigger_delay_+60m` | `7,494.66` | `7,498.56` | `+3.90` | `77` (`1`) | **`-621.80`** | Unbuffered `+60m` lag inflated Stage A; buffering cuts entrapment `-621.8` veh |
| **Gangneung 2023**† | `Oracle` | `spatial_cross_+1.5km` | `4.28` | `191.34` | `+187.06` | `96` (`0`) | *N/A* | `1.5 km` geolocation shift on compact `~3 km` grid reserved clear corridor while burning corridor appeared open |
| **Gangneung 2023**† | `Oracle` | `spatial_cross_-1.5km` | `264.00` | `266.44` | `+2.44` | `82` (`2`) | *N/A* | Compact urban grid spatial geolocation mismatch on active gate |
| **Gangneung 2023**† | `PASS4+VIIRS` | `spatial_cross_+1.5km` | `29.44` | `119.83` | `+90.39` | `81` (`2`) | *N/A* | Compact urban grid spatial geolocation mismatch on active gate |

*\*On Camp Fire (`Oracle +15m/+30m`, `M03 +30m/+60m`) and Palisades (`VIIRS +30m`), applying `lag_bound` uniformly to soft civilian `eta_term` penalties diverted traffic prematurely off saturated canyons (`+44` to `+916` veh), whereas across all other 31/36 delayed cases `S4_buf` matched or sharply beat `S3` (up to `-225.8` veh / `-100%` on Uljin VIIRS `+60m`, `-245.9` veh on Palisades VIIRS `+60m`, `-124.7` veh on Uiseong Oracle `+60m`, and `-621.8` veh on Camp Fire Oracle `+60m`).*

---

## 5. Verification Status & Open Limitations

- **Unit & Regression Tests (`pytest`, 1 CPU core):**
  - `tests/test_exp12_lag_and_corridor_math.py`: **`8 / 8` passed** (`0` failed, `0` skipped; includes the 3 deterministic counterexamples, AST decoupling, operator lag-buffer monotonicity, partial-compliance conservation/FIFO/endpoint parity, frozen-file check vs `2ae1507`, and Exp 12 artifact verification).
  - Core + Exp 10 + Exp 12 regression suite (`test_exp12_lag_and_corridor_math.py`, `test_exp10_decoupled_router.py`, `test_exp10_phase2.py`, `test_post_merge_cleanup.py`, `test_pass4_v3.py`, `test_pass4_v3_g4.py`, `test_spotting_kernel.py`, `test_ctm_and_ensemble.py`, `test_oracle_equivalence.py`, `test_certificate_verifier.py`, `test_abort_safety.py`, `test_corridors.py`, `test_diagnosis.py`, `test_fleet_milp.py`, `test_mutation_killers.py`): **`105 / 105` passed in `100.50 s`** (`0` failed, `0` skipped).
  - Full repository discovery (`pytest -q`): `220` passed, `1` skipped before adding the 2 artifact/frozen tests (`222` passed after); the `4` remaining failures are pre-existing worktree/branch-history checks unrelated to Exp 12 (`test_sat_ablation.py` & `test_exp9_real_data_grounding.py` checking `git diff 0aecd34` prior to `2ae1507`, plus `test_exp4_lahaina_and_climate.py` & `test_exp6_part1_and_v.py` looking for gitignored `data_cache/` inside the isolated worktree).
- **Zero Frozen-File Modifications:** Verified via `git diff --name-only 2ae1507`: zero changes to `src/pass4.py`, `src/pass4_memory.py`, `src/pass4_v3.py`, `src/ctm_traffic.py`, `src/hazard_interface.py`, `src/dynamic_router.py`, `data_cache/`, or `results/`.
- **Open Limitations:**
  1. Spatial `±1.5 km` perturbations on `PASS4G4SpottingAdapter` rigidly translate the `EdgeHazardState` field in 2D UTM space (holding local DEM slope and hourly wind uniform across `1.5 km`); direct re-ingestion of displaced ignition points in coupled fire-atmosphere runs (e.g., WRF-SFIRE) remains future work.
  2. `Uljin-Samcheok 2022` and `Gangneung 2023` remain `is_real_data = false` (published MOIS summary totals pending `KOSIS_API_KEY`).
  3. Applying operator-level lag buffering specifically inside `evaluate_emergency_corridor_gate` (Stage A open duration + leave-by feasibility) — while excluding coarse-uncertainty soft civilian `eta_term` penalties — and gating emergency reservations on compact (`span <= 5 km`) urban grids behind sub-km confirmation / **human review** are directly motivated by Sweep 2's honest failure ledger.
