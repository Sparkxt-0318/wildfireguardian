# Run Record: Regime selection, distribution capacity and delayed reporting

- **Date/Time (KST):** 2026-12-16 15:33
- **Agent & Model:** `codex` (`GPT-6`)
- **Commit(s):** `d5bd86a..8fdc39f` on `research/continuation-and-spotting-2026-12-13`
- **Status:** `exploratory`

## 1. Goal

Evaluate physical gap distributions with a switch before prediction and test whether a probabilistic alternative improves map forecasts when reports arrive late. Keep routing, release behavior, denominators and the strict 50 m goal unchanged.

## 2. What Was Tried & Audited Results

- Retrieved 457 of 468 NOAA station years. Eleven missing files had no imputed observations. At the nominal clock 251/251 sources had a weather vector with a median nearest station distance of 28.01 km. A synchronized weather check covered 229 sources, 167 distinct held-out station times. The reports are proxies for earlier conditions. Freeze the terrain, transport, surface and global assignments before predicting.
- Australian study used 146 earlier and 105 later sources with 2,421 and 1,790 positive gaps. The second panel refits without the receiving region and reuses the same later outcomes. Descent weighted W₁ was 248.90/259.71 m. Versus thermal edge 190.01/229.89 m, descent won on 50/105 and 58/105 records (descriptive Wilson 95% 38.3–57.1% and 45.7–64.4%). Checked 54 convex calibrations with maximum optimality gap 4.20 × 10⁻⁶. Independent checks reconstructed the first passage curves and integrated quantile scores.
- Exact rational primal and dual witnesses bracket the most favorable source-by-source hindsight mixture at 71.4078884095–71.4078884169 m. 70/105 individual sources permit less than 50 m with answers in hand. Omitting any one source leaves ≥55.17 m and any one season ≥50.90 m. Without East Victoria the optimum becomes 44.19 m. This sensitivity is one reason not to claim a universal impossibility result.
- Earlier-season cross-fitted physical percentiles scored 215.21/252.89 m. Their signed differences vs the same edge comparator were +25.20 m [−15.61,+55.69] and +23.00 m [−33.32,+62.73] from all ordered six-season bootstrap resamples. Independent reconstruction checked 13,558,560 CDF values and 2,730 score rows. No statistical claim on new fires.
- Reproduced the archived c651 neural results, sensitivity and verification receipts. Independent masks and numerical scoring matched 108 score rows and 56 contrasts on 682,897 Uiseong–Andong and 41,423 Uljin center-hours. The adjusted challenger scored 10.24% better than c651 on the first fire, but 0.85% worse than the prior motion control. At matching adjusted 1% hourly workload the challenger found 6,651 vs 6,625 of 8,443 and 911 vs 960 of 1,067 respectively. Uljin had prior neural training exposure and 62 exclusions from biome coverage. The other two files had zero neural support. Tiny adjusted rank changes with a second root finder were resolved under the original convention.
- Fit archived local motion on 11 California 2020 cases. Replay 8 California 2021 and 4 Korean maps with 395,870,118 cell-hours per time lag, reused at 0/1/2/3 h. At 3 h, equal-file Brier gain over sequential was 6.56% in Korea [3.27,10.14] and 2.55% in California [1.56,3.53] by paired file resampling. Against delay-aware calibration the gains were +0.047% and −0.073%. Compared with sequential, Korean misses at 1% fell by 416 and false flags by 7,371. At 5% misses rose by 2,547. With the same hourly count as sequential at 1%, the mixture found 116 fewer Korean and 155.85 fewer Californian entries in expectation under ties. The independent calculation verified 60,483,378 component values, 30,241,689 mixtures, 768 file scores and 144 summaries. Future removal checks retained past predictions.
- Separate checks share archival inputs. The matched map benchmark and fixed-workload diagnostic are follow-ups after seeing earlier results, each defined before computing its own scores. Counts are reconstructed map entries. No new route, evacuation or physical validation claim.
- Combined regressions on kinetic, sourcefield, latitude, adaptive round trip and continuation passed 260 tests plus 19 subtests. Ruff and changed-file whitespace checks passed. Matching distance replay including separate checks reproduced the deposited receipts. A second end-to-end rebuild reproduced all retained movement, delayed, ranking and neural comparison ledgers. The previous 1,244-entry certificate audit concerns unchanged earlier code.

## 3. What Failed / Was Rejected (Preserve Dead Ends!)

- Neither pre-issue regime selection nor the weather update achieved the 50 m objective. The optimistic lower bound of 26.02 m permits independent weights at every distance. A valid fixed mixture cannot use that freedom. No claim of actual launch distances.
- Report delay helped the appearance of improvement against a weaker control. Require calibration and equal workload comparisons before any claim of wider transfer. Fewer flagged cells at one threshold can mask more misses elsewhere.
- Initial serialization rejected tuples vs lists without changing gate assignments. Independent numerical checks corrected log loss clipping, pre-origin negative indices and tied average precision sensitivity. In the first combined regression five cases failed because HiGHS used a conflicting process-wide pool. Set the new LP to one solver thread. Its witnesses were unchanged byte for byte and the original checks passed.
- Graph coverage on this isolated branch was largely untracked. Direct source reads, separate implementations and generated receipts establish the scoped results. No graph-based completeness claim.

## 4. Files Created / Modified

- [Research entry point](/Users/jp/.codex/worktrees/wfg-continuation-20261213/wfg-exp-coupled-defense/research/kinetic/README.md), [mathematical proof](/Users/jp/.codex/worktrees/wfg-continuation-20261213/wfg-exp-coupled-defense/research/kinetic/descent/README.md), [exact bound receipt](/Users/jp/.codex/worktrees/wfg-continuation-20261213/wfg-exp-coupled-defense/research/kinetic/descent_check/study/capacity.json), [transfer audit](/Users/jp/.codex/worktrees/wfg-continuation-20261213/wfg-exp-coupled-defense/research/kinetic/transfer_check/verified.json).
- [All delayed forecast contrasts](/Users/jp/.codex/worktrees/wfg-continuation-20261213/wfg-exp-coupled-defense/research/kinetic/localspread/delay/contrasts.csv), [neural comparison](/Users/jp/.codex/worktrees/wfg-continuation-20261213/wfg-exp-coupled-defense/research/kinetic/comparison/README.md), [independent receipt](/Users/jp/.codex/worktrees/wfg-continuation-20261213/wfg-exp-coupled-defense/research/kinetic/comparison_check/study/receipt.json), [weather](/Users/jp/.codex/worktrees/wfg-continuation-20261213/wfg-exp-coupled-defense/research/kinetic/weather/README.md).
- [Run directory](/Users/jp/Documents/Codex/2026-09-24/fu/outputs/wfg_kinetic_20261216), [figure](/Users/jp/Documents/Codex/2026-09-24/fu/outputs/wfg_kinetic_20261216/findings.pdf). Larger inputs stay outside Git. The archive for review requires the matching study checkout and original input ledgers to rerun.
- Updated the shared context, trial log and run index in both research locations. No changes to other agents' experiments, no pushes or merges.

## 5. Open Questions & Recommended Next Step

Recover paired earlier fire contours and later detached patches from independent incidents. Measure the uncertainty in the source edge and survey interval first. If geometries cannot support 50 m, record that explicitly and retain the target. For forecast ranking, lock a new incident evaluation comparing pre-issue winds and fuels against delay-specific recalibration at the same hourly review workload.
