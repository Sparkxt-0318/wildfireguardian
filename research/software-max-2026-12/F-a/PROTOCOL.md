# F-a PROTOCOL: spread forecasts scored by the leave-by error they cause, against persistence

Build F-a of the software-max run, 8 Dec 2026 (gap card F-a in RUN/GAPS.md, with C-b merged in). Written in Phase 1,
before any forecast was scored on a test fire. This file never changes after the orchestrator's freeze commit; later
changes go to AMENDMENTS.md with the reason.

Everything here is model output on fire timing rebuilt from public observations. It is not what happened to any
person, and it says nothing about what anyone should have done.

## 1. Question

At each issue time, a forecast turns the fire seen so far into blocking times for road cells. The exact deadline field
then gives each community a forecast leave-by time. Is that leave-by time later than the leave-by time on the observed
fire (unsafe: the community is told it has more time than the fire allowed), or earlier (minutes lost)? Does any
simple forecast beat persistence (no new burn) on this score?

## 2. Data and fires (section 2 check)

- Test fires: camp_2018, creek_2020, palisades_2025, eaton_2025. All four are public fires in no project split, named
  as allowed in PROMPT.md section 2.2 and used by the road-lost-first study (RLF). None is a NIROPS part b, c or d
  fire, an H-test fire or a sealed WFIGS 2021 perimeter. Logged in RUN/state/LEDGER.md.
- Communities: the 941 reached communities (2020 Census blocks) of RLF/results/communities.csv
  (camp 394, creek 80, palisades 239, eaton 228), with RLF's entry nodes. RLF = /Users/jp/Desktop/wfg-road-lost-first,
  git 830a119, read only.
- Roads: RLF cached graphs (scratch/<fire>/graph.json.gz), 40 km/h on every edge, the RLF out nodes and virtual sink,
  RLF horizon H per fire (out/timing.json H_s). These are the same for every forecast and for the reference.
- Observations a forecast may see: VIIRS 375 m detections in RLF inputs/detections.csv (acquired from t0 to the final
  perimeter time; a detection marks its pixel-centre lattice cell) and timed perimeters in inputs/perimeters.csv (time
  = t_upper_utc; a perimeter marks every 375 m lattice cell it intersects). Report points from investigation reports
  and the final perimeter are not used by any forecast (they were compiled after the fire).
- Wind: ERA5 hourly 10 m wind from the Open-Meteo archive (keyless, models=era5) at each fire's ignition point, stored
  in RUN/cache/F-a/era5_<fire>.json (SHA-256 in RUN/state/logs/F-a.md). Downloaded on the first try for every fire.
- Smoke fire (not test data): lahaina_2023 (public, allowed; RLF dropped it). It has no detections or perimeters on
  disk, so the smoke run used its own cell bounds as stand-in observations (flag --smoke-obs-from-bounds, refused for
  test fires in code). Used only to check that the pipeline runs.

## 3. Issue times and leakage guard

- Grid: tau_k = t_first + 15 min + k x 3 h, k = 0, 1, 2, ..., where t_first is the first detection or perimeter time
  of the fire at or after t0. The 15 min lets the first detection enter the first forecast. Real delivery delays of
  FIRMS and perimeter products are longer; ignoring them favours every forecast equally (a stated limit).
- The grid runs until the latest reference leave-by of any community. An issue time is skipped when no community is
  scored at it under either reference (section 5). This depends only on the reference, never on a forecast.
- No subsampling: all issue times on the grid that score at least one community are run. A wall-clock budget of 40
  min per fire is set in code; if it is hit, the remaining issue times are marked NOT RUN in issues.csv and reported.
  The smoke run and a timing check (one backward pass on the Camp graph with no blocking: 0.2 s for 382 nodes) put the
  whole run far below the 3 h budget.
- Leakage guard (code: fa_core.ObsArchive.before, Snapshot.check). A forecast receives only a Snapshot. The Snapshot
  is built by ObsArchive.before(tau), which keeps records and wind hours with time strictly before tau. Every forecast
  calls Snapshot.burned(), which calls check() and raises LeakageError if any record or wind hour is at or after tau.
  Tests: tests/test_fa.py::test_leakage_guard_rejects_future_records (a record at tau and a future record are
  excluded by before(); a hand-built Snapshot holding them makes every forecast raise).
- Rules and distances below were fixed before any test-fire scoring. The reference (section 5) is not visible to any
  forecast.

## 4. Forecasts

Every forecast blocks the road cells already observed burned before tau at their observation time. They differ only
in new blocking at or after tau, up to a lead of 12 h.

1. persistence: no new burn.
2. buffer (fixed dilation safety buffer): road cells whose centre lies within 3.8 km of the centre of an observed
   burned lattice cell are blocked at tau; cells within 5.0 km are blocked at tau + 5 h. Source: the user's
   kcf-margin result (/Users/jp/wildfireguardian-forecast/research/kcf-margin/RESULTS.md line 3: reach margin 3.8 km
   for 5 h and 5.0 km for 8 h, split conformal over 28 California fires at a 10% miss target; claim confirmed in
   RUN/field/FIELD_FORECAST.md section 6 item 2). Blocking at the start of each validity period is the conservative
   reading.
3. wind10 (10% wind rule): head rate = 0.10 x the mean ERA5 10 m wind speed over the hours in [tau - 3 h, tau)
   (Cruz and Alexander 2019, the 10% wind speed rule of thumb, doi 10.1007/s13595-019-0829-8, checked in
   RUN/work/A2/refs_checked.md). Direction: the vector mean of those hours, held constant over the lead (no future
   wind is used). Rate toward a cell at angle phi from downwind = max(head x cos phi, 0.1 x head) (the 0.1 floor for
   flanks and back is a stated choice, not from the source). Arrival at a road cell = tau + min over observed burned
   cells of distance / rate; cells with arrival beyond tau + 12 h are not blocked.
4. leave_now (reference rule, not a forecast): every community is told to leave at tau. Unsafe share 0 by
   construction; its minutes lost are the time available. Used for the time-cost cap in section 6.
5. CNN: NOT RUN. Checkpoints exist on disk (/Users/jp/wildfireguardian-forecast/forecast/runs/...), but torch is not
   in RUN/.venv and, more decisively, the checkpoints need per-fire input feature stacks (fuels, terrain, weather
   rasters on their own grid) that do not exist for these four fires; building them is beyond tonight. Not attempted.

## 5. Reference and metric

- Reference leave-by: the RLF observed windows give each road cell [E, U] (RLF/fires/<fire>/out/cell_bounds.csv).
  L_E = leave-by with every cell blocked at E; L_U = with every cell blocked at U. Recomputed here with the same
  vendored engine; this reproduces the RLF table exactly (Phase 1 check on creek_2020 and palisades_2025: 160 and 478
  of 160 and 478 values equal; the full check is written to summary.json in Phase 2). No forecast had been scored when
  this check was run. Since L_E <= L_true <= L_U for any arrival inside the windows, results are given for both.
- A community is scored at issue time tau against reference r if tau < L_r <= tau + 12 h (its decision falls inside
  the forecast lead; it is not already lost). The scored set depends only on the reference.
- Forecast leave-by L_f = latest departure with a route out under the forecast blocking (vendored backward search,
  as RLF wfgrl/solve.py run_one, without certificates). If L_f is None or before tau, it is acted on at tau.
- Unsafe: L_f > L_r. Minutes lost: max(0, L_r - L_f) / 60. Also reported: unsafe with 5 min tolerance
  (L_f > L_r + 300 s), minutes of overstatement (capped at tau + 12 h), minutes available (L_r - tau).
- Unsafe share and mean minutes lost are pooled over scored (community, issue time) pairs. Per fire they are also
  given, plus the fire-weighted mean.
- C-b per-fire score: the share of scored pairs of that fire whose forecast leave-by held (L_f <= L_r), per forecast
  and reference.

## 6. Pass mark

The card's mark is "unsafe share lower than persistence with a fire-cluster bootstrap 95% interval excluding 0, at no
more than 1.5x the minutes lost". Stated reason for changing it before running: under this metric persistence loses
no minutes by construction. Persistence blocks only cells already observed burned, at their observation time, which is
never earlier than the reference bounds, so its leave-by is never earlier than the reference (minutes lost 0, except
where a detection falls in a cell outside the final perimeter, which the reference never blocks). Any forecast that
blocks any new road cell would then fail "1.5x of 0". For the same reason persistence is unsafe for almost every scored
pair (any departure after tau that the observed fire cuts off is cut off by a cell blocked after tau, which persistence
never blocks). So criterion (a) alone only asks whether a forecast is ever safe; criterion (b) carries the weight.

Primary pass mark, per forecast (buffer, wind10), for each reference r in {E, U}:
- (a) pooled unsafe share (forecast) minus pooled unsafe share (persistence) < 0, with the fire-cluster bootstrap
  95% percentile interval (10,000 draws, seed 20261208, resampling the 4 fires) entirely below 0; and
- (b) pooled mean minutes lost (forecast) <= 0.5 x pooled mean minutes lost of the leave_now rule on the same pairs
  (the forecast keeps at least half of the time that "everyone leave now" gives up).

A forecast PASSES if (a) and (b) hold under both references. If one reference has no scored pairs, the verdict rests on
the other and says so. The card's literal mark is computed and reported beside it, labelled degenerate.

## 7. Sample size, and what 4 fire clusters can and cannot show

- Sample: 4 fires; up to 941 communities; one scored pair per community per issue time while its reference leave-by is
  within 12 h. The number of pairs is reported per fire and reference.
- Can show: whether the sign of a difference holds in all four fires; the size of the differences on these fires;
  whether a rule is safe here at an acceptable time cost.
- Cannot show: a rate for other fires. The four are large destructive California WUI fires, chosen for data, not at
  random. With 4 clusters there are only 35 distinct bootstrap resamples; an interval excluding 0 means in practice
  that the difference has the same sign in (nearly) every fire, and percentile intervals from so few clusters are too
  narrow. Pairs within a fire are strongly dependent (shared roads, overlapping issue times), so the pair counts
  overstate the information. Pooled numbers are dominated by Camp (394 of 941 communities); per-fire results are
  shown beside every pooled number.

## 8. Compute budget

Under 3 h in total (expected minutes). Per issue time: three backward passes (persistence, buffer, wind10) and the
wind-rule distance computation. No subsampling (section 3). Run in the background with nohup and a log.

## 9. What counts as failure

- A forecast fails if it misses either criterion under either reference. A failed forecast is a result and is reported
  as it is; no rule, distance or rate is tuned after the run.
- The run fails (no verdict) if the reference recomputation differs from the RLF table, if the leakage guard raises
  during the run, or if a crash cannot be fixed without changing a rule (logged; at most a rerun after a crash).

## 10. Limits stated before running

- Detections and perimeters are treated as available at their acquisition time (no delivery delay).
- The out nodes, horizon and graph extent come from the final perimeter (RLF's evaluation frame). Forecasts do not
  see the final perimeter, but the target set is the same for all of them.
- ERA5 at one point (ignition) at about 0.25 degrees resolution; no terrain, fuel or spotting in any rule.
- Present-day road network, 40 km/h, no congestion (RLF limits apply).
- The reference is itself rebuilt from sparse observations; E and U can be far apart (RLF median window widths are in
  hours). Unsafe against U is "later than even the latest-bound leave-by"; against E it is "later than the
  earliest-bound leave-by".

## 11. What was run in Phase 1

Unit tests (synthetic line road with known leave-by; leakage guard; pass mark constructed to pass and to fail; fixed
bootstrap seed). A smoke run on lahaina_2023 with stand-in observations. The reference recomputation check on creek_2020
and palisades_2025. A timing check of one backward pass on the Camp graph with no blocking. No forecast was scored on
any test fire.
