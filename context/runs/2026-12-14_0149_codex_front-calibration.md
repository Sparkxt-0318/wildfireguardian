# Run Record: Matched front forecasts, spot distributions and exact candidate selection

- **Date/Time (KST):** 2026-12-14 01:49
- **Agent & Model:** `codex` (`GPT-6`)
- **Commit(s):** `1bb741a`, `9a91709`, `e9fa43f`, `ea65258` on `research/continuation-and-spotting-2026-12-13`
- **Status:** `exploratory`

## 1. Goal

Challenge the forecast with the actual default convolution, quantify distribution error under transfer and test whether extending spatial coverage improves probabilities without increasing the number of forecasts. Keep all production decisions unchanged.

## 2. What Was Tried & Audited Results

- **Uiseong forecast.** Reconstructed one-hour entries, identical eligible rows, verified archived default convolution c651 versus the probability model tracking the local fire front. Raw Brier 0.170785 → 0.110902 on 35,585 shared candidates (35.06% lower). With both log odds adjusted on prior three hours, 0.106456 → 0.094715 (11.03% lower). All 682,897 supported rows including omissions, 25.88% lower raw and 7.09% lower adjusted. The 11.03% result ranged from 10.76% to 11.31% omitting each of nine 12-hour blocks from scoring. A single hindsight monotone rescaling cannot close the raw gap. Hour-specific hindsight can. No independent incident inference. Uiseong was previously studied and its map has a reported 10.87-hour spatial validation error. Uljin overlaps training. Two other clocks lack complete patches. The separately tuned finalist weights are unavailable.
- **Expansion.** The new distance/age/wind switch assigns the same number of outputs at every time interval. Development 22,942/35,739 versus 22,261 earlier (+681). Mean paired coverage gain 1.98 percentage points (whole-fire 95% percentile range 0.85–3.11), seven wins of ten (Wilson 95% 39.7–89.2%). Brier improvement crossed zero. On the 2021 split and Korean reconstructions average Brier worsened. Wind covered 271 of 2,155 omitted supported Uiseong positives versus 273 without direction. Reject promotion.
- **Efficiency.** Ordering the exact probabilities once, caching stable geometry and discarding candidates beaten by a full allowance reduced extra-cell selection time by 61.44% and 61.51% vs the same wind model. Both replays covered 22 split/incident pairs (19 unique names). Compact remained 1.15% / 0.65% slower than the *different* 1.5 km model. No routing or evacuation time claim. Verified 88,368 selection hashes, 1,465,278 compact selected cell/probability pairs, 15,840 synthetic updates with address and undefined behavior sanitizers and 724,320 matched neural rows. Independent integer monotonicity and Newton checks, 4,494 native join hashes and two timing audits passed.
- **Distance.** For 1,790 Australian positive gaps from 105 later sources, regional history reduced spot-weighted mean source-specific Wasserstein distance from 288.92 to 240.58 m. The 48.35 m is the improvement. The descriptive whole-season interval is 33.93–73.68 m. Wins 86/105 (Wilson 95% 73.46–88.10%). Equal-source weighting favored 20 neighbors at 210.45 m. Original CRPS 233.80 m, hindsight lower bound 204.99 m under one common distribution per source. No sub-50 m field achievement. Two physical workbooks, 39 sheets, 705 predictions and 141 optimization certificates checked. Wind matching improved radial score 4.51% for laboratory material transfer. One digitized tunnel trace has no observable field landing association.

## 3. What Failed / Was Rejected (Preserve Dead Ends!)

- Equal output size did not imply equal cost. The original expansion took 2.61 times as long. Computational compression retained the probabilities but did not fix transfer.
- Do not count the omitted cells or small laboratory distances as physical successes. Matching a single earlier exposure record to all later spots is insufficient. Wind treatment helped in controlled radial data, whereas fuel family switching did not reliably transfer. Retain unknown lateral distances and the 32 discrepancies in the structural workbook.
- The first scratch launcher omitted the earlier groups.csv dependency. Corrected the copy and reran from scratch. The synthetic parser initially included two postprocessing columns and the test list referenced the wrong module. Corrected both before verification. Whitespace normalization removed a trailing blank from the pinned neural design. The clean bundle rejected the byte change. Restored the exact original bytes and retained the digest check. All committed forecasts use the original field driver. No revised timing or score gate after seeing results.

## 4. Files Created / Modified

[Report](/Users/jp/.codex/worktrees/wfg-continuation-20261213/wfg-exp-coupled-defense/research/fan/README.md) · [One-page figure](/Users/jp/.codex/worktrees/wfg-continuation-20261213/wfg-exp-coupled-defense/research/fan/comparison.pdf) · [Research bundle](/Users/jp/Documents/Codex/2026-09-24/fu/outputs/wfg_fan_20261214/WildfireGuardian_Forecast_Challenge_20261214.zip) · [Replay verification](/Users/jp/Documents/Codex/2026-09-24/fu/outputs/wfg_fan_20261214/verified-replay.txt)

- New research/fan/{field,check,neural,sensitivity,calibration_check,join_check,transport,spot_evidence,speed,speed_audit}, overview, comparison figure, reproduction script. External inputs remain separate. The three pinned physical inputs are in [physical-inputs](/Users/jp/Documents/Codex/2026-09-24/fu/outputs/wfg_fan_20261214/physical-inputs). The final extracted archive replay passed 25 test methods, all deterministic ledger comparisons and separate audits. Fresh selector speed ratio 2.581 across summed pairs. Archive contains 532 files including 96 new research files, research commit e9fa43f and byte restoration ea65258.
- Shared master, ledger and this log only in the active workspace. Research commits stay in the isolated branch. Existing adaptive routing and stop experiments remain in the previous run. Graph snapshot predates this work, so source reads and executable checks supplied evidence.

## 5. Open Questions & Recommended Next Step

Keep the local front and paired past-only adjustment as candidates for new incident groups with precise observation and issue clocks. Do not promote a location or airport-wind switch from these comparisons. To address the distance target, obtain individual pre-detection signals linked to later spots and the contemporaneous source front. Preserve unpaired cases and long gaps. No operational decisions, replacement, outreach or remote changes.
