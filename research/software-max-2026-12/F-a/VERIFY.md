# F-a VERIFY

Verifier: fresh context, read only, 8 Dec 2026 02:22 to 02:24 CST. Scripts and output: RUN/work/verify-F-a/
(recompute.py, recompute_out.txt). The verifier did not import any F-a code for the recomputation.

## Verdict: PASS WITH NOTES

## 1. Git order: OK
- de134c0c (02:17:45) first added PROTOCOL.md, fa_core.py, run_fa.py, make_figure.py and tests/test_fa.py. It holds no
  result file.
- 2550935a (02:21:44), whose parent is de134c0c, first added RESULTS.md, RESULTS.json, the figure, issues.csv and
  summary.json. `git merge-base --is-ancestor de134c0c 2550935a` is true.
- `git log --follow` on PROTOCOL.md shows only de134c0c. `git diff de134c0c` on PROTOCOL.md, code and tests is empty,
  and the build folder has no uncommitted changes. No AMENDMENTS.md is needed.
- RESULTS.json frozen_commit = de134c0c. run.log starts at 02:17:57, after the freeze commit.

## 2. Tests: OK
`pytest -p no:cacheprovider tests` gave 10 passed, 0 failed. Known-answer synthetic cases exist on a line road:
test_known_unsafe_forecast_is_flagged_and_persistence_unsafe (a forecast one hour late must be flagged unsafe; one hour
early must lose 60 min; persistence must be unsafe), test_pass_mark_persistence_wins_as_constructed (the pass mark must
fail a losing forecast), and the leakage guard test.

## 3. Recomputed numbers: both match
Read from RUN/work/F-a/test/pairs.csv, reference.csv, issues.csv. Unsafe and lost were recomputed from the raw L_f,
L_ref and tau columns with the protocol rule, not from the build's unsafe/lost columns.
| number | verifier | RESULTS | match |
|---|---|---|---|
| U, buffer minus persistence unsafe share, fire bootstrap 95% CI | -0.8850 [-0.9638, -0.8032] | -0.885 [-0.964, -0.803] | yes |
| U, wind10 mean minutes lost vs cap (b) = 0.5 x leave_now | 189.3 vs 149.3 (fails b) | 189.3 vs 149.3 | yes |
All other table rows also match (E and U, all four rules, n = 879 and 1,931, both CIs for both forecasts).
Rawer checks:
- reference.csv L_E and L_U against RLF results/communities.csv (L_s_E40, L_s_U40): 1,334 numeric values equal, 0
  mismatches; the other 548 are empty in both. Total 1,882, as RESULTS states.
- The scored set was rebuilt from reference.csv and issues.csv (tau < L_r <= tau + 12 h): 2,810 pairs expected per
  forecast, 0 missing, 0 extra, 0 rows whose own score disagrees with the rule.

## 4. Pass mark: OK
RESULTS gives FAIL for both forecasts. That follows PROTOCOL section 6 exactly: (a) and (b) must hold under both
references. Buffer fails (b) under E and U. Wind10 fails (b) under U and passes under E. RESULTS states this. Bootstrap
by fire, 10,000 draws, seed 20261208 (the verifier's own default_rng run gives the same CIs). Sample sizes are stated
per fire and per reference.
Note: the pass mark differs from the gap card. The change and its reason are in PROTOCOL.md at the freeze commit, so it
came before any result. RESULTS.md says so, and it reports the card's literal mark (also fail). The DECISIONS.md entry
in which the orchestrator accepts it is stamped 02:25. That is after the run, and later than this check's clock
(02:23). It is a logging matter only; the git order is what counts.

## 5. Data rules: OK
The test fires are camp_2018, creek_2020, palisades_2025 and eaton_2025. The smoke fire is lahaina_2023. All are
allowed public or fit fires under A0/ACCESS_SUMMARY.md sections 4 and 6. None is NIROPS b/c/d, H-test or sealed WFIGS
2021. Each is logged for F-a in RUN/state/LEDGER.md (lines 11 to 13).

## 6. Wording: RESULTS.md clean; minor notes in PROTOCOL.md
- RESULTS.md and the caption: no hits for first, novel, unprecedented, accuracy, ground truth, validated, calibrated,
  lives saved, closed or cut off, window, or em dashes. "Model output" is stated. Nothing judges responders.
- PROTOCOL.md (frozen, cannot change) says "windows" three times (lines 82, 86, 150; "time intervals" is preferred) and
  "cuts off / is cut off" once (line 106, about departures, where "blocked" is preferred). "first" appears only as in
  "first detection". These are minor and do not affect any outcome.

## 7. Figure: OK
fig_unsafe_vs_lost.png has framed axes and no figure title. Each panel has a small "reference E/U" label at the top
left, which is a panel label, not a title. The caption states the finding and the sample size (879 pairs and 3 fires;
1,931 pairs and 4 fires).
