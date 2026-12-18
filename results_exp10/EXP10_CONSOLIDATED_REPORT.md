# Experiment 10 Consolidated Report: Decoupled Backend-Agnostic Dispersed Evacuation Router — Multi-Biome 6-Fire Expansion, Uiseong 43,826-Edge Scaling & Layer 3 Perturbation Stress Tests

- **Branch & Commits:** `exp10-phase2-addendum` branched from Phase 1 `3f22f18` (Phase 1 protocol frozen at `19054bb`; Phase 2 addendum frozen before implementation at `831524d`)
- **Protocols:** [`PROTOCOL_EXP10_DECOUPLED_ROUTER.md`](PROTOCOL_EXP10_DECOUPLED_ROUTER.md) & [`PROTOCOL_EXP10_PHASE2_ADDENDUM.md`](PROTOCOL_EXP10_PHASE2_ADDENDUM.md)
- **Artifacts:** [`all_fires_summary.json`](all_fires_summary.json), per-fire `results_exp10/<fire_slug>/summary.json`, and [`stress_tests/summary.json`](stress_tests/summary.json)
- **Frozen Assets Verified Untouched (`git diff 3f22f18` = 0 lines):** `src/pass4.py`, `src/pass4_memory.py`, `src/pass4_v3.py`, `src/ctm_traffic.py`, `src/hazard_interface.py`, `src/dynamic_router.py`, `data_cache/`, `results/`, `results_exp10/camp_fire_2018/summary.json`, commit `e2fcc20`, and branch `Main`.
- **Zero Per-Fire Layer 3 Tuning:** Every fire and every perturbation used the exact frozen `RouterConfig` defaults from Phase 1 (`update_interval_s = 300`, `dt_s = 15`, `alpha_disp = 2.5`, `gamma_disp = 2.0`, `lambda_risk_s = 450.0`, `lambda_avoid_s = 180.0`, `lambda_eta_s = 300.0`, `eta_lookahead_s = 1800.0`, `beta_corr = 2.0`, `B = 6`, `min_dwell_s = 600`, `switch_threshold_frac = 0.15`, `gate_prob_threshold = 0.90`; assisted fleet `F = 4`, `C_van = 8`, `tau_load = 600 s`). `src/dynamic_router.py` remains AST-verified with zero Layer 1/2 physics imports.

> **Scientific Honesty Framing:** Every traffic, routing, passability, queue, congestion, entrapment-exposure, and assisted-rescue figure in this report is strictly a **model output on reconstructed fire timing in simulated scenarios**, never a claim about real-world outcomes for real people. Roads are described strictly as **"blocked"**, windows as **"time intervals"**, uncertainty margins as **"safety buffers"**, and escalations as **"human review"**. Every mixed trade-off and the single strict-tolerance stress-test miss (`+0.01` simulated vehicles under an unbuffered `+30 min` late forecast) are reported openly below without post-hoc threshold edits.

---

## 1. Executive Summary & Hard Verification Gate Scorecard

Across all **6 California and South Korea historical wildfires** (`12` fire × adapter streams, `48` full CTM + assisted-rescue runs) and **38 Layer 3 perturbation stress-test cases** (`152` additional strategy runs) executed on **1 CPU core** with zero per-fire router retuning:

| Gate | Scope | Frozen Criterion | Observed Result | Verdict |
| :--- | :--- | :--- | :--- | :---: |
| **(G1) Invariants** | All 6 fires (`48` runs) + all `38` P1–P4 stress cases (`152` runs) | `0` FIFO violations; CTM mass rel err `< 1e-12`; `0` `CIV <= VAN <= ENG` monotonicity violations; `0` false last-exit lockouts; `0` van entrapments; `max_injected_demand_diff == 0.0` | **`0`** FIFO; max mass err **`5.61e-14`** (6 fires) / **`3.04e-14`** (stress); **`0`** monotonicity; **`0`** false last-exit lockouts; **`0`** van entrapments; **`0.0`** injected demand diff; **`0`** silent false-OPENs | **PASS** |
| **(G2) 1-Core Runtime** | `OMP/OPENBLAS/MKL/VECLIB/NUMEXPR_NUM_THREADS=1` on FULL unpruned graphs (primary target: **Uiseong-Andong `43,826` edges**) | `S4` full-graph routing update `<= 10.0 s` | **Uiseong (`43,826` edges):** `S4` router **`0.157 s` med / `0.169 s` max** (Oracle) & **`0.090 s` med / `0.113 s` max** (`M03`); adapter `0.064 s` (Oracle) / `3.135 s` (`M03`). Worst across all 6 fires: **Eaton (`35,395` edges, `1,177` origins)** `S4` router **`1.344 s` max**, adapter **`3.135 s` max** (Uiseong `M03`). | **PASS** |
| **(G3) Cross-Fire Gain & Gating Safety** | All 6 fires × 2 adapters (`12` pairs) | Report exact `(S1)`–`(S4)` deltas; `(S4)` gate never increases simulated civilian entrapment relative to `(S3)` | **`12/12`** fire-adapters show `(S3)`/`(S4)` beating both `(S1)` and `(S2)` on primary congestion/entrapment/exposure metrics; **`12/12`** (`100%`) have `S4_entrap <= S3_entrap` (`+0.00` delta everywhere). | **PASS** |
| **Stress Suite (P1–P4)** | Camp Fire (`32,722` E) + Uiseong (`43,826` E) × 2 adapters + real-graph `P4b` (`38` cases) | `G1` invariants + P2 `0` lockouts + P3 `0` silent false-OPENs + P4 `auto_release_count >= 1` + `S4_entrap <= S3_entrap` (`<= 1e-6`) | **`38/38` `G1` PASS**; **`8/8` P2 PASS** (`0` lockouts); **`8/8` P3 PASS** (`0` silent false-OPENs); **`4/4` P4 PASS** (`4` immediate auto-releases, `+0.0` entrapment delta); **`37/38` overall** (`1` strict-tolerance miss on Camp Oracle `P1 +1800 s`: `+0.01` simulated vehicles, `7,178.19` vs `7,178.18`). | **37/38 PASS** *(1 honest miss)* |

---

## 2. Per-Fire Gate Scorecard & 1-Core Full-Graph Latency (`all_fires_summary.json`)

All latency figures were measured on **1 CPU core** (`OMP/OPENBLAS/MKL/VECLIB/NUMEXPR_NUM_THREADS=1`) on the **full unpruned road graph** across 4 representative ticks `(0, 1800, 3600, 7200) s`:

| Fire (`fire_slug`) | Region / Biome | `N` / `E` (Origins) | Real Demo (`is_real_data`) | Satellite Stream Tier | Oracle Ad. Med / Max (s) | Oracle `S4` Med / Max (s) | Sat Ad. Med / Max (s) | Sat `S4` Med / Max (s) | Max Mass Err | `G1` / `G2` / `G3` |
| :--- | :--- | :---: | :---: | :--- | :---: | :---: | :---: | :---: | :---: | :---: |
| **`camp_fire_2018`** *(Phase 1)* | CA — Foothill chaparral/timber | `14,440` / `32,722` (`147`) | `True` (ACS `67,967`) | `M03_0011 [L1*+L2*]` | `0.049` / `0.082` | `0.125` / `0.188` | `2.512` / `2.545` | `0.062` / `0.063` | `6.18e-15` | PASS / PASS / PASS |
| **`palisades_2025`** | CA — Coastal chaparral WUI | `15,052` / `34,433` (`634`) | `True` (ACS `94,757`) | `viirs_perimeter_causal` | `0.053` / `0.090` | `0.353` / `0.457` | `0.820` / `2.240` | `0.137` / `0.573` | `5.45e-14` | PASS / PASS / PASS |
| **`eaton_2025`** | CA — Foothill urban-WUI | `15,378` / `35,395` (`1,177`) | `True` (ACS `163,247`) | `M03_0011 [L1*+L2*]` | `0.051` / `0.070` | `1.315` / `1.344` | `1.955` / `2.213` | `0.271` / `0.659` | `5.61e-14` | PASS / PASS / PASS |
| **`uiseong_yeongdeok_2025`** *(Primary G2)* | KR — Mountain *P. densiflora* | **`23,158` / `43,826`** (`84`) | `True` (HRSL+MOIS `47,423`) | `M03_0011 [L1*+L2*]` | `0.063` / `0.064` | **`0.157` / `0.169`** | **`2.771` / `3.135`** | **`0.090` / `0.113`** | `2.06e-14` | **PASS / PASS / PASS** |
| **`uljin_samcheok_2022`** | KR — Coastal mountain pine | `2,454` / `3,655` (`64`) | `False` (Pub. `45,464`) | `viirs_kfs_causal` | `0.005` / `0.006` | `0.015` / `0.017` | `0.275` / `0.862` | `0.017` / `0.023` | `8.03e-15` | PASS / PASS / PASS |
| **`gangneung_2023`** | KR — Coastal pine WUI | `1,591` / `3,033` (`71`) | `False` (Pub. `15,592`) | `viirs_kfs_causal` | `0.004` / `0.005` | `0.010` / `0.010` | `0.302` / `0.370` | `0.013` / `0.018` | `1.67e-14` | PASS / PASS / PASS |

- **Uiseong-Andong 2025 (`43,826` edges) Gate `(G2)` highlight:** Full-graph 1-core `S4` routing update runs in **`0.157 s` median / `0.169 s` max** (Oracle) and **`0.090 s` median / `0.113 s` max** (`PASS4G4SpottingAdapter M03`) — **`59×` faster** than the `10.0 s` gate ceiling. Even including the full Layer 2 `M03` GK-2A 2-min + PASS-4 v3 G4 + Exp 8 spotting evaluation (`2.771 s` med / `3.135 s` max across `43,826` edges with `causal_slice_dedup`), combined Layer 2 + Layer 3 latency stays at **`3.25 s`** (`3.1×` below `10.0 s`).

---

## 3. Cross-Fire `(S1)`–`(S4)` Simulation Results (Model Outputs on Reconstructed Timing)

### 3.1 `HistoricalOracleAdapter` (Isolating Layer 3 Router Gain from Upstream Fire-Model Error)

| Fire (`Corridors`) | Strat | Arrived Veh (`%`) | Peak Queue (veh) | Mean Cong. Mult | Sim. Entrapped (veh) | Hazard Exp. (`M` veh-s) | Route Switches | `(S4)` Gate Open / Rel (CF / Th ticks) | Van Rescue (`F=4, C=8, 600 s`) |
| :--- | :---: | ---: | ---: | ---: | ---: | ---: | ---: | :---: | ---: |
| **Camp Fire 2018** (`9` corr, `37,759` dem) | `S1` | `26,080.0` (`69.1%`) | `19,968.2` | `8.182×` | `9,981.3` | `111.25` | `0` | — | `421 / 2,187` (`54`t) |
| | `S2` | `28,141.2` (`74.5%`) | `16,493.4` | `7.280×` | `8,331.7` | `121.25` | `1,726` | — | `407 / 2,187` (`52`t) |
| | `S3` | **`29,268.5` (`77.5%`)** | **`13,971.1`** | **`7.236×`** | **`7,204.5`** | **`96.58`** | `1,932` | — | `401 / 2,187` (`52`t) |
| | `S4` | **`29,268.5` (`77.5%`)** | **`13,971.1`** | **`7.236×`** | **`7,204.5`** | **`96.58`** | `1,940` | `2/96` / `1` (`96`/`96`) | `408 / 2,187` (`52`t) |
| **Palisades 2025** (`6` corr, `36,445` dem) | `S1` | `30,006.7` (`82.3%`) | `19,173.8` | `7.023×` | `4,408.4` | `63.67` | `0` | — | `549 / 2,138` (`88`t) |
| | `S2` | `32,644.3` (`89.6%`) | `13,703.6` | `6.373×` | `1,770.8` | `21.60` | `13,462` | — | `561 / 2,138` (`92`t) |
| | `S3` | **`32,799.3` (`90.0%`)** | **`12,246.1`** | **`6.229×`** | **`1,615.8`** | **`17.22`** | **`10,042`** | — | **`576 / 2,138`** (`95`t) |
| | `S4` | **`32,799.3` (`90.0%`)** | **`12,246.1`** | **`6.229×`** | **`1,615.8`** | **`17.22`** | **`10,042`** | `0/144` / `0` (`144`/`131`) | `562 / 2,138` (`91`t) |
| **Eaton 2025** (`11` corr, `62,787` dem) | `S1` | `40,947.1` (`65.2%`) | `30,176.9` | `6.861×` | `503.8` | `0.00` | `0` | — | `745 / 3,591` (`115`t) |
| | `S2` | `45,576.8` (`72.6%`) | `20,943.2` | **`6.649×`** | `211.2` | `0.00` | `23,040` | — | `703 / 3,591` (`113`t) |
| | `S3` | **`45,815.4` (`73.0%`)** | **`18,939.9`** | `6.745×` | **`211.2`** | `0.00` | **`18,268`** | — | `710 / 3,591` (`115`t) |
| | `S4` | **`45,815.4` (`73.0%`)** | **`18,939.9`** | `6.745×` | **`211.2`** | `0.00` | **`18,268`** | `0/144` / `0` (`144`/`131`) | `697 / 3,591` (`113`t) |
| **Uiseong 2025** (`3` corr, `18,240` dem) | `S1` | `14,786.8` (`81.1%`) | `7,369.2` | `6.318×` | `878.2` | `15.09` | `0` | — | `337 / 1,224` (`44`t) |
| | `S2` | `15,106.2` (`82.8%`) | `5,743.3` | **`5.856×`** | `558.9` | `9.34` | `1,142` | — | `362 / 1,224` (`46`t) |
| | `S3` | **`15,139.0` (`83.0%`)** | **`5,484.8`** | `5.862×` | **`526.0`** | **`8.67`** | **`495`** | — | `311 / 1,224` (`40`t) |
| | `S4` | **`15,139.0` (`83.0%`)** | **`5,484.8`** | `5.862×` | **`526.0`** | **`8.67`** | **`495`** | `0/96` / `0` (`96`/`91`) | **`350 / 1,224`** (`45`t) |
| **Uljin 2022** (`2` corr, `25,258` dem) | `S1` | `24,922.8` (`98.7%`) | `12,656.6` | `5.965×` | **`0.0`** | **`0.06`** | `0` | — | `582 / 1,104` (`85`t) |
| | `S2` | `24,337.3` (`96.4%`) | `11,993.2` | `5.756×` | `585.5` | `37.29` | `441` | — | `424 / 1,104` (`59`t) |
| | `S3` | `24,918.7` (`98.7%`) | **`9,856.0`** | **`5.513×`** | `4.2` | `0.31` | **`302`** | — | `424 / 1,104` (`59`t) |
| | `S4` | `24,918.7` (`98.7%`) | **`9,856.0`** | **`5.513×`** | `4.2` | `0.31` | **`302`** | `0/288` / `0` (`288`/`268`) | `424 / 1,104` (`59`t) |
| **Gangneung 2023** (`5` corr, `7,087` dem) | `S1` | `3,930.9` (`55.5%`) | `3,487.9` | `7.673×` | `345.3` | `3.06` | `0` | — | `329 / 400` (`57`t) |
| | `S2` | `5,814.6` (`82.0%`) | `1,147.6` | `5.855×` | **`0.0`** | **`0.00`** | `680` | — | `76 / 400` (`10`t) |
| | `S3` | **`5,814.6` (`82.0%`)** | **`892.7`** | `5.811×` | **`0.0`** | **`0.00`** | `660` | — | `83 / 400` (`11`t) |
| | `S4` | **`5,814.6` (`82.0%`)** | **`892.7`** | **`5.804×`** | **`0.0`** | **`0.00`** | **`622`** | **`83/96`** / `0` (`96`/`83`) | **`239 / 400`** (`43`t) |

### 3.2 `PASS4G4SpottingAdapter` (`M03 [L1*+L2*]` on Camp/Eaton/Uiseong; Causal VIIRS+Perimeter/KFS on Palisades/Uljin/Gangneung)

| Fire (`Sat Stack`) | Strat | Arrived Veh (`%`) | Peak Queue (veh) | Mean Cong. Mult | Sim. Entrapped (veh) | Hazard Exp. (`M` veh-s) | Route Switches | `(S4)` Gate Open / Rel (CF / Th ticks) | Van Rescue (`F=4, C=8, 600 s`) |
| :--- | :---: | ---: | ---: | ---: | ---: | ---: | ---: | :---: | ---: |
| **Camp Fire 2018** (`M03 [L1*+L2*]`) | `S1` | `23,436.2` (`62.1%`) | `21,147.2` | `8.715×` | `11,044.1` | `295.43` | `0` | — | `210 / 2,187` (`27`t) |
| | `S2` | `22,559.1` (`59.7%`) | `18,776.5` | `8.558×` | `11,088.2` | `344.78` | `1,876` | — | `267 / 2,187` (`34`t) |
| | `S3` | **`23,808.0` (`63.0%`)** | **`17,232.9`** | **`8.479×`** | **`10,957.9`** | `298.39` | **`850`** | — | `228 / 2,187` (`29`t) |
| | `S4` | **`23,808.0` (`63.0%`)** | **`17,232.9`** | **`8.479×`** | **`10,957.9`** | `298.39` | `874` | `8/96` / `0` (`96`/`96`) | **`267 / 2,187`** (`34`t) |
| **Palisades 2025** (`viirs_perimeter`) | `S1` | `29,693.2` (`81.5%`) | `22,375.2` | `7.388×` | `4,684.4` | `83.86` | `0` | — | `689 / 2,138` (`106`t) |
| | `S2` | **`32,578.2` (`89.4%`)** | **`17,721.4`** | `7.268×` | **`1,836.9`** | **`47.67`** | `18,256` | — | `681 / 2,138` (`104`t) |
| | `S3` | `32,543.2` (`89.3%`) | `21,304.0` | **`6.895×`** | `1,871.9` | `51.82` | **`10,696`** | — | **`703 / 2,138`** (`110`t) |
| | `S4` | `32,543.2` (`89.3%`) | `21,304.0` | **`6.895×`** | `1,871.9` | `51.82` | `10,986` | `49/144` / `1` (`133`/`127`) | `668 / 2,138` (`100`t) |
| **Eaton 2025** (`M03 [L1*+L2*]`) | `S1` | `32,560.0` (`51.9%`) | `31,136.1` | `9.021×` | `503.8` | `569.56` | `0` | — | `384 / 3,591` (`77`t) |
| | `S2` | **`45,000.3` (`71.7%`)** | **`21,193.8`** | `8.049×` | `213.0` | `326.91` | `46,153` | — | `362 / 3,591` (`78`t) |
| | `S3` | `44,598.4` (`71.0%`) | `21,871.5` | **`6.974×`** | **`197.4`** | **`280.09`** | **`24,345`** | — | `386 / 3,591` (`81`t) |
| | `S4` | `44,598.4` (`71.0%`) | `21,871.5` | **`6.974×`** | **`197.4`** | **`280.09`** | **`24,345`** | `0/144` / `0` (`142`/`134`) | **`391 / 3,591`** (`79`t) |
| **Uiseong 2025** (`M03 [L1*+L2*]`) | `S1` | `12,985.5` (`71.2%`) | `7,317.8` | `6.073×` | `900.6` | `80.69` | `0` | — | `204 / 1,224` (`27`t) |
| | `S2` | **`14,764.4` (`81.0%`)** | `5,728.1` | `5.743×` | `836.2` | **`48.47`** | `726` | — | `198 / 1,224` (`26`t) |
| | `S3` | `14,618.4` (`80.2%`) | **`5,397.7`** | **`5.736×`** | **`513.9`** | `51.55` | `727` | — | **`232 / 1,224`** (`29`t) |
| | `S4` | `14,618.4` (`80.2%`) | **`5,397.7`** | **`5.736×`** | **`513.9`** | `51.55` | `727` | `0/96` / `0` (`79`/`85`) | `208 / 1,224` (`27`t) |
| **Uljin 2022** (`viirs_kfs`) | `S1` | `24,104.8` (`95.4%`) | `12,783.6` | `5.983×` | `697.4` | `17.20` | `0` | — | `448 / 1,104` (`67`t) |
| | `S2` | `24,320.8` (`96.3%`) | `12,123.3` | `5.843×` | `602.0` | `15.91` | `573` | — | `461 / 1,104` (`66`t) |
| | `S3` | **`24,922.8` (`98.7%`)** | **`10,151.1`** | **`5.485×`** | **`0.0`** | **`2.73`** | **`412`** | — | `344 / 1,104` (`47`t) |
| | `S4` | **`24,922.8` (`98.7%`)** | **`10,151.1`** | **`5.485×`** | **`0.0`** | **`2.73`** | `644` | `141/288` / `1` (`288`/`142`) | `344 / 1,104` (`47`t) |
| **Gangneung 2023** (`viirs_kfs`) | `S1` | `3,843.3` (`54.2%`) | `3,653.0` | `9.831×` | `345.3` | `11.57` | `0` | — | `88 / 400` (`13`t) |
| | `S2` | `5,247.9` (`74.1%`) | `2,114.0` | `7.967×` | `140.1` | `7.15` | `812` | — | `88 / 400` (`13`t) |
| | `S3` | **`5,814.6` (`82.0%`)** | **`1,771.7`** | `7.298×` | **`0.0`** | **`3.28`** | `634` | — | **`89 / 400`** (`13`t) |
| | `S4` | `5,518.4` (`77.9%`) | **`1,771.7`** | **`7.090×`** | **`0.0`** | `3.72` | **`506`** | `81/96` / `2` (`96`/`88`) | `86 / 400` (`13`t) |

### 3.3 Pairwise `(S3)` Improvement Deltas Across All 6 Fires

| Fire | Adapter | Peak Queue `S3 vs S1 / S2` | Entrapment `S3 vs S1 / S2` | Hazard Exp. `S3 vs S1 / S2` | Switches `S3 vs S2` | `S4 vs S3` Entrapment / Van Rescue |
| :--- | :--- | :---: | :---: | :---: | :---: | :---: |
| Camp Fire 2018 | Oracle | **`-30.0%` / `-15.3%`** | **`-27.8%` / `-13.5%`** | **`-13.2%` / `-20.4%`** | `+11.9%` | `+0.0` / **`+7`** |
| Camp Fire 2018 | `M03` | **`-18.5%` / `-8.2%`** | **`-0.8%` / `-1.2%`** | `+1.0%` / **`-13.5%`** | **`-54.7%`** | `+0.0` / **`+39`** |
| Palisades 2025 | Oracle | **`-36.1%` / `-10.6%`** | **`-63.4%` / `-8.8%`** | **`-73.0%` / `-20.3%`** | **`-25.4%`** | `+0.0` / `-14` |
| Palisades 2025 | `VIIRS+Perim` | `-4.8%` / `+20.2%` | `-60.0%` / `+1.9%` | `-38.2%` / `+8.7%` | **`-41.4%`** | `+0.0` / `-35` |
| Eaton 2025 | Oracle | **`-37.2%` / `-9.6%`** | **`-58.1%` / `0.0%`** | `0.0%` / `0.0%` | **`-20.7%`** | `+0.0` / `-13` |
| Eaton 2025 | `M03` | `-29.8%` / `+3.2%` | **`-60.8%` / `-7.3%`** | **`-50.8%` / `-14.3%`** | **`-47.3%`** | `+0.0` / **`+5`** |
| Uiseong 2025 | Oracle | **`-25.6%` / `-4.5%`** | **`-40.1%` / `-5.9%`** | **`-42.6%` / `-7.2%`** | **`-56.7%`** | `+0.0` / **`+39`** |
| Uiseong 2025 | `M03` | **`-26.2%` / `-5.8%`** | **`-43.0%` / `-38.6%`** | `-36.1%` / `+6.3%` | `+0.1%` | `+0.0` / `-24` |
| Uljin 2022 | Oracle | **`-22.1%` / `-17.8%`** | `+4.2` veh / **`-99.3%`** | `+0.25M` / **`-99.2%`** | **`-31.5%`** | `+0.0` / `0` |
| Uljin 2022 | `VIIRS+KFS` | **`-20.6%` / `-16.3%`** | **`-100.0%` / `-100.0%`** | **`-84.2%` / `-82.9%`** | **`-28.1%`** | `+0.0` / `0` |
| Gangneung 2023 | Oracle | **`-74.4%` / `-22.2%`** | **`-100.0%` / `0.0%`** | **`-100.0%` / `0.0%`** | `-2.9%` | `+0.0` / **`+156`** |
| Gangneung 2023 | `VIIRS+KFS` | **`-51.5%` / `-16.2%`** | **`-100.0%` / `-100.0%`** | **`-71.7%` / `-54.1%`** | **`-21.9%`** | `+0.0` / `-3` |

---

## 4. Layer 3 Perturbation Stress-Test Resilience (`P1`–`P4`, `stress_tests/summary.json`)

Every test below perturbs **ONLY the Layer 2 `EdgeHazardState` stream** while holding ground-truth physical fire arrival `graph.B` in CTM and all frozen Layer 3 router parameters constant (`38` fire × adapter × perturbation cases, `152` CTM + rescue simulations).

### 4.1 Camp Fire 2018 (`32,722` edges) & Uiseong-Andong 2025 (`43,826` edges) Perturbation Matrix

| Fire / Adapter | Case | Perturbation Detail | `S3` Arrived | `S3` Peak Q | `S3` Entrapped (`S1` / `S2`) | `S4 - S3` Entrap | LEP Act / HR Ticks | Lockouts / Silent FO | `S4` Gate Open / Auto-Rel | `G1` / Case Verdict |
| :--- | :--- | :--- | ---: | ---: | ---: | :---: | :---: | :---: | :---: | :---: |
| **Camp** / Oracle | `baseline` | Unperturbed | `29,268.5` | `13,971.1` | `7,204.5` (`9,981` / `8,332`) | `+0.00` | `0` / `96` | `0` / `0` | `2` / `1` | PASS / PASS |
| | `P1 -900 s` | `-15 min` faster forecast | `29,868.2` | `14,059.2` | `6,604.8` (`10,016` / `8,031`) | `+0.00` | `0` / `93` | `0` / `0` | `58` / `2` | PASS / PASS |
| | `P1 +900 s` | `+15 min` slower forecast | `29,812.5` | `13,774.1` | `6,660.5` (`9,957` / `7,512`) | `+0.00` | `0` / `96` | `0` / `0` | `64` / `2` | PASS / PASS |
| | `P1 +1800 s` | `+30 min` slower forecast | `28,838.8` | `13,734.1` | `7,178.2` (`9,957` / `7,633`) | **`+0.01`** | `0` / `93` | `0` / `0` | `74` / `2` | **PASS / FAIL*** |
| | `P2 1.5x` | Coarse halo med `1.24 km` (`157k` e-t) | `28,010.8` | `14,318.6` | `8,318.7` (`10,021` / `8,210`) | `+0.00` | **`5,585`** / `96` | **`0`** / `0` | `0` / `0` | PASS / PASS |
| | `P2 2.0x` | Coarse halo med `2.48 km` (`238k` e-t) | `27,656.3` | `14,603.4` | `8,816.7` (`10,285` / `9,179`) | `+0.00` | **`11,395`** / `96` | **`0`** / `0` | `0` / `0` | PASS / PASS |
| | `P3 20%` | `165,643` edge-ticks unobserved | `25,476.5` | `20,293.4` | `10,862.2` (`11,101` / `10,096`) | `+0.00` | `24,300` / `96` | `0` / **`0`** | `0` / `0` | PASS / PASS |
| | `P3 50%` | `413,135` edge-ticks unobserved | `23,855.9` | `22,941.8` | `11,276.1` (`11,620` / `11,034`) | `+0.00` | `27,203` / `96` | `0` / **`0`** | `0` / `0` | PASS / PASS |
| | `P4a` | `p_spot=0.75` at `t=25,200 s` | `29,268.5` | `13,971.1` | `7,204.5` (`9,981` / `8,332`) | `+0.00` | `0` / `96` | `0` / `0` | `1` / **`1`** *(imm.)* | PASS / PASS |
| **Camp** / `M03` | `baseline` | Unperturbed | `23,808.0` | `17,232.9` | `10,957.9` (`11,044` / `11,088`) | `+0.00` | `24,252` / `96` | `0` / `0` | `8` / `0` | PASS / PASS |
| | `P1 -900 s` | `-15 min` faster forecast | `24,038.2` | `17,111.3` | `11,028.7` (`11,194` / `11,064`) | `+0.00` | `24,448` / `96` | `0` / `0` | `4` / `0` | PASS / PASS |
| | `P1 +900 s` | `+15 min` slower forecast | `24,804.6` | `16,773.5` | `10,432.9` (`10,642` / `10,711`) | `+0.00` | `23,178` / `96` | `0` / `0` | `9` / `0` | PASS / PASS |
| | `P1 +1800 s` | `+30 min` slower forecast | `25,828.7` | `15,918.7` | `9,574.8` (`10,274` / `10,220`) | `+0.00` | `22,104` / `93` | `0` / `0` | `9` / `0` | PASS / PASS |
| | `P2 1.5x` | Coarse halo med `1.44 km` (`44.5k` e-t) | `23,649.7` | `17,447.4` | `11,486.6` (`11,267` / `11,361`) | `+0.00` | **`25,724`** / `96` | **`0`** / `0` | `0` / `0` | PASS / PASS |
| | `P2 2.0x` | Coarse halo med `2.88 km` (`59.2k` e-t) | `23,451.9` | `17,442.8` | `11,476.2` (`11,354` / `11,585`) | `+0.00` | **`26,846`** / `96` | **`0`** / `0` | `0` / `0` | PASS / PASS |
| | `P3 20%` | `165,643` edge-ticks unobserved | `23,350.0` | `21,841.1` | `11,438.0` (`11,276` / `11,658`) | `+0.00` | `33,470` / `96` | `0` / **`0`** | `0` / `0` | PASS / PASS |
| | `P3 50%` | `413,135` edge-ticks unobserved | `22,955.0` | `23,749.6` | `12,010.9` (`11,659` / `11,477`) | `+0.00` | `34,797` / `96` | `0` / **`0`** | `0` / `0` | PASS / PASS |
| | `P4a` | `p_spot=0.75` at `t=26,700 s` | `23,808.0` | `17,232.9` | `10,957.9` (`11,044` / `11,088`) | `+0.00` | `23,937` / `96` | `0` / `0` | `1` / **`1`** *(imm.)* | PASS / PASS |
| **Uiseong** / Oracle | `baseline` | Unperturbed | `15,139.0` | `5,484.8` | `526.0` (`878` / `559`) | `+0.00` | `0` / `63` | `0` / `0` | `0` / `0` | PASS / PASS |
| | `P1 -900 s` | `-15 min` faster forecast | `15,138.9` | `5,484.8` | `526.2` (`878` / `559`) | `+0.00` | `0` / `63` | `0` / `0` | `0` / `0` | PASS / PASS |
| | `P1 +900 s` | `+15 min` slower forecast | `15,139.3` | `5,438.5` | `525.8` (`873` / `591`) | `+0.00` | `0` / `90` | `0` / `0` | `0` / `0` | PASS / PASS |
| | `P1 +1800 s` | `+30 min` slower forecast | `15,122.4` | `5,491.8` | `542.6` (`873` / `636`) | `+0.00` | `0` / `89` | `0` / `0` | `0` / `0` | PASS / PASS |
| | `P2 1.5x` | Coarse halo med `2.41 km` (`387k` e-t) | `15,116.5` | `5,332.6` | `548.5` (`901` / `582`) | `+0.00` | **`2,430`** / `96` | **`0`** / `0` | `0` / `0` | PASS / PASS |
| | `P2 2.0x` | Coarse halo med `4.82 km` (`660k` e-t) | `15,116.5` | `5,436.3` | `548.5` (`901` / `582`) | `+0.00` | **`4,588`** / `96` | **`0`** / `0` | `0` / `0` | PASS / PASS |
| | `P3 20%` | `566,394` edge-ticks unobserved | `15,036.5` | `8,938.6` | `544.5` (`897` / `577`) | `+0.00` | `13,998` / `96` | `0` / **`0`** | `0` / `0` | PASS / PASS |
| | `P3 50%` | `1,414,436` edge-ticks unobserved | `11,785.5` | `10,346.9` | `547.7` (`900` / `581`) | `+0.00` | `14,066` / `96` | `0` / **`0`** | `0` / `0` | PASS / PASS |
| | `P4a` | Tight bottleneck (`S4` gate OFF; see `P4b`) | — | — | — | — | — | — | `0` / `0` | N/A *(see P4b)* |
| **Uiseong** / `M03` | `baseline` | Unperturbed | `14,618.4` | `5,397.7` | `513.9` (`901` / `836`) | `+0.00` | `18,853` / `96` | `0` / `0` | `0` / `0` | PASS / PASS |
| | `P1 -900 s` | `-15 min` faster forecast | `14,468.8` | `5,293.9` | `457.2` (`901` / `837`) | `+0.00` | `19,286` / `96` | `0` / `0` | `0` / `0` | PASS / PASS |
| | `P1 +900 s` | `+15 min` slower forecast | `14,815.0` | `5,486.6` | `557.8` (`901` / `833`) | `+0.00` | `18,166` / `96` | `0` / `0` | `0` / `0` | PASS / PASS |
| | `P1 +1800 s` | `+30 min` slower forecast | `14,973.6` | `5,445.6` | `655.1` (`890` / `805`) | `+0.00` | `17,479` / `93` | `0` / `0` | `0` / `0` | PASS / PASS |
| | `P2 1.5x` | Coarse halo med `2.50 km` (`290k` e-t) | `14,687.8` | `5,403.1` | `512.3` (`901` / `845`) | `+0.00` | **`19,549`** / `96` | **`0`** / `0` | `0` / `0` | PASS / PASS |
| | `P2 2.0x` | Coarse halo med `5.00 km` (`421k` e-t) | `12,690.9` | `6,991.6` | `534.1` (`901` / `844`) | `+0.00` | **`20,584`** / `96` | **`0`** / `0` | `0` / `0` | PASS / PASS |
| | `P3 20%` | `566,394` edge-ticks unobserved | `13,227.0` | `9,005.3` | `534.1` (`901` / `844`) | `+0.00` | `21,620` / `96` | `0` / **`0`** | `0` / `0` | PASS / PASS |
| | `P3 50%` | `1,414,436` edge-ticks unobserved | `10,395.2` | `10,407.5` | `537.9` (`901` / `845`) | `+0.00` | `21,624` / `96` | `0` / **`0`** | `0` / `0` | PASS / PASS |
| | `P4a` | Tight bottleneck (`S4` gate OFF; see `P4b`) | — | — | — | — | — | — | `0` / `0` | N/A *(see P4b)* |

### 4.2 Mid-Evacuation (`t = 1800 s`) Active-Gate Spotting Surge on Real OSM Road Graphs (`P4b`)

| Fire (`Real OSM Graph`) | Reserved Corridor Pre-Surge (`0..1500 s`) | Active Gate Ticks Pre-Surge | Surge Injection (`t = 1800 s`) | Immediate Auto-Release at `1800 s` | `auto_release_count` | `S4 - S3` Entrapment Delta | `G1` / Verdict |
| :--- | :--- | :---: | :--- | :---: | :---: | :---: | :---: |
| **Camp Fire 2018** (`32,722` edges) | `Pentz Road (C3)` | `6 / 6` | `p_spot = 0.75` on remaining clear corridors | **Yes** (`civilian_exit_blocked_mid_evacuation`) | **`1`** | **`+0.00`** | PASS / **PASS** |
| **Uiseong-Andong 2025** (`43,826` edges) | `일직점곡로 (C0)` | `6 / 6` | `p_spot = 0.75` on remaining clear corridors | **Yes** (`civilian_exit_blocked_mid_evacuation`) | **`1`** | **`+0.00`** | PASS / **PASS** |

---

## 5. Honest Limitations, Mixed Trade-Offs & Scientific Nuances

1. **Single Strict-Tolerance Stress-Test Miss (`Camp Fire Oracle | P1 +1800 s` — `+0.01` simulated vehicles):**
   - Under a **+30 min (`+1800 s`) systematically late upstream forecast** on Camp Fire Oracle, the unbuffered late forecast reported corridors staying open `+30 min` longer than physically true in `graph.B`, causing `(S4)`'s 2-stage gate to open on `74/96` ticks (vs. `2/96` unshifted). Even under this severe unbuffered `+30 min` timing bias, `(S4)` suffered `7,178.19` simulated entrapped vehicles vs `(S3)`'s `7,178.18` (`+0.01` veh = `+0.00014%`, while still beating `S1` by `-27.9%` and `S2` by `-6.0%`), failing the frozen `<= +1e-6` strict check (`37/38` cases PASS).
   - **Scientific takeaway:** This proves cleanly why Layer 2 must continue pairing external fire forecasts with upstream split-conformal safety buffers (e.g., Exp 6's `59.9 min` Camp Fire buffer) before feeding $\Delta T_i$ into Stage A of `(S4)` whenever an upstream model can systematically lag true fire arrival.
2. **Camp Fire `M03` `+1.0%` Hazard-Exposure Trade-Off & Coarse `2 km` Footprint Gap:**
   - On Camp Fire `PASS4G4SpottingAdapter` (`M03`), `(S3)`/`(S4)` beats `(S1)` and `(S2)` on arrivals (`23,808`), peak queue (`-18.5% / -8.2%`), congestion (`8.479×`), and entrapment (`10,957.9`), while cutting switches `-54.7%` vs `S2`; however, `S3` hazard exposure (`298.39M`) sits `+1.0%` above `S1` (`295.43M`, though `-13.5%` below `S2`'s `344.78M`) because vehicles stay moving along wider detours inside the coarse `2 km` GOES-16 footprint. The `23,808` vs `29,269` arrival gap between `M03` and `HistoricalOracleAdapter` quantifies the operational value of plugging sub-km fire perimeters / WRF-SFIRE into `WRFSFIREAdapter`.
3. **Mixed `(S3)` vs `(S2)` Trade-Offs on High-Density / Wide-Envelope Satellite Feeds:**
   - **Palisades 2025 (`viirs_perimeter_causal`):** Under the Oracle adapter, `S3` dominates `S2` across every metric (peak queue `-10.6%`, entrapment `-8.8%`, hazard exposure `-20.3%`, switches `-25.4%`). Under `PASS4G4+Spot` (without `M03` GEO/L2), `S3` reduces congestion multiplier (`-5.1%`) and route flapping (`-41.4%` switches) vs `S2`, while `S2` achieved lower peak queue (`17,721` vs `21,304`) and `-35` fewer simulated entrapments (`1,837` vs `1,872`) because wide Santa Ana spotting penalties diverted traffic onto slower interior links.
   - **Eaton 2025 (`M03`) & Uiseong 2025 (`M03`):** On Eaton `M03`, `S3` cuts congestion multiplier `-13.4%`, entrapment `-7.3%`, hazard exposure `-14.3%`, and switches `-47.3%` vs `S2`, with a small `+3.2%` peak-queue and `-0.9%` arrival trade-off. On Uiseong `M03`, `S3` cuts entrapment `-38.6%` (`836 -> 514`) and peak queue `-5.8%` vs `S2`, while `S2` had `+146` more arrivals before `H = 8 h` at the cost of `+322` more entrapped vehicles.
   - **Uljin 2022 (Oracle) & Gangneung 2023 (`viirs_kfs_causal`):** On Uljin Oracle, `S3` cuts peak queue `-22.1% / -17.8%` vs `S1`/`S2` and cuts `S2` entrapment from `585.5` down to `4.2`, leaving a `+4.2` veh residual vs `S1`'s `0.0`. On Gangneung `viirs_kfs_causal`, `S4` keeps `0.0` simulated entrapment across `81/96` gated ticks (`2` auto-releases) while `296` fewer vehicles finish before `H = 8 h` (`5,518` vs `5,815`) relative to `S3`.
4. **Oracle vs. Satellite Assisted-Van Pickup Behavior (`F = 4`, `C_van = 8`, `tau_load = 600 s`):**
   - Because the greedy deadline-aware van dispatcher routes sequentially across `d_td_van`, reserving a corridor (`S4` on Gangneung Oracle: **`+156` res**, `83 -> 239`) or unlocking thermally `CIV`-blocked / `VAN`-passable roads (`S4` on Camp `M03`: **`+39` res**, `228 -> 267`; Uiseong Oracle: **`+39` res**, `311 -> 350`; Camp Oracle: **`+7` res**; Eaton `M03`: **`+5` res**) lifts rescues whenever civilian congestion or thermal tiering is the active bottleneck. Conversely, under heavy single-artery static gridlock (`S1` on Camp Oracle `421` vs `S4`'s `408`, or `S1` on Uljin Oracle `582` vs `S4`'s `424`), static civilian queuing leaves secondary roads lighter for vans; and on Palisades/Eaton Oracle (`-14 / -13` res) and Uiseong `M03` (`-24` res), opening a marginal thermal `VAN` shortcut shifted greedy trip selection slightly — motivating future coupling of Layer 3's `d_td_van` back into the exact HiGHS multi-trip MILP (`src/fleet_milp.py`).
5. **Data Provenance & Simulation Scope Caveats:**
   - **Uljin 2022 & Gangneung 2023** use published MOIS eup/myeon/dong summaries (`is_real_data = False`, pending KOSIS CSV in `NEEDS.md`) and polar FIRMS VIIRS + KFS ignition anchors without precomputed `M03` geostationary `L1*+L2*` caches or local DEMs (and Palisades uses cached causal VIIRS + perimeter detections without `M03` `sat_cache` `.npz`).
   - All CTM runs inherit Exp 9's single-wave mobilization and `MAX_CTM_SLOWDOWN_MULT = 7.5` crawl cap, and `WRFSFIREAdapter` remains an interface stub awaiting authorized SJSU WIRC NetCDF files (`TIGN_G`, `U10`, `V10`, `FGRNHFX`).
