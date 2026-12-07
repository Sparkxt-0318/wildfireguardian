# VERIFY F1-Da

Verifier: fresh context, read only (writes only here and in RUN/work/verify-F1-Da/). Checked 2026-12-08 02:27 to 02:31 CST.
Branch research/software-max-2026-12-08, HEAD 83bec7a7.

## Verdict: PASS WITH NOTES

The build's own verdict (FAIL: C1 pass, C2 fail, T fail, later numbers unchecked) follows the committed pass marks.
Git order, tests and three recomputed numbers check out. The notes below are reporting issues. The figure caption is
wrong and should be fixed in the one repair round. None of the notes changes an outcome.

## 1. Git order

- 1b32726a (02:23:39) adds PROTOCOL.md, the f1da/ code and tests. It holds no result file (no RESULTS.*, setups.csv,
  requirement_curve.csv, figure or AMENDMENTS.md).
- 83bec7a7 (02:26:42) adds RESULTS.md, RESULTS.json, setups.csv, requirement_curve.csv, the figure, numbers.md,
  HARDWARE_REQUIREMENTS.md and AMENDMENTS.md. `git merge-base --is-ancestor 1b32726a 83bec7a7` holds.
- PROTOCOL.md and tests/ have exactly one commit each (1b32726a), so they did not change after the freeze.
- RESULTS.json "commit" = 1b32726a, the freeze commit.
- The only code change after the freeze is f1da/run_all.py (+10/-1, new function `_L`). AMENDMENTS.md A1 explains it.

## Extra check (a): AMENDMENTS A1

- It is a crash fix. The old line ran `float(r["L_s_E40"])` and fails on an empty string. RLF communities.csv has
  548 empty L_s_E40 values on these fires (camp 264, palisades 56, eaton 228). Each one has lost_at_start_E40 = 1.
  L_s_U40 has no empty values.
- It changes no pass mark or test definition. PROTOCOL.md and tests/ are unchanged. C1, C2 and T use bound U only,
  where `_L` returns `float(v)` exactly as before. The fix touches only the bound E (secondary) numbers. The rule it
  applies (L = t0 for a community lost at the start) is RLF PROTOCOL.md line 42-43, as stated.
- Timing: run_all.log shows a start at 02:23:55 with no further line, then a restart at 02:24:05. `communities()` is
  called (run_all.py line 114) before the first logged result (leave-by check, line 122), so the crash came before any
  result. AMENDMENTS.md mtime is 02:24:04, before the rerun. The build log (state/logs/F1-Da.md line 15) records the
  crash. One rerun only.
- Note A1-1: the fix and AMENDMENTS.md were not committed before the rerun. They went in with the results
  (83bec7a7). So the code that made the results is 1b32726a plus the A1 diff, while RESULTS.json and the log say
  "frozen commit 1b32726a". RESULTS.md does mention the fix. Suggest the commit field say "1b32726a + A1 (in 83bec7a7)".
  Neither timestamp contradicts "before any result".

## 2. Tests

`pytest -p no:cacheprovider tests`: 12 passed, 0 failed. Known answer with a failing wrong method:
`test_polar_synthetic_known_answer_and_wrong_method_fails` (the right rule gives pass index 3. If the area rule is
ignored, the result is index 1, two passes off, and the test asserts that it fails). Other synthetic tests cover
camera line of sight (ridge blocks, flat sees), bootstrap width and grid monotonicity.

## 3. Recomputed numbers (own scripts, no f1da import)

Scripts and outputs are in RUN/work/verify-F1-Da/.

| number | mine | theirs | match |
|---|---|---|---|
| C1 eaton, from the raw FIRMS CSVs (VIIRS S-NPP and NOAA-20 US 2025), fire.json and final perimeter (c1_recompute.py) | 28 passes; observed first detection t0 + 26,100 s, S-NPP, pass index 5; simulated pass index 5; difference 0, within one | 28 passes, 26,100 s, S-NPP, index 5 and 5 | yes |
| C1 palisades (same script, extra) | 27 passes; observed 4,980 s, NOAA-20, index 5; simulated index 5 | the same | yes |
| GOES 10 min positive-margin share, bound U, alert 15 min (share_recompute.py: detection = next UTC 10-min scan after T_A + 266 s; L_s_U40 from RLF) | 0.9490 [0.8582, 1.0000], n = 941 | 0.949 [0.858, 1.0] | yes, interval too |
| Polar D180 share (eaton and palisades detections from my own pass lists) | 0.4920 [0.3569, 0.7555] | 0.492 [0.357, 0.756] | yes |
| T share of grid points within 10 points (from work/F1-Da/grid_transfer.csv) | 0.19599, mean 0.1791, max 0.5248 | 19.6 %, 17.9, 52.5 | yes |

The C1 input T_A (2,580 s for eaton) was taken from RESULTS.json. Independent support: the earliest eaton report point
in points.csv is 02:54Z, 43 min (2,580 s) after t0 02:11Z.

C1 is weak, as RESULTS.md says. On eaton and palisades the first pass after t0 is the observed pass. So any T_A
before that pass (7.25 h on eaton) would also pass.

## 4. Pass or fail versus the pass marks

- C1: 4 of 4, mark "at least 80 % of fires" (all 4). Pass, stated correctly.
- C2: 1 of 3 (camp -25 min, palisades +62, eaton +56). Mark: 2 of 3. Fail, stated correctly. The minutes match the log
  values (diff10_s -1495, 3725, 3365).
- T: 19.6 % of points against a mark of 80 %. Fail, stated correctly.
- Build: the protocol needs C1 and T both to pass. T failed, so FAIL. Because C2 failed, later numbers must be labelled
  "unchecked". Stated correctly, with no softening.
- Sample sizes are stated (4 fires, 941 communities, 1,694 grid points). The bootstrap is by fire, 10,000 draws, seed
  20261208. My rerun reproduces the intervals exactly.

## Extra check (b): the "unchecked" label

- RESULTS.md: the verdict line says every number after the checks is unchecked. The sections "Per sensor (unchecked)"
  and "Requirement curves (unchecked)" hold all sensor and requirement numbers (including the bound E 0.42 and false
  alerts). The figure caption says "unchecked". OK.
- HARDWARE_REQUIREMENTS.md (build folder copy and RUN/ copy are identical): a top banner reads "Status: UNCHECKED ...
  Treat every number below as a model sketch". The two tables and the assumptions list carry no per-table label.
  Note B-1: this is acceptable under the banner. Better: add "(unchecked)" to both table headings, because tables get
  copied without their banner.
- Note B-2: the "Plain version" says the simulator "places polar passes right". Given how weak C1 is (see 3), this
  reads stronger than the evidence. Suggest: "the polar check passed, but it is a weak check".
- The transfer example in "How to read the checks" (0.38 against 0.24) is a check diagnostic, not a sensor claim. OK.

## 5. Data rules

The fires are camp_2018, creek_2020, palisades_2025 and eaton_2025, plus lahaina_2023 as a smoke subset only. All are
in PROMPT section 2.2 and in A0/ACCESS_SUMMARY.md as outside the splits or FIT. LEDGER.md lines 7 and 14 log them. I
found no sealed fire.

## 6. Wording

I searched RESULTS.md, PROTOCOL.md, HARDWARE_REQUIREMENTS.md, AMENDMENTS.md and numbers.md for: first, novel,
unprecedented, accuracy, ground truth, validated, calibrated, lives saved, closed, cut off, window and em or en dashes.
"first" appears only as a time order ("first detection", "first hour"), never as a novelty claim. No other term
appears. "Model output" is stated. Nothing judges responders. OK.

## 7. Figure

fig_margin_heatmap.png: framed axes, no title inside the plot. There is a small corner note ("polar, real passes, D
180 min: 49%"), and the red GOES label overlaps cell values (cosmetic). The caption states the sample size (941
communities, 4 fires).
- **Note F-1 (reporting error, fix in the repair round):** the caption says "Shares of 0.95 or more fill the whole
  region with revisit of 120 min or less and delivery delay of 30 min or less". That is false. In
  work/F1-Da/grid_sharepos_all.csv (A = 0.001), 33 of the 70 cells in that region are under 0.95. The lowest is 0.927
  (R 120, D 30). Many cells printed as "95" are really 0.948. A correct version, from the CSV: "0.93 or more in
  that region, and 0.94 or more for revisit of 60 min or less with delivery delay of 30 min or less".
