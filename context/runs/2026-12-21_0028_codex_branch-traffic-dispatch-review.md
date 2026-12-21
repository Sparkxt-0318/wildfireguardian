# Run Record: Dispatch gains, traffic controls and branch integration review

- **Date/Time (KST):** 2026-12-21 00:28
- **Agent & Model:** `codex` (`GPT-6`)
- **Commit(s):** audited `f59c700` on `exp6-pass4-and-certbind`
- **Status:** completed

## 1. Goal

Compare the active checkout with GitHub and test what the new results support. No changes to frozen inputs, protocols, models or reported experiment metrics.

## 2. What Was Tried & Audited Results

- Initially clean checkout matched remote `research/exp6-pass4-and-certbind`. Frozen Main remained d311d5f7. The older research destination in the master header is divergent. No pushes. Only a Vercel Preview Comments check was visible at the active remote commit.
- Separate full-history clones, Python 3.11, git-tracked files only under a restricted network gave 238 passed, 6 failed, 1 skipped. With the local data_cache copied into a second clone, 244 passed and 1 failed. The standalone verifier accepted 36/36 archived Exp3 certificates.
- Recounted Exp13 F=4 S4 across seven fires and three input settings. Hybrid 10,224 vs greedy 7,461 simulated passengers (+37.0%, 20 improvements and 1 tie). The two satellite settings alone gave 6,185 vs 4,435 (+39.5%, 14 improvements). The same fires are repeated. Median hybrid wrapper time 6.659 s across both policies, excluding external seed generation. 18/42 exceeded 10 s. Greedy and prior schedules may be retained after checks. These results do not prove global optimality.
- Independently joined 9,216 aligned five-minute observations in Exp14 to the Exp15 S2 station summaries. Three fires, 64 detector–fire pairs, 42 distinct detector IDs. Glass and Kincade share 22. Same-clock routine median control vs A0 vs A3 detected 3, 17 and 20 of 31 observed congestion episodes, with 2, 1 and 5 false alarms among 33 other pairs. A3 detection 64.5% (descriptive Wilson 95% 46.9–78.9%) and false alarm rate 15.2% (6.7–30.9%). Pairs are clustered. These intervals do not quantify uncertainty across new fires. Among 14 detected by both A0 and A3, median absolute onset error fell from 177.5 to 80 min.
- The post hoc routine control had lower speed RMSE in 51/64 than A3. Mean station RMSE in km/h was 13.70 routine, 20.73 A0, 26.38 A3. A second review using matching weekdays only still favored routine in 50/64. The three-fire mean absolute direction-share errors were 2.42, 27.16 and 6.93 percentage points respectively. Track 1 uses a historical fire reconstruction. G4 checks coverage.
- The four-fire satellite ablation had 26 to 4 missed blocked checks, all 22 fewer on Camp, alongside 350 to 387 false flags. This is separate from the Exp8 road calibration. The sub-50 m distribution goal remains open.

## 3. What Failed / Was Rejected (Preserve Dead Ends!)

- The remaining test failure is tests/test_exp9_real_data_grounding.py:366. The old 0aecd34 assertion conflicts with the opt-in heat extension in 97c2d8e. Only src/pass4_v3.py changed within the protected scope. The current blob matches 97c2d8e. An archive without Git history is unsuitable for frozen-file tests.
- In five eight-van cases S3 served more origins than the active S4 candidate count. The solver caps the priority set at 140, see src/fleet_milp.py:2741–2744. Qualify Exp13 line 169. Summary flags alone cannot support a separate trip-level replay.
- The A3 Silverado speed error worsened on 17/18 stations. An assumed lane count is one hypothesis. No causal attribution yet.

## 4. Files Created / Modified

- [Local review and reproduction materials](/Users/jp/Documents/Codex/2026-09-24/fu/outputs/wfg_update_review_20261220/REVIEW.md), checks.py, audit.py, recount.csv and test logs in that directory. Results are stored-output audits and regression tests. No full simulation rerun.
- This record, the trial ledger, the auto-indexed project context and the private dashboard. No experiment status changes.

## 5. Open Questions & Recommended Next Step

Preserve the historical freeze and test default behavior on the opt-in extension. Restore versioned offline fixtures. Export complete trip traces. Use Silverado for development, isolate directional lane counts and ramp demand, then test one unused corridor against the routine control on detection, false alarms, timing and speed with identical assumptions.
