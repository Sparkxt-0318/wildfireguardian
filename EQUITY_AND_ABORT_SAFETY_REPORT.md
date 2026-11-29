# Sprint 6 Decision Report: Continuous-Time Tail Completion, Trapped-Village Equity Frontier, and Abort-Safe Point-of-No-Return Recourse

## 1. Executive Summary

Building on the committed `G3r_1000m + P3 (k=2) + Exact Multi-Trip MILP + 3-Speed Robust Envelope` stack, Sprint 6 adds three operational and algorithmic capabilities aimed directly at real fire-agency tabletop readiness:

1. **Continuous-Time Tail Completion + Parallel 3-Speed Evaluation + Fixed Union Target Pool** (`src/fleet_milp.py`, `src/robust_envelope.py`):
   - A monotone continuous-time 1-van tail pass after fixed-grid (`600 s`/`900 s`) MILP certification recovers **+6 certified baseline pickups (+44 residents)** across 5/12 unbounded snapshots (eliminating the Sprint 5 1-trip grid-rounding gap on `Camp 08:30 PST`, `22 -> 23`) and **+7 baseline pickups (+41 residents)** across constrained-shelter anchors (`Uiseong 12:00 KST`: `7 -> 11`; `Camp 08:30 PST`: `12 -> 15`), while reducing overall `select_synergy` wall time (`-0.03 s` to `-6.36 s`) via tighter baseline pruning.
   - Strict monotonicity remains **0 violations across 476 total checks** (`0/200` synthetic throughput, `0/60` synthetic trapped-equity, `0/108` real-event throughput, `0/108` real-event trapped-equity) and **0/60 exact brute-force oracle disagreements** (`40/40` throughput + `20/20` trapped-equity).
   - Anchoring all 3 spread speeds (`1.0x`, `1.5x`, `2.0x`) to the fixed union target pool eliminates the legacy `Camp 08:30 PST` `22 -> 23` perimeter-expansion artifact (**0/12 cross-speed monotonicity violations**; `Camp 08:30 PST` now decreases strictly `29 -> 26 -> 24`).
   - Parallel 3-speed execution achieves **1.83x aggregate speedup** across all 12 snapshots (`544.46 s -> 297.32 s`) with **0/12 serial-vs-parallel mismatches**, placing **10/12 snapshots under 45 s** (`7.05 s–43.04 s`) and exposing the single-speed `1.0x` Amdahl ceiling on `Camp 08:00` (`48.56 s`) and `Camp 07:30` (`65.20 s`).

2. **Tier-0 Trapped-Village Equity Mode & Exact Equity-vs-Throughput Tradeoff Frontier** (`src/fleet_milp.py`, `src/fleet.py`):
   - Introducing `priority_mode = "trapped_equity_first"` maximizes `(trapped_villages_rescued, trapped_pickups, total_pickups, unique_villages, residents, -arrival_time)` over baseline-trapped villages (verified across all active staging depots).
   - Under the standard 15-min crew-arrival safety buffer (`Filter ON`), **`Uiseong 12:00 KST`** exhibits a clean real-world Pareto tradeoff: switching from `G3r_1000m:7 + G3r_1000m:45` (`15` pickups, `99` residents, `0` trapped rescued) to **`G3r_1000m:13 + 점곡길 (G3r_1000m:15)`** rescues **`사촌리` (`1/1` crew-reachable trapped village, `2` pickups, `13` residents)** at an exact opportunity cost of **`-3` total pickups (`15 -> 12`) and `-17` residents (`99 -> 82`)**.
   - Across the other 11 snapshots under `Filter ON`, `0` baseline-trapped villages are unlockable within 60-min holds + 15-min crew arrival margin; however, a secondary pre-positioned (`Filter OFF`) upper-bound audit reveals substantial trapped-neighborhood rescue potential on Camp Fire (`Concow Road`: `+2` trapped rescued at `-12` pickups; `Eden Roc Drive`: `+3` trapped rescued at `-4` pickups; `Clark Road + Big Sky Drive`: `+1` trapped rescued at `-1` pickup) — quantitatively motivating pre-staging engines near high-risk junctions before rapid wind escalation.

3. **Abort-Safe / Point-of-No-Return (PNR) Certification & Rolling-Horizon Surprise-Reality Recourse** (`src/abort_safety.py`, `verify_coupled_certificate.py`, `src/certificate.py`):
   - Every dispatched trip now receives exact PNR timestamps against hold collapse (`pnr_abort_hold_s`) and `1.5x`/`2.0x` fire acceleration (`pnr_accel_1_5x_s`, `pnr_accel_2_0x_s`), exact unheld abort-escape witnesses, and entrapment exposure durations (`entrapment_exposure_s`).
   - Standalone stdlib-only `verify_coupled_certificate.py` now independently verifies Part `(iv)` (`abort_safety`: valid unheld escape witness on `g0` + exact 1-second / next-checkpoint PNR tightness) with zero solver imports and 100% backward compatibility (**28/28 certificates `[VALID]`**: all 20 prior certificates + 8 new real-fire `pnr__*.json` certificates).
   - Across **32 real-fire surprise scenarios** (`8 snapshots x 4 shocks`: `1.5x` acceleration at 30 min, `2.0x` acceleration at 30 min, corridor hold collapse at `eb + 50% Delta_t*`, and unpredicted 20-min early road blockage):
     - **Static nominal (`O1`)**: `390` pickups (`2,805` residents), **`34` entrapped vans** across `20/32` scenarios, `38` route-blocked disruptions.
     - **Reactive replanning only (`O2`)**: `588` pickups (`4,272` residents), **`2` entrapped vans** (`Uiseong 12:00 KST` under `S2` hold collapse and `S3` early road blockage — vans already dispatched past their unheld PNR before `t_shock`!), `5` route-blocked disruptions.
     - **Proactive robust + Green 2.0x pre-staging + PNR abort-safe gating + online recourse (`O3`)**: **`556` pickups (`4,001` residents)**, **`0` entrapped vans (`0/32`)**, **`0` route-blocked disruptions**, beating `O2` directly on `S1b (2.0x)` (`112` vs `109` pickups) and `S3 (early blockage)` (`174` vs `173` pickups) while achieving zero entrapments everywhere.

---

## 2. Part 1: Continuous-Time Tail Completion, Parallel 3-Speed Envelope, and Union Target Pool

### 2.1 Continuous-Time Tail Completion Ablation (`G3r_1000m`, `K=2, F=2, C_van=8, tau_load=600 s`, Filter ON)

After fixed-grid (`600 s`/`900 s`) MILP trips are dynamically replayed in continuous time, `_complete_continuous_tail` executes a monotone exact 1-van continuous-time depth-2 lookahead pass over each van's leftover horizon slack (`H - tc`) using exact dynamic forward/inbound travel times.

| Event & Snapshot | Base (No Tail) | Base (With Tail) | Base Delta (Pickups / Res.) | Coupled (No Tail -> With Tail) | Wall Time (No Tail -> With Tail) |
| :--- | :---: | :---: | :---: | :---: | :---: |
| Uiseong 00:00 KST | 14 | 14 | +0 / +0 | 14 -> 14 | 4.51 s -> 4.40 s |
| Uiseong 01:00 KST | 14 | 14 | +0 / +0 | 14 -> 14 | 4.68 s -> 4.45 s |
| Uiseong 12:00 KST | 14 | 14 | +0 / +0 | 15 -> 15 | 5.20 s -> 5.12 s |
| Uiseong 14:00 KST | 15 | 15 | +0 / +0 | 15 -> 15 | 5.35 s -> 5.06 s |
| Uiseong 15:00 KST | 23 | 23 | +0 / +0 | 23 -> 23 | 15.18 s -> 15.11 s |
| **Uiseong 16:00 KST** | **14** | **15** | **+1 / +8** | **14 -> 15** | **6.78 s -> 3.93 s (-2.86 s)** |
| Uiseong 18:00 KST | 23 | 23 | +0 / +0 | 23 -> 23 | 14.40 s -> 14.37 s |
| **Uiseong 21:00 KST** | **28** | **30** | **+2 / +12** | **28 -> 30** | **17.14 s -> 11.19 s (-5.95 s)** |
| Camp 07:30 PST | 25 | 25 | +0 / +0 | 25 -> 25 | 38.28 s -> 37.99 s |
| **Camp 08:00 PST** | **23** | **24** | **+1 / +8** | **23 -> 24** | **37.35 s -> 32.06 s (-5.29 s)** |
| **Camp 08:30 PST** | **22** | **23** | **+1 / +8** | **22 -> 23** | **21.93 s -> 16.60 s (-5.33 s)** |
| **Camp 09:00 PST** | **22** | **23** | **+1 / +8** | **22 -> 23** | **15.76 s -> 9.40 s (-6.36 s)** |
| **Constrained Anchors (`shelter_constrained=True`)** | | | | | |
| **Uiseong 12:00 KST (con.)** | **7** | **11** | **+4 / +21** | **7 -> 11 (+18 res)** | — |
| Uiseong 14:00 KST (con.) | 11 | 11 | +0 / +0 | 11 -> 11 | — |
| **Camp 08:30 PST (con.)** | **12** | **15** | **+3 / +20** | **12 -> 15 (+20 res)** | — |
| Camp 09:00 PST (con.) | 11 | 11 | +0 / +0 | 11 -> 11 | — |

Key observations:
- **Zero grid-rounding gap on `Camp 08:30 PST` unbounded (`22 -> 23`)** and dramatic constrained-shelter recovery (`+4` pickups on `Uiseong 12:00 KST`, `+3` pickups on `Camp 08:30 PST`). On `Camp 09:00 PST` constrained, after tightening the exact per-`(v, s)` remainder formulation (`rem_{v,s}`) in `src/fleet_milp.py`, shelter capacity saturates exactly at `11` pickups (no unserved shelter slack remains).
- **Negative wall-clock overhead (`-0.03 s` to `-6.36 s`)**: recovering leftover tail trips raises the baseline incumbent immediately, allowing `select_synergy` to prune non-improving candidate holds faster.
- **Formal verification**: `40/40` throughput brute-force oracle exact match, `20/20` trapped-equity brute-force oracle exact match, `0/200` synthetic throughput monotonicity violations, `0/60` synthetic equity monotonicity violations, and `0/216` real-event monotonicity violations (`0/108` `throughput_first`, `0/108` `trapped_equity_first`).

### 2.2 Parallel 3-Speed Evaluation & Fixed Union Target Pool (`results/part6_parallel_envelope.json`)

Running `1.0x` in-process alongside 2 spawned worker processes (`1.5x` and `2.0x`) with `OMP_NUM_THREADS=1` executes all 3 fire-spread speeds concurrently without pickling `1.0x` state or recomputing `1.0x` P3 hypergraphs in Phase 2, while anchoring all 3 speeds to the fixed union target pool (`2.0x` threatened village set).

| Snapshot | Union Pool | Legacy Base `(1.0x, 1.5x, 2.0x)` | Union Base `(1.0x, 1.5x, 2.0x)` | Base Mono. | Serial Wall | Parallel Wall | Speedup | Par==Ser |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| Uiseong 00:00 KST | 28 | `(14, 10, 8)` | `(14, 10, 8)` | Pass | 14.12 s | **8.88 s** | 1.59x | Exact |
| Uiseong 01:00 KST | 28 | `(14, 10, 8)` | `(14, 10, 8)` | Pass | 14.00 s | **8.20 s** | 1.71x | Exact |
| Uiseong 12:00 KST | 26 | `(14, 11, 9)` | `(14, 11, 9)` | Pass | 15.03 s | **9.38 s** | 1.60x | Exact |
| Uiseong 14:00 KST | 25 | `(15, 13, 11)` | `(17, 13, 11)` | Pass | 21.86 s | **13.89 s** | 1.57x | Exact |
| Uiseong 15:00 KST | 39 | `(23, 18, 14)` | `(23, 18, 14)` | Pass | 53.36 s | **26.29 s** | 2.03x | Exact |
| Uiseong 16:00 KST | 36 | `(14, 9, 7)` | `(15, 10, 8)` | Pass | 12.01 s | **7.05 s** | 1.70x | Exact |
| Uiseong 18:00 KST | 24 | `(23, 17, 14)` | `(23, 17, 14)` | Pass | 49.87 s | **23.92 s** | 2.08x | Exact |
| Uiseong 21:00 KST | 45 | `(28, 20, 16)` | `(30, 20, 16)` | Pass | 52.76 s | **25.44 s** | 2.07x | Exact |
| Camp 07:30 PST | 89 | `(25, 17, 14)` | `(25, 17, 15)` | Pass | 102.52 s | **65.20 s** | 1.57x | Exact |
| Camp 08:00 PST | 87 | `(23, 16, 14)` | `(26, 19, 15)` | Pass | 91.83 s | **48.56 s** | 1.89x | Exact |
| **Camp 08:30 PST** | **98** | **`(22, 23, 21)` (artifact)** | **`(29, 26, 24)`** | **Pass** | **87.29 s** | **43.04 s** | **2.03x** | **Exact** |
| Camp 09:00 PST | 95 | `(22, 16, 13)` | `(23, 17, 13)` | Pass | 29.79 s | **17.48 s** | 1.70x | Exact |
| **Total / Summary** | — | 1/12 artifact | **0/12 violations** | **12/12** | **544.46 s** | **297.32 s** | **1.83x** | **12/12** |

Honest timing audit against the `< 45 s` target:
- **10 of 12 snapshots** finish cleanly under `< 45 s` (`7.05 s` to `43.04 s`), including all 8 Uiseong-Andong snapshots (`<= 26.29 s`) and `Camp 08:30` (`43.04 s`) / `Camp 09:00` (`17.48 s`).
- **`Camp 08:00 PST` (`48.56 s`) and `Camp 07:30 PST` (`65.20 s`)** exceed 45 s strictly because of the **single-speed `1.0x` Amdahl ceiling**: on `Camp 07:30 PST` (`pool = 89`), `1.0x` alone takes `40.47 s` in Phase 1 (`synergy_wall_s = 35.84 s`, `P3 = 0.13 s`) plus `~24 s` in Phase 2 (`10` candidate MILP certifications), whereas `1.5x` (`15.69 s`) and `2.0x` (`8.93 s`) finish well inside `1.0x`'s duration (`102.52 / 65.20 = 1.57x` equals 100% of the 3-speed Amdahl ceiling). Further wall-clock compression on 85+ village graphs requires **within-speed parallel candidate MILP screening** (fanning `select_synergy`'s candidate certifications across worker processes), not additional cross-speed workers.

---

## 3. Part 2: Tier-0 Trapped-Village Equity Mode & Exact Equity-vs-Throughput Tradeoff Frontier

Under `priority_mode = "trapped_equity_first"`, Stage 0a (`max trapped_villages_rescued`) and Stage 0b (`max trapped_pickups`) execute as pure integer HiGHS subproblems before maximizing total pickups, unique villages, and residents. A village is classified as `baseline_trapped` only when it has **zero feasible unassisted round-trip pickup from ANY active staging depot** under unmodified `g` (preventing single-depot misclassification when secondary depots already reach the village).

### 3.1 Primary Operational Benchmark (`G3r_1000m`, `K=2, F=2, C_van=8, tau_load=600 s`, Filter ON)

| Snapshot | Trapped (Total / Unlockable `k<=2, 60m` Any / Adm.) | `throughput_first` (Pickups / Res. / Trapped / Corridors) | `trapped_equity_first` (Pickups / Res. / Trapped / Corridors) | Pareto Delta `(Trapped, Pickups, Res.)` | Mono. Viol. `(TP, EQ)` |
| :--- | :---: | :--- | :--- | :---: | :---: |
| Uiseong 00:00 KST | 15 / 0 / 0 | 14p / 100r / 0 trapped / `none` | 14p / 100r / 0 trapped / `none` | `(0, 0, 0)` | `(0, 0)` |
| Uiseong 01:00 KST | 15 / 0 / 0 | 14p / 100r / 0 trapped / `none` | 14p / 100r / 0 trapped / `none` | `(0, 0, 0)` | `(0, 0)` |
| **Uiseong 12:00 KST** | **13 / 1 / 1 (`사촌리`)** | **15p / 99r / 0 trapped** (`7`: 6.1m + `45`: 15.6m) | **12p / 82r / 1 trapped (`사촌리`, 2p, 13r)** (`13`: 21.3m + `점곡길 15`: 21.8m) | **`(+1v, -3p, -17r)`** | **`(0, 0)`** |
| Uiseong 14:00 KST | 11 / 0 / 0 | 15p / 94r / 0 trapped / `none` | 15p / 94r / 0 trapped / `none` | `(0, 0, 0)` | `(0, 0)` |
| Uiseong 15:00 KST | 14 / 0 / 0 | 23p / 157r / 0 trapped / `none` | 23p / 157r / 0 trapped / `none` | `(0, 0, 0)` | `(0, 0)` |
| Uiseong 16:00 KST | 9 / 1 / 0 | 15p / 120r / 0 trapped / `none` | 15p / 120r / 0 trapped / `none` | `(0, 0, 0)` | `(0, 0)` |
| Uiseong 18:00 KST | 10 / 0 / 0 | 23p / 151r / 0 trapped / `none` | 23p / 151r / 0 trapped / `none` | `(0, 0, 0)` | `(0, 0)` |
| Uiseong 21:00 KST | 8 / 0 / 0 | 30p / 192r / 0 trapped / `none` | 30p / 192r / 0 trapped / `none` | `(0, 0, 0)` | `(0, 0)` |
| Camp 07:30 PST | 5 / 1 / 0 | 25p / 188r / 0 trapped / `none` | 25p / 188r / 0 trapped / `none` | `(0, 0, 0)` | `(0, 0)` |
| Camp 08:00 PST | 5 / 3 / 0 | 24p / 180r / 0 trapped / `none` | 24p / 180r / 0 trapped / `none` | `(0, 0, 0)` | `(0, 0)` |
| Camp 08:30 PST | 10 / 3 / 0 | 23p / 176r / 0 trapped / `none` | 23p / 176r / 0 trapped / `none` | `(0, 0, 0)` | `(0, 0)` |
| Camp 09:00 PST | 35 / 0* / 0 | 23p / 176r / 0 trapped / `none` | 23p / 176r / 0 trapped / `none` | `(0, 0, 0)` | `(0, 0)` |

*\*Note on Camp 09:00 PST: `P3` single-depot hypergraph finds 0 primary-depot-only unlocks within 60 min because secondary staging depot 1 (`Upper Ridge`) unlocks `Clark Road + Big Sky Drive` (`ov:1184977d`) once crew reachability filter is lifted, as shown below.*

### 3.2 Secondary Pre-Positioned Upper-Bound Audit (`Filter OFF`: Engines Pre-Staged Near Fire Front)

Because 11 of 12 snapshots have `0` crew-reachable trapped-village corridors when engines dispatch from base with a 15-min safety buffer, testing `Filter OFF` quantifies exactly what **pre-positioned engines** could unlock under `trapped_equity_first`:

| Snapshot (Filter OFF) | `throughput_first` | `trapped_equity_first` Corridors & Exact Holds | Trapped Villages Rescued | Pareto Opportunity Cost |
| :--- | :---: | :--- | :--- | :---: |
| Uiseong 12:00 KST | 15p / 99r (0 trapped) | `G3r_1000m:13` (21.3m) + `점곡길 15` (21.8m) | **1 (`사촌리`, 2p, 13r)** | `-3` pickups (`-17` res.) |
| **Camp 08:00 PST** | 24p / 180r (0 trapped) | **`Concow Road (29)` (39.6m) + `Concow Road (844)` (55.0m)** | **2 (`Concow Rd / Jeffrey Pine Ln`, `Kakini Rd`; 2p, 16r)** | **`-12` pickups (`-88` res.)** |
| **Camp 08:30 PST** | 23p / 176r (0 trapped) | **`Eden Roc Drive (838)` (56.0m)** | **3 (`Eden Roc Dr`, `Canyon View Dr / Pentz Rd`, `Genevieve Ln / Lovett Ln`; 3p, 24r)** | **`-4` pickups (`-28` res.)** |
| **Camp 09:00 PST** | 23p / 176r (0 trapped) | **`Clark Road (688)` (43.7m) + `Big Sky Drive (692)` (43.8m)** | **1 (`ov:1184977d`, 1p, 8r)** | **`-1` pickup (`-4` res.)** |

**Operational Decision Takeaway:** The equity-vs-throughput tradeoff is highly nonlinear and site-specific: rescuing `Eden Roc Drive / Pentz Road` (3 trapped neighborhoods, 24 residents) costs only `4` pickups (`1.3` pickups per trapped neighborhood), and rescuing the `Clark Road` trapped neighborhood costs just `1` pickup, whereas deep canyon rescue on `Concow Road` consumes `12` short-loop pickups (`6.0` pickups per trapped neighborhood). Presenting both Pareto points side-by-side gives the Incident Commander an explicit, audited life-safety choice rather than hiding equity tradeoffs inside opaque heuristic weights.

---

## 4. Part 3: Abort-Safe / Point-of-No-Return (PNR) Certification & Rolling-Horizon Surprise-Reality Simulation

### 4.1 Zero-Entrapment Recourse Invariant & Standalone Verifier Extension

For any trip on defended graph `g_def`, `src/abort_safety.py` computes exact PNR timestamps against unheld baseline `g_base` (`pnr_abort_hold_s`) and accelerated fire graphs `g_15x`, `g_20x` (`pnr_accel_1_5x_s`, `pnr_accel_2_0x_s`), exact unheld escape witnesses (`abort_witness_legs`), and entrapment exposure duration (`entrapment_exposure_s = max(0, load_end_t - pnr_abort_hold_s)`).

- **Standalone verification (`verify_coupled_certificate.py`, zero solver imports):** Extended with optional Part `(iv)` (`verify_abort_safety_block`). When `"abort_safety"` is present, the verifier independently confirms on unheld baseline `g0` that: (1) every checkpoint up to PNR is abort-escapable, (2) `abort_witness_legs` is a valid edge-by-edge escape route to a task shelter on `g0`, and (3) PNR is exact and tight (at `pnr_abort_hold_s + 1` for `"loading"` phase, or at the immediately next outbound checkpoint `k + 1` for `"outbound"` phase, zero escape route exists on `g0`). All **28/28 certificates** (`20` existing + `8` new `pnr__*.json`) pass `[VALID]`, and all 5 adversarial mutants in `tests/test_abort_safety.py` are rejected.
- **Rolling Zero-Entrapment Invariant (`O3_proactive_robust_pnr`):** At each hourly rolling tick `t_now`, policy `O3` constructs the unheld conservative escape envelope `g_env(t_now)` by tightening every positive blocking onset `b > t_now` to `min(t_now + max(1, floor((b - t_now) / 2.0)), max(1, b - 1200))`. Because every shock `g_true` triggered at `t_shock >= t_now` across `S1a (1.5x)`, `S1b (2.0x)`, `S2 (hold collapse)`, and `S3 (<= 20 min early blockage)` satisfies `B_true[e] >= B_env(t_now)[e]` and `V_true[u] >= V_env(t_now)[u]` everywhere, any trip whose outbound, loading-end, and inbound checkpoints pass `EscapeOracle(g_env(t_now))` is mathematically guaranteed to retain a live escape route to a safe shelter if a shock strikes mid-trip.

### 4.2 Rolling-Horizon Surprise-Reality Benchmark (`8 Snapshots x 4 Surprises = 32 Scenarios`)

Evaluated across `Uiseong (12:00, 14:00, 18:00, 21:00 KST)` and `Camp Fire (07:30, 08:00, 08:30, 09:00 PST)` (`results/part6_rolling_horizon_recourse.json`):

| Surprise Scenario (8 Snapshots Each) | Policy | Total Pickups | Total Residents | Entrapped Vans | Scenarios w/ Entrapment | Safe Aborts | Route-Blocked Disruptions |
| :--- | :--- | :---: | :---: | :---: | :---: | :---: | :---: |
| **`S1a`: 1.5x accel. @ 30 min** | `O1` Static Nominal | 51 | 388 | **14** | 8 / 8 | 2 | 16 |
| | `O2` Reactive Replan | 134 | 986 | 0 | 0 / 8 | 1 | 1 |
| | **`O3` Proactive Robust + PNR** | **134** | **971** | **0** | **0 / 8** | **0** | **0** |
| **`S1b`: 2.0x accel. @ 30 min** | `O1` Static Nominal | 38 | 291 | **16** | 8 / 8 | 0 | 16 |
| | `O2` Reactive Replan | 109 | 825 | 0 | 0 / 8 | 1 | 1 |
| | **`O3` Proactive Robust + PNR** | **112** | **822** | **0** | **0 / 8** | **0** | **0** |
| **`S2`: Hold collapse @ `eb + 50% Delta_t*`** | `O1` Static Nominal | 171 | 1,214 | **1** | 1 / 8 | 0 | 1 |
| | `O2` Reactive Replan | 172 | 1,223 | **1** | 1 / 8 | 0 | 1 |
| | **`O3` Proactive Robust + PNR** | **136** | **966** | **0** | **0 / 8** | **0** | **0** |
| **`S3`: Road blocks 20 min early** | `O1` Static Nominal | 130 | 912 | **3** | 3 / 8 | 2 | 5 |
| | `O2` Reactive Replan | 173 | 1,238 | **1** | 1 / 8 | 1 | 2 |
| | **`O3` Proactive Robust + PNR** | **174** | **1,242** | **0** | **0 / 8** | **0** | **0** |
| **ALL 32 SCENARIOS COMBINED** | **`O1` Static Nominal** | **390** | **2,805** | **34** | **20 / 32** | **4** | **38** |
| | **`O2` Reactive Replan** | **588** | **4,272** | **2** | **2 / 32** | **3** | **5** |
| | **`O3` Proactive Robust + PNR** | **556** | **4,001** | **0** | **0 / 32** | **0** | **0** |

**Critical Head-to-Head Proof on `Uiseong 12:00 KST` (Why Reactive Replanning `O2` Alone Fails):**
- Under `S2` (hold collapse at `t_shock = 46.2 min` on `G3r_1000m:7` + `G3r_1000m:45`), `O2` had already dispatched a van past its unheld PNR before `t_shock`; reactive replanning could not save that van (**`1` entrapped van**, `9` pickups), whereas `O3` achieved **`0` entrapped vans AND `11` pickups** (`+2` over `O2`).
- Under `S3` (unpredicted 20-min early blockage on `G3r_1000m:0` at `t_shock = 15.2 min`), `O2` suffered **`1` entrapped van** (`9` pickups), whereas `O3` achieved **`0` entrapped vans AND `13` pickups** (`+4` over `O2`).
- **Honest Safety-vs-Throughput Cost on `S2`:** On the 7 snapshots where `O1`/`O2` deployed 0 corridor holds (so `S2` introduced no shock to `O1`/`O2`), `O3` proactively deployed a `ROBUST_3OF3`/`ROBUST_2OF3` hold whose collapse occurred late in the horizon (`1.8–8.0 hours`), and enforcing unconditional `0`-exposure abort safety against `g_env(t_now)` throughout that pre-shock interval reduced `O3`'s `S2` throughput from `172` (`O2`) to `136` (`-20.9%` on `S2`, `-5.4%` overall across all 32 scenarios: `556` vs `588`). Under targeted `trapped_equity_first` rolling-horizon runs on `Uiseong 12:00 KST`, `O2` again suffered `1` entrapped van under `S2` (`8` pickups) while `O3` achieved `0` entrapments (`11` pickups).

### 4.3 Concrete Real-Fire PNR Case Studies (All 8 Independently Verified `[VALID]` via `verify_coupled_certificate.py`)

| Certificate File (`results/certificates/`) | Village & Held Corridor(s) | Arr. / Load-End | PNR Phase (`1.0x`) | PNR `(1.0x / 1.5x / 2.0x)` | Exposure `(1.0x / 2.0x)` | Verified Unheld Escape Shelter |
| :--- | :--- | :---: | :---: | :---: | :---: | :--- |
| [pnr__uiseong_1200_equity__v8726.json](file:///Users/jp/Desktop/wfg-exp-coupled-defense/results/certificates/pnr__uiseong_1200_equity__v8726.json) | `사촌리` (`13`: 5.7m + `점곡길 15`: 6.2m) | 43.3m / 53.3m | `outbound` | **41.6m / 39.9m / 38.1m** | **11.7m / 15.2m** | `국립경국대학교 파워플랜트` @ 74.5m (525 edges) |
| [pnr__uiseong_1400_chumok__v6415.json](file:///Users/jp/Desktop/wfg-exp-coupled-defense/results/certificates/pnr__uiseong_1400_chumok__v6415.json) | `장림리` (`G3r_1000m:38`: 15.0m) | 40.9m / 50.9m | `full_abort_safe` | **50.9m / 50.9m / 47.5m** | **0.0m / 3.4m** | `일직초등학교` @ 72.5m (251 edges) |
| [pnr__uiseong_2100_andong__v5406.json](file:///Users/jp/Desktop/wfg-exp-coupled-defense/results/certificates/pnr__uiseong_2100_andong__v5406.json) | `평팔리` (`안동JCT8교 33` + `38`: 15m ea.) | 35.0m / 45.0m | `outbound` | **33.9m / 33.9m / 33.9m** | **11.1m / 11.1m** | `일직초등학교` @ 49.4m (172 edges) |
| [pnr__uiseong_0000_iljik__v5143.json](file:///Users/jp/Desktop/wfg-exp-coupled-defense/results/certificates/pnr__uiseong_0000_iljik__v5143.json) | `기도리` (`G3r_1000m:68`: 15.0m) | 47.8m / 57.8m | `full_abort_safe` | **57.8m / 57.8m / 57.8m** | **0.0m / 0.0m** | `일직초등학교` @ 86.1m (581 edges) |
| [pnr__camp_0800_skyway__v10116.json](file:///Users/jp/Desktop/wfg-exp-coupled-defense/results/certificates/pnr__camp_0800_skyway__v10116.json) | `Flatiron Road` (`Circlewood Dr` + `Neal Rd`: 15m) | 18.9m / 28.9m | `full_abort_safe` | **28.9m / 10.1m / 10.1m** | **0.0m / 18.8m** | `Upper Ridge SDA Church` @ 56.3m (147 edges) |
| [pnr__camp_0800_concow_prepos__v14170.json](file:///Users/jp/Desktop/wfg-exp-coupled-defense/results/certificates/pnr__camp_0800_concow_prepos__v14170.json) | `Concow Rd / Jeffrey Pine Ln` (`Concow Rd 29+844`) | 66.8m / 76.8m | `outbound` | **61.7m / 10.1m / 10.1m** | **15.2m / 66.8m** | `Spring Valley Elem.` @ 78.7m (22 edges) |
| [pnr__camp_0830_edenroc_prepos__v12606.json](file:///Users/jp/Desktop/wfg-exp-coupled-defense/results/certificates/pnr__camp_0830_edenroc_prepos__v12606.json) | `Eden Roc Drive` (`Eden Roc Dr 838`: 23.2m) | 38.1m / 48.1m | `outbound` | **37.0m / 37.0m / 37.0m** | **11.1m / 11.1m** | `Upper Ridge SDA Church` @ 55.4m (110 edges) |
| [pnr__camp_0900_clark_prepos__v11024.json](file:///Users/jp/Desktop/wfg-exp-coupled-defense/results/certificates/pnr__camp_0900_clark_prepos__v11024.json) | `Adobe Ln / Minner Mtn Rd` (`Clark Rd` + `Big Sky`) | 42.8m / 52.8m | `outbound` | **34.0m / 34.0m / 34.0m** | **18.9m / 18.9m** | `Upper Ridge SDA Church` @ 54.5m (127 edges) |

Notice two operational findings that only exact multi-speed PNR certification exposes:
1. **Hidden Wind-Escalation Cliff (`Flatiron Road` and `Concow Road` at `Camp 08:00 PST`):** `Flatiron Road` appears `full_abort_safe` (`0.0 min` exposure) at `1.0x`, yet under `1.5x` or `2.0x` fire acceleration its PNR collapses from `28.9 min` down to **`10.1 min`** (`18.8 min` exposure)! Similarly, `Concow Road / Jeffrey Pine Lane` jumps from `15.2 min` exposure at `1.0x` to **`66.8 min`** exposure at `1.5x/2.0x` — meaning a van must never pass the `10.1 min` junction without explicit engine-hold confirmation from an Incident Commander.
2. **Pre-Arrival Commitment on Trapped Rescues (`사촌리`, `평팔리`, `Eden Roc Drive`, `Clark Road`):** Every baseline-trapped village rescue exhibits an `"outbound"` PNR `1.1–8.8 min` **before** the van even reaches the village, creating an `11.1–18.9 min` commitment duration during which the held corridor is the van's sole escape.

---

## 5. Honest Failure Modes & Fire-Agency Tabletop Pilot Readiness

### Honest Limitations & Failure Modes
1. **Single-Speed `1.0x` Wall-Clock Ceiling on Large Urban-Interface Graphs (`Camp 07:30/08:00`):** While 10/12 snapshots complete 3-speed envelope generation in `7.05–43.04 s`, `Camp 07:30 PST` takes `65.20 s` and `Camp 08:00 PST` takes `48.56 s` because `1.0x` certifies ~10–12 candidate MILPs sequentially on an 87–89 village pool. Within-speed parallel candidate MILP workers are needed to guarantee `< 30 s` universally.
2. **Zero-Exposure PNR Conservatism vs. Trapped-Village Rescue:** Setting `max_entrapment_exposure_s = 0` on `g_env` guarantees `0` entrapped vans across all 32 surprise shocks, **but by definition blocks any trapped-village rescue whose sole exit is a held corridor** (since every trapped rescue carries `11–19 min` of outbound+loading exposure). Real operations therefore require a **two-tier authorization protocol**: automated Green/standard dispatch enforces `0`-exposure PNR on `g_env`, while Red Commander Sign-Off explicitly unlocks bounded-exposure trapped-village rescues (`max_entrapment_exposure_s <= 1200 s`) ONLY after dedicated fire-engine radio confirmation on the held corridor.
3. **Static Travel Speeds & Unmodeled Civilian Traffic Congestion:** Current edge travel times `D[e]` use free-flow road speeds from OSM without dynamic civilian evacuation queues (a primary bottleneck on Skyway and Clark Road during the 2018 Camp Fire). Coupling live traffic speed multipliers into `D[e]` and verifying turn-by-turn engine access widths remain required before field deployment.
4. **No Spotting / Ember-Jump Modeling Outside Forecast Raster:** `S1–S3` test multiplicative acceleration, hold collapse, and 20-min early blockages on forecast-threatened corridors, but do not yet model random long-range spotting (>2 km ahead of the front) that could simultaneously block a safe shelter hub.

### Tabletop Pilot Readiness Assessment
- **Ready for Structured Fire-Agency Tabletop Exercises:** The stack now outputs deterministic, strictly monotone schedules (`0/476` violations), explicit Green Auto-Prep vs. Red Commander Sign-Off packets, transparent Equity-vs-Throughput Pareto comparisons, exact per-trip PNR radio check-in timestamps, and standalone stdlib-verified JSON certificates (`28/28 [VALID]`) auditable without trusting solver internals.
- **Not Yet Field-Operational Without Live Feeds:** Before any live operational trial, a tabletop pilot with fire-service and local emergency-management staff should validate (a) dynamic traffic-congestion factors on primary egress arterials, (b) radio check-in workflows around `pnr_node` and `pnr_abort_hold_s` checkpoints, and (c) explicit commander thresholds for accepting `10–20 min` controlled entrapment exposure when rescuing trapped neighborhoods.

---

## 6. Reproducibility & Verification Artifacts

- **Core Modules:** [src/abort_safety.py](file:///Users/jp/Desktop/wfg-exp-coupled-defense/src/abort_safety.py), [src/fleet_milp.py](file:///Users/jp/Desktop/wfg-exp-coupled-defense/src/fleet_milp.py), [src/fleet.py](file:///Users/jp/Desktop/wfg-exp-coupled-defense/src/fleet.py), [src/robust_envelope.py](file:///Users/jp/Desktop/wfg-exp-coupled-defense/src/robust_envelope.py), [src/certificate.py](file:///Users/jp/Desktop/wfg-exp-coupled-defense/src/certificate.py), [verify_coupled_certificate.py](file:///Users/jp/Desktop/wfg-exp-coupled-defense/verify_coupled_certificate.py)
- **Benchmark Outputs:** [results/part6_equity_and_tail.json](file:///Users/jp/Desktop/wfg-exp-coupled-defense/results/part6_equity_and_tail.json), [results/part6_parallel_envelope.json](file:///Users/jp/Desktop/wfg-exp-coupled-defense/results/part6_parallel_envelope.json), [results/part6_rolling_horizon_recourse.json](file:///Users/jp/Desktop/wfg-exp-coupled-defense/results/part6_rolling_horizon_recourse.json)
- **Verified Certificates:** 28/28 `[VALID]` under `python verify_coupled_certificate.py results/certificates/*.json` (20 existing + 8 new `results/certificates/pnr__*.json`)
- **Automated Tests:** `pytest -v tests` (all unit, brute-force oracle, monotonicity, parallel-equivalence, and adversarial PNR mutant tests passing)
