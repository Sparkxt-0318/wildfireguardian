# Sprint 7 Decision Report: Full-Loop Certified Multi-Agency Escalation Framework

## 1. Executive Summary

Building directly on our verified `G3r_1000m + P3 (k=2) + Exact Multi-Trip MILP + Abort-Safe PNR` stack, Sprint 7 closes the entire wildfire evacuation planning loop across four operational agencies (Fire/County pickup vans, Forest Service corridor defense, Police contraflow/priority-lane control, and Aviation/Local Refuge fallback) under a single machine-checkable certificate architecture:

1. **Exact Failure-Cause Diagnosis Engine** ([src/diagnosis.py](file:///Users/jp/Desktop/wfg-exp-coupled-defense/src/diagnosis.py)):
   - Partitions every threatened village across `(g_cong, g_free, g_clear)` into **5 mutually exclusive, collectively exhaustive root causes** (`OPEN_TIER0`, `CAUSE_CONGESTION_ONLY`, `CAUSE_FIRE_HOLDABLE`, `CAUSE_JOINT_FIRE_AND_CONGESTION`, `CAUSE_UNHOLDABLE_CUTOFF`) with exact sub-reason proofs (`ALREADY_BURNING_AT_T0`, `CREW_UNREACHABLE_BEFORE_FIRE`, `VILLAGE_BURNS_BEFORE_VAN_LOADING`, `EXCEEDS_HOLD_CAP_OR_CORRIDOR_BUDGET`, `DISCONNECTED_ON_CLEAR_GRAPH`, `EXCEEDS_PNR_SAFETY_CAP`).
   - Verified with **0 misclassifications** across the synthetic 5-class fixture, PNR safety-cap escalation test, and a 30-graph randomized brute-force diagnosis oracle ([tests/test_diagnosis.py](file:///Users/jp/Desktop/wfg-exp-coupled-defense/tests/test_diagnosis.py)).
   - Across all 12 real-event snapshots (`1,244` threatened village-snapshots at `severe`/`gridlock`), rising civilian traffic shifts villages dramatically from `OPEN_TIER0` into `CAUSE_CONGESTION_ONLY` (`38` at `mild 2x` -> `66` at `severe 4x` -> `109` at `gridlock 6x`) and pushes **all `5/5` mild-regime `CAUSE_FIRE_HOLDABLE` villages into `CAUSE_JOINT_FIRE_AND_CONGESTION` under `gridlock (6x)`** — mathematically proving that arterial traffic jams invalidate single-agency Forest Service fireline holds unless Police simultaneously clear the approach corridor.

2. **Tier 2: Civilian Traffic Congestion + Police Contraflow / Priority-Lane Optimization** ([src/traffic_contraflow.py](file:///Users/jp/Desktop/wfg-exp-coupled-defense/src/traffic_contraflow.py)):
   - Reproducible, zero-private-data civilian load routing organically reproduces the historical bottlenecks of both disasters (`Skyway`, `Pentz Road`, `Clark Road`, `Neal Road`, `Concow Road`, `Butte Campus Drive` on Camp Fire; `경북대로`, `강남로`, `일직점곡로`, `충효로` on Uiseong-Andong) under monotonic BPR quartic congestion (`mild 2x`, `severe 4x`, `gridlock 6x`).
   - Deploying `M <= 2` Police teams (with a 10-minute police arrival safety buffer before fire arrival or peak congestion) restores edge travel time on selected contraflow corridors down to `1.2 * D_free[e]`.
   - Across all 12 snapshots at **`severe (4x)`**, coupled Police/Joint optimization lifts certified pickups from **`194 -> 229` (`+35` pickups, `+211` residents, `+15` unique villages)** vs `+0` pickups for Forest-only (`194`) and `+25` for naive volume-based Police `H_POL` (`219` pickups, `1,528` residents — coupled optimization beats `H_POL` by **`+10` pickups and `+70` residents**). Under **`gridlock (6x)`**, Joint 3-Agency lifts pickups from **`181 -> 220` (`+39` pickups, `+287` residents)** vs `182` Forest-only, `211` naive `H_POL`, and `218` Police-only.
   - Under `trapped_equity_first` (`severe 4x`), naive `H_POL` rescues only **`1`** trapped village across 10 actionable snapshots, whereas coupled Police / Joint 3-Agency rescues **`18` trapped villages** (including **`9`** trapped Paradise neighborhoods at `Camp 08:30 PST` vs `1` for `H_POL`).
   - **Four genuine, strictly super-additive cross-agency synergies** (requiring BOTH Forest Service holds AND Police contraflow over identical Police search spaces) occur on real snapshots: **`Uiseong 00:00 KST` & `01:00 KST` (`gridlock 6x`)** (`+1` pickup synergy each via `G3r_1000m:68` + `경북대로`), **`Camp 08:00 PST` (`trapped_equity_first`)** (`+1` trapped-neighborhood synergy rescuing `Eden Roc Drive` + `Pearson Road / Pentz Road` via `Bille Road` + `Butte Campus Drive / Clark Road`), and **`Camp 09:00 PST` (`trapped_equity_first`)** (`+1` pickup synergy via `Skyway` + `Neal Road / Butte Campus Drive`).
   - **Strict Monotonicity & Safety Invariants**: **0/100** synthetic Police monotonicity violations, **0/24** explicit real-snapshot Police addition violations, **0/24** 5-policy dominance violations, and **0/449** certified trip entrapments (`377/449` trips achieve `0 s` PNR exposure against unheld hold-collapse).

3. **Tier 3: Weather/Night-Gated Helicopter Rescue MILP + Certified Local TRA Fallback** ([src/aerial_tra.py](file:///Users/jp/Desktop/wfg-exp-coupled-defense/src/aerial_tra.py)):
   - Physical aviation gating (default `20.0 m/s` wind ceiling, VFR `nvg_enabled=False`, 5-minute LZ fire-arrival safety buffer) **honestly grounds 12/12 real snapshots (`96` grounded hours, `0` helicopter sorties)**: Uiseong `00:00–01:00 KST` by `GROUNDED_NIGHT_VFR` (`13.7–14.7 m/s`), Uiseong `12:00–18:00 KST` (`26.8–33.2 m/s`) and Camp Fire `07:30–09:00 PST` (`22.4–23.2 m/s`) by `GROUNDED_HIGH_WIND`, and Uiseong `21:00 KST` (`23.4 m/s`, night) by `GROUNDED_HIGH_WIND_AND_NIGHT`.
   - Exact Multi-Trip Helicopter MILP (`H_heli in {1, 2}`, `6` residents, `180 km/h` cruise, `480 s` loading dwell, `300 s` unload dwell, WGS-84 geodetic flight distance) achieves **0/25 disagreements** against pure exhaustive brute-force DFS on randomized synthetic instances.
   - Under sensitivity ablations, enabling **NVG (`20.0 m/s, nvg=True`)** unlocks Uiseong `00:00` and `01:00 KST` (`16` flyable hours, **`24` unreachable villages rescued, `24` sorties, `144` residents** for `H_heli=2`); raising the ceiling to **`25.0 m/s` (daytime VFR)** unlocks Camp Fire `07:30–09:00 PST` (`32` flyable hours, **`44` unreachable Paradise pockets rescued, `89` sorties, `476` residents**); combining **`25.0 m/s + NVG`** rescues **`76` unreachable villages (`132` sorties, `715` residents)** across `7/12` snapshots while keeping Uiseong `12:00–18:00 KST` (`26.8–33.2 m/s`) strictly grounded.
   - Automatic **Certified Local TRA Fallback** (`<= 2 km` foot walk at `1.2 m/s` or local shuttle to unburned shelters/wide arterial junctions) resolves **`24` grounded unholdable villages** under the `20 m/s` VFR default (including **`14` Paradise neighborhoods at `Camp 09:00 PST`** and **`4` villages each on Uiseong `18:00` and `21:00 KST`**), leaving **`403` village-snapshots** (`263` already inside the burned area at issue time `a=0` + `140` active pockets with no safe 2 km local refuge) with an honest mathematical proof of **`PRE_FIRE_EVAC_REQUIRED`**.

4. **Unified Standalone Certificate Verification** ([verify_coupled_certificate.py](file:///Users/jp/Desktop/wfg-exp-coupled-defense/verify_coupled_certificate.py)):
   - Extended with optional Part `(v)` verifying failure-cause diagnosis against `(g_cong, g_free)`, Tier 2 Police priority-lane speed restoration + 10-minute safety buffer + single-agency infeasibility for joint synergy certificates, and Tier 3 wind/night grounding consistency + geodetic helicopter sortie timing OR local TRA walk/shuttle witness OR `PRE_FIRE_EVAC_REQUIRED` local impossibility.
   - Remains **100% Python stdlib-only** (zero solver imports), rejects **12/12 adversarial mutants**, and verifies **40/40 certificates `[VALID]`** (`28/28` existing Sprints 1–6 certificates + `12/12` new `full_loop__*.json` certificates).

---

## 2. Full-Loop Escalation Architecture

```mermaid
flowchart TD
    V["Threatened Village v on (g_cong, g_free, g_clear)"] --> D["Exact Failure-Cause Classifier (src/diagnosis.py)"]
    D -->|"Feasible on g_cong"| T0["OPEN_TIER0: Tier 0 Baseline Fire/County Van MILP"]
    D -->|"Infeasible g_cong, Feasible g_free"| T2["CAUSE_CONGESTION_ONLY: Tier 2 Police Contraflow (1.2x D_free)"]
    D -->|"Infeasible g_free, <=2 Holds on g_cong"| T1["CAUSE_FIRE_HOLDABLE: Tier 1 Forest Service Corridor Holds"]
    D -->|"Infeasible Single-Agency, Feasible Joint"| J12["CAUSE_JOINT_FIRE_AND_CONGESTION: Joint Tier 1 + Tier 2 (3-Agency MILP)"]
    D -->|"Infeasible even with Holds + Free-Flow"| T3["CAUSE_UNHOLDABLE_CUTOFF: Escalate to Tier 3"]
    T3 --> G["Physical Aviation Gate (Wind <= Ceiling, Day/NVG, 5m LZ Margin)"]
    G -->|"FLYABLE"| HELI["Tier 3A: Exact Multi-Trip Helicopter MILP (180 km/h, 6 cap)"]
    G -->|"GROUNDED (Formal Proof)"| TRA["Tier 3B: Certified Local TRA Search (<= 2 km Walk 1.2 m/s / Shuttle)"]
    HELI -->|"Capacity Exhausted / LZ Unsafe"| TRA
    TRA -->|"Safe Unburned TRA Found"| TRAC["TRA_CERTIFIED (Verified Local Witness)"]
    TRA -->|"No Safe Unburned Local TRA"| PF["PRE_FIRE_EVAC_REQUIRED (Mathematical Impossibility Proof)"]
```

---

## 3. Part 1: Failure-Cause Diagnosis Breakdown Across All 12 Snapshots

Data source: [results/part7_diagnosis_and_traffic.json](file:///Users/jp/Desktop/wfg-exp-coupled-defense/results/part7_diagnosis_and_traffic.json). Parameters: `G3r_1000m`, `k_max = 2`, `max_hold_s = 3600 s` (`60 min`), `crew_reach_buffer_s = 900 s` (`15 min`), `tau_load = 600 s`. Counts partition **all threatened villages** (`Thr`, including `a = 0` already inside burned area, shown in parentheses as active non-burning `act` where relevant).

### 3.1 Stress-Level Comparison (`mild 2x` vs `severe 4x` vs `gridlock 6x`)

| Snapshot | Thr (`act`) | `mild (2x)` (`O / C / F / J / U`) | `severe (4x)` (`O / C / F / J / U`) | `gridlock (6x)` (`O / C / F / J / U`) | Diag. Wall (`4x`) |
| :--- | :---: | :---: | :---: | :---: | :---: |
| Uiseong `00:00 KST` | 84 (65) | `48 / 0 / 1 / 0 / 35` | `48 / 0 / 0 / 1 / 35` | `48 / 0 / 0 / 1 / 35` | 4.07 s |
| Uiseong `01:00 KST` | 84 (65) | `48 / 0 / 1 / 0 / 35` | `48 / 0 / 0 / 1 / 35` | `48 / 0 / 0 / 1 / 35` | 4.11 s |
| **Uiseong `12:00 KST`** | **84 (60)** | `44 / 1 / 2 / 0 / 37` | **`43 / 2 / 1 / 1 / 37`** | **`43 / 2 / 0 / 2 / 37`** | 2.86 s |
| Uiseong `14:00 KST` | 84 (55) | `42 / 2 / 0 / 0 / 40` | `42 / 2 / 0 / 0 / 40` | `42 / 2 / 0 / 0 / 40` | 1.81 s |
| Uiseong `15:00 KST` | 84 (49) | `35 / 0 / 0 / 0 / 49` | `35 / 0 / 0 / 0 / 49` | `34 / 1 / 0 / 0 / 49` | 0.62 s |
| Uiseong `16:00 KST` | 84 (36) | `24 / 0 / 0 / 0 / 60` | `24 / 0 / 0 / 0 / 60` | `22 / 2 / 0 / 0 / 60` | 0.56 s |
| Uiseong `18:00 KST` | 84 (53) | `43 / 0 / 0 / 0 / 41` | `42 / 1 / 0 / 0 / 41` | `42 / 1 / 0 / 0 / 41` | 1.65 s |
| Uiseong `21:00 KST` | 84 (50) | `42 / 0 / 0 / 0 / 42` | `41 / 1 / 0 / 0 / 42` | `40 / 2 / 0 / 0 / 42` | 0.52 s |
| Camp `07:30 PST` | 143 (140) | `127 / 3 / 0 / 0 / 8` | `132 / 3 / 0 / 0 / 8` | `131 / 4 / 0 / 0 / 8` | 0.99 s |
| **Camp `08:00 PST`** | **143 (137)** | `125 / 1 / 0 / 0 / 12` | **`116 / 15 / 0 / 0 / 12`** | **`95 / 36 / 0 / 0 / 12`** | 22.24 s |
| **Camp `08:30 PST`** | **143 (137)** | `90 / 30 / 1 / 0 / 17` | **`92 / 33 / 0 / 1 / 17`** | **`89 / 36 / 0 / 1 / 17`** | 18.62 s |
| **Camp `09:00 PST`** | **143 (134)** | `86 / 1 / 0 / 0 / 51` | **`83 / 9 / 0 / 0 / 51`** | **`69 / 23 / 0 / 0 / 51`** | 32.88 s |
| **12-Snapshot Totals** | **1,244 (981)** | **`754 / 38 / 5 / 0 / 427`** *(Thr=1,224)* | **`746 / 66 / 1 / 4 / 427`** | **`703 / 109 / 0 / 5 / 427`** | **90.93 s** |

*Legend: `O = OPEN_TIER0`, `C = CAUSE_CONGESTION_ONLY`, `F = CAUSE_FIRE_HOLDABLE`, `J = CAUSE_JOINT_FIRE_AND_CONGESTION`, `U = CAUSE_UNHOLDABLE_CUTOFF`. On Camp Fire `mild (2x)`, 5 lightly loaded peripheral nodes suffer zero congestion degradation relative to `g_clear` (`Thr = 138` vs `143` under `4x`/`6x`).*

### 3.2 Exact `CAUSE_UNHOLDABLE_CUTOFF` Sub-Reason Audit (`427` Village-Snapshots)

Because `CAUSE_UNHOLDABLE_CUTOFF` is invariant across congestion stress levels (it proves infeasibility even at free-flow `g_free`), the 427 unholdable village-snapshots decompose identically across all three congestion regimes:
- **`ALREADY_BURNING_AT_T0` (`a = 0`)**: **`263` (`61.6%`)** — `239` across Uiseong (`19` at 00:00/01:00 growing to `48` at 16:00) and `24` across Camp Fire (`3 / 6 / 6 / 9`).
- **`VILLAGE_BURNS_BEFORE_VAN_LOADING`**: **`78` (`18.3%`)** — fire reaches the village itself before the fastest unblocked van can arrive and complete 10-minute assisted loading (`60` Uiseong, `18` Camp Fire).
- **`EXCEEDS_HOLD_CAP_OR_CORRIDOR_BUDGET`**: **`71` (`16.6%`)** — requires holding `> 2` fire corridors or holding `> 60 min` even on `g_free` (`39` Uiseong, `32` Camp Fire, dominated by `27` isolated pockets at Camp `09:00 PST`).
- **`CREW_UNREACHABLE_BEFORE_FIRE`**: **`15` (`3.5%`)** — fire arrives faster than the 15-minute Forest Service crew safety buffer (`1` on Uiseong `16:00 KST`, `14` on Camp Fire `07:30–09:00 PST` where pre-positioned engines would be required).

Key operational takeaways from Part 1:
- **All 5 mutually exclusive causes appear simultaneously on `Uiseong 12:00 KST` (`severe 4x`)**: `43` `OPEN_TIER0`, `2` `CAUSE_CONGESTION_ONLY` (`기도리`, etc.), `1` `CAUSE_FIRE_HOLDABLE`, `1` `CAUSE_JOINT_FIRE_AND_CONGESTION` (`사촌리`), and `37` `CAUSE_UNHOLDABLE_CUTOFF`.
- **Congestion converts pure Tier 1 into Joint Tier 1+2**: Every single one of the `5` `CAUSE_FIRE_HOLDABLE` village-snapshots under `mild (2x)` (`사촌리` at Uiseong `00:00/01:00/12:00`, a second Uiseong `12:00` village, and `Kilcrease Circle / Sean Court` at Camp `08:30 PST`) degrades into `CAUSE_JOINT_FIRE_AND_CONGESTION` under `gridlock (6x)`! Deploying a Forest Service crew without Police traffic control yields zero unlock on those villages.

---

## 4. Part 2: Tier 2 Traffic Congestion & Police Contraflow Bake-Off

Data source: [results/part7_diagnosis_and_traffic.json](file:///Users/jp/Desktop/wfg-exp-coupled-defense/results/part7_diagnosis_and_traffic.json). Fleet setup: `F = 2` vans, `C_van = 8`, `tau_load = 600 s`, `K = 2` Forest Service crews (`15-min` safety buffer), `M = 2` Police teams (`10-min` safety buffer, `5 km` arterial contraflow corridors restoring `D_cong[e]` to `1.2 * D_free[e]`), Exact Multi-Trip HiGHS MILP + continuous-time tail completion.

### 4.1 Primary Bake-Off under `severe (4x)` Congestion (`throughput_first`)

| Snapshot | Unmitigated `(K=0,M=0)` | Forest-Only `(K=2,M=0)` | Naive `H_POL` `(K=0,M=2)` | Police-Only `(K=0,M=2)` | Joint 3-Agency `(K=2,M=2)` | Active Police Corridors (Joint) | Entrap. | Wall |
| :--- | :---: | :---: | :---: | :---: | :---: | :--- | :---: | :---: |
| Uiseong `00:00 KST` | 12p / 85r | 12p / 85r | 13p / 84r | **14p / 95r** | **14p / 95r** | `경북대로 (POL:0, 13)` | 0 | 43.7 s |
| Uiseong `01:00 KST` | 12p / 85r | 12p / 85r | 13p / 84r | **14p / 95r** | **14p / 95r** | `경북대로 (POL:0, 13)` | 0 | 43.7 s |
| Uiseong `12:00 KST` | 11p / 73r | 11p / 77r | 12p / 78r | **12p / 81r** | **12p / 81r** | `경북대로 (POL:0)`, `일직점곡로 (POL:10)` | 0 | 30.5 s |
| Uiseong `14:00 KST` | 11p / 76r | 11p / 76r | 12p / 78r | **13p / 86r** | **13p / 86r** | `경북대로 (POL:0)`, `POL:10` | 0 | 30.6 s |
| **Uiseong `15:00 KST`** | 18p / 131r | 18p / 131r | 23p / 156r | **24p / 150r** | **24p / 150r** | `Geomam-gyo Bridge (POL:7)`, `남일로 (POL:9)` | 0 | 47.8 s |
| Uiseong `16:00 KST` | 12p / 87r | 12p / 87r | 12p / 90r | **13p / 101r** | **13p / 101r** | `구미양지마길 (POL:4)` | 0 | 44.1 s |
| Uiseong `18:00 KST` | 17p / 115r | 17p / 115r | 18p / 119r | **18p / 123r** | **18p / 123r** | `경북대로 (POL:0)`, `일직점곡로 (POL:9)` | 0 | 44.8 s |
| **Uiseong `21:00 KST`** | 23p / 151r | 23p / 151r | 25p / 159r | **26p / 175r** | **26p / 175r** | `Geomam-gyo Bridge (POL:8)` | 0 | 74.2 s |
| Camp `07:30 PST` | 18p / 132r | 18p / 132r | 22p / 160r | **22p / 160r** | **22p / 160r** | `Skyway (POL:0)`, `New Skyway (POL:2)` | 0 | 154.3 s |
| **Camp `08:00 PST`** | 19p / 140r | 19p / 140r | 20p / 144r | **22p / 160r** | **22p / 160r** | `Butte Campus Dr (POL:1)`, `Clark Rd (POL:8)` | 0 | 128.6 s |
| **Camp `08:30 PST`** | 21p / 160r | 21p / 160r | 25p / 192r | **27p / 188r** | **27p / 188r** | `Skyway (POL:0)`, `Butte Campus Dr (POL:1)` | 0 | 78.6 s |
| Camp `09:00 PST` | 20p / 152r | 20p / 152r | 24p / 184r | **24p / 184r** | **24p / 184r** | `Skyway (POL:0)`, `New Skyway (POL:2)` | 0 | 45.1 s |
| **12-Snapshot Totals** | **194p / 1,387r** | **194p / 1,391r** | **219p / 1,528r** | **229p / 1,598r** | **229p / 1,598r** | **+35p / +211r vs Base; +10p / +70r vs `H_POL`** | **0** | **766.0 s** |

### 4.2 Extreme Stress Bake-Off under `gridlock (6x)` Congestion (`throughput_first`)

| Snapshot | Unmitigated | Forest-Only | Naive `H_POL` | Police-Only | Joint 3-Agency | Cross-Agency Synergy (`J - F - P`) | Joint Forest + Police Corridors |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :--- |
| **Uiseong `00:00 KST`** | 12p / 79r | 12p / 85r | 13p / 90r | 14p / 98r | **15p / 97r** | **YES (`+1p` super-additive!)** | `G3r_1000m:68 (16.65m)` + `경북대로 (POL:0, 13)` |
| **Uiseong `01:00 KST`** | 12p / 79r | 12p / 85r | 13p / 90r | 14p / 98r | **15p / 97r** | **YES (`+1p` super-additive!)** | `G3r_1000m:68 (16.65m)` + `경북대로 (POL:0, 13)` |
| Uiseong `12:00 KST` | 11p / 73r | 11p / 77r | 11p / 76r | 12p / 81r | **12p / 82r** | `+1r` over Police (`F+P` active) | `G3r_1000m:37 (2.78m)` + `경북대로 (0)`, `일직점곡로 (10)` |
| Uiseong `14:00 KST` | 11p / 71r | 11p / 71r | 12p / 78r | 12p / 82r | **12p / 82r** | 0 | `경북대로 (POL:0, 7)` |
| Uiseong `15:00 KST` | 17p / 123r | 17p / 123r | 20p / 140r | 20p / 140r | **20p / 140r** | 0 | `강남로 (POL:0)`, `경북대로 (POL:3)` |
| Uiseong `16:00 KST` | 11p / 82r | 11p / 82r | 13p / 104r | 13p / 104r | **13p / 104r** | 0 | `강남로 (POL:1)`, `구미양지마길 (POL:4)` |
| Uiseong `18:00 KST` | 16p / 111r | 16p / 111r | 17p / 115r | 17p / 119r | **17p / 119r** | 0 | `구미양지마길 (POL:4)`, `POL:10` |
| Uiseong `21:00 KST` | 21p / 135r | 21p / 135r | 22p / 148r | 23p / 155r | **23p / 155r** | 0 | `경동로 (POL:1)`, `POL:13` |
| Camp `07:30 PST` | 16p / 120r | 16p / 120r | 23p / 164r | 23p / 164r | **23p / 164r** | 0 | `Skyway (POL:0)`, `New Skyway (POL:2)` |
| Camp `08:00 PST` | 18p / 136r | 19p / 140r | 21p / 148r | 21p / 152r | **21p / 152r** | 0 | `Skyway (POL:0)` |
| **Camp `08:30 PST`** | 18p / 132r | 18p / 140r | 23p / 172r | **26p / 200r** | **26p / 200r** | 0 (`+3p/+28r` vs `H_POL`) | `Skyway (POL:0)`, `Butte Campus Dr (POL:1)` |
| Camp `09:00 PST` | 18p / 136r | 18p / 136r | 23p / 172r | 23p / 172r | **23p / 172r** | 0 | `Skyway (POL:0)`, `New Skyway (POL:2)` |
| **12-Snapshot Totals** | **181p / 1,277r** | **182p / 1,305r** | **211p / 1,497r** | **218p / 1,565r** | **220p / 1,564r** | **2 strict gridlock synergies** | **+39p vs Base; +9p vs `H_POL`** |

### 4.3 Trapped-Village Equity Mode (`trapped_equity_first`, `severe 4x`) & Cross-Agency Synergy Audit

When `priority_mode = "trapped_equity_first"` prioritizes baseline-trapped villages over fast turnaround loops, **coupled Police routing crushes naive `H_POL` (`18` vs `1` trapped villages rescued!)** and reveals **two additional genuine cross-agency synergies on Camp Fire**:

| Snapshot (`severe 4x`, Equity) | Trapped Rescued `(Base / For / H_POL / Pol / Joint)` | Total Pickups `(Base / For / H_POL / Pol / Joint)` | Cross-Agency Synergy | Joint Corridors & Rescued Trapped Villages |
| :--- | :---: | :---: | :---: | :--- |
| Uiseong `00:00 KST` | `0 / 0 / 0 / 1 / 1` | `12 / 12 / 13 / 12 / 11` | Joint `F+P` increases trapped pickups (`사촌리`) | `일직점곡로 (3, 13.6m) + G3r:4 (13.2m)` + `일직점곡로 (POL:21)` -> `사촌리` |
| Uiseong `01:00 KST` | `0 / 0 / 0 / 1 / 1` | `12 / 12 / 13 / 12 / 11` | Joint `F+P` increases trapped pickups (`사촌리`) | `일직점곡로 (3, 13.6m) + G3r:4 (13.2m)` + `일직점곡로 (POL:21)` -> `사촌리` |
| Uiseong `12:00 KST` | `0 / 0 / 0 / 1 / 1` | `11 / 11 / 12 / 11 / 11` | 0 | `POL:11, 25` -> `기도리` |
| Uiseong `14:00 KST` | `0 / 0 / 0 / 1 / 1` | `11 / 11 / 12 / 11 / 11` | 0 | `POL:10, 24` -> `기도리` |
| Uiseong `18:00 KST` | `0 / 0 / 0 / 0 / 0` | `17 / 17 / 18 / 18 / 18` | 0 | `경북대로 (POL:0)`, `일직점곡로 (POL:9)` |
| Uiseong `21:00 KST` | `0 / 1 / 0 / 1 / 1` | `23 / 12 / 25 / 17 / 17` | 0 | `추목로 (POL:6)`, `Geomam-gyo Bridge (POL:8)` -> `동변리` (`+5p` over Forest-only!) |
| Camp `07:30 PST` | `0 / 0 / 0 / 0 / 0` | `18 / 18 / 22 / 22 / 22` | 0 | `Skyway (POL:0)`, `New Skyway (POL:2)` |
| **Camp `08:00 PST`** | **`0 / 0 / 0 / 1 / 2`** | `19 / 19 / 20 / 22 / 20` | **YES (`+1` trapped village synergy!)** | **`Bille Road (G3r:9, 30.0m)` + `Butte Campus Dr (1)` + `Clark Rd (8)`** -> `Eden Roc Dr`, `Pearson Rd / Pentz Rd` |
| **Camp `08:30 PST`** | **`0 / 0 / 1 / 9 / 9`** | `21 / 21 / 24 / 27 / 27` | 0 (`9x` naive `H_POL`!) | `Skyway (POL:0)`, `Butte Campus Dr (POL:1)` -> `9` trapped neighborhoods (`Pentz Rd`, `Ranch Dr`, `Durham-Pentz`, etc.) |
| **Camp `09:00 PST`** | **`0 / 0 / 0 / 2 / 2`** | `20 / 20 / 24 / 20 / 21` | **YES (`+1p` pickup synergy!)** | **`Skyway (G3r:11, 21.4m)` + `Butte Campus Dr (1)` + `Neal Rd (14)`** -> `Cole Miller Rd / Stoney Brook Ln`, `Nunneley Rd / Sawmill Rd` |
| **10-Snapshot Totals** | **`0 / 1 / 1 / 17 / 18`** | — | **2 equity synergies** | **Coupled 3-Agency rescues `18` trapped villages vs `1` for naive `H_POL`** |

**Monotonicity & Safety Verification Summary:**
- Synthetic Police monotonicity checks ([tests/test_full_loop.py](file:///Users/jp/Desktop/wfg-exp-coupled-defense/tests/test_full_loop.py)): **`100/100` passed (`0` violations)**; BPR stress ordering `D_free <= D_mild <= D_severe <= D_gridlock` verified on every edge across all 50 synthetic graphs.
- Real-snapshot Police monotonicity checks: **`24/24` passed (`0` violations)** across all 12 snapshots + **`0/24` dominance violations** across all `severe` and `gridlock` 5-policy bake-offs.
- Certified entrapments across all `449` Joint 3-Agency trips (`12` snapshots × `severe` + `gridlock`): **`0` entrapments** (`377/449` trips are `full_abort_safe` with `0 s` PNR exposure against unheld hold-collapse).

---

## 5. Part 3: Tier 3 Weather/Night-Gated Helicopter Rescue & Certified Local TRA Fallback

Data source: [results/part7_aerial_and_tra.json](file:///Users/jp/Desktop/wfg-exp-coupled-defense/results/part7_aerial_and_tra.json). Targets: all `427` `CAUSE_UNHOLDABLE_CUTOFF` village-snapshots (including `263` already burning at `t = 0` and `164` active unreachable pockets). Helicopter parameters: `capacity = 6` residents, `cruise = 180 km/h` (`50 m/s`), `load_dwell = 480 s`, `unload_dwell = 300 s`, `lz_margin = 300 s` (`5 min`), WGS-84 geodetic distance. Local TRA parameters: `max_radius = 2,000 m`, foot walk `1.2 m/s` or local shuttle on `g_cong` to unburned shelters/wide arterial junctions.

### 5.1 Per-Snapshot Aviation Grounding, Helicopter Rescue, and Local TRA Breakdown (`H_heli = 2`)

| Snapshot | Wind (`m/s`) | Local Hr | Unhold. (`act`) | Default `20 m/s VFR` Status | `20 VFR` (`Heli / TRA / PreFire`) | `20 NVG` (`Heli v / sort. / res.`) | `25 VFR` (`Heli v / sort. / res.`) | `25 NVG` (`Heli v / TRA / PreFire`) |
| :--- | :---: | :---: | :---: | :--- | :---: | :---: | :---: | :---: |
| Uiseong `00:00 KST` | 13.7 | `00:00` | 35 (16) | `GROUNDED_NIGHT_VFR` | `0 / 1 / 34` | **`12v / 12s / 72r`** | `0 / 0 / 0` (night) | `12 / 0 / 23` |
| Uiseong `01:00 KST` | 14.7 | `01:00` | 35 (16) | `GROUNDED_NIGHT_VFR` | `0 / 1 / 34` | **`12v / 12s / 72r`** | `0 / 0 / 0` (night) | `12 / 0 / 23` |
| Uiseong `12:00 KST` | 32.3 | `12:00` | 37 (13) | `GROUNDED_HIGH_WIND` | `0 / 0 / 37` | `0 / 0 / 0` | `0 / 0 / 0` | `0 / 0 / 37` |
| Uiseong `14:00 KST` | 33.2 | `14:00` | 40 (11) | `GROUNDED_HIGH_WIND` | `0 / 0 / 40` | `0 / 0 / 0` | `0 / 0 / 0` | `0 / 0 / 40` |
| Uiseong `15:00 KST` | 33.2 | `15:00` | 49 (14) | `GROUNDED_HIGH_WIND` | `0 / 0 / 49` | `0 / 0 / 0` | `0 / 0 / 0` | `0 / 0 / 49` |
| Uiseong `16:00 KST` | 33.2 | `16:00` | 60 (12) | `GROUNDED_HIGH_WIND` | `0 / 0 / 60` | `0 / 0 / 0` | `0 / 0 / 0` | `0 / 0 / 60` |
| **Uiseong `18:00 KST`** | 26.8 | `18:00` | 41 (10) | `GROUNDED_HIGH_WIND` | **`0 / 4 / 37`** | `0 / 0 / 0` | `0 / 0 / 0` | `0 / 4 / 37` |
| **Uiseong `21:00 KST`** | 23.4 | `21:00` | 42 (8) | `GROUNDED_HIGH_WIND_AND_NIGHT` | **`0 / 4 / 38`** | `0 / 0 / 0` | `0 / 0 / 0` | **`8 / 0 / 34`** |
| Camp `07:30 PST` | 23.2 | `07:30` | 8 (5) | `GROUNDED_HIGH_WIND` | `0 / 0 / 8` | `0 / 0 / 0` | **`2v / 5s / 24r`** | `2 / 0 / 6` |
| Camp `08:00 PST` | 23.2 | `08:00` | 12 (6) | `GROUNDED_HIGH_WIND` | `0 / 0 / 12` | `0 / 0 / 0` | **`6v / 15s / 78r`** | `6 / 0 / 6` |
| Camp `08:30 PST` | 22.8 | `08:30` | 17 (11) | `GROUNDED_HIGH_WIND` | `0 / 0 / 17` | `0 / 0 / 0` | **`9v / 17s / 94r`** | `9 / 0 / 8` |
| **Camp `09:00 PST`** | 22.4 | `09:00` | 51 (42) | `GROUNDED_HIGH_WIND` | **`0 / 14 / 37`** | `0 / 0 / 0` | **`27v / 52s / 280r`** | `27 / 0 / 24` |
| **12-Snapshot Totals** | — | — | **427 (164)** | **0/12 Flyable (96h grounded)** | **`0 / 24 / 403`** | **`24v / 24s / 144r`** | **`44v / 89s / 476r`** | **`76 / 4 / 347`** |

### 5.2 Full Wind-Ceiling × NVG × Fleet-Size Sensitivity Sweep (`15 / 20 / 25 m/s`)

| Policy Configuration | Flyable Snapshots | Flyable / Grounded Hours | Heli Sorties | Heli Villages Rescued | Heli Residents | `TRA_CERTIFIED` Remaining | `PRE_FIRE_EVAC_REQUIRED` |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `15.0 m/s`, VFR (`nvg=False`), `H_heli in {1, 2}` | 0 / 12 | `0 h / 96 h` | 0 | 0 | 0 | 24 | 403 |
| `15.0 m/s`, NVG (`nvg=True`), `H_heli = 1` | 2 / 12 | `16 h / 80 h` | 18 | 18 | 108 | 22 | 387 |
| `15.0 m/s`, NVG (`nvg=True`), `H_heli = 2` | 2 / 12 | `16 h / 80 h` | 24 | 24 | 144 | 22 | 381 |
| **`20.0 m/s`, VFR (`nvg=False`, Operational Default)** | **0 / 12** | **`0 h / 96 h`** | **0** | **0** | **0** | **24** | **403** |
| `20.0 m/s`, NVG (`nvg=True`), `H_heli = 1` | 2 / 12 | `16 h / 80 h` | 18 | 18 | 108 | 22 | 387 |
| **`20.0 m/s`, NVG (`nvg=True`), `H_heli = 2`** | **2 / 12** | **`16 h / 80 h`** | **24** | **24** | **144** | **22** | **381** |
| `25.0 m/s`, VFR (`nvg=False`), `H_heli = 1` | 4 / 12 | `32 h / 64 h` | 50 | 28 | 270 | 21 | 378 |
| **`25.0 m/s`, VFR (`nvg=False`), `H_heli = 2`** | **4 / 12** | **`32 h / 64 h`** | **89** | **44** | **476** | **10** | **373** |
| `25.0 m/s`, NVG (`nvg=True`), `H_heli = 1` | 7 / 12 | `56 h / 40 h` | 86 | 54 | 469 | 15 | 358 |
| **`25.0 m/s`, NVG (`nvg=True`), `H_heli = 2`** | **7 / 12** | **`56 h / 40 h`** | **132** | **76** | **715** | **4** | **347** |

**Key Aviation & Local Refuge Insights:**
- **Honest Grounding Exposes the "Magic Helicopter" Fallacy**: At the standard `20.0 m/s` operational ceiling without NVG, helicopters are grounded for **100% (`96/96 h`)** of these extreme wildfire hours! Even at `25.0 m/s + NVG`, all 5 peak afternoon/evening Uiseong snapshots (`12:00–18:00 KST`, `26.8–33.2 m/s`) remain grounded.
- **NVG Capability Directly Unlocks Calm Nighttime Rescues**: Uiseong `00:00` and `01:00 KST` have moderate winds (`13.7–14.7 m/s`, well below even `15.0 m/s`), so adding NVG-rated flight crews converts `16` grounded hours into `24` certified village rescues (`144` residents), cutting `PRE_FIRE_EVAC_REQUIRED` by `22` village-snapshots.
- **Certified Local TRA Rescues Grounded Pockets on Foot**: All `24` `TRA_CERTIFIED` rescues under `20 m/s VFR` are verified **on foot at `1.2 m/s`** (immune to road gridlock) to unburned wide arterial junctions — including **`14` Paradise pockets at `Camp 09:00 PST`** (e.g., `351 m / 295 s` walk to `Clark Road / Doubletree Road`) and **`4` villages each on Uiseong `18:00` and `21:00 KST`**.

---

## 6. Full-Loop Coverage Funnel Across All 12 Snapshots (`severe 4x` Congestion)

Every threatened village-snapshot (`1,244` total = `981` active non-burning + `263` already inside burned area `a = 0`) is accounted for with **zero unaccounted gaps**:

| Escalation Tier | Operational Default (`20 m/s VFR`) | With NVG (`20 m/s NVG, H=2`) | Heavy-Lift Daytime (`25 m/s VFR, H=2`) | Combined Upper Bound (`25 m/s NVG, H=2`) |
| :--- | :---: | :---: | :---: | :---: |
| **Total Threatened Village-Snapshots** | **1,244 (100.0%)** | **1,244 (100.0%)** | **1,244 (100.0%)** | **1,244 (100.0%)** |
| -> **Tier 0**: Open Baseline Ground (`OPEN_TIER0`) | 746 (60.0%) | 746 (60.0%) | 746 (60.0%) | 746 (60.0%) |
| -> **Tier 1**: Forest Service Holds (`CAUSE_FIRE_HOLDABLE`) | 1 (0.1%) | 1 (0.1%) | 1 (0.1%) | 1 (0.1%) |
| -> **Tier 2**: Police Contraflow (`CAUSE_CONGESTION_ONLY`) | 66 (5.3%) | 66 (5.3%) | 66 (5.3%) | 66 (5.3%) |
| -> **Joint Tier 1+2**: Forest + Police (`CAUSE_JOINT_FIRE_AND_CONGESTION`) | 4 (0.3%) | 4 (0.3%) | 4 (0.3%) | 4 (0.3%) |
| *Subtotal Resolvable by Ground Tiers 0–2* | *817 (65.7%)* | *817 (65.7%)* | *817 (65.7%)* | *817 (65.7%)* |
| -> **Tier 3A**: Certified Helicopter Rescue (`FLYABLE`) | **0 (0.0%)** | **24 (1.9%)** | **44 (3.5%)** | **76 (6.1%)** |
| -> **Tier 3B**: Certified Local TRA Fallback (`<= 2 km`) | **24 (1.9%)** | **22 (1.8%)** | **10 (0.8%)** | **4 (0.3%)** |
| *Total Post-Issue Resolvable (All Active Tiers 0–3)* | *841 (67.6%)* | *863 (69.4%)* | *871 (70.0%)* | *897 (72.1%)* |
| -> **Honest `PRE_FIRE_EVAC_REQUIRED` (Active `a > 0`)** | **140 (11.3%)** | **118 (9.5%)** | **110 (8.8%)** | **84 (6.8%)** |
| -> **Honest `PRE_FIRE_EVAC_REQUIRED` (Already Burning `a = 0`)** | **263 (21.1%)** | **263 (21.1%)** | **263 (21.1%)** | **263 (21.1%)** |

*On active non-burning threatened villages (`981` total): Ground Tiers 0–2 resolve `817/981` (`83.3%`), Tier 3 Local TRA resolves an additional `24/981` (`2.4%`, total `85.7%` under `20 m/s VFR`), NVG helicopters push resolution to `863/981` (`88.0%`), and `25 m/s + NVG` reaches `897/981` (`91.4%`), proving mathematically that the remaining `84` to `140` active pockets (plus all `263` already-burning villages) strictly require pre-fire early evacuation prior to issue time.*

---

## 7. Standalone-Verified Full-Loop Certificates (40/40 `[VALID]`)

All `28` prior Sprints 1–6 certificates plus `12` new Sprint 7 certificates (`40/40`) pass standalone verification via `python3 verify_coupled_certificate.py results/certificates/*.json` (stdlib-only, zero solver imports):

| Certificate File | Event & Snapshot | Village | Verified Tier & Cause | Key Independently Verified Witness / Proof |
| :--- | :--- | :--- | :--- | :--- |
| [full_loop__camp_0800_tier2_police__v11024.json](file:///Users/jp/Desktop/wfg-exp-coupled-defense/results/certificates/full_loop__camp_0800_tier2_police__v11024.json) | Camp `08:00 PST` | `Adobe Ln / Minner Mtn Rd` | `TIER_2_POLICE` (`CONGESTION_ONLY`) | Police `[15, 23]` (`Honey Run Rd`, `Brookside Dr`); `0 s` PNR exposure (`full_abort_safe`) |
| [full_loop__camp_0830_tier2_police__v10108.json](file:///Users/jp/Desktop/wfg-exp-coupled-defense/results/certificates/full_loop__camp_0830_tier2_police__v10108.json) | Camp `08:30 PST` | `Centerville Rd / Honey Run Rd` | `TIER_2_POLICE` (`CONGESTION_ONLY`) | Police `[10]` (`Neal Rd`); `0 s` PNR exposure (`full_abort_safe`) |
| [full_loop__uiseong_1400_tier2_police__v5143.json](file:///Users/jp/Desktop/wfg-exp-coupled-defense/results/certificates/full_loop__uiseong_1400_tier2_police__v5143.json) | Uiseong `14:00 KST` | `기도리` | `TIER_2_POLICE` (`CONGESTION_ONLY`) | Police `[10, 24]`; `0 s` PNR exposure (`full_abort_safe`) |
| [full_loop__uiseong_1200_joint_t1_t2__v8726.json](file:///Users/jp/Desktop/wfg-exp-coupled-defense/results/certificates/full_loop__uiseong_1200_joint_t1_t2__v8726.json) | Uiseong `12:00 KST` | `사촌리` | `JOINT_TIER_1_2` (`JOINT_FIRE_CONG`) | Holds `{13: 487s, 15: 599s}` (1s minimal!) + Police `[14]` (`강남5길`); single-agency infeasibility proven! |
| [full_loop__uiseong_0000_joint_t1_t2__v8726.json](file:///Users/jp/Desktop/wfg-exp-coupled-defense/results/certificates/full_loop__uiseong_0000_joint_t1_t2__v8726.json) | Uiseong `00:00 KST` | `사촌리` | `JOINT_TIER_1_2` (`JOINT_FIRE_CONG`) | Holds `{9: 804s, 11: 782s}` (`일직점곡로`, 1s minimal!) + Police `[14, 21]`; single-agency infeasibility proven! |
| [full_loop__camp_0830_joint_t1_t2__v13357.json](file:///Users/jp/Desktop/wfg-exp-coupled-defense/results/certificates/full_loop__camp_0830_joint_t1_t2__v13357.json) | Camp `08:30 PST` | `Kilcrease Cir / Sean Ct` | `JOINT_TIER_1_2` (`JOINT_FIRE_CONG`) | Hold `{849: 1343s}` (`Clark Rd`, 1s minimal!) + Police `[10, 11, 14, 22]` (`Neal Rd`, `Brookside Dr`); single-agency infeasibility proven! |
| [full_loop__uiseong_0000_tier3_heli_nvg20__v5709.json](file:///Users/jp/Desktop/wfg-exp-coupled-defense/results/certificates/full_loop__uiseong_0000_tier3_heli_nvg20__v5709.json) | Uiseong `00:00 KST` | `하령리` | `TIER_3_HELICOPTER` (`UNHOLDABLE`) | `FLYABLE` (`13.7 m/s`, `nvg=True`): geodetic sortie `7176 -> 5709@225..705 -> 7176@930` (`6` residents) |
| [full_loop__camp_0800_tier3_heli_day25__v12882.json](file:///Users/jp/Desktop/wfg-exp-coupled-defense/results/certificates/full_loop__camp_0800_tier3_heli_day25__v12882.json) | Camp `08:00 PST` | `Belleview Dr / Pamela Dr` | `TIER_3_HELICOPTER` (`UNHOLDABLE`) | `FLYABLE` (`23.2 <= 25.0 m/s`, daytime): sortie `10755 -> 12882@308..788 -> 10252@1061` (`6` residents) |
| [full_loop__uiseong_1800_grounded_tra__v18434.json](file:///Users/jp/Desktop/wfg-exp-coupled-defense/results/certificates/full_loop__uiseong_1800_grounded_tra__v18434.json) | Uiseong `18:00 KST` | `분토리` | `TIER_3_LOCAL_TRA` (`UNHOLDABLE`) | `GROUNDED_HIGH_WIND` (`26.8 > 20.0 m/s`) -> certified `43 m / 37 s` foot walk to unburned arterial junction `18440` |
| [full_loop__camp_0900_grounded_tra__v11033.json](file:///Users/jp/Desktop/wfg-exp-coupled-defense/results/certificates/full_loop__camp_0900_grounded_tra__v11033.json) | Camp `09:00 PST` | `ov:03c14bbe` (Paradise) | `TIER_3_LOCAL_TRA` (`UNHOLDABLE`) | `GROUNDED_HIGH_WIND` (`22.4 > 20.0 m/s`) -> certified `351 m / 295 s` walk to `Clark Rd / Doubletree Rd` |
| [full_loop__uiseong_1200_prefire_evac__v904.json](file:///Users/jp/Desktop/wfg-exp-coupled-defense/results/certificates/full_loop__uiseong_1200_prefire_evac__v904.json) | Uiseong `12:00 KST` | `원당리` (`fa=3625s`) | `PRE_FIRE_EVAC_REQUIRED` | Ground infeasible + `GROUNDED_HIGH_WIND` (`32.3 m/s`) + proven zero reachable unburned local TRA `<= 2 km` |
| [full_loop__camp_0830_prefire_evac__v11874.json](file:///Users/jp/Desktop/wfg-exp-coupled-defense/results/certificates/full_loop__camp_0830_prefire_evac__v11874.json) | Camp `08:30 PST` | `American Way / Clark Rd` (`fa=2178s`) | `PRE_FIRE_EVAC_REQUIRED` | Ground infeasible + `GROUNDED_HIGH_WIND` (`22.8 m/s`) + proven zero reachable unburned local TRA `<= 2 km` |

---

## 8. Honest Failure Modes & Research Paper Positioning

### 8.1 Honest Limitations & Operational Failure Modes

1. **Static BPR Congestion Approximation vs Dynamic Queue Spillback**: Our civilian congestion model routes village populations along shortest paths with transparent, deterministic BPR multipliers (`2x / 4x / 6x`) and models Police contraflow as an instantaneous `1.2 * D_free` edge-speed restoration after verifying the 10-minute police arrival safety buffer. Real evacuation queues exhibit time-dependent shockwaves, intersection spillback, and non-zero setup transition intervals before contraflow clears queued vehicles.
2. **Smoke/Visibility & Micro-Site LZ Clearance Not Modeled**: The aviation gate enforces upper-level/gust wind ceilings, night VFR/NVG rules, and 5-minute fire-arrival LZ margins, but does not model dense canyon smoke visibility (IMC), powerlines, canopy slope, or rotor-wash ember hazards at candidate village LZs. Similarly, `wide_arterial_junction` TRA candidates rely on road class (`>= 3` incident edges on primary–tertiary roads) and unburned 375 m cell arrival rather than fine-grained parcel-level radiant heat flux or fuel-clearance audits; field human review is strictly required before designating any clearing as a TRA.
3. **Runtime Bottleneck on Dense 140+ Village Graphs**: While exact Failure-Cause Diagnosis runs in `0.5 s–4.1 s` on all 8 Uiseong snapshots, Camp Fire `09:00 PST` (`gridlock`) takes `111.0 s` due to repeated `P3 (k=2)` hypergraph passes across `g_cong`, `g_free`, and `g_pol_all`, and the full 5-policy bake-off takes `30–74 s` on Uiseong vs `45–186 s` on Camp Fire `07:30–08:00`. Parallelizing candidate Police-pair MILP certifications within a snapshot (matching our Sprint 6 parallel-envelope architecture) is the clear next engineering step for `< 30 s` interactive tabletop latency.
4. **Pre-Fire Structural Limits**: Even combining all four agencies with `25 m/s + NVG` helicopters and local TRAs still leaves `347/1,244` (`27.9%`) threatened village-snapshots (`263` already inside the burned area at issue time + `84` active pockets) strictly unrescuable after issue time. This is not a solver weakness; it is an honest physical boundary proving that **early pre-fire evacuation orders** remain irreplaceable during extreme wind-driven runs.

### 8.2 How This 4-Agency Certified Escalation Loop Crystallizes into a Research Paper

Across Sprints 1–7, the project has evolved from a single-agency dynamic shortest-path solver into a sharp, unified, submission-ready systems + operations-research paper:

- **Core Thesis**: *Certified Multi-Agency Wildfire Evacuation Escalation* — replacing opaque single-agency heuristics with an exact, machine-checkable hierarchy that (1) **diagnoses why** each threatened community fails unassisted evacuation, (2) **couples four real agencies** (Fire vans, Forest Service corridor holds, Police contraflow, and weather-gated Aviation/Local TRA) via exact parametric hypergraphs and strictly monotone HiGHS MILP scheduling, (3) enforces **abort-safe Point-of-No-Return (PNR) recourse** (`0` entrapped vehicles under shock), and (4) exports **standalone stdlib-verifiable JSON certificates** (`0` solver imports) that prove both positive rescue plans AND honest operational impossibilities (`GROUNDED_HIGH_WIND`, `PRE_FIRE_EVAC_REQUIRED`).
- **Four Distinct Quantitative Findings Grounded in Real Disasters (Uiseong-Andong 2025 & Camp Fire 2018)**:
  1. *Granularity & Exactness*: `G3r_1000m + P3 (k=2)` compresses raw OSM/Overture graphs by `10–30x` while preserving `0/2,400` brute-force oracle disagreements and exact 1-second minimal corridor holds.
  2. *Traffic Dominance & Cross-Agency Coupling*: Under severe/gridlock civilian traffic, Police contraflow dominates single-agency Fire/Forest gains (`+35` to `+39` pickups across 12 snapshots; `18` vs `1` trapped villages rescued compared to naive volume-triage `H_POL`), while genuine super-additive Forest + Police synergy unlocks villages and trapped pockets unreachable by either agency alone.
  3. *Abort-Safe Recourse*: PNR gating + Green 2.0x pre-staging eliminates `100%` of vehicle entrapments (`34 -> 0` vs static nominal, `2 -> 0` vs reactive replanning across 32 shock worlds; `0/449` entrapments in the 3-agency congested suite).
  4. *Physical Aviation Honesty & Local Refuge Fallback*: Enforcing realistic wind/night ceilings honestly grounds `12/12` extreme-regime snapshots at `20 m/s VFR` (refuting "magic helicopter" assumptions), quantifies exact NVG (`+24` villages) and heavy-lift (`+44` villages) sensitivities, certifies `24` grounded pockets via `<= 2 km` foot-walk TRAs, and issues mathematically auditable `PRE_FIRE_EVAC_REQUIRED` proofs for the remaining `403` village-snapshots.
