# The chain on Camp 2018, in plain words

This replay follows the Camp Fire (8 Nov 2018) through every layer of WildfireGuardian. Each layer passes a time
interval to the next one. Files: `research/software-max-2026-12/replay/camp_2018/`, each under 5 MB. Larger files are
in RUN/work/F2-Ca/, and forecast_index.json points to them. Everything is model output on fire timing rebuilt from
public observations. It judges no one and says nothing about what would have saved anyone.

Time zero (t0) is 14:20Z (06:20 local), from NIST. A power line fault at 06:15 would make it 5 min earlier
(detection.json, t0_note).

## 1. Detection (`detection.json`)

- **Observed timing.** GOES-16 first saw the fire 2,095 s after t0 (14:54:55Z; value from F1-Da's check). The first
  polar satellite pass with a detection came at 14,040 s (MODIS Terra). The first VIIRS point in RLF's detections file
  came at 19,800 s.
- **Stand-in: the sensor simulator (F1-Da).** Its time intervals are labelled unchecked, because F1-Da failed its
  GOES check and its transfer test.
- The chain uses the observed GOES time, plus a stated 15 min alert delay.

## 2. Fire arrival at each road cell (`arrival_road_cells.geojson`)

- **Observed timing.** For each 375 m road cell inside the final perimeter, RLF gives a time interval: the earliest
  time (E) and the latest time (U) at which fire could have arrived, given perimeters, satellite points and reports.
  1,551 cells.
- **Stand-in: forecasts (`forecast_index.json`).** These are F-a's 3.8/5.0 km buffer and 10% wind rule, re-issued at
  F-a's 31 Camp issue times. They are labelled model output, and F-a failed its test. They are shown, but nothing
  downstream uses them; the chain uses observed timing.
- **Extra stand-in: R-a tightened earliest bound.** R-a (PASS) raises E where the fire could not have spread that
  fast. It appears only as the column `L_Eprime_Ra_s` in leaveby.geojson (R-a output, read only). The error budget
  does not use it.

## 3. Blocked roads (`blocked_roads.geojson`, `road_reports.geojson`)

- **Rule used (stand-in for real road conditions).** A road cell is blocked from the moment fire reaches it, and it
  stays blocked. Since arrival is a time interval, so is the start of blocking.
- **Stated alternative rule.** A road cell is blocked once fire reaches it or any of its 8 neighbouring road cells.
  This is used only in the error budget.
- **NIST road reports** (551 "road blocked" events) are shown for reference. They score nothing.

## 4. Leave-by per community (`leaveby.geojson`)

- The vendored routing engine finds, for each of 394 Census blocks, the latest departure from its entry road node that
  still reaches safety outside the burned area without entering a blocked road cell. Bounds E and U give a time
  interval [L_E, L_U].
- **Stand-ins:** 40 km/h on every road, no traffic, no waiting, today's road map, and an exit node anywhere outside
  the final perimeter plus 2 km.
- 264 communities have no safe departure from t0 under bound E. Under U, every community has one.
- Warning margin = leave-by minus 60 min departure delay minus (GOES detection plus 15 min alert).

## 5. Order-by (`orderby.json`)

- Order-by = leave-by minus an assumed departure delay of 0, 30, 60, 90, 120 or 180 min. The values come from E-a's
  table, which matched this build's leave-by exactly.
- **Stand-in:** the delays are an assumption sweep, not observed delays.

## 6. Documented orders (`orders_comparison.json`)

- Five Camp order times documented in NIST TN 2135, listed by A4, with E-a's matching to communities. Only "All of
  Paradise" (16:02Z) matched communities (192). A4 also lists a news timeline time (ABC7). Its source was not opened,
  so it is marked "source not opened, not used" and appears in no figure or comparison.
- This is a comparison of model output with a record. It is not a judgement of the people who gave the orders.

## 7. Error budget (`error_budget.json`)

Each layer is moved alone by an error taken from other fires or from a stated choice, and the warning margins are
recomputed. On Camp, the blocking rule moved the margin most, then the forecast. Detection and departure delay
moved it least. Palisades agreed; Eaton did not (forecast top), so the C-a test failed. See RESULTS.md.
