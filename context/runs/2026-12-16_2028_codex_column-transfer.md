# Run Record: Atmospheric evidence, spot-fire distance limits and an adaptive front forecast

- **Date/Time (KST):** 2026-12-16 20:28
- **Agent & Model:** codex (GPT-6)
- **Commit(s):** 72e25b5, 309e6da, f95b83e, fb6a977, e3c4f78, 86e92b8, af95f7c, 6e7e785, abc5b66, e5fd6b0, 68e0759, f97787c on research/continuation-and-spotting-2026-12-13
- **Status:** exploratory

## 1. Goal

Test generalizable distance correction, condition a probabilistic spread model on observed environmental conditions before issuing the next map, and recheck the earlier adaptive full-journey router including interruptions. Preserve existing releases, controls, missing-data behavior and production defaults.

## 2. What Was Tried & Audited Results

- Joint temperature, moisture and wind evidence available for 248/251 sources at each lag. Independent scanners matched 3,394 profile headers, 502 feature rows, 219,618 decoded satellite slots and 1,764 explicitly unavailable slots. The sky grid and thermal observations can share sensor errors.
- On the repeated July 2012 and geographic exclusion splits, 146 earlier sources precede 105 later records with 1,790 positive gaps. Joint atmospheric correction for 500 m and 1 km exceedances gave mark-weighted W₁ 183.856 and 213.949 m, versus 190.006 and 229.895 m. Gains were 6.15 and 15.95 m with paired 95% season intervals [−15.42,31.89] and [−3.72,24.69]. Wins 52 and 65 of 105, descriptive Wilson 95% [40.1%,58.9%] and [52.4%,70.6%]. Excluding the target region, estimated tail probability beyond 1 km was 8.54% versus 5.79% for thermal and 8.72% observed. This measures mapped distances, not individual ember flights.
- The full-rank model scored 204.482 and 217.485 m. Independent reconstructions matched 2,520 band and 3,990 transport rows, 682 omissions, 3,655,680 rank atoms. Dyadic arithmetic certified 420 best-in-hindsight mixture brackets. Holding eight conditional shapes fixed already forces ≥53.316 and ≥86.769 m. With arbitrary shape recalibration within the tested weather and visibility classes and fourfold W₁ sensitivity, exact checks on 36 fractional matching witnesses prove ≥68.836 and ≥67.505 m. These are restricted finite-sample results.
- All 35 hourly files and 9,277 issues retained, including paired clocks. The three-state switch uses recent approach relative to the grid gap, before the next outcome. The isolated motion correction lowered raw Brier 43.25% and 17.66% versus c651 on the two Korean neural comparisons, or 4.44% and 0.81% versus the previous front update. Independent distance-transform and linear algebra checks verified 8,536,830 distances and 2,845,610 explicit forecasts. In a literal 1% Korean review budget, +86 mapped entries across 57,607 reviews, +2.93 percentage points mean recall [1.06,4.79]. At the inherited probability cutoff budget, −0.37 points. Scope and workload matter.
- A sequential mixture lowered mean Brier versus the previous front update by 0.400% in California, 1.889% in Korea and 0.533% in Portugal, with intervals [0.153,0.678], [0.568,3.248] and [−0.228,1.423] percent. Spain's two views gave −0.017% and +0.827%. Every state-by-file regret bound passed (105/105). Total squared-loss gap 144.48 versus original 248.78 and tighter 165.62 bounds. No universal improvement claim.
- 357 experimental head-fire updates on 95 grass plots. Time-guarded wind correction scored 8.926 vs 8.837 m CRPS. The elapsed-time control scored 8.536 m (+3.40%, day interval −0.84 to +8.62%). This is a different physical quantity from spotting.
- 36 tests plus 11 subtests in the new module, 21 adaptive/continuation regression tests, full post-stop verification across 858,000 modeled decisions, both exposure extrema and 1,244/1,244 archived certificates. Earlier timing arithmetic rechecked. No retiming. Clean extraction replay matched 70 array hashes, 348 sequence rows and 36 Korean comparisons. Original map inputs, loaders and evidence are shared, independent implementations cover specified numerical checks only.

## 3. What Failed / Was Rejected (Preserve Dead Ends!)

Do not select favorable spellings of the test. Both 50 m panels failed. Shifted weather won the calendar test. Satellite conditioning lost to its disabled control. Earlier wording of a 12 h lead conflated a time conversion and a forecast lead. The actual lead is one nominal hour. Reject operational availability of the reprocessed masks. Two exact-vote control ties were normalized incorrectly for lower selection, corrected and resealed before scoring. Primary arrays stayed identical. None of the trajectory-switch tests passed the full advance criterion. The benefit of separate weights versus a single global weight is inconclusive. Adaptive routing retained 446 immediate alternative proposals in the earlier replay but only eight after a one-second pause under recorded permissions. Larger changes and chronological edits were slower than shared recomputation. No new routing recommendation.

## 4. Files Created / Modified

- [Study and reproduction](/Users/jp/.codex/worktrees/wfg-continuation-20261213/wfg-exp-coupled-defense/research/column_transfer/README.md), [locked case tables](/Users/jp/.codex/worktrees/wfg-continuation-20261213/wfg-exp-coupled-defense/research/column_transfer/bands/study/summary.csv), [exact stability checks](/Users/jp/.codex/worktrees/wfg-continuation-20261213/wfg-exp-coupled-defense/research/column_transfer/stability_audit/README.md), [switch proof](/Users/jp/.codex/worktrees/wfg-continuation-20261213/wfg-exp-coupled-defense/research/column_transfer/mixture_audit/README.md), [route regression](/Users/jp/.codex/worktrees/wfg-continuation-20261213/wfg-exp-coupled-defense/research/column_transfer/checks/router.txt).
- [Local offline copy](/Users/jp/Documents/Codex/2026-09-24/fu/outputs/wfg_column_20261216/WildfireGuardian-column-transfer.zip). Full archive scratch remains under /Users/jp/Documents/Codex/2026-09-24/fu/outputs/wfg_column_20261216. Code and receipts are isolated in /Users/jp/.codex/worktrees/wfg-continuation-20261213/wfg-exp-coupled-defense. Prior artifacts remain intact.
- Canonical context, ideas log and this new record indexed in both trees. The December 13 graph did not cover this new study. Direct source reads, numerical checks and executable comparisons supply the evidence.

## 5. Open Questions & Recommended Next Step

Before another distance fit, recover earlier source perimeter, fire intensity and coverage with verified issue times and independently observed later spot locations. Separately freeze and test motion, shared and conditional blends on unexposed fires with delays. Keep the human review boundary and the opt-in post-stop checks. No operational, mortality, agency or international validation claim.
