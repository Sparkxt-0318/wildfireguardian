# E-a results: order-by time from the blocked-road leave-by time minus an assumed departure delay

Frozen code: commit f567f026 (PROTOCOL.md, ea_core.py, run_ea.py, tests). Run once on 8 Dec 2026, 02:30 CST, with no
crash and no rerun. All numbers here are model output on replayed fires, from files the code wrote. Nothing here
judges the people who responded, and nothing says what would have saved anyone.

## Verdict: FAIL (against the committed pass mark)

The pass mark was: at an assumed delay of 60 min, at least 25% of communities have a delay larger than the E/U width
of their leave-by time (W = L_U - L_E, 40 km/h).

- Pooled share: 39 of 861 communities, 4.5% (fire bootstrap 95% interval 0.0% to 15.5%, 10,000 draws, seed
  20261208, 3 fires). RESULTS.json lines 29 to 32; passmark_curve.csv line 4.
- Per fire at 60 min: Camp 0.5%, Palisades 15.5%, Eaton 0.0% (passmark_curve.csv line 4).
- Communities matched to a place order (Paradise, East and West Altadena): 0 of 400 (RESULTS.json lines 39 to 41).
- Even at 180 min, the pooled share is 14.2% (passmark_curve.csv line 7).

So on these fires the delay term is not decision-relevant at 60 min. The width of the leave-by time from observed
fire timing is larger than the delay for about 95% of communities.

Leave-by recheck: L_E and L_U recomputed for all 228 Eaton communities with the vendored backward search. 0 of 456
values differ from RLF (RESULTS.json line 22). Creek smoke check in Phase 1: 0 of 160.

## Why the width is so large (post hoc, no pass decision)

Many communities have no departure with a route out in run E. RLF's earliest bounds put many road cells at t0, so
L_E = t0 and W = L_U. Communities lost at the start in run E: Camp 264 of 394, Palisades 56 of 239, Eaton 228 of 228.
None is lost at the start in run U. Median W: Camp 329 min, Palisades 180 min, Eaton 527 min. Among the 313
communities with L_E after t0, the share at 60 min is 6.4% (20 of 313). All from RUN/work/E-a/posthoc.json. This
was not in the protocol. It does not change the verdict.

## Where documented order times fall relative to the order-by interval (descriptive)

Order-by interval = [L_E - d, L_U - d]. Counts are matched communities. "After" means the documented time is later
than the whole interval. For a bound, it means the real order, at or after the bound, is later than the whole
interval. From zones.csv (rows with delay_min = 0 and 60, and the B2 rows).

| fire: order (UTC) | kind | n | after at d=0 | after at d=60 | after at d=180 | B2 (A - 5 h): after |
|---|---|---|---|---|---|---|
| Camp: All of Paradise (16:02Z) | order | 192 | 4 | 21 | 48 | 98 |
| Palisades: first orders, LAFD (20:07Z) | bound | 239 | 43 | 50 | 75 | 47 |
| Palisades: first order, Jiang (20:00Z) | bound, sensitivity | 239 | 43 | 43 | 75 | 47 |
| Eaton: first order (03:27Z 8 Jan) | bound | 228 | 4 | 6 | 22 | 27 |
| Eaton: East Altadena (04:00Z 8 Jan) | order | 78 | 2 | 2 | 10 | 16 |
| Eaton: West Altadena (11:25Z 8 Jan) | order | 130 | 40 | 41 | 61 | 81 |

- No matched community had its documented order before the whole order-by interval, at any delay. The rest fall
  inside the interval (orders) or are undetermined (bounds). Because L_E is often t0, "before" is nearly impossible.
- Flip delay: the assumed delay above which order-by falls before the documented time. For Paradise, the median is
  -102 min on the E side and 225 min on the U side (zones.csv line 4). For West Altadena it is -554 and 242 min (line 39), and for East Altadena -109 and 325 min
  (line 32). A negative flip delay means the documented time is already after that bound's leave-by time at d = 0.
- Unmatched: 6 rows on the three fires (zone numbers, a road-bounded area, a request without a Census place, one
  secondary news summary, and Pulga, which has no reached community). Lahaina, Creek and Uiseong-Andong rows are
  out of scope. See unmatched_orders.csv.

## Figure

![](fig_orderby.png)

**Figure 1.** Left: the share of communities whose assumed departure delay is larger than the E/U width of their
leave-by time, pooled (black, grey band = fire bootstrap 95%) and per fire (dashed). Red lines: the pass mark, 25%
at 60 min. At 60 min the pooled share is 4.5%, below the mark (n = 861 communities, 3 fires). Right: for each
documented order or bound, the share of matched communities whose documented time is after the whole order-by
interval, against the assumed delay (n per line in the legend). Model output on replayed fires.

## Plain version

On these three fires, the uncertainty in when roads were blocked is much larger than a one-hour departure delay. So
taking the delay off the leave-by time barely changes which order time the model would show.

## Limits

- The delay is an assumption sweep, not data. No published individual delay percentiles in minutes were found (A4).
- Only 3 fires, so the bootstrap interval is coarse. Matching works at Census-place level, and only 4 orders match
  places. Zone orders on Camp could not be matched because zone geometry is not on disk.
- The width is dominated by RLF's earliest bounds at t0. A tighter earliest bound, such as R-a's, would shrink W and
  could change this verdict. That would need a new protocol.
- Fire-level first orders are lower bounds only. Eaton order times come from an arXiv paper citing CAL FIRE and
  from news coverage, not from an agency page.
- Roads, speed (40 km/h, no congestion) and blocking rules are RLF's. The leave-by time is model output.

Files: PROTOCOL.md, RESULTS.json, passmark_curve.csv, zones.csv, unmatched_orders.csv, communities_orderby.csv,
fig_orderby.png. For F2: RUN/work/E-a/orderby_per_community.csv (order-by at every delay, seconds after t0 and UTC).
