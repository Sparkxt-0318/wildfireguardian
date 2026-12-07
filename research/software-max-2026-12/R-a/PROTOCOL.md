# R-a PROTOCOL: earliest road-blocking bounds tightened by a maximum spread rate, with a coverage test

Build R-a of the software-max run, 8 Dec 2026. Gap card: RUN/GAPS.md item 2 (R-a); RUN/field/FIELD_ROUTING.md G1.
Written before any R-a number exists on the test fires. This file does not change after the freeze commit; later
changes go to AMENDMENTS.md with the reason.

Everything below is model output on fire timing rebuilt from public observations (RLF). It says nothing about what
anyone should have done or what would have saved anyone.

## 1. Question

Each road cell i has an observed time interval [E_i, U_i] for fire arrival (RLF, PROTOCOL section 5). The robust
leave-by time today blocks every cell at E_i. Many E_i equal the ignition time t0 only because no perimeter saw the
cell unburned. If the fire front never moves faster than v, how much later can the earliest bound be set, how many
windows contradict v, how does the robust leave-by change, and how often is a documented road blocking earlier than
the tightened bound (coverage miss)?

## 2. Method (and one change from the gap card, with the reason)

**Tightening used (one-sided, earliest bound only).** With front speed at most v, the burned area at time t + s lies
inside the burned area at t widened by v s. So if all burned ground at time tau lies inside a known set P, a point at
planar distance d from P cannot burn before tau + d / v. Two known sets are used: the ignition point at t0, and each
timed perimeter of RLF `inputs/perimeters.csv` at its earliest possible observation time t_lower (the time RLF uses
for E):

    E'_i = max( E_i,  t0 + d(cell_i, ignition) / v,  max over perimeters k with t_k < U_i and cell_i outside P_k of
                                                        t_k + d(cell_i, P_k) / v )

d is the planar Euclidean distance (UTM metres) from the nearest point of the 375 m cell square. Along-ground distance
is longer, so planar distance gives the smaller, more cautious tightening. Cells: the RLF bounded road cells (road
cells that intersect the final perimeter, `out/cell_bounds.csv`). Code: `tighten.py`, `perimeter_bound`.

**Why not the card formula.** The card writes E'_i = max(E_i, max_j (E_j - d_ij / v)) from |a_i - a_j| <= d_ij / v.
That inequality says that once one cell burns, every cell within d burns within d / v: a *minimum* spread rate. A
maximum spread rate does not imply it, because fires stall (the unit test `test_sound_on_stalling_fires_and_pairwise
_form_fails` builds a fire whose front never exceeds v and shows the card form placing earliest bounds after the true
arrival). The same holds for the symmetric upper bound U'_i = min(U_i, min_j (U_j + d_ij / v)): it is **not** used.
The card form is still computed per cell and reported as a diagnostic (its contradictions and coverage misses), and
is never used for a leave-by time or a pass mark. The perimeter form above is what the card's plain version says ("a
fire cannot jump faster than its fastest run") and folds in the ignition part of D-b, which the card lists as merged.

**Contradictions.** A cell with E'_i > U_i means the windows and v disagree (or the fire spotted ahead). These are
counted and listed per fire (`out/<fire>/tightened_bounds.csv`, column contradiction), never hidden. For the field run
such a cell is blocked at U_i (fire was observed there by U_i), i.e. blocking second = min(floor(E'_i), U_i).

**Field runs.** For each test fire, the RLF deadline field (vendored engine `wfg_roadlayer.engine`, `core.backward`,
called through `wfgrl.solve.run_one` with the certificate folder in RUN/work/R-a/, never in RLF), 40 km/h, RLF horizon
H, RLF out nodes and community entry nodes, RLF positive-lead rule (lead >= 5 min with a road cell binding, or lost at
start with A >= 5 min):
* run **E40** (recomputed here; baseline) with blocking at E;
* run **Ep40** with blocking at the tightened bound, primary v;
* runs **Ep40_v<v>** for the sweep (no certificates).
Certificates of E40 and Ep40 are checked by the vendored verifier `verify_certificate.py` with the vendored
`checker.py` (hashes checked by `wfgrl.pipeline._verify`). RLF's forward and crop sample checks are not repeated.

## 3. v: fixed before any test fire is touched

**Primary v = 10 km/h (2.78 m/s).** Source: the 10 % wind speed rule of thumb, Cruz and Alexander 2019, Annals of
Forest Science 76:44, doi 10.1007/s13595-019-0829-8 (resolved tonight through OpenAlex: title, authors, year; listed in
RUN/work/A2/refs_checked.md). The title states the rule: forward rate of spread in forests and shrublands is about
10 % of the 10 m open wind speed. Applied to a 10 m open wind of 100 km/h, a deliberately high wind that I choose here
and that is not read from any test fire, it gives 10 km/h. Cross-check: Buckley 1992 (Australian Forestry, doi
10.1080/00049158.1992.10676107, abstract read tonight through OpenAlex) reports a maximum mean forward spread of 3.5 to
4.0 km/h for a forest fire under gale-force winds; 10 km/h is well above it. A larger v gives a smaller tightening, so
the high choice is on the cautious side. No spread rate is taken from Camp, Creek, Palisades or Eaton (Li 2026, which
reports up to 3.7 km/h for the January 2025 Los Angeles fires, is about two test fires and is not used).

No fit-fire or H-dev spread rate was found documented on disk in the time available; this is stated as a limit.

**Sweep (sensitivity, fixed now):** v = 2, 4, 6, 10, 20, 40 km/h. Reported for every metric; no pass mark uses it.

## 4. Data and fires (section 2 check)

* Test fires: Camp 2018, Creek 2020, Palisades 2025, Eaton 2025: public fires in no project split (PROMPT section 2.2),
  the four fires kept by RLF. RLF files read only: `fires/<fire>/inputs/` (fire.json, perimeters.csv and perimeters/,
  points.csv, events.csv), `fires/<fire>/out/` (cell_bounds.csv, timing.json, communities_entry.csv,
  events_placed.csv), `scratch/<fire>/graph.json.gz`.
* Smoke fire (not test data): Lahaina 2023, a public fire in no split, dropped by RLF (its timing failed G1).
  Phase 1 runs the tightening and the field runs on it; no event is scored on it.
* No sealed fire, no fit fire, no H-dev fire is read. Every access is logged in RUN/state/LEDGER.md.

## 5. Metrics

Per test fire and pooled:
1. Cells tightened (E' > E), median gain E' - E (minutes, all cells and tightened cells), cells with E = t0 before and
   after.
2. **Contradictions** E' > U (count, list), and the same for the card form (diagnostic).
3. **Robust leave-by change:** share of reached communities with a positive lead in E40 (recomputed; RLF reports 218
   of 941) and in Ep40; median change L_Ep40 - L_E40 (minutes); count of communities whose leave-by moved later; count
   whose leave-by moved earlier (must be 0).
4. **Certificate rejections** by the vendored verifier in E40 and Ep40.
5. **Coverage miss** on documented ROAD_BLOCKED events (`inputs/events.csv`, type ROAD_BLOCKED, cause_fire = yes,
   with a time, placed on a node by RLF `out/events_placed.csv`, node cell holds a bound): miss if the documented time
   T < E'_cell. The same for E (baseline), the card form and every sweep v. Events whose node cell has no bound (outside
   the final perimeter), unplaced, untimed or not fire-caused are counted by status and not scored.
6. **Source split.** An event *shares a source* with the timing points when its source_id appears among the source_ids
   of the fire's `inputs/points.csv`. Shared-source events are reported separately and never enter the pass mark.

Intervals: pooled shares get a cluster bootstrap by fire (resample the 4 fires with replacement, share = sum of misses
/ sum of events), 10,000 draws, seed 20261208. With 4 fires and one fire holding most events, this interval is coarse;
this is stated.

## 6. Unit tests (tests/test_tighten.py, all pass before the freeze)

* Hand case: one cell 500 m outside a perimeter seen at 3,600 s, v = 1 m/s: E' = 4,100 s by hand; ignoring v (3,600)
  and the wrong sign (3,100) must fail. Ignition-only case. Perimeter seen after U is ignored; E' > U is flagged;
  non-positive or infinite v rejected.
* Simulated stalling fires (front speed at most v, direction-dependent, down to 0.1 v): E' is never after the true
  arrival and does tighten; the wrong sign gives a different field; the card's pairwise form puts some bound after the
  true arrival (must fail); a v four times too small breaks soundness (the check has teeth).
* Tiny road with the vendored engine, 25 random windows: E' >= E (window never widened), blocking second inside
  [E, U], leave-by on E' never earlier than on E and never later than on U.

## 7. Pass mark (fixed now)

**PASS** if all three hold:
* **Coverage:** pooled coverage miss of the tightened bound (primary v) on events that do **not** share a source with
  the timing points is **at most 5 %** (point estimate), with at least 20 such scored events. With fewer than 20 the
  coverage verdict is INCONCLUSIVE.
* **Checker:** **0 certificate rejections** in every E40 and Ep40 run, every verifier process exits 0.
* **Monotone:** 0 communities whose Ep40 leave-by is earlier than its E40 leave-by.

Otherwise **FAIL** (or INCONCLUSIVE when only the event count is short). The 5 % mark and the source split are the gap
card's (RUN/GAPS.md R-a "Test"); no reason was found to change them.

## 8. Sample size

Four fires. ROAD_BLOCKED events by the card's count: Camp 564, Palisades 19, Eaton 23, Creek 2 (608), mostly Camp and
mostly from NIST sources that also give Camp's timing points. The independent scored set will be much smaller and
dominated by one or two fires; events within a fire are not independent. 941 reached communities (RLF).

## 9. Leakage guard

* v fixed in section 3 from literature, before any test-fire number of R-a exists; no test-fire spread rate used.
* What had been seen before this protocol: RLF PROTOCOL.md, RESULTS.md (including 218/941 vs 513/941, the counts of
  cells with E = t0, and the HIT/MISS split by source), RLF code, file headers and the first data row of cell_bounds.csv,
  events.csv and points.csv per fire. No event time was compared with any bound by R-a.
* Events never change v, the distances, the cells or the rules. RLF's hold-out (report points within 500 m and 60 min
  of a scored event removed from timing) stays as RLF applied it.

## 10. What counts as failure

Any of: coverage miss above 5 % on independent events; any certificate rejection or verifier error; any leave-by moved
earlier by tightening; a crash that a single rerun does not fix. A coverage failure is reported as a measure of how
often documented blocking runs ahead of a front-speed bound (spotting), not tuned away (no change of v after results).

## 11. Outputs

`out/<fire>/tightened_bounds.csv`, `out/<fire>/communities.csv`, `out/<fire>/events_coverage.csv`,
`out/<fire>/summary.json`, `out/pooled_test.json`; certificates in RUN/work/R-a/certificates/. Phase 2 adds RESULTS.md,
RESULTS.json (with the freeze hash), one figure, and RUN/work/R-a/numbers.md.
