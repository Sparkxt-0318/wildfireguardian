# F2-Ca numbers (value | file:key | what it does not show)
FAIL | F2-Ca/RESULTS.json:22 pass_mark | only 3 fires; three of four layers are fire-independent shifts
0.623 [0.372, 0.779] | RESULTS.json budgets.camp_2018.by_bound.U.by_forecast.wind10 blocking share_ms (line 131) | one stated alternative rule, not a measured blocking error
0.337 | RESULTS.json camp_2018 U wind10 forecast share_ms (line 124) | F-a errors capped at 12 h, from a forecast that failed its test
0.868 | RESULTS.json budgets.palisades_2025.by_bound.U.by_forecast.wind10 blocking share_ms | same as above
0.555 [0.419, 0.676] | RESULTS.json budgets.eaton_2025.by_bound.U.by_forecast.wind10 forecast share_ms | same as above
0.734 | RESULTS.json camp_2018 U wind10 top_layer_boot_frequency.blocking | community bootstrap only, error samples fixed
0.967 | RESULTS.json camp_2018 by_bound.U share_margin_positive | model output; observed GOES detection, assumed delays
268.7 min | RESULTS.json camp_2018 by_bound.U margin_median_min | same
0 mismatches of 394 | RESULTS.json camp_2018 leave_by_recheck_vs_rlf | recheck of RLF, not of the fire
