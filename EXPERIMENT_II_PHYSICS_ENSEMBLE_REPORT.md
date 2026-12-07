# Experiment II: Coupled Dynamic Traffic Physics (CTM Queue Spillback) and 25-Member Stochastic Fire Ensemble Certification

**Scope:** Tiers 0, 1, and 2 (Coupled Assisted Evacuation, Forest Service Corridor Defense, Police Contraflow / Priority-Lane Traffic Control, and Abort-Safe Point-of-No-Return Certification).  
**Real-Event Benchmarks:** All 12 real wildfire snapshots (`8` Uiseong-Andong 2025 snapshots + `4` Camp Fire / Paradise 2018 snapshots; `997` threatened village-snapshots).  
**Environment:** Apple Silicon macOS (15 cores, 24 GB RAM), Python `3.13.13`, `numpy 2.5.0`, `scipy 1.18.0`. All external data inputs under `/Users/jp/Desktop/wildfire/data/` and `/Users/jp/wildfireguardian-forecast/` were accessed strictly read-only.  
**Reproducibility Artifacts:**
- Part A (Static BPR vs. Dynamic CTM): [`results/exp2_ctm_vs_bpr.json`](results/exp2_ctm_vs_bpr.json)
- Part B (25-Member Stochastic Ensemble, 300 cal + 120 OOS worlds): [`results/exp2_ensemble_300worlds.json`](results/exp2_ensemble_300worlds.json)
- Part C (`4 × 4` Spotting × Smoke Physical Breakdown Sweep, 3,200 worlds): [`results/exp2_breakdown_sweep.json`](results/exp2_breakdown_sweep.json)
- Part D (14 Recomputed Standalone Certificates): [`results/exp2_certificates_summary.json`](results/exp2_certificates_summary.json) and `results/certificates/exp2__*.json`
- Implementation & Tests: [`src/ctm_traffic.py`](src/ctm_traffic.py), [`src/fire_ensemble.py`](src/fire_ensemble.py), [`verify_coupled_certificate.py`](verify_coupled_certificate.py), [`tests/test_ctm_and_ensemble.py`](tests/test_ctm_and_ensemble.py), [`scripts/run_exp2_ctm_and_ensemble.py`](scripts/run_exp2_ctm_and_ensemble.py)

---

## Executive Summary

| Experiment Component | Scale & Compute | Headline Quantitative Result |
|---|---|---|
| **Part A: Dynamic CTM Queue Spillback vs. Static BPR (`4x`/`6x`)** | 12 real snapshots (`997` threatened villages), `11.1 s` wall, `559.2 MB` max worker RSS | Machine-precision mass conservation (`max rel err = 1.80e-14`), `863,555` backward junction spillback steps. Static BPR `4x` exhibits a **dual bias**: underestimates leave-by on `520/997` (`52.16%`) villages at `t=0` (missing `48` CTM-feasible villages) while **overestimating** `1.5x`-shock PNR deadlines by `>60 s` on `599/762` (`78.61%`) village-trips, falsely certifying `48/762` (`6.30%`) as zero-exposure safe, and causing `4` physical entrapments + `104` lost resident pickups when BPR-4x fleet plans are replayed on CTM. Adding a realistic `1,200 s` Police setup delay cuts mean peak queue reduction from `11.92%` (`0 s`) to `9.45%` (`600 s`) to `4.13%` (`1,200 s`), and cuts dynamic Police pickup gain from `+125` to `+77` residents (`-38.4%`). |
| **Part B: 25-Member Stochastic Fire Ensemble (Wind Shift + Spotting + Smoke Ring)** | `300` calibration + `120` held-out OOS simulated worlds across 12 reconstructed snapshots, `232.0 s` wall, `4,263.6 MB` max worker RSS | **`E3_cc100`** (Quantile Envelope + CTM + Smoke-Aware PNR + Green Pre-Staging) achieves **`300/300` (`100.0%`, 95% Wilson CI `[98.7%, 100.0%]`, `0` entrapments in simulated scenarios)** on calibration and **`119/120` (`99.2%`, CI `[95.4%, 99.9%]`, `1` entrapment)** on unseen OOS worlds, while achieving the **highest realized pickups** (`736.0` residents sum across 12 snapshots, `0.0%` optimism gap) and `299/300` (`99.7%`) crew reachability. **`E3_cc95`** achieves **`295/300` (`98.3%`, CI `[96.2%, 99.3%]`)** and `117/120` (`97.5%`) OOS. Both strictly dominate Sprint 6 static 3-speed **`E2`** (`270/300 = 90.0%`, `32` entrapments, `714.1` residents), **`E1`** (`77/300 = 25.7%`, `354` entrapments, `554.4` residents), and siloed **`E4`** (`48/300 = 16.0%`, `416` entrapments, `312.4` residents, `12.3%` crew reachability). |
| **Part C: Spotting Distance × Smoke Slowdown Breakdown Sweep** | `4 × 4` grid (`{500, 1000, 1500, 2000} m` × `{0%, 25%, 50%, 70%}` speed reduction) × 4 high-intensity snapshots = `1,600` cal + `1,600` OOS worlds (`3,200` worlds), `520.5 s` wall, `3,734.0 MB` max worker RSS | Static Sprint 6 `E2` breaks down past a `5%` entrapment tolerance immediately at `500 m, 0% smoke` (`8.0%` OOS entrapment), climbs to `14.0%–18.0%` at `1,000 m` / `25%–50%` smoke, and reaches **`24.0%` OOS entrapment** at `(2,000 m, -70% smoke)`. Pooled over `1,600` unseen OOS worlds, `E3_ens_pnr_no_green` cuts entrapment from `17.00%` (`272/1,600`, `E2`) to `1.50%` (`24/1,600`), and adding **Green Pre-Staging (`E3_green_plus_ens_pnr`)** cuts OOS entrapment a further `70.8%` down to **`0.44%` (`7/1,600`, CI `[0.21%, 0.90%]`; `0/1,600` on calibration)** while lifting mean 4-snapshot realized pickups by **`+36.1` residents** (`201.6 -> 237.7`, `+17.9%`). |
| **Part D: Standalone CTM + Smoke + Ensemble Certificate Audit** | `14` new Exp II certificates + `40` prior certificates (`54` total in `results/certificates/`), `36.2 s` generation + verification | **`14/14` (`100.0%`) Experiment II certificates** and **`54/54` (`100.0%`) total repository certificates** pass recomputed zero-solver-import verification (`verify_coupled_certificate.py`, Python stdlib only) with median verification time `0.503 s` (p95 `1.022 s`, max `1.023 s`). All `48/48` pytest unit/oracle/mutation/CTM/ensemble tests pass. |

---

## Part A: Macroscopic Hydrodynamic CTM Queue Spillback vs. Static BPR (`4x` / `6x`)

### A.1 Physical Formulation and Exact Integer FIFO Coupling

The dynamic traffic layer (`src/ctm_traffic.py`) constructs a macroscopic Daganzo Cell Transmission Model (CTM) directly from public OSM/Overture road classes, lane counts, and village population estimates (zero private traffic feeds):

- **Cell discretization & hydrodynamic parameters:** Degree-2 arterial chains carrying civilian evacuation demand (multi-route `75% / 25%` shortest + penalized-alternate assignment creating realistic merge and diverge junctions) are contracted into cells of target length `350 m` with explicit CFL time step `dt = 10 s`, triangular fundamental diagram (`w / v_f = 1/3`, critical density ratio $\rho_c = 0.25$, jam density `140 veh/km/lane`), and road-class capacities (`1,900` down to `700 veh/hr/lane`).
- **Mobilization & spillback physics:** Civilian evacuation vehicles depart villages along a logistic S-curve over a `60 min` mobilization horizon (`mobilization_horizon_s = 3,600 s`) only while the origin cell remains unburned (`t < fire_block_s`). Merge junctions enforce capacity-proportional water-filling; diverge junctions enforce FIFO turn-fraction throttling (`min_j R_j / (\beta_{uj} S_u)`); fire-blocked cells set sending/receiving flow to zero (`q_t = 0`), causing backward congestion shockwaves and upstream queue spillback across junctions.
- **Police contraflow setup delay:** Activating a Police contraflow corridor `p` requires police arrival time `police_travel_s` plus a physical deployment/coning delay `setup_delay_s ∈ {0, 600, 1200} s`. Only for `t >= police_travel_s + setup_delay_s` does corridor capacity double (`2x`) and the emergency priority lane open (`1.15x` free-flow travel time).
- **Exact Integer FIFO Projection:** Cell density ratios map to piecewise-linear travel-time knots at `knot_step_s = 120 s` (including opposing-lane spillover on undivided roads: `1.0x` on undivided, `0.4x` on motorway/trunk) and undergo a forward-pass integer FIFO projection $d_{m+1} \ge \max(d_{\text{free}}, d_m - \Delta t_{\text{knot}})$. With floor-linear interpolation $D_e(t_m + r) = d_m + \lfloor r(d_{m+1} - d_m)/\Delta t_{\text{knot}} \rfloor$, every directed edge is provably strictly FIFO on every integer second $t \in [0, H]$ with $O(1)$ lookup and exact $O(\log M)$ inverse (`latest_dep_for_arrival`).

### A.2 Aggregate Static BPR vs. Dynamic CTM Findings Across All 12 Real Snapshots

Across all 12 real-event snapshots (`997` threatened village-snapshots, `11.1 s` total wall time on 12 workers, `559.2 MB` peak worker RSS):

- **Conservation & Hydrodynamics:** Maximum relative mass-conservation error across all 12 snapshots and all Police regimes is **`1.80e-14`** (floating-point machine precision). Median network size is `996` CTM cells (IQR `[706.8, 1013.5]`), injecting a median `17,709` civilian vehicles (IQR `[11,444, 18,846]`), generating `863,555` total backward junction spillback steps (median `93,403`/snapshot, IQR `[29,593, 95,464]`), and producing a median loaded peak travel-time multiplier of **`5.94x`** (IQR `[5.86x, 6.00x]`, max `8.00x`). Median CTM simulation runtime is `0.410 s`/snapshot (IQR `[0.222, 0.414] s`).
- **Dual-Direction Static BPR Leave-By Error:**
  - *Early-phase pessimism:* Because Static BPR applies `4x` (or `6x`) congestion immediately at `t = 0` before the civilian S-curve surge peaks around `t = 42–49 min`, BPR `4x` **underestimates** the feasible leave-by time by `> 60 s` on **`520 / 997` (`52.16%`)** of threatened villages (BPR `6x`: **`574 / 997 = 57.57%`**) and falsely marks **`48`** CTM-feasible villages as infeasible (BPR `6x`: **`91`** villages). Across snapshots, median absolute leave-by discrepancy is `3.12 min` (max p95 `46.58 min`, max underestimate `52.45 min`, max overestimate `15.30 min`).
  - *Peak-wave optimism & hidden PNR entrapment risk:* Under a `1.5x` fire acceleration shock evaluated across all `762` BPR-4x-feasible village-trips, Static BPR `4x` **overestimates the abort-safe PNR deadline by `> 60 s` on `599 / 762` (`78.61%`)** trips (underestimates on only `25 / 762 = 3.28%`), and **falsely certifies `48 / 762` (`6.30%`)** trips as zero-exposure PNR-safe when Dynamic CTM queue spillback actually creates positive entrapment exposure (concentrated at Camp Fire `08:00 PST`: `48 / 120 = 40.0%`). Conversely, `57 / 762` (`7.48%`) trips flagged as exposed by Static BPR `4x` are actually zero-exposure safe under CTM at `t = 0`.
  - *Direct Physical Replay of BPR-4x Fleet Schedules on Dynamic CTM:* Replaying the `150` trips (`1,197` planned residents) dispatched under Static BPR `4x` on the nominal `1.0x`-fire Dynamic CTM simulated world completes only `137` trips (`1,093` residents, `-104` lost), forces `1` emergency abort, and causes **`4` simulated entrapments** (`1` on Uiseong `14:00 KST`, `2` on Uiseong `15:00 KST`, `1` on Uiseong `21:00 KST`).
- **Police Contraflow Setup-Delay Erosion (`setup_delay_s ∈ {0, 600, 1200} s`):**
  - Mean peak network queue reduction drops monotonically from **`11.92%` (`0 s`)** to **`9.45%` (`600 s`)** to **`4.13%` (`1,200 s`)**. On Camp Fire (`07:30–08:30 PST`), a 20-minute (`1,200 s`) deployment delay activates contraflow *after* the Paradise arterial surge has already reached jam density, erasing **`93%–98%`** of peak queue relief (`25.5% -> 0.5%`, `22.4% -> 0.7%`, `19.9% -> 1.4%`). By `09:00 PST`, fire blocks the primary arterials before even a 10-minute setup finishes (`2.8% -> 0.0% -> 0.0%`).
  - Total certified resident pickups across the 12 snapshots (with physically verified monotonicity guard; raw greedy without the guard exhibits Braess-like drops on `6x` static BPR from `1,192 -> 1,136` due to trip-order shifts):
    - Static BPR `4x`: `1,197 -> 1,253` (`+56` residents from Police); Static BPR `6x`: `1,192 -> 1,272` (`+80` residents).
    - Dynamic CTM: `1,568` unmitigated -> **`1,693` (`+125`)** at `0 s` -> **`1,685` (`+117`)** at `600 s` -> **`1,645` (`+77`)** at `1,200 s` (`38.4%` of dynamic Police pickup gain lost to 20-minute setup delay).

### A.3 Per-Snapshot CTM Hydrodynamics, Setup-Delay Sensitivity, and BPR `4x` Discrepancies

| Snapshot | Threat. Vil. | CTM Cells | Injected / Arrived / Fire-Stranded Veh. | Spillback Junc. Steps | Peak Queue (Veh. @ Time) | Peak Mult. (Mean) | Peak Queue Reduction (`0 / 600 / 1200 s`) | BPR `4x` Leave-By Over / Under (`Med Err`) | Pickups: CTM Base -> Pol `0 / 600 / 1200 s` | `1.5x` PNR: `4x` Over `>60s` / False-Safe | BPR `4x` Replay Entrap. |
|---|---:|---:|---|---:|---|---:|---|---|---|---|---:|
| Uiseong `00:00 KST` | 65 | 1,002 | `19,655 / 17,658 / 1,854` | 95,011 | `11,041 @ 49m` | `5.86x` | `9.9% / 9.0% / 6.9%` | `1 / 39 (5.8m)` | `128 -> 128 / 128 / 128` | `44 / 0` (of 48) | 0 |
| Uiseong `01:00 KST` | 65 | 1,002 | `19,655 / 17,658 / 1,854` | 95,011 | `11,041 @ 49m` | `5.86x` | `9.9% / 9.0% / 6.9%` | `1 / 39 (5.8m)` | `128 -> 128 / 128 / 128` | `44 / 0` (of 48) | 0 |
| Uiseong `12:00 KST` | 60 | 990 | `19,260 / 17,658 / 1,436` | 92,645 | `10,806 @ 49m` | `5.87x` | `10.1% / 9.1% / 7.0%` | `1 / 36 (5.7m)` | `136 -> 144 / 136 / 136` | `38 / 0` (of 43) | 0 |
| Uiseong `14:00 KST` | 55 | 1,026 | `18,708 / 17,790 / 757` | 94,160 | `10,498 @ 49m` | `5.94x` | `10.7% / 9.8% / 7.6%` | `0 / 33 (4.6m)` | `144 -> 157 / 157 / 157` | `37 / 0` (of 42) | **1** |
| Uiseong `15:00 KST` | 49 | 1,066 | `17,257 / 15,096 / 1,968` | 96,824 | `9,375 @ 47m` | `5.51x` | `5.6% / 4.9% / 3.5%` | `3 / 20 (2.9m)` | `160 -> 160 / 160 / 160` | `29 / 0` (of 35) | **2** |
| Uiseong `16:00 KST` | 36 | 1,011 | `15,180 / 13,287 / 1,591` | 47,619 | `8,228 @ 42m` | `5.48x` | `10.5% / 8.2% / 4.3%` | `2 / 6 (0.5m)` | `104 -> 104 / 104 / 104` | `22 / 0` (of 24) | 0 |
| Uiseong `18:00 KST` | 53 | 979 | `18,387 / 17,514 / 420` | 112,447 | `10,614 @ 49m` | `5.95x` | `10.5% / 9.5% / 7.4%` | `0 / 36 (5.8m)` | `168 -> 184 / 184 / 168` | `39 / 0` (of 42) | 0 |
| Uiseong `21:00 KST` | 50 | 1,021 | `18,161 / 17,300 / 186` | 125,836 | `10,479 @ 49m` | `5.99x` | `5.2% / 4.5% / 3.3%` | `0 / 24 (1.5m)` | `160 -> 160 / 160 / 160` | `36 / 0` (of 41) | **1** |
| Camp `07:30 PST` | 144 | 701 | `11,475 / 11,174 / 302` | 19,860 | `2,751 @ 42m` | `6.14x` | `25.5% / 18.4% / 0.5%` | `0 / 71 (1.3m)` | `120 -> 120 / 120 / 120` | `62 / 0` (of 136) | 0 |
| Camp `08:00 PST` | 141 | 706 | `11,350 / 10,267 / 883` | 26,691 | `3,136 @ 44m` | `5.95x` | `22.4% / 16.7% / 0.7%` | `1 / 80 (1.9m)` | `160 -> 160 / 160 / 160` | `102 / 48` (of 120) | 0 |
| Camp `08:30 PST` | 141 | 706 | `11,175 / 9,339 / 1,748` | 30,460 | `3,333 @ 43m` | `6.05x` | `19.9% / 14.4% / 1.4%` | `1 / 75 (2.9m)` | `48 -> 128 / 128 / 112` | `77 / 0` (of 96) | 0 |
| Camp `09:00 PST` | 138 | 707 | `10,829 / 8,133 / 2,582` | 26,991 | `3,199 @ 44m` | `6.25x` | `2.8% / 0.0% / 0.0%` | `1 / 61 (3.3m)` | `112 -> 120 / 120 / 112` | `69 / 0` (of 87) | 0 |
| **Total / Mean** | **997** | **med 996** | — | **863,555** | **med 9,927** | **med 5.94x** | **mean `11.9 / 9.5 / 4.1%`** | **`11 / 520` (`3.1m`)** | **`1,568 -> 1,693 / 1,685 / 1,645`** | **`599 / 48` (of 762)** | **4** |

---

## Part B: 25-Member Stochastic Fire Ensemble Across All 12 Real Snapshots (300 Calibration + 120 Held-Out OOS Worlds)

### B.1 Ensemble Physics, Wind Provenance, and Quantile FIFO Envelope Planning

For each of the 12 real-event snapshots, `src/fire_ensemble.py` generates a reproducible **25-member stochastic fire-arrival calibration ensemble** (`300` real-event worlds total, fixed seed `base_seed = 2026000`) plus **10 independent held-out out-of-sample (OOS) test worlds** (`120` unseen worlds, `base_seed + 99991`) with four coupled physical hazard perturbations:

1. **Observed Wind Anchor:** All 8 Uiseong-Andong snapshots read actual 10 m wind vectors strictly read-only from the ECMWF IFS weather GeoTIFF bands in `/Users/jp/Desktop/wildfire/data/environment/regions/KFS_01/weather/` (`ecmwf_ifs_10m_band_62` through `band_83`, westerly to WSW `4.4–10+ m/s`); all 4 Camp Fire snapshots anchor to the documented NIST TN 2135 Jarbo Gap NE-to-SW downslope wind vector (`(-0.82, -0.57)`, `235°`).
2. **Stratified Wind Speed & Direction Perturbation:** Latin-Hypercube wind speed multiplier $\alpha_m \in [0.85\text{x}, 2.0\text{x}]$ and wind direction shift $\Delta\theta_m \in [-25^\circ, +25^\circ]$ rotating directional spread gradients across the fire perimeter.
3. **Stochastic Downwind Ember Spotting:** Random downwind spot ignitions launched `500 m` to `2,000 m` ahead of the active flaming front (oriented along the rotated wind vector $\mathbf{w}_m$) that ignite secondary elliptical fire runs capable of prematurely blocking roads and severing escape corridors behind ground crews.
4. **Downwind Smoke-Visibility Slowdown Ring:** Road segments within `500 m` and `15 min` (`900 s`) ahead of flame arrival suffer a `50%` driving speed reduction (`2x` travel-time multiplier, projected strictly FIFO onto the CTM profile) before flames block the road.

**Quantile FIFO Envelope Method (`E3`):** Using the `25` calibration CTM + smoke + spotting worlds (with unmitigated traffic so escape guarantees never depend on Police or Forest holds succeeding), `E3` constructs the pointwise quantile FIFO envelope `(g_env(q), d_td_env(q))` (`rank = 0` for `100%` worst-case `E3_cc100`; `rank = 1` for `96% >= 95%` chance-constrained `E3_cc95`), screens Forest Service corridors (`100%` for `E3_cc100`, `>= 96%` for `E3_cc95`) and Police corridors (`>= 96%`) for ensemble crew reachability under realized CTM + smoke traffic, selects ensemble-safe Green Pre-Staging hubs, and routes + PNR-certifies every van trip directly on `(g_env(q)_def, d_td_env(q))` against the unheld escape oracle `EscapeOracleTD(g_env(q), d_td_env(q))`. By FIFO envelope dominance, any multi-trip schedule certified on `(g_env_100_def, d_td_env_100)` guarantees $t_{\text{real}}(m) \le t_{\text{plan}}$ on every edge across all `25` calibration worlds.

### B.2 Aggregate Four-Policy Comparison (`300` Calibration + `120` Held-Out OOS Worlds)

All five policies are evaluated on the exact same threatened village pool, identical fleet parameters (`F = 2` vans, `C_van = 8`, `K = 2` Forest holds, `M = 2` Police corridors, `setup_delay_s = 600 s`), and identical edge-by-edge physical simulation (`verify_trips_on_td_world`) across all `300` calibration worlds and `120` unseen OOS worlds (`232.0 s` wall time on 12 workers, `4,263.6 MB` peak worker RSS):

#### Calibration Ensemble (`300` Real-Event Stochastic Worlds)

| Policy | Zero-Entrapment Worlds (`95%` Wilson CI) | Entrapment Events / Trips Simulated | Safe Aborts | Crew Reachability Survival (`95%` CI) | Non-Neg / Pos Gain Worlds | Planned -> Realized Residents (Sum 12 Snaps) | Per-Snap Realized Med `[IQR]` | Optimism Gap |
|---|---|---:|---:|---|---|---|---:|---:|
| **`E4`: Siloed Human (`H1` + `H_POL`)** | `48 / 300` (**16.0%**, `[12.3, 20.6]%`) | `416 / 3,150` (`13.21%`) | 123 | `37 / 300` (`12.3%`, `[9.1, 16.5]%`) | `21 / 8` | `980 -> 312.4` | `22.5 [19.5, 35.2]` | `68.1%` |
| **`E1`: Deterministic Nominal (`1.0x`, static BPR, no PNR)** | `77 / 300` (**25.7%**, `[21.1, 30.9]%`) | `354 / 3,600` (`9.83%`) | 58 | `271 / 300` (`90.3%`, `[86.5, 93.2]%`) | `208 / 173` | `1,035 -> 554.4` | `43.0 [31.2, 63.2]` | `46.4%` |
| **`E2`: Sprint 6 3-Speed Robust (`2.0x`, static BPR, no smoke/spot)** | `270 / 300` (**90.0%**, `[86.1, 92.9]%`) | `32 / 2,500` (`1.28%`) | 4 | `295 / 300` (`98.3%`, `[96.2, 99.3]%`) | `230 / 228` | `755 -> 714.1` | `63.0 [35.4, 72.9]` | `5.4%` |
| **`E3_cc95`: 95% Chance-Constrained + CTM + Smoke PNR** | **`295 / 300` (98.3%, `[96.2, 99.3]%`)** | **`6 / 2,375` (`0.25%`)** | 3 | `297 / 300` (`99.0%`, `[97.1, 99.7]%`) | **`232 / 231`** | `725 -> 718.1` | **`65.0 [42.7, 71.3]`** | `0.9%` |
| **`E3_cc100`: 100% Quantile Envelope + CTM + Smoke PNR + Green** | **`300 / 300` (100.0%, `[98.7, 100.0]%`)** | **`0 / 2,425` (`0.00%`)** | 0 | **`299 / 300` (`99.7%`, `[98.1, 99.9]%`)** | `227 / 226` | **`736 -> 736.0`** | `64.0 [42.0, 72.0]` | **`0.0%`** |

#### Held-Out Out-of-Sample Generalization (`120` Unseen Real-Event Worlds)

| Policy | OOS Zero-Entrapment (`95%` Wilson CI) | OOS Entrapments / Trips | OOS Safe Aborts | OOS Crew Reachability (`95%` CI) | OOS Realized Residents (Sum 12 Snaps) | OOS Optimism Gap |
|---|---|---:|---:|---|---:|---:|
| **`E4`: Siloed Human** | `23 / 120` (**19.2%**, `[13.1, 27.1]%`) | `160 / 1,260` (`12.70%`) | 47 | `15 / 120` (`12.5%`, `[7.7, 19.6]%`) | `346.5` | `64.6%` |
| **`E1`: Deterministic Nominal** | `34 / 120` (**28.3%**, `[21.0, 37.0]%`) | `138 / 1,440` (`9.58%`) | 27 | `107 / 120` (`89.2%`, `[82.3, 93.6]%`) | `558.3` | `46.1%` |
| **`E2`: Sprint 6 3-Speed Robust** | `107 / 120` (**89.2%**, `[82.3, 93.6]%`) | `14 / 1,000` (`1.40%`) | 4 | `119 / 120` (`99.2%`, `[95.4, 99.9]%`) | `713.2` | `5.5%` |
| **`E3_cc95`: 95% Chance-Constrained** | **`117 / 120` (97.5%, `[92.9, 99.1]%`)** | **`3 / 950` (`0.32%`)** | 5 | `119 / 120` (`99.2%`, `[95.4, 99.9]%`) | `714.6` | `1.4%` |
| **`E3_cc100`: 100% Quantile Envelope** | **`119 / 120` (99.2%, `[95.4, 99.9]%`)** | **`1 / 970` (`0.10%`)** | 2 | `119 / 120` (`99.2%`, `[95.4, 99.9]%`) | **`730.4`** | **`0.8%`** |

Key takeaways:
1. **Strict Pareto Dominance over Every Baseline:** `E3_cc100` achieves statistically significant zero-entrapment gains over Sprint 6 `E2` with non-overlapping 95% Wilson CIs on both calibration (`[98.7%, 100.0%]` vs. `[86.1%, 92.9%]`) and held-out OOS (`[95.4%, 99.9%]` vs. `[82.3%, 93.6%]`), cuts OOS entrapments by **`92.9%`** vs. `E2` (`1` vs. `14`) and **`99.3%`** vs. `E1` (`1` vs. `138`), and simultaneously delivers the **highest realized resident throughput** (`736.0` cal / `730.4` OOS vs. `714.1` / `713.2` for `E2`, `554.4` / `558.3` for `E1`, and `312.4` / `346.5` for `E4`).
2. **Elimination of the Optimism Gap:** Deterministic `E1` promises `1,035` residents but delivers only `554.4` (`46.4%` optimism gap) while suffering `354` entrapments. Siloed human `E4` promises `980` but delivers `312.4` (`68.1%` optimism gap) with `416` entrapments and `12.3%` crew survival because fire-head `H1` corridors are overrun before crews arrive. `E3_cc100` closes the optimism gap to **`0.0%`** on calibration (`736 -> 736.0`) and **`0.8%`** on unseen OOS worlds (`736 -> 730.4`).
3. **Honest Inspection of Residual Failures in `E3_cc100`:**
   - *Single OOS entrapment (`1 / 120`, `1 / 970` trips):* Occurred on `uiseong_choi_raster_20250325T1200Z_2100KST` (`9/10` OOS ZE, mean `120.0` of `124` planned residents), where a random unseen downwind ember spot ignition landed on a late-schedule road segment that had not been struck in any of the `25` calibration worlds.
   - *Single calibration crew-reachability miss (`299 / 300`):* Occurred on `camp_20181108_0800PST` (`24/25`), where both Forest Service corridors (`363`, `98`) survived `25/25` worlds while one Police corridor (`pids = [0, 2]`, screened at `>= 96% = 24/25`) lost reachability in 1 extreme member; because `d_td_env_100` is built conservatively on unmitigated traffic, van entrapment remained `0/25`.

### B.3 Per-Snapshot Ensemble Breakdown Across All 12 Snapshots

| Snapshot | Wind Anchor (Read-Only Source & Unit Vector) | `E4` ZE (`Mean Res`) | `E1` ZE (`Mean Res`) | `E2` ZE (`Mean Res`) | `E3_cc95` ZE (`Mean Res`) | `E3_cc100` ZE (`Mean Res`) | `E3_cc100` OOS ZE |
|---|---|---|---|---|---|---|---|
| Uiseong `00:00 KST` | `ecmwf_ifs_10m_band_62` `(+1.00, +0.00)` | `3/25 (23.9)` | `4/25 (28.3)` | `23/25 (36.2)` | `25/25 (40.8)` | **`25/25 (36.0)`** | **`10/10`** |
| Uiseong `01:00 KST` | `ecmwf_ifs_10m_band_63` `(+1.00, -0.01)` | `1/25 (19.4)` | `6/25 (30.7)` | `23/25 (36.2)` | `24/25 (43.4)` | **`25/25 (44.0)`** | **`10/10`** |
| Uiseong `12:00 KST` | `ecmwf_ifs_10m_band_74` `(+0.90, +0.43)` | `1/25 (10.7)` | `1/25 (22.2)` | `25/25 (33.0)` | `25/25 (29.0)` | **`25/25 (33.0)`** | **`10/10`** |
| Uiseong `14:00 KST` | `ecmwf_ifs_10m_band_76` `(+0.77, +0.64)` | `3/25 (39.2)` | `4/25 (31.4)` | `18/25 (31.5)` | `25/25 (25.0)` | **`25/25 (25.0)`** | **`10/10`** |
| Uiseong `15:00 KST` | `ecmwf_ifs_10m_band_77` `(+0.82, +0.58)` | `3/25 (21.1)` | `8/25 (77.8)` | `25/25 (94.0)` | `25/25 (76.0)` | **`25/25 (76.0)`** | **`10/10`** |
| Uiseong `16:00 KST` | `ecmwf_ifs_10m_band_78` `(+0.83, +0.55)` | `5/25 (19.5)` | `5/25 (31.6)` | `24/25 (75.5)` | `24/25 (77.4)` | **`25/25 (72.0)`** | **`10/10`** |
| Uiseong `18:00 KST` | `ecmwf_ifs_10m_band_80` `(+0.98, +0.19)` | `2/25 (41.9)` | `6/25 (67.4)` | `25/25 (66.0)` | `25/25 (66.0)` | **`25/25 (58.0)`** | **`10/10`** |
| Uiseong `21:00 KST` | `ecmwf_ifs_10m_band_83` `(+1.00, +0.03)` | `4/25 (25.9)` | `5/25 (49.1)` | `23/25 (109.1)` | `24/25 (95.7)` | **`25/25 (124.0)`** | `9/10` |
| Camp `07:30 PST` | `nist_tn2135_jarbo_gap` `(-0.82, -0.57)` | `3/25 (19.5)` | `4/25 (37.1)` | `25/25 (60.0)` | `24/25 (69.8)` | **`25/25 (72.0)`** | **`10/10`** |
| Camp `08:00 PST` | `nist_tn2135_jarbo_gap` `(-0.82, -0.57)` | `1/25 (12.5)` | `7/25 (49.0)` | `9/25 (28.6)` | `25/25 (68.0)` | **`25/25 (68.0)`** | **`10/10`** |
| Camp `08:30 PST` | `nist_tn2135_jarbo_gap` `(-0.82, -0.57)` | `11/25 (33.9)` | `14/25 (68.0)` | `25/25 (72.0)` | `24/25 (63.0)` | **`25/25 (64.0)`** | **`10/10`** |
| Camp `09:00 PST` | `nist_tn2135_jarbo_gap` `(-0.82, -0.57)` | `11/25 (44.8)` | `13/25 (61.8)` | `25/25 (72.0)` | `25/25 (64.0)` | **`25/25 (64.0)`** | **`10/10`** |
| **Total (12 Snaps)** | **8 ECMWF IFS + 4 NIST TN 2135** | **`48/300 (312.4)`** | **`77/300 (554.4)`** | **`270/300 (714.1)`** | **`295/300 (718.1)`** | **`300/300 (736.0)`** | **`119/120`** |

Notice `camp_20181108_0800PST` (peak NE Jarbo Gap ember/smoke surge into Paradise): static 3-speed `E2` collapses to `9/25` zero-entrapment (`28.6` residents), whereas `E3_cc95` and `E3_cc100` both achieve **`25/25` (`100%`) calibration, `10/10` (`100%`) OOS, and `68.0` realized residents (`2.38x` higher throughput than `E2`)**.

---

## Part C: Physical Breakdown Threshold Sweep (Spotting Distance × Smoke Slowdown, 3,200 Worlds)

To isolate the exact physical breakdown threshold of ground PNR abort-safety—and to separate the contribution of **Ensemble PNR** from **Green Pre-Staging**—we ran a full `4 × 4` parameter grid over fixed ember spotting jump distance `d_spot ∈ {500, 1000, 1500, 2000} m` (`4` spot ignitions/world) and smoke-ring speed reduction `s_smoke ∈ {0%, 25%, 50%, 70%}` across four high-intensity real snapshots (`Uiseong 12:00 KST`, `Uiseong 16:00 KST`, `Camp 08:00 PST`, `Camp 08:30 PST`). Each of the `16` grid cells evaluates `100` calibration worlds (`25/snapshot`) plus `100` independent held-out OOS worlds (`25/snapshot`), totaling **`3,200` simulated worlds** (`520.5 s` wall time on 12 workers, `3,734.0 MB` max worker RSS).

### C.1 Pooled `1,600`-World Calibration and `1,600`-World OOS Ablation Summary

| Policy Variant | Calibration Entrapped Worlds (`1,600w`, `95%` Wilson CI) | Cal. Events | Cal. Avg 4-Snap Res. | Held-Out OOS Entrapped Worlds (`1,600w`, `95%` Wilson CI) | OOS Events | OOS Avg 4-Snap Res. |
|---|---:|---:|---:|---:|---:|---:|
| **`E1`: Deterministic Nominal** | `1,314 / 1,600` (`82.12%`, `[80.17, 83.93]%`) | 1,981 | 79.1 | `1,311 / 1,600` (`81.94%`, `[79.98, 83.75]%`) | 1,987 | 79.0 |
| **`E2`: Sprint 6 Static `2.0x` PNR (no smoke/spot)** | `282 / 1,600` (`17.62%`, `[15.84, 19.57]%`) | 289 | 199.4 | `272 / 1,600` (`17.00%`, `[15.24, 18.92]%`) | 273 | 200.2 |
| **`E3_ens_pnr_no_green`: Ensemble PNR (`cc95`) from Default Depots** | `17 / 1,600` (`1.06%`, `[0.66, 1.70]%`) | 19 | 202.1 | `24 / 1,600` (`1.50%`, `[1.01, 2.22]%`) | 26 | 201.6 |
| **`E3_green_plus_ens_pnr`: Green Pre-Staging + Ensemble PNR (`cc100`)** | **`0 / 1,600` (`0.00%`, `[0.00, 0.24]%`)** | **0** | **238.4** | **`7 / 1,600` (`0.44%`, `[0.21, 0.90]%`)** | **7** | **237.7** |

### C.2 Complete `4 × 4` Physical Breakdown Matrix (Held-Out OOS Entrapment Probability, `n = 100` Unseen Worlds/Cell)

| Spotting Jump | Smoke Speed Reduction | `E1` OOS Entrap. `[95% CI]` (`Res`) | `E2` Static PNR OOS Entrap. `[95% CI]` (`Res`) | `E3_noGr` OOS Entrap. `[95% CI]` (`Res`) | `E3_Gr+Ens` OOS Entrap. `[95% CI]` (`Res`) |
|---:|---:|---|---|---|---|
| `500 m` | `-0%` (`1.00x`) | `81% [72.2, 87.5]%` (`87.8`) | `8% [4.1, 15.0]%` (`214.1`) | `3% [1.0, 8.5]%` (`198.1`) | **`1% [0.2, 5.4]%`** (`254.7`) |
| `500 m` | `-25%` (`0.75x`) | `81% [72.2, 87.5]%` (`84.0`) | `14% [8.5, 22.1]%` (`205.3`) | `1% [0.2, 5.4]%` (`207.1`) | **`0% [0.0, 3.7]%`** (`255.4`) |
| `500 m` | `-50%` (`0.50x`) | `81% [72.2, 87.5]%` (`89.8`) | `15% [9.3, 23.3]%` (`202.9`) | `1% [0.2, 5.4]%` (`200.7`) | **`1% [0.2, 5.4]%`** (`222.7`) |
| `500 m` | `-70%` (`0.30x`) | `82% [73.3, 88.3]%` (`78.1`) | `22% [15.0, 31.1]%` (`192.2`) | `0% [0.0, 3.7]%` (`183.7`) | **`0% [0.0, 3.7]%`** (`219.7`) |
| `1,000 m` | `-0%` (`1.00x`) | `77% [67.8, 84.2]%` (`93.1`) | `14% [8.5, 22.1]%` (`205.2`) | `2% [0.6, 7.0]%` (`193.2`) | **`1% [0.2, 5.4]%`** (`238.1`) |
| `1,000 m` | `-25%` (`0.75x`) | `81% [72.2, 87.5]%` (`74.1`) | `15% [9.3, 23.3]%` (`202.6`) | `1% [0.2, 5.4]%` (`190.4`) | **`1% [0.2, 5.4]%`** (`238.7`) |
| `1,000 m` | `-50%` (`0.50x`) | `84% [75.6, 89.9]%` (`73.0`) | `17% [10.9, 25.5]%` (`200.2`) | `1% [0.2, 5.4]%` (`192.0`) | **`0% [0.0, 3.7]%`** (`234.7`) |
| `1,000 m` | `-70%` (`0.30x`) | `87% [79.0, 92.2]%` (`70.4`) | `18% [11.7, 26.7]%` (`198.0`) | `0% [0.0, 3.7]%` (`187.7`) | **`0% [0.0, 3.7]%`** (`243.7`) |
| `1,500 m` | `-0%` (`1.00x`) | `81% [72.2, 87.5]%` (`85.1`) | `15% [9.3, 23.3]%` (`203.6`) | `3% [1.0, 8.5]%` (`210.1`) | **`1% [0.2, 5.4]%`** (`246.7`) |
| `1,500 m` | `-25%` (`0.75x`) | `79% [70.0, 85.8]%` (`77.4`) | `16% [10.1, 24.4]%` (`202.0`) | `1% [0.2, 5.4]%` (`207.4`) | **`0% [0.0, 3.7]%`** (`240.0`) |
| `1,500 m` | `-50%` (`0.50x`) | `82% [73.3, 88.3]%` (`73.4`) | `20% [13.3, 28.9]%` (`194.3`) | `1% [0.2, 5.4]%` (`211.4`) | **`0% [0.0, 3.7]%`** (`224.0`) |
| `1,500 m` | `-70%` (`0.30x`) | `89% [81.4, 93.7]%` (`67.2`) | `23% [15.8, 32.2]%` (`192.0`) | `0% [0.0, 3.7]%` (`184.7`) | **`0% [0.0, 3.7]%`** (`227.7`) |
| `2,000 m` | `-0%` (`1.00x`) | `79% [70.0, 85.8]%` (`84.3`) | `18% [11.7, 26.7]%` (`198.4`) | `3% [1.0, 8.5]%` (`230.0`) | **`2% [0.6, 7.0]%`** (`243.4`) |
| `2,000 m` | `-25%` (`0.75x`) | `79% [70.0, 85.8]%` (`81.4`) | `16% [10.1, 24.4]%` (`202.3`) | `2% [0.6, 7.0]%` (`210.1`) | **`0% [0.0, 3.7]%`** (`248.0`) |
| `2,000 m` | `-50%` (`0.50x`) | `82% [73.3, 88.3]%` (`76.2`) | `17% [10.9, 25.5]%` (`201.3`) | `3% [1.0, 8.5]%` (`212.2`) | **`0% [0.0, 3.7]%`** (`240.7`) |
| `2,000 m` | `-70%` (`0.30x`) | `86% [77.9, 91.5]%` (`68.5`) | `24% [16.7, 33.2]%` (`189.6`) | `2% [0.6, 7.0]%` (`207.1`) | **`0% [0.0, 3.7]%`** (`225.0`) |

### C.3 Exact Physical Breakdown Threshold & Role of Green Pre-Staging

1. **Where Static Ground PNR (`E2`) Breaks Down:** Static uniform-acceleration PNR (`2.0x` fire speed, no spotting, no smoke) crosses a `5%` entrapment failure tolerance immediately at `500 m` spotting with `0%` smoke (`8.0%`, CI `[4.1%, 15.0%]`). Pushing spotting to `1,000 m` OR adding `-25%` smoke speed reduction doubles failure to `14.0%–15.0%`; at `1,500–2,000 m` spotting with `-50%` to `-70%` smoke slowdown, static PNR fails in **`20.0%–24.0%`** of unseen worlds.
2. **Quantifying Green Pre-Staging + Ensemble PNR:** Ensemble PNR alone (`E3_noGr`) eliminates `91.2%` of `E2`'s OOS entrapments (`17.00% -> 1.50%`), but starting from fire-exposed default depots sacrifices throughput (`201.6` residents vs. `237.7`) and still incurs `3.4x` higher OOS entrapment than `E3_Gr+Ens`. Adding **Green Pre-Staging** shrinks OOS entrapment a further `70.8%` down to **`0.44%` (`7/1,600`, CI `[0.21%, 0.90%]`, a `97.4%` reduction vs. `E2` and `99.5%` reduction vs. `E1`)** while boosting realized throughput by **`+36.1` residents (`+17.9%`)** across the four snapshots—even under `-70%` smoke slowdown (`219.7–243.7` residents, `0/400` OOS entrapments across all four `-70%` cells).
3. **Honest Physical Limit of Ground-Only Ensemble PNR:** Even `E3_Gr+Ens` cannot guarantee `0.00%` OOS entrapment under arbitrary finite-sample stochastic ember spotting: across `1,600` unseen worlds, `7` unseen spot ignitions landed on uncalibrated escape segments (`0.44%` OOS violation rate, consistent with finite-sample scenario-optimization bounds for `M = 25` calibration scenarios). At extreme `-70%` smoke reduction, safe ensemble planning also trades `~10%–14%` throughput (`254.7 -> 219.7` at `500 m`; `243.4 -> 225.0` at `2,000 m`) to preserve zero entrapment. Eliminating that residual `~0.4%–0.8%` unseen spotting tail requires live telemetry re-planning or human-reviewed non-ground contingencies beyond Tiers 0–2.

---

## Part D: Independent Verification of Standalone Experiment II Certificates & Test Suite

`verify_coupled_certificate.py` (strictly Python standard library only, zero solver imports) was extended with:
- Full strictly-FIFO integer `D_td` (`graph.D_td` and `defense_claim.D_td_defended`) validation, verifying `d_{m+1} >= d_m - step_s` on every knot and exact `b == a + D_e(a)` on every outbound, inbound, and abort-escape leg,
- Exact time-dependent backward leave-by / baseline infeasibility proof (`PASS (i)`), delayed-graph witness check (`PASS (ii)`), exact 1-second minimality check (`PASS (iii)`), and unheld time-dependent PNR / escape witness check (`PASS (iv)`),
- Part `(vi)` `exp2_physics_ensemble` audit checking CTM mass conservation (`< 1e-6`), non-negative setup delay, smoke-ring parameters (`0 < smoke_speed_factor <= 1.0`), and ensemble Wilson CI consistency.

### D.1 Standalone Experiment II Certificates (`14 / 14 [VALID]`, `36.2 s` total)

| Certificate File | Setup Delay | Tier | Village (`ID`) | Holds / Police | Unheld PNR Phase (`PNR s` / `Exp s`) | Verify Time | Size | Status |
|---|---:|---|---|---|---|---:|---:|---|
| `exp2__uiseong_...0000KST__setup0s__tier_0_baseline__v6718.json` | `0 s` | Tier 0 Baseline | 하화리 (`6718`) | `{}` / `[]` | `full_abort_safe` (`2873 / 0 s`) | `0.723 s` | `9.53 MB` | `[VALID]` |
| `exp2__uiseong_...0000KST__setup600s__tier_0_baseline__v6718.json` | `600 s` | Tier 0 Baseline | 하화리 (`6718`) | `{}` / `[]` | `full_abort_safe` (`2873 / 0 s`) | `0.724 s` | `9.53 MB` | `[VALID]` |
| `exp2__uiseong_...1200KST__setup0s__tier_1_forest_ctm_smoke__v23042.json` | `0 s` | Tier 1 Forest (1-s min) | 관덕리 (`23042`) | `{7: 435}` / `[]` | `outbound` (`2241 / 741 s`) | `1.023 s` | `10.49 MB` | `[VALID]` |
| `exp2__uiseong_...1200KST__setup600s__tier_1_forest_ctm_smoke__v23042.json` | `600 s` | Tier 1 Forest (1-s min) | 관덕리 (`23042`) | `{7: 435}` / `[]` | `outbound` (`2241 / 741 s`) | `1.022 s` | `10.49 MB` | `[VALID]` |
| `exp2__uiseong_...1200KST__setup1200s__tier_1_forest_ctm_smoke__v23042.json` | `1200 s` | Tier 1 Forest (1-s min) | 관덕리 (`23042`) | `{7: 435}` / `[]` | `outbound` (`2241 / 741 s`) | `0.942 s` | `10.49 MB` | `[VALID]` |
| `exp2__uiseong_...1400KST__setup600s__tier_2_police_ctm_smoke__v1018.json` | `600 s` | Tier 2 Police CTM | 후평리 (`1018`) | `{}` / `[0, 1]` | `outbound` (`2563 / 727 s`) | `0.573 s` | `19.56 MB` | `[VALID]` |
| `exp2__uiseong_...1800KST__setup600s__tier_0_baseline__v23042.json` | `600 s` | Tier 0 Baseline | 관덕리 (`23042`) | `{}` / `[]` | `outbound` (`3523 / 643 s`) | `0.621 s` | `10.04 MB` | `[VALID]` |
| `exp2__camp_...0730PST__setup600s__tier_1_forest_ctm_smoke__v14024.json` | `600 s` | Tier 1 Forest (1-s min) | Hoffman Rd (`14024`) | `{845: 2324}` / `[]` | `outbound` (`2470 / 2466 s`) | `0.279 s` | `3.82 MB` | `[VALID]` |
| `exp2__camp_...0800PST__setup0s__tier_1_forest_ctm_smoke__v13923.json` | `0 s` | Tier 1 Forest (1-s min) | Genevieve Ln (`13923`) | `{8: 217}` / `[]` | `outbound` (`2579 / 677 s`) | `0.434 s` | `3.90 MB` | `[VALID]` |
| `exp2__camp_...0800PST__setup600s__tier_1_forest_ctm_smoke__v13923.json` | `600 s` | Tier 1 Forest (1-s min) | Genevieve Ln (`13923`) | `{8: 217}` / `[]` | `outbound` (`2579 / 677 s`) | `0.431 s` | `3.90 MB` | `[VALID]` |
| `exp2__camp_...0830PST__setup0s__tier_2_police_ctm_smoke__v12536.json` | `0 s` | Tier 2 Police CTM | Pentz Rd (`12536`) | `{}` / `[0, 2]` | `full_abort_safe` (`3439 / 0 s`) | `0.310 s` | `6.50 MB` | `[VALID]` |
| `exp2__camp_...0830PST__setup600s__tier_1_forest_ctm_smoke__v12606.json` | `600 s` | Tier 1 Forest (1-s min) | Eden Roc Dr (`12606`) | `{839: 2116}` / `[]` | `outbound` (`2626 / 985 s`) | `0.422 s` | `3.96 MB` | `[VALID]` |
| `exp2__camp_...0830PST__setup1200s__tier_1_forest_ctm_smoke__v12606.json` | `1200 s` | Tier 1 Forest (1-s min) | Eden Roc Dr (`12606`) | `{839: 2116}` / `[]` | `outbound` (`2626 / 985 s`) | `0.282 s` | `3.96 MB` | `[VALID]` |
| `exp2__camp_...0900PST__setup600s__tier_0_baseline__v11790.json` | `600 s` | Tier 0 Baseline | Bille Rd (`11790`) | `{}` / `[]` | `full_abort_safe` (`3107 / 0 s`) | `0.405 s` | `4.00 MB` | `[VALID]` |

Verification statistics across the 14 Experiment II certificates: **`14 / 14 [VALID]`**, median verify time **`0.503 s`** (p95 `1.022 s`, max `1.023 s`), median size `8.02 MB` (range `3.82–19.56 MB`, total `110.19 MB`). Running `verify_coupled_certificate.py results/certificates/*.json` across the full repository validates all **`54 / 54` (`100.0%`)** certificates (`40` prior + `14` Experiment II) with zero regressions.

### D.2 Unit & Adversarial Verification Suite (`tests/test_ctm_and_ensemble.py`)

Six new dedicated tests verify:
1. CTM strict mass conservation (`< 1e-9`) and backward queue spillback across merge/diverge junctions,
2. Exhaustive second-by-second FIFO invariance and `latest_dep_for_arrival` exactness on piecewise-linear integer knots,
3. Police contraflow setup-delay monotonicity (`0 s <= 600 s <= 1200 s < unmitigated`),
4. Exact FIFO time-dependent round-trip & 1-second minimal hold certification,
5. Bit-for-bit ensemble RNG reproducibility and smoke-ring PNR tightening,
6. Standalone `verify_coupled_certificate.py` acceptance of valid Exp II certificates and rejection of five adversarial mutants (non-FIFO knot violation, corrupted CTM mass conservation, invalid smoke speed factor, corrupted `b != a + D_e(a)` leg timing, and weakened 1-s minimality).

---

## Limitations and Operational Boundaries

1. **Macroscopic CTM Abstraction:** CTM models arterial queues at cell resolution (`~350 m`, `10 s` time step) using public OSM/Overture road classes and logistic S-curve civilian departure waves without microscopic lane-changing, signal-phase timing, or real-time probe telemetry; operational deployment requires human review and calibration against local traffic management feeds.
2. **Ensemble Coupling Structure:** In the `300`-world and `3,200`-world evaluations, civilian CTM wave dynamics are re-simulated under each realized world's fire blocking and surviving Police corridors, then modulated by each world's downwind smoke ring. Secondary spot ignitions are modeled as independent elliptical ignitions parameterized by wind vector and jump distance rather than coupled atmospheric plume-lofting CFD.
3. **Finite-Sample OOS Spotting Tail:** As documented in Parts B and C, a `25`-member calibration ensemble leaves a `0.44%–0.83%` out-of-sample entrapment tail when random `500–2,000 m` ember spots strike uncalibrated segments. All outputs are decision-support certificates subject to human review and live incident command oversight.
