# Numbers ledger (value | file:line | what it does not show)

Paths in build sections are relative to the build folder or RUN/work/<build>/ as written by each build.

## F1-Da (source: /Users/jp/Desktop/wfg-software-max/wildfireguardian/research/software-max-2026-12/F1-Da/numbers.md)
| value | file:line | what it does not show |
|---|---|---|
| C1 4 of 4 fires within one overpass | RESULTS.json:160 | weak test: passes are sparse; FEDS perimeters (camp, creek) remain in the area |
| C2 1 of 3 fires within 30 min (palisades +3725 s, eaton +3365 s) | RESULTS.json:204, 190, 199 | the simulator's area is too slow in the first hour |
| T 19.6 % of grid points within 10 points (MAE 0.179) | RESULTS.json:664-665 | 2 training and 2 test fires only |
| eaton leave-by recomputed: share equal 1.0 (228) | RESULTS.json:19 | only one fire, run U40 |
| GOES positive-margin share 0.949 [0.858, 1.0], unchecked | setups.csv:15 | bound U only; on bound E the ceiling is 0.42 |
| polar D180 positive-margin share 0.492 [0.357, 0.756], unchecked | setups.csv:13 | delivery delay assumed |
| max revisit 120 min for 90% at >=30 min (D 15, A 0.001), unchecked | requirement_curve.csv:46 | bound U, alert 15 min assumed |

## F-a (source: /Users/jp/Desktop/wfg-software-max/work/F-a/numbers.md)
0.987 persistence unsafe share, reference U, 1,931 pairs | wildfireguardian/research/software-max-2026-12/F-a/RESULTS.json:150 | structural (PROTOCOL 6); 4 fires only
0.102 buffer 3.8/5.0 km unsafe share, reference U | wildfireguardian/research/software-max-2026-12/F-a/RESULTS.json:156 | pooled over dependent pairs; Camp-heavy
253.4 buffer mean minutes lost, reference U (cap 149.3) | wildfireguardian/research/software-max-2026-12/F-a/RESULTS.json:202, :207 | FAIL on criterion (b)
-0.769 [-0.868, -0.604] wind10 unsafe minus persistence, reference U | wildfireguardian/research/software-max-2026-12/F-a/RESULTS.json:220-224 | 4-cluster bootstrap, intervals too narrow
189.3 wind10 mean minutes lost, reference U (cap 149.3) | wildfireguardian/research/software-max-2026-12/F-a/RESULTS.json:225, :230 | FAIL on (b); passes both criteria under E (85.7 vs 133.5, wildfireguardian/research/software-max-2026-12/F-a/RESULTS.json:96, :101), 3 fires
1882/1882 reference leave-by values reproduce RLF | wildfireguardian/research/software-max-2026-12/F-a/RESULTS.json:9-10 | checks the code, not the observed timing

## R-a (source: /Users/jp/Desktop/wfg-software-max/work/R-a/numbers.md)
| PASS | R-a/RESULTS.json "verdict" | rests on 42 independent events, 41 from Camp |
| 1 of 42 independent ROAD_BLOCKED records before E' (2.4%) | R-a/RESULTS.json "coverage_independent_Ep" | same miss as under old E; one fire dominates |
| 9 of 215 shared-source records before E' (4.2%) | R-a/RESULTS.json "coverage_shared_Ep" | not independent of timing |
| 0 contradictions E' > U at v = 10 km/h | R-a/RESULTS.json "contradictions_Ep" | 452 at v = 2 km/h; spotting can't be separated |
| 218 -> 179 of 941 positive lead (E40 -> Ep40) | R-a/RESULTS.json "positive" | positive-lead share also moves A; not a caution measure |
| +19.0 min median leave-by change | R-a/RESULTS.json:249 | assumes v = 10 km/h front bound holds |
| 548 -> 14 of 941 lost at start | R-a/RESULTS.json "lost_at_start" | run-E lost-at-start mostly from E = t0 cells |
| 0 certificate rejections (2,899 Ep40 certificates) | R-a/RESULTS.json "certificates" | RLF forward/crop sample checks not repeated |

## E-a (source: /Users/jp/Desktop/wfg-software-max/work/E-a/numbers.md)

| 4.5% (39/861) communities with 60 min delay > leave-by E/U width; FAIL vs 25% | research/software-max-2026-12/E-a/RESULTS.json:29-32 | delay is an assumption; 3 fires only |
| 0.0% to 15.5% fire bootstrap 95% interval of that share | E-a/RESULTS.json:32-35 | 3 clusters, coarse |
| 14.2% share at 180 min delay | E-a/passmark_curve.csv:7 | still assumed delay |
| 0 of 456 Eaton leave-by values differ on recompute | E-a/RESULTS.json:22 | checks reproduction, not the fire timing |
| 264/394 Camp, 56/239 Palisades, 228/228 Eaton lost at start in run E | RUN/work/E-a/posthoc.json:6,12,18 | post hoc; reflects RLF earliest bounds at t0 |
| Paradise order 16:02Z after the whole order-by interval for 21 of 192 at d=60 | E-a/zones.csv:4 | place-level match; model output, judges no one |
| West Altadena 11:25Z after the interval for 41 of 130 at d=60 | E-a/zones.csv:39 | order time from news and arXiv, not an agency page |

## F2-Ca (source: /Users/jp/Desktop/wfg-software-max/wildfireguardian/research/software-max-2026-12/F2-Ca/numbers.md)
FAIL | F2-Ca/RESULTS.json:22 pass_mark | only 3 fires; three of four layers are fire-independent shifts
0.623 [0.372, 0.779] | RESULTS.json budgets.camp_2018.by_bound.U.by_forecast.wind10 blocking share_ms (line 131) | one stated alternative rule, not a measured blocking error
0.337 | RESULTS.json camp_2018 U wind10 forecast share_ms (line 124) | F-a errors capped at 12 h, from a forecast that failed its test
0.868 | RESULTS.json budgets.palisades_2025.by_bound.U.by_forecast.wind10 blocking share_ms | same as above
0.555 [0.419, 0.676] | RESULTS.json budgets.eaton_2025.by_bound.U.by_forecast.wind10 forecast share_ms | same as above
0.734 | RESULTS.json camp_2018 U wind10 top_layer_boot_frequency.blocking | community bootstrap only, error samples fixed
0.967 | RESULTS.json camp_2018 by_bound.U share_margin_positive | model output; observed GOES detection, assumed delays
268.7 min | RESULTS.json camp_2018 by_bound.U margin_median_min | same
0 mismatches of 394 | RESULTS.json camp_2018 leave_by_recheck_vs_rlf | recheck of RLF, not of the fire

## F-b (source: /Users/jp/Desktop/wfg-software-max/work/F-b/numbers.md)
| value | file:line | what it does not show |
|---|---|---|
| shape BMAX 0.2, UHALF 10 m/s | research/software-max-2026-12/F-b/calib.json (shape_choice) | chosen on 9 FIT fires only; weak direction (beta <= 0.2) |
| q_5 directional 8.91 km, radial 9.40 km (alpha 0.1, n = 10 H-dev) | calib.json directional/radial "0.1" "5" | calibration only; not a held-out result |
| H-dev leave-one-fire-out miss at 5 h, alpha 0.2: 0.118 directional, 0.115 radial | calib.json lofo_hdev | development diagnostic on calibration fires, not the test |
| mean held-out per-fire hour miss at 5 h, alpha 0.1, midpoint: 0.000 directional, 0.000 radial (4 fires) | F-b/RESULTS.json primary.mean_miss_dir / mean_miss_rad | 4 fires cannot verify a 10% rate; zone is wide (n = 10 CRC) |
| 5 h area-equivalent radius: 8.91 km directional vs 9.40 km radial | F-b/RESULTS.json primary.median_req_dir_km / req_rad_km | median beta 0.018: near-circular; gain is from the scale, not the wind shape |
| alpha 0.2 mean miss 0.026 (CI 0.003 to 0.066), both zones; Camp 0.086 | F-b/RESULTS.json verdicts."0.2".mid; per_fire."0.2" | crude 4-fire bootstrap; label and knowledge shift vs GOFER |
| separate-fire road cell-hours excluded at 5 h: Camp 83, Creek 13, Palisades 71, Eaton 0 | F-b/RESULTS.json per_fire."0.1" mid|5|far_cells_excluded | bound makes no claim on these |
| kcf-margin 3.8 km miss on test hours: Camp 0.071, Creek 0.003, Palisades 0.011, Eaton 0.000 | F-b/RESULTS.json per_fire."0.1" mid|5|user|miss_hour | descriptive; 3.8 km was calibrated on all 28 GOFER fires |
