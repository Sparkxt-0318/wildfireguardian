# R-a RESULTS: earliest blocking bounds tightened by a maximum spread rate

Protocol and code frozen at commit `430345ab` (PROTOCOL.md). One run on the four test fires, 8 Dec 2026, about 02:15
to 02:39 CST, no crash and no rerun. Numbers come from `RESULTS.json` (written by `report.py` from the `out/` files of
the frozen `run.py`). Everything here is model output on fire timing rebuilt from public observations. It says nothing
about what anyone should have done.

**Verdict: PASS** against the committed mark (coverage, checker and monotone parts all pass). The coverage part rests
on 42 independent events, 41 of them from one fire (Camp 2018).

## Plain version

If no fire front moves faster than 10 km/h, the earliest time each road can be blocked moves later by a median of
9 to 20 minutes per fire. The robust leave-by time moves later by a median of 19 minutes. On the independent records,
no documented road blocking falls before the tightened bound that did not already fall before the old one.

## Numbers (v = 10 km/h)

| fire | road cells | cells tightened | median E' - E (min) | cells with E = t0, before / after | contradictions E' > U | card form: cells with E'' > U |
|---|---|---|---|---|---|---|
| Camp 2018 | 1,551 | 1,550 | 18.0 | 602 / 1 | 0 | 1,550 |
| Creek 2020 | 1,533 | 1,533 | 9.6 | 24 / 0 | 0 | 1,517 |
| Palisades 2025 | 360 | 359 | 8.8 | 40 / 1 | 0 | 352 |
| Eaton 2025 | 199 | 198 | 19.6 | 197 / 1 | 0 | 196 |

**Coverage miss** (documented ROAD_BLOCKED time T before the bound at the event's road cell):

| events | n | miss, tightened E' | miss, old E | miss, card form E'' |
|---|---|---|---|---|
| not sharing a source with timing points (pass mark) | 42 (Camp 41, Palisades 1) | 1 = 2.4 % (fire bootstrap 0.0 % to 2.4 %; only the 2 fires with events are resampled) | 1 = 2.4 % | 42 = 100 % |
| sharing a source (reported separately) | 215 (Camp 209, Creek 2, Eaton 4) | 9 = 4.2 % (fire bootstrap 0 % to 50 %; only the 3 fires with events are resampled) | 9 = 4.2 % | 215 = 100 % |

Misses that the tightening added: 0. All 10 misses under E' were already misses under the old E.

**Robust leave-by** (run Ep40 vs run E40, 40 km/h, 941 reached communities):
* Pooled median change in leave-by: +19.0 min (per fire: Camp +80.8, Creek +19.1, Palisades +4.9, Eaton +15.9).
  0 communities moved earlier (monotone check passes).
* Lost at the start: 548 of 941 in E40, 14 of 941 in Ep40.
* Share with a positive lead: 218 of 941 = 23.2 % in E40 (RLF's number, recomputed here exactly), 179 of 941 = 19.0 %
  in Ep40. Fire bootstrap 95 % intervals (resampling the 4 fires): 7.2 % to 43.9 % and 8.0 % to 30.4 %. Per fire: Camp 78 to 80, Creek 51 to
  28, Palisades 89 to 69, Eaton 0 to 2.
* Certificates: E40 and Ep40 each 638 (Camp), 159 (Creek), 747 (Palisades), 1,355 (Eaton); all pass the vendored
  verifier, 0 rejections.

**Sweep of v (sensitivity, no pass mark):**

| v (km/h) | 2 | 4 | 6 | 10 | 20 | 40 |
|---|---|---|---|---|---|---|
| contradictions (4 fires) | 452 | 43 | 24 | 0 | 0 | 0 |
| independent misses of 42 | 36 | 14 | 1 | 1 | 1 | 1 |
| shared-source misses of 215 | 157 | 56 | 12 | 9 | 9 | 9 |
| positive lead, of 941 | 372 | 274 | 207 | 179 | 166 | 202 |

The bound holds the records from about 6 km/h up; at 4 km/h and below it fails badly. This is a measure of how fast
the documented blockings ran ahead of the perimeters. It is not a fitted v; v stayed at 10 km/h.

## Figure

![figure](figure_ra.png)

*Left: Camp 2018 road cells (n = 1,551), coloured by how much later the earliest blocking bound becomes (E' - E,
minutes) with v = 10 km/h; dots are the 250 scored ROAD_BLOCKED records, red where the record is before E' (9). Right: share of
reached communities with a positive lead, run E40 vs Ep40, per fire and pooled (n = 941). Finding: the tightening moves
the earliest bound later in almost every cell and adds no miss (the 9 red records were already before the old E); the
positive-lead share falls from 23.2 % to 19.0 % because the community's own arrival time moves later too.*

## What the numbers mean

* The tightening is large because most earliest bounds were the ignition time: 863 of 3,643 cells had E = t0, and 3 do
  after. In run E those cells block at ignition, so 548 communities had no route at t0. With a 10 km/h front most of
  them get a route.
* The 218-of-941 share **fell** to 179, it did not rise. The positive-lead rule compares the leave-by time L with the
  fire's arrival at the community's own cell A, and tightening moves A later too. In Creek and Palisades A moved later
  by more than L did, so leads shrank below 5 min. The leave-by time itself only moved later. The positive-lead share
  is therefore not a measure of how cautious the bound is; the leave-by change and the lost-at-start count are.
* The card's two-cell form (E''_i = max_j (E_j - d_ij / v)) contradicts the time intervals in almost every cell and misses
  every record. This is what the unit test predicted: that form assumes a minimum spread rate.

## Limits

* **Spot fires break the bound by construction.** The bound assumes all burned ground at time t lies inside the
  observed perimeter (or at the ignition point at t0). An ember that starts a fire ahead of the perimeter violates
  that. At v = 10 km/h there are 0 contradictions, and the tightening caused 0 misses. The 10 misses (1 independent,
  9 shared-source) are records before a perimeter that did not cover the cell. They could be spotting ahead of the
  perimeter, a perimeter drawn incompletely, or a time or place error. The data cannot tell these apart, so at most 9
  records could be spotting: the one independent miss (Camp N2501) is about 65 h (3,900 min) before E, which points
  to a place or record mismatch rather than spotting. At v of 4 km/h and below, the 43 to 452 contradictions and the jump in misses are where
  spotting or fast runs would show.
* **Ignition term.** E' uses t0 + d / v from the ignition point. This assumes t0 is not after the true ignition and
  that the origin point is right. t0 is a report time. The ignition term sets the bound for 601 of 1,551 cells at
  Camp, 24 of 1,533 at Creek, 39 of 360 at Palisades and 196 of 199 at Eaton (`tightened_bounds.csv`, Eprime_src).
  Camp may have ignited minutes before t0: its fire.json notes a power-line interruption at 06:15, 5 min before t0.
  Palisades has two agency origin points about 0.7 km apart (about 4 min at 10 km/h). A fully cautious version
  would use the earliest plausible ignition time and widen by the origin uncertainty; it was not run.
* **Independence is partial.** The split follows the committed source_id rule. All 41 Camp "independent" events
  are from S05, and 31 of them cite NIST source numbers that also stand behind the S03 timing points (verifier
  count, VERIFY.md). So "independent" means a different source_id, not a separate observation stream. The miss
  count on the 11 strictly independent records (10 Camp, 1 Palisades) is not computed by R-a: the output files do
  not carry the NIST source number. Timing points set U, while the test compares records with the earliest bound,
  which limits the effect of this overlap.
* One fire dominates the pass mark (41 of 42 independent events are from Camp). The
  fire bootstrap interval is not informative with two contributing fires. Creek and Eaton have no independent event.
* v = 10 km/h comes from the 10 % wind speed rule (Cruz and Alexander 2019) applied to a 100 km/h wind that I chose.
  It is not a measured maximum for these fuels. No fit-fire or H-dev spread rate was used.
* Distances are flat (UTM), from the cell square; terrain is ignored. Perimeters are trusted to hold all burned
  ground at their earliest possible observation time.
* The forward and crop sample checks of RLF were not repeated; only the vendored verifier was run on every certificate.
* Only the earliest bound is tightened. The latest bound U is not, because that needs a minimum spread rate.
* RLF's certificate counts include event nodes; R-a used community origins only, so the counts differ from RLF.

## Files

`RESULTS.json`; `out/<fire>/{tightened_bounds.csv, communities.csv, events_coverage.csv, summary.json}`;
`out/pooled_test.json`; `figure_ra.png`; certificates in RUN/work/R-a/certificates/; run log RUN/work/R-a/test.log.
`report.py` and `figure.py` were added after the freeze for reporting only (AMENDMENTS.md).

## Repair round (8 Dec 2026, reporting only)

After VERIFY.md (PASS WITH NOTES). No code, number, outcome or PROTOCOL.md changed. Edits: (1) limits now state the
ignition-term assumptions and the cells it sets per fire, with Camp's possible earlier ignition; (2) limits state
that independence is partial (31 of 41 Camp records share NIST source numbers with timing points) and that the miss
count on strictly independent records is not computed; (3) Creek 2020 is a fit fire (allowed), not a fire in no
split (see below); (4) Buckley 1992 resolved through OpenAlex and added to RUN/work/R-a/refs_checked.md; (5) Camp
leave-by change rounded as in RESULTS.json (+80.8); bootstrap note that fires with no events in a group are not
resampled; "windows" changed to "time intervals"; figure caption states the finding; the independent miss
(N2501) taken out of the possible-spotting count.

**Fire label.** Creek 2020 is a US fit fire in RUN/work/A0/ACCESS_SUMMARY.md (allowed, full use). PROTOCOL.md
section 4 and the ledger call it a fire in no project split; that label is wrong. Its use is allowed and no v or
other parameter was taken from it.
