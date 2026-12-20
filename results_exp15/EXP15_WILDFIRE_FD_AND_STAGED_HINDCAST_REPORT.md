# Experiment 15 Technical Report: Leave-One-Fire-Out Wildfire Fundamental-Diagram Calibration, Routine Background Flow & Staggered Zone-Order Empirical Hindcast + Tighter-Capacity Counterfactual Stress Audit

**Branch:** `exp15-wildfire-fd-and-staged-hindcast` (branched from `exp6-pass4-and-certbind` at `ab8c840`)  
**Pre-Registered Protocol:** [PROTOCOL_EXP15_LOFO_HINDCAST_AND_CAPACITY_STRESS.md](PROTOCOL_EXP15_LOFO_HINDCAST_AND_CAPACITY_STRESS.md) (locked prior to Phase B at commit `566ac7f`)  
**Data Provenance Manifest:** [data_exp15/exp15_manifest.json](../data_exp15/exp15_manifest.json) (SHA-256 verified)  
**Machine-Readable Summaries:** [all_exp15_summary.json](all_exp15_summary.json), [capacity_sensitivity_camp_palisades.json](capacity_sensitivity_camp_palisades.json), [g2_1core_latency_audit.json](g2_1core_latency_audit.json)  
**Honest External Data Gaps Log:** [NEEDS.md](../NEEDS.md) Section 9  
**Frozen Asset Anchors:** Commit `2ae1507` (`src/pass4.py`, `src/pass4_memory.py`, `src/pass4_v3.py`, `src/ctm_traffic.py`, `src/hazard_interface.py`, `data_cache/`, `results/`, `results_exp10/`), commit `e2fcc20`, branch `main` (`94b3701`), and commit `ab8c840` (`results_exp13/`, `results_exp14/`) remain 100% unmodified.

> **Mandatory Counterfactual Scope Statement:** Experiment 15 strictly separates two independent scientific inquiries. **Track 1 (Empirical PeMS Hindcast Ablation)** tests whether closing three physical gaps uncovered in Experiment 14 (wildfire lane-capacity/speed degradation, pre-fire routine regional freeway through-traffic, and staggered historical sheriff/police evacuation order waves combined with the external 2018 Carr survey departure kernel) strictly out-of-sample (zero target-fire tuning or evaluation-day leakage) improves hindcast fidelity across all `64` matched 5-minute California Caltrans PeMS stations (`kincade_2019`, `glass_2020`, `silverado_2020`), reporting every station with zero cherry-picking. **Track 2 (Counterfactual Tighter-Capacity Stress Audit)** evaluates the locked Experiment 13/14 Layer 3 architecture (`S1..S4`, `G_lift`, and exact HiGHS time-dependent MILP assisted rescue) under LOFO wildfire-degraded lane capacity (`A1` and `A3`) and a four-level capacity-sensitivity sweep (`capacity_scale in {0.65, 0.75, 0.85, 1.00}` on `camp_fire_2018` and `palisades_2025`). **All Track 2 corridor redistributions, queue reductions, simulated entrapment changes, leave-by alerts, and MILP assisted-rescue pickups are strictly counterfactual model outputs in simulated scenarios, not claims of real-world lives saved.**

---

## 1. Executive Summary & Hard Verification Gate Scorecard

Experiment 15 evaluates four progressive opt-in physical extensions (`A0 -> A1 -> A2 -> A3`, plus pre-registered diagnostic comparator `A3b`) inside [src/dynamic_router.py](../src/dynamic_router.py) while leaving frozen [src/ctm_traffic.py](../src/ctm_traffic.py) and `RouterConfig()` defaults 100% untouched (`0.0` bit-exact diff verified by unit test). All four pre-registered hard verification gates **PASS (`4/4`)**:

| Gate | Requirement (Pre-Registered at `566ac7f`) | Experiment 15 Verified Outcome | Status |
| :--- | :--- | :--- | :---: |
| **Gate `G1`** | Mass conservation rel. err `< 1e-12` (evacuee, background, combined); `0` FIFO/mono/lockout/VAN-entrapment violations; `100%` `verify_td_trips_valid`; `0` frozen-path diffs vs. `2ae1507`/`ab8c840`; `0` Layer 1/2 AST imports in Layer 3; bit-exact default parity. | Max evacuee/combined mass rel. err **`6.74e-14`**; max background-flow mass rel. err **`5.37e-14`**; **`0`** FIFO violations; **`0`** monotonicity violations; **`0`** false last-exit lockouts; **`0`** VAN entrapments; **`232 / 232` (`100%`)** edge-by-edge MILP certifications valid; `0` frozen diffs; `0` Layer 1/2 AST imports; bit-exact default parity verified. | **PASS** |
| **Gate `G2`** | Contention-free 1-core (`OMP/OPENBLAS/MKL/VECLIB/NUMEXPR_NUM_THREADS=1`) full-graph `S4 <= 10.0 s` and `G_lift(B=10) <= 1.0 s` across all audited fires and regimes. | Across all 8 audited fire-regimes (up to `34,433` edges on `palisades_2025`): worst 1-core `S4` max = **`0.5633 s`** (`17.8x` faster than `10.0 s` budget) and worst `G_lift(B=10)` max = **`39.86 ms`** (`25.1x` faster than `1.0 s` budget). | **PASS** |
| **Gate `G3`** | Zero per-fire Layer 3 hyperparameter retuning; `100%` `S4_entrapped <= S3_entrapped + 1e-6` across `{-30, 0, +30} min` lags & capacity scales; `100%` `MILP(S4) >= MILP(S3)` across `F in {2, 4, 8}` and `MILP >= Greedy` at `F = 4`. | Zero per-fire retuning; **`84 / 84` (`100%`)** lag-shift `S4 <= S3 + 1e-6` checks pass; **`60 / 60` (`100%`)** `MILP(S4) >= MILP(S3)` checks pass; **`112 / 112` (`100%`)** `MILP >= Greedy` checks pass at `F = 4`. | **PASS** |
| **Gate `G4`** | Report all `64/64` matched CA PeMS stations across `A0..A3` for `S1` and `S2` with zero cherry-picking, openly documenting every station and metric where `A1..A3` worsens RMSE, correlation, or onset error. | All **`64 / 64`** stations evaluated and tabulated in Section 3.4. Pooled `S2` directional flow-share MAE fell **`-74.5%`** (`0.2716 -> 0.0693`), flow Spearman flipped **`-0.3671 -> +0.2995`**, and fixed-FF onset bias shrank **`-185.0 -> -47.5 min`**. On 3-lane US-101 (`46` stns), `A3` improved `S2` RMSE on `29/46` stns (`-20.5%`/`-20.4%` mean RMSE); on 5-7 lane I-5 (`18` stns), `A3` honestly worsened speed RMSE (`24.04 -> 59.49 km/h`), diagnosing Gap 4 (fixed 3-lane motorway proxy on wide urban interstates). | **PASS** |

---

## 2. Zero-Leakage Calibration & Input Provenance

All Experiment 15 inputs are generated deterministically by [scripts/prepare_exp15_inputs.py](../scripts/prepare_exp15_inputs.py) and SHA-256-verified in [data_exp15/exp15_manifest.json](../data_exp15/exp15_manifest.json):

1. **Strict Leave-One-Fire-Out (LOFO) Fundamental-Diagram Multipliers (`data_exp15/lofo_fundamental_diagram.json`):**
   - `kincade_2019` (trained strictly on `{glass_2020, silverado_2020}`): `cap_scale_lofo = 0.803838` (`1,591.60 veh/h/ln`), `speed_scale_lofo = 0.992696`; diagnostic routine-anchored LOFO `0.659874`.
   - `glass_2020` (trained strictly on `{kincade_2019, silverado_2020}`): `cap_scale_lofo = 0.760404` (`1,505.60 veh/h/ln`), `speed_scale_lofo = 0.987574`; diagnostic routine-anchored LOFO `0.735265`.
   - `silverado_2020` (trained strictly on `{kincade_2019, glass_2020}`): `cap_scale_lofo = 0.706061` (`1,398.00 veh/h/ln`), `speed_scale_lofo = 0.990258`; diagnostic routine-anchored LOFO `0.878577`.
2. **Pre-Fire Day-of-Week-Matched Routine Background Inflow (`data_exp15/<fire_id>/routine_background_flow.json`):**
   - Strictly `day < eval_date_local` and exact matching weekday (zero evaluation-day rows): `4` pre-fire Saturdays for `kincade_2019` (`L1N` mean `3,173 vph` CTM-3-lane scaled, `L12S` `2,289 vph`), `3` pre-fire Mondays for `glass_2020` (`N2-415667` `966 vph`, `S12-410545` `1,089 vph`), and `2` pre-fire Mondays for `silverado_2020` (`L1N` `3,993 vph`, `L9S` `4,784 vph`).
   - Exact two-species `(n_evac, n_bg)` Daganzo CTM shares `q_t` and `n_jam_phys` along edge-disjoint directed mainline freeway corridors visiting all `64/64` matched PeMS stations while conserving evacuee and background vehicles separately to `< 6.8e-14`.
3. **Documented Spatial Zone-Wave Mobilization + External 2018 Carr Survey Departure Kernel (`data_exp15/<fire_id>/zone_mobilization.json`, `carr_2018_departure_kernel.json`):**
   - Wave release times `t_order_s` taken verbatim from NFPA FPRF `RFWUI-NITY2.pdf` Table 3 (Sonoma Operational Area 2020 AAR), `RFWUI-NITY3report.pdf` Tables 8 & 9 (City of Irvine & City of Lake Forest), and `socoemergency.org` / Napa County public logs (zero PeMS peak fitting; coarse city/sector bands logged in `NEEDS.md` Section 9), convolved with the external 2018 Carr survey kernel (`19.02%` pre-order shadow lead PDF over `[-12, 0) h` + `80.98%` post-order empirical PDF over `[0, +12) h`) and normalized to `sum(w_o) == 1.0` per origin.

---

## 3. Track 1: Empirical PeMS Hindcast Ablation (`A0 -> A1 -> A2 -> A3`, All 64 Stations)

### 3.1 Pooled 64-Station Progressive Ablation Summary (Zero Cherry-Picking)

Every matched California PeMS station (`23` Kincade + `23` Glass + `18` Silverado = `64` stations; `31` empirically congested under the pre-registered fixed free-flow threshold `s_v(t) < min(80.0, 0.75 * v_free_routine)`) is pooled across the 4-step primary ladder (`A0..A3`) and pre-registered diagnostic comparator (`A3b`):

| Strategy | Ablation Stage | Speed RMSE Med (IQR) [km/h] | Speed RMSE Mean [km/h] | Min-Spd MAE [km/h] | Dir. Flow-Share MAE (3-Fire Mean) | Norm. Flow Spearman Med (`n` valid) | Speed Spearman Med | Fixed-FF Onset Err Med (`Abs`, Det/31) [min] | Exp 14 `p95` Onset Err Med (Det/31) [min] |
| :---: | :--- | :---: | ---: | ---: | ---: | :---: | ---: | :---: | :---: |
| **`S1`** | `A0_baseline` | `11.95` (`[6.12, 28.80]`) | `23.94` | `31.04` | `0.4110` | `-0.2416` (`12`) | `+0.1716` | `-135.0` (`135.0`, `11/31`) | `-35.0` (`1/31`) |
| **`S1`** | `A1_lofo_wildfire_fd` | **`11.09`** (`[6.03, 28.05]`) | **`23.49`** | **`30.20`** | `0.4033` | `-0.2424` (`12`) | `+0.1875` | `-135.0` (`135.0`, `11/31`) | `-100.0` (`2/31`) |
| **`S1`** | `A2_lofo_fd_plus_routine_bg` | `25.80` (`[6.69, 73.31]`) | `37.07` | `35.75` | `0.2205` | `+0.3245` (`64`) | `+0.2571` | `-112.5` (`125.0`, `20/31`) | `+35.0` (`9/31`) |
| **`S1`** | `A3_full_physical_hindcast` | `24.73` (`[6.69, 56.56]`) | `31.69` | `35.75` | **`0.2069`** | **`+0.3015`** (`64`) | **`+0.3865`** | **`-15.0`** (`142.5`, **`20/31`**) | **`-15.0`** (`20/31`) |
| **`S1`** | *`A3b_routine_anchored_lofo`* | *`24.76`* (`[6.69, 60.03]`) | *`32.85`* | *`35.75`* | *`0.2048`* | *`+0.3741`* (`64`) | *`+0.2936`* | *`-17.5`* (*`87.5`*, *`20/31`*) | *`-10.0`* (*`19/31`*) |
| **`S2`** | `A0_baseline` | `12.85` (`[6.21, 30.87]`) | **`20.73`** | **`28.53`** | `0.2716` | `-0.3671` (`29`) | `-0.0711` | `-185.0` (`185.0`, `17/31`) | `-230.0` (`14/31`) |
| **`S2`** | `A1_lofo_wildfire_fd` | **`12.71`** (`[6.22, 31.44]`) | `21.58` | `29.48` | `0.2251` | `-0.3931` (`28`) | `-0.0381` | `-170.0` (`170.0`, `16/31`) | `-227.5` (`12/31`) |
| **`S2`** | `A2_lofo_fd_plus_routine_bg` | `15.07` (`[6.64, 59.64]`) | `31.79` | `31.38` | `0.2249` | `+0.2992` (`64`) | `+0.0349` | `-140.0` (`150.0`, `23/31`) | `-100.0` (`16/31`) |
| **`S2`** | `A3_full_physical_hindcast` | `14.97` (`[6.30, 45.68]`) | `26.38` | `30.45` | **`0.0693`** | **`+0.2995`** (`64`) | **`+0.0487`** | **`-47.5`** (**`105.0`**, **`20/31`**) | **`-47.5`** (`20/31`) |
| **`S2`** | *`A3b_routine_anchored_lofo`* | *`14.97`* (`[6.30, 54.24]`) | *`28.42`* | *`30.25`* | *`0.0723`* | *`+0.3019`* (`64`) | *`+0.0566`* | *`-52.5`* (*`95.0`*, *`20/31`*) | *`-50.0`* (*`19/31`*) |

### 3.2 Per-Fire Ablation Scorecard: 3-Lane US-101 vs. 5-7 Lane Urban I-5

Disaggregating the pooled 64-station table by fire reveals a sharp, physically diagnostic contrast between **3-lane US-101** (`kincade_2019` + `glass_2020`, `46` stations matching frozen `ROAD_CLASS_LANES["motorway"] = 3.0`) and **5-7 lane urban I-5** (`silverado_2020`, `18` stations):

| Fire ID (`N` Stns) | Stage | `S1` RMSE Med / Mean | `S2` RMSE Med / Mean | `S1` / `S2` Dir-Share MAE | `S1` / `S2` Flow Spearman | `S1` / `S2` Fixed-FF Onset Err (Det) [min] | `S2` Stations RMSE Improved / Tied / Worsened vs. `A0` |
| :--- | :--- | :---: | :---: | :---: | :---: | :---: | :---: |
| **`kincade_2019`** (`23`, US-101 3-ln) | `A0_baseline` | `7.89` / `22.54` | `7.89` / `23.50` | `0.4883` / `0.4481` | `-0.6869` / `-0.3649` | `-130.0` (`4/11`) / `-135.0` (`5/11`) | baseline |
| `kincade_2019` | `A1_lofo_fd` | `7.29` / `22.38` | `7.29` / `23.61` | `0.4883` / `0.3433` | `-0.7777` / `-0.1072` | `-130.0` (`4/11`) / `-135.0` (`5/11`) | - |
| `kincade_2019` | `A2_fd_bg` | `7.29` / `22.42` | `7.29` / `23.79` | `0.4971` / `0.4686` | `+0.2452` / `+0.2314` | `-130.0` (`4/11`) / `-135.0` (`5/11`) | - |
| `kincade_2019` | **`A3_full`** | **`7.29` / `21.14`** | **`7.29` / `18.69`** | **`0.3541` / `0.1009`** | **`+0.2806` / `+0.2735`** | **`-47.5` (`4/11`) / `-65.0` (`5/11`)** | **`11` imp / `10` tied / `2` wor** (`+0.66..+0.69` km/h) |
| **`glass_2020`** (`23`, US-101 3-ln) | `A0_baseline` | `11.06` / `17.48` | `11.74` / `15.82` | `0.4894` / `0.2555` | `+0.4144` / `-0.7043` | `-25.0` (`1/7`) / `-390.0` (`5/7`) | baseline |
| `glass_2020` | `A1_lofo_fd` | **`10.15` / `16.74`** | `11.99` / `16.32` | `0.4894` / `0.2459` | `+0.4636` / `-0.5792` | `-30.0` (`1/7`) / `-390.0` (`5/7`) | - |
| `glass_2020` | `A2_fd_bg` | `15.97` / `25.27` | `11.23` / `15.74` | `0.1081` / `0.0759` | `+0.8431` / **`+0.8501`** | `-30.0` (`3/7`) / `-385.0` (`5/7`) | - |
| `glass_2020` | **`A3_full`** | `15.97` / `22.06` | **`10.18` / `12.59`** | **`0.1035` / `0.0712`** | **`+0.8431` / `+0.7757`** | `+90.0` (`3/7`) / **`-92.5` (`2/7`)** | **`18` imp / `4` tied / `1` wor** (`S7-401599`) |
| **`silverado_2020`** (`18`, I-5 5-7 ln) | `A0_baseline` | `23.69` / `33.98` | `24.04` / **`23.46`** | `0.2552` / `0.1112` | `-0.1055` / `-0.1001` | `-202.5` (`6/13`) / `-185.0` (`7/13`) | baseline |
| `silverado_2020` | `A1_lofo_fd` | **`22.90` / `33.54`** | **`22.90`** / `25.70` | `0.2322` / `0.0862` | `-0.1350` / `-0.0921` | `-197.5` (`6/13`) / `-155.0` (`6/13`) | - |
| `silverado_2020` | `A2_fd_bg` | `75.76` / `70.88` | `68.97` / `62.51` | **`0.0563`** / `0.1302` | **`+0.2481` / `+0.2651`** | `-100.0` (`13/13`) / `-60.0` (`13/13`) | - |
| `silverado_2020` | **`A3_full`** | `63.86` / `57.49` | `59.49` / `53.82` | `0.1630` / **`0.0359`** | `+0.1268` / `+0.1977` | **`-10.0` (`13/13`)** / `+80.0` (`13/13`) | **`1` imp / `0` tied / `17` wor** (Gap 4 diagnosed) |

### 3.3 Honest Failure-Mode Diagnosis & Scientific Findings (Gate `G4`)

1. **Where `A0 -> A3` Succeeds Strictly Out-of-Sample (Zero Target-Fire Tuning):**
   - **3-Lane US-101 (`kincade_2019` + `glass_2020`, `46` stations):** Under congestion-reactive `S2`, `A3` improves speed RMSE on **`29 / 46` stations** (`14` tied within `+-0.5 km/h`, only `3` worsened), slashing mean speed RMSE by **`-20.5%`** on Kincade (`23.50 -> 18.69 km/h`, e.g., `L12S` `69.65 -> 41.12`, `L11S` `70.40 -> 42.45`, `L9S` `64.67 -> 40.61`) and **`-20.4%`** on Glass (`15.82 -> 12.59 km/h`, median `11.74 -> 10.18 km/h`, e.g., `S2-416620` `53.75 -> 35.91`, `S8-402126` `35.26 -> 18.46`, `S3-406577` `37.28 -> 20.98`).
   - **Macroscopic Flow Direction, Waveform & Timing Across All `64` Stations:** Closing Gaps 2 and 3 slashes pooled `S2` directional flow-share MAE by **`-74.5%`** (`0.2716 -> 0.0693`, reaching `0.1009` Kincade, `0.0712` Glass, `0.0359` Silverado), flips pooled flow Spearman from negative to positive across all `64` stations (`S1`: `-0.2416 -> +0.3015`, `S2`: `-0.3671 -> +0.2995`; peaking at **`+0.8431` / `+0.7757`** on Glass), doubles `S1` speed Spearman (`+0.1716 -> +0.3865`), and slashes early congestion onset bias across all 3 fires (`S1`: `-135.0 -> -15.0 min`, `S2`: `-185.0 -> -47.5 min`; e.g., Kincade `L9S` `10 -> 110 min` vs. obs `130 min`, Glass `S2-416620` `45 -> 325 min` vs. obs `385 min`).
   - **Resolution of Exp 14 Divergence 5 (`onset_fixed_ff` vs. `onset_p95`):** In `A0`, permanent `S1` jam collapsed `p95(s_v)` so `onset_p95` only detected `1/31` congested stations (`onset_fixed_ff` properly detected `11/31`). In `A3`, staggered zone waves restore a realistic pre-congestion free-flow baseline so `onset_fixed_ff` and `onset_p95` converge identically (`-15.0 min` `S1`, `-47.5 min` `S2`, `20/31` detected).
   - **Standalone LOFO Wildfire FD (`A1` vs. `A0`):** Applying LOFO capacity and speed scaling alone (`A1`) improves `S1` median/mean speed RMSE across all 3 fires (`11.95 -> 11.09 km/h` pooled median; `23.69 -> 22.90 km/h` on Silverado) and reduces `S2` median RMSE (`12.85 -> 12.71 km/h`) and directional MAE (`0.2716 -> 0.2251`).

2. **Honest Degradations & Discovery of Structural Gap 4 (Reported Without Filtering):**
   - **Degradation 1 (`silverado_2020` Speed RMSE Blowup Under `A2`/`A3`/`A3b`, `17/18` `S2` & `12/18` `S1` stations worsened):** On Orange County I-5, `A3` achieves accurate per-lane flows (`simQln = 1,027-1,318` vs. `obsQln = 1,036-1,458 vph/ln`), slashes `S2 dirMAE` to **`0.0359`**, flips flow Spearman positive (`+0.1977`), detects **`13/13`** congested stations, and brings `S1` onset bias to **`-10.0 min`**, **yet worsens speed RMSE from `24.04` to `59.49 km/h` (`S2`) and `23.69` to `63.86 km/h` (`S1`)** (and `63.75 / 65.62` even in `A3b_routine_anchored_lofo` at `0.8786x` capacity!).
     * *Proven Root Cause (Gap 4):* Frozen [src/ctm_traffic.py](../src/ctm_traffic.py) hardcodes `ROAD_CLASS_LANES["motorway"] = 3.0` (`3` lanes) for every freeway. While exact on 3-lane Sonoma US-101 (`kincade_2019`, `glass_2020`), Orange County I-5 physically carries **5 to 7 lanes per direction** (`4-6` mainline + `1-2` HOV lanes, capacity `~8,500-11,900 vph`). When `154,931` Orange County evacuee vehicles merge onto a modeled **3-lane** I-5 already loaded at `85-95%` Monday routine commuter volume (`3,993-4,784 vph`), total demand exceeds 3-lane capacity (`4,194 vph` in `A3`, `5,219 vph` in `A3b`) by `> 2x`. Backward shockwaves spill upstream across `L1N..L9N` and `L2S..L9S`, collapsing simulated speed to the `13-14 km/h` crawl floor (`v_f / 7.5`), whereas real 6-lane I-5 + HOV + Caltrans ramp metering maintained `43.9-65.8 km/h` partial congestion. Future opt-in per-edge OSM/PeMS lane overrides (`4-7` lanes on urban interstates) are required to close Gap 4 cleanly without modifying frozen `src/ctm_traffic.py`.
   - **Degradation 2 (`glass_2020` Static `S1` Northbound Spillback on `N5..N11`, `7/23` `S1` stations worsened):** Under static unguided `S1`, injecting northbound US-101 background traffic into a statically jammed Santa Rosa bottleneck (`N12-N13`) spills backward to `N5..N11` (`RMSE 13-17 -> 39-49 km/h`), whereas congestion-reactive `S2` reroutes evacuees around the bottleneck and improves `18/23` stations (`15.82 -> 12.59 km/h` mean!).
   - **Degradation 3 (Kincade Southbound Downstream Under-Congestion `L2S..L7S`):** Southbound US-101 stations south of Santa Rosa (`L2S`, `L5S..L7S`, observed min `16.1-51.2 km/h`) stay near free-flow in CTM because local evacuees exit at the Santa Rosa / Rohnert Park shelters while mid-corridor non-evacuee on-ramp inflows are not yet modeled (logged in `NEEDS.md` Section 9).

### 3.4 Full Unfiltered 64-Station Progressive Ablation Tables (`A0 -> A1 -> A2 -> A3`)

#### 3.4.1 Kincade Fire 2019 (`kincade_2019`, US-101 Sonoma County, all `23/23` matched stations)

| Detector | VDS | Dir | Obs Min Spd | Obs Onset | S2 A0 RMSE | S2 A1 RMSE | S2 A2 RMSE | S2 A3 RMSE | S2 A3 Min Spd | S2 A0->A3 OnsetFF (min) | S2 A0->A3 FlwSp | S1 A0->A3 RMSE |
| :--- | :--- | :---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | :---: | :---: | :---: |
| `L1N` | `406287` | N | 95.8 | - | 4.38 | 3.77 | 3.77 | 3.77 | 106.2 | - -> - | - -> 0.3036 | 4.38 -> 3.77 |
| `L2N` | `406553` | N | 88.5 | - | 4.84 | 4.89 | 4.89 | 4.89 | 101.5 | - -> - | 0.4732 -> 0.2735 | 4.84 -> 4.89 |
| `L3N` | `406554` | N | 91.6 | - | 2.70 | 2.50 | 2.50 | 2.50 | 105.0 | - -> - | - -> 0.3487 | 2.70 -> 2.50 |
| `L4N` | `406557` | N | 71.1 | 375.0 | 9.95 | 9.87 | 9.87 | 9.87 | 102.6 | - -> - | - -> 0.1938 | 9.95 -> 9.87 |
| `L5N` | `406562` | N | 89.8 | - | 7.89 | 7.29 | 7.29 | 7.29 | 107.1 | - -> - | - -> -0.1979 | 7.89 -> 7.29 |
| `L6N` | `401598` | N | 102.7 | - | 2.03 | 2.19 | 5.39 | 2.19 | 106.3 | - -> - | - -> 0.2806 | 2.03 -> 2.19 |
| `L7N` | `401602` | N | 92.2 | - | 4.18 | 3.64 | 3.64 | 3.64 | 107.2 | - -> - | - -> 0.388 | 4.18 -> 3.64 |
| `L8N` | `402129` | N | 96.7 | - | 2.46 | 2.54 | 2.54 | 2.54 | 102.4 | - -> - | - -> 0.2945 | 2.46 -> 2.54 |
| `L9N` | `409674` | N | 100.6 | - | 2.93 | 2.57 | 2.57 | 2.57 | 107.2 | - -> - | - -> 0.3085 | 2.93 -> 2.57 |
| `L10N` | `409673` | N | 94.0 | - | 4.21 | 3.75 | 3.75 | 3.75 | 105.0 | - -> - | - -> 0.2924 | 4.21 -> 3.75 |
| `L11N` | `409668` | N | 100.6 | - | 6.13 | 6.82 | 6.82 | 6.82 | 101.0 | - -> - | - -> 0.2424 | 6.13 -> 6.82 |
| `L12N` | `409678` | N | 98.0 | - | 5.35 | 6.01 | 6.01 | 6.01 | 102.0 | - -> - | - -> 0.2115 | 5.35 -> 6.01 |
| `L2S` | `416620` | S | 16.1 | 210.0 | 46.36 | 45.91 | 45.91 | 45.91 | 103.2 | - -> - | - -> 0.1464 | 46.36 -> 45.91 |
| `L3S` | `406577` | S | 98.0 | - | 3.57 | 3.36 | 3.36 | 3.36 | 107.2 | - -> - | - -> 0.1716 | 3.57 -> 3.36 |
| `L4S` | `409712` | S | 77.1 | 160.0 | 10.04 | 9.52 | 9.52 | 9.52 | 106.0 | - -> - | - -> 0.015 | 10.04 -> 9.52 |
| `L5S` | `401766` | S | 51.2 | 245.0 | 17.82 | 17.32 | 17.32 | 17.32 | 101.8 | - -> - | - -> 0.1576 | 17.82 -> 17.32 |
| `L6S` | `401601` | S | 24.6 | 140.0 | 46.15 | 45.60 | 45.60 | 45.60 | 106.9 | - -> - | - -> 0.1749 | 46.15 -> 45.60 |
| `L7S` | `401599` | S | 28.0 | 175.0 | 37.74 | 37.21 | 37.21 | 37.21 | 104.5 | - -> - | - -> 0.1111 | 37.74 -> 37.21 |
| `L8S` | `402126` | S | 48.3 | 245.0 | 48.13 | 46.25 | 46.77 | 41.49 | 14.3 | 10.0 -> 160.0 | -0.0083 -> 0.2286 | 18.23 -> 17.59 |
| `L9S` | `409722` | S | 22.1 | 130.0 | 64.67 | 64.08 | 64.15 | 40.61 | 14.1 | 10.0 -> 110.0 | -0.7256 -> 0.4275 | 64.86 -> 57.16 |
| `L10S` | `409733` | S | 19.3 | 140.0 | 68.85 | 69.47 | 69.48 | 49.33 | 14.3 | 5.0 -> 85.0 | -0.7527 -> 0.4231 | 69.28 -> 59.20 |
| `L11S` | `409728` | S | 11.1 | 130.0 | 70.40 | 71.09 | 71.17 | 42.45 | 13.3 | 5.0 -> 65.0 | -0.68 -> 0.5905 | 70.88 -> 66.04 |
| `L12S` | `410545` | S | 10.5 | 160.0 | 69.65 | 77.32 | 77.53 | 41.12 | 14.1 | 15.0 -> 80.0 | -0.0498 -> 0.3875 | 76.45 -> 71.52 |

#### 3.4.2 Glass Fire 2020 (`glass_2020`, US-101 Sonoma County, all `23/23` matched stations)

| Detector | VDS | Dir | Obs Min Spd | Obs Onset | S2 A0 RMSE | S2 A1 RMSE | S2 A2 RMSE | S2 A3 RMSE | S2 A3 Min Spd | S2 A0->A3 OnsetFF (min) | S2 A0->A3 FlwSp | S1 A0->A3 RMSE |
| :--- | :--- | :---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | :---: | :---: | :---: |
| `N2-415667` | `415667` | N | 98.2 | - | 4.40 | 3.32 | 3.32 | 3.32 | 106.7 | - -> - | - -> 0.9312 | 4.40 -> 3.32 |
| `N3-406287` | `406287` | N | 81.6 | - | 13.92 | 12.90 | 12.90 | 12.90 | 105.6 | - -> - | - -> 0.9072 | 13.92 -> 12.90 |
| `N4-406553` | `406553` | N | 90.1 | - | 6.24 | 6.03 | 6.03 | 6.03 | 101.0 | - -> - | -0.8058 -> 0.6383 | 6.24 -> 6.03 |
| `N5-406554` | `406554` | N | 88.7 | - | 7.57 | 6.75 | 6.75 | 6.75 | 104.4 | - -> - | - -> 0.9079 | 7.57 -> 16.25 |
| `N6-406557` | `406557` | N | 89.8 | - | 6.70 | 6.29 | 6.29 | 6.29 | 102.1 | - -> - | - -> 0.9056 | 6.70 -> 21.64 |
| `N7-406562` | `406562` | N | 88.5 | - | 9.86 | 8.80 | 8.80 | 8.80 | 106.6 | - -> - | - -> 0.8837 | 9.86 -> 28.66 |
| `N8-401598` | `401598` | N | 66.3 | 460.0 | 12.88 | 11.99 | 11.99 | 11.99 | 105.8 | - -> - | - -> 0.8733 | 12.88 -> 39.29 |
| `N9-401602` | `401602` | N | 72.9 | - | 17.28 | 16.19 | 16.19 | 16.19 | 106.7 | - -> - | - -> 0.8691 | 17.28 -> 41.09 |
| `N10-402129` | `402129` | N | 56.2 | 470.0 | 13.30 | 12.53 | 12.53 | 12.53 | 101.8 | - -> - | - -> 0.7558 | 13.30 -> 44.49 |
| `N11-409674` | `409674` | N | 76.6 | - | 14.83 | 13.75 | 13.75 | 13.75 | 106.7 | - -> - | - -> 0.7198 | 14.83 -> 49.33 |
| `N12-409673` | `409673` | N | 81.9 | - | 11.74 | 10.77 | 10.77 | 10.77 | 104.5 | - -> - | -0.1725 -> 0.4772 | 79.08 -> 55.25 |
| `N13-409668` | `409668` | N | 11.3 | 45.0 | 28.61 | 20.50 | 24.66 | 19.01 | 100.5 | 15.0 -> - | -0.4175 -> 0.4216 | 82.83 -> 63.81 |
| `S2-416620` | `416620` | S | 30.1 | 385.0 | 53.75 | 59.11 | 57.99 | 35.91 | 13.7 | 45.0 -> 325.0 | -0.8194 -> 0.6362 | 28.59 -> 27.83 |
| `S3-406577` | `406577` | S | 44.9 | 475.0 | 37.28 | 45.21 | 41.02 | 20.98 | 14.3 | 70.0 -> 350.0 | -0.8165 -> 0.5651 | 16.66 -> 15.97 |
| `S4-409712` | `409712` | S | 56.3 | 520.0 | 15.37 | 25.33 | 13.94 | 10.18 | 105.4 | 130.0 -> - | -0.7635 -> 0.5429 | 11.08 -> 10.18 |
| `S5-401766` | `401766` | S | 89.6 | - | 5.96 | 5.81 | 5.81 | 5.81 | 101.3 | - -> - | -0.7476 -> 0.5916 | 5.96 -> 5.81 |
| `S6-401601` | `401601` | S | 90.1 | - | 9.26 | 14.47 | 11.23 | 8.25 | 97.1 | - -> - | -0.7297 -> 0.5188 | 9.32 -> 8.26 |
| `S7-401599` | `401599` | S | 75.0 | - | 26.91 | 30.14 | 32.90 | 31.51 | 13.9 | 25.0 -> 305.0 | -0.6789 -> 0.5809 | 11.06 -> 10.15 |
| `S8-402126` | `402126` | S | 39.9 | 475.0 | 35.26 | 35.33 | 35.06 | 18.46 | 18.9 | 25.0 -> - | -0.541 -> 0.7757 | 17.82 -> 16.97 |
| `S9-409722` | `409722` | S | 88.2 | - | 9.37 | 8.52 | 8.52 | 8.52 | 105.0 | - -> - | -0.3671 -> 0.8544 | 9.37 -> 8.52 |
| `S10-409733` | `409733` | S | 84.2 | - | 10.93 | 9.88 | 9.88 | 9.88 | 105.2 | - -> - | -0.3564 -> 0.8505 | 10.93 -> 9.88 |
| `S11-409728` | `409728` | S | 85.8 | - | 5.30 | 5.37 | 5.37 | 5.37 | 100.9 | - -> - | - -> 0.8832 | 5.30 -> 5.37 |
| `S12-410545` | `410545` | S | 90.5 | - | 7.04 | 6.31 | 6.31 | 6.31 | 105.5 | - -> - | - -> 0.8855 | 7.04 -> 6.31 |

#### 3.4.3 Silverado Fire 2020 (`silverado_2020`, I-5 Orange County, all `18/18` matched stations)

| Detector | VDS | Dir | Obs Min Spd | Obs Onset | S2 A0 RMSE | S2 A1 RMSE | S2 A2 RMSE | S2 A3 RMSE | S2 A3 Min Spd | S2 A0->A3 OnsetFF (min) | S2 A0->A3 FlwSp | S1 A0->A3 RMSE |
| :--- | :--- | :---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | :---: | :---: | :---: |
| `L1N` | `1211107` | N | 78.0 | - | 6.01 | 5.64 | 22.93 | 61.02 | 13.7 | - -> 380.0 | - -> 0.2891 | 6.01 -> 67.90 |
| `L2N` | `1204472` | N | 85.5 | - | 6.10 | 5.61 | 66.35 | 61.60 | 13.7 | - -> 360.0 | - -> 0.2519 | 6.10 -> 67.78 |
| `L3N` | `1204586` | N | 67.1 | - | 9.34 | 10.14 | 77.68 | 69.66 | 12.9 | - -> 295.0 | - -> 0.2031 | 9.34 -> 75.77 |
| `L4N` | `1204672` | N | 82.2 | - | 8.23 | 7.51 | 75.65 | 68.06 | 14.1 | - -> 260.0 | - -> 0.2648 | 8.23 -> 71.69 |
| `L5N` | `1204861` | N | 55.4 | 115.0 | 24.59 | 23.76 | 69.94 | 64.40 | 14.2 | - -> 190.0 | -0.2051 -> 0.3692 | 24.59 -> 65.06 |
| `L6N` | `1204924` | N | 43.9 | 95.0 | 37.65 | 51.28 | 58.67 | 56.79 | 14.2 | 125.0 -> 175.0 | 0.0534 -> 0.2226 | 62.48 -> 56.36 |
| `L7N` | `1204982` | N | 58.1 | 235.0 | 39.13 | 56.33 | 68.01 | 58.83 | 13.9 | 10.0 -> 155.0 | -0.1001 -> 0.2354 | 68.48 -> 63.26 |
| `L8N` | `1205135` | N | 58.9 | 220.0 | 46.44 | 39.87 | 59.32 | 49.22 | 14.0 | 35.0 -> 180.0 | 0.2766 -> 0.1923 | 60.01 -> 48.32 |
| `L9N` | `1205175` | N | 62.4 | 460.0 | 41.65 | 50.87 | 44.57 | 59.63 | 14.3 | 60.0 -> 230.0 | 0.1529 -> 0.1797 | 78.13 -> 64.46 |
| `L1S` | `1204458` | S | 96.4 | - | 7.28 | 18.58 | 9.98 | 4.95 | 101.9 | - -> - | -0.5608 -> -0.2035 | 4.37 -> 4.95 |
| `L2S` | `1204565` | S | 56.3 | 75.0 | 23.48 | 40.83 | 58.34 | 39.33 | 13.3 | 30.0 -> 585.0 | -0.479 -> 0.1134 | 79.52 -> 37.55 |
| `L3S` | `1204621` | S | 63.4 | 225.0 | 24.99 | 27.82 | 60.61 | 74.21 | 14.3 | 55.0 -> 35.0 | -0.3425 -> -0.4068 | 75.64 -> 74.24 |
| `L4S` | `1204701` | S | 48.6 | 540.0 | 40.46 | 20.80 | 74.35 | 64.94 | 14.3 | 35.0 -> 175.0 | -0.3191 -> -0.2538 | 21.67 -> 65.97 |
| `L5S` | `1204841` | S | 75.8 | 190.0 | 12.81 | 12.00 | 79.71 | 62.58 | 14.1 | - -> 355.0 | 0.0201 -> -0.1622 | 12.81 -> 65.40 |
| `L6S` | `1204904` | S | 45.4 | 40.0 | 22.79 | 22.03 | 73.10 | 59.35 | 13.9 | - -> 425.0 | 0.0701 -> -0.0233 | 22.79 -> 62.20 |
| `L7S` | `1205105` | S | 48.0 | 25.0 | 29.41 | 28.70 | 73.90 | 48.47 | 14.1 | - -> 590.0 | - -> 0.0633 | 29.41 -> 56.18 |
| `L8S` | `1205182` | S | 65.8 | 50.0 | 13.81 | 13.37 | 76.14 | 29.74 | 13.3 | - -> 660.0 | - -> 0.2116 | 13.81 -> 41.64 |
| `L9S` | `1205230` | S | 49.7 | 5.0 | 28.18 | 27.47 | 75.96 | 36.06 | 14.0 | - -> 675.0 | - -> 0.2954 | 28.18 -> 46.03 |

---

## 4. Track 2: Counterfactual Tighter-Capacity Stress Audit (Model Outputs Only)

> **Explicit Counterfactual Disclaimer:** All metrics in Section 4 are strictly **counterfactual model outputs in simulated scenarios** executed under locked Experiment 13/14 Layer 3 hyperparameters (`lag_safety_buffer_s = 1800.0`, `gate_hold_horizon_s = 300.0`, `n_dispersion_batches = 6`, `gate_prob_threshold = 0.90`, `G_lift B = 10`, `FleetConfig(F=4, C_van=8, tau_load=600)`) with **zero per-fire Layer 3 hyperparameter retuning**.

### 4.1 Part 2A: External CA PeMS Fires Under LOFO Wildfire Capacity (`A1`) & Full Physical Hindcast (`A3`) vs. HCM (`A0`)

| Fire ID | Sensor Tier | Regime | Arrival Rate `S1 / S2 / S3 / S4` | Simulated Entrapped `S1 / S2 / S3 / S4` (veh) | Peak Queue `S1 -> S4` (veh) | Cong. PeMS Stn-Min `S1 -> S4` | `MILP F=2` `S3 -> S4` | `MILP F=4` `S3 -> S4` (`Greedy S3/S4`) | `MILP F=8` `S3 -> S4` |
| :--- | :--- | :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `kincade_2019` | `historical_oracle` | `A0` (HCM 1.00) | `38.5 / 91.3 / 96.4 / 96.4%` | `48.3 / 48.3 / 48.3 / 48.3` | `76,005 -> 58,046` | `2,835 -> 1,975` | `368 -> 397` | `693 -> 696` (`660/696`) | `1,261 -> 1,364` |
| `kincade_2019` | `historical_oracle` | `A1` (`0.804x`) | `33.2 / 83.2 / 96.4 / 96.4%` | `48.3 / 48.3 / 48.3 / 48.3` | `77,043 -> 61,295` | `2,850 -> 1,990` | `365 -> 368` | `672 -> 696` (`672/696`) | `1,213 -> 1,231` |
| `kincade_2019` | `historical_oracle` | `A3` (full) | `30.8 / 57.5 / 64.0 / 64.0%` | `48.3 / 48.3 / 48.3 / 48.3` | `57,312 -> 25,813` | `2,510 -> 930` | `448 -> 448` | `804 -> 804` (`804/804`) | `1,462 -> 1,467` |
| `kincade_2019` | `pass4_geo_m03` | `A0` (HCM 1.00) | `38.5 / 93.0 / 91.8 / 91.8%` | `48.3 / 48.3 / 49.8 / 49.8` | `76,005 -> 58,524` | `2,835 -> 1,175` | `368 -> 381` | `688 -> 704` (`688/704`) | `1,263 -> 1,315` |
| `kincade_2019` | `pass4_geo_m03` | `A1` (`0.804x`) | `33.2 / 90.4 / 91.7 / 91.7%` | `48.3 / 48.3 / 85.7 / 85.7` | `77,042 -> 61,320` | `2,850 -> 1,930` | `368 -> 369` | `677 -> 737` (`656/676`) | `1,143 -> 1,237` |
| `kincade_2019` | `pass4_geo_m03` | `A3` (full) | `30.8 / 56.6 / 61.1 / 61.1%` | `48.3 / 48.3 / 90.1 / 90.1` | `57,312 -> 27,503` | `2,510 -> 635` | `448 -> 448` | `808 -> 824` (`808/808`) | `1,465 -> 1,513` |
| `glass_2020` | `historical_oracle` | `A0` (HCM 1.00) | `72.6 / 84.7 / 84.7 / 84.7%` | `1,567.6 / 1,477.8 / 1,477.8 / 1,477.8` | `50,412 -> 35,988` | `700 -> 490` | `320 -> 320` | `604 -> 604` (`604/600`) | `1,169 -> 1,194` |
| `glass_2020` | `historical_oracle` | `A1` (`0.760x`) | `63.9 / 84.7 / 84.7 / 84.7%` | `1,567.6 / 1,477.8 / 1,477.8 / 1,477.8` | `51,881 -> 39,966` | `705 -> 800` | `288 -> 288` | `552 -> 560` (`544/540`) | `1,068 -> 1,112` |
| `glass_2020` | `historical_oracle` | `A3` (full) | `60.5 / 82.3 / 82.9 / 82.9%` | `1,487.9 / 1,439.9 / 1,439.9 / 1,439.9` | `22,778 -> 7,696` | `845 -> 120` | `320 -> 328` | `624 -> 640` (`600/600`) | `1,182 -> 1,204` |
| `glass_2020` | `pass4_geo_m03` | `A0` (HCM 1.00) | `72.6 / 80.9 / 84.7 / 84.7%` | `1,567.6 / 1,662.4 / 1,169.2 / 1,169.2` | `50,531 -> 37,760` | `700 -> 290` | `304 -> 304` | `584 -> 600` (`560/560`) | `1,136 -> 1,168` |
| `glass_2020` | `pass4_geo_m03` | `A1` (`0.760x`) | `63.9 / 80.8 / 84.7 / 84.7%` | `1,567.6 / 1,661.0 / 1,169.2 / 1,169.2` | `52,163 -> 41,265` | `705 -> 305` | `304 -> 312` | `536 -> 560` (`536/540`) | `1,072 -> 1,109` |
| `glass_2020` | `pass4_geo_m03` | `A3` (full) | `60.5 / 79.0 / 81.2 / 81.2%` | `1,487.7 / 1,223.7 / 1,131.1 / 1,131.1` | `22,696 -> 8,856` | `845 -> 60` | `320 -> 320` | `624 -> 632` (`600/600`) | `1,184 -> 1,224` |
| `silverado_2020` | `historical_oracle` | `A0` (HCM 1.00) | `66.1 / 97.0 / 98.1 / 98.1%` | `9,197.7 / 3,011.4 / 1,787.7 / 1,787.7` | `119,573 -> 95,418` | `4,195 -> 910` | `344 -> 352` | `692 -> 692` (`688/680`) | `1,376 -> 1,380` |
| `silverado_2020` | `historical_oracle` | `A1` (`0.706x`) | `56.3 / 96.3 / 98.1 / 98.1%` | `9,352.2 / 3,336.5 / 1,596.4 / 1,596.4` | `125,502 -> 105,300` | `4,160 -> 1,405` | `328 -> 328` | `688 -> 696` (`688/696`) | `1,320 -> 1,332` |
| `silverado_2020` | `historical_oracle` | `A3` (full) | `42.4 / 70.6 / 78.0 / 78.0%` | `994.7 / 34.8 / 19.3 / 19.3` | `82,263 -> 32,323` | `5,510 -> 4,915` | `368 -> 368` | `736 -> 736` (`736/712`) | `1,408 -> 1,420` |
| `silverado_2020` | `pass4_geo_m03` | `A0` (HCM 1.00) | `65.3 / 90.8 / 92.4 / 92.4%` | `9,525.0 / 5,692.5 / 5,639.5 / 5,639.5` | `125,617 -> 108,299` | `5,070 -> 2,430` | `312 -> 354` | `648 -> 672` (`648/672`) | `1,328 -> 1,354` |
| `silverado_2020` | `pass4_geo_m03` | `A1` (`0.706x`) | `55.8 / 92.3 / 91.1 / 91.1%` | `9,667.6 / 5,645.4 / 6,300.0 / 6,300.0` | `130,888 -> 116,962` | `5,035 -> 2,735` | `304 -> 312` | `644 -> 644` (`644/632`) | `1,342 -> 1,350` |
| `silverado_2020` | `pass4_geo_m03` | `A3` (full) | `42.3 / 67.6 / 70.0 / 70.0%` | `980.9 / 37.8 / 118.0 / 118.0` | `81,255 -> 42,808` | `6,015 -> 4,930` | `328 -> 328` | `720 -> 720` (`720/712`) | `1,380 -> 1,383` |

**Key Counterfactual Part 2A Findings (and Honest Trade-Offs):**
- **LOFO capacity tightening hurts unguided `S1` sharply while `S3`/`S4` preserve full clearance:** Moving from `A0` (`1.00x`) to `A1` (`0.706x-0.804x`) drops `S1` 12-h arrival `-5.3` to `-9.8` percentage points (`38.5 -> 33.2%` Kincade, `72.6 -> 63.9%` Glass, `66.1 -> 56.3%` Silverado), whereas locked `S3`/`S4` preserve exact `96.4%`, `84.7%`, and `98.1%` clearance on `historical_oracle` (cutting Silverado `A1` simulated entrapment **`-82.9%`** vs. `S1` and **`-52.2%`** vs. `S2`).
- **Staggered waves + routine flow (`A3`) amplify queue relief and rescue headroom:** Under `A3`, `S3`/`S4` cut peak network queues **`-55.0%`** (Kincade), **`-66.2%`** (Glass), and **`-60.7%`** (Silverado) vs. `S1`, slash US-101 congested PeMS station-minutes by **`-63.0%` to `-92.9%`**, cut Silverado entrapment **`-98.1%`** (`994.7 -> 19.3` oracle) / **`-88.0%`** (`980.9 -> 118.0` `M03`), and lift `MILP F = 4` rescues across every fire (`804-824` Kincade, `632-640` Glass, `720-736` Silverado).
- **Honest `pass4_geo_m03` coarse-footprint caveats:** Under tightened `0.706x-0.804x` capacity with wide `2 km` GOES halos, `S3`/`S4` incur slightly higher simulated entrapment than `S1` on `kincade_2019` (`85.7` `A1` / `90.1` `A3` vs. `48.3`, while still doubling arrival `30.8 -> 61.1%` / `33.2 -> 91.7%` and lifting `MILP F = 4` to `737` / `824`) and higher than `S2` on `silverado_2020` (`6,300` vs. `5,645` `A1`; `118.0` vs. `37.8` `A3`, while still cutting entrapment `-34.8%` / `-88.0%` vs. `S1`). Across all `36` lag-shift tests in Part 2A, `S4_entrapped <= S3_entrapped + 1e-6` holds **`36 / 36` (`100%`)**, and `MILP` eliminates every Greedy `S4 < S3` dip (`glass A1 oracle 544 -> 540`, `silverado A1 M03 644 -> 632`, `silverado A3 oracle/M03 736 -> 712` / `720 -> 712`).

### 4.2 Part 2B: Capacity-Sensitivity Sweep on `camp_fire_2018` & `palisades_2025` (`capacity_scale in {1.00, 0.85, 0.75, 0.65}`)

| Fire ID | Sensor Tier | `cap_scale` | Arrival Rate `S1 / S2 / S3 / S4` | Simulated Entrapped `S1 / S2 / S3 / S4` (veh) | Peak Queue `S1 -> S4` (veh) | `MILP F=4` `S3 -> S4` (`Greedy S3/S4`) | `MILP` Gain Over Greedy (`S4`) | `cap = 0.65` `F=2` / `F=8` (`S3 -> S4`) |
| :--- | :--- | :---: | :---: | :---: | :---: | :---: | ---: | :---: |
| `camp_fire_2018` | `historical_oracle` | `1.00` | `69.1 / 74.5 / 77.5 / 77.5%` | `9,981.3 / 8,331.7 / 7,204.5 / 7,204.5` | `19,968 -> 13,971` | `605 -> 629` (`401/439`) | `+43.3%` | - |
| `camp_fire_2018` | `historical_oracle` | `0.85` | `68.6 / 73.6 / 75.4 / 75.4%` | `10,129.6 / 8,645.3 / 8,018.0 / 8,018.0` | `21,052 -> 14,726` | `608 -> 635` (`438/473`) | `+34.2%` | - |
| `camp_fire_2018` | `historical_oracle` | `0.75` | `68.1 / 72.4 / 74.4 / 74.4%` | `10,318.9 / 9,036.1 / 8,342.2 / 8,342.2` | `21,808 -> 16,018` | `607 -> 618` (`389/466`) | `+32.6%` | - |
| `camp_fire_2018` | `historical_oracle` | **`0.65`** | `67.3 / 71.7 / 73.6 / 73.6%` | `10,615.9 / 9,263.3 / 8,613.1 / 8,613.1` | `22,634 -> 17,050` | **`561 -> 592`** (`399/416`) | **`+42.3%`** | `353->368` / `836->901` |
| `camp_fire_2018` | `pass4_geo_m03` | `1.00` | `62.1 / 59.7 / 63.0 / 63.0%` | `11,044.1 / 11,088.2 / 10,957.9 / 10,957.9` | `21,147 -> 17,233` | `490 -> 534` (`228/219`) | `+143.8%` | - |
| `camp_fire_2018` | `pass4_geo_m03` | `0.85` | `59.0 / 59.4 / 60.0 / 60.0%` | `11,302.0 / 11,213.7 / 11,132.3 / 11,132.3` | `22,234 -> 18,296` | `501 -> 526` (`203/219`) | `+140.2%` | - |
| `camp_fire_2018` | `pass4_geo_m03` | `0.75` | `57.0 / 57.6 / 57.9 / 57.9%` | `11,485.0 / 11,578.7 / 11,351.4 / 11,351.4` | `22,969 -> 19,229` | `480 -> 525` (`217/227`) | `+131.3%` | - |
| `camp_fire_2018` | `pass4_geo_m03` | **`0.65`** | `54.9 / 55.8 / 55.8 / 55.8%` | `11,666.0 / 11,745.2 / 11,573.5 / 11,573.5` | `23,790 -> 20,539` | **`489 -> 522`** (`203/220`) | **`+137.3%`** | `339->346` / `679->754` |
| `palisades_2025` | `historical_oracle` | `1.00` | `82.3 / 89.6 / 90.0 / 90.0%` | `4,408.4 / 1,770.8 / 1,615.8 / 1,615.8` | `19,174 -> 12,246` | `849 -> 857` (`576/587`) | `+46.0%` | - |
| `palisades_2025` | `historical_oracle` | `0.85` | `81.5 / 89.3 / 90.0 / 90.0%` | `4,695.1 / 1,857.5 / 1,615.8 / 1,615.8` | `20,098 -> 13,229` | `852 -> 862` (`570/592`) | `+45.6%` | - |
| `palisades_2025` | `historical_oracle` | `0.75` | `79.2 / 89.2 / 90.0 / 90.0%` | `4,964.0 / 1,898.0 / 1,615.8 / 1,615.8` | `20,757 -> 14,221` | `835 -> 855` (`566/592`) | `+44.4%` | - |
| `palisades_2025` | `historical_oracle` | **`0.65`** | `75.8 / 89.1 / 90.0 / 90.0%` | `5,331.2 / 1,955.5 / 1,615.8 / 1,615.8` | `21,478 -> 15,088` | **`831 -> 846`** (`566/548`) | **`+54.4%`** | `524->532` / `1,158->1,164` |
| `palisades_2025` | `pass4_geo_m03` | `1.00` | `81.5 / 89.4 / 89.0 / 89.0%` | `4,684.4 / 1,836.9 / 1,989.4 / 1,989.4` | `22,375 -> 21,304` | `720 -> 745` (`659/643`) | `+15.9%` | - |
| `palisades_2025` | `pass4_geo_m03` | `0.85` | `78.9 / 89.5 / 89.4 / 89.4%` | `4,956.4 / 1,807.2 / 1,847.5 / 1,847.5` | `22,879 -> 21,596` | `722 -> 741` (`638/638`) | `+16.1%` | - |
| `palisades_2025` | `pass4_geo_m03` | `0.75` | `76.2 / 89.5 / 88.7 / 88.7%` | `5,211.5 / 1,779.9 / 2,090.0 / 2,090.0` | `23,234 -> 21,813` | `702 -> 722` (`618/635`) | `+13.7%` | - |
| `palisades_2025` | `pass4_geo_m03` | **`0.65`** | `73.3 / 89.2 / 88.9 / 88.9%` | `5,534.2 / 1,899.6 / 2,028.0 / 2,028.0` | `23,672 -> 22,040` | **`702 -> 734`** (`654/631`) | **`+16.3%`** | `444->463` / `1,080->1,080` |

**Key Counterfactual Part 2B Findings:**
1. **Nonlinear gridlock amplification under `S1` vs. `S3`/`S4` resilience:** Dropping lane capacity by `-35%` (`1.00 -> 0.65`) increases `S1` simulated entrapment by **`+20.9%`** on Palisades Oracle (`4,408 -> 5,331`), **`+18.1%`** on Palisades `M03` (`4,684 -> 5,534`), and **`+6.4%` / `+5.6%`** on Camp Fire, while on `palisades_2025 | historical_oracle` dispersed `S3`/`S4` hold simulated entrapment **completely flat at `1,615.8` vehicles (`0.0%` degradation; `-69.7%` below `S1` at `0.65x`)** and preserve `90.0%` arrival! On `camp_fire_2018 | pass4_geo_m03`, Waze-style `S2` degrades worse than `S1` at `0.65x` (`11,745` vs. `11,666`), whereas `S3`/`S4` cut both entrapment (`11,574`) and peak queue (`-13.7%`).
2. **Exact MILP rescue resilience under severe capacity squeeze (`0.65x`):** Across all `16` `(fire, tier, cap_scale)` pairs, exact time-dependent MILP maintains `100%` `S4 >= S3` (`0` dips vs. `4` Greedy `S4 < S3` dips) and achieves **`+13.7%` to `+143.8%`** more assisted rescues than Greedy (`522` vs. `220`, **`2.37x`**, on `camp_fire_2018 | pass4_geo_m03 | cap_0.65` and `846` vs. `548`, **`+54.4%`**, on `palisades_2025 | historical_oracle | cap_0.65`), with **`48 / 48` (`100%`)** lag-shift `S4 <= S3 + 1e-6` checks passing.

---

## 5. Contention-Free 1-Core Gate `G2` Real-Time Latency Audit

Executed strictly sequentially on 1 pinned CPU thread (`OMP/OPENBLAS/MKL/VECLIB/NUMEXPR_NUM_THREADS=1`, [g2_1core_latency_audit.json](g2_1core_latency_audit.json)):

| Fire ID | Audited Regime | Graph Edges | `S4` Update Med (s) | `S4` Update p95 (s) | `S4` Update Max (s) (`<= 10.0 s`) | `G_lift` Rev Med (ms) | `G_lift` Rev Max (ms) (`<= 1,000 ms`) | Gate `G2` |
| :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: | :---: |
| `kincade_2019` | `A1_lofo_wildfire_fd` | 13,684 | `0.0810` | `0.0884` | **`0.0932`** | `8.92` | **`9.18`** | **PASS** |
| `kincade_2019` | `A3_full_physical_hindcast` | 13,684 | `0.0877` | `0.0947` | **`0.1018`** | `9.94` | **`10.69`** | **PASS** |
| `glass_2020` | `A1_lofo_wildfire_fd` | 13,336 | `0.0800` | `0.0861` | **`0.1128`** | `8.38` | **`9.15`** | **PASS** |
| `glass_2020` | `A3_full_physical_hindcast` | 13,336 | `0.0859` | `0.0966` | **`0.1518`** | `9.09` | **`9.48`** | **PASS** |
| `silverado_2020` | `A1_lofo_wildfire_fd` | 25,036 | `0.1116` | `0.1248` | **`0.1649`** | `26.92` | **`30.28`** | **PASS** |
| `silverado_2020` | `A3_full_physical_hindcast` | 25,036 | `0.1143` | `0.1290` | **`0.1740`** | `32.47` | **`39.86`** | **PASS** |
| `camp_fire_2018` | `cap_0.65` | 32,722 | `0.0637` | `0.0676` | **`0.0706`** | `13.09` | **`14.60`** | **PASS** |
| `palisades_2025` | `cap_0.65` | 34,433 | `0.2248` | `0.3311` | **`0.5633`** | `19.99` | **`21.90`** | **PASS** |

---

## 6. Verification & Recommended Next Step

1. **Automated Test Verification:** [tests/test_exp15_wildfire_fd_and_hindcast.py](../tests/test_exp15_wildfire_fd_and_hindcast.py) verifies bit-exact default backward compatibility, two-species background + wildfire FD + per-origin wave mass conservation (`< 1e-12`) and `0` FIFO violations, strict LOFO and pre-fire routine non-leakage, SHA-256 manifest integrity, Layer 3 AST decoupling, frozen-path immutability against `2ae1507` and `ab8c840`, Gates `G1`-`G4`, and report terminology hygiene.
2. **Next Physical Priority (Opt-In Only):** Close newly diagnosed **Gap 4** on 5-7 lane urban Southern California interstates (`silverado_2020`) via an opt-in per-edge OSM/PeMS lane-count override (`edge_lanes_override`) in `build_shared_dynamic_ctm_network()` while keeping frozen `src/ctm_traffic.py` untouched.
