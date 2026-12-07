# RESULTS F2-Ca: the chain on Camp 2018, and the end-to-end error budget (C-a)

Frozen code: commit 8bdb539b (PROTOCOL.md, f2ca/, tests). One run on 8 Dec 2026, 02:41:43 to 02:42:19 CST:
`PYTHONDONTWRITEBYTECODE=1 python3 -m f2ca.run_all --commit 8bdb539b`. It did not crash and was not rerun. Every
number below comes from RESULTS.json in this folder, which the run wrote (log: RUN/work/F2-Ca/test/run.log). The same
budget is in replay/camp_2018/error_budget.json. Everything here is model output on fire timing rebuilt from public
observations. It judges no one and says nothing about what would have saved anyone.

## Verdict

**FAIL.** The top layer is not the same on all three fires (primary setting: bound U, 10% wind forecast, share of
mean squared margin change).

| fire | communities used | top layer | detection | forecast | blocking rule | departure |
|---|---|---|---|---|---|---|
| Camp 2018 | 394 | blocking rule | 0.019 [0.011, 0.032] | 0.337 [0.197, 0.561] | 0.623 [0.372, 0.779] | 0.021 [0.012, 0.036] |
| Palisades 2025 | 239 | blocking rule | 0.003 [0.002, 0.009] | 0.121 [0.069, 0.336] | 0.868 [0.634, 0.925] | 0.008 [0.004, 0.021] |
| Eaton 2025 | 228 | forecast | 0.014 [0.011, 0.018] | 0.555 [0.419, 0.676] | 0.403 [0.272, 0.550] | 0.028 [0.021, 0.034] |

Shares of the mean squared change in warning margin. Brackets: 95% community bootstrap, 10,000 draws, seed 20261208.
The error samples are held fixed, and there is one fire per row, so no fire bootstrap was possible.

So the error budget is specific to each fire. Two things hold on all three fires. First, the blocking rule and the
forecast together make up at least 0.95 of the share. Second, detection and departure delay each stay at 0.03 or less.
Neither of these was the pass mark.

How firm each top layer is: Camp's blocking rule is top in 0.734 of bootstrap draws, so Camp's own ranking is not firm.
Palisades' blocking rule is top in 0.993 of draws, and Eaton's forecast in 0.833.

## Sizes in minutes (primary setting; RMS of the margin change, then mean absolute change)

| fire | detection | forecast | blocking rule | departure |
|---|---|---|---|---|
| Camp | 59.2 / 59.1 | 248.7 / 197.5 | 338.0 / 151.2 | 62.4 / 50.0 |
| Palisades | 39.8 / 30.5 | 249.8 / 188.5 | 669.2 / 203.9 | 62.4 / 50.0 |
| Eaton | 44.8 / 37.5 | 278.9 / 221.2 | 237.8 / 156.0 | 62.4 / 50.0 |

Reference bar (descriptive only, not ranked, because it uses the fire's own data): the observed-timing time interval. Moving
from bound U to bound E changes leave-by by an RMS of 450.8 min on Camp, 370.6 on Palisades and 642.4 on Eaton.
That is larger than any of the four layers on Camp and Eaton.

## Sensitivity (does not decide the verdict)

- Mean absolute share instead of mean squared share: the forecast is top on Camp and Eaton, and the blocking rule on
  Palisades. That also fails the "same top layer" rule.
- Buffer forecast instead of the wind rule: the same tops as the primary setting (blocking, blocking, forecast).
- Bound E: blocking is top on Camp (130 communities used; 264 have no departure from t0) and on Palisades (183 used).
  Eaton has no community with a departure from t0 under E, so it has no E budget.

## Checks

- My recomputed leave-by matched RLF exactly: Camp 394 of 394 (U) and 130 of 130 (E); Palisades 239 and 183; Eaton
  228 (U). Mismatches: 0.
- The neighbour rule never gave a later leave-by than the contact rule on any node (violations 0, all fires).
- E-a's order-by input matched my L_E and L_U on Camp with 0 mismatches (replay orderby.json).
- Unit tests: 11 pass. They include a synthetic road through the vendored solver, and a wrong variance-only budget
  that picks the wrong layer.

## Chain on Camp (descriptive; details in CHAIN.md)

- Observed detection: GOES FDC first detection 2,095 s after t0 (14:54:55Z). The first polar overpass with a detection
  came 14,040 s after t0 (MODIS Terra). The first FIRMS point in RLF's detections file came 19,800 s after t0 (VIIRS
  S-NPP).
- Warning margin under bound U (leave-by minus 60 min departure minus (GOES detection plus 15 min alert)): median 268.7
  min. The share of communities with a positive margin is 0.967 (394 communities). Model output.
- Documented orders: E-a matched the "All of Paradise" order (16:02Z, A4 from NIST TN 2135) to 192 communities. At a
  60 min delay, the documented time falls inside the order-by time interval for 171 of them and after the whole
  interval for 21 (E-a zones.csv, copied into replay/orders_comparison.json). Model output only.

## Figures

- `fig_error_budget.png`. The layer that moves the warning margin most differs between fires, so the pass mark fails.
  On Camp and Palisades the blocking rule is top; on Eaton the forecast is top. Shares of mean squared change (left)
  and mean absolute change (right), primary setting. Camp 394, Palisades 239, Eaton 228 communities.
- `fig_map_leaveby.png`. Camp leave-by time under bound U for 394 communities (model output, 40 km/h, no congestion).
  None has a departure that is impossible from t0 under U. Paradise's centre has the earliest times. The colour scale
  is cut at the 95th percentile. Grey dots are the road cells with fire timing; the line is the final perimeter.
- `fig_timeline_community.png`. Community 060070022002000 (Paradise town, population 212), chosen by the rule in
  PROTOCOL 7. Fire reaches its entry cell inside a 0 to 5.5 h time interval after t0 (observed timing). Its leave-by
  interval runs from t0, because under bound E it has no departure from t0, to 19,703 s. The order-by interval at a
  60 min delay ends about an hour earlier. The dotted lines are the documented orders naming Paradise from NIST TN 2135. The news timeline row in A4
  (source not opened) is not shown. The GOES
  simulator interval is unchecked.

## Plain version

Which part of the warning chain moves a town's warning time most depends on the fire. On Camp and Palisades it was
how we decide a road is blocked; on Eaton it was the fire forecast. Detection and departure delay mattered least on
all three.

## Limits

- Three of the four layers (detection, forecast, departure) shift every community by the same error, except where
  clipping at t0 applies. Only the blocking rule depends on each fire's roads, so the test is weak (PROTOCOL 10).
- The blocking alternative is one stated rule (the 8 neighbouring 375 m cells). Its size is a choice, not a measured
  error. A milder rule would shrink the blocking bar.
- Detection errors are two values per fire, from F1-Da's simulator, which failed its own check (unchecked). The GOES
  ATBD latency was not used.
- Forecast errors come from F-a, which failed its test. They are capped by its 12 h scoring time interval and pooled across
  issue times and leads.
- The departure sweep (0 to 180 min) is an assumption, not observed delays.
- Fire timing uses the untightened E/U bounds. R-a's tightened earliest bound appears only in the Camp replay, as an
  extra labelled column.
- 3 fires. Mean squared shares weight rare large changes.
- The leakage guard filters the scored fire out of each error source before it checks, so its error branch can never
  fire. It also matches exact fire names only, so a differently spelled name would pass silently. Tonight's names
  match exactly (checked by the verifier).

## Repair round (2026-12-08, after VERIFY.md, reporting only)

- fig_timeline_community.png redrawn with a plotting-only change in f2ca/figures.py: documented orders whose source
  was not opened (the ABC7 news row in A4) are no longer drawn. No other figure was redrawn.
- replay/camp_2018/orders_comparison.json: the ABC7 row is marked "source not opened, not used".
- replay/camp_2018/error_budget.json: added label and description fields (model output, bounds, settings).
- RESULTS.md: "window" replaced by "time interval"; a limit on the leakage guard was added; the timeline caption now
  says which orders are drawn. CHAIN.md: the order count now separates NIST rows from the unopened news row.
- No outcome, number, PROTOCOL.md, test or analysis code changed.
