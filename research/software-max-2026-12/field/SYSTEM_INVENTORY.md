# SYSTEM_INVENTORY: what WildfireGuardian does today (A0, 8 Dec 2026)

Read only. Abbreviations: WG = RUN/wildfireguardian (clone; local HEAD d311d5f7, 24 Nov 2026); CD = /Users/jp/Desktop/wfg-exp-coupled-defense (HEAD 2354d21); LAH = /Users/jp/Desktop/wildfireguardian-lahaina; RLF = /Users/jp/Desktop/wfg-road-lost-first; AUD = /Users/jp/Desktop/wfg-exp4-audit; ON5 = /Users/jp/Desktop/wfg-overnight-20261205.

Marks: **[rerun]** = I ran it tonight; **[recomputed]** = I recomputed it from the result file; **[read]** = read from the named file and line, not recomputed; **claimed, not rechecked** = the number comes from a summary file and I could not reach its source.

Test logs from tonight are in the A0 scratchpad (outside RUN); the counts below are copied from them. All suites ran on APFS copies (`cp -c`) with `-p no:cacheprovider` and `PYTHONDONTWRITEBYTECODE=1`, so nothing was written into the read-only folders.

**Note on "Main".** In the clone, `origin/Main` is f8765a68 (17 Oct 2026). The project context calls Main "frozen at d311d5f7" (CD/PROJECT_MASTER_CONTEXT.md line 13). `product/wfg-roadlayer/` and `research/harness-2026-11/` exist only at d311d5f7 and later, not at origin/Main. The work branch `research/software-max-2026-12-08` sits at d311d5f7. This needs a line in DECISIONS.md.

---

## 1. Test suites run tonight

| suite | where | result | note |
|---|---|---|---|
| Coupled defense, `tests/` | CD | **67 passed, 0 failed** [rerun] | First run gave 66 passed, 1 failed only because my copy lacked the root .md files; with them, `test_exp5_korean_fuel_physics.py` passed 10/10. The context file says 57/57 (line 87): 10 Exp V tests were added after e2fcc20 |
| Coupled verifier on `results/certificates/*.json` | CD | **126 of 126 [VALID], 0 invalid** [rerun] | stdlib only; AUD shows it is not data independent (section 4) |
| Theorem tests `research/kcf-theorem/test_theorem.py` | WG | **6 tests OK, 1 skipped** (16.0 s) [rerun] | includes the 12,000-case property test against brute force |
| `routing-package/tests` | WG | **91 passed, 309 subtests passed** [rerun] | needs `PYTHONPATH=.` (without it: 9 import errors) |
| `research/kcf-robust/tests` | WG | 2 passed [rerun] | |
| `research/kcf-reopen/test_reopen_routing.py` | WG | 3 passed [rerun] | |
| `research/kcf-abstain/tests` | WG | 4 passed [rerun] | |
| `product/wfg-roadlayer/tests` | WG | **94 passed, 3 skipped, 4 failed (sandbox only)** [rerun] | sandbox blocks `ProcessPoolExecutor`; rerun with workers = 1 in my copy; the 4 left still open a process pool |
| root `tests/` | WG | NOT RUN: 6 import errors, `jsonschema` missing | pip install into RUN/.venv failed (no route to PyPI from the sandbox); RUN/.venv exists but is empty |
| `forecast/tests` | WG | NOT RUN: 75 import errors, `torch` missing | not installed (size, disk at 15 GB free) |
| LAH `tools/test_td_random.py` | LAH | **2,500 networks, 0 mismatches, 0 invalid witnesses** [rerun] | matches LAH/runs/td_random_test.json |
| RLF `tests/test_vendor.py` (script) | RLF | **10 files checked, 0 differ** [rerun] | vendored checker and verifier are byte-identical to WG |

---

## 2. Routing layer (solver, certificates, checker)

### 2.1 Product: `WG/product/wfg-roadlayer/`
- **What it does.** Offline CLI. Input: a fire-arrival raster (minutes), issue time, region. Output per village and care facility: stage (5 h and 8 h thresholds), every safe departure time interval, leave-by time, last-road-out time, gap to fire arrival, route and shelter, a flag when the road is blocked before the 5 h stage; one A4 PDF per town; one certificate per village (README.md lines 6 to 19). Refuses with a code when an input is missing or stale (lines 93 to 104). Optional fragility columns (tolerated extra fire reach, tolerated timing error; lines 108 to 126), heat (`--heat`), reopening (`reopen.py`).
- **Entry points.** `python3 roadlayer.py setup | example | run --region ... --issue-time ... --raster ...` (lines 37 to 51). Regions: `yeongdeok_2025`, `uiseong_andong_2025` only.
- **Core.** Road blockings follow `research/kcf-replay/replay.py`; deadlines come from the F-3.1 field `research/harness-2026-11/F-3.1/deadline_field/core.py` (vendored byte for byte); certificates checked by `research/kcf-theorem/checker.py` (172 lines, stdlib only) and the Theorem 2 recursion (README lines 17 to 19; `wc -l` tonight).
- **Tests.** 11 test files in `tests/` (certificates, golden, refusals, reopen, fragility, heat, demand, cards, replay consistency, GeoTIFF, vendor). Tonight: first run 67 passed, 4 failed, 27 errors, all from `PermissionError` on `os.sysconf("SC_SEM_NSEMS_MAX")` (sandbox blocks process pools). Second run with `workers = 1` in my copy: **94 passed, 3 skipped, 4 failed**; all 4 failures are the same sandbox `PermissionError` (fragility and refusal tests start their own process pool). No assertion failure seen [rerun].
- **Weaknesses.** Two Korean regions only. Every blocking is permanent (README line 120), so reopenings need `reopen.py`. Road blocking comes from cell contact with a 375 m arrival raster plus a margin; see section 3.3 for how that scored.

### 2.2 Exact deadline field and theorem: `WG/research/kcf-theorem/`, `WG/research/kcf-fastpath/`
- **What.** Backward search over all departure times at once ("deadline field"); THEOREM.md gives exactness and prefix theorems with hypotheses M1 to M4.
- **Best numbers.**
  - 12,000 random graphs vs brute force (6,000 with reopenings, 6,000 under M1 to M4): THEOREM.md line 267 [read]; test passed tonight [rerun].
  - Real caches: 7,771 recorded routes VALID by the checker, 1,482 deadline witnesses VALID, L + 1 infeasible in 1,482 cases: `results/differential_real.json` lines 3 to 8 [read].
  - Mutation tests: 5 switchable bugs, each caught (`results/mutation_tests.json`) [read, not recounted].
  - Speed vs one departure at a time: 43.6 h cold vs 20 min over 9,722 cases, ratio 129x [114 to 151]: `WG/research/kcf-bench/BENCH.md` lines 10 to 11 [read]. CD/PROJECT_MASTER_CONTEXT.md line 56 says an outside Dijkstra baseline later agreed on 5,353 cases and was only 2x to 10x slower: **claimed, not rechecked** (that run, wildfireguardian-review-response, is not on disk here).
  - kcf-fastpath: same answers on all 9,722 jobs and 1,574 origin sets; field 1.8x to 2.6x faster: `WRITEUP.md` lines 9 to 15 [read].
- **Weakness.** NEGATIVE_RESULTS.md row 29: at margin 0 the one-pass field is slower (0.55x to 0.61x) on the three Yeongdeok caches (`WG/research/kcf-evidence/NEGATIVE_RESULTS.md` line 35) [read]. Row 25: kcf-queue solver misses 66 of 66,000 feasible start times (line 31) [read].

### 2.3 Final routing benchmark (Oct 2026 release)
- `WG/README.md` lines 68 to 73: 20 missions, 80 executions; candidate resolves 20/20 (15 checked routes, 5 scoped refusals) vs reference 13/20 [read]. README line 79 says this is on-time resolution, not routing accuracy. Package `WG/routing-package/` (91 tests pass tonight), `WG/integration/` (`wfg_latest` 1.0.0).

### 2.4 Time-dependent extension: LAH
- **What.** Backward search extended to start-time-dependent travel times under FIFO (`LAH/wfg/td_core.py`, checker `LAH/wfg/checker_td.py`, verifier `LAH/wfg/verify_certificate.py`), on the 70-node, 119-edge network of Lu et al. (arXiv 2603.29055v2), with 24 blocking events rebuilt from FSRI and MPD (LAH/REPORT.md lines 11 to 15).
- **Best number.** 2,500 random networks, 13,787 origins, 631,382 departure seconds compared, 0 mismatches, 237,361 witnesses, 0 invalid: `LAH/runs/td_random_test.json` lines 2 to 7 [rerun, identical].
- **Weaknesses** (LAH/REPORT.md lines 23 to 45): leave-by times move up to 100 min with the traffic model's demand parameters; lanes are invisible to the free-speed search; two origins infeasible from timeline construction; MFD after-action report not obtained. Not merged into WG; no remote; local commits only (line 52).

---

## 3. Coupled defense, traffic, fleet, abort-safe routing, replanning (CD)

### 3.1 What exists
Modules in `CD/src/` (CD/PROJECT_MASTER_CONTEXT.md lines 66 to 78): `corridors.py` (G3r_1000m corridors), `solvers.py` (P3 k-token parametric backward interval search; P3 from line 1651 per the strategy file), `fleet_milp.py` and `fleet.py` (HiGHS MILP for multi-trip vans), `abort_safety.py` (point-of-no-return), `diagnosis.py`, `traffic_contraflow.py`, `ctm_traffic.py` (cell transmission model), `fire_ensemble.py`, `lahaina_loader.py`, `climate_stress.py`, `korean_fuel_physics.py`, `aerial_tra.py`; verifier `verify_coupled_certificate.py`; oracle `src/oracle.py`. Data: `CD/data_cache/` (Paradise and Lahaina graphs and arrival rasters, 34 MB). Uiseong data falls back to `/Users/jp/wildfireguardian-forecast/.../KFS_01_pswt_ok_toa.tif` (`src/data_loader.py` line 185).

### 3.2 Numbers (all from CD/PROJECT_MASTER_CONTEXT.md; "recomputed from committed files" by its authors at e2fcc20, line 87; AUD reproduced most of them)
- 1,244 of 1,244 corpus certificates VALID (line 90): claimed, not rechecked (I reran only the 126 in `results/certificates/`).
- 37 of 37 mutants killed after adding 10 tests (line 91): claimed, not rechecked.
- 10,000 random graphs, 0 oracle disagreements (line 92): claimed, not rechecked.
- P3 scaling E^1.236 at k = 2 (line 93): claimed, not rechecked.
- Static BPR underestimates leave-by on 52.16% of 997 villages vs CTM (line 98): claimed, not rechecked.
- 0 of 800 OOS simulated worlds with entrapment at M = 50 (line 103); 120 of 120 closed loop, 178.6 ms median (line 104): simulated scenarios on reconstructed timing; claimed, not rechecked.
- Tonight [rerun]: 67 of 67 tests pass; 126 of 126 certificates VALID.

### 3.3 Experiment IV audit verdicts (AUD at e2fcc20)
From `AUD/REPORT.md` lines 5 to 13 and `AUD/AUDIT.md` lines 18 to 50 [read]:
- Numbers reproduce (57 tests, 126 certificates VALID; 679 report numbers and 48 Wilson intervals recomputed; REPORT.md line 22).
- **Not supported:** Lahaina timing anchored to sources (0 of 24 anchors page-cited, AUDIT row A2); demand from Census (row A4, all assumed); CTM "reproduces the documented gridlock" (row A7; no traffic observation anywhere); "strictly dominate" (row A10: E3_cc100 44.0 residents vs E1 175.2); "CMIP6 projection" (row B1; no climate-model output); "eliminates 100% of entrapments" wording (row X2).
- With equal staging, E2 matches E3 on safety (60/60 each) and beats it on residents (192.0 vs 183.6) (REPORT.md line 56).
- Verifier is code independent but **not data independent**: 5 of 5 planted self-consistent wrong certificates pass (REPORT.md line 12).
- Harder world generator: open-loop E3_cc100 falls from 179/180 to 117/180: **claimed, not rechecked** (strategy file line 163; source `AUD/work/check2_*`, not opened).
- E1 numbers drift run to run (MILP wall-clock caps, AUDIT row C3).
- Closed loop calls the true-world escape oracle in fallbacks (clairvoyance leak): strategy file line 160, citing AUD Check 4: claimed, not rechecked.

### 3.4 Weaknesses
All evaluation is in simulated worlds on reconstructed fire timing; entrapment counts only F = 2 vans and ignores 3,231 CTM civilian vehicles (strategy file line 170, claimed, not rechecked); MILP up to 129.3 s and non-deterministic (line 157, claimed, not rechecked); manuscript still carries several audited phrases (AUD/REPORT.md line 62).

---

## 4. Road-lost-first (RLF): leave-by vs fire arrival on real fires

- **What.** For each community on six fires, leave-by time L on the road graph with each 375 m road cell blocked from an observed time interval [E, U], vs fire arrival A at the community's entry cell. Protocol frozen at d1da83b with 6 amendments (RLF/RESULTS.md line 7). Code `RLF/wfgrl/` (osm, timing, goes, solve, checks). Vendored checker identical to WG (test_vendor OK tonight).
- **Fires kept:** Creek 2020, Camp 2018, Palisades 2025, Eaton 2025. **Dropped** at timing gates: Lahaina 2023 (G1 0.338), Uiseong-Andong 2025 (G1 0.456, G2 122.0 h) (lines 13 to 18).
- **Best numbers:**
  - Share of reached communities whose last road is blocked at least 5 min before fire arrival: pooled **513 of 941 (55%)** with latest bounds, **218 of 941 (23%)** with earliest bounds (line 34) [recomputed from `RLF/results/communities.csv`: 513 and 218].
  - Camp 2018 median lead 50.9 min (U40) (line 43) [recomputed: 50.9].
  - Full range of the pooled median lead, pairing bounds the other way: -378.5 to 435.0 min (line 46) [read]. Observation width dominates the answer.
  - Documented road events (PM3): Camp 140 HIT, 8 MISS, 222 undetermined (line 59) [read]; other fires INCONCLUSIVE.
  - PM1: every certificate checked, 0 rejected; forward and exhaustive samples 0 disagreements (lines 74 to 89) [read].
- **Weakness.** Wilson intervals treat communities as independent (line 36). The pooled event check rests mostly on Camp; 99 of 148 Camp HIT+MISS come from the same source as its timing points (line 66).

---

## 5. Forecast layer (`WG/forecast/`, `WG/research/forecast-v2/`, `WG/research/kcf-*`)

- **What.** `forecast/wildfire/` (19-channel CNN spread kernel "SMOKE", checkpoints d4_wind and c651_mc), environment builder `forecast/wildfire/environment.py`; S-D9 benchmark `research/harness-2026-11/S-D9/`; empirical safety margins `research/kcf-margin`, `kcf-gust`, `kcf-adaptive{,2,3,4}`, abstain gate `kcf-abstain`.
- **Best measured numbers** (all [read]; I recomputed the difference in the first row):
  - d4_wind Brier 0.004927 vs persistence 0.004997 on 6 US2024 fires, 273 intervals: `research/forecast-v2/RESULTS.json` line 6019 (0.004926886) and line 12706 (0.004996836); difference -6.995e-5 [recomputed]; CI includes 0 and `criteria_pass` false (line 14108). Summary in NEGATIVE_RESULTS.md line 7.
  - c651_mc (the routing default) Brier 0.009852, about 2x persistence, 0 of 6 fires favour it: RESULTS.json line 3788; NEGATIVE_RESULTS.md line 8.
  - FARSITE 0.029121 vs persistence 0.009121 (different weather and boundaries): NEGATIVE_RESULTS.md line 10.
  - Safety margin on 25 March 2025: 5 h reach 4.9 to 40.1 km vs the fitted 3.8 km margin; 11 consecutive hours missed (NEGATIVE_RESULTS.md line 17); margin over-wide on NIROPS (0.26% exceedance vs 10% target, line 18). Adaptive variants all failed their Korean targets (lines 32 to 34).
  - Camp 2018 road reports (`research/kcf-camp/RESULTS.md` line 62): frozen spread margin hits 170 of 195 blocked-road reports but also marks 22 of 23 passable reports as blocked (96%); verdict **FAIL** in that file. (The context file presents 170/195 and specificity 0.04 as the result, line 57.)
  - Korean road blockings: 6 of 14 official blocked road-hours (CD context line 128, "reported, not yet re-checked"): claimed, not rechecked.
- **Tests.** `forecast/tests`: NOT RUN (torch missing). `kcf-abstain/tests`: 4 passed.
- **Weakness.** No checkpoint beats persistence; FARSITE comparison not on equal inputs; S-D9 parts b and c (the confirmatory sets) have no result yet (NEGATIVE_RESULTS.md line 38).

---

## 6. Detection, fire arrival windows and fire-start labels

- **Fire-start labels (`wildfireguardiandata`, firewitness).** Repository not on this disk; numbers are **claimed, not rechecked**: 45 of 240 fires got an earlier onset label, median 42 min (CD context line 60); live CUSUM detector beat operational GOES FDCC on 7 of 97 sealed-test fires, 57 of 97 no alert (strategy file line 115, citing LIVE_RESULTS.md, which is not on disk).
- **Camera.** `WG/research/camera-arrival/`: best single camera 7.7% visible burn vs 10% gate; 6 of 28 fires with a camera within 60 km (NEGATIVE_RESULTS.md line 11) [read]. ON5 E2: lead vs discovery -14.1 min on 4 fires (ON5/MORNING_SUMMARY.md line 19) [read].
- **Arrival windows (ON5 E1, not committed).** `ON5/overnight/staged/E1DIR/` (windows builder, baselines K0, K1, V0). Scored on 2 TEST fires: T1 contradiction 0.048 met; T2 calibration not met; T6 sharpness 60.1 h vs 1.8 h for V0, 33.4x, not met (ON5/MORNING_SUMMARY.md lines 10 to 15) [read]. Nothing from that run is in git (line 27).
- **Hotspot replay.** `WG/research/kcf-replay/` (AHI hotspot discs, FIRMS agreement); NEGATIVE_RESULTS.md line 20: 108 of 1,093 place-hours reached by the reconstructed fire before the shown latest departure.
- **Weakness.** No detection module runs in the routing chain; detection is an input assumption.

---

## 7. Physics constants audit (Experiment V, CD)

- `CD/EXPERIMENT_V_FUEL_PHYSICS_AUDIT.md` line 11: 76 constants in `CD/src/korean_fuel_physics.py`, 51 opened, derived or proxy-confirmed, 1 partly; the rest UNSOURCED (strategy file line 147 says 23 of 76) [read; 23 not recounted].
- Radiative safe distance at 7 kW/m2 for Uiseong P. densiflora spans 22.1 m to 254.5 m (11.5x) across flame-length law, flame temperature and front width: strategy file line 148, claimed, not rechecked.
- `Q_VAN_CRIT_KW_M2 = 12.0` is UNSOURCED (audit line 23) and a test enforces the label (passed tonight).
- Earlier FDS check: 6x to 100x disagreement (NEGATIVE_RESULTS.md line 16).

---

## 8. Known weaknesses across layers (short list)

1. Forecast: no model beats persistence on the S-D9 reference fires; the routing default c651 is about 2x worse than persistence.
2. Road blocking from cell contact plus an isotropic km-scale margin: high recall, almost no specificity on Camp (22 of 23 passable reports blocked), and misses on Korean mountain roads.
3. Observation width: on real fires, earliest vs latest timing bounds swing the share of communities whose last road is blocked before fire arrival from 55% to 23% (RLF).
4. Coupled defense results are simulated worlds on reconstructed or unsourced timing; the verifier is not data independent; E3 over E2 does not hold with equal staging.
5. Detection: continental early detection failed (7 of 97); camera evidence too thin.
6. Three code bases (WG product, CD, LAH, plus RLF) are not merged; CD and LAH have no pushed equivalent on Main; ON5 output is not in git.

---

