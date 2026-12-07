# Experiment III: Reviewer-Proofing Ablations, Scenario-Optimization Convergence, Closed-Loop Online Replanning, and Cross-Topology Generalization

**Scope:** Tiers 0, 1, and 2 (Coupled Assisted Evacuation, Forest Service Corridor Defense, Police Contraflow / Priority-Lane Traffic Control, Abort-Safe Point-of-No-Return Certification, and Closed-Loop Live Telemetry Replanning).  
**Environment:** Apple Silicon macOS (15 cores, 24 GB RAM), Python `3.13.13`, `numpy 2.5.0`, `scipy 1.18.0`. Note on data provenance: `/Users/jp/Desktop/wildfire` was not present on this host; `src/data_loader.py` and `src/fire_ensemble.py` fell back strictly read-only to the local `/Users/jp/wildfireguardian-forecast/` Choi 375 m `KFS_01_pswt_ok_toa.tif` arrival raster (clipped to `[128.55, 128.85]` longitude) and exact cached ECMWF IFS 10 m anchor wind vectors, verified bit-for-bit against Experiment II (`20,671/20,671` and `29,553/29,553` blocked edges on Uiseong 18:00 & 21:00 KST, and exact `107/120` `E2` / `119/120` `E3_cc100` open-loop OOS reproduction).  
**Reproducibility Artifacts:**
- Part A (Scenario-Optimization Convergence, `800` OOS worlds): [`results/exp3_ensemble_convergence.json`](results/exp3_ensemble_convergence.json) | [`scripts/run_exp3_ensemble_convergence.py`](scripts/run_exp3_ensemble_convergence.py)
- Part B (Closed-Loop Online Replanning, `120` held-out Exp II OOS worlds): [`results/exp3_closed_loop_replanning.json`](results/exp3_closed_loop_replanning.json) | [`scripts/run_exp3_closed_loop_replanning.py`](scripts/run_exp3_closed_loop_replanning.py)
- Part C (Resource & Parameter Sensitivity Ablation, `56` cells): [`results/exp3_sensitivity_ablation.json`](results/exp3_sensitivity_ablation.json) | [`scripts/run_exp3_sensitivity_ablation.py`](scripts/run_exp3_sensitivity_ablation.py)
- Part D (Cross-Topology Generalization, `3 × 20k`-edge archetypes + `36` verified certificates): [`results/exp3_topology_generalization.json`](results/exp3_topology_generalization.json) | `results/certificates/exp3__*.json` | [`scripts/run_exp3_topology_generalization.py`](scripts/run_exp3_topology_generalization.py)
- Tests & Independent Verifier: [`tests/test_exp3_reviewer_proof.py`](tests/test_exp3_reviewer_proof.py) (`52/52` full repo pytest pass) | [`verify_coupled_certificate.py`](verify_coupled_certificate.py) (`90/90` repo certificates `[VALID]`, `36/36` Exp III `[VALID]`)

---

## Executive Summary

| Experiment III Component | Scale & Compute | Headline Quantitative Model Output (In Simulated Scenarios) |
|---|---|---|
| **Part A: Scenario-Optimization Sample Complexity (`M ∈ {10, 25, 50, 100}`)** | `4` reconstructed snapshots × `200` fixed simulated OOS worlds (`800` simulated OOS worlds), `778.9 s` wall, `3,167.5 MB` max worker RSS | In simulated scenarios on reconstructed fire timing, OOS entrapment drops from **`136/800` (`17.00%`, CI `[14.56, 19.76]%`)** under static `E2` (`M=0`) to **`2/800` (`0.25%`)** at `M=10`, **`3/800` (`0.38%`)** at `M=25`, and **`0/800` (`0.00%`, 95% Wilson CI `[0.00, 0.48]%` in simulated scenarios)** at both `M=50` (`53.4 s` mean cal) and `M=100` (`104.6 s` mean cal), with effective support complexity $\hat{d}=(M+1)\hat{\epsilon} \le 0.10 \ll 1$. Simulated realized throughput does not collapse: `226.9 -> 222.9 -> 219.0 -> 211.0` residents (`93.0%` retention from `M=10` to `M=100`, all beating `E2`'s `196.7` residents), and optimism gap falls from `14.84%` (`E2`) to `0.00%` (`M=50, 100`). |
| **Part B: Closed-Loop Online Replanning (`Δ = 300 s / 600 s`)** | All `120` held-out Exp II simulated OOS worlds (`12` reconstructed snapshots), `1,100.5 s` wall, `1,939.5 MB` max worker RSS | In simulated scenarios, strictly causal (zero-clairvoyance) live telemetry replanning closes the residual `E3_cc100` spotting tail from **`119/120` (`99.2%`, `1` entrapment)** to **`120/120` (`100.0%`, 95% Wilson CI `[96.9, 100.0]%`, `0` entrapments in simulated scenarios)** at both `600 s` and `300 s` cadences, with online replanning latency **`178.6 ms` median / `408.2 ms` p95 / `1,045.2 ms` max** (`287×` faster than the `300 s` cadence). Closed-loop `E2` cuts simulated entrapments from `14` to `4` (`600 s`) and `3` (`300 s`) but still fails on Uiseong `14:00 KST` (`3/10` entrapments), proving both ensemble pre-planning and closed-loop recourse are required in these scenarios. |
| **Part C: Resource & Parameter Sensitivity Ablation (`F, K, τ_load, L`)** | `4` reconstructed snapshots × `14` cells (`56` cells total) under Dynamic CTM + Severe BPR MILP, `698.7 s` wall, `1,469.6 MB` max worker RSS | **`0` monotonicity violations** across the entire ablation grid. Fleet sweep (`F ∈ {1, 2, 4, 8}`) scales `258 -> 407 -> 593 -> 817` simulated residents (`33 -> 53 -> 82 -> 113` pickups), exposing saturation on Uiseong `18:00 KST` (`100.0%` of feasible threatened demand served at `F=8`, `3.0` marginal res/van) while Camp Fire remains van-limited (`28.7%–29.6%` served at `F=8`). Corridor sweep confirms `L = 1,000 m` under `G3r` is the structural sweet spot (`403` res, `6` trapped rescued vs. `394` at `500 m` and `5` trapped at `2,000 m`). |
| **Part D: Cross-Topology Generalization (`3 × 20k`-Edge Archetypes)** | `T1` Canyon (`100.0%` single-exit), `T2` Coastal (`85.5%`), `T3` Suburban Grid (`0.0%`), `75` cal + `30` simulated OOS worlds + `36` certificates, `316.6 s` wall, `1,565.5 MB` max worker RSS | In simulated scenarios across all 3 synthetic topologies, **`E3_cc100`** achieves **`75/75` (`100.0%`, CI `[95.1, 100.0]%`)** calibration and **`30/30` (`100.0%`, CI `[88.6, 100.0]%`, `0` entrapments in simulated scenarios)** held-out OOS zero-entrapment (`337.6` OOS residents, `0.7%` optimism gap), outperforming `E2` (`27/30`, `3` entrapments, `289.7` res), `E1` (`13/30`, `23` entrapments, `249.9` res), and `E4` (`9/30`, `27` entrapments, `45.2` res, `0/30` crew reachability). All **`36/36` (`100.0%`)** exported `exp3__*.json` certificates pass standalone zero-solver-import `verify_coupled_certificate.py` (median `0.431 s`, max `0.538 s`). |

---

## Part A: Scenario-Optimization Sample Complexity Sweep (`M ∈ {10, 25, 50, 100}`)

To test out-of-sample convergence of the pointwise FIFO quantile envelope (`E3_cc100`: `rank = 0` block/travel-time envelope + Dynamic CTM + smoke ring + Green Pre-Staging + 100% Forest reachability + $\ge 95\%$ Police reachability), we calibrated `E3_cc100` on $M \in \{10, 25, 50, 100\}$ Latin-Hypercube stochastic members (`base_seed = 2026000`) and evaluated every resulting static plan on the exact same fixed held-out test set of **200 unseen OOS worlds per snapshot** (`oos_base_seed = 5025999`, **800 unseen OOS worlds total**) across four high-intensity real snapshots (`Uiseong 12:00 KST`, `Uiseong 18:00 KST`, `Camp 08:00 PST`, `Camp 09:00 PST`). Total runtime: `778.9 s` (`4` workers, `3,167.45 MB` max worker RSS).

### A.1 Pooled 800-World OOS Convergence & Calibration Wall-Clock Scaling

| Calibration Size (`M`) | OOS Entrapped Worlds (`800w`, `95%` Wilson CI) | OOS Zero-Entrapment (`95%` CI) | Entrap. Events / Trips | OOS Safe Aborts | OOS Crew Reachability (`95%` CI) | Planned -> OOS Realized Res. (`4`-Snap Sum) | OOS Optimism Gap | Mean Cal. Wall Time (`Gen / CTM / Plan`) | Effective Support $\hat{d} = (M+1)\hat{\epsilon}$ |
|---|---:|---|---:|---:|---|---:|---:|---|---:|
| **`E2` Static (`M=0`)** | `136 / 800` (`17.00%`, `[14.56, 19.76]%`) | `83.00%` `[80.24, 85.44]%` | `136 / 6,200` | 16 | `796 / 800` (`99.50%`, `[98.72, 99.81]%`) | `231 -> 196.7` | `14.84%` | `0.77 s` (`0.0 / 0.0 / 0.8 s`) | — |
| **`E3_cc100` (`M=10`)** | `2 / 800` (`0.25%`, `[0.07, 0.91]%`) | `99.75%` `[99.09, 99.93]%` | `2 / 6,000` | 1 | `794 / 800` (`99.25%`, `[98.37, 99.66]%`) | `227 -> 226.9` | `0.05%` | `10.35 s` (`3.9 / 5.3 / 1.2 s`) | `0.028` |
| **`E3_cc100` (`M=25`)** | `3 / 800` (`0.38%`, `[0.13, 1.10]%`) | `99.62%` `[98.90, 99.87]%` | `3 / 6,000` | 1 | `795 / 800` (`99.38%`, `[98.54, 99.73]%`) | `223 -> 222.9` | `0.04%` | `25.53 s` (`9.3 / 14.1 / 2.2 s`) | `0.098` |
| **`E3_cc100` (`M=50`)** | **`0 / 800` (`0.00%`, `[0.00, 0.48]%`)** | **`100.00%` `[99.52, 100.00]%`** | **`0 / 5,800`** | **0** | **`800 / 800` (`100.00%`, `[99.52, 100.00]%`)** | **`219 -> 219.0`** | **`0.00%`** | **`53.43 s`** (`21.7 / 29.0 / 2.8 s`) | **`0.000`** |
| **`E3_cc100` (`M=100`)** | **`0 / 800` (`0.00%`, `[0.00, 0.48]%`)** | **`100.00%` `[99.52, 100.00]%`** | **`0 / 5,600`** | **0** | `796 / 800` (`99.50%`, `[98.72, 99.81]%`) | `211 -> 211.0` | **`0.00%`** | `104.58 s` (`36.1 / 62.6 / 5.9 s`) | **`0.000`** |

### A.2 Per-Snapshot Breakdown (`200` Unseen OOS Worlds per Snapshot)

| Snapshot | `E2 (M=0)` Entrap. (`Res`) | `M=10` Entrap. (`Res`, `Cal s`) | `M=25` Entrap. (`Res`, `Cal s`) | `M=50` Entrap. (`Res`, `Cal s`) | `M=100` Entrap. (`Res`, `Cal s`) |
|---|---|---|---|---|---|
| Uiseong `12:00 KST` | `0/200` (`33.0`) | `2/200` (`28.9`, `15.1 s`) | `3/200` (`32.9`, `39.5 s`) | **`0/200`** (`29.0`, `84.0 s`) | **`0/200`** (`29.0`, `149.5 s`) |
| Uiseong `18:00 KST` | `0/200` (`66.0`) | **`0/200`** (`66.0`, `16.1 s`) | **`0/200`** (`58.0`, `40.5 s`) | **`0/200`** (`58.0`, `83.5 s`) | **`0/200`** (`58.0`, `161.7 s`) |
| Camp `08:00 PST` | `136/200` (`25.8`) | **`0/200`** (`68.0`, `5.2 s`) | **`0/200`** (`68.0`, `11.0 s`) | **`0/200`** (`68.0`, `22.9 s`) | **`0/200`** (`60.0`, `53.7 s`) |
| Camp `09:00 PST` | `0/200` (`72.0`) | **`0/200`** (`64.0`, `5.0 s`) | **`0/200`** (`64.0`, `11.2 s`) | **`0/200`** (`64.0`, `23.2 s`) | **`0/200`** (`64.0`, `53.3 s`) |

**Key Findings & Scenario-Optimization Interpretation:**
1. **Empirical Convergence Without Throughput Collapse:** Relative to static `E2` (`136/800 = 17.00%`), even `M=10` cuts OOS entrapment by `98.5%` (`2/800 = 0.25%`), and `M=50` and `M=100` achieve **`0/800` (`0.00%`, 95% Wilson CI `[0.00%, 0.48%]`)** while retaining `96.5%` (`219.0/226.9`) and `93.0%` (`211.0/226.9`) of `M=10` realized throughput—and strictly exceeding `E2`'s realized throughput (`196.7`) at every `M`.
2. **Consistency with Scenario-Optimization Theory ($O(1/M)$):** Under Calafiore–Campi scenario optimization, expected violation satisfies $\mathbb{E}[\epsilon(M)] \le d / (M + 1)$. Because the pointwise FIFO quantile envelope takes componentwise extremes on a monotone lattice (low effective support rank), empirical $\hat{d} = (M+1)\hat{\epsilon}$ stays below `0.10` across all `M` (`0.028` at `M=10`, `0.098` at `M=25`, `0.000` at `M=50, 100`). Note honestly that because `M=10` (`2/800`) and `M=25` (`3/800`) both lie inside overlapping rare-event CIs (`[0.07, 0.91]%` vs. `[0.13, 1.10]%`), a log-log fit over only those two nonzero points is noise-dominated; the decisive empirical transition is the drop to `0/800` at `M >= 50`.
3. **Practical Calibration Sweet Spot (`M=50`):** Calibration scales linearly at `~1.04 s/member` (`10.3 s -> 25.5 s -> 53.4 s -> 104.6 s`), with CTM simulation accounting for `51%–60%` of runtime and envelope/planning `< 6 s` even at `M=100`. Thus `M=50` delivers `0/800` OOS entrapments, `800/800` crew survival, and `0.00%` optimism gap in under one minute (`53.4 s` mean, `84.0 s` max on 43k-edge Uiseong).

---

## Part B: Closed-Loop Rolling-Horizon Online Replanning (Closing the Residual Tail)

To test whether strictly causal live telemetry closes the residual finite-sample spotting tail (`1/120` in `E3_cc100` and `14/120` in `E2`), we simulated discrete-event closed-loop execution across **all 120 held-out OOS stochastic worlds from Experiment II** (`12` real snapshots × `10` unseen OOS worlds, `cal_base_seed = 2026000`, `oos_base_seed = 3025983`) at telemetry cadences $\Delta_{\text{replan}} \in \{600\text{ s (10 min)}, 300\text{ s (5 min)}\}$ (`1,100.5 s` wall on `6` workers, `1,939.5 MB` max worker RSS).

**Zero-Clairvoyance Telemetry Protocol:** At each cadence tick $t_{\text{tel}} = k \Delta_{\text{replan}}$, the replanner assimilates *only* physically observed history on $[0, t_{\text{tel}}]$: (1) edges/nodes already blocked at $\le t_{\text{tel}}$, (2) causal 95th-percentile empirical flank acceleration $\hat{\alpha}_{\text{obs}}(t_{\text{tel}})$ computed solely from roads already burned in $[60, t_{\text{tel}}]$, (3) already-ignited spot fires ($t_{\text{ign}} \le t_{\text{tel}}$) projected forward via the elliptical spread equation (future ignitions $t_{\text{ign}} > t_{\text{tel}}$ remain strictly invisible, verified by `test_causal_telemetry_zero_clairvoyance`), (4) overrun Forest holds dropped at $\le t_{\text{tel}}$, and (5) live probe travel-time slowdowns observed at $t_{\text{tel}}$ projected FIFO onto future knots. Whenever live telemetry invalidates an active outbound/loading/inbound leg or PNR safety condition, the van executes a proactive abort or inbound reroute and idle vans immediately re-dispatch from their safe shelter via PNR-gated online replanning.

### B.1 Aggregate 120-World Held-Out OOS Comparison (Open-Loop vs. Closed-Loop)

| Policy & Cadence | OOS Zero-Entrapment (`120w`, `95%` Wilson CI) | OOS Total Entrapments | OOS Safe Aborts (`Proactive / Reactive`) | OOS Realized Res. (`12`-Snap Sum) | Replan Calls | Online Replan Latency (`Med / p95 / Max`) |
|---|---:|---:|---|---:|---:|---|
| **`OpenLoop_E2`** (Static `2.0x` PNR) | `107 / 120` (`89.2%`, `[82.3, 93.6]%`) | `14` | `4` (`0 / 4`) | `713.2` | `0` | — |
| **`OpenLoop_E3_cc100`** (`M=25` + Green) | `119 / 120` (`99.2%`, `[95.4, 99.9]%`) | `1` | `2` (`0 / 2`) | **`730.4`** | `0` | — |
| **`ClosedLoop_E2_600s`** (`10 min` cadence) | `116 / 120` (`96.7%`, `[91.7, 98.7]%`) | `4` | `61` (`61 / 0`) | `662.3` | `2,352` | `244.9 / 479.1 / 778.0 ms` |
| **`ClosedLoop_E2_300s`** (`5 min` cadence) | `117 / 120` (`97.5%`, `[92.9, 99.1]%`) | `3` | `47` (`47 / 0`) | `669.7` | `4,582` | `238.6 / 473.5 / 815.3 ms` |
| **`ClosedLoop_E3_600s`** (`10 min` cadence) | **`120 / 120` (`100.0%`, `[96.9, 100.0]%`)** | **`0`** | `78` (`78 / 0`) | `627.0` | `2,443` | `184.2 / 425.0 / 951.9 ms` |
| **`ClosedLoop_E3_300s`** (`5 min` cadence) | **`120 / 120` (`100.0%`, `[96.9, 100.0]%`)** | **`0`** | `72` (`72 / 0`) | `637.8` | `4,781` | **`178.6 / 408.2 / 1,045.2 ms`** |

### B.2 Per-Snapshot OOS Entrapments & Realized Residents (`10` Unseen Worlds/Snapshot)

| Snapshot | `OpenLoop_E2` ZE (`Ent`, `Res`) | `OpenLoop_E3` ZE (`Ent`, `Res`) | `ClosedLoop_E2_300s` ZE (`Ent`, `Res`) | `ClosedLoop_E3_600s` ZE (`Ent`, `Res`) | `ClosedLoop_E3_300s` ZE (`Ent`, `Res`) |
|---|---|---|---|---|---|
| Uiseong `00:00 KST` | `8/10` (`2`, `34.9`) | `10/10` (`0`, `36.0`) | `10/10` (`0`, `31.0`) | **`10/10`** (`0`, `32.2`) | **`10/10`** (`0`, `31.4`) |
| Uiseong `01:00 KST` | `9/10` (`2`, `35.7`) | `10/10` (`0`, `44.0`) | `10/10` (`0`, `30.2`) | **`10/10`** (`0`, `34.6`) | **`10/10`** (`0`, `35.8`) |
| Uiseong `12:00 KST` | `10/10` (`0`, `33.0`) | `10/10` (`0`, `33.0`) | `10/10` (`0`, `31.5`) | **`10/10`** (`0`, `32.1`) | **`10/10`** (`0`, `34.5`) |
| Uiseong `14:00 KST` | `7/10` (`3`, `31.2`) | `10/10` (`0`, `25.0`) | `7/10` (`3`, `27.6`) | **`10/10`** (`0`, `22.8`) | **`10/10`** (`0`, `22.4`) |
| Uiseong `15:00 KST` | `10/10` (`0`, `92.4`) | `10/10` (`0`, `74.4`) | `10/10` (`0`, `89.4`) | **`10/10`** (`0`, `74.4`) | **`10/10`** (`0`, `74.4`) |
| Uiseong `16:00 KST` | `10/10` (`0`, `76.0`) | `10/10` (`0`, `72.0`) | `10/10` (`0`, `75.6`) | **`10/10`** (`0`, `72.0`) | **`10/10`** (`0`, `72.0`) |
| Uiseong `18:00 KST` | `10/10` (`0`, `66.0`) | `10/10` (`0`, `58.0`) | `10/10` (`0`, `50.0`) | **`10/10`** (`0`, `50.9`) | **`10/10`** (`0`, `50.0`) |
| Uiseong `21:00 KST` | `9/10` (`1`, `109.6`) | `9/10` (`1`, `120.0`) | `10/10` (`0`, `119.2`) | **`10/10`** (`0`, `99.2`) | **`10/10`** (`0`, `107.7`) |
| Camp `07:30 PST` | `10/10` (`0`, `60.0`) | `10/10` (`0`, `72.0`) | `10/10` (`0`, `52.8`) | **`10/10`** (`0`, `56.8`) | **`10/10`** (`0`, `57.6`) |
| Camp `08:00 PST` | `4/10` (`6`, `30.4`) | `10/10` (`0`, `68.0`) | `10/10` (`0`, `39.2`) | **`10/10`** (`0`, `53.6`) | **`10/10`** (`0`, `53.6`) |
| Camp `08:30 PST` | `10/10` (`0`, `72.0`) | `10/10` (`0`, `64.0`) | `10/10` (`0`, `60.8`) | **`10/10`** (`0`, `43.2`) | **`10/10`** (`0`, `40.8`) |
| Camp `09:00 PST` | `10/10` (`0`, `72.0`) | `10/10` (`0`, `64.0`) | `10/10` (`0`, `62.4`) | **`10/10`** (`0`, `55.2`) | **`10/10`** (`0`, `57.6`) |
| **Total (`120` Worlds)** | **`107/120` (`14`, `713.2`)** | **`119/120` (`1`, `730.4`)** | **`117/120` (`3`, `669.7`)** | **`120/120` (`0`, `627.0`)** | **`120/120` (`0`, `637.8`)** |

**Key Findings & Honest Tradeoffs:**
1. **Exact Elimination of the Residual Spotting Tail:** On the exact Experiment II failure world (`uiseong_choi_raster_20250325T1200Z_2100KST`, OOS `m=0`, wind `1.973x`, shift `-14.16°`, 4 spot ignitions by `1,309 s`), open-loop `E3_cc100` entrapped Van 1 at `t = 10,058 s` on edge `24843` (`B_true = 9,861 s < B_env100 = 10,575 s`). Under closed-loop causal telemetry, both `600 s` and `300 s` cadences detect the accelerated downwind flank and active spots hours earlier, trigger `2` proactive aborts, and achieve **`0` entrapments** (`120` residents at `600 s`, `105` residents at `300 s`).
2. **Why Replanning Alone Cannot Replace Ensemble Certification:** Adding 5-minute online replanning to static `E2` cuts entrapments by `78.6%` (`14 -> 3`), but `ClosedLoop_E2_300s` still suffers **`3/10` entrapments on Uiseong `14:00 KST`** because static `E2` dispatches vans into CTM+smoke-exposed corridors before the first telemetry update can pull them back. Only combining `E3_cc100` with closed-loop replanning hits `120/120` (`0` entrapments, `0` reactive road-edge aborts).
3. **Live Operational Feasibility & Honest Conservatism Cost:** Across `4,781` online replans (`ClosedLoop_E3_300s`), latency is **`178.6 ms` median / `408.2 ms` p95 / `1,045.2 ms` max**—more than **`280×` faster** than the `300 s` cadence on 43k-edge graphs. The honest cost of strictly causal worst-flank (`p95`) tightening is `72` proactive aborts (`0.60`/world), trading `12.7%` of `OpenLoop_E3_cc100`'s realized throughput (`730.4 -> 637.8` residents at `300 s`; `627.0` at `600 s`). Faster `300 s` replanning recovers `+10.8` residents over `600 s` with fewer aborts (`72` vs. `78`).

---

## Part C: Full Resource & Parameter Sensitivity Ablation (`56` Cells, Zero Monotonicity Violations)

Across four representative snapshots (`Uiseong 12:00 KST`, `Uiseong 18:00 KST`, `Camp 08:00 PST`, `Camp 09:00 PST`) under Dynamic CTM hydrodynamics (with Static Severe BPR Exact MILP cross-checks on `F` and `K`), we swept all four operational parameters (`F ∈ {1, 2, 4, 8}`, `K ∈ {0, 1, 2, 3}`, `τ_load ∈ {300, 600, 900} s`, `L ∈ {500, 1000, 2000} m` under `G3r`). Every single emitted trip was recomputed edge-by-edge (`0` entrapments in simulated scenarios, `0` aborts, `100%` completion). Total runtime: `698.7 s` (`4` workers, `1,469.64 MB` max worker RSS); **`total_monotonicity_violations = 0` across all `56` cells**.

### C.1 Fleet Size Sweep (`F ∈ {1, 2, 4, 8}` Vans, `K=2`, `τ_load=600 s`, `L=1,000 m`)

| Snapshot (`Feas. Demand / Threat. Demand`) | `F=1` `Pk / Trap / Res` (`Marg/v`) | `F=2` `Pk / Trap / Res` (`Marg/v`) | `F=4` `Pk / Trap / Res` (`Marg/v`) | `F=8` `Pk / Trap / Res` (`Marg/v`) | Saturation Regime at `F=8` |
|---|---|---|---|---|---|
| Uiseong `12:00 KST` (`149 / 376` res) | `6 / 1 / 48` (`48.0`) | `11 / 2 / 80` (`32.0`) | `17 / 2 / 112` (`16.0`) | `22 / 3 / 144` (`8.0`) | `96.6%` of feasible demand (`van -> corridor transition`) |
| Uiseong `18:00 KST` (`165 / 286` res) | `10 / 0 / 74` (`74.0`) | `15 / 0 / 111` (`37.0`) | `23 / 0 / 153` (`21.0`) | **`26 / 0 / 165`** (`3.0`) | **`100.0%` saturated (`corridor/fire-limited`)** |
| Camp `08:00 PST` (`1,004 / 1,084` res) | `8 / 0 / 64` (`64.0`) | `15 / 1 / 120` (`56.0`) | `25 / 1 / 196` (`38.0`) | `37 / 1 / 288` (`23.0`) | `28.7%` of feasible demand (`van-limited`) |
| Camp `09:00 PST` (`744 / 1,288` res) | `9 / 1 / 72` (`72.0`) | `12 / 3 / 96` (`24.0`) | `17 / 3 / 132` (`18.0`) | `28 / 3 / 220` (`22.0`) | `29.6%` of feasible demand (`van-limited`) |
| **4-Snap Sum (CTM)** | **`33 / 2 / 258`** | **`53 / 6 / 407`** | **`82 / 6 / 593`** | **`113 / 7 / 817`** | **0 monotonicity violations** |
| **4-Snap Sum (BPR-MILP Cross-Check)** | `27 / — / 206` | `48 / — / 340` | `70 / — / 480` | `98 / — / 667` | **0 monotonicity violations** |

*Fleet Saturation Insight:* On Uiseong `18:00 KST`, marginal residents per added van fall sharply from `74.0` (`F=1`) to `37.0` (`F=2`), `21.0` (`F=4`), and **`3.0` (`F=8`)**, hitting **`165/165` (`100.0%`)** of `K=2`-feasible threatened demand—the exact physical transition from van-limited to road/corridor-limited (the remaining `121` threatened residents sit in fire-blocked villages unreachable under `K=2`). Uiseong `12:00 KST` similarly approaches corridor saturation at `F=8` (`144/149 = 96.6%`, `8.0` res/van), whereas Paradise (`Camp 08:00` and `09:00 PST`, `> 740–1,000` feasible demand across `91–107` threatened villages) remains strictly van-limited even at `F=8` (`22–23` marginal res/van). Note also that on Static BPR-MILP, increasing `F` from `1 -> 2` activates a second staging depot, strictly shrinking `baseline_trapped_villages` (`17 -> 14` on Uiseong `12:00`, `21 -> 11` on Camp `08:00`, `51 -> 45` on Camp `09:00`) while strictly increasing certified pickups (`27 -> 48 -> 70 -> 98`) and residents (`206 -> 340 -> 480 -> 667`).

### C.2 Crew Budget (`K`), Loading Dwell (`τ_load`), and Corridor Granularity (`L`) Sweeps (`F=2`)

| Parameter Sweep | Value | Uiseong `12:00` `Pk/Trap/Res` | Uiseong `18:00` `Pk/Trap/Res` | Camp `08:00` `Pk/Trap/Res` | Camp `09:00` `Pk/Trap/Res` | **4-Snap Sum** `Pk / Trap / Res` | Notes |
|---|---|---:|---:|---:|---:|---:|---|
| **Forest Crews (`K`)** | `K=0` | `10 / 1 / 72` | `14 / 0 / 102` | `15 / 1 / 120` | `11 / 2 / 88` | **`50 / 4 / 382`** | Baseline CTM (BPR-MILP: `46 / 325`) |
| (`F=2, τ=600 s, L=1 km`) | `K=1` | `9 / 2 / 68` | `14 / 0 / 106` | `15 / 1 / 120` | `12 / 3 / 96` | **`50 / 6 / 390`** | `+2` trapped rescued (Uiseong `12:00` equity trade) |
| | `K=2` | `10 / 2 / 76` | `15 / 0 / 111` | `15 / 1 / 120` | `12 / 3 / 96` | **`52 / 6 / 403`** | `+21` res, `+2` trapped vs `K=0` (BPR-MILP: `48 / 341`) |
| | `K=3` | `10 / 2 / 76` | `15 / 0 / 111` | `15 / 1 / 120` | `12 / 3 / 96` | **`52 / 6 / 403`** | Saturates at `K=2` under `F=2` (van-limited) |
| **Loading Dwell (`τ_load`)** | `300 s` | `10 / 2 / 76` | `15 / 0 / 111` | `15 / 1 / 120` | `12 / 2 / 96` | **`52 / 5 / 403`** | Fewer baseline-trapped at `300 s` (`42` vs `44` on Camp `09:00`) |
| (`F=2, K=2, L=1 km`) | `600 s` | `10 / 2 / 76` | `15 / 0 / 111` | `15 / 1 / 120` | `12 / 3 / 96` | **`52 / 6 / 403`** | Standard operating dwell; matches `300 s` throughput |
| | `900 s` | `8 / 1 / 60` | `13 / 0 / 98` | `13 / 0 / 104` | `11 / 4 / 88` | **`45 / 5 / 350`** | `-13.2%` residents (`-53`), `-7` pickups vs `600 s` |
| **Corridor Length (`L`)** | `500 m` | `10 / 2 / 76` (`349` adm) | `14 / 0 / 102` (`281` adm) | `15 / 1 / 120` (`1,131` adm) | `12 / 3 / 96` (`879` adm) | **`51 / 6 / 394`** (`2,640` adm) | Over-fragmented: `K=2` loses `9` res on Uiseong `18:00` |
| (`G3r`, `F=2, K=2`) | `1,000 m` | `10 / 2 / 76` (`187` adm) | `15 / 0 / 111` (`154` adm) | `15 / 1 / 120` (`811` adm) | `12 / 3 / 96` (`636` adm) | **`52 / 6 / 403`** (`1,788` adm) | **Structural optimum** (`+21` res vs `K=0`, `6` trapped) |
| | `2,000 m` | `10 / 2 / 76` (`114` adm) | `15 / 0 / 111` (`102` adm) | `15 / 1 / 120` (`635` adm) | `12 / 2 / 96` (`483` adm) | **`52 / 5 / 403`** (`1,334` adm) | Over-coarsened: loses `1` trapped rescue on Camp `09:00` |

*Honest Nuance on `K=1` Equity Tradeoff:* On Uiseong `12:00 KST` under `trapped_equity_first`, `K=1` rescues an additional trapped village (`1 -> 2`) whose longer turnaround shifts raw trip count from `10 -> 9` (`72 -> 68` residents)—strictly monotone under the lexicographic trapped-equity objective `(trapped_rescued, trapped_pickups, pickups, residents)`—and `K=2` recovers both equity and throughput (`2` trapped, `10` pickups, `76` residents). Under `L`, `500 m` fragments arterials beyond a 2-crew budget while `2,000 m` merges early-burning segments and reduces crew reachability (`-25.4%` admissible corridors), confirming `L = 1,000 m` is the principled operational sweet spot.

---

## Part D: Cross-Topology Generalization Suite (`3 × 20,000`-Edge WUI Archetypes)

To verify structural generalization beyond Uiseong-Andong and Paradise without any private data, we generated three reproducible `20,000`-directed-edge synthetic WUI archetypes (`T1`, `T2`, `T3`) spanning the full single-exit to dense-grid spectrum and executed the entire coupled pipeline (`G3r_1000m` + `P3` + Exact MILP + Dynamic CTM + `25`-member calibration + `10`-member held-out OOS stochastic ensemble + standalone certificate audit; `316.6 s` wall on `3` workers, `1,565.5 MB` max worker RSS).

### D.1 Structural, Hydrodynamic, and Pipeline Runtime Audit

| Archetype (`Seed`) | Directed Edges / Nodes | Single-Exit Village Ratio | Fire-Affected Edges (`G3r_1000m` Corr.) | CTM Cells / Injected Veh. | Spillback Junction Steps | CTM Peak Queue (`Pol 600s Red.`) | Max CTM Mass Rel. Err. | Pipeline Timing (`G3r / P3 / CTM / MILP`) | Standalone Certs (`Verify Med / Max`) |
|---|---:|---:|---:|---:|---:|---|---:|---|---|
| **`T1`: Single-Canyon Mountain Valley** (`30101`) | `20,000 / 9,999` | **`100.0%`** (`58/58`) | `49.9%` (`1,111`) | `585 / 10,689` | `65,933` | `4,745` (`-0.55%`*) | `2.38e-15` | `0.05 / 0.10 / 0.25 / 15.5 s` | **`12 / 12 [VALID]`** |
| **`T2`: Coastal Bottleneck** (`30202`) | `20,000 / 9,958` | **`85.5%`** (`53/62`) | `45.4%` (`1,057`) | `744 / 11,806` | `56,016` | `4,956` (`+1.18%`) | `1.23e-15` | `0.07 / 0.12 / 0.34 / 129.3 s` | **`12 / 12 [VALID]`** |
| **`T3`: Suburban WUI Grid** (`30303`) | `20,000 / 9,560` | **`0.0%`** (`0/68`) | `45.3%` (`1,039`) | `1,104 / 16,235` | `42,508` | `5,723` (**`+23.83%`**) | `1.23e-15` | `0.06 / 0.14 / 0.36 / 29.9 s` | **`12 / 12 [VALID]`** |
| **Total / Pooled** | `60,000` edges | `0.0% – 100.0%` | `45.3% – 49.9%` | `2,433` cells | `164,457` | — | `<= 2.38e-15` | — | **`36 / 36 [VALID]`** (`0.431 / 0.538 s`) |

*\*Honest hydrodynamic finding on `T1`:* On a pure `100.0%` single-exit canyon spine, doubling capacity on an upstream spine segment (`600 s` Police contraflow) feeds flow faster into the single downstream canyon merge, producing a `-0.55%` Braess-like peak queue uptick (`4,745 -> 4,771` vehicles); conversely, on the redundant suburban grid `T3`, Police contraflow cuts peak network queue by **`23.83%`** (`5,723 -> 4,359`).

### D.2 Four-Policy Stochastic Ensemble Generalization (`75` Calibration + `30` Held-Out OOS Worlds)

| Policy | Pooled `75` Cal. ZE (`95%` Wilson CI) | Cal. Entrap. | Cal. Crew Survival | Cal. Realized Res. (`3`-Topo Sum) | Pooled `30` OOS ZE (`95%` Wilson CI) | OOS Entrap. | OOS Realized Res. (`Opt. Gap`) |
|---|---|---:|---:|---:|---|---:|---:|
| **`E4`: Siloed Human** | `21 / 75` (`28.0%`, `[19.1, 39.0]%`) | `71` | `0 / 75` (`0.0%`) | `40.4` | `9 / 30` (`30.0%`, `[16.7, 47.9]%`) | `27` | `45.2` (`91.3%`) |
| **`E1`: Deterministic Nominal** | `39 / 75` (`52.0%`, `[40.9, 62.9]%`) | `41` | `75 / 75` (`100.0%`) | `257.9` | `13 / 30` (`43.3%`, `[27.4, 60.8]%`) | `23` | `249.9` (`47.7%`) |
| **`E2`: Static `2.0x` PNR** | `70 / 75` (`93.3%`, `[85.3, 97.1]%`) | `6` | `75 / 75` (`100.0%`) | `274.4` | `27 / 30` (`90.0%`, `[74.4, 96.5]%`) | `3` | `289.7` (`10.9%`) |
| **`E3_cc95`: 95% Ensemble + CTM + Smoke** | `73 / 75` (`97.3%`, `[90.8, 99.3]%`) | `3` | `75 / 75` (`100.0%`) | **`340.7`** | **`30 / 30` (`100.0%`, `[88.6, 100.0]%`)** | **`0`** | **`342.1`** (`2.0%`) |
| **`E3_cc100`: 100% Quantile + Green** | **`75 / 75` (`100.0%`, `[95.1, 100.0]%`)** | **`0`** | **`75 / 75` (`100.0%`)** | `340.0` | **`30 / 30` (`100.0%`, `[88.6, 100.0]%`)** | **`0`** | **`337.6` (`0.7%`)** |

Per-topology held-out OOS (`10` worlds each) confirms dominance across every geometry:
- **`T1` Canyon:** `E4` `1/10` (`12` entrap., `25.6` res), `E1` `2/10` (`10` entrap., `109.6` res), `E2` `10/10` (`0` entrap., `105.9` res), **`E3_cc100` `10/10` (`0` entrap., `125.6` res, `+18.6%` vs `E2`)**.
- **`T2` Coastal:** `E4` `4/10` (`8` entrap., `13.2` res), `E1` `4/10` (`10` entrap., `4.0` res — catastrophic coastal highway overrun), `E2` `10/10` (`0` entrap., `90.2` res), **`E3_cc100` `10/10` (`0` entrap., `94.0` res, `0.0%` gap)**.
- **`T3` Suburban Grid:** `E4` `4/10` (`7` entrap., `6.4` res), `E1` `7/10` (`3` entrap., `136.3` res), `E2` `7/10` (`3` entrap., `93.6` res — static BPR misses intersection spillback + smoke), **`E3_cc100` `10/10` (`0` entrap., `118.0` res, `+26.1%` vs `E2`)**.

### D.3 Standalone Certificate Audit & Full Test Suite

- **Experiment III Certificates:** `36 / 36` (`100.0%`) standalone JSON certificates (`results/certificates/exp3__*.json`; `12` per archetype including `2` exact 1-second minimal Tier 1 Forest Service holds on `T1` and `34` CTM+smoke Tier 0 baseline PNR-certified witnesses across `T1/T2/T3`) pass `verify_coupled_certificate.py --check-minimality` (`0.431 s` median, `0.511 s` p95, `0.538 s` max).
- **Full Repository Audit:** Running `verify_coupled_certificate.py results/certificates/*.json` validates all **`90 / 90` (`100.0%`)** repository certificates (`54` prior + `36` Exp III).
- **Pytest Suite:** `pytest -v tests` passes all **`52 / 52`** tests (`130.2 s`), including `4` new Experiment III invariant tests in `tests/test_exp3_reviewer_proof.py` (strictly causal zero-clairvoyance telemetry, FIFO smaller-dwell retiming, 20k-edge topology reproducibility/separation, and full 36-certificate standalone verification).

---

## Honest Failure Modes and Operational Boundaries

1. **Closed-Loop Conservatism vs. Throughput:** Achieving `120/120` (`0` entrapments) under strictly causal telemetry required `72` proactive aborts at `300 s` cadence (`78` at `600 s`), trading `12.7%` of `OpenLoop_E3_cc100`'s realized throughput (`730.4 -> 637.8` residents). Tuning the causal flank-acceleration quantile (`p95`) or integrating real-time aerial IR perimeter polygons could narrow this gap, subject to human review.
2. **Closed-Loop Replanning Cannot Rescue Bad Initial Plans (`E2` on Uiseong `14:00 KST`):** Even with 5-minute online replanning, `ClosedLoop_E2_300s` still incurred `3/10` entrapments when vans were initially dispatched without CTM+smoke quantile protection.
3. **Finite-Sample & High-Corridor MILP Compute:** While `G3r_1000m`, `P3`, CTM, and online replanning run in sub-second time (`0.05–1.05 s`), exact static MILP over `1,057` defendable corridors on `T2` required `129.3 s` when solving unconstrained `k<=2` corridor portfolios, and HiGHS Stage-2 tie-breaking required a subset-dominance guard to eliminate wall-clock cap jitter in Part C.
4. **Scope & Human Review:** All experiments remain strictly within Tiers 0–2 ground decision support using synthetic or historical fire reconstructions; outputs are formal decision-support certificates subject to live incident-command human review and do not represent agency approval or operational deployment.
