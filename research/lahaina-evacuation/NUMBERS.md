# NUMBERS

Every number quoted in RESULTS.md, SUMMARY_FOR_UCLA.md, REPORT.md, NETWORK.md and BLOCKING.md comes from a file or a run. The values are collected by `tools/collect_numbers.py` into `runs/numbers.tsv` (one number per line); the line given here is that line, and the source column names the run output it was read from. Clock times quoted in BLOCKING.md come from the cited report pages (BLOCKING.md, REFERENCES_CHECK.md).

## Network (NETWORK.md)

| key | value | runs/numbers.tsv line | from | what it does not show |
|---|---|---|---|---|
| `network.nodes` | 70 | 2 | data/network.json | a count of their model's roads as converted here; says nothing about the real street network |
| `network.edges` | 119 | 3 | data/network.json | a count of their model's roads as converted here; says nothing about the real street network |
| `network.edges.road` | 87 | 4 | data/network.json | a count of their model's roads as converted here; says nothing about the real street network |
| `network.edges.source` | 25 | 5 | data/network.json | a count of their model's roads as converted here; says nothing about the real street network |
| `network.edges.exit` | 7 | 6 | data/network.json | a count of their model's roads as converted here; says nothing about the real street network |
| `network.origins` | 22 | 7 | data/network.json | a count of their model's roads as converted here; says nothing about the real street network |
| `network.D.min_s` | 1 | 8 | data/network.json | free-speed travel time only; no traffic |
| `network.D.max_s` | 141 | 9 | data/network.json | free-speed travel time only; no traffic |

## Step 3 (RESULTS.md)

| key | value | runs/numbers.tsv line | from | what it does not show |
|---|---|---|---|---|
| `step3.early/no_wait.solve_ms_mean` | 0.577 | 10 | runs/step3.json | Python on this Mac, 119 edges; not a scaling law |
| `step3.late/no_wait.solve_ms_mean` | 1.178 | 95 | runs/step3.json | as above |
| `step3.paper/no_wait.solve_ms_mean` | 1.562 | 180 | runs/step3.json | as above |
| `step3.early/no_wait.peak_tracemalloc_kB` | 30.7 | 11 | runs/step3.json | Python heap allocations during one search only |
| `step3.early/no_wait.witness_valid_of` | 40/40 | 14 | runs/step3.json | agreement between independent computations of the same model; not agreement with reality |
| `step3.early/no_wait.exhaustive_agree_of` | 499/499 | 15 | runs/step3.json | agreement between independent computations of the same model; not agreement with reality |
| `step3.late/no_wait.exhaustive_agree_of` | 507/507 | 100 | runs/step3.json | agreement between independent computations of the same model; not agreement with reality |
| `step3.paper/no_wait.exhaustive_agree_of` | 506/506 | 185 | runs/step3.json | agreement between independent computations of the same model; not agreement with reality |
| `exhaustive_full.early.seconds_checked` | 673222 | 266 | runs/exhaustive_full.json | agreement between independent computations of the same model; not agreement with reality |
| `exhaustive_full.early.all_equal` | True | 267 | runs/exhaustive_full.json | agreement between independent computations of the same model; not agreement with reality |
| `exhaustive_full.late.all_equal` | True | 269 | runs/exhaustive_full.json | agreement between independent computations of the same model; not agreement with reality |
| `exhaustive_full.paper.all_equal` | True | 271 | runs/exhaustive_full.json | agreement between independent computations of the same model; not agreement with reality |
| `step3.max_rss_MB_incl_exhaustive` | 413.3 | 265 | runs/step3.json | dominated by the exhaustive search's visited set, not the solver |
| `step3.early/no_wait.origins_with_empty_set` | 2 | 82 | runs/step3.json | model output on a rebuilt timeline; a road no source reports blocked counts as open; not what any person could do |
| `step3.early/no_wait.latest.kale` | 16:19:00 | 43 | runs/step3.json | model output on a rebuilt timeline; a road no source reports blocked counts as open; not what any person could do |
| `step3.early/no_wait.latest.kalena` | 16:18:24 | 46 | runs/step3.json | model output on a rebuilt timeline; a road no source reports blocked counts as open; not what any person could do |
| `step3.early/no_wait.latest.paunau` | 16:18:45 | 67 | runs/step3.json | model output on a rebuilt timeline; a road no source reports blocked counts as open; not what any person could do |
| `step3.early/no_wait.latest.pauoa` | 16:19:17 | 70 | runs/step3.json | model output on a rebuilt timeline; a road no source reports blocked counts as open; not what any person could do |
| `step3.early/no_wait.latest.kuhua` | 16:30:42 | 52 | runs/step3.json | model output on a rebuilt timeline; a road no source reports blocked counts as open; not what any person could do |
| `step3.late/no_wait.latest.kuhua` | 16:32:42 | 137 | runs/step3.json | model output on a rebuilt timeline; a road no source reports blocked counts as open; not what any person could do |
| `step3.early/no_wait.latest.luakini up` | 16:35:48 | 61 | runs/step3.json | model output on a rebuilt timeline; a road no source reports blocked counts as open; not what any person could do |
| `step3.early/no_wait.latest.bypass 0: source -> lahainaluna` | 15:21:57 | 22 | runs/step3.json | model output on a rebuilt timeline; a road no source reports blocked counts as open; not what any person could do |
| `step3.late/no_wait.latest.bypass 0: source -> lahainaluna` | 19:29:56 | 107 | runs/step3.json | model output on a rebuilt timeline; a road no source reports blocked counts as open; not what any person could do |
| `step3.late/no_wait.latest.panaewa` | 18:57:21 | 149 | runs/step3.json | model output on a rebuilt timeline; a road no source reports blocked counts as open; not what any person could do |
| `step3.early/no_wait.latest.hale` | 19:29:30 | 34 | runs/step3.json | model output on a rebuilt timeline; a road no source reports blocked counts as open; not what any person could do |

## Step 4 (RESULTS.md, Figure 3)

| key | value | runs/numbers.tsv line | from | what it does not show |
|---|---|---|---|---|
| `step4.n_solves` | 209 | 272 | runs/step4.json | count of searches |
| `step4.wall_s` | 0.227 | 273 | runs/step4.json | Python on this Mac |
| `step4.early.E17.open+1800.min` | 150.0 | 411 | runs/step4.json | model output on a rebuilt timeline; a road no source reports blocked counts as open; not what any person could do; capped by the 19:30 horizon |
| `step4.early.E17.open+1800.origins` | 5 | 412 | runs/step4.json | model output on a rebuilt timeline; a road no source reports blocked counts as open; not what any person could do |
| `step4.late.E17.open+1800.min` | 172.8 | 600 | runs/step4.json | model output on a rebuilt timeline; a road no source reports blocked counts as open; not what any person could do |
| `step4.early.E08.open+600.min` | 40.0 | 334 | runs/step4.json | model output on a rebuilt timeline; a road no source reports blocked counts as open; not what any person could do |
| `step4.early.E08.open+1800.min` | 46.3 | 336 | runs/step4.json | model output on a rebuilt timeline; a road no source reports blocked counts as open; not what any person could do |
| `step4.early.E11.open+3600.min` | 119.1 | 362 | runs/step4.json | model output on a rebuilt timeline; a road no source reports blocked counts as open; not what any person could do |
| `step4.early.E20.open+3600.min` | 3.4 | 437 | runs/step4.json | model output on a rebuilt timeline; a road no source reports blocked counts as open; not what any person could do |
| `step4.early.E01.open+3600.min` | 0.0 | 279 | runs/step4.json | model output on a rebuilt timeline; a road no source reports blocked counts as open; not what any person could do; depends on Papalaua St being open |
| `step4.early.E17.block-1800.min` | -150.0 | 415 | runs/step4.json | model output on a rebuilt timeline; a road no source reports blocked counts as open; not what any person could do |
| `step4.late.E17.block-1800.min` | -173.9 | 604 | runs/step4.json | model output on a rebuilt timeline; a road no source reports blocked counts as open; not what any person could do |
| `step4.early.E08.block-1800.min` | -120.0 | 340 | runs/step4.json | model output on a rebuilt timeline; a road no source reports blocked counts as open; not what any person could do |
| `step4.early.E09.block-1800.min` | -103.7 | 348 | runs/step4.json | model output on a rebuilt timeline; a road no source reports blocked counts as open; not what any person could do |
| `step4.early.E11.block-1800.min` | -60.0 | 364 | runs/step4.json | model output on a rebuilt timeline; a road no source reports blocked counts as open; not what any person could do |
| `step4.early.E24.reopen-1800.min` | 3.1 | 476 | runs/step4.json | model output on a rebuilt timeline; a road no source reports blocked counts as open; not what any person could do |
| `step4.early.E24.reopen-3600.min` | 33.1 | 479 | runs/step4.json | model output on a rebuilt timeline; a road no source reports blocked counts as open; not what any person could do |
| `step4.early.E14.reopen-3600.min` | 0.0 | 390 | runs/step4.json | model output on a rebuilt timeline; a road no source reports blocked counts as open; not what any person could do; the search has no capacity |

## Time-dependent extension (RESULTS.md Step 5a)

| key | value | runs/numbers.tsv line | from | what it does not show |
|---|---|---|---|---|
| `td_test.networks` | 2500 | 663 | runs/td_random_test.json | random small networks; exactness of the algorithm, not of the travel times |
| `td_test.origins` | 13787 | 664 | runs/td_random_test.json | agreement between independent computations of the same model; not agreement with reality |
| `td_test.seconds_compared` | 631382 | 665 | runs/td_random_test.json | agreement between independent computations of the same model; not agreement with reality |
| `td_test.mismatches` | 0 | 666 | runs/td_random_test.json | agreement between independent computations of the same model; not agreement with reality |
| `td_test.witness_checked` | 237361 | 667 | runs/td_random_test.json | agreement between independent computations of the same model; not agreement with reality |
| `td_test.witness_invalid` | 0 | 668 | runs/td_random_test.json | agreement between independent computations of the same model; not agreement with reality |
| `td_test.multi_interval_sets` | 2315 | 669 | runs/td_random_test.json | how many test sets had gaps (reopenings); exercise of the interval logic |
| `td_test.constant_vs_core_networks` | 500 | 670 | runs/td_random_test.json | agreement between independent computations of the same model; not agreement with reality |
| `td_test.constant_vs_core_mismatch` | 0 | 671 | runs/td_random_test.json | agreement between independent computations of the same model; not agreement with reality |

## Step 5b (RESULTS.md)

| key | value | runs/numbers.tsv line | from | what it does not show |
|---|---|---|---|---|
| `step5b.F1_one_event_shifted.scenarios` | 576 | 673 | runs/step5b.json | scenario count |
| `step5b.F1_one_event_shifted.unchanged` | 294 | 676 | runs/step5b.json | free-speed answer only; the slow model may still differ |
| `step5b.F2_one_extra_road_blocked.scenarios` | 2720 | 678 | runs/step5b.json | scenario count |
| `step5b.F2_one_extra_road_blocked.unchanged` | 1535 | 681 | runs/step5b.json | free-speed answer only; the slow model may still differ |
| `step5b.F3_all_events_jittered.changed` | 5000 | 684 | runs/step5b.json | free-speed answer only |
| `step5b.F1_one_event_shifted.per_minute` | 65925 | 677 | runs/step5b.json | Python on this Mac while four traffic runs shared the CPU |
| `step5b.F2_one_extra_road_blocked.per_minute` | 30665 | 682 | runs/step5b.json | as above |
| `step5b.F3_all_events_jittered.per_minute` | 62480 | 687 | runs/step5b.json | as above |

## Step 5a, their model's travel times (RESULTS.md, Figure 2, SUMMARY_FOR_UCLA.md)

| key | value | runs/numbers.tsv line | from | what it does not show |
|---|---|---|---|---|
| `step5a.lwr_L2_g0.0375.lwr_wall_s` | 1327 | 689 | runs/step5a_all.json | wall time of their model with probes on this Mac, four runs in parallel |
| `step5a.lwr_L2_g0.0375.probe_raw_fifo.probes` | 238840 | 701 | runs/step5a_all.json | count of probe vehicles |
| `step5a.lwr_L2_g0.0375.probe_raw_fifo.violations` | 54 | 698 | runs/step5a_all.json | discretisation of their speed field; not a model output |
| `step5a.lwr_L2_g0.0375.probe_raw_fifo.max_s` | 14.4 | 699 | runs/step5a_all.json | as above |
| `step5a.lwr_L2_g0.0375.probe_raw_fifo.edges` | 7 | 700 | runs/step5a_all.json | as above |
| `step5a.lwr_L2_g0.0375.fifo.edges_adjusted` | 12 | 702 | runs/step5a_all.json | size of the FIFO correction, mostly at network switches |
| `step5a.lwr_L2_g0.0375.fifo.max_adjust_s` | 1701 | 705 | runs/step5a_all.json | as above |
| `step5a.lwr_L2_g0.0375.max_travel_s.kalena` | 5994 | 710 | runs/step5a_all.json | their model, default preferences, gamma 0.0375; time on a source road is queueing for the network; not measured |
| `step5a.lwr_L2_g0.0375.max_travel_s.paunau` | 5933 | 712 | runs/step5a_all.json | as above |
| `step5a.lwr_L2_g0.0375.max_travel_s.kale` | 3926 | 714 | runs/step5a_all.json | as above |
| `step5a.lwr_L2_g0.0375.max_travel_s.front 3: dickenson -> lahainaluna` | 5893 | 716 | runs/step5a_all.json | as above |
| `step5a.lwr_L2_g0.0375.early.origins_compared` | 20 | 724 | runs/step5a_all.json | model output on a rebuilt timeline; a road no source reports blocked counts as open; not what any person could do |
| `step5a.lwr_L2_g0.0375.early.origins_latest_changed` | 18 | 725 | runs/step5a_all.json | model output on a rebuilt timeline; a road no source reports blocked counts as open; not what any person could do; depends on their demand and preference settings |
| `step5a.lwr_L2_g0.0375.early.latest_change_min_s` | -6012 | 726 | runs/step5a_all.json | as above |
| `step5a.lwr_L2_g0.0375.early.latest.kalena` | 14:38:12 | 748 | runs/step5a_all.json | as above |
| `step5a.lwr_L2_g0.0375.early.latest.paunau` | 14:49:34 | 762 | runs/step5a_all.json | as above |
| `step5a.lwr_L2_g0.0375.early.change_s.kuhua` | -900 | 753 | runs/step5a_all.json | as above |
| `step5a.lwr_L2_g0.1.early.change_s.kuhua` | -1998 | 940 | runs/step5a_all.json | as above |
| `step5a.lwr_L2_g0.0375.early.change_s.pauoa` | -1819 | 765 | runs/step5a_all.json | as above |
| `step5a.lwr_L2_g0.1.early.change_s.pauoa` | -2737 | 952 | runs/step5a_all.json | as above |
| `step5a.lwr_L2_g0.0375.early.exhaustive_agree_of` | 64/64 | 723 | runs/step5a_all.json | agreement between independent computations of the same model; not agreement with reality |
| `step5a.lwr_L2_g0.0375.early.free_td_equals_core` | True | 721 | runs/step5a_all.json | agreement between independent computations of the same model; not agreement with reality |
| `exhaustive_full_td.early.seconds_checked` | 673222 | 1437 | runs/exhaustive_full_td.json | agreement between independent computations of the same model; not agreement with reality |
| `exhaustive_full_td.early.all_equal` | True | 1438 | runs/exhaustive_full_td.json | agreement between independent computations of the same model; not agreement with reality |
| `exhaustive_full_td.late.all_equal` | True | 1440 | runs/exhaustive_full_td.json | agreement between independent computations of the same model; not agreement with reality |

## Step 5c, lane reversal (RESULTS.md, SUMMARY_FOR_UCLA.md)

| key | value | runs/numbers.tsv line | from | what it does not show |
|---|---|---|---|---|
| `step5c.free_speed_identical_by_construction` | True | 1441 | runs/step5c.json | a property of the free-speed input, not a finding about lanes |
| `step5c.g0.0375_cars_exited_PM2_4_2lanes` | 2810.7 | 1442 | runs/step5c.json | their counter, default preferences; not their paper's optimised run |
| `step5c.g0.0375_cars_exited_PM2_4_3lanes` | 2986.3 | 1443 | runs/step5c.json | as above |
| `step5c.g0.0375_cars_exited_PM2_4_diff` | 175.6 | 1444 | runs/step5c.json | as above |
| `step5c.g0.1_cars_exited_PM2_4_diff` | 684.9 | 1456 | runs/step5c.json | as above |
| `step5c.g0.0375_hwy30_7_max_travel_s_2lanes` | 2 | 1446 | runs/step5c.json | probe time on the 16 m exit segment only |
| `step5c.g0.0375_early_origins_changed` | 8 | 1448 | runs/step5c.json | model output on a rebuilt timeline; a road no source reports blocked counts as open; not what any person could do |
| `step5c.g0.0375_early_total_measure_change_s` | 1229 | 1449 | runs/step5c.json | model output on a rebuilt timeline; a road no source reports blocked counts as open; not what any person could do |
| `step5c.g0.0375_late_origins_changed` | 8 | 1450 | runs/step5c.json | model output on a rebuilt timeline; a road no source reports blocked counts as open; not what any person could do |
| `step5c.g0.0375_late_total_measure_change_s` | 943 | 1451 | runs/step5c.json | model output on a rebuilt timeline; a road no source reports blocked counts as open; not what any person could do |
| `step5c.g0.1_early_origins_changed` | 13 | 1460 | runs/step5c.json | model output on a rebuilt timeline; a road no source reports blocked counts as open; not what any person could do |
| `step5c.g0.1_early_total_measure_change_s` | 3360 | 1461 | runs/step5c.json | model output on a rebuilt timeline; a road no source reports blocked counts as open; not what any person could do |
