# Experiment decisions | 21 December 2026

Base f59c700. Local source revisions 74542ce (traffic) and f9d5261 (FC1). Only the two opt-in checks in this directory are carried forward. Source revisions identify separate local experiments. The frozen results retain their original meaning.

## Keep the shared entry constraint for research

Uiseong–Andong, 24 March 2025, 18:00 KST. One reconstructed hour, 120-second destination stay, 43,826 directed roads. Across 31 separately solved destination groups, 252 eligible assignments from 85 origins yielded only 48 admissions at individual latest starts. The median minimum advance for full admission was 5 seconds, maximum 23. Of 31 groups, 27 required earlier starts. Destination 7176 admitted 2, 26 and 28 of 28 at advances of 0, 22 and 23 seconds. Doubling assumed throughput reduced the median to 2 seconds and the hardest case to 12. These are modeled scheduling sensitivities.

The expanded and path-based solvers agreed on 219 paired objectives. The replay also checks 657 capacity variants. Four alternating host batches of 219 problems gave median wall times of 9.72 versus 18.77 seconds and peak memory around 93 versus 203 MiB respectively. The path method also decomposes paths. Treat these as workload-specific host measurements. A smaller formulation did not buy speed here. Avoid the memory-heavy object per state implementation and capped naive depth-first enumeration.

In 23 of 27 groups, neither upstream nor final-road relaxation alone reduced the minimum. All 88 recovered road starts were too late for the required stay. Of 11,594 one-second perturbations, six lost one admission and three gained one. All three gains involved road 27617. Recheck feeder timing before expanding the solver to arbitrary reopening schedules. These sensitivity counts come from the original study, outside the packaged replay.

## Keep the clearance checker separate from passenger counts

The seven Exp13 summaries cover 21 paired comparisons. Hybrid credited 10,224 passengers versus 7,461 for greedy (+37.0%). All 21 lack the trip histories needed to decide clearance. The compatible difference spans −7,461 to +10,224. This is a logical range, not a confidence interval.

Separate diagnostic simulations contained 249 trips. Under the simulator's fire-field convention the following passenger counts were obtained.

| Case | Credited | Clear under convention | Ambiguous |
|---|---:|---:|---:|
| Camp hybrid |632|632|0|
| Camp greedy |439|352|87|
| Uiseong hybrid |417|417|0|
| Uiseong greedy |370|370|0|

Requiring affirmative fire coverage leaves all four unresolved. Never backfill the archive with these reruns. Record support, piece timings and road geometry in future runs. Geometry discrepancies changed 50 Uljin and 11 Gangneung entry deadlines. Resolve the geometry source before changing maps. The restricted encoder recovered 96 synthetic label vectors using 164 of 1,056 internal timestamps. This result applies to those synthetic inputs.

## Reject traffic predictors pending independent observations

California geometry study, 20 December. Three fires, 64 detector-fire pairs, 9,216 five-minute speed observations. Speed RMSE in km/h was 13.70 for ordinary traffic, 26.38 for existing A3, 18.19 for lanes only, 22.46 for ramps only and 19.90 combined. Combined improved Silverado but worsened both US-101 cases. Seven of 20 apparent A3 detections had zero temporal overlap. Only 1 of 31 events for A3 and 2 of 31 combined met the study's 30-minute pre-onset timing criterion. The downstream cue gained six detections (96 vs 90 of 169) at 70 additional false alarms (181 vs 111). Preserve event timing in evaluation. Obtain independent upstream demand, measured ramp flows and unused corridors before retuning.

## Reject the calibrated ember replacement

Australian mapped gaps, 20 December. Across 105 later source records and 1,790 positive gaps, chronological and region-excluded Wasserstein distances in metres were 190.01 and 229.89 for thermal edge, 327.88 and 327.88 for new physics, and 298.87 and 319.56 after calibration. Lower is better. Removing survival improved the model but did not justify replacement. The observations measure mapped gaps. Obtain time-resolved source geometry and local winds before inferring trajectories.

The last two studies are prior experiment logs only. Their implementations and raw observations are excluded.
