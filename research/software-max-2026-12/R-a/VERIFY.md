# R-a VERIFY

Verifier: fresh context, read only (writes only this file, RUN/work/verify-R-a/ and RUN/state/logs/verify-R-a.md).
Checked 8 Dec 2026, 02:41 to 02:50 CST, against PROMPT.md sections 1 to 4 and 8 step 5 and RUN/work/VERIFY_BRIEF.md.
Scratch scripts and outputs: RUN/work/verify-R-a/ (recompute.py, tamper_and_instance.py, communities_check.py,
td_overlap.py, certs/, and their .out files).

**Verdict: PASS WITH NOTES.** Git order, tests, both recomputed numbers, the certificate sample and the pass-mark logic
all check out. The notes are about how far the bound's assumptions and the word "independent" reach, plus small
reporting slips. None changes the outcome.

## 1. Git order

* Freeze commit `430345ab` (02:14:43) first adds PROTOCOL.md, run.py, tighten.py and tests/test_tighten.py. It also
  holds the Lahaina smoke outputs (out/lahaina_2023/, out/pooled_smoke.json). Lahaina is the smoke fire the protocol
  names, not a test fire. No test-fire result is in the freeze commit.
* Results commit `cbe596f9` (02:41:08) first adds RESULTS.md, RESULTS.json, the test-fire out/ files, figure, report.py,
  figure.py and AMENDMENTS.md. `git merge-base --is-ancestor 430345ab cbe596f9` is true.
* `git log --follow` on PROTOCOL.md shows only `430345ab`. `git diff 430345ab HEAD` on the folder shows only added
  files; run.py, tighten.py, the tests and PROTOCOL.md are unchanged. The working tree is clean.
* RESULTS.json `freeze_commit` = `430345ab`, which matches.
* Run timing: the Camp summary.json was written at 02:29:44 after 887 s of wall time, so the test run started about
  02:14:57, after the freeze commit. Creek, Palisades and Eaton follow; pooled_test.json was written at 02:39:11.
  test.log shows one pass with no rerun.

## 2. Tests

`pytest -p no:cacheprovider tests` gives **8 passed** (RUN/.venv). Known-answer tests: a hand case with E' = 4,100 s
fails for the "ignore v" and "wrong sign" methods. Simulated stalling fires check soundness, and the card's pairwise
form must break it. A v four times too small must break soundness. A tiny road checks that the leave-by never moves
earlier. Wrong methods fail as required.

## 3. Recomputed numbers (own scripts, no build or RLF code imported)

| number | mine | theirs | match |
|---|---|---|---|
| Independent coverage miss, v = 10 km/h | **1 of 42** (N2501, Camp, source S05, already a miss under E) | 1 of 42 = 2.4 % | yes |
| Shared-source coverage miss | 9 of 215 | 9 of 215 | yes |
| E' from raw RLF inputs (ignition + timed perimeters) | max abs difference **0.05 s** over 3,643 cells; cells tightened 1550 / 1533 / 359 / 198; contradictions 0 | same counts | yes |
| Medians of E' - E (min) | 18.03 / 9.59 / 8.78 / 19.63 | 18.0 / 9.6 / 8.8 / 19.6 | yes |
| Positive lead, E40 / Ep40 (of 941) | 218 / 179 | 218 / 179 | yes |
| Lost at start, E40 / Ep40 | 548 / 14 | 548 / 14 | yes |
| Median leave-by change | +19.00 min | +19.0 min | yes |
| Leave-by moved earlier (2,899 origins) | 0 | 0 | yes |

How the coverage miss was recomputed: from RLF `inputs/events.csv`, filtering type ROAD_BLOCKED, cause_fire = yes and
a time. Each event is placed with `out/events_placed.csv`. Its node goes to a cell through my own floor on the graph
lattice (`scratch/<fire>/graph.json.gz`). The miss test is T < E' using the build's `tightened_bounds.csv` and, as a
cross-check, my own E'. The source split rule: an event shares a source when its source_id is among the source_ids of
`inputs/points.csv`. My status counts per fire equal the build's (Camp 250 scored, 306 not fire-caused, 7 unplaced,
1 untimed). Every scored event's cell and source flag equals the build's `events_coverage.csv`.

## 4. Pass mark

The pass mark is committed in PROTOCOL section 7, and RESULTS applies it exactly. Coverage passes: 1/42 = 2.4 % is at
most 5 %, with n = 42, which is at least 20. Checker passes: E40 and Ep40 have 0 rejections for every fire and every
verifier process exits 0 (summary.json `verify_E40` and `verify_Ep40`). Monotone passes with 0. report.py copies the
verdict from the frozen run's pooled_test.json and does not recompute it.

Sample sizes are stated: 4 fires, 3,643 cells, 941 reached communities, 42 and 215 events. Intervals are a bootstrap
by fire with 10,000 draws and seed 20261208.

**(c) Certificates, run by me.** I took 32 Ep40 certificates (Palisades 12, Eaton 12, Camp 8, every 37th file). They
were run with fresh copies of the vendored `verify_certificate.py` (sha256 fa359fea...) and `checker.py` (2ad850ec...)
from RLF/vendor, which match vendor/SOURCE.md. Result: 32 pass, 0 fail, and each process exited 0.

Teeth test: one Palisades fire-cut certificate with its latest departure raised by 1 s gives FAIL and exit 1, while the
untouched copy passes. The certificates' `instance.json.gz` closure seconds equal min(floor(E'), U) for Ep40 and equal E
for E40, for every cell of all four fires (0 differences). So the certificates are about the tightened bounds.

## 5. Data rules

All five fires are logged in RUN/state/LEDGER.md (lines 8 to 10). No sealed fire was touched.

**Note:** PROTOCOL section 4 and the ledger call Creek 2020 a "public fire in no project split" and say "no fit fire
is read". RUN/work/A0/ACCESS_SUMMARY.md lists Creek 2020 as a **US FIT** fire (allowed, full use). So the use is
allowed, but the label is wrong. No v or other parameter was taken from Creek.

## 6. Extra checks

**(a) Is the bound valid?** Yes, under its stated assumptions.
* If the front speed is at most v, the burned set B(t + s) lies inside B(t) widened by v s.
* A perimeter P_k observed at some true time t at or after t_lower contains B(t). B is monotone, so it also contains
  B(t_lower). Using t_lower is therefore the cautious choice.
* So a cell at distance d from P_k cannot burn before t_lower + d / v. Taking the distance from the nearest point of
  the square is right for "first point of the cell reached". Holes in P are kept by make_valid, which is still sound.
* Skipping perimeters with t_k >= U and skipping untimed perimeters (the Eaton upper-only rows) only loosens the bound.
* The code matches PROTOCOL section 2 term by term. My independent implementation agrees to 0.05 s.
* The card's pairwise form is correctly rejected. It needs a minimum spread rate, and 100 % of events miss under it.

Assumptions RESULTS states: no spotting; each perimeter holds all burned ground; planar distance.

**Assumption RESULTS does not state:** the ignition term t0 + d / v needs t0 to be no later than the true ignition and
needs the ignition point to be right. Here t0 is a report time. The term sets the bound for many cells: 601 of 1,551
in Camp, 196 of 199 in Eaton, 39 in Palisades and 24 in Creek.
* Camp's fire.json notes a power-line interruption at 06:15, 5 min before t0.
* Palisades has two agency origin points 0.7 km apart, which is about 4 min at 10 km/h.

A fully cautious version would use the earliest plausible ignition time and widen by the origin uncertainty. The
event test found no miss caused by the tightening, so this is a limit to state, not a failure.

**(b) Coverage recomputation:** done; see section 3. 1 of 42 independent, 9 of 215 shared, 0 misses added by the
tightening.

**Note on "independent":** the split follows the committed source_id rule exactly. But all 41 Camp "independent"
events come from S05 (NIST TN 2252 supplement), and 31 of those 41 cite a NIST TD source number that also appears in the
S03 timing points. "Independent" therefore means "a different source_id", not a separate observation stream. The point
matters less than it might seem: points set U, while the test compares T with the earliest bound. RESULTS should say
this in the limits.

**(d) AMENDMENTS.md:** it adds only report.py, which reads the out/ files and copies the frozen verdict, and figure.py,
which reads files and writes figure_ra.png. Neither changes a method, parameter, data or the pass mark. The outcome is
unchanged.

**(e) Source of v:** stated honestly in both PROTOCOL and RESULTS. v is the Cruz and Alexander 2019 10 % rule applied
to a 100 km/h wind the author chose, and is "not a measured maximum for these fuels". The Cruz 2019 DOI and title are
in RUN/work/A2/refs_checked.md (title and metadata only). **Note:** Buckley 1992 (the cross-check) is not in
RUN/REFERENCES_CHECK.md or refs_checked.md.

## 7. Wording and figure

* No first, novel, unprecedented, accuracy, ground truth, validated, calibrated, lives saved, closed or cut off, and
  no em dashes. Model output is called model output, and no responder is judged.
* **Note:** RESULTS.md line 74 says "contradicts the windows"; the rule asks for "time intervals". PROTOCOL.md also
  uses "windows", but it is frozen.
* Figure: framed axes, no title inside the plot, and the caption gives n (1,551 cells, 250 records, 941 communities).
  **Note:** the caption describes the panels but does not state the finding (for example, 0 added misses, or the
  positive-lead share falling from 23.2 % to 19.0 %).

## 8. Small reporting slips (no effect on outcome)

* The Camp median leave-by change is +80.9 min in RESULTS.md but 80.8 in RESULTS.json. The raw value is 80.85.
* The bootstrap drops fires with no events in a group. The protocol says "resample the 4 fires". RESULTS.json says
  this, but RESULTS.md does not. The pass mark uses the point estimate, so the verdict is unaffected.
* run.py's pooled checker verdict counts rejections in Ep40 only. E40 was 0 everywhere (summary.json), so the result is
  the same.
* The one independent miss (N2501, CA-99) is 3,900 min, about 65 h, before E. That points to a place or record
  mismatch rather than spotting. RESULTS lists it among "up to 10 could be spotting".
