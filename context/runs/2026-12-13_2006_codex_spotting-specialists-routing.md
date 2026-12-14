# Run Record: Spotting, local specialist selection and route computation

- **Date/Time (KST):** 2026-12-13 20:06
- **Agent & Model:** `codex` (`GPT-6`)
- **Commit(s):** uncommitted discussion on `f806acb`
- **Status:** completed

## 1. Goal
Review technical directions for uncertainty from firebrands, fast route updates, specialist spread models and deepening physics. Design discussion, no implementation.

## 2. What Was Tried & Audited Results
Read current context and the latest three run records. Active Desktop project unindexed, used direct code inspection. In src/fire_ensemble.py:289–310, 326–364 and 409–454 the default spotting path selects 2–4 attempts if sources exist, draws from preselected road edges, uses road midpoints as launch sites and samples uniform jumps between 500 m and 2 km. The ignition timestamp is capped at H minus 300 s for ordinary horizons. A launch late enough in the simulation could therefore be followed by a modeled ignition before the launch time. This is a static code-path finding, not a count of affected missions. src/solvers.py:839 and 897 already localize hold changes. src/fleet.py:798 and 1398–1424 and the earlier gap analysis motivate separate profiling for fleet optimization. No reruns or new scores.

External references: [Tesla manual](https://www.tesla.com/ownersmanual/model3/en_us/GUID-01F1A582-99D1-4933-B5FB-B2F0203FFE6F.html), [Customizable Route Planning](https://www.microsoft.com/en-us/research/wp-content/uploads/2013/01/crp_web_130724.pdf), [ELMFIRE](https://elmfire.io/tech_ref.html), [spotting observations](https://www.mdpi.com/2571-6255/3/2/10) and [Spark](https://research.csiro.au/spark/wp-content/uploads/sites/14/2023/06/Spark_FactSheet_2pp_230615.pdf).

## 3. What Failed / Was Rejected
No experiment attempted. A country label cannot represent mixed fuels, a map-diverse route pair may share fire risk, and a known future cannot select a fallback. Tesla navigation behavior does not establish an internal graph algorithm.

## 4. Files Created / Modified
- This run record, append-only idea ledger and automatic master index. No test, protocol, source, simulation or result changes.

## 5. Open Questions & Recommended Next Step
Consider isolating a fuel-grid spotting simulator from road data and replaying identical random draws before and after splitting a road. Test the order of ignition times, then compare joint route failures with equal-information contingent decisions. Benchmark routing changes against full recomputation and evaluate fleet scheduling separately.
