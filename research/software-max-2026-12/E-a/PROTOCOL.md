# E-a protocol: order-by time from the blocked-road leave-by time minus a stated departure delay

Build E-a, WildfireGuardian overnight run, 8 Dec 2026. Written before any test-fire result exists. This file never
changes after the orchestrator's freeze commit; amendments go in AMENDMENTS.md with the reason.

Everything this build computes is model output on replayed fires. It says nothing that judges the people who
responded, and nothing about what would have saved anyone.

## 1. Question

1. Does a departure-delay term change the order-by time by more than the uncertainty that observed fire timing
   already puts on the leave-by time? If not, the delay term is not decision-relevant on these fires.
2. Descriptive: per documented order, where does the documented order time fall relative to the order-by time
   interval, over a sweep of assumed delays?

Definitions (seconds after the fire's t0, as in RLF):

- Leave-by time L: the latest departure from the community's entry node with a route out that enters no blocked road
  cell (RLF PROTOCOL section 1). Two runs: L_E (every road cell blocked at its earliest arrival bound) and L_U (latest
  bound), 40 km/h. L_E <= L_U.
- Order-by time for a delay d: OB(d) = L - d. As a time interval over the E/U bounds: [L_E - d, L_U - d].
- E/U width of a community: W = L_U - L_E. The delay term moves the order-by time by exactly d, so "the delay moves
  order-by by more than the E/U width" means d > W.

What the kill search left open (GAPS.md E-a card, K3: PARTLY CLOSED). The trigger-buffer rule with departure-time
distributions and evacuation-time percentiles exists (Li, Cova and Dennison 2018, doi 10.1007/s10694-018-0771-6).
This build targets the remainder only: an order-by time from a leave-by time set by the last road blocked, and a
comparison with documented order times on several US fires. It does not supply observed delay percentiles; none were
found (section 5).

## 2. Data and fires (PROMPT section 2 check)

- Test fires: camp_2018, palisades_2025, eaton_2025. They are public fires in no project split (PROMPT 2.2 lists
  Camp, Palisades, Eaton). Not NIROPS b/c/d, not H-test, not WFIGS 2021 without IRWIN id. Logged in RUN/state/LEDGER.md.
- Leave-by: RLF results/communities.csv (git 830a119), columns L_s_E40, L_s_U40, lost_at_start_E40/U40, A_s_E40,
  A_s_U40, place; community coordinates from RLF fires/<fire>/inputs/communities.csv; t0 from inputs/fire.json.
  All rows of these three fires are used (RLF's reached communities).
- Documented order times: A4's table RUN/work/A4/order_times.csv only (source and page listed there). No other order
  times are added.
- Excluded fires, fixed now:
  - creek_2020: no documented order time found (A4). Used only as the Phase 1 smoke subset (leave-by recheck and a
    dry run with a synthetic order table). Not test data for E-a.
  - lahaina_2023: not in RLF's kept set and has no leave-by runs on disk. Its three documented rows are a field
    directive (not a formal order) and two subdivision orders (Kulalani, Kelawea Mauka) with no subdivision geometry
    on disk, so all three are unmatched under section 4. Lahaina is therefore not computed, not even descriptively.
  - uiseong_andong_2025: dropped by RLF, descriptive-only fire, outside this build's scope.
  - Kincade 2019 is sealed: no Kincade data is opened; its published numbers are used only as literature anchors.

## 3. Leave-by recheck

RLF numbers are claims until recomputed. In the frozen run, L_E and L_U at 40 km/h are recomputed for every
community of eaton_2025 with the vendored backward search, built exactly as RLF wfgrl.pipeline.solve builds it, but
with run_one(write_certs=False) so nothing is written into RLF. Count of mismatches (exact seconds) is reported.
If more than 1% of compared values differ, every number in RESULTS.md is labelled "leave-by unchecked". RLF values
are used in either case (no switching after seeing results). Phase 1 smoke: the same recheck on creek_2020.

## 4. Matching documented orders to communities (fixed before any margin is computed)

Communities are 2020 Census blocks with a Census place name (RLF field `place`). No order in A4's table is given as
a point or polygon, so no distance tolerance is used. Rules:

1. Place match. An order names a place that is a 2020 Census place: it matches every reached community of that fire
   whose `place` equals that Census place name exactly.
2. Street-side split. An order that names a Census place and one side of a named street matches communities of that
   place on that side. The only case: Eaton East and West Altadena split at Lake Avenue. A community is east if its x
   (UTM 11N) is greater than the x of the "North Lake Avenue" node in the RLF eaton_2025 graph whose northing is
   nearest to the community's northing; west if smaller.
3. Fire-level bound. A documented first evacuation order for the fire gives a lower bound on every community's
   order time on that fire (no community was ordered earlier). It matches all reached communities of the fire, and is
   read only as a bound (section 6). The agency source is primary; a secondary source is reported as sensitivity.
4. Requests are bounds. A row whose order type says "request" is a lower bound on the order time of the communities
   it matches (the order came at or after the request).
5. Unmatched. Orders named by zone numbers, by road-bounded areas, or by places that are not Census places, with no
   geometry on disk, are unmatched. They are listed in unmatched_orders.csv with the reason, and are in no number.
   An order whose source A4 did not open directly is unmatched.
6. A community that matches several orders keeps each match as a separate zone record; no merging.

Applied to A4's table (code: ea_core.MATCH_RULES):

| fire | A4 zone_or_place | UTC | rule |
|---|---|---|---|
| Camp | Pulga | 14:55Z | place "Pulga CDP", request, so a bound |
| Camp | East of Pentz Rd zones 3 8 14 and north of Hwy 70 | 15:45Z | unmatched (zones, no geometry) |
| Camp | All of Paradise | 16:02Z | place "Paradise town", order |
| Camp | Paradise zones 3 2 7 8 13 14 Morgan Ridge Lower Pentz | 16:16Z | unmatched (zones) |
| Camp | Steiffer Rd to town limits zones 2 1 4 5 12 11 | 16:49Z | unmatched (zones) |
| Camp | Paradise (first order east side), ABC7 | 16:03Z | unmatched (source not opened directly) |
| Palisades | Merrimac Rd west to Canyon Blvd south to PCH, LAFD AAR "first evacuation orders" | 20:07Z | fire-level bound (agency) |
| Palisades | first order (fire-level), Jiang 2026 Table A1 | 20:00Z | fire-level bound, sensitivity only (secondary) |
| Palisades | entire Palisades area, IC request | 19:25Z | unmatched (not a Census place; superseded by 20:07Z bound) |
| Eaton | first order (fire-level), Jiang 2026 Table A1 | 03:27Z 8 Jan | fire-level bound |
| Eaton | East Altadena (east of Lake Ave) | 04:00Z 8 Jan | place "Altadena CDP", east of Lake Ave, order |
| Eaton | West Altadena (west of Lake Ave) | 11:25Z 8 Jan | place "Altadena CDP", west of Lake Ave, order |
| Creek, Lahaina, Uiseong-Andong | all rows | | out of scope (section 2) |

The Camp 16:02Z row says the ECC called the sheriff for immediate mandatory evacuations of all of Paradise. It is
treated as an order time (it does not say "request"), as rule 4 reads the order type text.

## 5. Departure delay: a sweep of assumptions

A4 found no published individual departure-delay percentiles in minutes (departure_delay.csv). So the delay is a
sweep fixed now: d = 0, 30, 60, 90, 120, 180 min. Every d is an assumption, not an observation. Anchors read by A4,
for orientation only:

- Camp 2018 survey, n = 397 (Grajdura and Niemeier, NCST report p.32): mean awareness 8:00 AM, mean departure
  9:33 AM; the 93 min gap is a difference of means, not a delay percentile.
- Kincade 2019 GPS (Sun et al. 2024, literature only, sealed fire): block-group median delays after the zone's order
  averaged 2.684 h (161 min) over 135 block groups; a spread of medians, not individual percentiles.

d = 0 is the current system (order-by = leave-by). 60 min is the pass-mark delay given in the gap card.

## 6. Baselines and metric

- B1 (current method): d = 0, order-by = leave-by.
- B2 (fixed buffer): the roadlayer's "immediate" stage, order at fire arrival minus 5 h, as an interval
  [A_E - 5 h, A_U - 5 h] at the entry cell.
- Primary metric (pass mark): share of communities with d > W at d = 60 min, pooled over the three test fires.
  Denominator: communities not lost at the start in run U (for those, both bounds are at t0 and the order-by
  interval is not defined after t0). A community lost at the start in run E only has L_E = 0 (t0).
  Interval: fire-cluster bootstrap (resample fires with replacement, pool their communities), 10,000 draws,
  seed 20261208. With 3 fires this interval is coarse; it is reported, not used for the pass decision.
  Also reported: the share at every d, per fire, and on the place-matched communities only (secondary).
- Descriptive metric per documented order (zone record) and per d: counts of matched communities whose documented
  time T is after the whole order-by interval (T > L_U - d), before it (T < L_E - d) or inside it; for bounds only
  "after" (T_bound > L_U - d, so the real order was after the interval) or "undetermined". Medians over matched
  communities of T - (L_U - d) and T - (L_E - d) in minutes, and of the flip delay (L - T)/60 for L_E and L_U: the
  assumed delay above which order-by falls before T. Same counts for B2.

## 7. Pass mark (fixed now)

PASS if, at d = 60 min, the pooled share of communities with d > W is at least 25%. Otherwise FAIL: the delay term
is not decision-relevant on these fires at 60 min, because the E/U uncertainty of the leave-by time is wider than
the delay for more than 75% of communities. Reason it is kept as the card wrote it: no stated reason to change it was
found before running.

## 8. Sample size

camp_2018 394, palisades_2025 239, eaton_2025 228 reached communities in RLF communities.csv (861 rows; the count of
communities lost at start in run U is not looked at before the frozen run). Documented orders: 12 rows on the three
fires in A4's table (Camp 6, Palisades 3, Eaton 3); by section 4, 4 place records (Pulga, Paradise, East Altadena,
West Altadena; a place with no reached community is reported as unmatched), 2 fire-level bounds and 1 sensitivity
bound; 5 rows unmatched. Clusters: 3 fires.

## 9. Leakage guard

The matching rule, the delay sweep, the pass mark and the baselines are written here before any order-by number on
the test fires exists. Order times come from A4's table only. No test-fire leave-by value or width was read while
writing this file (only place-name counts, to write the matching rule). No Kincade data opened. The frozen code runs
once; a rerun only after a crash, logged.

## 10. What counts as failure

- Pass mark not met (section 7): reported plainly as FAIL, no tuning.
- Leave-by recheck mismatch over 1%: numbers labelled unchecked.
- Unit tests failing at the frozen commit: the run is not done.
- A zone record with no matched community is reported as unmatched, not dropped silently.

## 11. Code and tests

- ea_core.py: order-by rule, classification, matching, pass mark, bootstrap, RLF readers, non-writing leave-by
  recompute.
- run_ea.py: the frozen run (`--out`, `--commit`); `--smoke` and `--dry` are Phase 1 modes on creek_2020 only.
- make_figure.py: the figure.
- tests/test_ea.py: synthetic communities with known order-by intervals; a wrong sign (L + d), a missing delay (L),
  and minutes taken as seconds must fail; pass-mark unit with known widths; classification and flip-delay sign;
  street-side matching; A4 table rule coverage; time conversion; bootstrap; a 3-node synthetic road through the
  vendored backward search whose leave-by must sit just before the blocking and shift exactly with it.
