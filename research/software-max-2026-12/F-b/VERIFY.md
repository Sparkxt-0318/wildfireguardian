# F-b VERIFY

Verifier: fresh context, read only. Checked 8 Dec 2026, 02:51 to 02:56 CST. Branch research/software-max-2026-12-08.
Scripts and outputs: RUN/work/verify-F-b/ (recompute_q5.py, q5_recompute.json, recompute_test.py, test_recompute.json).
Log: RUN/state/logs/verify-F-b.md.

## Verdict: PASS WITH NOTES

The git order is right, the 12 tests pass, both recomputed numbers match exactly, and the verdict follows the committed
pass mark. The notes are about reporting and scope. None changes the outcome.

## 1. Git order

- a95e75b6 (02:49:58) first added PROTOCOL.md, calib.json, all code and tests/test_fb.py. It holds no result file
  (`git ls-tree`: no RESULTS.*, no figure).
- f7016784 (02:51:51) first added RESULTS.json, RESULTS.md, fig_fb.png and figure.py. a95e75b6 is its ancestor.
- `git log --follow` on PROTOCOL.md shows one commit. `git diff a95e75b6 HEAD` on PROTOCOL.md, calib.json and all code is
  empty. No AMENDMENTS.md, and none is needed.
- RESULTS.json `code_commit` = a95e75b6a272... (the freeze commit). The per-hour test files and test_run.log in
  RUN/work/F-b are stamped 02:50, after the freeze. calib.json equals RUN/work/F-b/calib_run1.json (cmp).

## 2. Tests

`pytest -p no:cacheprovider tests`: 12 passed, 0 failed. Known-answer tests where a wrong method must fail exist:
CRC without the (n+1) correction fails a known case; split conformal without the plus one fails; pixel-level pooling
fails the hour-level event; a directional-vs-radial synthetic case with wind-elongated fires.

## 3. Recomputed numbers (own scripts; F-b code not imported)

| number | theirs | mine | match |
|---|---|---|---|
| q_5 directional, alpha 0.1, n = 10 H-dev fires | 8.9115 km (calib.json) | 8.911473 km | exact |
| q_5 radial, alpha 0.1, n = 10 H-dev fires | 9.4050 km (calib.json) | 9.404952 km | exact |
| test: median 5 h area-equivalent radius (directional) | 8.9136 km | 8.9136 km (3 fires equal to 1e-9; Creek see note 4) | yes |
| test: per-fire hour miss at 5 h, alpha 0.1 / 0.2, midpoint | 0,0,0,0 / 0.086, 0.006, 0.011, 0 | same | exact |
| test: excluded far road cell-hours (Camp, Creek, Palisades, Eaton) | 83, 13, 71, 0 | 83, 13, 71, 0 | exact |

q_5 was rebuilt from the rawest inputs on disk: the GOFER arrival grids (RUN/work/F-b/gofer_arrival/*.npz, H-dev fires
only) and the ERA5 wind cache. My script redoes the distance transform, the 8-connected 5 km separate-fire rule, the
5-degree bins, the wind shape (BMAX 0.2, UHALF 10 m/s) and the CRC rule
q = min{q : n/(n+1) mean_f L_f(q) + 1/(n+1) <= alpha}, with L_f the share of fire f's issue hours with s > q.
So the (n+1) correction is applied with the fire as the unit, as PROTOCOL.md section 3 states. Mean calibration loss
at q is 0.0085 (directional) and 0.0097 (radial), under the 0.01 feasibility limit. Without the correction the same
scores give q_5 = 3.16 km (directional) and 3.20 km (radial). The correction is what makes the zone wide.

The test recompute starts from RLF fire.json, detections.csv and cell_bounds.csv, plus calib.json q_h and the wind cache.

## 4. Pass mark

PROTOCOL.md section 8 (h = 5 h, alpha 0.1, midpoint label): P1 mean miss <= 0.15; P2 median area-equivalent radius <
radial q_5 and directional miss <= radial miss. Results: P1 0.000; P2 8.91 < 9.40 km at 0.000 = 0.000. PASS follows
the committed mark exactly. n = 4 test fires and 1,655 informative issue hours are stated. Intervals use bootstrap by
fire, 10,000 draws, seed 20261208 (run_test.py boot_mean), and RESULTS.md calls them crude.

## 5. Data rules and extra checks

**(a) Sealed data.** Only GOFERC_fireProg.{shp,shx,dbf,prj} exist in RUN/cache/F-b/gofer (the zip in gofer_dl is
the whole Zenodo file, downloaded but not extracted beyond those four). gofer_allowlist.py reads only the `fname`
bytes of each DBF record, keeps allowlisted record indices, and reads `tUTC` and SHP geometry (via SHX offsets) only
for those. The allowlist is the 10 H-dev and 9 FIT names; it holds none of Windy, SCU Lightning Complex, Dolan, Walker,
W-5 Cold Springs, Kincade, McFarland (nor Caldor or Creek). gofer_allowlist.log and allowlist_log.json show 19 fires
written and 5,088 records "never decoded". No sealed fire name appears in any RUN/work/F-b output. LEDGER.md rows
02:38, 02:44 (two) and 02:50 log the access. I did not open the GOFER files myself. No NIROPS file is read.
Note: the zip itself (with fireData.csv and the sealed rows) stays in RUN/cache/F-b/gofer_dl; it should not be reused
by other builds without the same filter.

**(b) Far-cell exclusion.** The rule is in the frozen PROTOCOL.md section 3 (committed in a95e75b6 before results):
components more than 5 km from the known area are separate fires and not counted, "On test fires the same rule
applies per road cell", and section 6 lists the exclusion count as a secondary. It is not post hoc. Small note: on
calibration it is per 8-connected component, on test fires per road cell; the protocol says so. Could it change the
verdict? I reran the test counting those cells: at alpha 0.1, 5 h, Camp misses 2 of 197 hours (0.010) for both zones,
the others 0; mean 0.0025 for both. P1 and P2 still hold, so PASS stands. At alpha 0.2 the mean becomes 0.027 for both
(Creek 0.0099). Farthest excluded cell: 14.1 km (Camp); 7 Camp cell-hours lie beyond 9.40 km.

**(c) Conformal quantile.** Confirmed and recomputed (section 3).

**(d) Honesty in RESULTS.md.** It says "Four fires cannot verify a 10% rate" and that the interval of 0 to 0 is not a
precision claim. It says the 5% buffer gain "comes mostly from a smaller calibrated scale ... not from a wind-shaped
zone", with median test beta 0.018, and that both zones missed the same hours. Both points are stated plainly.

## 6. Wording

No first, novel, unprecedented, accuracy, ground truth, validated, lives saved, closed or cut off roads, window, or em
dash in RESULTS.md, PROTOCOL.md or figure.py. "calibrated" appears twice in RESULTS.md (lines 30 and 47) in the
technical sense of a fitted conformal scale ("calibrated on all 28 GOFER fires", "smaller calibrated scale"); no claim
that the model is calibrated. Acceptable, but "fitted" or "set by calibration" would be safer under rule 5. The zones
are not called "model output" anywhere; they are always "the bound" or "the zone". No replay judgement of responders.

## 7. Figure

fig_fb.png exists; right panel has a full frame; no plot title. The polar panel carries one heading line ("wind-relative
bearing, 0 = downwind (km)") that works as an axis label, not a finding title; minor. The caption in RESULTS.md states
the finding (zone almost a circle, 5% smaller; zero misses at alpha 0.1) and the sample size (4 fires, 1,655 hours).

## Notes (none changes the outcome)

1. The scale gap itself is fragile. With n = 10 and alpha 0.1, q sits near the top calibration scores. Leave-one-H-dev-
   fire-out q_5 (calib.json lofo_hdev) is 16.51 km directional and 17.10 km radial for 9 of 10 drops: dropping one fire
   moves q by about 7.6 km, against the 0.49 km gap behind P2. RESULTS.md says the gain is scale, not shape; it could
   add that the scale difference is within this jitter, so P2 shows no real direction benefit.
2. Creek wind gap, not disclosed: the cached ERA5 series for Creek ends 2020-10-15 23:00, but issue hours run later.
   25% of Creek's informative hours get no wind, so beta = 0 (a circle of the directional scale). Creek's miss is 0
   either way, so the verdict is unchanged.
3. Eaton has 2 VIIRS detections acquired before t0 that count as known area from the first hour. Minor; no miss on Eaton.
4. The "far" exclusion count is cell-hours (summed over issue hours), as RESULTS.md says.
5. Free disk was 14 GB at download time (F-b log), close to the 12 GB floor in PROMPT section 2.4.
