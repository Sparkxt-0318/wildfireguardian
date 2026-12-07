# PROTOCOL F1-Da: sensors simulated on real fires, and the detection needs that follow from leave-by times

Build id F1-Da (package F1 of RUN/PROMPT.md section 8, merged with gap D-a of RUN/GAPS.md). Written on 2026-12-08
(CST) in Phase 1, before any test metric was computed. This file never changes; later changes go to AMENDMENTS.md
with the reason.

Everything here is model output on fire timing rebuilt from public observations. It is not what happened to any
person, and it says nothing about what anyone should have done.

## 1. Question

For four past fires with observed timing and road graphs: if a given sensor had watched the fire, how much time would
each community have had between the order (detection plus a stated alert delay) and its leave-by time? Which
revisit R, delivery delay D and smallest detectable burned area A does a sensor need so that 90 % of communities get
at least 30 min of warning margin? And does a requirement curve built on two fires carry over to two others?

## 2. Data and fires (section 2 check)

* Fires: camp_2018, creek_2020, palisades_2025, eaton_2025. All four are public fires in no project split, named as
  allowed in RUN/PROMPT.md section 2.2. None is a NIROPS part b/c/d fire or an H-test fire (Windy, SCU, Dolan,
  Walker, W-5 Cold Springs, Kincade, McFarland). Logged in RUN/state/LEDGER.md (02:1x, F1-Da).
* Uiseong-Andong 2025 is NOT RUN here: RLF dropped it at its gates G1/G2 and the orchestrator made it optional and
  descriptive only. No number is reported for it.
* Communities and leave-by times: RLF/results/communities.csv (941 reached communities: camp 394, creek 80,
  palisades 239, eaton 228). L = L_s_U40 (run U) and L_s_E40 (run E), seconds after the fire's t0 (RLF fire.json),
  40 km/h. RLF = /Users/jp/Desktop/wfg-road-lost-first, git 830a119, read only.
* Leave-by check by my code: for eaton_2025 the run-U 40 km/h leave-by times are recomputed with the vendored
  backward search (RLF wfgrl.solve.Road and run_one with write_certs=False; nothing written into RLF) from
  RLF/out/cell_bounds.csv, timing.json H_s and the communities' entry nodes. Pass of this input check: equal (to the
  second) for at least 99 % of eaton communities. If it fails, results are still reported, labelled "leave-by not
  reproduced".
* Burned area through time (f1da/area.py): RLF's bound rule (PROTOCOL section 5 of RLF, wfgrl/timing.py) applied
  unchanged to every 375 m lattice cell that intersects the final perimeter, each weighted by its intersection area.
  U (latest bound) = earliest of timed perimeters covering the cell (upper time), FIRMS detections in the cell,
  report points in the cell (with RLF's event hold-out), else the final perimeter time. E (earliest bound) = latest
  of t0 and the lower time of any perimeter that does not cover the cell (when earlier than U).
  A_U(t) = area of cells with U <= t (certainly burned: slow bound). A_E(t) = area of cells with E <= t (possibly
  burned: fast bound). **Primary: bound U for both the area and the leave-by time (L_s_U40).** Secondary: bound E for
  both (L_s_E40). Sensitivity: the cross pairing L_s_E40 with detection from A_U (worst case).
  The area is a step function at 375 m resolution: any A below one cell's area (0.14 km2) is reached at the first
  burned cell.
* Polar overpasses (f1da/overpass.py): from the FIRMS archive country files on disk (RLF/raw/<fire>/firms/*.csv:
  camp MODIS + VIIRS S-NPP + VIIRS NOAA-20; creek, palisades, eaton VIIRS S-NPP + NOAA-20). Every detection of a
  satellite inside the final-perimeter bounding box widened by 3 degrees, from t0 - 24 h to t0 + 96 h; a gap over 20
  min starts a new pass; the pass time is the acquisition minute of the pass's detection nearest the ignition point.
  The VIIRS and MODIS swaths are over 2,000 km wide (instrument documentation, not re-checked tonight), much wider than
  the box, so a pass with a detection in the box most likely had the fire in view (assumed, not checked per pass).
  Limit: a pass with no detection anywhere in the box is missed; NOAA-21 is not in the files on disk; acquisition times are to the minute and vary by a
  few minutes along the swath. No orbit propagation (no keyless TLE plus sgp4 route was set up).
  Observed first FIRMS detection: earliest detection at or after t0 within 1 km of the final perimeter, same files.
* GOES observed first detection: RLF/fires/<fire>/inputs/comparison.csv (GOES ABI FDC pixels, mask codes 10-14 and
  30-34, built by RLF from NOAA AWS files on disk): earliest row with t >= t0 whose pixel centre lies within 2 km of
  the final perimeter. Camp rows carry scan end times, the others scan start times (a difference under 5 min).
* DEM: Copernicus GLO-30 on AWS, read by HTTP range requests (keyless) over each fire's final-perimeter box widened by
  0.1 degree, averaged to 3 arc-seconds (about 90 m); cached in RUN/cache/F1-Da/dem (under 6 MB in total;
  f1da/dem_fetch.py, log dem_fetch.json). Missing sea tiles count as 0 m.

## 3. Sensor setups (all fixed now)

Detection time = first look at or after T_A, the earliest time the burned area reaches A, plus delivery delay D.

| setup | looks | A | D | notes |
|---|---|---|---|---|
| POLAR | real passes (section 2) | 0.001 km2 | 180 min (primary), 30 min (sensitivity) | D values are stated assumptions (standard and fast delivery), not product numbers checked tonight |
| GOES | every 10 min at UTC hh:00, hh:10, ... | 0.004 km2 (ABI ATBD v2.7 estimate for an 800 K fire) | 266 s (ATBD latency requirement) | sensitivity: every 5 min (CONUS mode 6); clouds, view angle and smoke not modelled |
| CAMERA | continuous; first burned cell visible from any tower | first visible burned cell | 5 min (stated assumption) | hypothetical towers, one per S x S km square at its highest DEM point, 10 m mast, smoke point 100 m above ground, range 20 km; primary S = 10 km; sensitivity S = 5, 20 km and range 10, 40 km; night not modelled |
| GENERIC | revisit R, phases averaged (12 equal phases, so mean wait = R x 11/24) | A | D | grid below |

Generic grid: R in {1, 5, 10, 15, 20, 30, 45, 60, 90, 120, 180, 240, 360, 720} min; D in {0, 1, 5, 10, 15, 20, 30,
45, 60, 90, 120} min; A in {0.001, 0.1, 0.25, 0.5, 1, 2, 5, 10, 25, 50, 100} km2 (1,694 points).
False-alarm rate enters as arithmetic only: expected false alerts per community per season = rate (per 10,000 km2
per day) x watch zone (circle of 20 km radius, 1,257 km2) x 120 days, for rates 0.1, 1, 10. It does not change any
margin. No link between A and false-alarm rate is assumed.

## 4. Metric

* Warning margin per community = L - (detection time + alert delay). Alert delay (detection to order): **15 min
  primary**; 0, 30 and 60 min sensitivity. All stated assumptions, not measured.
* Per setup: share of communities with positive margin; share with margin >= 30 min; median margin. Pooled over the
  941 communities, with 95 % intervals from a fire bootstrap (resample the 4 fires with replacement, pool their
  communities; 10,000 draws, seed 20261208). With 4 fires these intervals are coarse.
* Requirement curves: for each (D, A) of the grid, the largest R on the grid with pooled share(margin >= 30 min) >=
  90 % (primary: bound U, alert 15 min). If even a perfect sensor (detection at t0, D = 0) gives a pooled share under
  90 %, the 90 % target is reported as not reachable, with that ceiling, and the curves are reported for the
  secondary target: 90 % of the communities that the perfect sensor gives at least 30 min.

## 5. Baselines

Polar orbiters with real passes (POLAR) and GOES as specified in the ATBD (GOES) are the baselines for the generic
sensor sweep. A perfect sensor (detection at t0, D = 0) gives the ceiling.

## 6. Pass marks (fixed now)

* **C1 simulator check (prompt, binding):** for POLAR (A = 0.001 km2, area from bound U built WITHOUT the FIRMS point
  detections, to cut the circularity that FIRMS detections set U), the simulated first-detection pass is within one
  pass (|index difference| <= 1 in the merged, time-sorted pass list of all satellites) of the pass that holds the
  observed first FIRMS detection, for **at least 80 % of the fires**. With 4 fires this means all 4. A fire with no
  simulated or no observed detection counts as a miss. Remaining circularity, stated: FEDS perimeters (camp, creek)
  are built from VIIRS and stay in the area.
* **C2 GOES check (D-a card, secondary):** simulated GOES first look (A = 0.004 km2, 10-min scans at UTC hh:00, area
  from bound U with all sources, no delivery delay since the observed time is a scan time) within **30 min** of the
  observed FDC first detection on **at least 2 of 3** fires (camp, palisades, eaton). Creek is reported but not
  counted.
* **T transfer test (D-a card, build pass mark):** on the 1,694-point generic grid, primary setting (bound U, alert 15
  min), pooled share of communities with positive margin on camp + creek is used as the prediction of the pooled share
  on palisades + eaton. Pass if the absolute difference is **at most 10 percentage points at no fewer than 80 % of the
  grid points**. Mean, 90th percentile and largest difference are reported.
* **Build verdict:** PASS if C1 and T both pass. If C1 or C2 fails, every later number is labelled "unchecked".

## 7. Sample size

4 fires, 941 communities (clustered by fire). C1: 4 fires. C2: 3 fires. T: 2 training fires (474 communities), 2 test
fires (467 communities), 1,694 grid points (not independent).

## 8. Leakage guard

The grid, setups, delays, thresholds and pass marks are fixed above before any detection time, margin or check value is
computed on the four fires. In Phase 1 the code ran only on synthetic cases (tests/), on input preparation for the four fires (cell areas, DEM
download, pass counts per day for camp and palisades, tower placement timing on creek; nothing compared with an
observation or turned into a margin), and on a smoke subset that is not test data: lahaina_2023 (dropped by RLF) with
random stand-in leave-by times, to run the whole driver once end to end. No number from that smoke run is reported. The transfer prediction uses only camp and creek; palisades and
eaton enter only as test shares. No sealed fire is read. GOES observations never enter the area (they are not an RLF
bound source). FIRMS point detections are removed from the area for C1.

## 9. What counts as failure

C1 under 80 % of fires (any fire missed); C2 fewer than 2 of 3; T under 80 % of grid points within 10 points. A failed
check is reported as a result; nothing is tuned after the freeze. A crash may be rerun once and is logged.
