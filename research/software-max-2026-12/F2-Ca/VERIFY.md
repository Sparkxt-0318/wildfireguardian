# VERIFY F2-Ca

Verifier: fresh context, read only. 8 Dec 2026, about 02:44 to 03:00 CST. Brief: RUN/work/VERIFY_BRIEF.md.
Scripts and outputs: RUN/work/verify-F2-Ca/ (recompute.py, recompute_out.txt, orders_check.py, guard_try.py).

## Verdict: PASS WITH NOTES

Git order, tests, both recomputed numbers and the stated verdict all hold. The notes are about wording, one
unconfirmed source in the replay, and a leakage guard whose error branch can never fire.

## 1. Git order

- Freeze commit 8bdb539b (02:41:32) added PROTOCOL.md, f2ca/ and tests/ only. No result file is in it.
- Result commit 2834e9d2 (02:43:59) added RESULTS.md, RESULTS.json, CHAIN.md, numbers.md, 3 figures and the 9 replay
  files. 8bdb539b is an ancestor of 2834e9d2 (`git merge-base --is-ancestor`).
- `git log --follow -- PROTOCOL.md`: one commit (8bdb539b). `git diff 8bdb539b HEAD -- F2-Ca`: only result files
  added; no code, test or protocol change. No AMENDMENTS.md, and none is needed. Working tree clean for F2-Ca and replay.
- RESULTS.json `commit` = 8bdb539b. Run log (RUN/work/F2-Ca/test/run.log): one run 02:41:43 to 02:42:19, after the freeze.

## 2. Tests

`pytest -p no:cacheprovider tests`: 11 passed, 0 failed. Known-answer cases: `test_budget_known_shares` (synthetic
budget), `test_wrong_method_fails_on_bias_layer` (a variance-only budget picks the wrong layer), `test_solver_known_case`
(vendored solver on a synthetic road), and a leakage test on a synthetic pairs file.

## 3. Recomputed numbers (own script; does not import f2ca)

Inputs: RLF results/communities.csv (L_s_U40, rawer than the build's output), F1-Da RESULTS.json C2 (GOES times and
errors), F-a pairs.csv (forecast errors), and only the neighbour-rule leave-by column from the build's
margins_per_community.csv.

| number | mine | theirs | match |
|---|---|---|---|
| Camp blocking share of MS (bound U, wind10) | 0.6225, 95% community bootstrap [0.372, 0.779] | 0.623 [0.372, 0.779] | yes |
| Camp median warning margin, bound U | 268.67 min (share positive 0.967) | 268.7 min (0.967) | yes |

Also matched: all shares and tops on Palisades (blocking 0.868) and Eaton (forecast 0.555, blocking 0.403), so my
verdict is also FAIL; leave-by vs RLF 0 mismatches on all three fires; forecast error counts 1,389 / 1,302 / 1,482;
documented "All of Paradise" order at 60 min delay: 171 inside, 21 after, of 192 (recomputed from leaveby.geojson).

## 4. Pass mark

PROTOCOL 6: PASS only if Camp's top layer is also top on Palisades and Eaton. Tops: blocking, blocking, forecast.
RESULTS.md says FAIL, stated plainly; secondary settings are labelled sensitivity only. Sample sizes stated (394, 239,
228). Intervals: community bootstrap, 10,000 draws, seed 20261208; no fire bootstrap possible with one fire per
budget, which RESULTS.md says.

## 5. Data rules

Fires: Camp 2018, Palisades 2025, Eaton 2025, Creek 2020 (smoke). All allowed (ACCESS_SUMMARY: outside splits or FIT).
LEDGER.md lines 18 to 20 log them. No sealed file or zip read in f2ca/ (grep).

## 6. Extra checks

(a) Leakage guard (f2ca/core.py `detection_errors`, `forecast_errors`). Tried on real inputs: for each scored fire
the sources exclude it (Camp: detection from Palisades and Eaton; forecast from Creek, Eaton, Palisades). It works.
Note: the code filters the scored fire out first and then checks, so `LeakageError` can never be raised. The match
is on exact fire-name strings; a variant such as "Camp_2018" passes silently (tried). Tonight's names match exactly,
so no leakage happened.

(b) CHAIN.md names the stand-ins: observed timing (GOES, FIRMS, RLF E/U) labelled as such; F1-Da simulator labelled
unchecked with its FAIL; F-a forecast labelled model output with its FAIL and shown only; blocking rule, 40 km/h, no
traffic, exit nodes, departure sweep, alert delay, t0 choice and R-a column all named. The same labels sit in the
JSON files. Note: error_budget.json has no `layer`/`label` field (every other file has one).

(c) Replay files: all 9 parse. Layers present: detection.json, arrival_road_cells.geojson (1,551 features),
forecast_index.json, blocked_roads.geojson (1,731), road_reports.geojson (551), leaveby.geojson (394), orderby.json
(394), orders_comparison.json, error_budget.json. All under 5 MB.

(d) Order times: orders_comparison.json label and CHAIN.md section 6 say model output that judges no one. RESULTS.md
counts only "inside" or "after" the interval, with no judging words. Note: orders_comparison.json lists an ABC7 news
time (16:03Z) "as summarised by web search; not opened directly". Rule 4 says to leave out what was not confirmed.
It is not in E-a's matching, but figures.py line 109 draws every order naming Paradise, so it is one of the dotted lines in fig_timeline_community.png.

## 7. Wording

- "window" in RESULTS.md lines 38 ("observed-timing window") and 98 ("12 h scoring window"); also PROTOCOL.md 84 and
  132 (frozen) and the JSON key `window_E_minus_U`. Rule asks for "time interval". Reporting fix only.
- "first" appears only as an ordinal (first detection). No novel, unprecedented, accuracy, ground truth, validated,
  calibrated, lives saved, closed or cut off. No em or en dashes. Model output is called model output.

## 8. Figures

Three PNGs opened. Framed axes, no title inside any plot. Captions in RESULTS.md state the finding and sample size.
Minor: in fig_error_budget.png the legend covers part of Camp's right-hand bar, and fire labels are file ids
(camp_2018).

## Repairs allowed (reporting only)

Replace "window" with "time interval" in RESULTS.md; drop or mark the unconfirmed ABC7 time; add a label to
error_budget.json. None changes the outcome.
