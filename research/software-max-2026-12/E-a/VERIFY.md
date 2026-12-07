# VERIFY: E-a (order-by time from leave-by minus an assumed departure delay)

Verifier: fresh context, read only. 8 Dec 2026, 02:32 to 02:35 CST. Scratch: RUN/work/verify-E-a/ (recompute.py,
recompute_out.txt). Log: RUN/state/logs/verify-E-a.md.

## Verdict: PASS WITH NOTES

The build's own verdict (FAIL against the committed pass mark) is correct and stated plainly.

## 1. Git order

- f567f026 (02:30:40) adds PROTOCOL.md, ea_core.py, run_ea.py, make_figure.py, tests/test_ea.py only. No result file.
- b619f26f (02:32:22) adds RESULTS.md, RESULTS.json, CSVs and the figure. Its parent is f567f026
  (`git merge-base --is-ancestor` true).
- `git diff f567f026 HEAD` on the build folder touches only result files: PROTOCOL.md and code unchanged since
  freeze. No AMENDMENTS.md needed. Working tree clean for the folder.
- RESULTS.json frozen_commit = f567f026. Matches.

## 2. Tests

`pytest -p no:cacheprovider tests`: 13 passed, 0 failed. Known-answer synthetic cases exist and wrong methods must
fail: test_wrong_sign_fails (L + d), test_missing_delay_fails (L), test_minutes_not_seconds, plus a 3-node synthetic
road through the vendored backward search (test_synthetic_road_leave_by). Code is unchanged since freeze, so the
tests ran on the frozen code.

## 3. Recomputed numbers (own script, reads RLF results/communities.csv and A4 order_times.csv; no build code)

| number | mine | theirs | match |
|---|---|---|---|
| Pass-mark share at d = 60 min (d > L_U - L_E, L_E = t0 if lost at start in E) | 39 / 861 = 0.045296 | 39 / 861 = 0.045296 | yes |
| Camp, All of Paradise (16:02Z): communities with documented time after the whole order-by interval, d = 0 / 60 / 180 | 4 / 21 / 48 of 192 (0 before) | 4 / 21 / 48 of 192 | yes |

Also matched: every d of passmark_curve.csv (pooled and per fire); fire bootstrap 95% at d = 60, 0.0 to 0.1548
(my own RNG, the interval is near-degenerate with 3 fires); Paradise median flip delay -102.0 / 225.4 min;
place-matched secondary 0 of 400; post hoc counts (lost at start in E 264 / 56 / 228; none in U; 20 of 313;
median W 329 / 180 / 527 min).

## 4. Pass mark

PROTOCOL section 7: PASS if pooled share at d = 60 min >= 25%. Result 4.5%, reported as FAIL with the same rule and
no softening. Sample sizes stated (861 communities, 3 fires, n per order). Bootstrap by fire, 10,000 draws, seed
20261208, stated and noted as coarse and not used for the decision, as the protocol says.

## 5. Data rules

Fires camp_2018, palisades_2025, eaton_2025 (test) and creek_2020 (smoke) are public fires outside the splits
(A0 ACCESS_SUMMARY line 56). LEDGER.md lines 15 to 17 log E-a's reads. No Kincade data in code (literature only).
Lahaina not computed.

## Extra check (a): order times and matching rule

- All 21 rows of RUN/work/A4/order_times.csv are accounted for (RESULTS.json n_orders_in_table = 21): 6 zone
  records in zones.csv, 15 in unmatched_orders.csv. Every zone_or_place, UTC time and source string in zones.csv and
  unmatched_orders.csv equals A4's row exactly (scripted check, 0 mismatches). No order time added.
- ea_core.MATCH_RULES matches the PROTOCOL section 4 table row for row. Paradise to "Paradise town" (192);
  Altadena split at Lake Ave 78 east + 130 west = all 208 Altadena CDP communities; fire-level bounds match all
  reached communities (239, 228); Palisades Jiang row as sensitivity only; Pulga applied as a place rule, 0 reached
  communities, reported as unmatched as section 4 requires. Protocol section 8 expected 5 unmatched rows; results
  give 6 (Pulga added under that same rule). Consistent.
- Not independently checked: the east/west side test against the Lake Avenue graph nodes (counts only).

## Extra check (b): wording on documented order times

- RESULTS.md opens with "All numbers here are model output on replayed fires" and that nothing judges responders or
  says what would have saved anyone. Caption ends "Model output on replayed fires." Leave-by is called model output
  in Limits.
- The comparison table and flip delays use neutral terms ("after", "inside", "before", "undetermined"). No word
  such as late, failed, should have, or would have saved. Grep for first, novel, unprecedented, accuracy, ground
  truth, validated, calibrated, lives, closed, cut off, window, em and en dashes: only "first order(s)" as the
  documented order names, and "PARTLY CLOSED" for the gap card status (not a road). None is a rule breach.

## Extra check (c): post hoc observation

Section "Why the width is so large (post hoc, no pass decision)" says "This was not in the protocol. It does not
change the verdict." posthoc.json carries the label "post hoc, not in PROTOCOL, no pass decision". The verdict
section uses only the pre-registered pooled share.

## 7. Figure

fig_orderby.png opened: two panels, framed axes, no title inside the plot, pass-mark lines drawn. Caption states the
finding (4.5% below 25%) and n = 861, 3 fires.

## Notes (reporting only; none changes the outcome)

1. posthoc.json was written by code that is not saved in the build or work folder. Its numbers reproduce exactly
   from RLF files (script above), so rule 3 is met in substance; the generating snippet should be saved.
2. Figure legend labels are truncated ("Canyon B", "(east of Lake  (n=78)" with a lost parenthesis). Cosmetic.
3. "RESULTS.json lines 29 to 32" cites k, n, share and the start of the interval array; the interval ends at line 35.
4. The descriptive order table relies on the opening model-output statement; a short "model output" tag in that
   section heading would make the label local.
