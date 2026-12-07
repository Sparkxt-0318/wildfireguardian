# F-b PROTOCOL: a direction-aware lower bound on fire arrival time at road cells, by fire-level conformal risk control

Build F-b, WildfireGuardian overnight run, 8 Dec 2026. Written in Phase 1, before any number exists on the test fires.
This file never changes after the orchestrator's Phase 1 commit; amendments go in AMENDMENTS.md.

## 1. Question

At an issue time t, take the burned area known at t. For each road cell, give a lower bound on the time the fire
reaches it: "not before t + h". The bound is set by conformal risk control with the fire (not the pixel or the hour)
as the exchangeable unit, and the zone is wider downwind and narrower upwind.

1. On fires the method never saw, is the per-fire share of issue hours in which some road cell is reached before its
   bound at most alpha + 0.05?
2. Is the direction-aware zone smaller than the radial zone (the user's kcf-margin form) at equal or lower miss?

Gap card: RUN/GAPS.md, F-b. Claim is the application only. The method for grouped data is Dunn, Wasserman and Ramdas
2022 (doi 10.1080/01621459.2022.2060112); conformal risk control is the form in S-D9 addendum section 5.4.

## 2. Data and fires (section 2 check; RUN/state/LEDGER.md rows 02:38 and 02:44)

**Calibration source.** GOFER v0.2 (Zenodo 14642378, keyless, 75.7 MB, RUN/cache/F-b/). Hourly GOES perimeters, 28
California fires 2019 to 2021. The file also holds the 7 sealed H-test fires.

**Sealed filter (gofer_allowlist.py).** Only `GOFER_Combined/GOFERC_fireProg.{shp,shx,dbf,prj}` were extracted.
`fireData.csv` was not extracted or read. The reader first reads only the `fname` field of each DBF record (fixed byte
offsets) and keeps the record indices of allowlisted names. Only for those indices does it read the `tUTC` field and
the geometry (through the SHX offset table). Sealed rows are never decoded beyond their name. 19 fires pass:

- **Shape fires (9, FIT fires):** Antelope, August Complex, Dixie, McCash, Monument, North Complex, Red Salmon Complex,
  River Complex, SQF Complex. Used only to choose the shape parameters (section 4).
- **Calibration fires (10, H-dev):** Beckwourth Complex, Bobcat, CZU Lightning Complex, Glass, July Complex, KNP
  Complex, LNU Lightning Complex, Slater and Devil, Tamarack, Zogg. Used only to set the conformal scale q_h.
- **Excluded:** the 7 H-test fires (Windy, SCU Lightning Complex, Dolan, Walker, W-5 Cold Springs, Kincade,
  McFarland), Caldor (INSPECTED), Creek (an F-b test fire, so never in calibration).

**Test fires (4, RLF):** camp_2018, creek_2020, palisades_2025, eaton_2025. Inputs read only from
/Users/jp/Desktop/wfg-road-lost-first (git 830a119): `inputs/fire.json`, `inputs/detections.csv` (FIRMS VIIRS),
`out/cell_bounds.csv` (375 m road cells with earliest bound E and latest bound U of fire arrival). Never used in
calibration or shape choice.

**Wind.** ERA5 10 m hourly wind (Open-Meteo archive, keyless) at the final-perimeter centroid (GOFER) or the ignition
point (RLF). Mean wind vector over [t, t+h] is used as a perfect forecast (ASSUMED; a real forecast is worse).

**NIROPS.** Not used. Parts b, c, d never opened.

## 3. Method (fb_conformal.py)

- Grid: 375 m cells (EPSG:3310 for GOFER; the fire's UTM zone for RLF).
- For each cell first burned in (t, t+h]: distance d (km) to the nearest known burned cell, and bearing phi from that
  cell. Components whose nearest cell is more than 5 km from the known area are separate fires and are not counted
  (kcf-margin rule). On test fires the same rule applies per road cell.
- Shape: g(theta) = 1 + beta cos(theta), theta = phi minus the downwind bearing, beta = BMAX U / (U + UHALF), U the
  mean 10 m wind speed (m/s). beta = 0 is the radial buffer.
- Score of an issue hour: s(t, h) = max over counted new cells of d / g(theta) (0 if none). Bearings use 5-degree
  bins on calibration and test alike.
- Calibration per horizon h in {1, 2, 3, 5, 8, 12} h, conformal risk control with B = 1 and the fire as the unit:
  L_f(q) = share of fire f's issue hours with s > q; q_h = min{q : n/(n+1) mean_f L_f(q) + 1/(n+1) <= alpha}.
- Zone at h: d <= R(h, theta) = max over h' <= h of q_h' g_h'(theta) (cumulative max keeps zones nested).
- Arrival lower bound at a road cell: t + the largest grid h whose zone does not contain the cell (t if the 1 h zone
  contains it; t + 12 h is the last claim).
- Buffer size: area-equivalent radius q_h sqrt(1 + beta^2 / 2) (the circle with the same area as the polar curve).
  For the radial zone it is q_h.

**How this differs from S-D9 5.4.** Same unit (the fire), same CRC rule and B = 1, same "uninformative if infeasible"
rule. Different loss: 5.4 uses the pixel false-negative rate of a probability threshold; F-b uses the hour-level event
"some new cell lies outside the zone", averaged over a fire's issue hours, and the parameter is a distance scale on a
wind-relative shape, not a probability threshold. 5.4 scores pixels; F-b turns the zone into a per-road-cell time bound.
**How it differs from kcf-margin.** kcf-margin used split conformal with one random hour per fire (median over draws),
radial reach, and all 28 GOFER fires (including the 7 now-sealed H-test fires). F-b recalibrates the radial form on the
same 10 H-dev fires as the directional form, so the comparison is like for like.

## 4. Shape choice (before calibration, on FIT fires only)

Grid: BMAX in {0, 0.2, 0.4, 0.6, 0.8, 0.9}, UHALF in {2, 5, 10} m/s. Objective on the 9 FIT fires at h = 5: the
fire-weighted (1 - 0.1) quantile of scores times sqrt(1 + mean beta^2 / 2). The minimum wins; ties go to the smaller
BMAX. If BMAX = 0 wins, the directional zone equals the radial one and question 2 fails by construction (reported
as such). The choice is written to calib.json and frozen with the code.

## 5. Calibration size and alpha (S-D9 5.4 arithmetic, fixed now)

n = 10 calibration fires. A finite q needs mean calibration loss <= (alpha (n+1) - 1) / n: 0.01 at alpha = 0.1, 0.12
at alpha = 0.2. Both are feasible (q can always reach the largest calibration score, where the loss is 0), so
**alpha = 0.1 is primary** (as on the card); alpha = 0.2 is secondary. At alpha = 0.1 and n = 10, q is close to the
largest calibration score, so the zone is wide by construction.

## 6. Test (Phase 2, run once with the frozen code; run_test.py)

- Issue times: every hour from t0 + 1 h to the latest finite earliest bound E of any road cell.
- Known burned area at t: cells with a FIRMS VIIRS detection acquired at or before t (no delivery latency, ASSUMED),
  plus road cells whose latest bound U <= t. Hours with no known area are skipped and counted.
- Candidate road cells at t: E > t. A cell is reached in (t, t+h] if its arrival label a is in (t, t+h].
  Primary label: midpoint (E + U) / 2. Sensitivities: a = E (more misses) and a = U (fewer).
- An issue hour misses at h if any counted reached road cell lies outside the zone at h.
- **Primary metric:** per-fire miss = share of the fire's issue hours that miss at h = 5 h, alpha = 0.1, midpoint
  label; then the mean over the 4 test fires.
- **Buffer metric:** per fire, the median over issue hours of the 5 h area-equivalent radius; then the median over the
  4 fires. Radial: q_5 (constant).
- Secondaries (descriptive): miss over active hours only (hours where some road cell is reached), share of reached road
  cells outside the zone, every h in the grid, alpha = 0.2, labels E and U, separate-fire cells excluded, and a row
  with the user's published kcf-margin R = 3.8 km at 5 h (calibrated on all 28 GOFER fires).
- Intervals: bootstrap by fire, 10,000 draws, seed 20261208 (4 fires: the interval is crude and shown as such).

## 7. Baselines

1. Radial zone (beta = 0) calibrated on the same 10 H-dev fires by the same CRC rule (primary baseline).
2. The user's kcf-margin R(5 h) = 3.8 km as published (descriptive only).

## 8. Pass mark (fixed now; the card's mark)

At h = 5 h, alpha = 0.1, midpoint label:
- **P1:** mean held-out per-fire miss (directional) <= alpha + 0.05 = 0.15.
- **P2:** median area-equivalent radius (directional) < radial q_5, **and** mean held-out per-fire miss (directional)
  <= mean held-out per-fire miss (radial).
- **PASS** if P1 and P2 both hold. Otherwise FAIL, and the failing part is named.
- Label robustness (reported, not part of the pass): the same verdict under label E.

## 9. Sample size, and what it can and cannot show

- 10 calibration fires and 4 test fires. CRC promises E[per-fire miss] <= alpha over exchangeable fires. Four fires
  cannot verify a 10% rate: if each fire's miss were independent with mean 0.1 and spread 0.1, the mean of 4 has a
  standard error near 0.05, so P1 can pass or fail by chance. S-D9 5.4 makes the same point for 6 fires.
- The test fires differ from the calibration fires in label and in knowledge: GOFER perimeters are hourly GOES maps;
  RLF knowledge at t is VIIRS detections (a few overpasses a day) and the arrival label is an interval [E, U]. So the
  test fires are not exchangeable with the calibration fires. A miss above alpha may come from this shift, not from
  the method. The test checks transfer to the operational setting, not the guarantee itself.
- Road cells are a subset of all cells, so the road-cell miss can only be lower than the all-cell miss the guarantee
  is about.

## 10. Leakage guard

- No test fire in shape choice or calibration (Creek removed from GOFER calibration for this reason).
- Sealed GOFER rows filtered by name before any row content is read (section 2). No NIROPS read.
- calib.json (q_h and the shape) is computed in Phase 1 from calibration fires only and frozen with the code.
- Phase 1 runs only unit tests, calibration and a smoke run on lahaina_2023 (an allowed public fire, not a test fire).

## 11. What counts as failure

- P1 or P2 fails (section 8).
- BMAX = 0 chosen (no direction to test): P2 fails by construction.
- A crash: rerun once after a logged fix (AMENDMENTS.md); never tuned after seeing test numbers.

## 12. Secondary (descriptive, only if time): deadline field

The per-road-cell lower bounds at stated issue times can replace E as blocking times in the vendored RLF engine
(writing only to RUN/work/F-b). Not part of the pass mark; NOT RUN if time runs out.
