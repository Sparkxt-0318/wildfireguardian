# RESULTS F1-Da: sensors simulated on four real fires

Frozen code: commit 1b32726a (PROTOCOL.md). One crash fix after the freeze, made before any result existed (AMENDMENTS.md A1).
Run: `python3 -m f1da.run_all 1b32726a`, runtime 76 s. All numbers below come from RESULTS.json and setups.csv in this folder.
Everything here is model output on fire timing rebuilt from public observations.

## Verdict

**FAIL.** C1 passed. T failed. C2 also failed, so **every number after the checks is unchecked**.

| check | pass mark | result | pass? |
|---|---|---|---|
| leave-by input check (eaton, recomputed with the vendored solver) | at least 99 % equal | 228 of 228 equal (share 1.0) | pass |
| C1 polar check | within one overpass on at least 80 % of fires | 4 of 4 fires (index difference 0 on all four) | pass |
| C2 GOES check | within 30 min on at least 2 of 3 fires | 1 of 3 (camp -25 min; palisades +62 min; eaton +56 min) | **FAIL** |
| T transfer test | within 10 points at 80 % or more of 1,694 grid points | 19.6 % of points (mean error 17.9 points, 90th percentile 38.8, largest 52.5) | **FAIL** |

How to read the checks:

- **C1 is weak.** The burned area first reaches 0.001 km2 between 5 and 61 min after t0, and every fire's next pass is the observed one. The test therefore mostly shows that nothing burned had been seen before the first real pass. On every fire the first burned cell of the area without FIRMS points comes from a report point.
- **C2 shows the real problem.** Observed GOES FDC first detection came 35, 5 and 13 min after t0 (camp, palisades, eaton). The simulated first look came 10, 67 and 69 min after t0. The latest-bound (U) area has nothing burned until the first report point or perimeter, which is about an hour after t0 on palisades and eaton. So the simulator is too slow in the first hour, where detection matters most. Creek (not counted) is off by 4.5 h the other way.
- **T fails.** The positive-margin share learned on camp and creek does not carry over to palisades and eaton. The test fires do worse at slow revisit and large smallest area. For example, at R = 720 min, D = 120 min, A = 10 km2 the share is 0.38 on the training fires and 0.24 on the test fires (work/F1-Da/grid_transfer.csv).

## Per sensor (unchecked)

Every number in this table is unchecked. Settings: bound U, alert delay 15 min, 941 communities. Intervals are 95 % from a fire bootstrap (10,000 draws, seed 20261208, 4 fires, so coarse).

| setup | share with positive margin | share with margin of 30 min or more | median margin (min) |
|---|---|---|---|
| perfect sensor (detection at t0), unchecked | 1.00 [1.00, 1.00] | 1.00 | 457 [400, 1099] |
| polar, real passes, D 180 min, unchecked | 0.49 [0.36, 0.76] | 0.48 | -3 [-68, 619] |
| polar, real passes, D 30 min, unchecked | 0.76 [0.61, 0.87] | 0.75 | 147 [82, 769] |
| GOES, 10 min, D 266 s, unchecked | 0.95 [0.86, 1.00] | 0.95 | 389 [385, 1085] |
| camera towers, 10 km spacing, 20 km range, D 5 min, unchecked | 0.97 [0.93, 1.00] | 0.94 | 392 [352, 1051] |

- **Fast-fire bound.** On bound E, even a perfect sensor gives only (unchecked) 0.42 [0.12, 0.82] with positive margin. Most leave-by times on bound E are at or near t0: 548 communities are lost at the start in run E. Every sensor then scores at most that.
- **Camera.** Spacing (5 to 20 km) and range (10 to 40 km) barely change the result. Under bound U the first burned cell is visible from almost any tower network, and 73 to 100 % of the fire's cells are visible (unchecked).

## Requirement curves (unchecked)

- Unchecked: a perfect sensor gives 30 min or more to 100 % of communities on bound U, so the primary 90 % target is reachable.
- With a 15 min alert delay, the largest revisit that still gives 90 % of communities at least 30 min of margin depends on delivery delay D and smallest area A (requirement_curve.csv). Every value in this table is unchecked:

| D | A = 0.001 km2 (unchecked) | A = 1 km2 (unchecked) | A = 10 km2 (unchecked) |
|---|---|---|---|
| 0 min | 120 min | 60 min | not reachable |
| 15 min | 120 min | 30 min | not reachable |
| 30 min | 90 min | 1 min | not reachable |
| 60 min | 30 min | not reachable | not reachable |
| 90 min or more | not reachable | not reachable | not reachable |

- **False alerts** are arithmetic of stated inputs only (unchecked): 1.5, 15 and 151 false alerts per community per 120-day season at 0.1, 1 and 10 alarms per 10,000 km2 per day.

## Figure

`fig_margin_heatmap.png` (unchecked). Model output, bound U, alert delay 15 min, smallest area 0.001 km2, 941 communities on 4 fires. Each cell shows the pooled share of communities with positive margin for one revisit R and delivery delay D (154 cells). Where R is 120 min or less and D is 30 min or less (70 cells), the share runs from 0.93 to 0.98. It falls to 0.46 at R = 720 min with D of 90 min or more. 101 of the 154 cells are at or above 0.90. For comparison, real polar passes with 180 min delivery give 0.49. All values are unchecked, because the GOES check and the transfer test failed.

## Plain version

The simulator failed its GOES check: it saw two of three fires about an hour later than the real GOES did. The transfer test failed too: a requirement curve from two fires did not predict the other two. So every sensor number here is unchecked.

## Limits

- The area model is a step function of observation times at 375 m. Under bound U nothing burns before the first report or perimeter, so the first hour is too slow. Under bound E most cells count as burned at t0. Neither bound gives a realistic early fire size.
- Detection is per fire, not per community. Cloud, smoke, night (cameras), view angle and detection probability are not modelled. The 2025 files have no NOAA-21.
- Overpasses come only from passes with a FIRMS detection inside a box widened by 3 degrees.
- Camera towers are hypothetical.
- Alert delays, polar delivery delays and the camera delay are stated assumptions.
- 4 fires, so the bootstrap intervals are wide.

## Repair round (2026-12-08, after VERIFY.md, reporting only)

- Rewrote the figure caption. The old one was false: 33 of the 70 cells with R of 120 min or less and D of 30 min or less are below 0.95. The new caption states the range shown and the sample size.
- Marked every table and every sensor number as unchecked inline, here and in HARDWARE_REQUIREMENTS.md.
- Rewrote the plain one-sentence version to say that the GOES check and the transfer test failed, instead of leaning on the weak C1 pass.
- No code, number, outcome or PROTOCOL.md changed.
