# Morning summary, 8 Dec 2026 (run software-max, T0 00:49 CST)

## Three things to know first
1. **One build moved the system forward: R-a.** Arrival time intervals are now tightened by a maximum spread rate. The rate is applied from the ignition point and from timed perimeters. Communities "lost at start" fell from 548 to 14 of 941, and leave-by times moved a median 19 min later. Only 1 of 42 independent road-blocking records fell before the new earliest bound, and every certificate still checks. The weak point is that the rate (10 km/h) rests on a wind speed I assumed, not a measured rate. At 4 km/h or less the bound breaks. Measuring that rate is NEXT_NIGHTS item 1.
2. **Four of six tests failed, and those failures are results.** The sensor simulator (F1-Da) detects about 1 h late on two fires, so no detection requirement from tonight should be quoted. HARDWARE_REQUIREMENTS.md is labelled unchecked throughout. The wind-rule forecast (F-a) beats persistence on unsafe verdicts but costs too much lead time. The departure-delay term (E-a) is smaller than the leave-by uncertainty for most communities. The layer to improve first (F2-Ca) differs between fires.
3. **Narrowing the leave-by time interval matters more than anything downstream.** E-a, F2-Ca and R-a point the same way. On these fires, the uncertainty in when the fire reaches a road (and the rule for when a road counts as blocked) moves the decision more than detection delay or departure delay, under the stated error sizes.

## The five most important gaps, in plain words
1. **F-a (score 71):** nobody scores a spread forecast by how wrong it makes each place's leave-by time. Tonight's test failed on its mark, but the scoring itself now exists.
2. **R-a (70):** detection-based fire timing is never tightened by a speed limit on the fire and then checked against real road reports. Built tonight, and it passed.
3. **D-a (68):** nobody derives what a sensor must do (revisit, delay, smallest fire) from leave-by times on real fires and roads. Budden 2018 is the closest work. Built tonight, but the simulator failed its own check.
4. **F-b (61):** a safety buffer per road with a miss rate tested fire by fire. Built tonight; it passed, but the test was too weak to prove the directional shape helps.
5. **C-a (61):** which layer's error moves the leave-by time most. Built tonight (F2-Ca), and the answer is fire-specific.

The kill search closed no gap fully. R-c, E-a, R-e, E-b, R-b and F-e are partly done by others (KILLED_GAPS.md).

## What was built (BUILD_RESULTS.md has the full table)
| build | result | verifier |
|---|---|---|
| R-a spread-rate tightening | PASS | PASS WITH NOTES |
| F-b conformal road buffer | PASS (weak) | PASS WITH NOTES |
| F-a decision-scored forecasts | FAIL | PASS WITH NOTES |
| F1-Da sensor simulation | FAIL (numbers unchecked) | PASS WITH NOTES |
| E-a order-by times | FAIL | PASS WITH NOTES |
| F2-Ca Camp chain and error budget | FAIL | PASS WITH NOTES |

The Camp 2018 replay for a demo screen is in `wildfireguardian/research/software-max-2026-12/replay/camp_2018/` (9 JSON and GeoJSON files). CHAIN.md names every stand-in.

## What was not run, and why
- **CNN forecast in F-a:** torch is not installed and these fires have no input stacks.
- **F-b deadline-field step:** it was secondary and did not fit.
- **Uiseong-Andong 2025:** not used in any build. Road-lost-first dropped it at its timing gates, and it is descriptive only.
- **Korean agency data (KFS API, KMA GK-2A fire product):** these need keys, which are listed in NEEDS.md.
- **ISEF virtual booths:** not fetched. A6 used the abstracts database only.
- **Root and forecast test suites (A0):** jsonschema and torch are missing. The coupled-defense suite (67 of 67) and the roadlayer suite (94 passed, 3 skipped, 4 failed because the sandbox blocks process pools) did run.
- **About a quarter of literature full texts:** behind publisher blocks. Those works are abstract-level only, and the agents marked them so.

## Where things are
FIELD_MAP.md (one page per layer), GAPS.md, gaps.csv, KILLED_GAPS.md, GAP_MAP.png, BUILD_RESULTS.md, HARDWARE_REQUIREMENTS.md (unchecked), NEXT_NIGHTS.md, REFERENCES_CHECK.md, NUMBERS.md, NEEDS.md, state/DECISIONS.md, state/BLOCKED.md, state/LEDGER.md.
