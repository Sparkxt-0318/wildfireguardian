# Run Record: International routing and probabilistic arrival design review

- **Date/Time (KST):** 2026-12-13 19:59
- **Agent & Model:** `codex` (`GPT-6`)
- **Commit(s):** uncommitted discussion on top of `f806acb`
- **Status:** completed

## 1. Goal
Review the implementation and propose coding priorities for a portable assisted-evacuation solver, probabilistic forecasting, and imperfect telemetry. Design discussion only.

## 2. What Was Tried & Audited Results
- Checked repository instructions, current master, latest three handoffs and idea ledger. The active Desktop repository was absent from the code graph. Used read-only source inspection for the named paths. No new tests, benchmark results or forecasts.
- Inspected src/model.py, src/solvers.py, src/fleet_milp.py, src/ctm_traffic.py, src/data_loader.py, src/lahaina_loader.py and src/fire_ensemble.py. P3 handles road time intervals. The dispatcher has different small and large instance regimes. Regional input and staging assumptions are embedded in incident-specific loaders. Ensemble members perturb the underlying event with wind, smoke slowdown and spotting.
- At inspection Experiment 6 had a committed protocol and five untracked files, with no results in results_exp6/. The draft src/pass4.py:337–353 returns OPEN on empty input or when all observations are in the future. Its source active duration at lines 365–376 depends on vehicle class. The draft scripts/run_exp6_closed_loop_clean.py:745–765 supplies observations of all modeled blockages to date and speeds for every profiled edge. These are implementation observations, not verification of a deployed system.
- Comparators reviewed: [Korean national program](https://www.aigov.go.kr/promotion/notice/212), [Orinda](https://www.cityoforinda.gov/751/Ladris-Evacuation-Model-Information), [SILVANUS](https://silvanus-project.eu/user-products/evacuation-route-planning/), [fire front assimilation](https://nhess.copernicus.org/articles/15/1721/2015/).

## 3. What Failed / Was Rejected
No experiment was attempted. Do not equate an absent feed with observed clear conditions, a stochastic stress test with a calibrated forecast, or a distinct best route in each hidden future with one executable plan.

## 4. Files Created / Modified
- This record and an appended discussion item in context/IDEAS_AND_TRIALS.md.
- Automatic run index only in PROJECT_MASTER_CONTEXT.md. No source, results, protocol or roadmap edits.

## 5. Open Questions & Recommended Next Step
For owner consideration, begin with a replay that respects when each observation was received, with independent coverage flags and a hidden-future invariance test. Compare one shared pickup decision with contingent fallback routes using identical regional inputs and mobility assumptions. Test a regional residual spread model separately using matched first-arrival probabilities. No implementation or operational recommendation is authorized by this review.
