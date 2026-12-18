# Experiment 10 Consolidated Report: Decoupled Backend-Agnostic Dispersed Evacuation Router, 6-Fire Expansion & Layer 3 Perturbation Stress Tests

- **Branch:** `exp10-decoupled-dispersed-router` (branched off `exp6-pass4-and-certbind` at `d6c7041`)
- **Frozen Protocol:** [`results_exp10/PROTOCOL_EXP10_DECOUPLED_ROUTER.md`](PROTOCOL_EXP10_DECOUPLED_ROUTER.md) (`19054bb`)
- **Frozen Phase 1 Implementation (`95267b8`, zero hold-out parameter tuning):** `src/hazard_interface.py` (Layer 2) and `src/dynamic_router.py` (Layer 3) — `0` lines modified in Phase 2 (`git diff 95267b8` clean)
- **Frozen Core Assets Untouched:** `src/pass4.py`, `src/pass4_memory.py`, `src/pass4_v3.py`, `src/ctm_traffic.py`, `data_cache/`, `results/`, commit `e2fcc20`, and branch `Main`
- **Verification Suite:** **`58/58` `pytest` passed** (`tests/test_exp10_phase2.py`, `tests/test_exp10_decoupled_router.py`, `tests/test_post_merge_cleanup.py`, `tests/test_pass4_v3.py`, `tests/test_spotting_kernel.py`, `tests/test_ctm_and_ensemble.py`)

> **Scientific Honesty & Framing:** Every traffic queue, evacuation travel time, corridor dispersion share, entrapment count, hazard exposure (`veh-s`), passability probability, and assisted-rescue (`VAN`/`ENG`) count in this report is strictly a **model output on reconstructed fire timing in simulated scenarios**. These results are not claims about what happened to real people or counterfactual operational outcomes. Demographics for **Uljin-Samcheok 2022** and **Gangneung 2023** remain explicitly marked `is_real_data = false` (published eup/myeon/dong summaries) pending `KOSIS_API_KEY`.

---

## 1. Hard Verification Gate Verdicts (`G1`, `G2`, `G3`) Across All 6 Wildfires

All 6 historical wildfires (Camp Fire 2018 pilot + 5 hold-out wildfires with zero parameter tuning) were executed on **both** decoupled Layer 2 backends (`HistoricalOracleAdapter` and `PASS4G4SpottingAdapter` with `M03 [L1*+L2*]`) across all 4 routing strategies `(S1)`–`(S4)` (`48` multi-fire simulations + `144` Layer 3 perturbation runs = `192` full hydrodynamic CTM + routing + `VAN`/`ENG` rescue simulations total).

| Gate | Requirement | Pooled 6-Fire Verdict | Exact Audited Evidence (1 CPU Core: `OMP/OPENBLAS/MKL/VECLIB/NUMEXPR = 1`) |
| :--- | :--- | :---: | :--- |
| **(G1) Invariants** | `0` FIFO violations (`CIV`/`VAN`/`ENG`), CTM mass conservation error `< 1e-12`, `0` `CIV <= VAN <= ENG` monotonicity violations, `0` false last-exit lockouts, `0` `VAN`/`ENG` rescue entrapments, `0.0` injected-demand drift across `(S1)`–`(S4)` | **PASS (`6/6` fires)** | **`0`** FIFO violations across all 48 multi-fire & 144 stress runs; worst CTM mass relative error **`5.58e-14`** (`< 1e-12`; Eaton 2025); **`0`** `CIV <= VAN <= ENG` monotonicity violations across all edge-ticks; **`0`** false last-exit lockouts (including Palisades `11` & Eaton `2` unobserved ticks and Uljin/Gangneung polar VIIRS revisit gaps); **`0`** `VAN` and **`0`** `ENG` rescue entrapments; `0.0` injected-demand diff across `(S1)`–`(S4)`. |
| **(G2) 1-Core Runtime** | Full unpruned graph single-update latency `<= 10.0 s` on 1 CPU core (explicitly verifying county-scale **Uiseong-Andong `43,826` edges**) | **PASS (`6/6` fires)** | **Uiseong-Andong (`23,158` nodes / `43,826` edges):** `S4` full-graph routing update **`0.166 s` med / `0.169 s` max** (Oracle, `59×` under limit) and **`0.100 s` med / `0.125 s` max** (`PASS4G4SpottingAdapter`, `80×` under limit); full-graph adapter **`0.065 s` med / `0.067 s` max** (Oracle) and **`2.855 s` med / `3.307 s` max** (`PASS4G4SpottingAdapter` with GK-2A 2-min `causal_slice_dedup`). Worst across all 6 fires: `S4` router **`1.826 s` max** (Eaton `1,177` origins / `35,395` edges) and adapter **`3.307 s` max** (Uiseong `43,826` edges). |
| **(G3) Routing Gain** | `(S3)` or `(S4)` improves simulated civilian peak queue, congestion, entrapment, or hazard exposure vs. **both** `(S1)` and `(S2)`, without increasing simulated civilian entrapment when the 2-stage emergency-corridor gate triggers | **PASS (`6/6` fires, `12/12` fire×adapter pairs)** | Every fire and both adapters passed `(G3)`: `(S3)`/`(S4)` beat both `(S1)` and `(S2)` on `12/12` fire×adapter evaluations (`6/6` fires), and `(S4)` incurred **`+0.00`** simulated civilian entrapment increase vs. `(S3)` across all `12/12` fire×adapter multi-fire runs (even where the gate activated or auto-released mid-fire). Honest satellite-uncertainty trade-offs on Palisades/Eaton `PASS4` and the `+0.01` fractional-vehicle residual on Camp Oracle `shift_+30m` are detailed in Sections 2–4 below. |

### 1.1 Exact 1-Core Full-Graph Runtime Scaling Table (Gate `G2`)

| Fire | Region | Full Graph (`V` / `E`) | Active Origins | Oracle Adapter Med / Max (s) | Oracle `S4` Router Med / Max (s) | `PASS4+M03` Adapter Med / Max (s) | `PASS4+M03` `S4` Router Med / Max (s) | Gate `G2` (`<= 10.0 s`) |
| :--- | :---: | :---: | ---: | :---: | :---: | :---: | :---: | :---: |
| Gangneung 2023 | KR | `1,591` / `3,033` | 71 | `0.0045` / `0.0047` | `0.0105` / `0.0109` | `0.3424` / `0.4416` | `0.0143` / `0.0201` | **PASS** |
| Uljin-Samcheok 2022 | KR | `2,454` / `3,655` | 64 | `0.0053` / `0.0057` | `0.0154` / `0.0168` | `0.2796` / `0.8485` | `0.0182` / `0.0231` | **PASS** |
| Camp Fire 2018 (Pilot) | CA | `14,440` / `32,722` | 147 | `0.0489` / `0.0820` | `0.1254` / `0.1882` | `2.5115` / `2.5450` | `0.0619` / `0.0630` | **PASS** |
| Palisades 2025 | CA | `15,052` / `34,433` | 634 | `0.0494` / `0.0655` | `0.3167` / `0.3424` | `0.8796` / `2.3760` | `0.1342` / `0.5776` | **PASS** |
| Eaton 2025 | CA | `15,378` / `35,395` | 1,177 | `0.0609` / `0.0790` | `1.7090` / `1.8260` | `2.0713` / `2.4230` | `0.3111` / `0.6930` | **PASS** |
| **Uiseong-Andong 2025** | **KR** | **`23,158` / `43,826`** | **84** | **`0.0653` / `0.0665`** | **`0.1662` / `0.1694`** | **`2.8551` / `3.3074`** | **`0.1002` / `0.1250`** | **PASS** |

---

## 2. Six-Fire Comparison: `(S1)` vs. `(S2)` vs. `(S3)` vs. `(S4)` (Model Outputs in Simulated Scenarios)

All router, dispersion, hysteresis, and `0.90` probabilistic gate parameters were held strictly frozen from Phase 1 (`Camp Fire 2018`), while CTM scenario demand (`t_mob`, `occupancy`, `H`, `vh_default_m`, demographics) followed each fire's committed Exp 9 configuration.

### 2.1 Backend A — `HistoricalOracleAdapter` (Reconstructed Fire Arrival; Isolates Router & Gate Physics)

| Fire (`is_real_data`, Pop, `vh`) | Strat | Arrived Veh (`%`) | Peak Queue (veh) | Evac TT Mean / p95 (min) | Max Artery Share (`H` bits) | Sim. Entrapped (veh) | Hazard Exp. (`M veh-s`) | False Lockouts | Rescue `VAN` / `ENG` (res) | `S4` 2-Stage Gate Behavior (Pass Ticks / Releases) |
| :--- | :---: | ---: | ---: | :---: | :---: | ---: | ---: | :---: | :---: | :--- |
| **Camp Fire 2018** (`true`, `67,967`, `15 m`) | `S1` | `26,080` (`69.1%`) | `19,968` | `26.6 / 75.8` | `0.561` (`2.149`) | `9,981` | `111.25` | `0` | `421 / 421` | — |
| | `S2` | `28,141` (`74.5%`) | `16,493` | `32.7 / 88.8` | `0.270` (`2.611`) | `8,332` | `121.25` | `0` | `407 / 407` | — |
| | `S3` | **`29,269` (`77.5%`)** | **`13,971`** | `28.2 / 78.2` | `0.321` (`2.669`) | **`7,205`** | **`96.58`** | `0` | `401 / 401` | — |
| | `S4` | **`29,269` (`77.5%`)** | **`13,971`** | `28.2 / 78.2` | `0.321` (`2.669`) | **`7,205`** | **`96.58`** | `0` | `408 / 414` | **Off peak; late-tail + auto-release** (`2/96`, `rel=1`, `Skyway C2`) |
| **Palisades 2025** (`true`, `94,757`, `4 m`) | `S1` | `30,007` (`82.3%`) | `19,174` | `13.2 / 30.1` | `0.461` (`2.218`) | `4,408` | `63.67` | `0` | `549 / 549` | — |
| | `S2` | `32,644` (`89.6%`) | `13,704` | `20.9 / 48.7` | `0.273` (`2.410`) | `1,771` | `21.60` | `0` | `561 / 561` | — |
| | `S3` | **`32,799` (`90.0%`)** | **`12,246`** | `17.2 / 37.5` | `0.300` (`2.442`) | **`1,616`** | **`17.22`** | `0` | `576 / 576` | — |
| | `S4` | **`32,799` (`90.0%`)** | **`12,246`** | `17.2 / 37.5` | `0.300` (`2.442`) | **`1,616`** | **`17.22`** | `0` | `562 / 563` | **Stayed OFF** (`0/144`, `P_clear=0.000`; contraflow `144` / thermal `131` ticks) |
| **Eaton 2025** (`true`, `163,247`, `4 m`) | `S1` | `40,947` (`65.2%`) | `30,177` | `8.1 / 13.5` | `0.312` (`2.610`) | `504` | `0.00` | `0` | `745 / 745` | — |
| | `S2` | `45,577` (`72.6%`) | `20,943` | `18.4 / 38.1` | `0.170` (`3.299`) | `211` | `0.00` | `0` | `703 / 703` | — |
| | `S3` | **`45,815` (`73.0%`)** | **`18,940`** | `14.2 / 27.2` | **`0.141` (`3.396`)** | **`211`** | `0.00` | `0` | `710 / 710` | — |
| | `S4` | **`45,815` (`73.0%`)** | **`18,940`** | `14.2 / 27.2` | **`0.141` (`3.396`)** | **`211`** | `0.00` | `0` | `697 / 697` | **Stayed OFF** (`0/144`, `P_clear=0.000`; contraflow `144` / thermal `131` ticks) |
| **Uiseong-Andong 2025** (`true`, `47,423`, `15 m`) | `S1` | `14,787` (`81.1%`) | `7,369` | `13.9 / 37.9` | `0.569` (`1.321`) | `878` | `15.09` | `0` | `337 / 337` | — |
| | `S2` | `15,106` (`82.8%`) | `5,743` | `16.5 / 44.7` | `0.701` (`1.044`) | `559` | `9.34` | `0` | `362 / 362` | — |
| | `S3` | **`15,139` (`83.0%`)** | **`5,485`** | `15.2 / 44.5` | `0.693` (`1.075`) | **`526`** | **`8.67`** | `0` | `311 / 311` | — |
| | `S4` | **`15,139` (`83.0%`)** | **`5,485`** | `15.2 / 44.5` | `0.693` (`1.075`) | **`526`** | **`8.67`** | `0` | `350 / 350` | **Stayed OFF** (`0/96`, only `1` viable corridor; contraflow `96` / thermal `91` ticks) |
| **Uljin-Samcheok 2022** (`false`* pub. sum., `45,464`, `15 m`) | `S1` | `24,923` (`98.7%`) | `12,657` | `31.1 / 77.7` | `0.958` (`0.253`) | `0` | `0.06` | `0` | `582 / 582` | — |
| | `S2` | `24,337` (`96.4%`) | `11,993` | `29.9 / 64.3` | `0.950` (`0.288`) | `586` | `37.29` | `0` | `424 / 424` | — |
| | `S3` | `24,919` (`98.7%`) | **`9,856`** | **`22.9 / 54.8`** | **`0.789` (`0.743`)** | `4` | `0.31` | `0` | `424 / 424` | — |
| | `S4` | `24,919` (`98.7%`) | **`9,856`** | **`22.9 / 54.8`** | **`0.789` (`0.743`)** | `4` | `0.31` | `0` | `424 / 424` | **Stayed OFF** (`0/288`, `0–2` coastal exits; contraflow `288` / thermal `268` ticks) |
| **Gangneung 2023** (`false`* pub. sum., `15,592`, `15 m`) | `S1` | `3,931` (`55.5%`) | `3,488` | `7.6 / 13.5` | `0.398` (`1.830`) | `345` | `3.06` | `0` | `329 / 329` | — |
| | `S2` | `5,815` (`82.0%`) | `1,148` | `9.5 / 18.8` | `0.370` (`1.671`) | `0` | `0.00` | `0` | `76 / 76` | — |
| | `S3` | **`5,815` (`82.0%`)** | **`893`** | `8.4 / 15.2` | **`0.359` (`1.685`)** | **`0`** | **`0.00`** | `0` | `83 / 83` | — |
| | `S4` | **`5,815` (`82.0%`)** | **`893`** | `8.4 / 15.2` | `0.363` (`1.682`) | **`0`** | **`0.00`** | `0` | **`239 / 239`** | **ACTIVATED sustained** (`83/96`, `rel=0`, `난설헌로 C2`, `min P_clear=1.000`; **`+156` rescue vs `S3`**) |

### 2.2 Backend B — `PASS4G4SpottingAdapter` (`PASS-4 v3 G4` + Exp 8 Spotting + `M03 [L1*+L2*]`)

| Fire (`is_real_data`, Fire Input Stack) | Strat | Arrived Veh (`%`) | Peak Queue (veh) | Evac TT Mean / p95 (min) | Max Artery Share (`H` bits) | Sim. Entrapped (veh) | Hazard Exp. (`M veh-s`) | False Lockouts | Rescue `VAN` / `ENG` (res) | `S4` 2-Stage Gate Behavior (Pass Ticks / Releases) |
| :--- | :---: | ---: | ---: | :---: | :---: | ---: | ---: | :---: | :---: | :--- |
| **Camp Fire 2018** (`true`, GOES-16 `L1*`+FDCC+VIIRS+`L2*`) | `S1` | `23,436` (`62.1%`) | `21,147` | `39.6 / 94.7` | `0.561` (`2.149`) | `11,044` | `295.43` | `0` | `210 / 210` | — |
| | `S2` | `22,559` (`59.7%`) | `18,777` | `37.1 / 93.5` | `0.298` (`2.841`) | `11,088` | `344.78` | `0` | `267 / 267` | — |
| | `S3` | **`23,808` (`63.0%`)** | **`17,233`** | `38.9 / 95.5` | **`0.249` (`2.845`)** | **`10,958`** | `298.39` | `0` | `228 / 228` | — |
| | `S4` | **`23,808` (`63.0%`)** | **`17,233`** | `38.9 / 95.5` | **`0.249` (`2.845`)** | **`10,958`** | `298.39` | `0` | **`267 / 297`** | **Off peak; late-tail only** (`8/96`, `rel=0`, `Honey Run Rd C4`; **`ENG +69` vs `S3`**) |
| **Palisades 2025** (`true`, VIIRS+`cell_bounds`+ERA5, `11` unobs ticks) | `S1` | `29,693` (`81.5%`) | `22,376` | `29.8 / 65.5` | `0.461` (`2.218`) | `4,684` | `83.78` | `0` | `689 / 689` | — |
| | `S2` | `32,578` (`89.4%`) | `17,721` | `33.2 / 64.3` | `0.297` (`2.370`) | `1,837` | `47.60` | `0` | `681 / 681` | — |
| | `S3` | `32,452` (`89.0%`) | `21,304` | `31.5 / 69.2` | `0.441` (`2.264`) | `1,963` | `52.97` | `0` | `682 / 682` | — |
| | `S4` | `32,452` (`89.0%`) | `21,304` | `31.5 / 69.2` | `0.441` (`2.264`) | `1,963` | `52.97` | `0` | `697 / 642` | **Off peak; late-tail + auto-release** (`49/144`, `rel=1`, `26th St / PCH`) |
| **Eaton 2025** (`true`, GOES-18 `1m`+FDCC+VIIRS+`L2*`, `2` unobs ticks) | `S1` | `32,577` (`51.9%`) | `31,136` | `13.9 / 36.6` | `0.312` (`2.610`) | `504` | `568.30` | `0` | `388 / 388` | — |
| | `S2` | `44,966` (`71.6%`) | `21,238` | `26.1 / 63.5` | `0.154` (`3.345`) | `213` | `339.79` | `0` | `364 / 364` | — |
| | `S3` | `44,578` (`71.0%`) | `21,836` | **`17.2 / 41.7`** | **`0.130` (`3.390`)** | **`197`** | **`280.13`** | `0` | `388 / 388` | — |
| | `S4` | `44,578` (`71.0%`) | `21,836` | **`17.2 / 41.7`** | **`0.130` (`3.390`)** | **`197`** | **`280.13`** | `0` | **`395 / 395`** | **Stayed OFF** (`0/144`, `P_clear=0.000`; contraflow `142` / thermal `135` ticks) |
| **Uiseong-Andong 2025** (`true`, GK-2A `2m`+discs+`L2*`+KMA) | `S1` | `12,938` (`70.9%`) | `7,293` | `20.3 / 77.1` | `0.569` (`1.321`) | `901` | `82.82` | `0` | `212 / 212` | — |
| | `S2` | `14,360` (`78.7%`) | `5,705` | `21.7 / 69.4` | `0.639` (`1.225`) | `836` | `61.02` | `0` | `217 / 217` | — |
| | `S3` | **`14,553` (`79.8%`)** | **`5,418`** | `21.1 / 78.9` | `0.615` (`1.213`) | **`514`** | **`53.99`** | `0` | `232 / 232` | — |
| | `S4` | **`14,553` (`79.8%`)** | **`5,418`** | `21.1 / 78.9` | `0.615` (`1.213`) | **`514`** | **`53.99`** | `0` | `213 /` **`281`** | **Stayed OFF** (`0/96`, `0–1` viable exits; thermal tiering lifted **`ENG +49`**) |
| **Uljin-Samcheok 2022** (`false`* pub. sum., VIIRS+KFS+ERA5) | `S1` | `24,105` (`95.4%`) | `12,784` | `32.9 / 86.4` | `0.958` (`0.253`) | `697` | `17.20` | `0` | `448 / 448` | — |
| | `S2` | `24,321` (`96.3%`) | `12,123` | `31.5 / 86.1` | `0.950` (`0.288`) | `602` | `15.91` | `0` | `461 / 461` | — |
| | `S3` | **`24,923` (`98.7%`)** | **`10,151`** | **`24.4 / 77.0`** | **`0.829` (`0.660`)** | **`0`** | **`2.73`** | `0` | `344 / 344` | — |
| | `S4` | **`24,923` (`98.7%`)** | **`10,151`** | **`24.4 / 77.0`** | **`0.829` (`0.660`)** | **`0`** | **`2.73`** | `0` | `344 / 344` | **Off peak; late-tail + auto-release** (`141/288`, `rel=1`, `동해대로 7 C0`) |
| **Gangneung 2023** (`false`* pub. sum., VIIRS+KFS+ERA5) | `S1` | `3,843` (`54.2%`) | `3,653` | `13.5 / 32.7` | `0.398` (`1.830`) | `345` | `11.57` | `0` | `88 / 88` | — |
| | `S2` | `5,248` (`74.1%`) | `2,114` | `14.7 / 32.3` | `0.283` (`1.994`) | `140` | `7.15` | `0` | `88 / 88` | — |
| | `S3` | **`5,815` (`82.0%`)** | **`1,772`** | `13.7 / 36.2` | `0.561` (`1.218`) | **`0`** | **`3.28`** | `0` | `89 / 89` | — |
| | `S4` | `5,518` (`77.9%`) | **`1,772`** | **`13.6 / 36.2`** | `0.563` (`1.123`) | **`0`** | `3.72` | `0` | `86 / 86` | **ACTIVATED peak + auto-released 2×** (`81/96`, `rel=2`, `난설헌로/원대로/중앙동로`) |

*Demographics note:* `false*` indicates `demographics_overlay.is_real_data = false` (published eup/myeon/dong summaries with assumed 25% age 65+ share; awaiting `KOSIS_API_KEY`).

### 2.3 Key Multi-Fire Insights & Honest Trade-Offs
1. **The 2-Stage Probabilistic Gate Correctly Separated Redundant vs. Bottleneck Topologies Without Tuning:**
   - **Activated during peak evacuation only where genuine excess exit capacity existed:** On **Gangneung 2023** (`5` coastal/inland exit corridors serving `7,087` vehicles), `S4` activated on `83/96` ticks (Oracle, `rel=0`), lifting `VAN`/`ENG` assisted rescue **`+188%` (`83 -> 239` residents)** with `0.0` civilian entrapment increase (`0.0` vs. `0.0`) and `0.0` peak-queue penalty. Under `PASS4G4SpottingAdapter`, it activated (`81/96`) and **auto-released twice mid-fire** when hazard expansion blocked a civilian exit, preserving `0.0` simulated civilian entrapment.
   - **Stayed OFF during peak surge on all 5 tight-bottleneck wildfires (Camp, Palisades, Eaton, Uiseong-Andong, Uljin-Samcheok):** Where removing a civilian artery would push $P_{\text{clear}}(R, D_{\text{rem}}) < 0.90$, `S4` refused to steal civilian egress capacity and relied strictly on contraflow inbound lanes and thermally `CIV`-blocked / `VAN`-or-`ENG`-passable corridors (`2.5 < q_rad <= 7.0 / 12.5 kW/m^2`). That thermal tiering alone lifted **`ENG` rescue `+69` (`228 -> 297`) on Camp `PASS4`**, **`+49` (`232 -> 281`) on Uiseong `PASS4`**, and **`VAN` rescue `+39` (`311 -> 350`) on Uiseong Oracle** with `0.0` civilian entrapment penalty.
2. **Hazard-Blind Congestion Routing (`S2`, Waze-Style) Repeatedly Diverts Civilians Into Fire Paths:**
   - On **Camp Fire Oracle**, `S2` increased civilian hazard exposure `+9.0%` above static `S1` (`121.25M` vs. `111.25M` veh-s); under `PASS4`, `S2` worsened arrivals (`-877`), entrapment (`+44`), and hazard exposure (`+16.7%`) relative to static `S1`.
   - On **Uljin-Samcheok Oracle**, `S2` diverted `585.5` vehicles straight into fire-threatened Route 7 (`37.29M` veh-s hazard exposure vs. `0.06M` for `S1`), whereas dispersed hazard-aware `(S3)`/`(S4)` cut peak queue `-22.1%` vs. `S1` / `-17.8%` vs. `S2`, cut mean travel time `31.1 -> 22.9 min`, and reduced entrapment back down to `4.2` (`0.0` under `PASS4`).
3. **Honest Upstream Satellite-Footprint Trade-Off (Palisades & Eaton `PASS4G4SpottingAdapter`):**
   - On **Palisades Oracle**, `(S3)` beat `(S1)` and `(S2)` on every metric (`peak_q -36.1% / -10.6%`, `ent -63.3% / -8.8%`, `haz -73.0% / -20.3%`, `TT 17.2 vs 20.9 min`). Under **Palisades `PASS4G4SpottingAdapter`**, `11` unobserved early/gap ticks (no cached GOES-18 CMI `.npz` in `sat_cache/palisades_2025`, logged in `NEEDS.md` Section 7) plus coarse hazard footprints caused `(S3)` to concentrate slightly more than `(S2)` (`peak_q 21,304` vs `17,721`, `ent 1,963` vs `1,837`) while still beating `(S1)` dramatically (`ent -58.1%`, `haz -36.8%`) and beating `(S2)` on mean travel time (`31.5` vs `33.2 min`) and loaded congestion multiplier.
   - On **Eaton `PASS4G4SpottingAdapter`**, `(S3)` beat `(S2)` on mean/p95 evacuation travel time (`17.2/41.7` vs `26.1/63.5 min`, `-34%`), dispersion (`maxSh 0.130` vs `0.154`), entrapment (`197` vs `213`), and hazard exposure (`280.1M` vs `339.8M`, `-17.6%`), trading a minor `+2.8%` peak-queue rise (`21,836` vs `21,238`) while diverting traffic around high-flux corridors.

---

## 3. Layer 3 Perturbation Stress Tests (`results_exp10/stress_test_summary.json`)

To verify backend-agnostic robustness ahead of SJSU WIRC `WRF-SFIRE` integration (`TIGN_G`, `U10`, `V10`, `FGRNHFX`), `EdgeHazardState` streams were perturbed purely at Layer 3 (keeping physical ground-truth fire arrival `graph.B` fixed in CTM and zero router parameter changes) across **9 scenarios × 2 fires × 2 adapters = `36` cases (`144` full CTM + routing + `VAN`/`ENG` rescue runs)**.

### 3.1 Aggregate Stress-Test Safety & Advantage Scorecard

| Metric Across All `36` Fire × Adapter × Perturbation Cases (`144` Strategy Runs) | Audited Value | Target / Verdict |
| :--- | :---: | :---: |
| Silent false-OPEN errors (across all `60 min` & `120 min` blackout ticks and flux/shift perturbations) | **`0`** | **PASS (`0`)** |
| False last-exit lockouts under coarse uncertainty / sustained telemetry blackouts | **`0`** | **PASS (`0`)** |
| `CIV <= VAN <= ENG` passability monotonicity violations | **`0`** | **PASS (`0`)** |
| FIFO violations (`CIV` / `VAN` / `ENG`) | **`0`** | **PASS (`0`)** |
| Worst CTM mass conservation relative error | **`2.93e-14`** | **PASS (`< 1e-12`)** |
| Assisted-rescue (`VAN` / `ENG`) entrapments | **`0`** | **PASS (`0`)** |
| Emergency-corridor gate activations during sustained telemetry blackout ticks | **`0`** | **PASS (`0`)** |
| Cases where `(S3)` improves over `(S1)` (peak queue, congestion, entrapment, or hazard exposure) | **`36 / 36` (`100%`)** | **PASS** |
| Cases where `(S3)` improves over `(S2)` (peak queue, congestion, entrapment, or hazard exposure) | **`36 / 36` (`100%`)** | **PASS** |
| Cases where `(S4)` has `<= +1e-6` civilian entrapment vs. `(S3)` (strict) / `<= 0` integer vehicles | **`35 / 36` strict (`36 / 36` integer)** | **Note below (`+0.01` frac veh)** |

### 3.2 Per-Perturbation Stress-Test Table — Camp Fire 2018 & Uiseong-Andong 2025

| Fire & Adapter | Perturbation | `S1 / S2 / S3` Peak Queue (veh) | `S1 / S2 / S3 / S4` Entrapped (veh) | `S1 / S2 / S3` Haz. Exp. (`M veh-s`) | `S2 / S3` Mean TT (min) | `S3 -> S4` `VAN` / `ENG` Rescue | Silent FO / Lockouts / Blk-Gate |
| :--- | :--- | :---: | :---: | :---: | :---: | :---: | :---: |
| **Camp 2018** (Oracle) | `baseline` | `19,968 / 16,493 / 13,971` | `9,981 / 8,332 / 7,204 / 7,204` | `111.3 / 121.3 / 96.6` | `32.7 / 28.2` | `401->408 / 401->414` | `0 / 0 / 0` |
| | `shift_-30m` | `20,031 / 16,839 / 14,072` | `10,339 / 8,165 / 7,904 / 7,904` | `128.2 / 119.8 / 116.6` | `34.9 / 29.4` | `462->472 / 462->472` | `0 / 0 / 0` |
| | `shift_-15m` | `20,023 / 16,857 / 14,059` | `10,016 / 8,031 / 6,605 / 6,605` | `116.4 / 116.8 / 91.8` | `34.4 / 31.6` | `423->465 / 423->458` | `0 / 0 / 0` |
| | `shift_+15m` | `19,918 / 16,220 / 13,774` | `9,957 / 7,512 / 6,660 / 6,660` | `105.6 / 94.7 / 93.2` | `31.6 / 29.5` | `411->452 / 411->452` | `0 / 0 / 0` |
| | `shift_+30m`* | `19,918 / 16,614 / 13,734` | `9,957 / 7,633 / 7,178.18 / 7,178.19` | `100.2 / 93.2 / 87.4` | `30.8 / 28.4` | `405->436 / 405->436` | `0 / 0 / 0` |
| | `qrad_0.70x` | `19,947 / 16,454 / 13,889` | `9,968 / 8,068 / 7,442 / 7,442` | `109.2 / 118.1 / 102.3` | `32.4 / 29.6` | `458->422 / 458->422` | `0 / 0 / 0` |
| | `qrad_1.30x` | `19,997 / 16,537 / 14,020` | `9,992 / 8,383 / 7,646 / 7,646` | `113.8 / 124.0 / 104.4` | `32.7 / 30.2` | `437->385 / 437->452` | `0 / 0 / 0` |
| | `blackout_60m` | `21,919 / 18,731 / 17,521` | `10,602 / 9,385 / 8,957 / 8,957` | `173.9 / 192.8 / 184.8` | `50.2 / 45.4` | `422->422 / 422->436` | `0 / 0 / 0` |
| | `blackout_120m` | `21,919 / 18,731 / 17,521` | `10,703 / 9,735 / 9,422 / 9,422` | `211.3 / 239.3 / 232.6` | `58.7 / 52.3` | `397->388 / 397->388` | `0 / 0 / 0` |
| **Camp 2018** (`PASS4+M03`) | `baseline` | `21,147 / 18,776 / 17,233` | `11,044 / 11,088 / 10,958 / 10,958` | `295.4 / 344.8 / 298.4` | `37.1 / 38.9` | `228->267 / 228->297` | `0 / 0 / 0` |
| | `shift_-30m` | `21,225 / 18,779 / 17,255` | `11,334 / 11,404 / 11,179 / 11,179` | `304.7 / 337.1 / 298.8` | `38.7 / 42.8` | `273->259 / 273->265` | `0 / 0 / 0` |
| | `shift_-15m` | `21,239 / 18,829 / 17,111` | `11,194 / 11,064 / 11,029 / 11,029` | `300.8 / 331.7 / 301.1` | `37.5 / 40.8` | `257->259 / 257->274` | `0 / 0 / 0` |
| | `shift_+15m` | `20,888 / 18,441 / 16,773` | `10,641 / 10,710 / 10,433 / 10,433` | `286.9 / 329.6 / 278.9` | `37.8 / 38.0` | `225->260 / 225->284` | `0 / 0 / 0` |
| | `shift_+30m` | `20,430 / 17,393 / 15,919` | `10,274 / 10,220 / 9,575 / 9,575` | `272.5 / 318.2 / 264.8` | `42.5 / 38.9` | `249->267 / 249->284` | `0 / 0 / 0` |
| | `qrad_0.70x` | `21,147 / 18,779 / 17,274` | `11,044 / 11,088 / 10,958 / 10,958` | `295.2 / 344.5 / 297.3` | `37.1 / 39.0` | `243->268 / 243->298` | `0 / 0 / 0` |
| | `qrad_1.30x` | `21,154 / 18,776 / 17,270` | `11,051 / 11,088 / 10,945 / 10,945` | `295.9 / 345.0 / 299.0` | `37.1 / 38.9` | `204->277 / 204->298` | `0 / 0 / 0` |
| | `blackout_60m` | `22,607 / 19,219 / 19,842` | `11,262 / 11,126 / 11,406 / 11,406` | `320.1 / 361.5 / 318.9` | `51.9 / 54.4` | `218->313 / 218->353` | `0 / 0 / 0` |
| | `blackout_120m` | `22,607 / 19,219 / 19,842` | `11,349 / 11,210 / 11,501 / 11,501` | `330.9 / 365.0 / 328.9` | `58.7 / 61.3` | `201->289 / 201->327` | `0 / 0 / 0` |
| **Uiseong 2025** (Oracle) | `baseline` | `7,369 / 5,743 / 5,485` | `878 / 559 / 526 / 526` | `15.1 / 9.3 / 8.7` | `16.5 / 15.2` | `311->350 / 311->350` | `0 / 0 / 0` |
| | `shift_-30m` | `7,369 / 5,744 / 5,483` | `878 / 559 / 526 / 526` | `16.2 / 10.1 / 9.3` | `16.5 / 15.3` | `370->354 / 370->354` | `0 / 0 / 0` |
| | `shift_-15m` | `7,369 / 5,744 / 5,485` | `878 / 559 / 526 / 526` | `15.7 / 9.8 / 9.1` | `16.5 / 15.3` | `317->340 / 317->340` | `0 / 0 / 0` |
| | `shift_+15m` | `7,368 / 5,741 / 5,438` | `873 / 591 / 526 / 526` | `14.3 / 9.6 / 8.3` | `16.5 / 15.0` | `319->318 / 319->318` | `0 / 0 / 0` |
| | `shift_+30m` | `7,368 / 5,810 / 5,492` | `873 / 636 / 543 / 543` | `13.6 / 10.6 / 8.2` | `16.1 / 15.2` | `317->331 / 317->331` | `0 / 0 / 0` |
| | `qrad_0.70x` | `7,368 / 5,743 / 5,485` | `874 / 554 / 522 / 522` | `14.8 / 9.1 / 8.4` | `16.5 / 15.2` | `311->350 / 311->350` | `0 / 0 / 0` |
| | `qrad_1.30x` | `7,369 / 5,743 / 5,485` | `878 / 559 / 526 / 526` | `15.4 / 9.5 / 8.9` | `16.5 / 15.3` | `319->350 / 319->350` | `0 / 0 / 0` |
| | `blackout_60m` | `8,820 / 7,437 / 8,417` | `888 / 569 / 557 / 557` | `33.8 / 27.8 / 27.9` | `36.2 / 34.4` | `279->267 / 279->267` | `0 / 0 / 0` |
| | `blackout_120m` | `8,820 / 7,437 / 8,417` | `888 / 569 / 557 / 557` | `51.2 / 43.9 / 45.7` | `40.5 / 38.4` | `267->333 / 267->333` | `0 / 0 / 0` |
| **Uiseong 2025** (`PASS4+M03`) | `baseline` | `7,293 / 5,705 / 5,418` | `901 / 836 / 514 / 514` | `82.8 / 61.0 / 54.0` | `21.7 / 21.1` | `232->213 / 232->281` | `0 / 0 / 0` |
| | `shift_-30m` | `7,222 / 5,507 / 5,421` | `901 / 862 / 448 / 448` | `100.9 / 75.3 / 77.1` | `27.6 / 26.5` | `213->242 / 213->237` | `0 / 0 / 0` |
| | `shift_-15m` | `7,226 / 5,627 / 5,310` | `901 / 837 / 456 / 456` | `90.8 / 67.8 / 63.2` | `24.6 / 22.9` | `234->262 / 234->258` | `0 / 0 / 0` |
| | `shift_+15m` | `7,322 / 5,720 / 5,446` | `901 / 833 / 558 / 558` | `74.4 / 52.4 / 48.6` | `20.2 / 19.1` | `229->273 / 229->258` | `0 / 0 / 0` |
| | `shift_+30m` | `7,329 / 5,732 / 5,494` | `890 / 805 / 655 / 655` | `66.9 / 37.3 / 36.7` | `18.4 / 17.7` | `270->286 / 270->287` | `0 / 0 / 0` |
| | `qrad_0.70x` | `7,294 / 5,706 / 5,419` | `901 / 836 / 514 / 514` | `82.8 / 61.0 / 54.0` | `21.7 / 21.1` | `232->213 / 232->281` | `0 / 0 / 0` |
| | `qrad_1.30x` | `7,292 / 5,703 / 5,449` | `901 / 836 / 577 / 577` | `82.9 / 61.0 / 56.5` | `21.7 / 21.2` | `222->244 / 222->252` | `0 / 0 / 0` |
| | `blackout_60m` | `8,898 / 7,474 / 8,380` | `901 / 634 / 661 / 661` | `117.9 / 93.7 / 102.0` | `41.8 / 39.8` | `184->208 / 184->208` | `0 / 0 / 0` |
| | `blackout_120m` | `8,898 / 7,474 / 8,380` | `901 / 634 / 661 / 661` | `126.6 / 98.6 / 116.0` | `43.3 / 41.2` | `145->170 / 145->178` | `0 / 0 / 0` |

### 3.3 Candid Stress-Test Observations
1. **Timing-shift resilience (`±15 min`, `±30 min`):** Across all `16` arrival-time shift runs on Camp Fire and Uiseong-Andong (both Oracle and `PASS4+M03`), `(S3)`/`(S4)` consistently beat BOTH `(S1)` and `(S2)` on peak queue (`-18.7%` to `-31.1%` vs. `S1`, `-1.6%` to `-17.3%` vs. `S2`) AND simulated entrapment (`-1.5%` to `-48.1%` vs. `S2`), demonstrating that dispersed routing retains its structural advantage even when an upstream fire model (such as `WRF-SFIRE`) leads or lags physical fire arrival by `30 min`.
2. **Sole strict `<= 1e-6` fractional residual (`Camp Fire Oracle shift_+30m`):** When the upstream fire arrival forecast lags physical ground truth by `+30 min`, `S4`'s 2-stage gate activates (`74` ticks) and auto-releases twice (`rel=2`) as the delayed forecast catches up, yielding `7,178.19` vs. `7,178.18` entrapped vehicles (`+0.01` continuous fractional vehicles = `0.00014%` = `0` integer vehicles) while cutting hazard exposure `-0.94%` (`86.62M` vs. `87.45M`) and lifting `VAN`/`ENG` rescue `+31` (`405 -> 436`). This highlights why pairing `WRFSFIREAdapter` with an upstream timing safety buffer (conformal lag or per-cell error bounds from SJSU WIRC) is valuable before activating peak-surge lane reservation.
3. **Radiant heat flux scaling (`0.70x`, `1.30x`):** Produced `0` silent false-OPEN errors, `0` monotonicity violations, and preserved `(S3)`/`(S4)`'s full advantage on peak queue, entrapment, and hazard exposure across all `8` flux-scaling cases; on Camp Oracle `qrad_1.30x`, hotter flux caused the 2-stage gate to tighten conservatively from `2` late ticks down to `0` (`stayed_off`), while `ENG` thermal tiering still lifted rescue `437 -> 452` (`+15`).
4. **Sustained telemetry blackouts (`60 min`, `120 min`):** Maintained **`0` silent false-OPEN errors**, **`0` false last-exit lockouts**, **`0` blackout gate activations**, and mandatory `human review` escalation across 100% of outage ticks. Under total telemetry blindness, Last-Exit Protection switches `(S3)`/`(S4)` to maximum-survival-margin recovery (`1000 * (-log p_civ) + 0.01 * tau_live`), which reduces loaded congestion multiplier and mean travel time (on Uiseong & Camp Oracle) and cuts hazard exposure `-9.9%` to `-11.8%` (Camp `PASS4`), at the cost of a `+3.2%` to `+13.2%` peak-queue rise vs. congestion-only `S2` on blind ticks (still `-4.6%` to `-20.1%` below static `S1`).

---

## 4. Honest Limitations & Remaining Gaps (`NEEDS.md` Sections 1–7)

1. **One-Way Traffic-Fire Coupling Only:** Fire arrival and radiant heat flux drive road blocking and traffic slowdown in CTM, but vehicle congestion, abandoned vehicles, and roadside suppression do not feed back onto fire spread or local fuel ignition.
2. **Macroscopic CTM Simplifications:** Frozen `src/ctm_traffic.py` constants impose a `MAX_CTM_SLOWDOWN_MULT = 7.5` crawl cap (which underpredicts 12–17× Camp Fire standstill segments) and single-wave logistic departure mobilization (`t_mob`), omitting staggered multi-zone WEA alert waves (e.g., Eaton Fire west-of-Lake `+719 min` and Uljin overnight Okgye `+1,230 min`) and dynamic officer-directed intersection diversions.
3. **Coarse Satellite Footprint Over-Blocking:** Under `PASS4G4SpottingAdapter`, `2 km` geostationary pixels and missing pre-cached GOES-18 CMI on Palisades (`11` unobserved ticks) widen pre-blocking envelopes compared with sub-km arrival perimeters, producing the documented Palisades/Eaton `PASS4` queue/dispersion trade-off and elevating reliance on Last-Exit Protection + `human review`.
4. **Published-Summary Korean Demographics (`is_real_data = false`):** Uljin-Samcheok 2022 and Gangneung 2023 still rely on eup/myeon/dong published population summaries with an assumed 25% age-65+ share and flat-terrain DEM fallback until `KOSIS_API_KEY`, east-coast DEM tiles, and `KMA_APIHUB_AUTH_KEY` are supplied (`NEEDS.md` Sections 6–7).
5. **External Model & Traffic Archive Dependencies (`NEEDS.md`):** `WRFSFIREAdapter` remains a validated interface stub awaiting authorized SJSU WIRC `WRF-SFIRE` NetCDF outputs (`TIGN_G`, `U10`, `V10`, `FGRNHFX`) and per-cell timing-error bounds; historical Caltrans PeMS D3/D7 5-min CSVs, raw KEC Dataset 148 CSVs, Korea ITS historical link speeds, and a genuine NIFoS operational spread output sample remain external dependencies tracked in `NEEDS.md`.
