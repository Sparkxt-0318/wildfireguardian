# F-a RESULTS: spread forecasts scored by the leave-by error they cause, against persistence

Frozen code: commit de134c0c (PROTOCOL.md, fa_core.py, run_fa.py, make_figure.py, tests). One run on 8 Dec 2026 from
02:17:57 to 02:20:22 CST. It did not crash and was not rerun. Every number below comes from RESULTS.json (written from
summary.json by the run) or from issues.csv. Everything here is model output on fire timing rebuilt from public
observations. It is not what happened to any person.

## Verdict

**FAIL for both forecasts.** Neither the fixed buffer nor the 10% wind rule beats persistence under the committed pass
mark. Each one is much safer than persistence. But under the U reference each gives up more than half the time that
"everyone leave now" gives up, so criterion (b) fails. The wind rule passes both criteria under the E reference only.

The pass mark is the one committed in PROTOCOL.md section 6. It was changed from the card before any result, and the
orchestrator accepted the change. The reason: under this metric persistence loses almost no minutes by construction,
so the card's "no more than 1.5x the minutes lost" would fail any forecast that blocks a new road cell. Under the
card's literal mark both forecasts fail too (card_literal_pass false in RESULTS.json).

## Run facts

- 124 issue times were run: Camp 31, Creek 54, Palisades 30, Eaton 9. None hit the time budget. Solver and forecast
  time was 114 s in total (issues.csv).
- The recomputed reference leave-by matched the RLF table on 1,882 of 1,882 values, with 0 mismatches.
- Scored (community, issue time) pairs: 879 under reference E (no Eaton pairs) and 1,931 under reference U.
- CNN: NOT RUN (PROTOCOL 4.5).

## Numbers (pooled over pairs; bootstrap resamples fires, 10,000 draws, seed 20261208)

| reference | forecast | unsafe share | mean minutes lost | unsafe minus persistence [95% CI] | cap (b) | pass |
|---|---|---|---|---|---|---|
| E (3 fires) | persistence | 0.982 | 6.5 | | | |
| E | buffer 3.8/5.0 km | 0.391 | 138.3 | -0.590 [-0.970, -0.222] | 133.5 | no (b) |
| E | wind10 | 0.562 | 85.7 | -0.420 [-0.742, -0.118] | 133.5 | yes |
| E | leave now | 0 | 267.1 | | | |
| U (4 fires) | persistence | 0.987 | 4.3 | | | |
| U | buffer 3.8/5.0 km | 0.102 | 253.4 | -0.885 [-0.964, -0.803] | 149.3 | no (b) |
| U | wind10 | 0.218 | 189.3 | -0.769 [-0.868, -0.604] | 149.3 | no (b) |
| U | leave now | 0 | 298.6 | | | |

Fire-weighted means (each fire counts once) are close to the pooled ones. Under U they are: buffer 0.099 unsafe and
261.5 min lost; wind10 0.241 unsafe and 186.1 min lost; persistence 0.984 unsafe.

C-b per-fire score (share of scored pairs whose forecast leave-by held, reference U), from RESULTS.json
by_ref.U.per_fire_cb_held_share:
- Camp: persistence 0.022, buffer 0.954, wind10 0.911.
- Creek: persistence 0.042, buffer 0.849, wind10 0.531.
- Palisades: persistence 0.002, buffer 0.803, wind10 0.752.
- Eaton: persistence 0, buffer 1.0, wind10 0.842.

Persistence lost a few minutes on Camp and Creek (pooled 4.3 min under U). This comes from detections in cells outside
the final perimeter, which the reference never blocks. PROTOCOL section 6 named this exception in advance.

## Figure

![unsafe vs lost](fig_unsafe_vs_lost.png)

Caption. Every simple forecast trades unsafe leave-by times for lost minutes, and none sits near the safe, low-cost
corner. Each panel plots, for each fire, unsafe share (x) against mean minutes lost (y): persistence (squares), the
3.8/5.0 km buffer (circles), the 10% wind rule (triangles) and "leave at issue" (diamonds). Persistence is unsafe for
almost every pair. Left panel: reference E, 879 pairs, 3 fires; Camp's buffer point lies under its leave-at-issue
point. Right panel: reference U, 1,931 pairs, 4 fires.

## Plain version

Assuming the fire stops gives a leave-by time that is too late almost every time. A 3.8 km buffer or a 10% wind rule
is far safer, but costs most of the time people had.

## Limits

- 4 fires. With 4 clusters the bootstrap has 35 distinct resamples, and the E tests rest on 3 fires. The intervals are
  too narrow and say nothing about other fires (PROTOCOL 7).
- Persistence's high unsafe share is largely structural (PROTOCOL 6), so criterion (a) is easy to meet. The
  informative result is the time cost.
- The wind is ERA5 at one point, held constant for 12 h. The wind rule's direction floor (0.1) is a stated choice.
  There is no terrain, fuel or spotting.
- Observations are treated as available at their acquisition time, with no delivery delay. This favours every
  forecast.
- The reference is rebuilt from sparse observations. E and U differ a lot, and the wind rule's verdict differs between
  them.
- The road network is today's. Speed is 40 km/h with no congestion. The out nodes are set from the final perimeter
  (the RLF frame).
