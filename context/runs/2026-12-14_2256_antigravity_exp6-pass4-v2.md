# Run Record: Experiment 6 PASS-4 v2 (Probabilistic Traversability & Conservative Hazard Persistence)

- **Date/Time (KST):** 2026-12-14 22:56
- **Agent & Model:** `antigravity` (`Gemini 4 Neon`)
- **Commit(s):** `900ac04`, `2e8315f`, and implementation/benchmark commit on `exp6-pass4-and-certbind` (`main` untouched at `94b3701`)
- **Status:** `completed`

## 1. Goal
Upgrade `src/pass4.py` with continuous probabilistic traversability (`p_passable` / `p_blocked`), conservative missing/stale telemetry handling (`UNKNOWN_UNOBSERVED` / `TELEMETRY_GAP`), decoupled fuel-governed flaming residence (`tau_res = 3600 s`), and spatial-temporal hazard persistence under telemetry outages (`HazardMemory`), then benchmark under a pre-committed frozen protocol (`results_exp6/PROTOCOL_EXP6_PASS4_V2.md`) on Camp Fire 2018 and March 2025 Korea (`RD1–RD12`) including 30/60/120 min blackout and 25%/50% packet-drop stress tests.

## 2. What Was Tried & Audited Results
All numbers are strictly **model output in retrospective replay scenarios** with zero post-hoc tuning on test fires:
- **Frozen Protocol & Bug Fixes (`V2-1` PASS, `V2-5` PASS):** Committed `results_exp6/PROTOCOL_EXP6_PASS4_V2.md` before implementation (`900ac04`, `2e8315f`). Fixed missing/future-only/stale/empty-corridor silent `OPEN` bug (now returns `UNKNOWN_UNOBSERVED` + `TELEMETRY_GAP`, `telemetry_observed=False`, `requires_human_review=True`, `blocked=True`, `p_passable=0.25`) and decoupled single physical `tau_res = 3600.0 s` + smooth burnout curve from vehicle-class tolerances (`Q_CRIT_KW_M2`, `THERMAL_SSD_MULT`, `CONV_REACH_MULT`, `VIS_CRIT_M`, post-front debris). Fixed broken draft import `solid_flame_radiant_flux_kw_m2` -> `radiant_heat_flux_kw_m2` with exact vectorized match (`< 1e-12`). Passed **`90/90` `pytest`** (`67/67` existing + `23/23` `tests/test_pass4_v2.py`) and deterministic Camp Fire replay (`SHA-256: 92f42035af95b0b1...`, `0` diffs).
- **Camp Fire 2018 Replay (`V2-2` PASS, strict `500 m / ±60 min` holdout, `784/1,596` fire obs, `195` blocked / `23` passable + `23` burnovers):**
  - `PASS-4 v2 (CIV)` sensitivity: **`0.9231`** (`180/195`, 95% Wilson CI `[0.877, 0.953]`) vs frozen binary `MR` `0.8718` (`170/195`) and `Naive PASS-4` `0.7641` (`149/195`).
  - `PASS-4 v2 (ENG)` specificity: **`0.8261`** (`19/23`, `[0.629, 0.930]`) vs `MR` `0.0435` (`1/23`); class-matched specificity **`0.6522`** (`15/23`, `[0.449, 0.812]`; `15/19` `ENG_RESPONDER`, `0/4` `CIV_CLEAR`).
  - False-block hours (`943` site-hours): **`177 h`** class-matched (**`-79.3%`** vs `MR` `856 h`), **`355 h`** `CIV` (**`-58.5%`**).
  - Calibration (`n=218`, class-matched): Brier **`0.11194`** vs `MR` `0.21560` (**`-48.1%`**) and `Naive PASS-4` `0.23394` (**`-52.1%`**); balanced Brier **`0.20791`** vs `MR` `0.54236` (**`-61.7%`**); ECE **`0.09919`** vs `MR` `0.21560`.
  - NIST TN 2252 burnover recall: **`22/23` (`95.7%`) at `t`** and **`18/23` (`78.3%`) at `t - 30 min`** (vs `Naive PASS-4` `19/23` and `15/23`).
- **March 2025 Korea `RD1–RD12` Replay (`V2-3` FAIL — 3/4 checks pass):**
  - `PASS-4 v2 (CIV)` detected **`12/12`** road blocks including **`4/4`** local mountain roads (`RD9–RD12`) within `[-59, -25] min` (`PASS`), and reduced buffered Brier score **`0.65909 -> 0.32846`** (**`-50.2%`**, `PASS`).
  - Expressway (`RD1–RD8`) pre-blocking false-block hours fell **`113.50 -> 71.83 h` (`-36.7%`)** for `CIV` (deduplicated `RD1/RD2/RD3`: `31.50 -> 18.33 h`, `-41.8%`), failing the frozen `>= 50%` `CIV` reduction threshold (`VAN` cleared at `-59.6%`, `ENG` at `-60.2%`).
- **Telemetry-Dropout & Packet-Drop Stress Tests (`V2-4` FAIL on packet-drop strict 0% — **PASS** on all 12 sustained blackout scenarios):**
  - Sustained `30 / 60 / 120 min` blackouts (Mode 1 total feed drop + Mode 2 frozen pre-blackout buffer aging) across Camp Fire & Korea: **`0.00%`** (`0 / 67,200`) silent false-OPEN for `PASS-4 v2 (+HazardMemory)` vs `100.0%` (Mode 1) and `27.9%–66.2%` (Mode 2) for `Naive PASS-4` and `3.6%–16.2%` (Mode 2) for stateless `PASS-4 v2`. **`0`** burnout-cap violations, **`0`** class-monotonicity violations, **`100.0%`** stale human-review flagging.
  - Random `25%` / `50%` packet drops (seed `20261214`): silent `OPEN` dropped from `12.19%–22.13%` (`Naive PASS-4`) to **`0.07%–0.16%`** (`PASS-4 v2 + HazardMemory`, `-99.0%` to `-99.7%` reduction), with `0` burnout-cap and `0` class-monotonicity violations.

## 3. What Failed / Was Rejected (Preserve Dead Ends!)
- **Draft PASS-4 bugs & rejected `HazardMemory` initial-draft logic:**
  1. Draft `src/pass4.py` returned silent `OPEN` on empty/future-only observations (causing `100%` silent false-OPEN in Mode 1 blackouts), coupled flaming residence `tau_res` to vehicle class (`1800 s` for `ENG` vs `3600 s` for `CIV`), applied direct flame impingement `2*L_f` only to `ENG` (violating class monotonicity), and imported a non-existent symbol `solid_flame_radiant_flux_kw_m2`.
  2. Initial `HazardMemory` draft let per-class `p_therm < 0.85` desynchronize `hazard_origin_t_s`, let `SMOKE_VIS` override `hazard_had_direct_burnover`, and treated stalled Mode 2 feeds (`telemetry_last_update_s <= last_live_t_s`) as live during the initial 30 min — causing `1,309` Korea monotonicity violations and `55`/`9` Mode 2 false-OPENs before fixing the logic (zero physical parameters changed).
- **Korea `V2-3` `CIV` expressway reduction `< 50%` (`-36.7%` actual):** Driven by genuine late-morning fire hotspots along Route 30 and `RD6`/`RD8` secondary re-blocking intervals spanning afternoon active fire; left untuned per protocol failure policy.
- **Random packet-drop residual past `tau_res` (`0.07%–0.16%`):** Standoff segments (`not direct_burnover`) whose local packets are all randomly dropped for >60 min while distant packets keep the global feed alive cannot be distinguished from standoff burnout without per-corridor sensor heartbeats.
- **Camp `CIV_CLEAR` (`0/4`):** All 4 civilian-clear passable reports fell inside the frozen 3-hour post-front debris interval (`10800 s`).

## 4. Files Created / Modified
- `results_exp6/PROTOCOL_EXP6_PASS4_V2.md` (frozen protocol addendum committed prior to implementation)
- `src/pass4.py` (PASS-4 v2 bug fixes + continuous probabilistic traversability)
- `src/pass4_memory.py` (Upgrade #4 conservative `HazardMemory` state tracker)
- `scripts/run_exp6_pass4_v2.py` (Camp Fire + Korea benchmark, ablations, and blackout/packet-drop stress harness)
- `tests/test_pass4_v2.py` (`23` unit, invariant, blackout, and determinism tests)
- `results_exp6/exp6_pass4_v2_results.json` (full machine-readable benchmark ledger)
- `results_exp6/EXP6_PASS4_V2_SUMMARY.md` (complete summary tables, verdicts, and dead ends)

## 5. Open Questions & Recommended Next Step
- Couple continuous `p_passable` and `HazardMemory` into probabilistic corridor routing (`P3` / minimum-risk leave-by) and wire localized roadside-sensor heartbeat metadata (`CorridorSentinelPacket v1`) to eliminate the `0.07%–0.16%` standoff packet-drop residual.
- Keep `main` at `94b3701` untouched until Siyeong reviews `exp6-pass4-and-certbind` and remaining Exp 6 parts (CertBind v2, zero-clairvoyance closed-loop, empirical R-a `v`).
