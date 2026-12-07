# F-b RESULTS: direction-aware arrival lower bound at road cells, fire-level conformal risk control

Frozen code and fitted conformal scales: commit a95e75b6 (recorded in RESULTS.json `code_commit`). I ran it once on the 4 test
fires (camp_2018, creek_2020, palisades_2025, eaton_2025), with no crash and no rerun. Every number below comes from
RESULTS.json or calib.json.

## Verdict: PASS by the committed mark. The pass is weak and says little (see "What this does not show").

Primary setting: h = 5 h, alpha = 0.1, midpoint arrival label, 4 test fires. Intervals are bootstrap by fire
(10,000 draws, seed 20261208).

| quantity | directional | radial (same 10 H-dev fires) |
|---|---|---|
| mean held-out per-fire hour miss | 0.000 (95% CI 0.000 to 0.000) | 0.000 (0.000 to 0.000) |
| 5 h buffer, area-equivalent radius (median over fires) | 8.91 km | 9.40 km |

- **P1** (mean miss at most 0.15): holds, 0.000.
- **P2** (smaller buffer at equal or lower miss): holds, 8.91 km against 9.40 km at equal miss (0.000 against 0.000).
- The verdict is the same under the earliest label E and the latest label U (both 0.000 miss).

Secondary, alpha = 0.2 (5 h, midpoint label):
- Mean miss is 0.026 (CI 0.003 to 0.066) for the directional zone and also for the radial zone.
- Under label E it is 0.054 for both.
- Buffer is 2.88 km directional against 3.00 km radial.
- Per fire (directional = radial): Camp 0.086, Creek 0.006, Palisades 0.011, Eaton 0.000.

At other horizons (alpha 0.1, midpoint label), every miss is 0.000. Directional radii are 4.49, 5.21, 7.05, 8.91,
11.58 and 14.86 km for 1, 2, 3, 5, 8 and 12 h. Radial radii are 4.53, 5.30, 6.89, 9.40, 11.78 and 15.44 km.

User's published kcf-margin R(5 h) = 3.8 km (set on all 28 GOFER fires; descriptive only). On the same
test hours it misses 0.071 of Camp's issue hours, 0.003 of Creek's, 0.011 of Palisades' and 0.000 of Eaton's.

![fig](fig_fb.png)

*Figure.* Left: the 5 h zone at alpha 0.1 by wind-relative bearing. The directional zone is drawn at the median
(0.018) and largest (0.095) beta seen in the test hours; the dashed line is the radial zone. The directional zone is
almost a circle, 5% smaller in radius. Right: held-out share of issue hours missed at 5 h per test fire (n = 4 fires;
1,655 informative issue hours in all). At alpha 0.1 no fire has a miss, so those bars are zero. At alpha 0.2
directional and radial miss the same hours.

**Plain version.** On four fires it never saw, the bound was never beaten at the 10% setting. But the test was too
weak to tell the wind-shaped buffer from the plain circular one.

## What this does and does not show

1. **The direction barely matters.** The shape chosen on the 9 FIT fires (BMAX 0.2, UHALF 10 m/s) gives a beta of
   0.018 in the median test hour. The 5% buffer gain comes mostly from a smaller conformal scale fitted on the H-dev fires
   (8.91 against 9.40 km), not from a wind-shaped zone. The directional and radial zones missed exactly the same hours. P2 passes on that
   small scale difference. That 0.49 km difference is far inside the leave-one-fire-out spread of q_5. In calib.json
   (lofo_hdev), leaving one H-dev fire out moves q_5 to 14.2 to 16.5 km (directional) and 15.3 to 17.1 km (radial).
   That is a shift of about 5 to 7.6 km (the verifier gives 7.6 km). So the P2 pass does not show that the
   directional shape is better than the radial buffer. I did not tune after the test.
2. **Zero misses at alpha 0.1 are mostly width.** With n = 10 calibration fires, CRC at alpha 0.1 needs a mean
   calibration loss of at most 0.01 (S-D9 5.4 arithmetic), so q is near the largest calibration score (8.9 km at
   5 h). Such a wide zone covers almost everything. The alpha 0.2 rows (about 3 km) show misses, concentrated on Camp.
3. **Four fires cannot verify a 10% rate.** The bootstrap interval of 0 to 0 only reflects that no fire missed at all.
   It is not a precision claim.
4. **The test fires are not exchangeable with the calibration fires.** GOFER uses hourly GOES perimeters. On the test
   fires, knowledge at t comes from VIIRS detections at a few overpasses a day, and the arrival label is an interval
   [E, U]. Road cells are a subset of all burned cells, so road-cell misses can only be lower than the event the
   guarantee covers.
5. **Separate-fire exclusions are large and are not covered.** Reached road cells more than 5 km from the known area
   are excluded by the kcf-margin rule. At 5 h, midpoint label, that excluded 83 cell-hours on Camp, 13 on Creek, 71
   on Palisades and 0 on Eaton. Some are spotting or stale-detection effects. The bound makes no claim about them, and
   this result says nothing about how often they would fall outside the zone.
6. ERA5 wind is used as a perfect forecast, and FIRMS detections are assumed to arrive with no delay. Both choices
   flatter the method.
7. **Creek wind gap.** The cached ERA5 series for Creek ends 2020-10-15 23:00, but Creek's issue hours run later.
   About 25% of Creek's informative hours (verifier count) therefore had no wind. The frozen code then set beta to 0,
   so those hours used a circle of the directional scale. Creek's miss is 0 either way.

## Secondary: deadline field

NOT RUN. The frozen code writes no per-road-cell blocking file for the RLF engine. Adding one after the freeze would be
new code, and section 12 of the protocol made this step optional.

## Files

PROTOCOL.md, calib.json, RESULTS.json, fig_fb.png (figure.py). Per-hour records are in
RUN/work/F-b/test/*_hours.json, and the run log is RUN/work/F-b/test_run.log.

## Repair round (reporting only; no code, number, outcome or PROTOCOL.md change)

After VERIFY.md (PASS WITH NOTES), these edits were made:
1. Limit 1 now says the 0.49 km directional-vs-radial gap lies far inside the leave-one-fire-out spread of q_5, so P2
   does not show that the directional shape is better.
2. Added limit 7: about 25% of Creek hours had no ERA5 wind, and the frozen code used beta = 0 for them.
3. Replaced "calibrated" (twice) with neutral wording (wording rule 5).
4. The plain version now says the test was too weak to tell the two buffers apart.
