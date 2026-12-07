# REPORT

What was done, what failed, and what you need to decide. Everything is model output on a timeline rebuilt from
reports. Run settings: Claude Code, Opus, high effort, local on this Mac. Every number is in NUMBERS.md with its
file and line.

## Done

| step | what | where |
|---|---|---|
| 1 | Paper read in full. Their code was found (github.com/alexxue99/Traffic-Simulation, commit 85658d6c), cloned and imported unchanged. The union of their eight networks was converted into one directed graph: 70 nodes, 119 edges (87 road, 25 source, 7 exit), 22 origins, 7 exits. | NETWORK.md, data/network.json, tools/extract_network.py |
| 2 | 24 blocking events rebuilt from FSRI and MPD-AAR (7 more considered and not used). Early, late and paper timelines; blocking sets as time intervals per edge. | BLOCKING.md, data/blocking_events.csv, data/blocking_sets.csv |
| 3 | Backward search for every origin, three timelines, three movement variants. Every certificate checked (fixed point, independent recomputation, witness routes by the independent checker). Exhaustive search at every second for every origin on the main runs: no disagreement. | RESULTS.md Step 3 |
| 4 | Road ranking: every event kept open 10/30/60 min longer and blocked 30 min earlier, one at a time (209 searches). | RESULTS.md Step 4, Figure 3 |
| 5a | Their model run unchanged over 11:00–19:30; per-road travel times from probe vehicles; solver extended to start-time-dependent travel times under FIFO and tested against exhaustive search on 2,500 random networks (0 mismatches); Step 3 rerun with their travel times. | RESULTS.md Step 5a, wfg/td_core.py, wfg/checker_td.py |
| 5b | Screening: 8,296 blocking scenarios in three families. | RESULTS.md Step 5b |
| 5c | Lane reversal: their model with 3 exit lanes, compared through the search. | RESULTS.md Step 5c |

## What failed or is weak (as it is)

* **Nothing failed outright.** Their code ran unchanged over the full sequence: about 22 minutes per configuration,
  four configurations. No bottleneck-queue stand-in was needed.
* **The connection to their model rests on choices that change the answer a lot.** With their travel times, 18 of 20
  early-timeline leave-by times move earlier, by up to 100 minutes (Kalena). Most of that is queueing on their source
  roads, so it depends on their demand parameters (γ) and on junction preferences. Their optimised preferences are
  not available, and defaults were used. Read these numbers as a demonstration that the connection works, not as
  results about the day.
* **A bug in my own earlier analysis, found and fixed.** The earlier version of tools/run_step5a.py treated an entry
  whose probe had not reached the end of the road by 19:30 as free speed. The FIFO pass then hid most of it, but
  showed adjustments up to 3,055 s. It now treats such an entry as "does not arrive within the horizon". After the
  fix, the raw probe data are FIFO except for 54 of 238,840 probes (at most 14.4 s). The numbers in RESULTS.md are
  from the fixed version.
* **Probe travel times are approximate.** Probes move at the local LWR speed, updated once a second, on cells of about
  3.6 m. That is a discretisation of their model's speed field, not a quantity their model outputs.

* **Capacity is invisible to the free-speed search.** Lanes are not part of its input, so the lane reversal cannot
  change its answer (Step 5c). Extra exits also add nothing while the northern exit stays reachable (Step 4).
* **Screening helps only for small changes.** When every event moves by up to ±30 minutes, all 5,000 scenarios
  change some origin's answer (Step 5b).
* **Two origins have no feasible departure in the early timeline**, for reasons of timeline construction, not of
  the method. The dirt road joins Lahainaluna Rd after it is blocked. Panaewa is cut off by the pole blocking E13,
  which has no stated time and is placed from 11:00 (RESULTS.md Step 3).
* **Leave-by times near 19:30** (Hale, the Waine'e St south source, and in the late timeline the Bypass and Komo
  Mai) only mean that no source reports a blocking on their exit routes. They are not evidence that those routes
  were usable.
* **MFD after-action report not obtained** (bot verification, not bypassed). The timeline rests on FSRI and MPD-AAR.
* **Their optimised junction preferences are not in their repository.** Their model was run with its default
  equal-split preferences, not the optimised ones their paper uses (ntopt = 1 in Phase 4).

## Cautious choices taken without asking (the brief said not to ask)

1. **Commits** are by Siyeong Park <noreply@example.com>, with no attribution lines.
2. **Their clone is not committed.** Their repository has no licence file. It is kept unchanged in
   third_party/Traffic-Simulation but excluded by .gitignore; third_party/README.md has the URL and commit.
3. **Source PDFs are not committed** (size and copyright). They are identified by URL and SHA-256 in
   REFERENCES_CHECK.md.
4. **Data folder and keys file missing** (NEEDS.md). Nothing that needed them was attempted.
5. **U-turns allowed** in the main run, as in their default preferences. A no-U-turn variant gives the same sets.
6. **Early-only events with no time** (E13 Waine'e St pole, E07 morning control) are included in the early timeline
   from 11:00. This is what makes Panaewa infeasible in the early timeline.
7. **The dirt road is treated as their model treats it**: a source that feeds Lahainaluna Rd, not a way out.
8. **The 16:26 MPD entry** (structure fires along Waine'e St) is used only as the early start of E12. It does not
   say the road was blocked (BLOCKING.md).
9. **Their PM 5 was run on past 17:10 to 19:30**, with the same network and inflows, and is labelled extrapolation.
10. **The lane reversal is replicated from my own driver**, using the same calls as their Phase-4 block but with 3
    lanes, on PM 2–PM 5 (the networks their block reaches). Their files are not edited.
11. **FIFO is enforced** on their travel times by a running maximum of arrival times. Its size is reported (Step 5a).
12. No death count is stated anywhere. The brief says 101; their paper says 102.

## What you must decide

1. **Merging.** This folder sits on its own branch; whether and when to merge it.
2. **Whether to send SUMMARY_FOR_UCLA.md.** It names no code repository of yours. Nothing has been sent.
3. **Papalaua St or Hwy-30 at 13:25.** The sources say Hwy-30 between Lahainaluna Rd and Papalaua St was blocked;
   their paper removes Papalaua St. This decides whether E01 matters (Step 4). Question 1 of the summary asks them.
4. **Which timeline to quote.** Early and late differ by up to 4 hours for single origins (the Bypass source).
5. **Whether to run their optimiser** to get preferences like theirs (hours per network), before relying on the
   Step 5a travel times.
