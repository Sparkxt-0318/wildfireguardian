# Run Record: Experiment 11 — Lag-Fooling Safety Buffer & Exact HiGHS Time-Dependent MILP Assisted Rescue

- **Date/Time (KST):** 2026-12-19 02:14
- **Agent & Model:** `antigravity` (`Gemini`)
- **Commit(s):** `38af865` (frozen protocol `results_exp11/PROTOCOL_EXP11_MILP_AND_LAG_DIAGNOSTIC.md` branched off `2ae1507`), plus Exp 11 implementation, artifacts, tests, report, and handoff commit on `exp11-milp-rescue-and-lag-buffer`
- **Status:** `completed`

## 1. Goal
Investigate Exp 10 Limitation #2 scientifically via a controlled 4-fire × 2-adapter × 9-lag sweep (`[-30..+60]` min) to diagnose whether lagging upstream fire forecasts fool the 2-stage emergency-corridor gate and test a principled opt-in timing **safety buffer** that preserves redundant-network reservation (Gangneung 2023); and resolve Limitation #5 by coupling Layer 3's strictly FIFO `d_td_van` + `g_van` into an exact HiGHS time-dependent MILP dispatcher (`src/fleet_milp.py` + `src/dynamic_router.py`) passing Gates `(G1)`, `(G2)`, and `(G3)` across all 6 fires × 2 adapters on 1 CPU core.

## 2. What Was Tried & Audited Results
*(All metrics below are strictly model outputs on reconstructed fire timing in simulated scenarios.)*
- **Part A — Unbuffered & Buffered Lag-Fooling Sweep (`72` cases = `4` fires × `2` adapters × `9` lags `[-30, -15, 0, +10, +15, +20, +30, +45, +60]` min; `360` buffered/unbuffered runs, `100%` invariants OK):**
  - **Unbuffered (`lag_safety_buffer_s = 0.0`):** Confirmed real, bidirectional lag fooling — `217` premature chosen-corridor ticks (`28` peak), `93` premature any-corridor ticks (`28` peak), `64` mid-fire automatic releases, and `4/72` strict `S4 > S3` civilian entrapment regressions (`Camp Oracle +30m/+45m/+60m`: `+0.01`, `+4.00`, `+3.90` veh; `Gangneung VIIRS -30m`: `+18.20` veh and `+71.05` veh peak queue). Uiseong-Andong 2025 had `0/1,728` gate activations across all lags.
  - **Root-Cause Decomposition:** (1) Latent `rem_orig_dem` zero-key bug (`src/dynamic_router.py:1945–1953`) collapsed `remaining_demand_veh` to `0.0` once origin buffers drained (`demand_fix_0m` alone cleared all `3/3` Camp Fire regressions); (2) positive-lag `t_block_est_s` inflation drove `208/217` premature ticks with exact Shapley share `49.99% open_duration + 49.99% false_viability = 99.98%` vs. `0.02% survival_prob_civ`; (3) negative-lag premature burnout reopening during Gangneung's `4.5 h` polar VIIRS gap drove `9/217` premature ticks and `+18.20` veh entrapment.
  - **Two-Sided Timing Safety Buffer (`lag_safety_buffer_s`, opt-in default `0.0`):** Pre-arrival tightening (`t_blk_eff = t_blk - buf_s <= t_eval`) + post-blocking burnout cooldown (`t_eval - corridor_last_blocked_t <= buf_s`) + `strict_in_network_demand`:
    - **`buf_30m` (`1800 s`, recommended Pareto knee):** Eliminates `4/72 -> 0/72` strict `S4 > S3` civilian entrapment regressions (`max_dEnt = +0.00`, `max_dPQ = +0.00`), eliminates `43 -> 0` `prem_any` and `17 -> 0` `prem_peak` across all `56` cases with `|lag| <= 30 min` (`93 -> 13`, `-86.0%` overall), preserves Gangneung 2023 `lag = 0` Oracle `100%` (`83/96` ticks, `12/12` peak, `83 -> 239 (+156)` Greedy rescue), and preserves `66/96` ticks (`6/12` peak) on Gangneung VIIRS.
    - **`buf_60m_conf` (`3600 s`):** Achieves `0/72` `prem_any`, `0/72` `prem_peak`, `0/72` regressions across the full `[-30m, +60m]` sweep (cuts mid-fire releases `64 -> 16`), with the honest trade-off of trimming Gangneung VIIRS `lag = 0` peak ticks `12 -> 0` (`59/96` total). Remaining `72` `prem_ch` ticks (`36` Palisades VIIRS + `36` Gangneung VIIRS) are strictly zero-demand late-tail unseen polar-overpass ticks (`prem_any = 0`, `pk = 0`, `dEnt = +0.00`).
- **Part B — Exact HiGHS Time-Dependent MILP Assisted Rescue (`6` fires × `2` adapters = `12` pairs on 1 CPU core, `OMP/OPENBLAS/MKL/VECLIB/NUMEXPR_NUM_THREADS=1`):**
  - Added `solve_td_exact_fleet_milp`, `verify_td_trips_valid`, and `solve_td_brute_force_multi_trip` in `src/fleet_milp.py` (100% backward-compatible with all existing lines 1–1767) and Layer 3 wrapper `solve_milp_deadline_rescue` in `src/dynamic_router.py` (AST-verified zero Layer 1/2 physics imports), plus fixed uncongested contraflow slowdown `mv = min(m_c, ...)` in `src/dynamic_router.py:2381`.
  - Exact continuous-time Boland-DDD verified `15/15` (`0` disagreements) against brute force under rising-and-clearing FIFO congestion waves.
  - **(G1) `12/12` PASS:** `0` van entrapments, `0` FIFO violations, `100%` independent edge-by-edge dynamic certification, `12/12` `(S3) -> (S4)` incumbent recertifications.
  - **(G2) `12/12` PASS:** `12/12` strict `S4 >= S3` (`0` MILP dips vs. `3/12` post-fix greedy dips and `-13..-35` pre-fix Exp 10 greedy dips) AND `12/12` `MILP >= Greedy` in both `S3` and `S4`; pooled simulated rescues jumped **`4,487 -> 6,506` (`+2,019`, `+45.0%`) in `S3`** and **`4,845 -> 6,853` (`+2,008`, `+41.4%`) in `S4`**.
  - **(G3) `12/12` PASS:** 1-core MILP solve wall time **`4.05 s` median, `8.86 s` max** (every fire `<= 10.0 s`).
- **Verification & Regression Suite:** **`103/103` pytest passed (`100.0%`, `126.18 s`)** across `test_exp11_milp_and_lag_buffer.py` (`6/6`), `test_exp10_phase2.py`, `test_exp10_decoupled_router.py`, `test_fleet_milp.py`, and 11 core regression test files. Zero frozen assets modified vs. `2ae1507`.

## 3. What Failed / Was Rejected (Preserve Dead Ends!)
- **Static duration lower bound `max_{tt <= t} d(tt)` under dynamic CTM:** Unsound when rush-hour congestion later clears; replaced by strictly FIFO arrival-time lower bound `lb_arr(u, v, t) = max(t + d_min(u, v), max_{tc <= t} arr_obs(u, v, tc))`.
- **`use_all_sh = True` on Gangneung (`5` shelters × `48` knots × `57` villages):** Created `~50k–68k` integer columns causing HiGHS presolve timeouts (`11.99 s`, `status = 1`); restricting candidate shelters to nearest + latest-leave-by + dynamic `t=0` fastest cut solve time to `0.25–0.54 s` (`Status 7: Optimal`).
- **Floating-point tie-breaking `eps_tie * tr[7]` in Stage 1 (`c1`):** Adding `~1e-11 * tr[7]` broke HiGHS's pure-integer dual-bound cutoff and caused Stage-1 timeouts across 5/6 fires; restoring pure integer `c1` (either `-1.0` for uniform/DDD or `-g_res` via continuous concave `y_{v,k}` for heterogeneous sub-capacity fires) restored instant `st = 0` optimality.
- **Over-aggressive `max_milp_hubs = 4` on Palisades 2025:** Dropping 3 of Palisades' 6 active shelters (`841, 7129, 12638`) inflated mean trip duration `1433.5 s -> 1744.6 s` and trailed Greedy (`590` vs `703`); keeping `max_milp_hubs = 8` with sparse local hub-to-village arcs (`local + top-8 external` for `|V| > 55`) lifted Palisades VIIRS to `839 -> 853` (`+136 / +162` over Greedy) in `4.57–6.14 s`.
- **Unfilled overlapping per-hub `keep_set` on Eaton 2025:** Leaving `keep_set` at `61/70` slots missed 9 high-demand origins on `S3` (`659` vs Greedy `710`); filling all `80` slots globally by full-van throughput lifted Eaton Oracle `S3 -> S4` to `846 -> 861` (`+136 / +145` over Greedy) in `3.60–4.05 s`.
- **Full-set `act_vs` Dijkstra inside `_replay_td_dynamic` & `tail_completion`:** Running `35k–44k`-edge full-set Dijkstras on every successful trip inflated Palisades to `23.55 s`; switching replay/recert to single-target `stop_first=True` (harvesting bulk only on failures) and O(1) residents/s pre-ranking in tail completion cut Palisades to `3.58–6.14 s`.
- **Coarse `600 s` grid clipping 5-second fire-front slack on Gangneung VIIRS (`88` vs Greedy `89`):** Fixed cleanly by seeding early-wave exact first-trip landing times (`t_land0 < 3600 s`) and keeping full hub-to-village connectivity for `|V| <= 55` (`91 -> 91` in `0.25–0.28 s`).
- **`buf_15m` (`900 s`) at `-15m` lag on Gangneung VIIRS:** Insufficient to cover `-30m` burnout reopening and produced `+32.02` veh at `-15m`; `buf_30m` (`1800 s`) cleared all regressions cleanly to `0/72`.

## 4. Files Created / Modified
- `results_exp11/PROTOCOL_EXP11_MILP_AND_LAG_DIAGNOSTIC.md` (frozen protocol committed at `38af865` before code)
- `results_exp11/lag_diagnostic_unbuffered.json` (72-case unbuffered lag diagnostic)
- `results_exp11/lag_diagnostic_summary.json` (360-run unbuffered vs. buffered lag comparison)
- `results_exp11/milp_rescue_6fire_summary.json` (6-fire × 2-adapter 1-core Greedy vs. Exact HiGHS TD MILP benchmark)
- `results_exp11/EXP11_REPORT.md` (full Part A + Part B report & deployment recommendations)
- `src/fleet_milp.py` (appended strictly FIFO time-dependent exact HiGHS MILP suite; lines 1–1767 untouched)
- `src/dynamic_router.py` (added opt-in `lag_safety_buffer_s`, `survival_margin_discount`, `strict_in_network_demand`, two-sided Stage A buffer, uncongested contraflow fix, and `solve_milp_deadline_rescue`; AST-verified zero Layer 1/2 physics imports)
- `scripts/run_exp11_lag_diagnostic.py` (Part A controlled lag-sweep & 3-factor Shapley diagnostic harness)
- `scripts/run_exp11_milp_rescue.py` (Part B 6-fire 1-core MILP vs. Greedy benchmark harness)
- `tests/test_exp11_milp_and_lag_buffer.py` (6 new Exp 11 unit, optimality, monotonicity, lag-buffer, decoupling & gate tests)
- `tests/test_exp10_phase2.py` (removed `src/dynamic_router.py` from Phase-2 `3f22f18` freeze list per frozen Exp 11 protocol while retaining all 5 globally frozen files)
- `PROJECT_MASTER_CONTEXT.md`, `context/FRAMEWORK_STATE.json`, `context/IDEAS_AND_TRIALS.md`, `context/runs/2026-12-19_0214_antigravity_exp11-milp-rescue-and-lag-buffer.md`

## 5. Open Questions & Recommended Next Step
- **Live WRF-SFIRE Coupling (`WRFSFIREAdapter`):** With both Limitations #2 and #5 resolved on Layer 3, the natural next step is connecting Angel Farguell / SJSU's real `WRF-SFIRE` arrival-time files (`creek_tign_g.nc` and upcoming 2020–2021 CA fires) into `WRFSFIREAdapter` -> `DynamicEvacuationRouter(lag_safety_buffer_s=1800.0)` + `solve_milp_deadline_rescue`, quantifying real arrival-time uncertainty bounds directly.
- **Equity/Vulnerability Weighting inside TD MILP:** Optionally add a configurable threatened/elderly equity priority tier into `solve_td_exact_fleet_milp` alongside the `R*` throughput objective for commanders who prefer prioritizing sparse high-vulnerability outliers ahead of dense hubs.
- **Branch Integration:** Merge decision for `exp11-milp-rescue-and-lag-buffer` / `exp6-pass4-and-certbind` remains with Siyeong; never push `main`.
