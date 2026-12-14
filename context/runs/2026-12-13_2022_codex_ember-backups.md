# Run Record: Ember source bias, local specialists, incremental repair and usable backups

- **Date/Time (KST):** 2026-12-13 20:22
- **Agent & Model:** codex (GPT-6)
- **Commit(s):** c6dd9f4 on research/spotting-and-routing-2026-12-13, based on f806acb
- **Status:** exploratory

## 1. Goal
Test one mechanism per track in isolation, with shared spot ignitions for the two backup studies. The single-traveler timing model and local specialist tests remain separate. No promotion to the coupled planner.

## 2. What Was Tried & Audited Results
- Dividing an identical simulated road into more segments changed an existing 100 m proximity detector in 1,448/4,096 matched scenarios (35.35%, Wilson 95% 33.90–36.83%). With a road-independent line source, 0/4,096 changed (95% 0–0.094%). At a forced late launch the old time cap could backdate ignition. In 12 reloaded Experiment II snapshots the latest possible uncapped time was bounded by 4,784 s versus a 28,500 s cap. The Korean loader used the local clipped fallback. This checks a reconstruction, not original input identity.
- Single-traveler leave-by updates matched 1,111,880 Paradise and 243,012 Lahaina node-state labels under synthetic revisions, including restorations. Independent synchronous path calculations and forward tiny-graph checks passed. Local p50 full vs repair was 7.090 vs 0.316 ms and 1.455 vs 0.149 ms, respectively. Paradise local time ratio 19.81× by sums, 5.60× including initialization and all updates excluding common prep. Peak traced memory increased 1.95 to 7.33 MiB.
- GOFER 9 FIT and 10 H-dev. Independent fit/gradient/score checks. One-hour mean Brier 0.07238660 specialist, 0.07244364 pooled, 0.07238424 shuffled. 8/10 wins vs pooled, Wilson 49.0–94.3%. Paired fire resampling gain −0.00001443 to +0.00011884. Coverage 18,085/35,739 versus 29,029 after retaining older areas in a post hoc check, with 15.26× candidate work. No sealed data.
- Constructed forks with 120 s lag, 108 layouts × 8,192 test seeds. Report-aware ranking gained 1,474 completions and 598 contacts vs marginal. Transfer to mapped roads with synthetic spot starts, 88/147 origins retained, 269 alternative paths, 4 orientations × 4,096 test seeds. Report-aware vs marginal gained 5,008 completions out of 1,441,792 evaluations (0.347 pp, paired seed 95% interval 0.334–0.360), 44,444 fewer contacts, 39,436 more abstentions. Joint ranking gained 4,954 completions with 2,494 fewer contacts than report-aware. Independent path and event replay verified 5,632 rows, all paired transitions and intervals. Repeated seeds and locations preclude independent-incident inference.
- Clean archive verified all 20 unit tests, scores, reference labels, timing arithmetic, 12 clock bounds, and rejection of 3 altered summaries. No new coupled certificates were issued, and no fleet, operational, or agency conclusions follow.

## 3. What Failed / Was Rejected (Preserve Dead Ends!)
- The one-hour gate failed against shuffled specialists. More eligible cells did not imply better probability estimates. No kernel comparison was possible with these inputs.
- Lahaina broad-change switch beat ordinary repair only with artificial total blocking and recovery. Avoid promoting the threshold. Missing arrival cells impose no deadline in this specific speed test.
- Contact and noncompletion objectives can move in opposite directions. Abstaining has unknown consequences. For an origin fork, prioritizing immediate contact instead moved 91 abstentions to contacts per policy at 120 s with no differential effect.
- Clean-copy test initially omitted verify_coupled_certificate.py imported by the legacy generator. Included the dependency and repeated in a fresh archive.

## 4. Files Created / Modified
- Isolated research only at /Users/jp/.codex/worktrees/wfg-four-20261213/wfg-exp-coupled-defense/research/ember_routes/ (README.md, verify_all.py, verification.txt, four study directories with code, protocols and results).
- Review archive at /Users/jp/Documents/Codex/2026-09-24/fu/outputs/wfg_20261213_ember_routes/WildfireGuardian_ember_routes.zip. Local branch only. The active shared worktree receives the context log, ideas and index. Earlier records and other agents' files remain intact.
- No change to src/, scripts/, data_cache/, results/, manuscript or the frozen experiments. The active repository graph was unindexed, so code claims used direct source inspection and executable checks.

## 5. Open Questions & Recommended Next Step
Hold paths and ignitions fixed and vary only report timing relative to candidate forks on a separate graph. Compare joint failure ranking with a multi-fork policy. Require more completion without more modeled contact and account for what happens after abstention. Calibrate physical inputs separately before attaching field meaning. Do not optimize against sealed cases.
