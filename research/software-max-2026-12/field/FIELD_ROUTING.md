# FIELD_ROUTING: the routing layer (A3, 8 Dec 2026)

Status: PARTIAL but complete in structure. Written 01:30 to 02:15 CST. Every cited work is listed in `refs_checked.md` with how it was resolved. Work codes (W01 to W51) point to rows of `works.csv`. "Read" means I read the full text or most pages; "abstract" means I only read the abstract.

Search: 50 logged queries (28 returned results; 22 hit rate limits, see below) over OpenAlex (API and MCP), Crossref, arXiv, Semantic Scholar, alphaXiv and web search. 394 records screened by title and abstract (75 more were lookups of named works). 51 works extracted. 8 read in full or nearly so: W09, W10, W13, W21, W22, W35, W39, W44.

Problem during search: the keyless OpenAlex API budget for this network was used up (shared with the other agents), so all 17 scripted OpenAlex queries and 4 of 5 Semantic Scholar queries returned errors. I replaced them with the OpenAlex MCP tool and alphaXiv. Both are logged.

## 1. Taxonomy of approaches

1. **Paths on networks whose arcs or nodes are open only in time intervals, with waiting.**
   Halpern and Priess 1974 (W01) already allow arc closures and parking at nodes. Orda and Rom 1990 (W02) treat arbitrary time-dependent delays under waiting rules. They show that with restricted waiting the best path can be infinite. Dehne, Omran and Sack (W03) study FIFO networks where each link is available in disjoint time intervals. Dean 2004 (W04), He et al. 2021 (W06) and Bentert et al. 2020 (W07) cover waiting policies, waiting limits and temporal walks.
2. **All departure times at once (profile, latest departure, any start time).**
   - Road-network speed-up techniques compute travel-time profiles over all departure times: TD contraction hierarchies (W12), CATCHUp (W13), survey W14, oracles W15.
   - Foschini, Hershberger and Suri (W05) show that general piecewise-linear profiles can change n^Theta(log n) times.
   - Thomas, Shimony, Ruml, Karpas, Shperberg and Coles 2026 (W09, read) show that when states and actions are only "safe or unsafe" in time intervals (the SIPP setting), the any-start-time plan is at most linear in problem size. They give RePEAT, which builds it from repeated augmented SIPP searches.
   - Maheshwari, Nouri and Sack (W16) approximate the arrival-time function among growing discs.
3. **Safe-interval path planning (robotics).** SIPP (W08), kinodynamic SIPP (W11) and many multi-agent variants, all from a single known start time. Any-start-time SIPP (W09) and StochSIPP (W10) are the two that leave that assumption.
4. **Uncertain timing.**
   - Expected-value and policy approaches: Hall 1986 (W17), Miller-Hooks and Mahmassani 2000 (W18), Gao and Chabini (W19).
   - Probabilistic latest departure: Kamphuis, Levering and Mandjes (W22, read) find the latest departure with a chosen on-time arrival probability under a Markov disruption process.
   - Min-max regret with interval costs: Montemanni and Gambardella (W20), static only.
   - Worst-case perturbed edge times in temporal graphs: Enright et al. (W21, read). Up to zeta edge appearances shift by plus or minus delta. Their question, the largest reachable set, is NP-hard and W[2]-hard in general.
   - Contingent policies with interval statuses that are observed during travel: StochSIPP (W10, read). It uses independent Bernoulli statuses and is PSPACE-hard.
5. **Certifying algorithms and checkers.** McConnell, Mehlhorn, Naeher and Schweitzer (W24), LEDA program checking (W25), formally verified checkers (W26). The examples I could see are static graph problems.
6. **Evacuation as flow over time.**
   - Ford and Fulkerson (W27); quickest transshipment, Hoppe and Tardos (W28); survey W29.
   - Heuristic CCRP (W30), contraflow (W31), lane-based min-cost flow (W32), system-optimal DTA for no-notice evacuation (W33).
   - Max flow over time when capacities change at given instants (W34).
   - Threat-exposure min-cost dynamic flow (W36).
   - Wildfire time-expanded network max flow, re-solved on new fire data (W35, read).
7. **Wildfire-specific routing and triggers.**
   - Trigger buffers: Cova et al. 2005 (W37), coupled fire and traffic triggers (W38).
   - LWR traffic on the Lahaina graph with closures as timed scenario switches (W39, read).
   - Risk-weighted dynamic routing: RESCUE (W40), McDougall Creek Dijkstra-A* (W41).
   - Constraint optimisation in GEO-SAFE (W42, not opened).
8. **Firefighter escape routes and safety zones.** Travel-rate cost surfaces from slope and vegetation (W44 read, W45), an escape-route cost that weights travel time against a fire-growth safety index (W43), safety-zone size from radiant heat (W46) and its review (W47).
9. **Refuge and shelter choice when roads are lost.** Static two-tier shelter design with backup links (W48, Korea) and shelter capacity and access after the 2025 Los Angeles fires (W49). I found no time-dependent model in this group.

## 2. State of the art with numbers and settings

| line | best stated result | setting | source |
|---|---|---|---|
| any-start-time SIPP | RePEAT solved 60.3%, 77.8%, 96.3% of instances in 30 min | grid maps den520d, random512, 64room | W09 Table 1 (read) |
| contingent SIPP | 100% observed success, 7% to 31% lower mean arrival than safe fixed paths; solve time 39.6 s at 6 simultaneous uncertain statuses, beyond 6 timed out | 50 roadmaps with 50 vertices, 1,000 sampled worlds each | W10 (read) |
| exact TD profile on roads | earliest arrival about 5.6 ms, profile about 4.7 s, customization about 1,040 s on 16 cores | Eur20, 28.5 M nodes | W13 (read via publisher HTML) |
| TDSP complexity | profile can change n^Theta(log n) times | piecewise-linear arc functions | W05 (abstract via S2) |
| SIPP-type profiles | profile size at most linear in problem size | safe or unsafe intervals only (slopes 0, 1, infinity) | W09 (read) |
| perturbed temporal reachability | NP-hard, W[2]-hard in number perturbed; polynomial if zeta >= h-1 or bounded treewidth | adversarial shifts of +-delta | W21 (read) |
| wildfire TEN max flow | plan update about 3 s (Lyons) to about 93 s (Alexandroupolis); Butte County network 12,874 nodes | 1-min steps, fire = growing circles at 1 m/min, F(t) assumed monotone | W35 (read) |
| max flow with capacity changes | condensed TEN with O(n^2 mu) nodes, O(mu m n) edges | uniform edge lengths | W34 (abstract) |
| Lahaina LWR | exit-lane phase transition at 1.8 lanes on toy network; reversing one southbound lane captures nearly all gain | Lahaina graph, closures from FSRI timeline as network switches | W39 (read) |
| escape route index | 30-min ERImean 0.43; land cover 78% to 82% of model importance | Angeles NF, 30 m raster | W44 (read via publisher HTML) |

## 3. Datasets and benchmarks used in the field

- Moving AI style grid maps (den520d, random512, 64room) for SIPP and any-start-time work (W09).
- Road graphs Ber, Ger06, Ger17, Eur17, Eur20 for TD speed-up techniques (W13).
- OpenStreetMap through OSMnx for wildfire flow studies (W35). Code is public (github angela-r-morrison/fire_evac, as stated in W35).
- Lahaina network and FSRI timeline (W39; code at github alexxue99/Traffic-Simulation, as stated in W39). My LAH extension uses the same 70-node network.
- Escape-route rasters: LANDFIRE vegetation and DEM (W44).
- I found no shared benchmark that pairs a road graph with observed or reconstructed road-blocking times and a scoring rule for leave-by times. Kincade 2019 appears in the literature (traffic dynamics, Rohaert et al. 2023, found in screening, not extracted). It is sealed in this project, so it is literature only.

## 4. Open problems as the field states them

- Correlated uncertainty and large joint observation spaces for contingent SIPP (W10, conclusion).
- Partial (incremental) customization when live traffic changes (W13, future work).
- Faster road-to-fire distance computation, and extrapolating fire data, for wildfire TEN planning (W35, final remarks).
- Continuous lidar vegetation measures and integration into WFDSS for escape routes (W44).
- Convective heating and terrain effects on safety zones, which current guidelines do not cover (W47, abstract).
- Any-start-time planning: the authors present it as a basis for delay reasoning and multi-agent repair (W09 section 8). They state no open problem about uncertain interval ends.

## 5. Where my system stands

These are claims carried from files, as listed in RUN/work/A0/SYSTEM_INVENTORY.md. I did not rerun them.

- **Exact field over all departure times with closures, reopenings and waiting.**
  - Code: `RUN/wildfireguardian/research/kcf-theorem/` (THEOREM.md, checker.py, 172 lines) and the vendored F-3.1 field `research/harness-2026-11/F-3.1/deadline_field/core.py`.
  - What it is: a backward search over a discrete horizon. It returns the set of feasible departure seconds per origin. Under M1 to M4 (no re-entry, shelters open from 0) that set is a prefix [0, L] (THEOREM.md lines 131 to 176).
  - Field context: this is the Halpern-Priess and Orda-Rom problem class (W01, W02, W03), solved for all departure times at once. W09 shows the same "linear profile" structure for SIPP. So the field's exactness is expected from that line of work. What W09 does not have, and the system does, is a separate checker, a witness per feasible departure, and handling of real road closures with reopenings. The system has run 12,000 random graphs with 0 disagreements against brute force (THEOREM.md line 267).
- **Certificates.** Each route and each infeasible L+1 is checked by `checker.py`; the counts are in SYSTEM_INVENTORY section 2.2. This matches the certifying-algorithm pattern of W24, applied to a problem that W24, W25 and W26, as far as I read them, do not treat. The audit found that the checker is not data independent: 5 of 5 planted, self-consistent wrong certificates passed (AUD/REPORT.md line 12, via SYSTEM_INVENTORY section 3.3).
- **Time-dependent FIFO extension.** `/Users/jp/Desktop/wildfireguardian-lahaina/wfg/td_core.py` with `checker_td.py`. It has 0 mismatches on 2,500 random networks (LAH/runs/td_random_test.json). It runs on the Lu et al. network (W39). W39 models traffic. This extension gives leave-by times with witnesses on the same graph, using free-flow speeds.
- **Robustness already built.** `research/kcf-robust/` has uniform timing shift m* and reach dilation r* tolerance fields, and `research/kcf-reopen/robust_window.py` widens closure windows. These are uniform margins, not per-cell uncertainty sets.
- **Flows, staging, abort-safety.** These are in `/Users/jp/Desktop/wfg-exp-coupled-defense/src/` (fleet_milp.py, ctm_traffic.py, traffic_contraflow.py, abort_safety.py). The audit verdicts in SYSTEM_INVENTORY section 3.3 apply: simulated worlds, and the verifier is not data independent.
- **Real fires.** RLF (`/Users/jp/Desktop/wfg-road-lost-first/`). Pooled share of communities whose last road is blocked at least 5 min before fire arrival is 513 of 941 with latest bounds and 218 of 941 with earliest bounds (RLF/RESULTS.md line 34). The observation window decides the answer.
- **Own preprint.** OpenAlex lists a 2026 preprint by the author, "Fire: Finding Individual Routes for Evacuation Under Flame and Thermal Exposure Constraints" (doi 10.20944/preprints202610.1837.v1). Its abstract gives earliest-arrival routing with waiting, destination opening intervals and a conditional earliest-arrival certificate.
- **Honest position.**
  - Exact interval-availability paths with waiting are old (1974, 1990).
  - All-departure-time profiles are well studied, including the linear-size SIPP case (W09).
  - The parts I did not find elsewhere, to my knowledge, are the combination of: per-origin leave-by fields on real road closures from fire data, a separate checker with infeasibility witnesses, and scoring against observed fires (RLF).
  - Wildfire evacuation papers I read (W35, W39, W40, W41) give flows, risk weights or simulated clearance. None of them gives a per-origin latest safe departure time with a checkable witness.

## 6. Check of the prompt's candidates

- **R-a (robust interval search).** As stated, it is close to trivial for the deadline field. Feasibility only shrinks when closures grow, because the field is exact for any closure sets (THEOREM.md Theorem 1). So if each road cell's blocking start is independently anywhere in [E, U], the worst case is every cell at E at once. One run of the existing field with earliest bounds gives the robust leave-by, and a run with latest bounds gives the optimistic one. RLF already computes both (513 vs 218 of 941). The same holds with reopenings: take the union of all possible blocked times. W21 shows that worst-case perturbation is hard for a different question (maximum reach). It does not change this. The live version of R-a needs a coupled uncertainty set (gap G1 below).
- **R-b (staged departures with a certificate).** Open, see G4.
- **R-c (refuge when the road is lost).** Open, see G2.
- **R-d (recompute only affected roads).** Open, see G3. CATCHUp names partial updates as future work (W13), and W35 re-solves the whole flow (3 s to 93 s).

## Candidate gaps

1. **G1. Leave-by times that hold for every fire arrival field consistent with the observed windows and a maximum spread rate.**
   - Gap: with per-cell windows [E_i, U_i] and a bound v on spread rate (|a_i - a_j| <= d_ij / v), the earliest consistent arrival is E'_i = max(E_i, max_j(E_j - d_ij / v)), from one Dijkstra-like pass. One deadline-field run on E' then gives the exact robust leave-by over that set, with the existing certificate.
   - Closest work and what each lacks:
     - W21 perturbs edge times independently and asks for maximum reach, not a guaranteed path.
     - W10 assumes independent statuses and its optimality fails when statuses are correlated.
     - W20 handles static interval costs only.
     - kcf-robust uses one uniform shift for all cells.
   - Decision it changes: the leave-by time shown per community. The number that moves is the gap between robust and optimistic leave-by: 513 vs 218 of 941 on RLF.
   - Why E' is the worst case: E' is the lowest field that meets all the constraints, so every allowed field is at or above it. If E'_i > U_i for some cell, the windows and v contradict each other, and that is a check in its own right.
   - Risk: spotting breaks the spread-rate bound (Lahaina, Uiseong). A test on fires with documented spotting could fail, and that is a result.
2. **G2. The reachable refuge with the longest safe time once no shelter is reachable.**
   - Gap: for each origin and departure time after L, find the refuge node (open area, water, cleared lot) reachable before blocking that maximises the time until the refuge itself is untenable. Tenability comes from a stated separation rule (Butler and Cohen W46 style). The witness and the checker are the same as for shelters.
   - Closest work and what each lacks:
     - W48 does static shelter design with no time-dependent closures.
     - W49 measures shelter access, not routes under blocking.
     - W23 maximises arrival probability, with no refuge tenability deadline.
     - W44 and W46 give a travel index or a safety-zone size but no fire timing or route.
   - Decision it changes: what to tell a community whose road is already lost, and by when to move. The number is the share of RLF communities with no shelter-feasible departure at issue time that still have a certified refuge with at least 15 min to spare.
3. **G3. Incremental update of the deadline field when a new detection moves some blocking times earlier.**
   - Gap: recompute only the backward cone of the changed arcs. The result must equal a full recompute at every origin and second, with a measured speed-up on real hourly update sequences.
   - Closest work and what each lacks:
     - W13 customization is static and names partial updates as future work.
     - W09 precomputes for an unknown start time, not for a changed world.
     - W35 re-solves the whole flow, 3 s to 93 s per update.
     - D* Lite, cited in W09, handles a single start time only.
   - Decision it changes: how fresh the leave-by times are when a new detection arrives. The numbers are update latency and the minutes of stale leave-by time avoided.
   - Test: 0 mismatches against a full recompute on the kcf-theorem random graphs and on the RLF and Gyeongbuk caches. The speed-up pass mark is to be set before running.
4. **G4. Latest staged departure per zone under road capacity when arcs close at fire times, with a cut certificate for infeasibility.**
   - Gap: solve max flow over time on a time-expanded network whose arcs close at their blocking times. For each zone ordering, the latest departure schedule that clears all demand comes with a flow witness, and the next later schedule is shown infeasible by a cut.
   - Closest work and what each lacks:
     - W35 gives max flow with no per-zone leave-by and no certificate.
     - W28 and W27 assume a constant network.
     - W34 handles capacity changes but gives a value only.
     - W30 (CCRP) is a heuristic with no bound.
     - W39 simulates timed scenario switches.
   - Decision it changes: zone order times. The number is the difference between free-flow leave-by (current field) and capacity-aware leave-by per zone on the Paradise graph in `wfg-exp-coupled-defense/data_cache/`.
5. **G5. A checker that derives road blocking from the raw arrival raster and road geometry, not from the solver's own intervals.**
   - Gap: today 5 of 5 planted self-consistent wrong certificates pass (AUD). The pass mark is that all planted ones are rejected, with 0 false rejections on the existing valid certificates.
   - Closest work and what each lacks:
     - W24 and W25 checkers trust the input instance.
     - W26 verifies the checker code, not the input pipeline.
     - W10 "certified-safe" assumes the supplied intervals are true.
   - Decision it changes: whether a shown leave-by time can be trusted when the closure builder has a bug. The number is the share of planted errors caught.
   - This is engineering more than research, and it is the cheapest to test (one night).
