# Experiment 17 Report: Dual-Map Multi-Resolution Evacuation Architecture (`G_detail` Coupled to `G_traffic` via Gateway Portals)

**Branch:** `exp17-dual-map-gateway-portal-ablation` (branched off `exp6-pass4-and-certbind` at `11e4212`)  
**Pre-Registered Protocol:** [PROTOCOL_EXP17_DUAL_MAP.md](PROTOCOL_EXP17_DUAL_MAP.md) (frozen and committed at `68abb67` prior to full benchmark execution)  
**Author:** Siyeong Park  
**Data & Environment Provenance:** `/Users/jp/Desktop/wildfire` was not reachable on this host; all benchmarks ran strictly on read-only cached repository datasets (`data_cache/`, `data_exp9/`, `data_exp13/`, `data_exp14/`, `data_exp15/`, `results_sat_ablation/`) with zero edits to any frozen code or data path (`git diff 11e4212` across all frozen paths is strictly empty). `/Users/jp/wildfireguardian-keys/keys.env` was checked and no external API keys were required.

> **Mandatory Scientific Framing & Counterfactual Scope Statement:** All leave-by times, compression ratios, multi-shelter time-expanded flow bounds, Cell Transmission Model (CTM) queue and arrival rates, mid-corridor fire-cut resilience counts, residential side-street exposure figures, assisted-rescue pickup counts, and empirical PeMS detector hindcasts in this report are strictly **model outputs on reconstructed fire timing in simulated scenarios**. They evaluate algorithmic and modeling trade-offs and are never claims about real-world outcomes or lives saved for real people. Terminology strictly follows Section 2.2 of `PROJECT_MASTER_CONTEXT.md`: roads are "blocked", safe periods are "time intervals", deadlines are "leave-by" times, margins are "safety buffers", uncertain escalations require "human review", and fire footprints are "burned area".

---

## 1. Executive Summary & Hard Verification Gates

Following the 22 December 2026 consultation with Prof. Steffen Borgwardt (CU Denver), Experiment 17 evaluates a **bidirectionally coupled dual-map evacuation architecture** that keeps `100%` of residential streets, turn rules, local fire-blocking time intervals, and door-to-door assisted-rescue pickup locations in a **Fine Routing & Rescue Map (`G_detail`)** while solving congestion, dispersed routing, and joint multi-shelter time-expanded flows on an ultra-compact **Macroscopic Traffic Skeleton (`G_traffic`)** linked through **Neighborhood Gateway Portals `{p}`**.

Across **10 historical wildfires** (all 7 unified Exp 13 fires under both `historical_oracle` and satellite `pass4_geo_m03`, plus all 3 external Exp 14/15 California PeMS detector fires spanning `64/64` matched 5-minute stations under locked `A3`), **175 controlled mid-corridor arterial cuts**, and **112 exact HiGHS time-dependent MILP rescue solves**, **every pre-registered hard verification gate passed with zero violations**:

| Hard Gate | Requirement | Verified Result | Status |
| :--- | :--- | :--- | :---: |
| **`G1` (Exactness, Conservation & Zero Unsafe Overestimates)** | `0` FIFO violations (`CIV`/`VAN`), CTM mass conservation `< 1e-12`, `0` `CIV <= VAN <= ENG` violations, `0` van entrapments (`100%` `verify_td_trips_valid`), `0.0%` unsafe late-departure overestimates (`L_dual(v) <= L_full(v)`). | 7-fire max mass error `6.28e-14`; PeMS max evacuee/bg mass error `4.70e-14` / `2.31e-14`; `0` FIFO violations; `0` monotonicity violations; `0` van entrapments across all `112` MILP solves (`0` `S4 < S3` dips); **`0` unsafe leave-by overestimates** across all 10 fires (free-flow + congested FIFO), 175 cuts, and 100 random fuzz graphs. | **PASS** |
| **`G2` (Single-Core Live Latency)** | Contention-free 1-core (`OMP_NUM_THREADS=1`) coupled `G_traffic <-> G_detail` routing update `< 100 ms` across all 7 fires (target `< 50 ms` median). | **`28/28` arm-fire combinations `< 100 ms`**: pooled median **`17.56 ms`**, max **`86.13 ms`** (`Arm_C` on Eaton `35,395 E`, `1,177` origins, vs. `Ref_Full 984.76 ms`, an **`11.4x–17.7x` speedup**). `Arm_A` median `15.35 ms` (max `55.71 ms`); `Arm_B` median `19.85 ms` (max `81.38 ms`); `Arm_C` median `20.85 ms` (max `86.13 ms`). | **PASS** |
| **`G3` (Clean Isolation & Unit/Regression Tests)** | `100%` pass in `tests/test_exp17_dual_map_coupling.py` + existing regression suite; zero frozen-path diffs vs. `11e4212`. | **`81/81` pytest tests passed** (`7/7` Exp 17 + `74/74` Exp 10–15 and core CTM/corridor/MILP tests in `119.64 s`); AST Layer 3 purity verified; `git diff 11e4212` across all frozen paths = **`0` lines**. | **PASS** |

### Bottom-Line Scientific Answer to the Core Question

1. **Naive GIS road-class filtering (`Arm_0_OSM_Tag`) fails catastrophically** and is strictly disqualified: it severs `71/71` (`100%`) of origins on Gangneung (`0.0%` arrival), drops `27/49` feasible origins on Uiseong (`44.4%` vs. `82.8%` `Ref_Full`), drops `262/322` shelters on Camp Fire (`53.1%` vs. `90.4%`), produces `2,962` (`t=0`) / `3,470` (`t=1800s`) false disconnections under mid-corridor cuts, and degrades every 64-station PeMS empirical metric (`dirMAE = 0.1488` vs. `0.1059`).
2. **Between `Arm_A_Pure_Trunk`, `Arm_B_Macro_Shortcuts`, and `Arm_C_Conditional_Hybrid`, no single static rule dominates every topology, but `Arm_C_Conditional_Hybrid` (Fire-Gated Emergency Bypass) is the best general operational default**, while **`Arm_B_Macro_Shortcuts` is superior in congestion-bottlenecked single-spine WUI canyons (`camp_fire_2018`) and for descriptive replication of unconstrained real-world highway rat-running (`PeMS A3`)**:
   - **Urban Grids (`eaton_2025`, `lahaina_2023`, `gangneung_2023`):** **`Arm_C` wins decisively** (`76.9%` Oracle `S3` arrival, beating `Ref_Full 76.6%` and `Arm_B 76.8%`; `100.0%` mid-corridor cut recovery `25 -> 0`; `-90.1%` to `-92.7%` less residential rat-running than `Arm_B`; highest `S4` door-to-door MILP rescue at `1,402` Oracle / `729` `M03`).
   - **Rural Mountain Valleys (`uiseong_yeongdeok_2025`, `uljin_samcheok_2022`):** **`Arm_C` wins under operational safety criteria** (`89.9%` vs. `Arm_B 90.6%` Oracle `S3` arrival while eliminating `99.2%–100.0%` of residential rat-running and recovering `78.2%–83.8%` of `Arm_A`'s mid-corridor cut disconnections), while `Arm_B` holds a `+4.2 pp` edge under coarse `2 km` `M03` satellite halos on Uiseong (`69.1%` vs. `64.9%`) and `100%` recovery on 2-hop chained cuts.
   - **WUI Canyons (`camp_fire_2018`, `palisades_2025`):** **Regime-dependent split.** On multi-corridor coastal canyons (`palisades_2025`), **`Arm_C` wins** (`90.0%` identical Oracle `S3` arrival, `100%` cut recovery `250 -> 0`, `-99.3%` less rat-running: `18.6` vs. `2,711.3 veh-h`). On single-spine congestion-saturated canyons where arterials jam *before* flames cut them (`camp_fire_2018`), **`Arm_B` wins throughput by `+15.0 pp`** (`90.2%` vs. `Arm_C 75.2%` / `Arm_A 73.9%`, cutting simulated entrapped vehicles from `8,085` to `2,394`, matching `Ref_Full 90.4%`), at the explicit cost of `633.9` (`S2`) / `1,994.9` (`S3`) `veh-h` on residential parallel connectors.

---

## 2. Axis 1: Dual-Map Compression, Single-Core Live Speed & Max-Flow Speedup

All latency measurements in Table 1 ran strictly sequentially on a **single CPU core (`OMP_NUM_THREADS=1`, `OPENBLAS_NUM_THREADS=1`, 5 repeats after warm-up)** measuring the complete coupled update (`Upward Aggregation + G_traffic S4 Routing + Downward G_detail Virtual-Shelter Reachability`) against apples-to-apples `Ref_Full` (`DynamicEvacuationRouter S4 + solve_exact_full_leave_by` on uncontracted `G_detail`). Joint all-shelters time-expanded Dinic max-flow ran at `dt = 60 s` over `H_flow = 7,200 s`.

### Table 1: Compression Ratios, 1-Core Coupled Update Latency & Joint Time-Expanded Max-Flow Speedup (7 Fires)

| Fire (Topology) | `G_detail` (`V` / `E` / Cells) | Arm | `G_traffic` `E` (% ret.) | CTM Cells (% ret.) | Shortcuts / Live Sh. | 1-Core Coupled Lat. (ms, med / p95) | Lat. Speedup vs. `Ref` | Joint TE Flow (`veh`, ratio vs. `Ref`) | Flow Wall (ms) & Speedup |
| :--- | :---: | :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **Camp '18** | `14,440` / `32,722` | `Ref_Full` | `32,722` (`100%`) | `8,771` (`100%`) | `0` / `322` | `62.95` / — | `1.0x` | `26,089` (`1.000`) | `37,739.7` (`1.00x`) |
| *(WUI Canyon)* | `8,771` cells | `Arm_0_OSM_Tag` | `826` (`2.5%`) | `787` (`9.0%`) | `0` / `60` | `19.87` / `19.97` | `3.2x` | `14,881` (`0.570`) | `469.8` (`80.34x`) |
| | `147` orig | **`Arm_A_Pure_Trunk`** | **`562` (`1.7%`)** | **`502` (`5.7%`)** | `0` / `15` | **`19.77` / `20.90`** | **`3.2x`** | `23,830` (`0.913`) | **`961.1` (`39.27x`)** |
| | | `Arm_B_Macro_Shortcuts` | `1,469` (`4.5%`) | `1,460` (`16.6%`) | `655` / `15` | `25.18` / `28.70` | `2.5x` | `26,631` (`1.021`) | `1,336.5` (`28.24x`) |
| | | `Arm_C_Conditional_Hybrid` | `1,469` (`4.5%`) | `1,460` (`16.6%`) | `655` / `15` | `24.61` / `24.63` | `2.6x` | `25,284` (`0.969`) | `1,297.7` (`29.08x`) |
| **Palisades '25** | `15,052` / `34,433` | `Ref_Full` | `34,433` (`100%`) | `15,414` (`100%`) | `0` / `8` | `211.49` / — | `1.0x` | `26,164` (`1.000`) | `173,963.1` (`1.00x`) |
| *(WUI Canyon)* | `15,414` cells | `Arm_0_OSM_Tag` | `1,056` (`3.1%`) | `981` (`6.4%`) | `0` / `2` | `34.31` / `34.38` | `6.2x` | `7,992` (`0.305`) | `1,546.5` (`112.49x`) |
| | `634` orig | **`Arm_A_Pure_Trunk`** | **`1,256` (`3.6%`)** | **`1,059` (`6.9%`)** | `0` / `3` | **`36.53` / `38.74`** | **`5.8x`** | `12,168` (`0.465`) | **`4,578.0` (`38.00x`)** |
| | | `Arm_B_Macro_Shortcuts` | `3,727` (`10.8%`) | `1,172` (`7.6%`) | `1,780` / `3` | `49.80` / `51.01` | `4.2x` | `13,204` (`0.505`) | `11,351.6` (`15.32x`) |
| | | `Arm_C_Conditional_Hybrid` | `3,727` (`10.8%`) | `1,172` (`7.6%`) | `1,780` / `3` | `52.48` / `52.58` | `4.0x` | `11,272` (`0.431`) | `10,799.6` (`16.11x`) |
| **Eaton '25** | `15,378` / `35,395` | `Ref_Full` | `35,395` (`100%`) | `19,183` (`100%`) | `0` / `8` | `984.76` / — | `1.0x` | `29,198` (`1.000`) | `136,487.0` (`1.00x`) |
| *(Urban Grid)* | `19,183` cells | `Arm_0_OSM_Tag` | `1,740` (`4.9%`) | `1,508` (`7.9%`) | `0` / `1` | `58.20` / `122.02` | `16.9x` | `6,102` (`0.209`) | `4,368.9` (`31.24x`) |
| | `1,177` orig | **`Arm_A_Pure_Trunk`** | **`2,776` (`7.8%`)** | **`1,687` (`8.8%`)** | `0` / `5` | **`55.71` / `61.16`** | **`17.7x`** | `24,289` (`0.832`) | **`11,330.9` (`12.05x`)** |
| | | `Arm_B_Macro_Shortcuts` | `7,863` (`22.2%`) | `2,597` (`13.5%`) | `3,970` / `5` | `81.38` / `98.38` | `12.1x` | `25,553` (`0.875`) | `15,764.7` (`8.66x`) |
| | | `Arm_C_Conditional_Hybrid` | `7,863` (`22.2%`) | `2,597` (`13.5%`) | `3,970` / `5` | `86.13` / `88.00` | `11.4x` | `22,808` (`0.781`) | `18,201.5` (`7.50x`) |
| **Lahaina '23** | `3,156` / `7,878` | `Ref_Full` | `7,878` (`100%`) | `2,445` (`100%`) | `0` / `15` | `12.54` / — | `1.0x` | `5,526` (`1.000`) | `4,163.3` (`1.00x`) |
| *(Urban Grid)* | `2,445` cells | `Arm_0_OSM_Tag` | `860` (`10.9%`) | `854` (`34.9%`) | `0` / `5` | `6.25` / `6.53` | `2.0x` | `6,130` (`1.109`) | `232.8` (`17.89x`) |
| | `45` orig | **`Arm_A_Pure_Trunk`** | **`184` (`2.3%`)** | **`168` (`6.9%`)** | `0` / `3` | **`4.71` / `4.79`** | **`2.7x`** | `5,661` (`1.024`) | **`228.6` (`18.22x`)** |
| | | `Arm_B_Macro_Shortcuts` | `446` (`5.7%`) | `445` (`18.2%`) | `176` / `3` | `5.96` / `6.12` | `2.1x` | `6,376` (`1.154`) | `286.4` (`14.54x`) |
| | | `Arm_C_Conditional_Hybrid` | `446` (`5.7%`) | `445` (`18.2%`) | `176` / `3` | `5.85` / `6.03` | `2.1x` | `6,376` (`1.154`) | `458.4` (`9.08x`) |
| **Uiseong '25** | `23,158` / `43,826` | `Ref_Full` | `43,826` (`100%`) | `23,716` (`100%`) | `0` / `12` | `120.33` / — | `1.0x` | `6,534` (`1.000`) | `10,468.5` (`1.00x`) |
| *(Rural Valley)* | `23,716` cells | `Arm_0_OSM_Tag` | `548` (`1.2%`) | `355` (`1.5%`) | `0` / `3` | `9.46` / `10.44` | `12.7x` | `6,596` (`1.010`) | `144.1` (`72.64x`) |
| | `84` orig | **`Arm_A_Pure_Trunk`** | **`395` (`0.9%`)** | **`318` (`1.3%`)** | `0` / `3` | **`15.35` / `15.47`** | **`7.8x`** | `4,831` (`0.739`) | **`314.1` (`33.33x`)** |
| | | `Arm_B_Macro_Shortcuts` | `1,205` (`2.8%`) | `1,185` (`5.0%`) | `505` / `3` | `19.85` / `19.97` | `6.1x` | `8,742` (`1.338`) | `772.7` (`13.55x`) |
| | | `Arm_C_Conditional_Hybrid` | `1,205` (`2.8%`) | `1,185` (`5.0%`) | `505` / `3` | `20.85` / `21.67` | `5.8x` | `4,810` (`0.736`) | `657.7` (`15.92x`) |
| **Uljin '22** | `2,454` / `3,655` | `Ref_Full` | `3,655` (`100%`) | `3,643` (`100%`) | `0` / `5` | `15.95` / — | `1.0x` | `11,514` (`1.000`) | `1,651.9` (`1.00x`) |
| *(Rural Valley)* | `3,643` cells | `Arm_0_OSM_Tag` | `822` (`22.5%`) | `753` (`20.7%`) | `0` / `5` | `5.32` / `5.98` | `3.0x` | `19,310` (`1.677`) | `1,813.4` (`0.91x`) |
| | `64` orig | **`Arm_A_Pure_Trunk`** | **`268` (`7.3%`)** | **`249` (`6.8%`)** | `0` / `5` | **`3.73` / `3.84`** | **`4.3x`** | `19,274` (`1.674`) | **`565.6` (`2.92x`)** |
| | | `Arm_B_Macro_Shortcuts` | `497` (`13.6%`) | `490` (`13.5%`) | `106` / `5` | `4.76` / `4.79` | `3.4x` | `19,238` (`1.671`) | `1,216.2` (`1.36x`) |
| | | `Arm_C_Conditional_Hybrid` | `497` (`13.6%`) | `490` (`13.5%`) | `106` / `5` | `4.96` / `5.01` | `3.2x` | `19,238` (`1.671`) | `909.0` (`1.82x`) |
| **Gangneung '23** | `1,591` / `3,033` | `Ref_Full` | `3,033` (`100%`) | `1,542` (`100%`) | `0` / `5` | `8.87` / — | `1.0x` | `5,815` (`1.000`) | `2,278.2` (`1.00x`) |
| *(Urban Grid)* | `1,542` cells | `Arm_0_OSM_Tag` | `230` (`7.6%`) | `0` (`0.0%`) | `0` / **`0`** | `0.08` *(vacuous)* | — | **`0` (`0.000`)** | `0.1` *(vacuous)* |
| | `71` orig | **`Arm_A_Pure_Trunk`** | **`298` (`9.8%`)** | **`274` (`17.8%`)** | `0` / `5` | **`2.89` / `2.90`** | **`3.1x`** | `5,814` (`1.000`) | **`201.5` (`11.30x`)** |
| | | `Arm_B_Macro_Shortcuts` | `564` (`18.6%`) | `559` (`36.3%`) | `141` / `5` | `3.88` / `3.93` | `2.3x` | `5,814` (`1.000`) | `202.9` (`11.23x`) |
| | | `Arm_C_Conditional_Hybrid` | `564` (`18.6%`) | `559` (`36.3%`) | `141` / `5` | `3.94` / `3.96` | `2.2x` | `5,814` (`1.000`) | `299.8` (`7.60x`) |
| **7-Fire Median** | — | `Ref_Full` | `100.0%` | `100.0%` | — | `62.95` (max `984.8`) | `1.00x` | — | `1.00x` |
| | | `Arm_A_Pure_Trunk` | **`3.65%`** | **`6.87%`** | `0` | **`15.35` (max `55.7`)** | **`4.27x`** | — | **`18.22x`** |
| | | `Arm_B_Macro_Shortcuts` | `10.82%` | `13.54%` | — | `19.85` (max `81.4`) | `3.35x` | — | `13.55x` |
| | | `Arm_C_Conditional_Hybrid` | `10.82%` | `13.54%` | — | `20.85` (max `86.1`) | `3.22x` | — | `9.08x` |

*Note on Joint TE Flow Ratio > 1.0 on Uljin (`1.67x`) and Lahaina (`1.15x`):* In the simplified portal-aggregated time-expanded flow graph, origin demand is injected directly at each origin's nearest Gateway Portal (bounded by `q_portal(p)`) rather than bottlenecked through narrow single-origin residential stub edges (`G_detail`), so the macroscopic `G_traffic` flow serves as a fast upper/bottleneck screening proxy on `G_traffic` rather than a replacement for full-network `Ref_Full` CTM replay (evaluated without self-scoring in Section 5). On Palisades, `G_traffic` flow drops to `0.43–0.51x` of `Ref_Full` because 5 of 8 shelters lie off the multi-origin shared trunk and are reached directly from nearby local pockets in `G_detail`.

![Experiment 17 Axis 1: Compression, Single-Core Coupled Latency and Joint Max-Flow Speedup](figures/fig1_compression_speed_and_flow.png)

---

## 3. Axis 2: Leave-By Fidelity & Strict Conservatism Invariant

Table 2 reports per-origin leave-by accuracy of `L_dual(v)` against exact full-network `L_full(v)` across all 7 unified fires under both free-flow travel times and fixed congested FIFO travel times (`d_td_ref` extracted from `Ref_Full S3` replay under `historical_oracle` and `pass4_geo_m03`).

### Table 2: Leave-By Fidelity & Zero Unsafe Overestimates (`L_dual(v) <= L_full(v)`) Across All 7 Fires

| Fire (`n_feas` orig) | Arm | Free-Flow False Disc. | Free-Flow Exact `0 s` Match | Free-Flow Med / p95 / Max Dev (min) | Oracle FIFO TD Med / p95 / Max Dev (min) | `M03` FIFO TD Med / p95 Dev (min) | Unsafe Overestimates (All Nodes, FF & TD) |
| :--- | :--- | :---: | :---: | :---: | :---: | :---: | :---: |
| **Camp '18** (`140`) | `Arm_0_OSM_Tag` | `12` | `44.3%` | `0.68` / `340.91` / `418.40` | `0.00` / `355.96` / `443.43` | `0.63` / `370.43` | **`0`** (`0.0%`) |
| | `Arm_A_Pure_Trunk` | `1` | `83.6%` | `0.00` / `16.60` / `281.05` | `0.00` / `23.46` / `282.70` | `0.00` / `4.20` | **`0`** (`0.0%`) |
| | **`Arm_B_Macro_Shortcuts`** | **`0`** | **`93.6%`** | **`0.00` / `0.48` / `4.68`** | **`0.00` / `15.70` / `16.97`** | **`0.00` / `0.88`** | **`0`** (`0.0%`) |
| | **`Arm_C_Conditional_Hybrid`** | **`0`** | **`92.9%`** | **`0.00` / `0.74` / `4.68`** | **`0.00` / `15.70` / `16.97`** | **`0.00` / `1.12`** | **`0`** (`0.0%`) |
| **Palisades '25** (`565`) | `Arm_0_OSM_Tag` | `0` | `30.6%` | `1.25` / `51.93` / `242.22` | `1.47` / `51.93` / `245.02` | `4.00` / `54.80` | **`0`** (`0.0%`) |
| | `Arm_A_Pure_Trunk` | `0` | `25.5%` | `0.82` / `45.92` / `242.22` | `0.83` / `45.92` / `245.02` | `4.17` / `69.15` | **`0`** (`0.0%`) |
| | **`Arm_B_Macro_Shortcuts`** | **`0`** | **`43.9%`** | **`0.03` / `45.07` / `242.12`** | **`0.10` / `45.07` / `243.65`** | **`0.95` / `68.30`** | **`0`** (`0.0%`) |
| | `Arm_C_Conditional_Hybrid` | `0` | `35.2%` | `0.17` / `45.92` / `242.12` | `0.27` / `45.92` / `243.65` | `1.67` / `69.15` | **`0`** (`0.0%`) |
| **Eaton '25** (`794`) | `Arm_0_OSM_Tag` | `14` | `2.1%` | `18.28` / `32.60` / `37.13` | `18.28` / `32.60` / `37.13` | `80.94` / `90.92` | **`0`** (`0.0%`) |
| | `Arm_A_Pure_Trunk` | `15` | `17.8%` | `0.52` / `9.48` / `11.65` | `0.52` / `9.48` / `11.65` | `1.58` / `9.77` | **`0`** (`0.0%`) |
| | **`Arm_B_Macro_Shortcuts`** | **`0`** | **`44.8%`** | **`0.15` / `9.26` / `11.05`** | **`0.15` / `9.26` / `11.05`** | **`0.65` / `9.63`** | **`0`** (`0.0%`) |
| | **`Arm_C_Conditional_Hybrid`** | **`0`** | `18.0%` | `0.55` / `9.50` / `11.15` | `0.55` / `9.50` / `11.15` | `1.58` / `9.82` | **`0`** (`0.0%`) |
| **Lahaina '23** (`44`) | `Arm_0_OSM_Tag` | `0` | `65.9%` | `0.00` / `8.63` / `8.75` | `0.00` / `8.63` / `8.75` | `0.00` / `15.53` | **`0`** (`0.0%`) |
| | `Arm_A_Pure_Trunk` | `0` | `68.2%` | `0.00` / `203.24` / `417.38` | `0.00` / `205.80` / `417.38` | `0.00` / `191.47` | **`0`** (`0.0%`) |
| | **`Arm_B_Macro_Shortcuts`** | **`0`** | **`79.5%`** | **`0.00` / `5.22` / `5.22`** | **`0.00` / `5.22` / `5.22`** | **`0.00` / `12.12`** | **`0`** (`0.0%`) |
| | **`Arm_C_Conditional_Hybrid`** | **`0`** | **`79.5%`** | **`0.00` / `5.22` / `5.22`** | **`0.00` / `5.22` / `5.22`** | **`0.00` / `12.12`** | **`0`** (`0.0%`) |
| **Uiseong '25** (`49`) | `Arm_0_OSM_Tag` | **`27`** | `0.0%` | `26.38` / `33.21` / `43.98` | `26.38` / `33.21` / `43.98` | `135.48` / `172.32` | **`0`** (`0.0%`) |
| | `Arm_A_Pure_Trunk` | `2` | `20.4%` | `18.27` / `34.04` / `53.25` | `18.27` / `34.04` / `53.25` | `94.73` / `190.19` | **`0`** (`0.0%`) |
| | **`Arm_B_Macro_Shortcuts`** | **`0`** | **`24.5%`** | **`14.42` / `25.87` / `25.93`** | **`14.42` / `25.87` / `25.93`** | **`73.38` / `140.29`** | **`0`** (`0.0%`) |
| | **`Arm_C_Conditional_Hybrid`** | **`0`** | `20.4%` | `18.27` / `33.93` / `53.25` | `18.27` / `33.93` / `53.25` | `95.32` / `189.60` | **`0`** (`0.0%`) |
| **Uljin '22** (`63`) | `Arm_0_OSM_Tag` | `0` | `100.0%` | `0.00` / `0.00` / `0.00` | `0.00` / `0.00` / `0.00` | `0.00` / `0.00` | **`0`** (`0.0%`) |
| | `Arm_A_Pure_Trunk` | `0` | `76.2%` | `0.00` / `481.70` / `482.13` | `0.00` / `484.10` / `484.53` | `0.00` / `489.00` | **`0`** (`0.0%`) |
| | `Arm_B_Macro_Shortcuts` | `0` | `79.4%` | `0.00` / `481.70` / `482.13` | `0.00` / `484.10` / `484.53` | `0.00` / `489.00` | **`0`** (`0.0%`) |
| | `Arm_C_Conditional_Hybrid` | `0` | `77.8%` | `0.00` / `481.70` / `482.13` | `0.00` / `484.10` / `484.53` | `0.00` / `489.00` | **`0`** (`0.0%`) |
| **Gangneung '23** (`57`) | `Arm_0_OSM_Tag` | **`57`** | `0.0%` | N/A *(all severed)* | N/A *(all severed)* | N/A *(all severed)* | **`0`** (`0.0%`) |
| | `Arm_A_Pure_Trunk` | `0` | `98.2%` | `0.00` / `0.00` / `198.98` | `0.00` / `0.00` / `198.98` | `0.00` / `0.00` | **`0`** (`0.0%`) |
| | **`Arm_B_Macro_Shortcuts`** | **`0`** | **`100.0%`** | **`0.00` / `0.00` / `0.00`** | **`0.00` / `0.00` / `0.00`** | **`0.00` / `0.00`** | **`0`** (`0.0%`) |
| | **`Arm_C_Conditional_Hybrid`** | **`0`** | **`100.0%`** | **`0.00` / `0.00` / `0.00`** | **`0.00` / `0.00` / `0.00`** | **`0.00` / `0.00`** | **`0`** (`0.0%`) |

**Key Axis 2 Findings:**
- **Strict Mathematical Conservatism Holds Everywhere:** Across all `1,712` feasible origins on the 7 unified fires (`x3` profiles) plus `333` feasible origins on the 3 California PeMS fires (and all `73,000+` detail vertices), `n_unsafe_overestimates = 0` (`0.0%`). Every dual-map route expands to a turn-legal, fire-safe route on `G_detail`.
- **Both `Arm_B` and `Arm_C` eliminate all `18` static fire-blocking false disconnections left by `Arm_A`** (`1` Camp, `15` Eaton, `2` Uiseong), cut Lahaina's p95 deviation from `205.8 min` down to `5.2 min`, and reduce Gangneung's max deviation from `199.0 min` down to `0.0 min` (`100.0%` exact match).
- **Mechanistic Explanation of the Uljin `481.7 min` Tail:** On Uljin-Samcheok (`24 h` horizon), `76.2%–79.4%` of origins match `Ref_Full` to `0.0 s` (`median = 0.0 min`), but `10` origins show a `481.7–482.1 min` (`~8 h`) early conservative leave-by (`863–878 min` vs. `Ref_Full 1345–1360 min`). Root-cause inspection confirms this is not a contraction bug: once Uljin's coastal primary trunk burns around `t = 14.6 h`, those 10 villages can still reach a northern shelter until `t = 22.6 h` via a parallel multi-hop `secondary` rural highway omitted from the free-flow shortest-path trunk (`Arm_A`/`B`/`C`) and spanning multiple pockets (`>1` pocket, so unbridged by a single-pocket shortcut), whereas `Arm_0` retained all `secondary` roads (`22.5%` of edges). This directly motivates adding **post-burn time-sliced backup trunk extraction** in future work.

---

## 4. Axis 3: Mid-Corridor Fire-Cut Resilience & Residential Rat-Running Audit

### 4.1 Axis 3A: Controlled 175-Cut Mid-Corridor Arterial Fire-Cut Sweep

Across all 7 fires (`25` high-demand multi-portal-bridged trunk carriageways per fire = `175` cuts, evaluated at both `t_cut = 0 s` and mid-evacuation `t_cut = 1800 s`, `55,514` reachable origin-cut pairs per cut time, `0` unsafe overestimates):

### Table 3: Mid-Corridor Fire-Cut False Origin Disconnections (`175` Controlled Cuts Across 7 Fires)

| Scope (`Ref` Reachable Pairs) | Cut Time | `Arm_0_OSM_Tag` False Disc. (Veh) | `Arm_A_Pure_Trunk` False Disc. (Veh) | `Arm_B_Macro_Shortcuts` False Disc. (Recovery vs. `Arm_A`) | `Arm_C_Conditional_Hybrid` False Disc. (Veh / Recovery vs. `Arm_A`) |
| :--- | :---: | :---: | :---: | :---: | :---: |
| **Urban Grid** (`32,325`) *(Eaton, Lahaina, Gangneung)* | `t = 0 s` | `1,855` (`188,988`) | `25` (`642`) | **`0` (`100.0%`)** | **`0` (`0` / `100.0%`)** |
| **WUI Canyon** (`19,525`) *(Camp, Palisades)* | `t = 0 s` | `50` (`6,908`) | `250` (`16,034`) | **`0` (`100.0%`)** | **`0` (`0` / `100.0%`)** |
| **Rural Mountain Valley** (`3,664`) *(Uiseong, Uljin)* | `t = 0 s` | `1,057` (`183,731`) | `271` (`41,584`) | **`0` (`100.0%`)** | **`59` (`4,054` / `78.23%` orig, `90.25%` veh)** |
| **All 7 Fires Pooled** (`55,514`) | **`t = 0 s`** | **`2,962` (`5.34%`, `379,627` veh)** | **`546` (`0.98%`, `58,260` veh)** | **`0` (`0.00%`, `100.0%`)** | **`59` (`0.11%`, `4,054` veh / `89.19%` orig, `93.04%` veh)** |
| **All 7 Fires Pooled** (`55,514`) | **`t = 1800 s`** | **`3,470` (`6.25%`, `436,467` veh)** | **`640` (`1.15%`, `71,175` veh)** | **`0` (`0.00%`, `100.0%`)** | **`59` (`0.11%`, `4,054` veh / `90.78%` orig, `94.30%` veh)** |

- **Per-fire breakdown of `Arm_A -> Arm_C` recovery at `t = 0 s`:** Palisades `250 -> 0` (`100%`), Eaton `25 -> 0` (`100%`), Uiseong `271 -> 59` (`78.2%` orig / `90.3%` veh); Camp, Lahaina, Uljin, and Gangneung had `0` `Arm_A` false disconnections across their 25 selected cuts (while `Arm_0` severed `1,775/1,775` on Gangneung, `1,045` on Uiseong, `80` on Eaton, `50` on Camp, and `12` on Uljin).
- **Honest Mechanistic Cause of `Arm_C`'s `59` Uiseong Residual:** Those `59` origin-cut cases occur on **2-hop chained residential bypasses** crossing two pockets separated by an isolated rural trunk island. `Arm_C`'s local 1-hop severance trigger `(not trunk_reach[u]) and trunk_reach[v]` checks only whether destination portal `v` can reach a shelter on trunk-only edges; when `v` is itself on an isolated trunk island requiring a *second* pocket shortcut to reach the main escape spine, the first hop stays locked. Replacing 1-hop severance with iterative connected-component reachability unlocking will eliminate this residual cleanly in future work.

![Experiment 17 Axes 2 & 3A: Leave-By Fidelity and Mid-Corridor Fire-Cut Resilience](figures/fig2_leave_by_fidelity_and_cut_resilience.png)

### 4.2 Axis 3B: Residential Side-Street Rat-Running & Hazard Exposure Audit

Under identical-physics `Ref_Full` CTM replay (no self-scoring!), every Macro-Shortcut and non-trunk residential route is expanded onto its actual physical residential street cells in `G_detail`. Table 4 contrasts pooled residential through-traffic (`shortcut_assigned_veh_h`) and residential fire-hazard cell exposure (`p_civ < 0.70`, `residential_shortcut_cell_hazard_veh_h`):

### Table 4: Pooled 7-Fire Residential Side-Street Rat-Running & Hazard Exposure on `Ref_Full`

| Hazard Tier | Comparator | Pooled `S2` Shortcut Rat-Running (`veh-h`) | Pooled `S3` Shortcut Rat-Running (`veh-h`) | Pooled `S2` Res. Hazard Exposure (`veh-h`) | Pooled `S3` Res. Hazard Exposure (`veh-h`) | `S2` Rat-Run Reduction vs. `Arm_B` |
| :--- | :--- | :---: | :---: | :---: | :---: | :---: |
| **`historical_oracle`** | `Ref_Full` | `4,556.3` | `5,015.9` | `3,259.4` | `1,823.4` | — |
| | `Arm_0_OSM_Tag` | `0.0` | `0.0` | `8,467.2` *(stranded)* | `4,325.1` *(stranded)* | — |
| | **`Arm_A_Pure_Trunk`** | **`0.0`** | **`0.0`** | **`1,011.6`** | **`347.8`** | **`-100.0%`** |
| | `Arm_B_Macro_Shortcuts` | `5,609.2` | `7,944.9` | `2,047.7` | `978.8` | `0.0%` |
| | **`Arm_C_Conditional_Hybrid`** | **`178.7`** | **`378.6`** | **`1,198.2`** | **`508.6`** | **`-96.8%`** (`-95.2%` `S3`) |
| **`pass4_geo_m03`** | `Ref_Full` | `4,421.0` | `6,706.1` | `32,587.1` | `27,918.9` | — |
| | `Arm_0_OSM_Tag` | `0.0` | `0.0` | `34,133.9` | `44,814.8` | — |
| | **`Arm_A_Pure_Trunk`** | **`0.0`** | **`0.0`** | **`15,413.6`** | **`16,271.3`** | **`-100.0%`** |
| | `Arm_B_Macro_Shortcuts` | `4,572.5` | `4,603.2` | `27,914.5` | `21,107.0` | `0.0%` |
| | **`Arm_C_Conditional_Hybrid`** | **`955.6`** *(774.5 Camp)* | **`164.9`** | **`15,242.0`** | **`17,829.4`** | **`-79.1%`** (**`-96.4%` `S3`**) |

- **Crucial finding:** `Arm_B_Macro_Shortcuts` actually induces **more** Oracle residential cut-through traffic (`5,609.2` `S2` / `7,944.9` `S3` `veh-h`) than uncontracted `Ref_Full` (`4,556.3` / `5,015.9`) because condensing multi-block residential streets into clean super-arcs on `G_traffic` makes them highly attractive diversion paths under congested shortest-path dispersion.
- **By contrast, `Arm_C_Conditional_Hybrid` slashes residential rat-running by `95.2%–96.8%` under Oracle (`178.7` / `378.6 veh-h`) and `96.4%` under `M03 S3` (`164.9 veh-h`)**, cutting residential fire-hazard exposure by `42%–63%` relative to `Ref_Full` and matching `Arm_A`'s quiet neighborhood safety profile.
- **Honest satellite sensitivity:** Under `pass4_geo_m03 S2` on `camp_fire_2018`, `Arm_C`'s rat-running spikes to `774.5 veh-h` (`81%` of its 7-fire total) because coarse `2 km` GOES-16 fire detections paint premature `p_civ < 0.50` halos over Paradise's spine, unlocking shortcuts early; under lag-buffered `S3`, `Arm_C` drops back to `5.0 veh-h` on Camp Fire.

---

## 5. Axis 4: Identical-Physics `Ref_Full` CTM Replay, `S4` Door-to-Door Rescue & 64-Station PeMS Hindcast

### 5.1 Identical-Physics `Ref_Full` Replay Across All 7 Unified Fires (Zero Self-Scoring)

Every arm's dynamic cohort route choices are projected back onto the **exact same uncontracted `Ref_Full` CTM mesh** (`dt = 10 s`). Severed origins remain explicitly buffered at their origin (never masked by fallback routing), verified to `< 6.28e-14` relative mass conservation error.

### Table 5: Per-Fire `Ref_Full` CTM Replay (`S3` Arrival Rate, Simulated Entrapped Vehicles, `S2` Rat-Running) & `S4` Door-to-Door MILP Rescue (`F = 4`)

| Fire (Topology) | Tier | `Ref_Full` (`S3` Arr / Ent / `S4` MILP) | `Arm_0_OSM_Tag` (`S3` Arr / Ent / `S4` MILP) | `Arm_A_Pure_Trunk` (`S3` Arr / Ent / `S4` MILP) | `Arm_B_Macro_Shortcuts` (`S3` Arr / Ent / `S2` RR / `S4` MILP) | `Arm_C_Conditional_Hybrid` (`S3` Arr / Ent / `S2` RR / `S4` MILP) |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: |
| **Camp '18** *(Canyon)* | Oracle | `90.4%` / `2,342` / `632` | `53.1%` / `16,020` / `631` | `73.9%` / `8,173` / `636` | **`90.2%` / `2,394` / `634 h` / `630`** | `75.2%` / `8,085` / `33 h` / `631` (`652`d) |
| | `M03` | `73.7%` / `7,329` / `518` | `52.9%` / `15,553` / `512` | `65.0%` / `11,172` / `519` | **`70.7%` / `8,669` / `900 h` / `527`** | `65.5%` / `10,612` / `775 h` / **`530`** (`561`d) |
| **Palisades '25** *(Canyon)* | Oracle | `90.0%` / `1,616` / `869` | `90.0%` / `1,616` / `874` | `90.0%` / `1,616` / `878` | `90.0%` / `1,616` / `2,711 h` / `865` | **`90.0%` / `1,616` / `19 h` / `874`** (`872`d) |
| | `M03` | `89.6%` / `1,768` / `752` | `80.2%` / `4,990` / `763` | `80.4%` / `4,813` / `755` | `81.6%` / `4,414` / `1,533 h` / `749` | **`80.1%` / `4,914` / `17 h` / `752`** (`793`d) |
| **Eaton '25** *(Urban)* | Oracle | `73.6%` / `91` / `839` | `68.2%` / `63` / `833` | `72.4%` / `49` / `888` | `73.4%` / `49` / `1,699 h` / `887` | **`73.4%` / `49` / `128 h` / `890`** (`842`d) |
| | `M03` | `71.9%` / `91` / `430` | `69.1%` / `359` / `433` | `72.3%` / `129` / `410` | `72.6%` / `91` / `1,574 h` / `426` | **`72.5%` / `91` / `157 h` / `445`** (`618`d) |
| **Lahaina '23** *(Urban)* | Oracle | `74.2%` / `340` / `174` | `74.0%` / `349` / `182` | `75.1%` / `278` / `182` | `75.1%` / `279` / `49 h` / `182` | **`75.1%` / `278` / `0 h` / `182`** (`182`d) |
| | `M03` | `63.8%` / `998` / `116` | `59.6%` / `1,267` / `116` | `61.8%` / `1,126` / `116` | `62.9%` / `1,058` / `36 h` / `116` | **`62.9%` / `1,058` / `0.6 h` / `116`** (`116`d) |
| **Uiseong '25** *(Rural)* | Oracle | `82.8%` / `558` / `408` | `44.4%` / `553` / `425` | `80.8%` / `392` / `412` | `82.5%` / `392` / `495 h` / `421` | **`81.2%` / `392` / `0 h` / `411`** (`423`d) |
| | `M03` | `79.1%` / `538` / `254` | `51.0%` / `3,574` / `245` | `62.8%` / `836` / `249` | **`69.1%` / `771` / `496 h` / `270`** | `64.9%` / `828` / `1.9 h` / `256` (`308`d) |
| **Uljin '22** *(Rural)* | Oracle | `98.5%` / `40` / `793` | `98.7%` / `0` / `781` | `98.7%` / `0` / `793` | `98.7%` / `0` / `11 h` / `793` | **`98.7%` / `0` / `0 h` / `801`** (`817`d) |
| | `M03` | `98.7%` / `0` / `578` | `98.7%` / `0` / `684` | `98.7%` / `0` / `684` | `98.7%` / `0` / `11 h` / `578` | **`98.7%` / `0` / `0 h` / `679`** (`562`d) |
| **Gangneung '23** *(Urban)* | Oracle | `82.0%` / `0` / `330` | **`0.0%` / `477`** / `330` | `82.0%` / `0` / `330` | `82.0%` / `0` / `10 h` / `330` | **`82.0%` / `0` / `0 h` / `330`** (`330`d) |
| | `M03` | `82.0%` / `0` / `174` | **`0.0%` / `477`** / `160` | **`78.4%` / `0`** / `159` | `76.4%` / `0` / `22 h` / `174` | `76.4%` / `0` / `4.5 h` / `168` (`197`d) |
| **7-Fire Mean / Sum** | **Oracle** | `84.5%` / `4,988` / `4,045` | `61.2%` / `19,078` / `4,056` | `81.8%` / `10,508` / **`4,119`** | **`84.6%` / `4,730`** / `5,609 h` / `4,108` | `82.2%` / `10,420` / **`179 h`** / **`4,119`** (`4,118`d) |
| **7-Fire Mean / Sum** | **`M03`** | `79.8%` / `10,724` / `2,822` | `58.8%` / `26,221` / `2,913` | `74.2%` / `18,077` / `2,892` | **`76.0%` / `15,004`** / `4,573 h` / `2,840` | `74.4%` / `17,504` / **`956 h`** / **`2,946`** (`3,155`d) |

*Note:* `(X d)` in the `Arm_C` column denotes `S4_milp_dual_projected_td` (door-to-door van routing on `G_detail` driven purely by `G_traffic` congested trunk times + free-flow local pockets, independently re-verified edge-by-edge on full `Ref_Full` with `100.0%` certificate pass and `0` van entrapments across all `42/42` dual-projected MILP runs!). Notice that **dual-map `Arm_C` achieves the highest pooled `S4` MILP door-to-door rescue count of all comparators (`4,119` Oracle / `2,946` `M03` ref-TD; `4,118` Oracle / `3,155` `M03` dual-projected)**, exceeding `Ref_Full` (`4,045` / `2,822`) because preventing civilian arterial spillback onto narrow residential streets keeps local pickup corridors clear for vans.

### Table 6: Topology-Grouped `Ref_Full` Replay Summary (`S1` / `S2` / `S3` Arrival %, `S3` Entrapped, `S2` Rat-Running, `S4` MILP)

| Topology (Fires) | Comparator | Oracle `S1`/`S2`/`S3` Arr (%) | Oracle `S3` Entrapped | Oracle `S2` Rat-Run (`veh-h`) | `M03` `S3` Arr (%) | `M03` `S2` Rat-Run (`veh-h`) | `S4` MILP (`Or` / `M03`) |
| :--- | :--- | :---: | :---: | :---: | :---: | :---: | :---: |
| **Urban Grid** *(3)* | `Ref_Full` | `57.8 / 74.4 / 76.6` | `431.6` | `1,640.7` | `72.6` | `1,474.2` | `1,343 / 720` |
| *(Eaton, Lahaina, Gangneung)* | `Arm_0_OSM_Tag` | `36.5 / 43.8 / 47.4` | `889.4` | `0.0` | `42.9` | `0.0` | `1,345 / 709` |
| | `Arm_A_Pure_Trunk` | `54.9 / 73.2 / 76.5` | `327.6` | `0.0` | `70.9` | `0.0` | `1,400 / 685` |
| | `Arm_B_Macro_Shortcuts` | `58.1 / 74.8 / 76.8` | `327.9` | `1,757.7` | `70.6` | `1,632.2` | `1,399 / 716` |
| | **`Arm_C_Conditional_Hybrid`** | **`55.0 / 73.3 / 76.9`** | **`327.6`** | **`127.5`** | **`70.6`** | **`162.1`** | **`1,402 / 729`** |
| **WUI Canyon** *(2)* | `Ref_Full` | `75.8 / 87.8 / 90.2` | `3,958.2` | `2,532.1` | `81.6` | `2,591.0` | `1,501 / 1,270` |
| *(Camp, Palisades)* | `Arm_0_OSM_Tag` | `62.1 / 74.6 / 71.6` | `17,635.8` | `0.0` | `66.5` | `0.0` | `1,505 / 1,275` |
| | `Arm_A_Pure_Trunk` | `67.3 / 81.0 / 81.9` | `9,788.5` | `0.0` | `72.7` | `0.0` | `1,514 / 1,274` |
| | **`Arm_B_Macro_Shortcuts`** | **`66.3 / 86.7 / 90.1`** | **`4,009.8`** | `3,345.2` | **`76.2`** | `2,432.8` | `1,495 / 1,276` |
| | `Arm_C_Conditional_Hybrid` | `67.0 / 81.8 / 82.6` | `9,700.5` | **`51.2`** | `72.8` | **`791.6`** | **`1,505 / 1,282`** |
| **Rural Mountain Valley** *(2)* | `Ref_Full` | `89.8 / 90.6 / 90.7` | `597.8` | `383.4` | `88.9` | `355.8` | `1,201 / 832` |
| *(Uiseong, Uljin)* | `Arm_0_OSM_Tag` | `81.1 / 81.1 / 71.5` | `552.7` | `0.0` | `74.8` | `0.0` | `1,206 / 929` |
| | `Arm_A_Pure_Trunk` | `83.2 / 89.1 / 89.7` | `392.0` | `0.0` | `80.7` | `0.0` | `1,205 / 933` |
| | `Arm_B_Macro_Shortcuts` | `75.2 / 90.4 / 90.6` | `392.0` | `506.2` | **`83.9`** | `507.6` | `1,214 / 848` |
| | **`Arm_C_Conditional_Hybrid`** | **`83.1 / 89.1 / 89.9`** | **`392.0`** | **`0.0`** | `81.8` | **`1.9`** | **`1,212 / 935`** |

![Experiment 17 Axes 3B & 4: Ref_Full Replay, Rat-Running Pareto Trade-Off and S4 Rescue](figures/fig3_ref_full_replay_and_rat_running_pareto.png)

### 5.2 Empirical 64-Station California PeMS Hindcast (`A3_full_physical_hindcast`, Unfiltered)

All 5 comparators were replayed on the 3 external California PeMS fires (`kincade_2019` `23` stns, `glass_2020` `23` stns, `silverado_2020` `18` stns; `64/64` matched 5-minute detectors unfiltered) under locked Exp 15 `A3` (LOFO wildfire FD + pre-fire routine background flow + historical zone waves convolved with Carr 2018 departure kernel). Because `G_traffic` preserves all monitored detector corridors and multi-origin background OD routes across each 20 km highway study area, retained edge ratios are `30.7%–46.8%` (`Arm_A`) and `39.8%–51.7%` (`Arm_B`/`Arm_C`). Gate `G1_pems_PASS = True` (`0` unsafe leave-by overestimates across all 333 feasible origins; max mass error `4.70e-14`; `0` FIFO/monotonicity/van violations).

### Table 7: Pooled 64-Station California PeMS Empirical Hindcast (`A3`, `S2`) & 3-Fire Replay Summary

| Comparator | Pooled `S2` Dir. Flow-Share MAE (`64` stns) | All-64 Speed RMSE Med / Mean (`km/h`) | 3-Lane US-101 (`46` stns) Speed RMSE Med / Mean (`km/h`) | US-101 Norm. Flow Spearman Med | US-101 Fixed-FF Onset Err Med (`min`) | 3-Fire `S3` Arr (`Kin` / `Gla` / `Sil`, %) | 3-Fire `S2` Rat-Run (`veh-h`) |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **`Ref_Full`** *(Uncontracted)* | `0.1059` | `14.86` / `25.45` | `10.02` / `17.48` | `+0.3702` | `-5.0` | `79.6 / 84.0 / 80.3` | `4,091.7` |
| `Arm_0_OSM_Tag` | `0.1488` *(worst)* | `16.08` / `26.86` | `10.47` / `19.57` | `+0.3124` | `+142.5` | `69.9 / 77.5 / 73.8` | `0.0` |
| `Arm_A_Pure_Trunk` | `0.1311` | **`13.32` / `25.41`** | `10.11` / `17.79` | **`+0.3743`** | **`-5.0`** | `68.1 / 83.7 / 68.4` | **`0.0`** |
| **`Arm_B_Macro_Shortcuts`** | **`0.1073`** *(matches Ref)* | `15.20` / `25.46` | **`10.02` / `17.62`** | `+0.3469` | `+15.0` | **`78.2 / 84.2 / 78.2`** | `3,136.3` |
| **`Arm_C_Conditional_Hybrid`** | `0.1299` | `14.86` / `25.47` | **`10.02`** / `17.77` | **`+0.3740`** | **`-5.0`** | `68.1 / 83.8 / 69.8` | **`99.9`** (`-96.8%`) |

- **Empirical interpretation:** `Arm_B_Macro_Shortcuts` replicates uncontracted `Ref_Full` most closely on directional corridor splits (`0.1073` vs. `0.1059`, including `0.0202` vs. `0.0218` on Glass Fire) and 3-fire `S3` arrival rates (`78.2% / 84.2% / 78.2%` vs. `79.6% / 84.0% / 80.3%`) because real drivers under unconstrained evacuation *do* divert across local parallel streets around freeway queues (`3,136.3 veh-h` vs. `4,091.7` `Ref_Full`). Conversely, `Arm_C_Conditional_Hybrid` preserves exact US-101 median speed RMSE (`10.02 km/h`), achieves the highest US-101 flow rank correlation (`+0.3740`) and exact `-5.0 min` fixed-FF congestion onset error, and cuts residential rat-running by **`96.8%`** (`99.9 veh-h` total: `0.0` Kincade, `11.3` Glass, `88.6` Silverado). The known Exp 15 Gap 4 structural limitation on Silverado (`18` 5-to-6-lane I-5 stations modeled as 3-lane motorway proxy, RMSE `45.1–46.9 km/h`) persists uniformly across all arms.

![Experiment 17 Axis 4: 64-Station California PeMS Empirical Hindcast and Rat-Running Audit](figures/fig4_pems_64station_hindcast_and_verdict.png)

---

## 6. Objective Winner Verdict Matrix (Overall & By Road-Network Topology)

| Evaluation Domain / Road-Network Topology | Recommended Winner | Runner-Up | Quantitative Justification (Model Outputs on Simulated Scenarios) |
| :--- | :---: | :---: | :--- |
| **Overall Operational Default (Prescriptive Live Guidance)** | **`Arm_C_Conditional_Hybrid`** | `Arm_B_Macro_Shortcuts` | Passes all Gates (`G1`, `G2` med `20.85 ms` / max `86.13 ms`, `G3`); `0.0%` unsafe leave-by; recovers **`89.2%–90.8%`** of mid-corridor fire-cut origin disconnections (**`93.0%–94.3%`** of vehicles); slashes residential rat-running **`-95.2%` to `-96.8%`** (Oracle) and **`-96.4%`** (`M03 S3`) vs. `Arm_B`; achieves the **highest `S4` door-to-door MILP rescue** (`4,119` Oracle / `2,946` `M03` ref-TD; `3,155` dual-projected, `0` van entrapments). |
| **Urban Grids** *(Eaton, Lahaina, Gangneung)* | **`Arm_C_Conditional_Hybrid`** *(Clear Winner)* | `Arm_A_Pure_Trunk` | Highest Oracle `S3` arrival (`76.9%`, exceeding `Ref_Full 76.6%` and `Arm_B 76.8%`); `100.0%` mid-corridor cut recovery (`25 -> 0`); `-90.1%` to `-92.7%` less rat-running and `-67.9%` less `M03` residential hazard exposure than `Arm_B`; highest `S4` MILP rescue (`1,402` / `729`). |
| **Rural Mountain Valleys** *(Uiseong, Uljin)* | **`Arm_C_Conditional_Hybrid`** *(Operational)* / **`Arm_B`** *(Satellite `M03`)* | `Arm_A_Pure_Trunk` | `Arm_C` matches Oracle `S3` arrival within `0.7 pp` of `Arm_B` (`89.9%` vs. `90.6%`, vs. `Arm_0 71.5%`) with `0.0–5.4 veh-h` rat-running (`-99.2%` to `-100%`) and `78.2%–83.8%` cut recovery. Under coarse `2 km` `M03` halos or 2-hop chained valley cuts, `Arm_B` gains `+4.2 pp` on Uiseong (`69.1%` vs. `64.9%`) and `100%` cut recovery (`0` vs. `59`). |
| **WUI Canyons — Multi-Corridor Coastal** *(Palisades)* | **`Arm_C_Conditional_Hybrid`** | `Arm_A_Pure_Trunk` | Identical `90.0%` Oracle `S3` arrival (`-1.5 pp` `M03`), `100.0%` mid-corridor cut recovery (`250 -> 0`), and **`-99.3%`** rat-running reduction (`18.6` vs. `2,711.3 veh-h` Oracle; `17.1` vs. `1,532.7` `M03`). |
| **WUI Canyons — Single-Spine Congestion Bottlenecks** *(Camp Fire / Paradise Ridge)* | **`Arm_B_Macro_Shortcuts`** *(Throughput)* | `Arm_C_Conditional_Hybrid` *(w/ future congestion gate)* | When canyon arterials saturate *before* fire reaches them, `Arm_B` recovers **`+15.0 pp`** Oracle `S3` arrival (`90.2%` vs. `Arm_C 75.2%` / `Arm_A 73.9%`, matching `Ref_Full 90.4%`) and cuts simulated entrapped vehicles from `8,085` to `2,394`, at the cost of `633.9–1,994.9 veh-h` residential parallel-connector load. |
| **Descriptive Empirical Traffic Replication** *(64-Station CA PeMS `A3`)* | **`Arm_B_Macro_Shortcuts`** | `Arm_C_Conditional_Hybrid` | Matches `Ref_Full` directional flow-share MAE (`0.1073` vs. `0.1059`), US-101 speed RMSE (`17.62` vs. `17.48 km/h`), and 3-fire `S3` arrival rates (`78.2/84.2/78.2%` vs. `79.6/84.0/80.3%`) because real California drivers divert onto parallel residential/collector streets during freeway congestion. |
| **Pure Speed / Maximum Compression / Zero-Cut-Through Policy** | **`Arm_A_Pure_Trunk`** | `Arm_C_Conditional_Hybrid` | Smallest skeleton (`3.65%` median retained edges, `0.9%` on Uiseong), fastest 1-core latency (`15.35 ms` median, `55.71 ms` max), fastest joint TE max-flow (`18.22x` median, up to `39.27x`), guaranteed `0.0 veh-h` rat-running, at the cost of `546–640` false disconnections under mid-corridor cuts. |
| **Naive GIS Tag Filter (`Arm_0_OSM_Tag`)** | **Disqualified** | — | Catastrophic rural/coastal shelter severance (`0.0%` Gangneung, `44.4%` Uiseong, `53.1%` Camp), `2,962–3,470` cut false disconnections, worst PeMS error (`0.1488`). |

---

## 7. Honest Failure Modes, Limitations & Next Engineering Steps

1. **Fire-Only Gating Under Congestion-Before-Fire Canyon Collapse (`camp_fire_2018`):** `Arm_C`'s strict fire-only gate leaves Paradise's residential parallel connectors locked during the critical first hours while Skyway and Clark Rd jam, causing a `-15.0 pp` `S3` arrival deficit vs. `Arm_B` / `Ref_Full`. **Actionable upgrade (`Arm_C+`):** Unlock *pre-vetted, wide, fuel-cleared collector bypasses* (requiring **human review**) when *either* the bridged trunk is fire-blocked **or** confirmed trunk queue delay exceeds a critical congestion threshold (`> 2x` free-flow travel time while fire approach safety buffer `< 60 min`).
2. **2-Hop Chained Cut Residual in `Arm_C` (`59` origin-cut cases on Uiseong):** Local 1-hop severance unlocking misses 2-hop pocket chains separated by an isolated trunk island. **Actionable upgrade:** Replace the 1-hop portal reachability check with an iterative connected-component reachability loop on `G_traffic` (cost `< 0.5 ms`), recovering `100%` of multi-hop rural cuts.
3. **Coarse `2 km` Satellite Halos Triggering Premature `Arm_C` Unlocks (`camp_fire_2018 M03 S2`):** Wide `2 km` geostationary detection footprints cause `Arm_C`'s `p_civ < 0.50` trigger to unlock Paradise shortcuts early (`774.5 veh-h` `S2`, dropping to `5.0 veh-h` under lag-buffered `S3`). Requiring multi-tick or sub-km confirmation (or `S3` lag-buffered probability) prevents false unlocks.
4. **Long-Horizon Secondary Detour Tail (`uljin_samcheok_2022` `481.7 min` p95 leave-by gap):** Static free-flow shortest-path trunk extraction omits a parallel `secondary` rural detour used only after the coastal highway burns at `t = 14.6 h`. Adding a **post-burn time-sliced trunk discovery pass** (re-running escape-tree extraction at `t = 0.25H, 0.5H, 0.75H`) will capture late-horizon backup highways while retaining `< 5%` edge ratios.
5. **Silverado 5-to-6-Lane Freeway Proxy (Inherited Exp 15 Gap 4):** All 5 arms share the 3-lane OSM motorway cap on I-5 in `silverado_2020` (`45.1–46.9 km/h` RMSE on 18 I-5 stations vs. `10.02 km/h` median RMSE on 46 3-lane US-101 stations).
6. **Workspace Provenance:** `/Users/jp/Desktop/wildfire` was not reachable on this machine; all results reflect strictly cached read-only datasets in the repository.

---

## 8. Artifact Index

- Pre-registered protocol (committed prior to benchmarks): [PROTOCOL_EXP17_DUAL_MAP.md](PROTOCOL_EXP17_DUAL_MAP.md)
- Dual-map coupling engine (AST-pure Layer 3): [`src/exp17_dual_map_coupling.py`](../src/exp17_dual_map_coupling.py)
- Unit & randomized fuzz test suite (`7/7` passing): [`tests/test_exp17_dual_map_coupling.py`](../tests/test_exp17_dual_map_coupling.py)
- 7-fire benchmark artifact: [`results_exp17/dual_map_7fire_summary.json`](dual_map_7fire_summary.json)
- 175-cut mid-corridor resilience artifact: [`results_exp17/midtown_cut_resilience_audit.json`](midtown_cut_resilience_audit.json)
- 64-station California PeMS hindcast artifact: [`results_exp17/pems_3fire_dual_map_hindcast.json`](pems_3fire_dual_map_hindcast.json)
- Publication-grade 300-DPI figures:
  - [`results_exp17/figures/fig1_compression_speed_and_flow.png`](figures/fig1_compression_speed_and_flow.png)
  - [`results_exp17/figures/fig2_leave_by_fidelity_and_cut_resilience.png`](figures/fig2_leave_by_fidelity_and_cut_resilience.png)
  - [`results_exp17/figures/fig3_ref_full_replay_and_rat_running_pareto.png`](figures/fig3_ref_full_replay_and_rat_running_pareto.png)
  - [`results_exp17/figures/fig4_pems_64station_hindcast_and_verdict.png`](figures/fig4_pems_64station_hindcast_and_verdict.png)
