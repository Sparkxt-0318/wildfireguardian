# Run Record: Experiment 16 - Implicit Backward Reachability vs. Time-Expanded Networks, Conservative Community Contraction, and Shared-Traffic Leave-By Shifts

- **Date/Time (KST):** 2026-12-24 09:45
- **Agent & Model:** `antigravity` (`Gemini`)
- **Commit(s):** `5fa9acb` (pre-registered `results_exp16/PROTOCOL_EXP16.md` on `exp16-borgwardt-reachability-and-traffic-shift` branched off `exp6-pass4-and-certbind` `11e4212`), plus final implementation, benchmark JSON/CSV/figures, report, tests, and synced handoff commit on `exp16-borgwardt-reachability-and-traffic-shift` (pushed to remote branch; `main` / `Main` and all frozen paths untouched)
- **Status:** `completed`

## 1. Goal
Execute a pre-registered 3-step benchmark following Prof. Steffen Borgwardt's Dec 22 consultation across all 7 unified Exp 13 wildfires: (1) head-to-head speed, live 5-min update, and isolated memory benchmark of implicit backward reachability vs. well-engineered explicit time-expanded networks (CSR-array and bit-packed), (2) lossless degree-2 contraction (`G_deg2` / `G_deg2_pruned`) and conservative inner-community coarsening (`G_town(r)` with hard `leave_by_coarse <= leave_by_exact` guarantee), and (3) joint multi-shelter shared-traffic leave-by shifts (`L_flow_lex` + HiGHS max-total-slack LP with zero-solver-import stdlib min-cut certificates, hydrodynamic CTM `L_CTM` across `S1`/`S3`/`S4`, closed-loop CTM physical replays, Camp Fire NIST TN 2252 comparison, and named village clock-time tables). All metrics are model outputs on reconstructed fire timing in simulated scenarios; `/Users/jp/Desktop/wildfire` was not reachable on this host so verified repo datasets were used.

## 2. What Was Tried & Audited Results
- **Step 1 (Implicit Backward vs. Explicit TEN, 1 CPU core, 5 alternating repeats, `tracemalloc` OFF):**
  - Gate G1 PASS: `0` mismatches across all 7 fires x 9 `(H, dt)` cells (63 cells) and all 70 live 5-min incremental ticks.
  - At `H = 28,800 s, dt = 1 s`: implicit solves in `0.62 - 21.28 ms` (`7.58 ms` Camp Fire, `9.70 ms` Uiseong 43,826 E), beating CSR-array TEN (`3.87 - 17.66 s`) by `591x - 6,202x` and delta-driven bit-packed TEN (`11.1 - 405.3 ms`) by `14.3x - 27.0x`, while using `59x - 101x` less peak traced RAM (`12.8 vs. 801.3 MiB` Camp; `19.3 vs. 1,943.4 MiB` Uiseong) and avoiding `45.8M - 1,262.2M` explicit `(state, t)` nodes.
  - Live 5-min hazard updates: `ImplicitIncrementalUpdater` repairs exact `1 s` leave-by in `0.07 - 1.33 ms` (`0.55 ms` Camp, `0` mismatches), while live `pass4_geo_m03` physics evaluation takes `12.2 - 1,326.6 ms` per 5-min tick.
  - Coarse `dt = 60 s` TEN on uncontracted OSM loses `11.7 - 100.7 min` median (`19.0 - 357.3 min` p95) due to `ceil(d / 60)` chain inflation (falsely blocking `4` Uiseong origins at `H = 8 h` and `24` Camp origins at `H = 1 h`).
- **Step 2 (Lossless Stage 2A & Conservative Stage 2B Contraction, All 7 Fires):**
  - Stage 2A (`G_deg2` / `G_deg2_pruned`): `0 s` exact error on 100% of retained nodes & origins; reduces directed edges by `40.7% - 92.0%` (`43,826 -> 3,498` Uiseong, `-92.0%`; `32,722 -> 10,408` Camp, `-68.2%`), accelerating joint `t=0` max-flow by `2.9x - 315.4x` (`80.77 s -> 0.26 s` Uiseong; `12.13 s -> 2.07 s` Camp).
  - Stage 2B (`G_town(r)` and `G_deg2_town(r)`, `r in {0, 250, 500, 1000} m`): `0` unsafe late-departure overestimates and `0` disconnected feasible origins across all 7 fires x all radii; at `r = 500 m` after `G_deg2_pruned`, p95 warning loss stays `<= 1.06 min` across all 7 fires (`0.09 min` Camp, `0.00 min` Uiseong & Lahaina).
- **Step 3 (Shared-Traffic Leave-By Shift, Dual Min-Cut Certificates & Closed-Loop CTM Replay, 8 Arms / 7 Fires):**
  - Gate G2 PASS: 100% of flow/min-cut certificates (including `32.6M`-arc Camp Fire `dt = 10 s`) verified via zero-solver-import Python stdlib verifier (`scripts/run_exp16_verify_certificate.py`, standalone CLI verified `[VALID] flow=57357 == cut=57357`); `8/8` HiGHS Max-Total-Slack LPs optimal; all 80 CTM runs passed `max_mass_err <= 5.61e-14 < 1e-12` and `0` FIFO violations.
  - Camp Fire (`08:00 PST`, `36,402.1` active veh): automatically identifies **Skyway, New Skyway, Neal Road, and Pentz Road** as top separating cuts; minimax shift `131.0 min` (`131.3 min` at `dt=10s`) at `cap_scale = 1.0`, rising to `172.0 min` (`172.2 min` at `dt=10s`) at `cap_scale = 0.76` with `97.0%` clearable at `08:00` (`32.0 min` pre-`08:00` lead -> `07:28 PST`). Fire-threatened Paradise zones (e.g., `Restorer Place / Yeshua Way` `10:31 -> 10:08` S1 / `10:11` S3 / `08:45` cut; `Genevieve Lane` `08:53 -> 08:38` S1 / `08:41` S3 / `08:00` cut).
  - Uiseong-Andong (`14:00 KST`, `15,261.7` active veh): minimax shift `175.0 min` (`175.0 min` at `dt=10s`), bottleneck `마지1길` behind `마지경로당` (`6,553` pop, `21:54 -> 18:52 KST`). Lahaina (`15:00 HST`): `93.3%` clearable at `15:00`, requiring `35.0 min` pre-`15:00` lead (`14:25 HST`).
  - Closed-loop CTM replay: naive `S1_L_free` clears only `10.7% - 49.3%`; pairing joint capacity cut timing with `S3` dispersal (`S3_L_flow`) lifts realized physical clearance to `67.0% - 87.9%` (`+27.3` to `+56.3 pp`, cutting entrapment `-33%` to `-100%`), while quantifying the remaining `12% - 33%` point-queue-vs-spillback gap. `S4` gated emergency priority (`1800 s / 300 s`) preserves `0.0 min` civilian penalty vs `S3` across all 8 arms.
- **Verification:** `12/12` Exp 16 `pytest` pass, `16/16` `research/evacuation_evidence` unittest pass, frozen-files `git diff 11e4212` strictly empty.

## 3. What Failed / Was Rejected (Preserve Dead Ends!)
1. **Partial junction-splitting on Uiseong non-U-turn restrictions:** Allowing node-state mode on graphs with non-U-turn forbidden turns caused 21 multi-hop U-turn mismatches on Uiseong node `15060`. Resolved cleanly with exact `state_mode = "auto"` (`"node"` when `non_uturn_forb == 0` and uniform shelter self-admission; `"edge"` when `non_uturn_forb > 0`), yielding `0` mismatches across all 7 fires and 80 random graph checks.
2. **Touching residential clusters in Stage 2B (`G_town(r)`):** Initial Voronoi clustering allowed edges between adjacent clusters (`c_1 -> c_2`), breaking `in_deg(c_k) == 0` and creating 7-23 unsafe shortcuts plus bridge disconnections. Fixed by unclustering inter-cluster boundary nodes (enforcing zero inter-cluster edges) and adding a 4-pass bridge-cluster guard -> `0` unsafe overestimates and `0` disconnections across all 7 fires x all radii (locked with regression test `test_step2b_touching_residential_clusters_never_create_shortcuts`).
3. **Coarsening compact coastal grids at `r = 1000 m` (Lahaina):** At `r = 1000 m` on compact Lahaina (`3,156` nodes), conservative clusters span both sides of the fire front (`351.4 min` p95 loss); preserve `r <= 500 m` (or lossless `G_deg2_pruned`) as the operational rule.
4. **Full-horizon HiGHS Max-Slack LP for live replanning on 12-hour dense urban grids:** Optimal but slow on Palisades (`3,849 s`) and Eaton (`34,589 s` / `9.6 h`); live replanning should rely on implicit backward reachability (`< 22 ms`) + Dinic min-cut peeling on `G_deg2_pruned` (`6.9 - 546 s`).
5. **Single-vehicle `L_CTM` alone as a late-departure schedule:** Because baseline 1-h S-curve congestion clears before `t = 4-8 h`, replaying departures constrained only to `L_CTM` triggers a fresh late jam (`10.7% - 50.5%` under `S1_L_CTM` vs. `67.0% - 87.9%` under `S3_L_flow`).

## 4. Files Created / Modified
- `src/exp16_reachability_and_traffic_shift.py`
- `scripts/run_exp16_verify_certificate.py`
- `scripts/run_exp16_step1_speed.py`, `scripts/run_exp16_step2_contraction.py`, `scripts/run_exp16_step3_traffic_shift.py`, `scripts/run_exp16_plots.py`
- `tests/test_exp16_reachability_contraction_traffic.py`
- `results_exp16/PROTOCOL_EXP16.md`, `results_exp16/EXP16_REPORT.md`
- `results_exp16/summary_step1_speed.json`, `results_exp16/summary_step2_contraction.json`, `results_exp16/summary_step3_traffic_leave_by.json`, `results_exp16/village_clock_time_examples.csv`
- `results_exp16/sample_mincut_certificates/cert_gangneung_2023_H7200_dt60_minimax_cut.json`
- `results_exp16/figures/fig1_step1_reachability_speed_memory.png`, `fig2_step2_contraction_pareto.png`, `fig3_step3_clock_time_shifts.png`, `fig4_step3_ctm_closed_loop_replay.png`

## 5. Open Questions & Recommended Next Step
- Combine `S3_L_flow` closed-loop scheduling with iterative CTM-feedback leave-by calibration (closing the remaining `12% - 33%` point-queue-to-spillback gap caused by finite jam density) as a clean follow-up for GIScience 2027 / Prof. Borgwardt collaboration.
- Share `results_exp16/EXP16_REPORT.md`, the 4 300-DPI figures, and the Camp Fire / Uiseong village clock-time table with Prof. Borgwardt and local fire-department stakeholders during the next review cycle.
