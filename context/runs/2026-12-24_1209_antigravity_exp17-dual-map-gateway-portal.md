# Run Record: Experiment 17 Dual-Map Multi-Resolution Evacuation Architecture (`G_detail` Coupled to `G_traffic` via Gateway Portals)

- **Date/Time (KST):** 2026-12-24 12:09
- **Agent & Model:** `antigravity` (`Gemini`)
- **Commit(s):** `68abb67` (pre-registered frozen protocol `results_exp17/PROTOCOL_EXP17_DUAL_MAP.md`, branched off `exp6-pass4-and-certbind` at `11e4212`), plus implementation, benchmarks, plots, report, tests, and synced handoff commit on `exp17-dual-map-gateway-portal-ablation` (`src/pass4*.py`, `src/ctm_traffic.py`, `src/hazard_interface.py`, `src/dynamic_router.py`, `src/corridor_lift_router.py`, `research/evacuation_evidence/*`, `data_cache/`, `results/`, `results_exp6/`..`results_exp16/`, and `main`/`Main` strictly untouched).
- **Status:** `completed`

## 1. Goal
Evaluate whether wildfire evacuation spatial representation can be cleanly decoupled into two bidirectionally coupled maps — keeping `100%` of directed OSM streets and door-to-door rescue nodes in `G_detail` while solving congestion, dispersed routing, and joint multi-shelter time-expanded flows on a compact Gateway-Portal-linked `G_traffic` skeleton — and determine across urban grids, WUI canyons, and rural mountain valleys which of four `G_traffic` constructions (`Arm_0_OSM_Tag`, `Arm_A_Pure_Trunk`, `Arm_B_Macro_Shortcuts`, `Arm_C_Conditional_Hybrid`) is superior in general and by topology.

## 2. What Was Tried & Audited Results
- **Data provenance & isolation:** `/Users/jp/Desktop/wildfire` was not reachable on this host; all benchmarks ran strictly on read-only cached repository datasets across all 7 unified Exp 13 fires (`camp_fire_2018`, `palisades_2025`, `eaton_2025`, `lahaina_2023`, `uiseong_yeongdeok_2025`, `uljin_samcheok_2022`, `gangneung_2023` under both `historical_oracle` and `pass4_geo_m03`) and all 3 external Exp 14/15 California PeMS detector fires (`kincade_2019`, `glass_2020`, `silverado_2020`, `64/64` matched 5-min stations under locked `A3`). All simulation metrics are strictly **model outputs on reconstructed fire timing in simulated scenarios**.
- **Hard Gates (`G1`, `G2`, `G3` all PASS):**
  - `G1`: `0` FIFO violations (`CIV`/`VAN`), max CTM mass conservation error `6.28e-14` (7-fire) / `4.70e-14` evacuee & `2.31e-14` bg (PeMS), `0` `CIV <= VAN <= ENG` monotonicity violations, `0` van entrapments across all `112` exact HiGHS TD-MILP solves (`70` ref-TD + `42` dual-projected TD, `100%` edge-by-edge `verify_td_trips_valid`, `0` `S4 < S3` dips), and **`0` unsafe late-departure overestimates (`0.0%`)** across all 10 fires (free-flow + congested FIFO), 175 mid-corridor cuts, and 100 randomized fuzz graphs.
  - `G2`: Contention-free 1-core (`OMP_NUM_THREADS=1`, 5 repeats) coupled `G_traffic <-> G_detail` update latency `< 100 ms` across all `28/28` arm-fire pairs: pooled median **`17.56 ms`**, max **`86.13 ms`** (`Arm_C` on Eaton `35,395 E` / `1,177` origins vs. `Ref_Full 984.76 ms`, `11.4x–17.7x` speedup). `Arm_A` median `15.35 ms` (max `55.71 ms`); `Arm_B` median `19.85 ms` (max `81.38 ms`); `Arm_C` median `20.85 ms` (max `86.13 ms`).
  - `G3`: **`81/81` pytest tests passed** (`7/7` in `tests/test_exp17_dual_map_coupling.py` + `74/74` Exp 10–15 and core CTM/corridor/MILP tests in `119.64 s`); AST Layer 3 purity verified; `git diff 11e4212` across all frozen paths = `0` lines.
- **Axis 1 (Compression & Joint TE Max-Flow):** `Arm_A` retains median `3.65%` of edges (`0.9%` Uiseong `43,826 -> 395 E`, `1.7%` Camp `32,722 -> 562 E`) and `6.87%` of CTM cells; `Arm_B`/`Arm_C` retain median `10.82%` of edges and `13.54%` of cells. Joint all-shelters time-expanded Dinic max-flow (`dt = 60 s`, `H_flow = 7,200 s`) speeds up by median `18.22x` (`Arm_A`, up to `39.27x` Camp / `38.00x` Palisades / `33.33x` Uiseong), `13.55x` (`Arm_B`), and `9.08x` (`Arm_C`).
- **Axis 2 (Leave-By Fidelity):** Zero unsafe overestimates everywhere; `Arm_B` and `Arm_C` eliminate all `18` static fire-blocking false disconnections left by `Arm_A` (`1` Camp, `15` Eaton, `2` Uiseong), cut Lahaina p95 deviation `205.8 -> 5.2 min`, and cut Gangneung max deviation `199.0 -> 0.0 min` (`100%` exact).
- **Axis 3 (175 Controlled Mid-Corridor Cuts & Rat-Running Audit):**
  - Across `55,514` reachable origin-cut checks (`t_cut = 0 s`), false disconnections are: `Arm_0 = 2,962` (`379,627` veh), `Arm_A = 546` (`58,260` veh), **`Arm_B = 0` (`100.0%` recovery)**, and **`Arm_C = 59` (`4,054` veh; `89.19%` origin / `93.04%` vehicle recovery — `100.0%` on Urban Grids `25 -> 0` and WUI Canyons `250 -> 0`, `78.23%` on Rural Valleys `271 -> 59`)**. At `t_cut = 1800 s`, `Arm_A = 640`, `Arm_B = 0`, `Arm_C = 59` (`90.78%` orig / `94.30%` veh).
  - Under identical-physics `Ref_Full` CTM replay (zero self-scoring), `Arm_C` slashes 7-fire residential rat-running by **`-96.8%` `S2` / `-95.2%` `S3`** under Oracle (`5,609.2 -> 178.7` / `7,944.9 -> 378.6 veh-h`) and **`-96.4%` `S3`** under `M03` (`4,603.2 -> 164.9 veh-h`), and `-96.8%` on 3-fire PeMS `A3` (`3,136.3 -> 99.9 veh-h`).
- **Axis 4 (`Ref_Full` Replay, `S4` MILP Rescue & 64-Station PeMS Hindcast + Winner Matrix):**
  - `Arm_0_OSM_Tag` is disqualified (severs `71/71` Gangneung origins `0.0%` arr, drops Uiseong to `44.4%` and Camp to `53.1%`, worst PeMS `dirMAE = 0.1488`).
  - **Urban Grids (`eaton`, `lahaina`, `gangneung`):** **`Arm_C` wins** (`76.9%` Oracle `S3` arrival vs `Ref 76.6%` / `Arm_B 76.8%`, `100%` cut recovery, `-90%` to `-93%` rat-running, highest `S4` MILP `1,402` / `729`).
  - **Rural Mountain Valleys (`uiseong`, `uljin`):** **`Arm_C` wins operationally** (`89.9%` vs `Arm_B 90.6%` Oracle `S3` with `0.0–5.4 veh-h` rat-running); `Arm_B` has `+4.2 pp` on Uiseong `M03` (`69.1%` vs `64.9%`).
  - **WUI Canyons (`camp`, `palisades`):** Split by bottleneck regime — **`Arm_C` wins Palisades** (`90.0%` identical Oracle `S3`, `100%` cut recovery, `-99.3%` rat-running `18.6` vs `2,711.3 veh-h`), while **`Arm_B` wins single-spine congestion-saturated Camp Fire** (`90.2%` vs `Arm_C 75.2%` / `Arm_A 73.9%`, matching `Ref_Full 90.4%`, `2,394` vs `8,085` entrapped).
  - **Door-to-Door `S4` MILP Rescue (`F = 4`):** Dual-map `Arm_C` achieved the highest pooled pickups (`4,119` Oracle / `2,946` `M03` ref-TD; `4,118` / `3,155` dual-projected, all `100%` edge-certified with `0` van entrapments), exceeding `Ref_Full` (`4,045` / `2,822`).
  - **64-Station CA PeMS `A3` (`S2`):** `Arm_B` matches `Ref_Full` directional flow-share MAE (`0.1073` vs `0.1059`, US-101 mean RMSE `17.62` vs `17.48 km/h`), whereas `Arm_C` achieves top US-101 flow Spearman (`+0.3740` vs `+0.3702`), exact `-5.0 min` onset error, and `10.02 km/h` US-101 median RMSE while cutting rat-running `-96.8%`.

## 3. What Failed / Was Rejected (Preserve Dead Ends!)
- **Naive `min(B[e])` on contracted/shortcut super-edges:** Violates conservatism by allowing entry after a downstream edge is already blocked; replaced with exact chain-shifted `min_k(B[e_k] - sum_{r<k} D[e_r])`, intermediate `VBlock`, and boundary `forbidden`-turn preservation (`0` violations across 100 fuzz graphs + all 10 fires).
- **Initial `Arm_0_OSM_Tag` shelter inclusion & corridor residential feeder leak:** Including non-OSM4 shelters in `v_skel` let `Arm_0` bypass `G_traffic`, and unfiltered `corridors` edges leaked residential feeders into `Arm_A`; both fixed strictly in `build_dual_map_skeleton`.
- **Per-cohort `rec2_dist` Dijkstra & 7,863 dataclass instantiations per tick on Eaton (`342–828 ms`):** Fixed via per-tick fallback caching and array-first `_project_hazard_arrays_to_traffic`, dropping Eaton to `55.7–86.1 ms` (28/28 Gate G2 PASS).
- **Honest operational failure modes preserved for next iteration:**
  1. `Arm_C`'s fire-only gate leaves Paradise's parallel residential connectors locked while canyon arterials jam before burning (`-15.0 pp` on Camp Oracle vs `Arm_B`).
  2. `Arm_C`'s 1-hop severance trigger leaves `59` 2-hop chained cut residuals on Uiseong (fixable with iterative connected-component reachability unlocking).
  3. Coarse `2 km` GOES `M03` halos prematurely trigger `Arm_C` on Camp Fire `S2` (`774.5 veh-h`, dropping to `5.0 veh-h` under `S3`).
  4. On `24 h` Uljin-Samcheok, 10 origins have a `481.7 min` conservative leave-by gap (`median = 0.0 min`, `76–79%` exact) because a late-horizon parallel `secondary` detour used after `t = 14.6 h` was omitted from the free-flow shortest-path trunk.
  5. Inherited Exp 15 Gap 4 persists on Silverado I-5 (`45.1–46.9 km/h` RMSE on 3-lane proxy).

## 4. Files Created / Modified
- `src/exp17_dual_map_coupling.py` — AST-pure Layer 3 dual-map engine (4 arm builders, exact Dinic internal min-cut, conservative leave-by, joint TE flow, fast `DualMapDynamicRouter`, identical-physics `Ref_Full` replay, mid-corridor cut sweep, 1-core latency benchmark).
- `scripts/run_exp17_7fire_benchmark.py`, `scripts/run_exp17_midtown_cut_audit.py`, `scripts/run_exp17_pems_hindcast.py`, `scripts/run_exp17_plots.py`.
- `tests/test_exp17_dual_map_coupling.py` (`7/7` passing; `81/81` combined regression suite).
- `results_exp17/PROTOCOL_EXP17_DUAL_MAP.md` (committed pre-benchmark at `68abb67`), `results_exp17/EXP17_DUAL_MAP_REPORT.md`, `results_exp17/.gitignore`.
- `results_exp17/dual_map_7fire_summary.json`, `results_exp17/midtown_cut_resilience_audit.json`, `results_exp17/pems_3fire_dual_map_hindcast.json`.
- `results_exp17/figures/fig1_compression_speed_and_flow.png`, `fig2_leave_by_fidelity_and_cut_resilience.png`, `fig3_ref_full_replay_and_rat_running_pareto.png`, `fig4_pems_64station_hindcast_and_verdict.png`.

## 5. Open Questions & Recommended Next Step
1. Prototype `Arm_C+` (iterative connected-component cut unlocking + human-reviewed congestion-saturation unlocking of pre-vetted wide collectors + post-burn time-sliced backup trunk pass) to recover Camp Fire's `+15 pp` canyon throughput, Uiseong's `59` 2-hop cuts, and Uljin's `10` late-horizon secondary-detour origins simultaneously while preserving `Arm_C`'s `-96%` rat-running reduction.
2. Merge or integrate Experiment 16 and Experiment 17 results into the GIScience 2027 / ISEF manuscript once John reviews the branch diffs.
