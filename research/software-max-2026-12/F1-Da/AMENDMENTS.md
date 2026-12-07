# AMENDMENTS F1-Da

## A1 (2026-12-08 02:24 CST, after the freeze 1b32726a, before any result)
The first Phase 2 run crashed while reading RLF/results/communities.csv: L_s_E40 is empty for communities lost at the start in run E.
Fix (f1da/run_all.py, function _L): an empty leave-by is read as t0 (0 s) when lost_at_start is 1, which is RLF PROTOCOL section 1's
own rule ("L is set to t0 for the lead"). No result had been computed or seen. Rerun once, as allowed after a crash.
