# Run Record: EAEV evidence and Experiment 6 readiness review

- **Date/Time (KST):** 2026-12-13 19:50
- **Agent & Model:** `codex` (`GPT-6`)
- **Commit(s):** Local documentation only, based on `f806acb`
- **Status:** completed

## 1. Goal
Review what changed since 7 December for a solo EAEV finalist. Distinguish eligible competition work from publication research and check the denominators behind candidate findings.

## 2. What Was Tried & Audited Results
- Read the shared context and latest run reports. The active branch at inspection was `exp6-pass4-and-certbind`, with a committed [protocol](../../results_exp6/PROTOCOL_EXP6.md), five untracked implementation files and no results in that directory. Checked the separate Experiment IV audit, last-road study, and December 8 spread-rate study. No experiments rerun.
- Recounted original permanent-block 40 km/h tables from `/Users/jp/Desktop/wfg-road-lost-first/results/communities.csv`. A_E minus L_U was at least 300 seconds in 58/941 starting blocks (Creek 11, Camp 9, Palisades 38, Eaton 0). All 58 had a limiting road cell in the late run. This is a post hoc sufficient check within modeled time intervals. It is not the observed time of a road blockage.
- Checked `/Users/jp/Desktop/wfg-software-max/wildfireguardian/research/software-max-2026-12/R-a/out/{fire}/communities.csv` via two separate parsing paths. Median shift with ignition time substituted for unavailable deadlines = 1,140 s. Of 941 blocks, 534 gained a modeled route, 14 still had none, 393 had leave-by times in both runs. The paired median was 484 s. The 10 km/h spread assumption is not an observed maximum.
- Checked the same study's `events_coverage.csv` scored rows with `shares_source=0`. Of 42 records, 41 are from Camp. Exact full-label matches after "Source #" between the Camp inputs/events.csv and S03 inputs/points.csv flag 34 rows (31 TD, 2 PPD, 1 emergency-call record). Eight candidates remain including Palisades E07, before further independence checks. Cross-checked via CSV parsing and separate text extraction. The frozen score remains 1/42, 95% Wilson 0.4% to 12.3% under independent sampling. Shared source labels alone do not establish leakage. No test or safety status was promoted.
- Checked [Society rules](https://www.societyforscience.org/isef/international-rules/rules-for-all-projects/), [FAQ](https://www.societyforscience.org/isef/international-rules/faq/), [awards](https://www.societyforscience.org/isef/awards/) and [judging](https://www.societyforscience.org/isef/grand-award/criteria/). The 2027 roster and approved qualifying plan remain unconfirmed in this review.

## 3. What Failed / Was Rejected
A different document ID does not guarantee independent evidence. Treating the 19-minute shift as observed time saved or the 180/180 simulation count as validation of information available at decision time is unsupported. The audit found access to hidden simulator state and acceptance of internally consistent altered inputs. No changes to archived metrics or the frozen procedure.

## 4. Files Created / Modified
- [Review and evidence files](/Users/jp/Documents/Codex/2026-09-24/fu/outputs/eaev_2026-12-13/review.md) including blocks.csv, reports.csv, inputs.sha256 and EAEV_review.zip in the same folder.
- This run record, context/IDEAS_AND_TRIALS.md and the automatic index in PROJECT_MASTER_CONTEXT.md only.

## 5. Open Questions & Recommended Next Step
Recover the qualifying plan and any prior addenda. Keep new procedures separate. In the research branch, preserve the frozen source-ID score, review original sources, and test whether genuinely independent observations are adequate before interpreting the results. Keep AI use and student work documented. No outreach, commits or pushes.
