# F2-Ca protocol: the whole chain on Camp 2018, and an end-to-end error budget (gap C-a)

Build F2-Ca of the software-max run, 8 Dec 2026 (PROMPT section 8 package F2, merged with gap C-a, RUN/GAPS.md item 5).
Written in Phase 1, before any Camp, Palisades or Eaton number of this build exists. This file does not change after
the orchestrator's freeze commit; later changes go in AMENDMENTS.md with the reason.

Everything this build computes is model output on fire timing rebuilt from public observations. It says nothing that
judges the people who responded, and nothing about what would have saved anyone.

## 1. Questions

1. F2 (descriptive). Carry each layer's time interval forward on one real fire: detection time, fire arrival time per
   road cell, blocked-road time intervals, leave-by time interval per community, order-by time, and a comparison with
   documented order times. Write one JSON or GeoJSON file per layer so a demo screen can show it later.
2. C-a (test). If each layer of the chain is moved by an error of the size seen outside the scored fire, how much does
   the warning margin of each community move, and which layer moves it most? Does the layer that moves it most on
   Camp also move it most on Palisades and on Eaton?

## 2. Data and fires (PROMPT section 2 check)

- Camp 2018 (chain and budget), Palisades 2025 and Eaton 2025 (budget only, for the pass mark). All three are public
  fires in no project split (PROMPT 2.2 names them). None is a NIROPS part b, c or d fire, an H-test fire or a WFIGS
  2021 perimeter without an IRWIN id. Logged in RUN/state/LEDGER.md (02:34).
- Creek 2020: Phase 1 smoke subset only (code check on a fire that is not a C-a test fire). Creek also appears as a
  source fire inside F-a's error sample (section 5), which is allowed: it is not a scored fire here.
- Fire timing: RLF (road-lost-first, git 830a119) `fires/<fire>/out/cell_bounds.csv`: per road cell an observed time
  interval [E, U] for fire arrival, rebuilt from public observations. Untightened. R-a's tightened earliest bound is
  added to the Camp chain as a descriptive column only if R-a/RESULTS.md exists at Phase 2; the budget and the pass
  mark always use the untightened E/U bounds (fixed now so that the test does not depend on R-a).
- Roads and communities: RLF graphs (`scratch/<fire>/graph.json.gz`), communities as in RLF results/communities.csv
  (Camp 394, Palisades 239, Eaton 228 reached communities), entry nodes from RLF.
- Leave-by: recomputed with the vendored engine through F-a's read-only wrapper `fa_core.leave_by` (40 km/h, no
  waiting, out nodes outside the final perimeter widened by 2 km, the RLF frame). Recheck against the RLF values is
  reported (count of mismatches).
- Detection (observed): GOES-16 FDC first detection as recorded in F1-Da RESULTS.json C2 (Camp 2,095 s after t0);
  first FIRMS point in RLF `inputs/detections.csv`; first polar overpass with a detection (F1-Da C1).
- Detection (simulated): F1-Da intervals between its E and U area bounds, labelled **unchecked** (F1-Da verdict FAIL:
  its GOES check and transfer test failed).
- Forecast: F-a's buffer (3.8/5.0 km) and 10% wind rule re-issued on Camp at F-a's own Camp issue times, labelled
  model output (F-a verdict FAIL). Used in the chain only; never used to score Camp in the budget.
- Order-by: E-a's `RUN/work/E-a/orderby_per_community.csv` (read only) when it has rows for the fire; otherwise
  computed here as L minus d over the same sweep (0, 30, 60, 90, 120, 180 min).
- Documented order times: A4's `RUN/work/A4/order_times.csv` and E-a's matching in `E-a/zones.csv` (read only).
- NIST road reports in RLF `inputs/events.csv` are shown as a layer and used for nothing else.

## 3. Chain outputs (F2)

RUN/wildfireguardian/research/software-max-2026-12/replay/camp_2018/, each file under 5 MB:
`detection.json`, `arrival_road_cells.geojson`, `forecast_index.json` (large per-issue files in RUN/work/F2-Ca/),
`blocked_roads.geojson`, `road_reports.geojson`, `leaveby.geojson`, `orderby.json`, `orders_comparison.json`,
`error_budget.json`. Each layer carries its label: observed timing, model output, or unchecked. CHAIN.md names every
stand-in in plain words.

## 4. Warning margin

For community c on fire f, with leave-by time L (seconds after t0; "no departure from t0 on" counts as 0):

    M(c) = L(c) - d0 - (t_det + a)

d0 = 60 min nominal departure delay (a point inside E-a's sweep; an assumption, not an observation); t_det = observed
GOES first detection of the fire (F1-Da C2); a = 15 min alert delay (F1-Da's stated value). Primary timing bound: U
(latest arrival bound). Bound E is secondary. Communities with no departure from t0 under the nominal run are left
out of the budget and counted.

## 5. Error budget (one at a time) and leakage guard

Each layer is moved alone; the other three stay at nominal. Every error sample comes from a source other than the
scored fire's own scoring:

| layer | perturbation | error source |
|---|---|---|
| detection | t_det' = max(t_det + e, 0) | F1-Da GOES check: simulated minus observed first detection, on the fires F1-Da counted, scored fire excluded (for Camp: Palisades +3,725 s, Eaton +3,365 s) |
| forecast | L' = max(L + e, 0) | F-a pairs.csv, reference U: forecast leave-by acted on minus reference leave-by (over_min - lost_min, F-a's capped definitions), every scored pair on the other three of F-a's four fires. Primary forecast: wind10; secondary: buffer |
| blocking rule | L' from the solver under the alternative rule | Stated alternative: a road cell is blocked from the earliest arrival in its own 375 m cell or any of its 8 neighbouring road cells that carry a time (heat and smoke reach one cell). Current rule: cell contact |
| departure | d' = d0 + e | E-a sweep 0, 30, 60, 90, 120, 180 min, so e = -60 to +120 min |

The GOES ATBD latency is not used (not in the checked references tonight).

Statistic per layer k: MS_k = mean over (community, error sample) of (M' - M)^2. Share_k = MS_k / sum over the four
layers. Also reported: RMS in minutes, mean absolute change and its share (secondary), a community bootstrap of the
shares (10,000 draws, seed 20261208; error samples held fixed; there is one scored fire per budget, so no fire
bootstrap), and the share of bootstrap draws in which each layer is top.

Descriptive only, not ranked: the observed-timing window (L under E minus L under U), which uses the scored fire's own
data. It is shown beside the four bars as a reference.

Leakage guard: code refuses (LeakageError) any detection or forecast error sample that contains the scored fire;
unit-tested.

## 6. Pass mark (C-a card, unchanged)

Primary setting: bound U, forecast wind10, statistic share of MS, d0 = 60 min, alert 15 min.

- **PASS** if the top layer on Camp is also the top layer on Palisades and on Eaton.
- **FAIL** if either Palisades or Eaton has a different top layer. Then the budget is fire-specific.
- **NOT RUN** if Palisades or Eaton cannot be computed (crash or missing input); then Camp is reported descriptively
  and the pass mark is stated as not tested.

No other setting decides the verdict. Secondary settings (bound E, buffer forecast, mean absolute share) are reported
as sensitivity only.

## 7. Figures (fixed now)

1. Map: Camp communities coloured by leave-by time under bound U, crosses for no departure from t0, grey road cells
   with fire timing, final perimeter outline.
2. Timeline of one community: the most populous Camp community whose Census place name contains "Paradise" and that
   has a departure from t0 under bound U (ties by lowest comm_id): observed detections, simulated GOES interval
   (unchecked), fire arrival at its entry cell [E, U], leave-by [L_E, L_U], order-by at d0, documented orders naming
   Paradise as dotted lines.
3. Error-budget bars: per fire, stacked shares of MS (left) and of mean absolute change (right), primary setting.

## 8. Baseline

The simple comparison is the evacuation-side view from a drill study: pre-evacuation (departure) time drives the
result (Gwynne et al. 2023, per the C-a card). If departure delay is the top layer here too, the chain adds nothing to
that view; if another layer is top, it does. Equal shares (0.25 each) are the no-information reference.

## 9. Sample size

3 fires for the pass mark (Camp 394, Palisades 239, Eaton 228 communities before exclusions). Error samples:
detection 2 values per fire; forecast every F-a wind10 pair (reference U) on the other three fires (1,389 for Camp,
1,302 for Palisades, 1,482 for Eaton); blocking 1 rule;
departure 6 values.

## 10. What counts as failure, and known weaknesses written now

- Failure of the test: section 6 FAIL. A crash on Camp makes the whole C-a test NOT RUN.
- The test is weak by construction: three of the four layers (detection, forecast, departure) apply shifts that do not
  depend on the community except through clipping at t0, so their size differs between fires only through the
  leave-one-out error samples and the clipping. Only the blocking rule depends on each fire's road network. A PASS
  therefore mainly says that the blocking rule's effect sits on the same side of the other layers on all three fires.
- F-a's errors are capped by its 12 h scoring window; the blocking-rule change is not. MS weights rare large changes.
  The mean absolute share is reported for this reason.
- Two detection samples per fire is very few, and they come from a simulator that failed its own check.
- The departure sweep is an assumption, not observed delays.
- The smoke run on Creek (Phase 1, not test data) ran the full code path. Its numbers were seen. Nothing in this
  protocol was changed because of them; the pass mark is the card's own.
