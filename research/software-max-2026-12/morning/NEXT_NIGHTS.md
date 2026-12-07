# Next nights: 10 tasks, ready to run

Written 8 Dec 2026 by task M1. Source of the ranking: [GAPS.md](GAPS.md) and [gaps.csv](gaps.csv) (scores out of 80). Tonight's builds: [BUILD_RESULTS.md](BUILD_RESULTS.md).

## How this list was made

- Built tonight and left out: D-a (with F1), F-a, R-a, E-a, C-a (with F2) and F-b. F-b is still running; see BUILD_RESULTS.md.
- Three items are **follow-ups** to tonight's builds, where the result points to one clear next step. Each takes the score of its parent gap, so it sits in score order with the rest.
- The other seven are the next gaps in the register by score. E-c (46) and D-c (42) fall just outside the ten.
- Same rules as tonight for every item: PROTOCOL.md committed before any result; at least one simple baseline; a synthetic case where a wrong method must fail; bootstrap by fire with 10,000 draws and seed 20261208 where it applies; only allowed fires (PROMPT.md section 2); keyless data only; every fire check and data access in `state/LEDGER.md`.
- Pass marks below are drafts. Fix them in PROTOCOL.md before any run, and do not change them after.
- Short names: RUN = `/Users/jp/Desktop/wfg-software-max`; WG = `RUN/wildfireguardian`; SMX = `WG/research/software-max-2026-12`; RLF = `/Users/jp/Desktop/wfg-road-lost-first`; CD = `/Users/jp/Desktop/wfg-exp-coupled-defense`; AUD = `/Users/jp/Desktop/wfg-exp4-audit`.
- Note on F-a: both simple forecasts failed on minutes lost (they were safe but cost most of the time people had). The natural next step is a tighter, directional buffer, which is what F-b tests. Decide on an F-a follow-up only after F-b's result is in.

## Order

| # | id | kind | score | layer | one line |
|---|---|---|---|---|---|
| 1 | R-a2 | follow-up to R-a | 70 | routing | Measure the maximum spread rate on other fires instead of assuming 10 km/h |
| 2 | D-a2 | follow-up to F1-Da | 68 | detection | Fix the slow early-hour fire area so the GOES check can pass, on new fires |
| 3 | R-c | gap | 58 | routing, evacuation | Certified refuge with the longest safe time once roads are lost |
| 4 | E-a2 | follow-up to E-a | 57 | evacuation | Order-by times again, with R-a's tighter earliest bound |
| 5 | R-e | gap | 57 | routing | A checker that rebuilds road blocking from raw raster and geometry |
| 6 | E-b | gap | 53 | evacuation | Zone order schedules: unnecessary orders against missed orders |
| 7 | F-c | gap | 53 | forecast, routing | Arrival bound for ember-led runs, tested on documented spotting |
| 8 | R-d | gap | 53 | routing | Incremental deadline-field update when a new detection arrives |
| 9 | R-b | gap | 50 | routing, evacuation | Latest staged departures under road capacity, with a cut certificate |
| 10 | F-e | gap | 50 | forecast | Adaptive conformal buffers during blowups, checked per fire hour |

Suggested pairing for one night with three agents: R-a2 then E-a2 in one agent (E-a2 uses R-a2's v), D-a2 in a second, R-e or R-c in a third.

---

## 1. R-a2 (follow-up to R-a): a measured maximum spread rate

**Why.** R-a passed, but its v = 10 km/h came from the 10% wind rule applied to a wind speed chosen by hand, not from data (`SMX/R-a/RESULTS.md`, Limits). Its own sweep shows the bound holds the records from about 6 km/h up and fails badly at 4 km/h and below. So the result rests on a number nobody measured.

**Steps to start.**
1. Read `SMX/R-a/PROTOCOL.md`, `RESULTS.md`, `tighten.py` and `run.py`.
2. Read the allowlist reader `SMX/F-b/gofer_allowlist.py`. It decodes only H-dev and fit-fire rows and never a sealed H-test row.
3. From GOFER hourly perimeters of allowed fires (H-dev and fit fires, **Creek 2020 excluded** because it is a test fire here), compute the largest hour-to-hour front advance per fire: the greatest distance from the old perimeter to new burned ground, divided by the hours between them.
4. Fix v as a stated high percentile of those per-fire maxima (for example the largest value). Write the rule in PROTOCOL.md before computing it.
5. Rerun R-a's frozen pipeline with that v on Camp, Creek, Palisades and Eaton. Also run the "fully cautious" variant R-a named but did not run: the earliest plausible ignition time and a widening for origin uncertainty (Camp: power-line interruption 5 min before t0; Palisades: two origin points about 0.7 km apart).
6. Count misses on the 11 strictly independent records (10 Camp, 1 Palisades). This needs the NIST source number carried into the events table (R-a's output does not have it).

**Data.** GOFER at `RUN/cache/F-b/gofer/GOFER` (on disk; 28 fires, 7 sealed and never decoded). Test fires: RLF `fires/<fire>/inputs/` (points, perimeters, events, communities) and R-a outputs in `SMX/R-a/out/<fire>/`. NIST source numbers: RLF `fires/camp_2018/checks/events_checked.csv` and `nettra_table_a2_parsed.csv`.

**Pass mark (draft).** With the measured v: 0 contradictions (E' > U) on the four test fires; 0 misses added by the tightening; independent misses no more than R-a's 1 of 42. Report the 11 strictly independent records separately.

**Sample size.** 10 H-dev plus up to 22 fit fires (minus Creek) to fix v. Test: 42 independent and 215 shared-source road events; 941 reached communities on 4 fires.

**Leakage guard.** v is fixed from fires that are not test fires, before any test fire is opened. Creek is never used to fix v. GOFER read only through the allowlist reader.

**Compute.** GOFER parsing minutes; R-a's run took about 25 min. One evening.

**Risk.** Hourly GOFER perimeters may give a v below 6 km/h (fires averaged over an hour look slower), where R-a's sweep failed. That would be a real result: a spread-rate bound measured this way does not hold the documented blockings. Spotting breaks the bound by construction.

---

## 2. D-a2 (follow-up to F1-Da): a GOES check that can pass

**Why.** F1-Da failed its GOES check: the simulated earliest GOES look was within 30 min on only 1 of 3 fires, about an hour late on Palisades and Eaton (`SMX/F1-Da/RESULTS.md`). The cause is named: under bound U nothing burns before the earliest report or perimeter, so the burned area in the opening hour is too small. Every sensor number and every requirement curve is unchecked until this is fixed.

**Steps to start.**
1. Read `SMX/F1-Da/PROTOCOL.md`, `AMENDMENTS.md`, `RESULTS.md` and the `f1da/` code.
2. Write one early-area model, simplest version: between t0 and the earliest report or perimeter, the burned area grows from the ignition point at a stated rate (use R-a's tightened bound E' as the earliest-possible area and the current U as the latest, and run both).
3. Because tonight's GOES results on Camp, Palisades and Eaton are known, check the new model on **held-out fires**: H-dev fires with GOES-16/17 FDC from the NOAA bucket (keyless). Lahaina 2023 (GOES-18 FDC on disk, 383 files) can be added as a public fire after the section 2 check.
4. Rerun the transfer test leave-one-fire-out instead of two fires against two.
5. Only if the GOES check passes: regenerate the requirement curves and update HARDWARE_REQUIREMENTS.md, labelled with the check that passed.

**Data.** On disk: GOES FDC for Camp, Palisades, Eaton and Lahaina (RLF `raw/<fire>/goes*`); FIRMS per fire (RLF `raw/<fire>/firms/`); GOFER at `RUN/cache/F-b/gofer/GOFER`. Keyless download: GOES-16/17 FDC for H-dev fire days from `noaa-goes16` and `noaa-goes17` on AWS (anonymous). t0 per fire from GOFER or the incident record, logged with its source.

**Pass mark (draft).** Simulated earliest GOES look within 30 min of the observed GOES detection on at least 7 of 10 held-out fires. Transfer test, leave-one-fire-out: within 10 points at 80% or more of grid points (tonight's mark, unchanged).

**Sample size.** 10 H-dev fires for the check (plus Lahaina if checked). Communities: 941 on the 4 RLF fires for the margin numbers.

**Leakage guard.** The early-area rule and its rate are fixed before any held-out fire's GOES file is opened. Camp, Palisades and Eaton are not used to tune it.

**Compute.** GOES FDC: about 12 files per hour per satellite; measure one fire-day before the rest and stop if the total heads past 1 GB. Simulator ran in 76 s tonight. One night.

**Risk.** The early hour may simply be unobserved on most fires (no report, no perimeter). A second failure would show that sensor requirements cannot be checked on today's public fire timing, which is worth saying in the paper.

---

## 3. R-c (gap, score 58, PARTLY CLOSED): a certified refuge when roads are lost

**Why.** Under bound E, 548 of 941 communities have no route at t0 (R-a, run E40). What to tell them is open. Cova 2011 and Sheng 2024 do parts; NIST documents 31 ad hoc Camp refuge areas (Link and Maranghides 2026). Full card: GAPS.md card 6.

**Steps to start.**
1. Extract candidate refuges (parking, parks, water, cleared lots) from the OSM extracts on disk.
2. Fix the tenability rule from Butler and Cohen (separation of 4 times an assumed flame height) and the flame height from the literature, in PROTOCOL.md, before opening NIST events.
3. A refuge is untenable from the earliest arrival at any cell within the separation distance.
4. Run the existing exact field with refuges as targets whose open time interval ends at untenability; pick the refuge with the most slack; check with the same checker.
5. Match documented burnover and entrapment events to refuges within 300 m.

**Data.** On disk: RLF `raw/osm_extracts/butte.osm.pbf`, `plumas.osm.pbf`, `los_angeles.osm.pbf`; Camp time intervals and communities in RLF `fires/camp_2018/inputs/`; NIST table RLF `fires/camp_2018/checks/nettra_table_a2_parsed.csv` (2,664 rows, 453 flagged as refuge areas, per the card); 26 BURNOVER and 117 ENTRAPMENT events in RLF `fires/camp_2018/inputs/events.csv`. Solver and checker: `WG/research/kcf-theorem/`.

**Pass mark (draft, from the card).** Contradictions (a documented burnover or entrapment at a refuge inside the time interval the model calls tenable) at most 5% of matched refuge events; checker rejects 0 certificates. Report the share of road-lost communities with a certified refuge and at least 15 min to spare.

**Sample size.** Camp only for the event test (Palisades and Eaton descriptive if their extracts give refuges). Communities: the road-lost ones among Camp's 394.

**Leakage guard.** Separation rule and flame height fixed from the literature before NIST events are read. Refuge-area locations from NIST are never used to choose refuges.

**Compute.** Refuge extraction and one field run: one night.

**Risk.** Tenability rests on an assumed flame height and on radiative constants that are partly unsourced (23 of 76 in CD `src/korean_fuel_physics.py`). NIST matching is coarse. A negative result shows the refuge rule is not supported by documented events.

---

## 4. E-a2 (follow-up to E-a): order-by times with the tighter earliest bound

**Why.** E-a failed because the width of each community's leave-by time interval dwarfs any departure delay: 39 of 861 communities (4.5%) at 60 min, against a 25% mark. The width comes from RLF's earliest bounds at t0, which leave many communities lost at the start (Camp 264 of 394, Eaton 228 of 228). E-a's own limits say a tighter earliest bound such as R-a's could change the verdict, and that this needs a new protocol (`SMX/E-a/RESULTS.md`).

**Steps to start.**
1. New PROTOCOL.md that copies E-a's pass mark and delay grid unchanged and replaces bound E with R-a's tightened E' (v from R-a2 if it ran, else R-a's 10 km/h, stated).
2. Rerun `SMX/E-a/run_ea.py` logic on E'/U.
3. Report lost-at-start counts, the median width, and the share at each delay.
4. Try to read the two unread delay sources named by A4 (Forrister 2023; Borody and Wong 2025) through open-access routes. If either gives delay percentiles in minutes, add them as a labelled input; if not, keep the assumption sweep.

**Data.** On disk: `SMX/R-a/out/<fire>/tightened_bounds.csv`; E-a code and outputs in `SMX/E-a/` and `RUN/work/E-a/`; documented orders in `RUN/work/A4/order_times.csv`; RLF communities and graphs.

**Pass mark (draft).** E-a's mark, unchanged: at an assumed 60 min delay, at least 25% of communities have a delay larger than the E'/U width of their leave-by time.

**Sample size.** 861 communities on 3 fires (Camp, Palisades, Eaton; Creek has no documented order). 400 communities matched to place orders.

**Leakage guard.** Pass mark and delay grid copied from E-a before the run. v fixed before (from R-a or R-a2), never tuned on E-a2's outcome.

**Compute.** Minutes.

**Risk.** R-a showed that tightening also moves the fire's arrival at the community later, so widths may shrink less than hoped. If the share stays far under 25%, the result is firm: on these fires, uncertainty in when roads were blocked matters more than departure delay. The delay is still an assumption unless a published percentile is found.

---

## 5. R-e (gap, score 57, PARTLY CLOSED): a data-independent checker

**Why.** The checker trusts the solver's own blocking intervals: 5 of 5 planted, self-consistent wrong certificates passed (AUD `REPORT.md` line 12). Full card: GAPS.md card 8.

**Steps to start.**
1. Write a second blocking builder inside the checker from the arrival raster, road polylines and the stated margin, **without reading** the solver's builder code (`WG/research/kcf-replay/replay.py`).
2. For each certificate, rebuild its blocking time intervals and compare.
3. Plant 20 new errors (shifted cell, wrong margin, dropped edge) beside AUD's 5.

**Data.** On disk: 126 certificates in CD `results/certificates/`; RLF certificates (re-made by the RLF pipeline) and R-a's in `RUN/work/R-a/certificates/`; AUD planted cases (`AUD/work/check7_independence.md`, `AUD/work/workflow_results.json`); checker `WG/research/kcf-theorem/checker.py`.

**Pass mark (draft, from the card).** 100% of planted errors rejected; 0 false rejections on existing valid certificates.

**Sample size.** 25 planted errors; 126 CD certificates plus the RLF and R-a certificate sets.

**Leakage guard.** The new builder is written from the input specification (`RLF/fires/INPUT_SPEC.md`) and the raster only, by an agent that has not opened the solver's builder.

**Compute.** One night of code; checking runs in minutes.

**Risk.** Low. It is engineering more than research, and a judge may see it as hygiene. It does make every leave-by claim in the paper sturdier.

---

## 6. E-b (gap, score 53, PARTLY CLOSED): zone orders, unnecessary against missed

**Why.** The frontier of unnecessary against missed orders is tested on simulated scenarios in one region (Mejrissi 2026 package); not on several real fires with orders driven by road-blocking leave-by times. Full card: GAPS.md card 9.

**Steps to start.**
1. Rule: order a community when (forecast leave-by minus now) falls below B. Fix the grid of B before scoring.
2. Forecasts: tonight's F-a buffer and wind rule (`SMX/F-a/fa_core.py`), and F-b's buffer if it passes.
3. Count missed orders (observed leave-by passed before the order) and unnecessary orders (community never reached by the final perimeter) at each B.
4. Baseline: distance rings around the current fire.

**Data.** On disk: RLF `results/communities.csv` (941 reached communities), RLF `fires/<fire>/inputs/` (time intervals, final perimeters), F-a issue times in `SMX/F-a/issues.csv`.

**Pass mark (draft, from the card).** At an equal rate of unnecessary orders, the leave-by rule has fewer missed orders than the distance ring, with a fire-bootstrap interval that excludes 0.

**Sample size.** 4 fires, 941 communities, 124 issue times (F-a's set).

**Leakage guard.** B grid and ring radii fixed before scoring. The final perimeter is used only to score, never in the rule.

**Compute.** Minutes to a few hours (one leave-by field per issue time; F-a's 124 took 114 s of solver time).

**Risk.** Quality rests on the forecast, and F-a showed the simple forecasts cost many minutes. RLF communities are census units, not official zones. With 4 fires the interval may not exclude 0.

---

## 7. F-c (gap, score 53, ALIVE): an arrival bound for ember-led runs

**Why.** No checked work tests whether any arrival bound covers spot-led arrival at roads on a fire with documented spotting (Camp: mostly 1 to 5 km ahead, some 8 to 10 km, Lareau 2026). R-a now gives the no-spot baseline. Full card: GAPS.md card 10.

**Steps to start.**
1. Fix a spotting jump S from the literature (Albini-type maximum, or Lareau's 1 to 5 km range) before opening Camp events.
2. Bound = R-a's tightened earliest bound, moved earlier downwind by the time a front needs to cover S.
3. Score the documented ROAD_BLOCKED records against both bounds.

**Data.** On disk: `SMX/R-a/out/camp_2018/`; RLF `fires/camp_2018/inputs/events.csv` (ROAD_BLOCKED records; the card counts 564); wind from F-a's ERA5 cache in `RUN/cache/F-a/`.

**Pass mark (draft, from the card).** At most 10% of documented blockings before the bound, with the bound no more than 2 h earlier than the no-spot bound in median.

**Sample size.** One fire (Camp). Lahaina failed RLF's timing gate; Uiseong-Andong is descriptive only.

**Leakage guard.** S and the downwind rule fixed from the literature before Camp events are read. R-a's 10 misses are known, so report the result on all events and on the ones R-a did not already miss.

**Compute.** Minutes.

**Risk.** High. The earlier spotting layer removed 0 of 258 misses (`WG/research/kcf-spot/RESULTS.md`). R-a found that at v = 10 km/h the tightening added no miss, so there may be little for a spotting term to fix on Camp. One fire only.

---

## 8. R-d (gap, score 53, NOT SEARCHED): incremental field update

**Why.** No checked work updates an exact all-departure-time field only over the backward cone of arcs whose blocking moved earlier. The kill search did not cover this gap, so start with one. Full card: GAPS.md card 11.

**Steps to start.**
1. Kill search, 8 min: incremental time-dependent profile search, dynamic SIPP, CATCHUp partial customization (named as future work there).
2. Mark arcs whose open time interval shrank; propagate backward only from their tails; stop when labels do not change.
3. Build hourly update sequences: time intervals rebuilt with detections up to each hour.

**Data.** On disk: kcf-theorem random graphs (`WG/research/kcf-theorem/`); RLF `fires/<fire>/inputs/detections.csv` and points for hourly rebuilds; baseline timings in `WG/research/kcf-fastpath/` and `WG/research/kcf-bench/`.

**Pass mark (draft, from the card).** 0 mismatches against a full recompute at every origin and second; median speed-up at least 3x.

**Sample size.** The 12,000-graph property set plus hourly sequences on the 4 RLF fires.

**Leakage guard.** Speed-up mark fixed before any timing run; timings on a quiet machine, reported with spread.

**Compute.** One night.

**Risk.** Low risk, low value. Fire updates may change much of the graph at once, leaving little to save.

---

## 9. R-b (gap, score 50, PARTLY CLOSED): latest staged departures under capacity

**Why.** Zone scheduling with arcs closed at hazard times exists (Hasan and Van Hentenryck 2020; Artigues 2018, synthetic wildfire). No checked work gives the latest feasible departure per zone with a flow witness and a min-cut proof that one step later fails, on a real fire. Full card: GAPS.md card 12.

**Steps to start.**
1. Time-expanded network at 1-min steps on the Camp graph, arcs removed at their blocking time.
2. Binary search per zone order for the latest schedule that clears all demand; keep the max-flow witness and the min cut at one step later.
3. Independent check of flows and cuts; then run each schedule through the CTM.

**Data.** On disk: CD `data_cache/paradise_graph.json`, `paradise_arrival.npz`; RLF Camp time intervals; demand from Census 2020 population in RLF `fires/camp_2018/inputs/communities.csv`; capacities from OSM road class (stated in PROTOCOL.md).

**Pass mark (draft, from the card).** 0 checker errors on flows and cuts; an independent CTM run of each schedule clears at least 95% of zones before their blocking.

**Sample size.** One fire (Camp), its zones as census communities (394 reached under U).

**Leakage guard.** Capacities and demand fixed from road class and Census before any run.

**Compute.** The time-expanded network may be large (card: 9,869 nodes times minutes). Two nights is tight; start with a cropped Paradise subgraph.

**Risk.** Capacities and demand are assumptions; the CTM is my own code; demand from Census was flagged by the audit (AUD row A4).

---

## 10. F-e (gap, score 50, PARTLY CLOSED): adaptive conformal buffers in blowups

**Why.** The static buffer missed 11 hours in a row on 25 March 2025 (`WG/research/kcf-margin/RESULTS.md`). Long-run adaptive conformal does not promise coverage over short time intervals; strongly adaptive versions exist (Bhatnagar 2023) but were not tested on per-fire, per-hour arrival at roads. Full card: GAPS.md card 13.

**Steps to start.**
1. Wait for F-b's result and reuse its allowlist reader and its score if F-b passes; otherwise use the kcf-margin reach score.
2. Adaptive conformal with a step size fixed in advance; compare with static split conformal.
3. Report the longest run of missed hours per fire and the median width on calm hours.

**Data.** On disk: GOFER at `RUN/cache/F-b/gofer/GOFER`, read only through `SMX/F-b/gofer_allowlist.py` (H-dev rows). Do not use `WG/research/kcf-margin/derived/gofer_reach.csv.gz` unless it is shown to hold no sealed H-test rows.

**Pass mark (draft, from the card).** Adaptive conformal cuts the longest miss run by at least half at no more than 1.5x the median width.

**Sample size.** 10 H-dev fires, hourly.

**Leakage guard.** Step size fixed before scoring. 25 March 2025 (Uiseong) reported descriptively only; no choice made on it.

**Compute.** Minutes.

**Risk.** Adaptive conformal reacts only after misses, so the opening hours of a run may still be missed. A negative result shows that a blowup needs a forecast trigger, not only feedback.

---

## Just outside the ten

- E-c (46, NOT SEARCHED): assisted evacuation timing and vehicles for care homes in Korea 2025. Blocked mainly by data: the Korean facility list and guideline were not reached (A4).
- D-c (42, NOT SEARCHED): detection delay against slope and view angle in Korean terrain. Partly closed by Sung 2025; GK-2A fire product needs a KMA key.
