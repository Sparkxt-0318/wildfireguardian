# Killed and closed gaps (8 Dec 2026)

Source: kill search by K1, K2, K3 (RUN/work/K*/KILL_RESULTS.md) and the draft register (RUN/work/B/GAPS_DRAFT.md).

## 1. Gaps CLOSED by the kill search

None. No gap of the 12 searched was fully closed.

## 2. Parts already done by others (PARTLY CLOSED gaps)

### R-c: Certified refuge with the longest safe time once roads are lost (score 58, draft 62)
- Already done by others: Closed parts: evacuate vs shelter-in-refuge choice by available time and refuge quality (Cova 2011, one illustrative case); routing to a safety zone with a fire-prediction safety window, for firefighters (Sheng 2024); Camp refuge events documented, 31 ad hoc refuge areas, with a call for pre-planned selection (Link and Maranghides 2026). Steer 2017 (Fire Safety J. 94) is an unread lead.
- Evidence: 10.3390/su3101662; 10.1071/wf23166; 10.1071/wf25312.
- What remains (kept in GAPS.md): Per-origin civilian choice among many refuges by longest tenable time on real fire timing and blocked roads, with witness and checker, tested against NIST refuge and burnover events.

### E-a: Order-by time from leave-by time minus observed departure delay (score 57, draft 60)
- Already done by others: Closed parts: the trigger-buffer rule with departure-time distributions and evacuation-time percentiles (25, 50, 75, 95% evacuated) (Li, Cova, Dennison 2018, read); probabilistic spread and evacuation times with a safety factor on a real fire (Kalogeropoulos 2024, Mati); documented cell-broadcast order times placed beside model order epochs on a real fire (Mejrissi 2026 package, table R2, Attica 2024).
- Evidence: doi:10.1007/s10694-018-0771-6; doi:10.1016/j.ssci.2024.106691; doi:10.5281/zenodo.23548251.
- What remains (kept in GAPS.md): Order-by from a leave-by time set by the last road blocked; delay percentiles from observed post-fire data (Zhao 2022 GPS is a possible source, literature only); comparison with documented order times across several US fires.

### R-e: Checker that rebuilds road blocking from raw raster and geometry (score 57, draft 60)
- Already done by others: Independent re-implementation to cross-check a pipeline is standard practice (N-version programming, Lyu and He 1993, metadata only). WUI evacuation models have a verification protocol with layer-interaction tests (Ronchi 2023). Certifying-algorithm checkers check the witness against a given input, not the input build (Alkassar 2011). No wildfire certificate checker rebuilds blocking from the raster.
- Evidence: 10.1007/s11069-023-05913-2; 10.1524/itit.2011.0655; 10.1109/24.229486.
- What remains (kept in GAPS.md): A second, separately written blocking builder inside this system's checker, tested on planted input errors. Little is new as a method; the value is to this system.

### E-b: Zone order schedules trading unnecessary orders against missed orders (score 53, draft 56)
- Already done by others: Mejrissi et al. 2026 package tests decision cost = exposed persons + r x false-alarm persons, sequential vs fixed distance or time triggers, staged vs simultaneous orders at matched false alarms, sweeps of r, on simulated scenarios (ELMFIRE, SUMO) in NE Attica with Mati 2018 and Attica 2024 anchors; its primary E1 row is labelled inconclusive. Lovric and Dave 2026 give cost-loss warning thresholds for properties.
- Evidence: doi:10.5281/zenodo.23548251 (v1.3 doi:10.5281/zenodo.24144257); doi:10.1111/anzs.70054; doi:10.1016/j.compenvurbsys.2015.05.008.
- What remains (kept in GAPS.md): Frontier on observed outcomes of several real fires; orders driven by a road-blocking leave-by time; detector false alarms counted in the same units. An extension, not an empty space.

### R-b: Latest staged departures under road capacity, with cut certificate (score 50, draft 54)
- Already done by others: Zone departure scheduling under road capacity with arcs that become unavailable at hazard times is published: Hasan and Van Hentenryck 2020 (real flood case, exact Benders) and Artigues et al. 2018 (wildfire arc end times from a fire model, synthetic instances, maximising slack). Sbayti and Mahmassani 2006 stage departures to minimise clearance, no closures.
- Evidence: 10.1002/net.21981; CEUR-WS Vol-2146 paper A4 (Artigues et al. 2018); HAL hal-02383753.
- What remains (kept in GAPS.md): Latest per-zone departure under capacity with a flow witness and a min-cut proof that one step later is infeasible, independently checked, on a real fire.

### F-e: Adaptive conformal buffers during blowups, checked per fire hour (score 50, draft 54)
- Already done by others: The method question is answered in general: long-run ACI does not guarantee coverage over short windows, and strongly adaptive online conformal targets every interval of fixed length (Bhatnagar et al. 2023). Nearest hazard analogue: adaptive conformal for tropical cyclone rapid intensification (Chen 2025).
- Evidence: arXiv:2302.07869; arXiv:2106.00170; doi:10.1029/2025jh000830.
- What remains (kept in GAPS.md): Wildfire test of ACI and strongly adaptive variants on per-fire, per-hour arrival coverage at roads during a run. The cited methods predict misses in the opening hours of a run, so a negative result is likely.

## 3. Narrowed ALIVE gaps (claims removed from the card)

- **R-a** (ALIVE (narrowed)): Per-pixel arrival-time spread from detections exists (Shaddy 2025: 500 GAN samples per fire, mean and SD per pixel; Haley 2021 thesis: detections as time windows, ROS as a random variable). No work propagates a maximum spread rate to tighten earliest bounds, flags windows that contradict it, or tests arrival bounds against documented road blockings. Evidence: arXiv:2506.10404; arXiv:2204.00686; doi:10.3390/rs13112203.
- **D-a** (ALIVE (narrowed)): No work sweeps revisit, delay, smallest fire and false-alarm rate against community leave-by times on real fires and roads. Detection has been coupled to simulated evacuation impact once (Budden 2018, ground sensors, one synthetic case), so the card must not say no one has linked detection to evacuation. Evidence: 10.1504/ijem.2018.090887; 10.1371/journal.pone.0302699; 10.1071/wf07137.
- **F-b** (ALIVE (application only)): Fire-level (two-layer hierarchical) conformal sets are published as statistics (Dunn, Wasserman, Ramdas 2022). Pixel-level CRC for evacuation mapping exists (Dayan 2026). A conformal audit toolkit exists (Yu 2026 fireuq). None gives arrival lower bounds at road segments with a direction-aware score and a held-out-fire miss rate. Evidence: arXiv:2603.22331; doi:10.1080/01621459.2022.2060112; doi:10.5281/zenodo.24796913.

## 4. Candidates dropped or merged at drafting

- **D-b:** Merged into D-a and R-a. The exact field only loses feasibility as blocking moves earlier (THEOREM.md Theorem 1), so the worst ignition in [last clear look, initial detection] is the last clear look; one run gives the robust leave-by. What remains (how wide the interval is) is D-a's revisit axis.
- **F-d:** Dropped (orchestrator; A2): Song 2026 gives crown fuel biomass from DBH only, no canopy bulk density or base height, and the authors caution against direct use for crown fire behaviour.
- **C-b:** Merged into F-a: the per-fire end-to-end score is the score F-a computes per forecast.
- **R-a as stated:** Near trivial: with independent windows the worst case is every cell at its earliest bound, which RLF already runs (218 of 941). Replaced by the spread-rate version (A3 G1).
- **A1 G4:** Merged into R-a (coverage test of per-cell arrival windows).
- **A1 G5:** Merged into D-a (false-alarm axis) and E-b (unnecessary orders).
- **A2 G-F3:** Merged into F-a as a baseline (10% wind rule).
