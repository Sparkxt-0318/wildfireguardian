# Experiment 6 PASS-4 v2 Summary: Probabilistic Traversability & Conservative Hazard Persistence Under Telemetry Outages

**Branch:** `exp6-pass4-and-certbind` (frozen protocol addendum: `results_exp6/PROTOCOL_EXP6_PASS4_V2.md`, commits `900ac04` & `2e8315f`)  
**Scope Notice:** All reported numbers are strictly **model output in retrospective replay scenarios** on read-only reconstructed inputs (`data_cache/`, `/Users/jp/wildfireguardian-forecast/`, `/Users/jp/Desktop/wildfire-route-evidence/`, `/Users/jp/Desktop/wfg-software-max/`). No parameter or threshold was tuned on Camp Fire 2018 or March 2025 Korea after execution.

---

## 1. Protocol Pass/Fail Verdicts (`PROTOCOL_EXP6_PASS4_V2.md`)

| Criterion | Verdict | Key Audited Metrics (Frozen Threshold) |
|---|---|---|
| **`V2-1` (Bug Fixes & Structural Invariants)** | **PASS** | Empty / future-only / dead / stale inputs and empty corridors return `UNKNOWN_UNOBSERVED` (`TELEMETRY_GAP`, `telemetry_observed=False`, `requires_human_review=True`, `blocked=True`, `p_passable=0.25`; `0` silent `OPEN`). Single fuel/fire flaming residence `tau_res = 3600.0 s` identical across `CIV`/`VAN`/`ENG`. `0` causality leaks; `0` vehicle-class monotonicity violations; `0` burnout monotonicity violations (`23/23` unit/invariant tests). |
| **`V2-2` (Camp Fire 2018 Replay)** | **PASS** | `PASS-4 v2 (CIV)` sensitivity **`0.9231`** (`180/195`, `>= 0.75`); `ENG` specificity **`0.8261`** (`19/23`, `>= 0.50`); class-matched specificity **`0.6522`** (`15/23`, `>= 0.55`); false-block hours reduced **`856 -> 177 h`** class-matched (**`-79.3%`**) and **`355 h`** `CIV` (**`-58.5%`**); class-matched Brier **`0.11194`** vs `MR` `0.21560` (**`-48.1%`**) and balanced Brier **`0.20791`** vs `MR` `0.54236` (**`-61.7%`**). |
| **`V2-3` (March 2025 Korea `RD1–RD12`)** | **FAIL** (3/4 checks pass) | **PASS:** `12/12` detected (`>= 10/12`), **`4/4`** local mountain roads `RD9–RD12` within `[-59, -25] min` (`>= 3/4` in `[-120, +30] min`), `CIV` buffered Brier **`0.32846`** vs `MEASURED` `0.65909` (**`-50.2%`**). **FAIL:** `CIV` expressway (`RD1–RD8`) pre-blocking false-block hours fell **`113.50 -> 71.83 h` (`-36.7%`)** (deduplicated `RD1/RD2/RD3`: `31.50 -> 18.33 h`, `-41.8%`), short of the frozen `>= 50%` threshold for `CIV` (while `VAN` achieved **`-59.6%`** and `ENG` achieved **`-60.2%`**). |
| **`V2-4` (Telemetry-Dropout Resilience)** | **FAIL** (4/5 checks pass; **PASS** on all sustained blackouts) | **PASS:** **`0.00%`** silent false-OPEN (`0 / 67,200` previously blocked segment-ticks) across **all** `30 / 60 / 120 min` sustained blackouts (Mode 1 total feed drop AND Mode 2 frozen buffer aging) on both Camp Fire and Korea; **`0`** burnout-cap violations; **`100.0%`** human-review flagging on stale blackouts (`> 30 min`); **`0`** class-monotonicity violations across all datasets and stress tests. **FAIL:** Under `25%` / `50%` random per-tick packet loss while the global feed remains live, `0.07%–0.16%` (`105 / 94,090` active blocked ticks, vs `17.44%` for Naive PASS-4 — **`-99.4%`** reduction) of standoff segments crossed `dt > 60 min` without any surviving local packet in the preceding hour and reverted to `OPEN`. |
| **`V2-5` (Regression & Determinism)** | **PASS** | **`90/90`** `pytest` pass (`67/67` existing frozen suite + `23/23` `tests/test_pass4_v2.py`); bit-for-bit identical deterministic replay verified (`Camp SHA-256: 92f42035af95b0b1...`, `0` diffs). |

---

## 2. Camp Fire 2018 Retrospective Replay (`195` Blocked / `23` Passable + `23` Burnovers)

Strict `500 m / ±60 min` holdout (`784 / 1,596` `FIRE_ARRIVAL` inputs retained, `812` held out; hourly 10-m wind from `rlf_camp_2018.json`; flat-terrain fallback as no Camp DEM is cached). False-block hours scored on `2018-11-08 07:00 PST` to `2018-11-09 23:00 PST` (`41 h × 23 = 943` site-hours).

### 2.1 Main Model Comparison & Per-Vehicle-Class Breakdown

| Model & Class | Blocked Sensitivity (`n=195`, 95% Wilson CI) | Passable Specificity (`n=23`, 95% Wilson CI) | False-Block Hours (`/943`) | Brier Score (`n=218`) | Balanced Brier | ECE (5-bin) | Burnovers at `t` / `t-30` (`/23`) |
|---|---|---|---|---|---|---|---|
| Frozen `Baseline M0` (strict cell-contact) | `0.1897` (`37/195`, `[0.141, 0.251]`) | `0.9130` (`21/23`, `[0.732, 0.976]`) | — | — | — | — | — |
| Frozen `Baseline MR` (strict `3.8–5.0 km` binary) | `0.8718` (`170/195`, `[0.818, 0.912]`) | `0.0435` (`1/23`, `[0.008, 0.210]`) | `856` | `0.21560` | `0.54236` | `0.21560` | — |
| `Naive PASS-4` — `CIV` | `0.7641` (`149/195`, `[0.700, 0.818]`) | `0.2174` (`5/23`, `[0.097, 0.419]`) | `231` | `0.29358` | `0.50925` | `0.29358` | `19/23` (`82.6%`) / `15/23` (`65.2%`) |
| `Naive PASS-4` — `VAN` | `0.5077` (`99/195`, `[0.438, 0.577]`) | `0.7391` (`17/23`, `[0.535, 0.875]`) | `164` | `0.46789` | `0.37659` | `0.46789` | — |
| `Naive PASS-4` — `ENG` | `0.1128` (`22/195`, `[0.076, 0.165]`) | `0.9565` (`22/23`, `[0.790, 0.992]`) | `29` | `0.79817` | `0.46533` | `0.79817` | — |
| `Naive PASS-4` — Class-Matched (`CIV` blk; `CIV/ENG` pass) | `0.7641` (`149/195`) | `0.7826` (`18/23`, `[0.581, 0.903]`) | `69` | `0.23394` | `0.22664` | `0.23394` | `19/23` / `15/23` |
| **`PASS-4 v2` — `CIV`** | **`0.9231`** (`180/195`, `[0.877, 0.953]`) | `0.1304` (`3/23`, `[0.045, 0.321]`) | `355` | `0.14834` | `0.38039` | `0.11802` | **`22/23` (`95.7%`) / `18/23` (`78.3%`)** |
| **`PASS-4 v2` — `VAN`** | `0.5026` (`98/195`, `[0.433, 0.572]`) | `0.6957` (`16/23`, `[0.491, 0.844]`) | `150` | `0.26331` | `0.29068` | `0.31747` | — |
| **`PASS-4 v2` — `ENG`** | `0.4103` (`80/195`, `[0.344, 0.480]`) | **`0.8261`** (`19/23`, `[0.629, 0.930]`) | `131` | `0.38243` | `0.30595` | `0.42854` | — |
| **`PASS-4 v2` — Class-Matched** | **`0.9231`** (`180/195`) | **`0.6522`** (`15/23`, `[0.449, 0.812]`) | **`177`** | **`0.11194`** | **`0.20791`** | **`0.09919`** | **`22/23` / `18/23`** |
| **`PASS-4 v2 (+HazardMemory)` — Class-Matched** | **`0.9231`** (`180/195`) | **`0.6522`** (`15/23`) | `188` | **`0.11194`** | **`0.20791`** | **`0.09919`** | **`22/23` / `18/23`** |

*Note on Camp Fire passable breakdown:* Under the frozen deterministic text rule, `4` passable rows map to `CIV_CLEAR` (`0/4` passable in both Naive and v2 because active nearby fire/debris remained within the 3-h `CIV` debris interval) and `19` map to `ENG_RESPONDER` (`15/19` passable in `PASS-4 v2`, `18/19` in `Naive PASS-4` where `ENG` erroneously extinguished flames at 30 min). Dominant mechanisms across the `180` blocked `CIV` hits in `PASS-4 v2`: `HEAT_RAD` (`85`), `DEBRIS_POST` (`73`), `SMOKE_VIS` (`22`).

### 2.2 Calibration Reliability Table (`PASS-4 v2` Class-Matched `p_passable`, Camp Fire `n=218`)

| Probability Bin (`p_passable`) | Count | Mean Predicted `p_passable` | Empirical Passable Rate | Abs Calibration Gap |
|---|---:|---:|---:|---:|
| `[0.0, 0.2)` | 155 | `0.0597` | `0.0452` | `0.0145` |
| `[0.2, 0.4)` | 30 | `0.2802` | `0.0333` | `0.2468` |
| `[0.4, 0.6)` | 4 | `0.4673` | `0.2500` | `0.2173` |
| `[0.6, 0.8)` | 13 | `0.7453` | `0.6923` | `0.0530` |
| `[0.8, 1.0]` | 16 | `0.9633` | `0.3125` | `0.6508` |

The high-probability bin `[0.8, 1.0]` contains `11` blocked reports missed due to the strict `500 m / ±60 min` holdout removing the only local fire observations (unobserved local spotting prior to nearby fire reports).

---

## 3. March 2025 Korea Retrospective Replay (`RD1–RD12`)

Evaluated across `2025-03-25 06:00 KST` to `2025-03-26 08:00 KST` (`157` 10-min steps across `386` unique corridor cells, `5,138` strictly causal `fire_discs.json` observations, real Mapzen zoom-12 DEM `terrain.js`, and real KMA ASOS hourly wind with live fallback during Cheongsong ASOS 276's real 21:00–02:00 KST outage).

### 3.1 Model & Per-Vehicle-Class Summary

| Model & Class | Detected `/12` (Exp `/8`, Loc `/4`, Tight Loc `/4`) | Expressway Pre-Blocking False-Block Hours (`RD1–RD8` / Dedup `RD1–RD3`) | Brier (Buffered 30 m, `n=176`) | Balanced Brier | ECE (5-bin) | Brier (Unbuffered, `n=180`) |
|---|---|---|---|---|---|---|
| Frozen `Baseline Raw-Disc` (permanent) | `12/12` (`8/8`, `4/4`, `4/4`) | `113.50 h` / `31.50 h` | `0.64205` | `0.34451` | `0.64205` | `0.65000` |
| Frozen `Baseline MEASURED` (permanent) | `12/12` (`8/8`, `4/4`, `4/4`) | `113.50 h` / `31.50 h` | `0.65909` | `0.35366` | `0.65909` | `0.66667` |
| `Naive PASS-4` — `CIV` | `12/12` (`8/8`, `4/4`, `4/4`) | `71.83 h` / `18.33 h` | `0.39205` | `0.24898` | `0.39205` | `0.40556` |
| `Naive PASS-4` — `VAN` | `11/12` (`7/8`, `4/4`, `4/4`) | `45.83 h` / `13.67 h` | `0.25568` | `0.17581` | `0.25568` | `0.27222` |
| `Naive PASS-4` — `ENG` | `11/12` (`7/8`, `4/4`, `4/4`) | `37.00 h` / `11.67 h` | `0.21591` | `0.30894` | `0.21591` | `0.22778` |
| **`PASS-4 v2` — `CIV`** | **`12/12`** (`8/8`, `4/4`, **`4/4`**) | `71.83 h` (`-36.7%`) / `18.33 h` (`-41.8%`) | **`0.32846`** (`-50.2%`) | **`0.21487`** | `0.36491` | **`0.34338`** |
| **`PASS-4 v2` — `VAN`** | `11/12` (`7/8`, `4/4`, `4/4`) | **`45.83 h` (`-59.6%`)** / `13.67 h` (`-56.6%`) | `0.26534` | `0.18100` | `0.28291` | `0.28164` |
| **`PASS-4 v2` — `ENG`** | `11/12` (`7/8`, `4/4`, `4/4`) | **`45.17 h` (`-60.2%`)** / `13.50 h` (`-57.1%`) | `0.25582` | `0.17593` | `0.26265` | `0.27204` |
| **`PASS-4 v2 (+HazardMemory)` — `CIV`** | **`12/12`** (`8/8`, `4/4`, **`4/4`**) | `76.50 h` (`-32.6%`) / `19.50 h` (`-38.1%`) | `0.33714` | `0.21952` | `0.37611` | `0.35187` |

### 3.2 Per-Road Korea Breakdown (`PASS-4 v2 CIV` vs `Baseline MEASURED`)

| ID | Type | Recorded KST | `PASS-4 v2 CIV` Detected | Nearest Onset Error (`model - rec`, min) | Dominant Mechanism | `v2 CIV` Pre-Block False-Block h | `MEASURED` Pre-Block False-Block h |
|---|---|---|---:|---:|---|---:|---:|
| `RD1` | Expressway (Rt 30 E) | `03-25 15:30` | Yes | `-300.0` | `HEAT_CONV` | `6.50` | `9.50` |
| `RD2` | Expressway (Rt 30) | `03-25 17:00` | Yes | `-390.0` | `HEAT_CONV` | `8.00` | `11.00` |
| `RD3` | Expressway (Rt 55) | `03-25 17:00` | Yes | `-130.0` | `HEAT_CONV` | `3.83` | `11.00` |
| `RD4` | Expressway (Rt 55) | `03-25 18:00` | Yes | `-190.0` | `HEAT_RAD` | `4.83` | `12.00` |
| `RD5` | Expressway (Rt 30) | `03-25 18:00` | Yes | `-450.0` | `HEAT_RAD` | `9.00` | `12.00` |
| `RD6` | Expressway (Rt 30) | `03-25 22:00` | Yes | `-690.0` | `HEAT_CONV` | `13.00` | `16.00` |
| `RD7` | Expressway (Rt 55) | `03-25 22:00` | Yes | `-430.0` | `HEAT_CONV` | `8.83` | `16.00` |
| `RD8` | Expressway (Rt 55) | `03-26 07:55` | Yes | `-1025.0` | `DEBRIS_POST`/`HEAT_CONV` | `17.83` | `26.00` |
| **`RD9`** | Local (911 황장–화매) | `03-25 19:09` | **Yes (tight)** | **`-59.0`** | `HEAT_CONV` | `1.00` | `1.83` |
| **`RD10`** | Local (34 황장재) | `03-25 18:25` | **Yes (tight)** | **`-25.0`** | `HEAT_RAD` | `0.50` | `1.33` |
| **`RD11`** | Local (34 구미–황장) | `03-25 18:58` | **Yes (tight)** | **`-48.0`** | `HEAT_CONV` | `0.83` | `1.67` |
| **`RD12`** | Local (도계–화매) | `03-25 19:04` | **Yes (tight)** | **`-54.0`** | `HEAT_CONV` | `1.00` | `1.67` |

**Why `V2-3` failed the `>= 50%` `CIV` expressway reduction threshold (`-36.7%` actual):** Active fire hotspots burned close to Route 30 in Uiseong/Andong during the late morning of 25 March (well before the `15:30`/`17:00` press releases, matching VDS traffic disruption onset at `13:45–14:30 KST` in `vds2_vs_model_RD.csv`), and `RD6`/`RD8` are secondary/tertiary re-blockings whose `06:00 KST -> recorded_kst` spans include the entire active afternoon fire when Route 30 and Route 55 were genuinely impacted. Dominant detected mechanisms for `PASS-4 v2 CIV`: `HEAT_CONV` (`8`), `HEAT_RAD` (`3`), `DEBRIS_POST` (`1`).

---

## 4. Telemetry-Dropout & Packet-Drop Stress Test (Upgrade #4)

Evaluated chronologically on Camp Fire (`218` sites, 10-min ticks `07:30–16:00 PST`, blackout anchors `09:00` & `10:30 PST`) and March 2025 Korea (`386` corridor cells, 10-min ticks `14:00–02:00 KST`, blackout anchors `17:30` & `19:00 KST`) across all three vehicle classes (`CIV`/`VAN`/`ENG`).

### 4.1 Sustained Blackouts (`30 / 60 / 120 min`) — Silent False-OPEN Rate on Previously Blocked Segments

| Dataset & Scenario | Duration | `Naive PASS-4` Silent False-OPEN | `PASS-4 v2 (-HazardMemory)` Silent False-OPEN | **`PASS-4 v2 (+HazardMemory)` Silent False-OPEN** | `v2 (+Memory)` Cap Violations | `v2 (+Memory)` Stale Human-Review Rate | `v2 (+Memory)` Class-Mono Violations |
|---|---|---:|---:|---:|---:|---:|---:|
| Camp — Mode 1 (Total Feed Drop) | 30 min | `100.00%` (`2,622/2,622`) | `0.00%` (`0/2,622`) | **`0.00%` (`0/2,622`)** | `0` | N/A (`<=30 m`) | `0` |
| Camp — Mode 1 (Total Feed Drop) | 60 min | `100.00%` (`5,244/5,244`) | `0.00%` (`0/5,244`) | **`0.00%` (`0/5,244`)** | `0` | **`100.0%`** | `0` |
| Camp — Mode 1 (Total Feed Drop) | 120 min | `100.00%` (`10,488/10,488`) | `0.00%` (`0/10,488`) | **`0.00%` (`0/10,488`)** | `0` | **`100.0%`** | `0` |
| Camp — Mode 2 (Frozen Buffer Aging) | 30 min | `33.52%` (`879/2,622`) | `14.23%` (`373/2,622`) | **`0.00%` (`0/2,622`)** | `0` | N/A (`<=30 m`) | `0` |
| Camp — Mode 2 (Frozen Buffer Aging) | 60 min | `45.88%` (`2,406/5,244`) | `7.11%` (`373/5,244`) | **`0.00%` (`0/5,244`)** | `0` | **`100.0%`** | `0` |
| Camp — Mode 2 (Frozen Buffer Aging) | 120 min | `66.19%` (`6,942/10,488`) | `3.56%` (`373/10,488`) | **`0.00%` (`0/10,488`)** | `0` | **`100.0%`** | `0` |
| Korea — Mode 1 (Total Feed Drop) | 30 min | `100.00%` (`2,178/2,178`) | `0.00%` (`0/2,178`) | **`0.00%` (`0/2,178`)** | `0` | N/A (`<=30 m`) | `0` |
| Korea — Mode 1 (Total Feed Drop) | 60 min | `100.00%` (`4,356/4,356`) | `0.00%` (`0/4,356`) | **`0.00%` (`0/4,356`)** | `0` | **`100.0%`** | `0` |
| Korea — Mode 1 (Total Feed Drop) | 120 min | `100.00%` (`8,712/8,712`) | `0.00%` (`0/8,712`) | **`0.00%` (`0/8,712`)** | `0` | **`100.0%`** | `0` |
| Korea — Mode 2 (Frozen Buffer Aging) | 30 min | `27.92%` (`608/2,178`) | `16.21%` (`353/2,178`) | **`0.00%` (`0/2,178`)** | `0` | N/A (`<=30 m`) | `0` |
| Korea — Mode 2 (Frozen Buffer Aging) | 60 min | `35.93%` (`1,565/4,356`) | `8.10%` (`353/4,356`) | **`0.00%` (`0/4,356`)** | `0` | **`100.0%`** | `0` |
| Korea — Mode 2 (Frozen Buffer Aging) | 120 min | `49.13%` (`4,280/8,712`) | `4.05%` (`353/8,712`) | **`0.00%` (`0/8,712`)** | `0` | **`100.0%`** | `0` |

*Key distinction:* Even though stateless `PASS-4 v2 (-HazardMemory)` prevents `OPEN` in Mode 1 via `UNKNOWN_UNOBSERVED`, it still suffers `14.2%–16.2%` silent false-OPEN in Mode 2 (frozen buffer aging within the initial 30 min) AND violates the physical burnout cap by jumping `p_passable` from `~0.02` straight to `0.25` during active flames. Adding `HazardMemory` eliminates **100%** of Mode 1 & Mode 2 silent false-OPENs and **100%** of burnout-cap violations (`0 / 67,200`).

### 4.2 Random Per-Tick Packet Drops (`25%` / `50%`, Seed `20261214`)

| Dataset & Drop Rate | `Naive PASS-4` Silent `OPEN` | `PASS-4 v2 (-Memory)` Silent `OPEN` | **`PASS-4 v2 (+Memory)` Silent `OPEN`** | `v2 (+Memory)` Unblocked (incl. `VAN`/`ENG` `DEBRIS`) | `v2 (+Memory)` Cap Violations |
|---|---:|---:|---:|---:|---:|
| Camp — `25%` packet drop | `14.96%` (`2,973/19,875`) | `1.62%` (`322/19,875`) | **`0.07%` (`14/19,875`, `-99.5%`)** | `3.39%` (`673/19,875`; `CIV` `0.14%`) | `0` |
| Camp — `50%` packet drop | `22.13%` (`4,308/19,470`) | `4.47%` (`870/19,470`) | **`0.07%` (`14/19,470`, `-99.7%`)** | `9.05%` (`1,763/19,470`; `CIV` `0.25%`) | `0` |
| Korea — `25%` packet drop | `12.19%` (`3,368/27,633`) | `4.02%` (`1,112/27,633`) | **`0.12%` (`34/27,633`, `-99.0%`)** | `1.27%` (`351/27,633`; `CIV` `0.28%`) | `0` |
| Korea — `50%` packet drop | `21.26%` (`5,763/27,112`) | `9.84%` (`2,668/27,112`) | **`0.16%` (`43/27,112`, `-99.3%`)** | `3.77%` (`1,023/27,112`; `CIV` `0.38%`) | `0` |

---

## 5. Component Ablation Table

| Variant | Camp `CIV` Sens (`195`) | Camp `CM` Spec (`23`) | Camp `CM` FB h (`/943`) | Camp `CM` Brier / BalBrier | Korea `CIV` Det (`12`) | Korea `CIV` Exp FB h | Korea `CIV` Brier | Blackout Mode 2 30 m Silent False-OPEN (Camp / Kor) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| **Full `PASS-4 v2 (+HazardMemory)`** | `0.9231` (`180`) | `0.6522` (`15`) | `188` | `0.11194` / `0.20791` | `12/12` (`4/4` tight) | `76.50 h` | `0.33714` | **`0.00%` / `0.00%`** |
| **Full `PASS-4 v2` (`-hazard_persistence`)** | `0.9231` (`180`) | `0.6522` (`15`) | `177` | `0.11194` / `0.20791` | `12/12` (`4/4` tight) | `71.83 h` | `0.32846` | `14.23%` / `16.21%` |
| `-slope_wind` | `0.9179` (`179`) | `0.6522` (`15`) | `175` | `0.11531` / `0.20901` | `12/12` (`4/4` tight) | `71.83 h` | `0.32842` | — |
| `-smoke` | `0.8872` (`173`) | `0.6522` (`15`) | `174` | `0.15379` / `0.22271` | `12/12` (`4/4` tight) | `69.83 h` | `0.32656` | — |
| `-burnout` | `0.9795` (`191`) | **`0.0000` (`0`)** | **`841`** | `0.12237` / **`0.50298`** | `12/12` (`4/4` tight) | **`113.50 h`** | **`0.64283`** | — |
| `-vehicle_classes` | `0.9231` (`180`) | **`0.1304` (`3`)** | `355` | `0.14834` / **`0.38039`** | `12/12` (`4/4` tight) | `71.83 h` | `0.32846` | — |

---

## 6. Dead Ends, Failure Modes & Engineering Lessons Preserved

1. **Draft `HazardMemory` bugs caught and fixed before final scoring (zero physical constant tuning):**
   - *Bug A (Desynchronized per-class origin clocks + `SMOKE_VIS` override):* Using per-class `p_therm < 0.85` to set `latest_impact_source_t_s` and letting `SMOKE_VIS` short-circuit `hazard_had_direct_burnover` caused `1,309` class-monotonicity violations on Korea and cleared 14 directly burned-over `CIV` segments early under packet loss. Fixed by anchoring `latest_impact_source_t_s` to the class-independent physical `CIV` reference field and making `burnout_cap` strictly class-monotone with non-erasable `hazard_had_direct_burnover`.
   - *Bug B (Frozen-buffer wall-clock aging within `<= 30 min`):* Treating a stalled Mode 2 feed (`telemetry_last_update_s <= rec.last_live_t_s`) as live during the initial 30 min permitted `55` (Camp) and `9` (Korea) silent false-OPENs as pre-blackout discs aged past `tau_res = 60 min`. Fixed by gating active-hazard clearance on fresh heartbeat advancement (`telemetry_last_update_s > rec.last_live_t_s`), achieving `0.00%` silent false-OPEN across all 12 sustained blackout scenarios.
2. **Irreducible packet-drop residual past `tau_res` (`0.07%–0.16%`):** When random per-tick packet loss removes every local fire detection for >60 min around a standoff segment while distant fire detections keep the global feed alive, any finite-burnout model without localized sensor heartbeats cannot distinguish genuine standoff burnout from local packet starvation. Per-corridor or per-sensor heartbeat health metadata (e.g., roadside sentinel telemetry) is required to close this residual gap.
3. **Korea expressway pre-blocking reduction (`-36.7%` vs `>= 50%` target for `CIV`):** Because real morning fire hotspots occurred near Route 30 and `RD6`/`RD8` represent secondary/tertiary re-blockings spanning active afternoon fire hours, `PASS-4 v2 CIV` achieved `-36.7%` (`-41.8%` deduplicated `RD1–RD3`; `VAN` `-59.6%`, `ENG` `-60.2%`) without post-hoc retuning.
4. **Camp Fire `CIV_CLEAR` (`0/4`):** All 4 `CIV_CLEAR` reports fell within the frozen 3-hour `CIV` post-front debris interval (`DEBRIS_CLEARANCE_S = 10800 s`), indicating that civilian reopening timing after active-front passage requires ground-truth debris/utility-line clearance confirmation rather than elapsed time alone.
5. **Artifact:** Full machine-readable results saved to `results_exp6/exp6_pass4_v2_results.json`.
