# Run Record: Software-max overnight run (field map, gap register, six builds)

- **Date/Time (KST):** 2026-12-08 01:49 to 03:57 (CST 00:49 to 02:57)
- **Agent & Model:** `claude` (Claude Opus 5.5, orchestrator; Opus and Sonnet sub-agents)
- **Commit(s):** branch `research/software-max-2026-12-08` on `Sparkxt-0318/wildfireguardian`, based on Main `d311d5f7`, pushed at `33dde940`; bundle `/Users/jp/Desktop/wfg-software-max/bundles/software-max-2026-12-08.bundle`. Nothing was committed in this workspace.
- **Status:** `completed`

## 1. Goal
The run had three parts. Map the field per layer (detection, forecast, routing, evacuation) and the user's own system. Build a ranked, kill-searched register of testable gaps. Then close the top gaps in software, each with a protocol committed before results and a fresh verifier.

## 2. What Was Tried & Audited Results
All results are model output on replays: Camp 2018, Creek 2020, Palisades 2025 and Eaton 2025, with 941 communities from road-lost-first. Each build froze its protocol and code in a commit before its single run. A fresh verifier recomputed two numbers per build. All six verifier verdicts were PASS WITH NOTES.
- **R-a, PASS:** arrival time intervals tightened by a maximum spread rate v from ignition and timed perimeters. At v = 10 km/h: coverage miss 1 of 42 independent ROAD_BLOCKED records, 0 contradictions, 0 certificate rejections. Lost at start fell from 548 to 14 communities, and leave-by moved a median 19 min later. v rests on an assumed 100 km/h wind under the 10% rule. At v of 4 km/h or less the bound breaks.
- **F-b, PASS but weak:** fire-level conformal directional buffer at 5 h, alpha 0.1, with 10 H-dev calibration fires (sealed H-test rows filtered by name before decoding). Both the directional and the radial buffer missed 0 hours on 4 test fires. The buffers were 8.91 km against 9.40 km, a gap inside the leave-one-fire-out spread.
- **F-a, FAIL:** forecasts scored by leave-by error. Under U, the 10% wind rule's unsafe share was 0.218 against persistence 0.987. But it lost 189.3 min against a cap of 149.3.
- **F1-Da, FAIL:** sensor simulation for D-a. The polar check passed 4 of 4 (weak), the GOES check 1 of 3, and the transfer test 19.6% against 80% needed. All requirement numbers are unchecked.
- **E-a, FAIL:** order-by = leave-by minus an assumed delay. At 60 min the delay exceeds the E/U width for only 4.5% of communities.
- **F2-Ca, FAIL:** Camp chain replay with the C-a error budget. The top layer is fire-specific: blocking rule on Camp (0.623) and Palisades (0.868), forecast on Eaton (0.555).

## 3. What Failed / Was Rejected (Preserve Dead Ends!)
- The two-cell tightening E'_i = max(E_i, E_j - d_ij/v) is not a valid bound under a maximum spread rate, because a fire can reach one cell early and then stall. It was replaced by bounds from ignition and timed perimeters.
- The card pass mark "at most 1.5 times persistence's minutes lost" is degenerate, because persistence loses 0 minutes.
- D-b is dropped: the worst ignition time is the last clear look, so carrying an ignition interval adds nothing beyond that.
- F-d is dropped: Song 2026 gives crown fuel biomass, not canopy inputs.
- The kill search closed no gap fully. Partly closed: R-c, E-a, R-e, E-b, R-b and F-e (details in KILLED_GAPS.md).

## 4. Files Created / Modified
- `/Users/jp/Desktop/wfg-software-max/`: MORNING_SUMMARY.md, FIELD_MAP.md, field/, GAPS.md, gaps.csv, KILLED_GAPS.md, GAP_MAP.png, BUILD_RESULTS.md, HARDWARE_REQUIREMENTS.md (unchecked), NEXT_NIGHTS.md, REFERENCES_CHECK.md, NUMBERS.md, NEEDS.md, and state/ (DECISIONS, BLOCKED, LEDGER, STATUS.json).
- In the branch: `research/software-max-2026-12/` with folders {F1-Da, F-a, R-a, E-a, F2-Ca, F-b, replay/camp_2018, gaps, field, morning, state}.
- In this workspace: this run log and IDEAS_AND_TRIALS.md entries only.

## 5. Open Questions & Recommended Next Step
- Measure the maximum spread rate on fit or H-dev fires, so R-a no longer rests on an assumed wind (NEXT_NIGHTS item 1).
- Fix the first-hour growth in the F1-Da simulator before quoting any detection requirement.
- Rerun E-a on R-a's tighter earliest bound.
- No number or status in PROJECT_MASTER_CONTEXT.md was changed by this run.
