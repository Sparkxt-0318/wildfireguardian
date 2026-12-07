# Gap register (final, 8 Dec 2026)

Built by B-final from the draft (RUN/work/B/GAPS_DRAFT.md) and the kill search of K1, K2 and K3 (RUN/work/K1, K2, K3). Script: RUN/work/B-final/build_final.py. Scores use the section 7 weights (max 80). 12 gaps were kill-searched; none was CLOSED. Six are PARTLY CLOSED; their closed parts are in RUN/KILLED_GAPS.md. 'RLF' = /Users/jp/Desktop/wfg-road-lost-first; 'CD' = /Users/jp/Desktop/wfg-exp-coupled-defense; 'WG' = RUN/wildfireguardian.

Common test fires: Camp 2018, Creek 2020, Palisades 2025, Eaton 2025 (allowed; RLF kept fires). Lahaina 2023 failed RLF timing gate G1. Uiseong-Andong 2025 is descriptive only. Kincade 2019 and NIROPS b, c, d are sealed.

## Ranking

| rank | id | layer | verdict | score | draft score | system has |
|---|---|---|---|---|---|---|
| 1 | F-a | forecast, routing, cross | ALIVE | 71 | 68 | partial |
| 2 | R-a | routing, detection | ALIVE (narrowed) | 70 | 67 | partial |
| 3 | D-a | detection, cross | ALIVE (narrowed) | 68 | 68 | none |
| 4 | F-b | forecast, routing | ALIVE (application only) | 61 | 58 | partial |
| 5 | C-a | cross, detection, forecast, routing, evacuation | ALIVE | 61 | 61 | partial |
| 6 | R-c | routing, evacuation | PARTLY CLOSED | 58 | 62 | partial |
| 7 | E-a | evacuation, routing | PARTLY CLOSED | 57 | 60 | partial |
| 8 | R-e | routing | PARTLY CLOSED | 57 | 60 | partial |
| 9 | E-b | evacuation, detection, forecast | PARTLY CLOSED (most of the framing) | 53 | 56 | partial |
| 10 | F-c | forecast, routing | ALIVE | 53 | 53 | partial |
| 11 | R-d | routing | NOT SEARCHED | 53 | 53 | partial |
| 12 | R-b | routing, evacuation | PARTLY CLOSED | 50 | 54 | partial |
| 13 | F-e | forecast | PARTLY CLOSED | 50 | 54 | partial |
| 14 | E-c | evacuation | NOT SEARCHED | 46 | 46 | partial |
| 15 | D-c | detection | NOT SEARCHED | 42 | 42 | none |

## Cards (top 15, final rank order)

### 1. F-a: Spread forecasts scored by leave-by error, against persistence  (score 71 of 80; draft 68)

- **Layers:** forecast, routing, cross. **Merged from:** F-a + C-b (one end-to-end score per fire) + A2 G-F2 + A2 G-F3 (10% wind rule as a baseline).
- **Gap:** No checked work scores a fire-spread forecast by the error it causes in each community's leave-by time (share of communities told they had more time than the observed fire allowed, and minutes lost) against no-new-burn persistence, a fixed safety buffer and a 10% wind-speed rule; FireGraphNet (2026) names such a lead-time replay as future work, and Filippi 2013 scores arrival-time agreement on pixels only.
- **Closest work and what each lacks:**
  - Paulvannan Kanmani, Esparza and Mostafavi 2026 FireGraphNet (arXiv 2610.19191, read in part, K2): persistence and whole-buffer baselines scored by PR-AUC on 12 h growth; proposes a lead-time replay as future work and does not compute it.
  - Filippi, Mallet and Nader 2013 (doi 10.1071/wf12202, abstract, K2): arrival-time agreement scores using fire dynamics between observations; pixels, no roads, communities or persistence baseline.
  - Xu et al. 2026 (arXiv 2605.18911, read in part, K2): separates ranking metrics from a thresholded decision F1 and defines selection regret; no timing, roads or communities.
  - Gopakumar 2026 WildfireSpreadBench (arXiv 2609.22191, read): area ratio and thresholded F1 against persistence; no roads, no timing.
  - Huot 2022 NDWS (doi 10.1109/TGRS.2022.3192974, results read): AUC-PR 28.4% vs 11.5% persistence; pixel score only.
  - Bennett 2026 W.I.S.E. (doi 10.1071/wf26072, abstract): F1 on 19,848 fire-days; perimeter overlap, no decision score.
  - Dayan 2026 (arXiv 2603.22331, read): coverage and flagged area framed as evacuation quantities, but on pooled pixels with no leave-by time.
  - A4: Larsen 2010 (Cedar, doi 10.1016/j.apgeog.2010.05.003, metadata) and Kalogeropoulos 2024 (Mati, doi 10.1016/j.ssci.2024.106691, abstract) evaluate triggers on one past fire each; not forecast scoring by leave-by.
  - Andrianarivony 2024 review (doi 10.3390/fire7120482, read 60%): names operational metrics, including lead time, as an open problem.
- **Kill search:** **ALIVE** (K2; RUN/work/K2/KILL_RESULTS.md).
  - Queries: OpenAlex semantic: wildfire spread forecast evaluation evacuation decision metric trigger time error (50 hits, 15 read); OpenAlex semantic: predicted vs observed fire arrival time at assets or communities (15 read); OpenAlex semantic: hindcast of wildfire evacuation warnings, lead time error, multiple fires (12); alphaXiv: spread models evaluated by decision-relevant metrics (15); WebSearch x2 (evacuation time error; Phoenix, Spark verification).
  - Result: Nearby work scores arrival-time agreement on pixels (Filippi 2013) or proposes a lead-time replay as future work (FireGraphNet 2026); Xu 2026 'decision' is a thresholded F1. None scores a forecast by per-community leave-by error against simple baselines.
  - Evidence: arXiv:2610.19191; doi:10.1071/wf12202; arXiv:2605.18911.
  - What remains: Whole gap: per-community leave-by error vs persistence, fixed buffer and 10% wind rule.
- **Decision it changes:** Which forecast the router may use at all, and the leave-by time it shows. The number that moves: unsafe share (forecast leave-by later than the leave-by on the observed fire) and median minutes lost.
- **My current status:** Leave-by on observed windows exists (RLF /Users/jp/Desktop/wfg-road-lost-first/results/communities.csv). Forecast checkpoints do not beat persistence on pixel Brier (RUN/wildfireguardian/research/forecast-v2/RESULTS.json, criteria_pass false; c651_mc about 2x persistence). S-D9 has an arrival RPS (addendum 5.2) but no leave-by score. torch is not installed, so the CNN cannot run tonight (A0 section 1). (system has: partial)
- **Solution (simplest version):** Simplest version: at each issue time (every 3 h) build the blocking field from each forecast, run the existing deadline field, and compare each community's leave-by with the leave-by on the observed windows (earliest and latest bound). Forecasts: persistence, fixed dilation buffer, 10% wind rule with ERA5 wind from Open-Meteo, and the CNN if torch can be installed.
- **Test:** Data: Camp 2018, Creek 2020, Palisades 2025, Eaton 2025 (the 4 kept RLF fires; 941 reached communities in /Users/jp/Desktop/wfg-road-lost-first/results/communities.csv); Open-Meteo ERA5 (keyless). Baselines: persistence, dilation buffer, climatological spread rate. Metric: unsafe share and minutes lost per community and issue time; also the end-to-end per-fire score (C-b): share of communities whose computed leave-by still held under the observed fire. Pass mark (fixed before running): a forecast beats persistence only if its unsafe share is lower with a fire-cluster bootstrap 95% CI excluding 0, at no more than 1.5x the minutes lost. Sample: 4 fires, issue times every 3 h, 941 communities. Leakage guard: a forecast sees only detections before its issue time; rules and buffers fixed before scoring; references reported for both bounds.
- **Data, downloads, compute:** On disk except ERA5 point series (keyless, a few MB). Deadline field runs per issue time: kcf-bench gives about 20 min for 9,722 cases, so hours at most.
- **Plain version:** A fire forecast is only as good as the leave-by times it gives; we score that, and check whether it beats assuming the fire stops.
- **One figure:** Per fire, unsafe share (x) vs minutes lost (y), one point per forecast, persistence marked.
- **Why existing tools do not do it:** Benchmarks report pixel AP, F1, IoU or perimeter overlap (A2 section 4); the review lists operational metrics as open (Andrianarivony 2024). A5: no forecast product page read (WFDSS, Technosylva, ELMFIRE/Pyrecast, Prometheus, Spark) states an error rate for arrival time at a road or house; AFAC notes many experts do not yet trust models for critical operations without manual checks.
- **How crowded:** Low for decision scoring; pixel benchmarking is crowded (NDWS, WSTS, AFSeq, Sim2Real-Fire).
- **Risk, and what a negative result still shows:** Persistence may win, as on pixel Brier. That is reportable. Observation width makes the reference itself uncertain; both bounds must be shown.
- **Score:**
  - changes an evacuation decision (x3): 5. Directly decides whether a forecast may move any leave-by time.
  - gap is real after the kill search (x3): 5. ALIVE (K2): 6 query sets; FireGraphNet only names a lead-time replay as future work; the whole gap remains. (draft 4)
  - test can fail and runs on public data (x2): 4. Persistence can win; CI rule fixed in advance; all public data.
  - a starting version fits in two nights (x2): 3. Baselines are cheap; the CNN needs torch, which is not installed.
  - fits the system and the EAEV question (x2): 5. Uses the exact field and RLF windows as they are.
  - one sentence and one picture (x2): 5. 'Does the forecast give better leave-by times than assuming the fire stops?'
  - not crowded (x1): 4. Decision scoring is thin; pixel scoring is crowded.
  - low risk (x1): 3. Only 4 fires; reference window is wide.
  - Total: 71 of 80.

### 2. R-a: Arrival windows tightened by a maximum spread rate, with coverage test  (score 70 of 80; draft 67)

- **Layers:** routing, detection. **Merged from:** R-a (live version, A3 G1) + A1 G4 (observed arrival intervals with a coverage test) + the ignition part of D-b.
- **Gap:** Per-pixel spread of arrival time from detections exists (Shaddy 2025), but per-road-cell arrival windows [E, U] are not tightened by a maximum spread rate (E'_i = max(E_i, max_j(E_j - d_ij / v))), windows that contradict v are not flagged, and no arrival bound is tested for coverage against documented road blockings, so the robust leave-by uses the loosest earliest bound with an unknown miss rate.
- **Closest work and what each lacks:**
  - Shaddy et al. 2025 (arXiv 2506.10404, read, K3): conditional GAN draws 500 arrival-time samples per fire from VIIRS plus GOES ignition time; per-pixel mean and SD; mean Sorensen-Dice 0.81 on 5 fires; no maximum spread rate, no one-sided bound, no coverage test, no roads.
  - Haley 2021 PhD thesis (arXiv 2204.00686, read ch. 2 and 3, K3): detections as arrival windows over the prior 6 or 12 h; ROS along shortest paths as a random variable; does not tighten other cells' windows or test against road events.
  - Enright et al. 2024 (arXiv 2404.19479, read): worst-case independent perturbation of edge times; asks for maximum reach, not a guaranteed path, and has no spread-rate coupling.
  - StochSIPP, Kemisetti 2026 (arXiv 2608.00792, read): independent Bernoulli interval statuses; its optimality fails under correlation.
  - Mandel 2019 (doi 10.1002/essoar.10500850.1, abstract): earliest-detected and last-clear times as constraints in an optimisation; returns a most likely arrival time, no interval and no routing.
  - Farguell 2021 (doi 10.3390/rs13112203, read): SVM arrival time, Dice 0.82; no per-location interval.
  - User's kcf-robust: one uniform timing shift for all cells, not a coupled set.
- **Kill search:** **ALIVE (narrowed)** (K3; RUN/work/K3/KILL_RESULTS.md).
  - Queries: OpenAlex semantic: fire arrival time interpolation satellite detections maximum rate of spread constraint (50 hits); OpenAlex semantic: robust evacuation routing uncertain fire arrival time interval road closure (50 hits); OpenAlex semantic: fire progression reconstruction arrival time uncertainty from active fire detections (50 hits); arrival time checked against road closures or 911 calls (50 hits); alphaXiv: bounds on arrival time with maximum rate of spread (10 hits); Web x2 (Lipschitz bound, Mandel and Kochanski; guaranteed-safe route under arrival uncertainty).
  - Result: Per-pixel arrival-time spread from detections exists (Shaddy 2025: 500 GAN samples per fire, mean and SD per pixel; Haley 2021 thesis: detections as time windows, ROS as a random variable). No work propagates a maximum spread rate to tighten earliest bounds, flags windows that contradict it, or tests arrival bounds against documented road blockings.
  - Evidence: arXiv:2506.10404; arXiv:2204.00686; doi:10.3390/rs13112203.
  - What remains: Max-spread-rate tightening of per-cell earliest bounds with contradiction flags; coverage test against documented road blockings. Shaddy 2025 per-cell 5th to 95th percentile is a fair baseline if its code is public (not checked).
- **Decision it changes:** The robust leave-by time shown per community. The number that moves: the share of communities whose last road is blocked at least 5 min before fire arrival, today 218 of 941 (earliest bounds) vs 513 of 941 (latest bounds) on RLF.
- **My current status:** Windows per cell: /Users/jp/Desktop/wfg-road-lost-first/fires/*/out/cell_bounds.csv. Robust (earliest) and optimistic (latest) runs exist (RLF/RESULTS.md line 34). Uniform-shift tolerance: RUN/wildfireguardian/research/kcf-robust/. Checker: RUN/wildfireguardian/research/kcf-theorem/checker.py. ON5 E1 windows did not meet their T2 coverage target (A0 section 6). (system has: partial)
- **Solution (simplest version):** Simplest version: one Dijkstra-like pass over road cells gives E'. Cells with E' > U flag a contradiction between windows and v. One run of the existing field on E' gives the exact robust leave-by over every arrival field consistent with the windows and v, with the existing certificate. v is fixed from the fit fires before the test fires are touched.
- **Test:** Data: Camp 2018, Creek 2020, Palisades 2025, Eaton 2025 (the 4 kept RLF fires; 941 reached communities in /Users/jp/Desktop/wfg-road-lost-first/results/communities.csv); documented ROAD_BLOCKED events in inputs/events.csv (Camp 564, Palisades 19, Eaton 23, Creek 2; my count tonight). Baseline: E (no tightening). Metrics: share of documented blockings earlier than E' at their cell (coverage miss); contradictions E' > U; change in the 218/941 share; checker rejections. Pass mark: coverage miss at most 5% on events not sharing a source with the timing points, and 0 checker rejections. Sample: 608 blocking events over 4 fires, mostly Camp, clustered by fire. Leakage guard: v from fit fires or H-dev only; on Camp, 99 of 148 HIT+MISS events share a source with the timing points (RLF line 66), so those are reported separately.
- **Data, downloads, compute:** All on disk. One pass per fire plus one field run each: minutes.
- **Plain version:** A fire cannot jump faster than its fastest run, so the earliest time each road can be blocked is later than the loosest guess.
- **One figure:** Map of Camp road cells coloured by minutes gained (E' - E), with documented blockings as dots; inset: 218/941 before and after.
- **Why existing tools do not do it:** Robust path work assumes independent perturbations (Enright 2024, StochSIPP); arrival-time retrieval gives point estimates (Mandel 2019, Farguell 2021). A5 pending. A5: the system's guarantee is only as good as the arrival raster, and no operational tool states an arrival error rate.
- **How crowded:** Low. Robust temporal paths (theory) and arrival-time retrieval (remote sensing) are separate groups.
- **Risk, and what a negative result still shows:** Spotting breaks the spread-rate bound (Camp spots 1 to 5 km ahead, Lareau 2026). A coverage failure is a result: it measures how often ember-led blocking outruns a front-speed bound, which feeds F-c.
- **Score:**
  - changes an evacuation decision (x3): 5. Moves the robust leave-by and the headline 218 vs 513 swing.
  - gap is real after the kill search (x3): 4. ALIVE (narrowed, K3): per-pixel arrival spread exists (Shaddy 2025), but no spread-rate tightening, contradiction flag or road coverage test found. (draft 3)
  - test can fail and runs on public data (x2): 4. Coverage against documented blockings can fail; contradictions can appear.
  - a starting version fits in two nights (x2): 5. One pass plus existing field and checker; one night.
  - fits the system and the EAEV question (x2): 5. Attacks the system's main stated weakness, observation width.
  - one sentence and one picture (x2): 4. Simple idea, needs one map.
  - not crowded (x1): 4. Two separate communities; none joins them per road.
  - low risk (x1): 3. Spotting and the choice of v.
  - Total: 70 of 80.

### 3. D-a: Detection requirements derived from leave-by times on real fires  (score 68 of 80; draft 68)

- **Layers:** detection, cross. **Merged from:** D-a + A1 G1 + D-b (ignition interval) + A1 G5 (false-alarm budget, as one axis).
- **Gap:** No checked work derives the revisit time, delivery delay, smallest detectable burned area and false-alarm rate a sensor needs so that a stated share of communities on real fires and real road graphs gets an evacuation order before its leave-by time; the one coupling of detection to evacuation found (Budden 2018) places ground sensors on simulated impact maps and varies none of these four parameters.
- **Closest work and what each lacks:**
  - Budden, Zhong, Almashor and Steer 2018 (doi 10.1504/ijem.2018.090887, abstract, K1): ground-sensor placement from impact maps built with fire progression, evacuee behaviour and traffic simulation (Mount Dandenong); no revisit, delay, size or false-alarm sweep, no real fire replay, no per-community leave-by time.
  - Hope et al. 2024 WildFireSat cost-benefit (doi 10.1371/journal.pone.0302699, abstract, K1): avoided costs of a mission; no warning time per community, no sensor sweep.
  - Fierens 2009 (doi 10.1071/wf07137, abstract, K1): time to detection and burned area at detection vs sensor count; no warning or evacuation outcome.
  - Puech 2026 (arXiv 2609.18556, abstract): drone siting and routing scored by share detected within 1 h on 3,693 California ignitions; the target is a fixed hour, not a community leave-by time.
  - Schmidt 2020, GOES-R ABI FDC ATBD v2.7 (read): latency 266 s and about 0.004 km2 at 800 K are product requirements; nothing links them to warning outcomes.
  - Kalogeropoulos and Rein 2026 (doi 10.1016/j.firesaf.2026.104912, abstract): under rapid spread the trigger boundaries lie beyond practical detection distances; one fire, no sensor parameters varied.
  - Kalogeropoulos et al. 2023 k-PERIL (doi 10.1016/j.firesaf.2023.103854, abstract): stochastic trigger boundaries vary wind, weather and fuel; the abstract does not include detection delay or revisit.
  - Wilson 2026 (doi 10.1016/j.pyro.2026.100034, abstract) asks for efficacy as a function of sensor specs but gives no method; FireSat blog (17 Mar 2025) and Portge 2026 (EGU abstract) state revisit and size targets with no outcome link.
  - A4: an OpenAlex keyword search for OSSE plus wildfire detection returned 0 records; nearest are Coppo 2015 (doi 10.1016/j.rse.2015.02.016, simulated geostationary detection) and LeVine 2022 NOS-T FireSat+ testbed (doi 10.1109/IGARSS46834.2022.9883290, metadata), neither scored by an evacuation outcome.
- **Kill search:** **ALIVE (narrowed)** (K1; RUN/work/K1/KILL_RESULTS.md).
  - Queries: OpenAlex semantic: wildfire detection latency satellite evacuation warning time simulation communities (50 hits); OpenAlex keyword: (wildfire OR bushfire) AND detection delay/time AND (evacuation OR warning) AND (trigger OR lead time) (34 hits; found Budden 2018); OpenAlex semantic: sensor network placement wildfire evacuation time available communities detection (50 hits); alphaXiv: detection delay or revisit vs evacuation lead time (16 hits); WebSearch x2 (constellation requirements, value of information; found Hope 2024).
  - Result: No work sweeps revisit, delay, smallest fire and false-alarm rate against community leave-by times on real fires and roads. Detection has been coupled to simulated evacuation impact once (Budden 2018, ground sensors, one synthetic case), so the card must not say no one has linked detection to evacuation.
  - Evidence: 10.1504/ijem.2018.090887; 10.1371/journal.pone.0302699; 10.1071/wf07137.
  - What remains: Sweep of revisit, delay, smallest area and false-alarm rate scored by share of communities ordered before leave-by on real fires and roads, with an observed-detection check.
- **Decision it changes:** Latest time to issue an order per community, and which sensor spec is worth paying for. The number that moves: share of communities with order time before leave-by time, as a function of revisit, delay, size and false alarms.
- **My current status:** No detection module in the routing chain (A0 SYSTEM_INVENTORY section 6). Leave-by per community exists on 4 fires: /Users/jp/Desktop/wfg-road-lost-first/fires/*/out/runs/{U40,E40}. GOES FDC files on disk for Camp (408), Palisades (2,216), Eaton (2,483) under /Users/jp/Desktop/wfg-road-lost-first/raw/. Ignition interval (D-b) reduces to the last clear look by monotonicity of the exact field (RUN/wildfireguardian/research/kcf-theorem/THEOREM.md Theorem 1). (system has: none)
- **Solution (simplest version):** Simplest version: a sensor simulator on the observed arrival windows. Burned area at time t comes from the per-cell windows (earliest and latest bound runs). A sensor with revisit R, delay D and smallest area A detects at the next scan after area exceeds A, plus D; the ignition interval is the last clear look to detection, and the worst case is the last clear look. Order time = detection + a stated decision delay. Sweep (R, D, A) and report the share of communities with order before leave-by. False alarms enter as unnecessary orders per community per season at a given alarm rate.
- **Test:** Data: Camp 2018, Creek 2020, Palisades 2025, Eaton 2025 (the 4 kept RLF fires; 941 reached communities in /Users/jp/Desktop/wfg-road-lost-first/results/communities.csv); GOES FDC for Camp, Palisades, Eaton. Baselines: polar only (2 looks per day from real overpass times), GOES as specified in the ATBD. Metric: share of communities with order before leave-by; simulated vs observed GOES initial detection time. Pass marks (fixed before running): (1) simulator check: with ATBD parameters, simulated GOES detection within 30 min of the observed FDC detection on at least 2 of 3 fires; (2) transfer: the (R, D, A) curve fitted on Camp and Creek predicts the share on Palisades and Eaton within 10 percentage points. Sample: 4 fires, 941 communities, clustered by fire (fire bootstrap). Leakage guard: curve fixed on Camp and Creek before Palisades and Eaton are scored; no sealed fire; Kincade 2019 (Lindley 2020) used as literature only.
- **Data, downloads, compute:** All on disk (RLF windows, graphs, GOES FDC, FIRMS). No downloads. Sweep of about 500 (R, D, A) points x 4 fires; each point reuses the existing leave-by fields, so minutes on this Mac.
- **Plain version:** How fast and how small must a satellite see a fire so that each town still gets its order before its leave-by time?
- **One figure:** Heat map: revisit (x) by delay (y), colour = share of communities warned before leave-by, with GOES, VIIRS, FireSat target marked.
- **Why existing tools do not do it:** Detection studies score pixels or delay after visible smoke (A1 section 3). A5: 14 of 30 operational rows state no delay; KMA reports fires under 1 ha found 9.8% of the time with 8 satellites (2025, 205 fires); FireSat's 20 min is for the full constellation. No product page links a sensor spec to a warning outcome.
- **How crowded:** Moderate. Detection requirement work exists (Puech 2026, constellation trade-offs Shah 2019, Memis 2023) and trigger work (Kalogeropoulos 2023, 2026), but A1 found none joining them on real roads.
- **Risk, and what a negative result still shows:** Observation width dominates leave-by on these fires (RLF: 513 vs 218 of 941), so the curve may be flat inside the window uncertainty. A negative result still shows that sensor speed is not the limiting layer on these fires, which feeds C-a.
- **Score:**
  - changes an evacuation decision (x3): 5. Sets order times and the sensor spec; directly the Part D question.
  - gap is real after the kill search (x3): 4. ALIVE (narrowed, K1): Budden 2018 couples ground sensors to simulated evacuation impact; no sweep of sensor specs against leave-by on real fires found. (unchanged)
  - test can fail and runs on public data (x2): 3. Simulator check against observed GOES detection and a cross-fire transfer can both fail; only 4 fires.
  - a starting version fits in two nights (x2): 4. All data on disk; reuses leave-by fields; simulator is small.
  - fits the system and the EAEV question (x2): 5. Feeds leave-by directly; it is Part D of tonight's plan.
  - one sentence and one picture (x2): 5. One sentence and one heat map; judges see the link from satellite to town.
  - not crowded (x1): 4. Pieces exist in two separate communities, not joined.
  - low risk (x1): 3. Window width may swamp the signal; transfer across 4 fires is thin.
  - Total: 68 of 80.

### 4. F-b: Directional per-road arrival safety buffer with fire-level conformal miss rate  (score 61 of 80; draft 58)

- **Layers:** forecast, routing. **Merged from:** F-b + A2 G-F1. PARTLY CLOSED by the user's kcf-margin (fire-level radial conformal) and S-D9 addendum 5.4 (fire-level CRC on pixels, cohort R).
- **Gap:** Fire-level (two-layer) conformal sets exist as statistics (Dunn 2022) and pixel-level conformal risk control exists for spread maps (Dayan 2026), but no checked work sets a lower bound on fire arrival time at each road segment by split conformal with the fire as the exchangeable unit and a direction-aware score, with its miss rate tested on held-out fires.
- **Closest work and what each lacks:**
  - Dayan 2026 (read): CRC on NDWS, 94.7% coverage at 14.9% flagged; pixels pooled, no fire-level split, no arrival time, no roads.
  - Dunn, Wasserman and Ramdas 2022 (doi 10.1080/01621459.2022.2060112, abstract, K2): conformal sets for grouped (two-layer) data; the method this card applies; no hazard use.
  - Yu 2026 fireuq toolkit (doi 10.5281/zenodo.24796913, metadata and abstract, K2): calibration and conformal audits on wildfire and NDWS outputs; no arrival times, no roads.
  - User's kcf-margin: fire-level split conformal, 3.8 km at 5 h; radial; missed 11 hours on 25 March 2025.
  - S-D9 addendum 5.4: fire-level CRC for warning zones on cohort R; pixels, 6 fires cannot verify it.
  - Shaddy 2026 flow matching (arXiv 2603.26975, abstract): arrival-time samples scored against WRF-SFIRE, no coverage guarantee.
  - Kalogeropoulos and Rein 2026 (abstract): ensemble triggers, one fire, no miss-rate test.
- **Kill search:** **ALIVE (application only)** (K2; RUN/work/K2/KILL_RESULTS.md).
  - Queries: alphaXiv: conformal prediction or conformal risk control for spread, arrival time or perimeter, per fire or per location (9); OpenAlex keyword: conformal prediction wildfire OR conformal risk control fire spread OR conformal fire perimeter, since 2019 (23 hits); WebSearch: conformal fire arrival time with held-out fires (10); OpenAlex semantic: distribution-free interval for hazard arrival time with grouped exchangeability (10).
  - Result: Fire-level (two-layer hierarchical) conformal sets are published as statistics (Dunn, Wasserman, Ramdas 2022). Pixel-level CRC for evacuation mapping exists (Dayan 2026). A conformal audit toolkit exists (Yu 2026 fireuq). None gives arrival lower bounds at road segments with a direction-aware score and a held-out-fire miss rate.
  - Evidence: arXiv:2603.22331; doi:10.1080/01621459.2022.2060112; doi:10.5281/zenodo.24796913.
  - What remains: Road-segment arrival lower bound with a directional score and held-out-fire miss rate; cite Dunn 2022 as the method and claim only the application.
- **Decision it changes:** Leave-by per community through the earliest blocking of its exit road. The number that moves: held-out share of road cells reached before the bound, and median buffer minutes; secondary: Camp passable reports marked blocked (old margin 22 of 23).
- **My current status:** RUN/wildfireguardian/research/kcf-margin/ (RESULTS.md, derived/gofer_reach.csv.gz); RUN/wildfireguardian/research/kcf-abstain/; S-D9 sd9bench/crc.py; RUN/wildfireguardian/research/kcf-camp/RESULTS.md line 62 (FAIL on specificity). (system has: partial)
- **Solution (simplest version):** Simplest version: nonconformity = reach along the wind-relative bearing of each road cell divided by forecast reach in that sector; conformal quantile over held-in fires; arrival bound per road cell; run the field.
- **Test:** Data: GOFER H-dev (10 fires, hourly) and fit fires for the conformal set; RLF 4 fires as held-out test. Baseline: radial kcf-margin. Pass mark: mean held-out per-fire miss at most alpha + 0.05 at alpha 0.1, and median buffer smaller than radial at equal miss. Leakage guard: read H-dev rows only by allowlist (the derived file also holds 7 H-test fires, which stay sealed); Uiseong descriptive only.
- **Data, downloads, compute:** GOFER H-dev on Zenodo (keyless) if not on disk; check before building. Hours.
- **Plain version:** A safety buffer that is wider downwind and narrower upwind, tested on fires it never saw.
- **One figure:** Polar plot of buffer by wind-relative bearing, radial buffer overlaid; per-fire miss rates.
- **Why existing tools do not do it:** CRC work is per pixel (Dayan 2026). A5: no forecast product page read (WFDSS, Technosylva, ELMFIRE/Pyrecast, Prometheus, Spark) states an error rate for arrival time at a road or house; AFAC notes many experts do not yet trust models for critical operations without manual checks.
- **How crowded:** Rising: conformal and UQ for spread (Dayan 2026, Funk 2026, Yu 2026).
- **Risk, and what a negative result still shows:** Few fires (10 + 4); the guarantee cannot be verified at this n (S-D9 5.4 says so for 6).
- **Score:**
  - changes an evacuation decision (x3): 5. Sets blocking times that drive leave-by.
  - gap is real after the kill search (x3): 3. ALIVE for the application (K2): method published (Dunn 2022); road-segment directional bound with held-out-fire miss rate not found. (draft 2)
  - test can fail and runs on public data (x2): 4. Held-out miss rate can fail.
  - a starting version fits in two nights (x2): 3. Needs data check for H-dev and a sealed-row filter.
  - fits the system and the EAEV question (x2): 5. Replaces the radial margin in the product.
  - one sentence and one picture (x2): 4. Polar plot explains it.
  - not crowded (x1): 2. Conformal wildfire work is growing.
  - low risk (x1): 3. Small n.
  - Total: 61 of 80.

### 5. C-a: End-to-end error budget: which layer moves leave-by most  (score 61 of 80; draft 61)

- **Layers:** cross, detection, forecast, routing, evacuation. **Merged from:** C-a as given.
- **Gap:** No checked work splits the error in a community's warning margin (leave-by minus order time) on real wildfires into the parts due to detection delay, spread-forecast error, road-blocking rule and departure delay; flood warning-chain valuation (Verkade and Werner 2011) and a no-fire drill sensitivity study (Gwynne 2023) give the framing but not this split.
- **Closest work and what each lacks:**
  - Gwynne, Ronchi, Wahlqvist et al. 2023 (doi 10.1007/s10694-023-01371-1, abstract, K2): Roxborough Park drill; WUI-NITY results driven mostly by pre-evacuation time; no fire, so departure layer only.
  - Verkade and Werner 2011 (doi 10.5194/hess-15-3751-2011, abstract, K2): flood forecasting, warning and response chain valued with forecast error; economic loss, no split of a time margin by layer.
  - Maranghides et al. 2023 NIST TN 2252 (doi 10.6028/nist.tn.2252, abstract, K2): Camp notification, evacuation and fire timelines; descriptive, one fire.
  - Shahparvari 2026 (doi 10.2139/ssrn.7560932, abstract): ranks bushfire sensing channels by decision regret removed per cost; transport plans in synthetic settings, no fire arrival or leave-by.
  - Kalogeropoulos and Rein 2026 (abstract): ensemble of 5 spread models for triggers on one fire; forecast layer only, detection delay not mentioned.
  - Lopez et al. 2018 (doi 10.1016/j.wace.2018.03.006, abstract) and Regnier 2008 (doi 10.1287/mnsc.1070.0764, metadata): decision value of forecasts; not wildfire.
  - Wilson 2026 and Pascolini-Campbell 2026 (abstracts): call for efficacy vs specs and integrated systems; no budget method.
  - User's own: RLF (observation width moves the share from 23% to 55%) and kcf-validate twin (perfect detections changed 12 misses to 11, own simulator), per A4.
- **Kill search:** **ALIVE** (K2; RUN/work/K2/KILL_RESULTS.md).
  - Queries: OpenAlex semantic: decomposing wildfire evacuation warning time into detection, notification, spread uncertainty and traffic (15); alphaXiv: end-to-end uncertainty propagation across the wildfire warning chain (15); OpenAlex semantic: value of information of the early warning chain, detection vs forecast vs response delays (12); WebSearch x2: WUI-NITY sensitivity to detection time and warning delay; Camp Fire warning timeline decomposition.
  - Result: Flood warning-chain valuation exists (Verkade and Werner 2011) and evacuation-side sensitivity exists (Gwynne 2023 drill: results driven mostly by pre-evacuation time, no fire). NIST TN 2252 gives Camp timelines, descriptive only. No work splits a wildfire warning margin on real fires into detection, forecast, road-blocking and departure parts.
  - Evidence: doi:10.1007/s10694-023-01371-1; doi:10.5194/hess-15-3751-2011; doi:10.6028/nist.tn.2252.
  - What remains: Whole gap for wildfire; the claim is limited to wildfire, real fires and a time-margin budget, since flood work supplies the framing.
- **Decision it changes:** Which layer to invest in, and the safety buffer each layer needs. The number that moves: variance share of the warning margin by layer.
- **My current status:** Layer inputs on disk for Camp (GOES, FIRMS, windows, NIST events, graph). No cross-layer analysis exists; CD fire_ensemble.py is simulated worlds only (A0 section 3). (system has: partial)
- **Solution (simplest version):** Simplest version: one-at-a-time and Sobol main-effect shares. Perturb each layer by its measured error: detection delay (D-a simulator vs observed GOES), forecast (F-a errors), blocking rule (cell contact vs NIST passable and blocked reports), departure delay (published spread); recompute margins with the exact field.
- **Test:** Data: Camp, Palisades, Eaton (GOES available). Metric: share of margin variance per layer. Pass mark (can fail): the layer ranking fixed on Camp holds on Palisades and Eaton (same top layer); otherwise the budget is fire-specific. Sample: 3 fires. Leakage guard: error distributions taken from sources or other fires, never from the fire being scored.
- **Data, downloads, compute:** On disk; a few thousand field runs, hours on this Mac.
- **Plain version:** If you could fix only one part of the chain, which one would buy the most minutes for the town?
- **One figure:** Stacked bar per fire: share of margin uncertainty from detection, forecast, blocking rule, departure delay.
- **Why existing tools do not do it:** Each layer is benchmarked alone (A1, A2, A3 section 2). A5: no forecast product page read (WFDSS, Technosylva, ELMFIRE/Pyrecast, Prometheus, Spark) states an error rate for arrival time at a road or house; AFAC notes many experts do not yet trust models for critical operations without manual checks.
- **How crowded:** Low on real wildfires (A4: no wildfire work found that carries detection, forecast and road-blocking uncertainty into an order time); VOI work exists in hurricanes and humanitarian forecasting.
- **Risk, and what a negative result still shows:** Depends on D-a and F-a pieces; error distributions are rough. A null (one layer dominates everywhere) is still useful.
- **Score:**
  - changes an evacuation decision (x3): 4. Tells which layer to improve; indirect for a single order.
  - gap is real after the kill search (x3): 4. ALIVE (K2) for wildfire; flood warning-chain work supplies the framing, so the claim is narrowed to a time-margin split on real fires. (unchanged)
  - test can fail and runs on public data (x2): 3. Ranking stability across fires can fail; 3 fires.
  - a starting version fits in two nights (x2): 3. Needs D-a and F-a pieces running.
  - fits the system and the EAEV question (x2): 5. The whole chain is the user's system.
  - one sentence and one picture (x2): 4. One stacked bar.
  - not crowded (x1): 4. Thin.
  - low risk (x1): 3. Depends on other builds.
  - Total: 61 of 80.

### 6. R-c: Certified refuge with the longest safe time once roads are lost  (score 58 of 80; draft 62)

- **Layers:** routing, evacuation. **Merged from:** R-c + A3 G2.
- **Gap:** Evacuate-or-refuge choice by available time (Cova 2011) and firefighter routing to a safety zone with a prediction margin (Sheng 2024) exist, and NIST documents 31 ad hoc Camp refuge areas (Link and Maranghides 2026); no checked work picks, for a civilian origin whose shelters are no longer reachable, the refuge reachable before blocking that stays tenable longest under a stated separation rule, with a witness and an independent check, on real fire timing.
- **Closest work and what each lacks:**
  - Cova, Dennison and Drews 2011 (doi 10.3390/su3101662, abstract, K1): assigns households to evacuate, refuge or home by fire intensity, available time and refuge quality; one illustrative case, no time-dependent road blocking, no tenability end time, no certificate.
  - Sheng et al. 2024 (doi 10.1071/wf23166, abstract, K1): firefighter escape routes to a safety zone with a safety window from predicted growth; not civilian roads, no choice among many refuges, no certificate.
  - Link and Maranghides 2026 (doi 10.1071/wf25312, abstract, K1): 31 ad hoc Camp refuge areas; calls for pre-planned selection; no selection method or tenability timing. NIST TN 2252 (doi 10.6028/NIST.TN.2252) holds the Camp refuge events.
  - Kwon, Kim and Han 2025 (W48, doi 10.3390/systems13121125, abstract): static two-tier shelter design in a Korean county; no time-dependent blocking.
  - Han et al. 2025 (W49, arXiv 2506.06803, abstract): shelter access and capacity after Palisades and Eaton; no routes under blocking.
  - Opasanon and Miller-Hooks 2009 Safest Escape (W23, abstract): maximises arrival probability; no refuge tenability deadline.
  - Butler and Cohen 1998 (W46, abstract) and Butler 2014 review (W47): safety-zone size from radiant heat; no fire timing and no route.
  - Campbell 2019 Escape Route Index (W44, read): travel-rate index for firefighters; no fire timing.
- **Kill search:** **PARTLY CLOSED** (K1; RUN/work/K1/KILL_RESULTS.md).
  - Queries: OpenAlex semantic: wildfire temporary refuge or safety zone selection when routes are blocked, time-dependent spread (50 hits); OpenAlex keyword: (wildfire OR bushfire) AND (safer place OR last resort OR refuge OR safety zone) AND (routing OR network OR optimization) AND (fire spread OR arrival time) (7 hits); OpenAlex semantic: firefighter escape route to safety zone with predicted fire arrival (50 hits; Sheng 2024); alphaXiv: reachable refuge that stays tenable longest (14 hits); WebSearch: temporary refuge area selection model (10 hits).
  - Result: Closed parts: evacuate vs shelter-in-refuge choice by available time and refuge quality (Cova 2011, one illustrative case); routing to a safety zone with a fire-prediction safety window, for firefighters (Sheng 2024); Camp refuge events documented, 31 ad hoc refuge areas, with a call for pre-planned selection (Link and Maranghides 2026). Steer 2017 (Fire Safety J. 94) is an unread lead.
  - Evidence: 10.3390/su3101662; 10.1071/wf23166; 10.1071/wf25312.
  - What remains: Per-origin civilian choice among many refuges by longest tenable time on real fire timing and blocked roads, with witness and checker, tested against NIST refuge and burnover events.
- **Decision it changes:** What to tell a community whose road is already lost, and by when to move. The number that moves: share of road-lost RLF communities with a certified refuge and at least 15 min to spare.
- **My current status:** Exact field with shelter targets: RUN/wildfireguardian/research/kcf-theorem/. Radiative constants in /Users/jp/Desktop/wfg-exp-coupled-defense/src/korean_fuel_physics.py, 23 of 76 UNSOURCED per strategy file (A0 section 7); Q_VAN_CRIT unsourced. Own preprint covers destination opening intervals (doi 10.20944/preprints202610.1837.v1, A3 refs). (system has: partial)
- **Solution (simplest version):** Simplest version: candidate refuges from OSM (parking, parks, water) in the extracts on disk; each refuge untenable from the earliest arrival at any cell within a separation distance (4x an assumed flame height, Butler and Cohen rule); the existing field with refuges as targets whose open interval ends at untenability; pick the refuge maximising slack; same checker.
- **Test:** Data: Camp 2018 graph, windows, communities; NIST NETTRA table (/Users/jp/Desktop/wfg-road-lost-first/fires/camp_2018/checks/nettra_table_a2_parsed.csv: 2,664 rows, 453 flagged TRA, my count tonight); 26 BURNOVER and 117 ENTRAPMENT events in inputs/events.csv. Metric: contradictions (a documented burnover or entrapment at a refuge inside the interval the model calls tenable); share of road-lost communities with a certified refuge. Pass mark: contradictions at most 5% of refuge-events matched within 300 m; checker rejects 0. Sample: Camp only (plus Palisades, Eaton if OSM extracts exist). Leakage guard: separation rule and flame height fixed from W46 before reading NIST events; TRA locations not used to choose refuges.
- **Data, downloads, compute:** On disk (OSM pbf for Butte and Plumas). One night for refuge extraction and a field run.
- **Plain version:** When the road out is already blocked, find the nearest open place you can still reach that stays safe the longest.
- **One figure:** Camp map: road-lost communities with arrows to their certified refuge, coloured by minutes to spare; NIST TRA points overlaid.
- **Why existing tools do not do it:** Shelter work is static (W48, W49); escape-route work has no fire timing (W44, W46). A5: the Korean shelter lookup lists civil defence shelters, not wildfire-specific ones (Newsis 30 Mar 2025; Kyunghyang 27 Aug 2025).
- **How crowded:** Low on time-dependent refuge choice; moderate on shelter siting.
- **Risk, and what a negative result still shows:** Tenability rests on an assumed flame height and unsourced radiative constants; NIST TRA matching is coarse. A negative result shows the refuge rule is not supported by documented events.
- **Score:**
  - changes an evacuation decision (x3): 4. Changes the instruction for road-lost places, the EAEV failure case.
  - gap is real after the kill search (x3): 3. PARTLY CLOSED (K1): refuge-vs-evacuate by available time (Cova 2011) and safety-zone routing with margins (Sheng 2024) exist; per-origin tenable-time choice with certificate remains. (draft 4)
  - test can fail and runs on public data (x2): 3. Contradiction test against NIST events can fail; one fire.
  - a starting version fits in two nights (x2): 3. OSM refuge extraction plus tenability rule; tight but feasible.
  - fits the system and the EAEV question (x2): 5. Natural next step after 'the last road is blocked before the fire arrives'.
  - one sentence and one picture (x2): 5. Clear story and picture.
  - not crowded (x1): 3. Three groups now named (Cova; Sheng; NIST Maranghides), plus an unread lead (Steer 2017). (draft 4)
  - low risk (x1): 2. Tenability constants are weak.
  - Total: 58 of 80.

### 7. E-a: Order-by time from leave-by time minus observed departure delay  (score 57 of 80; draft 60)

- **Layers:** evacuation, routing. **Merged from:** E-a as given.
- **Gap:** The trigger-buffer rule (order when fire travel time equals evacuation time, with departure-time distributions and evacuation-time percentiles) exists (Li, Cova and Dennison 2018; Kalogeropoulos 2024); missing are an order-by time taken from a leave-by time set by the last road blocked, delay percentiles from observed post-fire data rather than assumed distributions, and a comparison with documented order times across several US fires.
- **Closest work and what each lacks:**
  - Li, Cova and Dennison 2018 (doi 10.1007/s10694-018-0771-6, author reprint read, K3): departure time after warning drawn from a normal distribution chosen for convenience; evacuation times at 25, 50, 75 and 95% evacuated set the trigger buffers; no observed delay, no documented orders, no road blocking.
  - Mejrissi et al. 2026 package (doi 10.5281/zenodo.23548251, read, K3): table R2 places 2024 Attica cell-broadcast order times beside model order epochs; one region, simulated scenarios, no road-blocking leave-by.
  - Zhao et al. 2022 (doi 10.1016/j.trd.2022.103277, metadata, K3): departure timing from large-scale GPS data; possible observed delay source; fire not confirmed (if Kincade, literature only).
  - Mitchell et al. 2022 PERIL (doi 10.1016/j.ssci.2022.105914, abstract): triggers from spread time plus evacuation time and a safety factor; no observed delay distribution, no scoring against documented orders.
  - Liu, Ghoreishi, Wang and Lindell 2026 (doi 10.2139/ssrn.7082284, abstract truncated): three-level notification timing by fire spread simulation; no comparison with documented orders seen.
  - Sun et al. 2024 (doi 10.1016/j.ssci.2024.106557, read): delay after the zone's order, block-group medians mean 2.684 h (SD 3.500 h, n = 135); Kincade, literature only (sealed fire).
  - Grajdura, Qian and Niemeier 2021 (doi 10.1016/j.ssci.2021.105258, NCST version read): Camp survey n = 397, means and medians of clock times, no delay percentiles; names order timing vs preparation time as future work.
  - Kalogeropoulos et al. 2024 Mati (doi 10.1016/j.ssci.2024.106691, abstract, K3): probabilistic spread and evacuation times with a safety factor on one real fire; full text unread.
- **Kill search:** **PARTLY CLOSED** (K3; RUN/work/K3/KILL_RESULTS.md).
  - Queries: OpenAlex semantic: order timing from fire arrival minus evacuation time and observed departure delay, compared with actual order times (50 hits); OpenAlex keyword: (wildfire OR bushfire) AND evacuation AND (trigger OR warning time OR order time) AND (departure time OR pre-evacuation OR departure delay) (1 hit); OpenAlex semantic: WUI-NITY trigger buffer response time distribution; dire evacuation safety factor (50 hits each); Web x2: PERIL safety factor and response time distribution; Kalogeropoulos Mati safety factor.
  - Result: Closed parts: the trigger-buffer rule with departure-time distributions and evacuation-time percentiles (25, 50, 75, 95% evacuated) (Li, Cova, Dennison 2018, read); probabilistic spread and evacuation times with a safety factor on a real fire (Kalogeropoulos 2024, Mati); documented cell-broadcast order times placed beside model order epochs on a real fire (Mejrissi 2026 package, table R2, Attica 2024).
  - Evidence: doi:10.1007/s10694-018-0771-6; doi:10.1016/j.ssci.2024.106691; doi:10.5281/zenodo.23548251.
  - What remains: Order-by from a leave-by time set by the last road blocked; delay percentiles from observed post-fire data (Zhao 2022 GPS is a possible source, literature only); comparison with documented order times across several US fires.
- **Decision it changes:** Order-by time per zone. The number that moves: minutes between order-by and leave-by, and the share of zones whose model order-by lies before documented order times (reported, not judged).
- **My current status:** Leave-by per community on 4 fires (RLF). Roadlayer stages at 5 h and 8 h thresholds, not from delay data (RUN/wildfireguardian/product/wfg-roadlayer/README.md lines 6 to 19). A4 order_times.csv (unfinished) has documented order times for Camp, Palisades, Eaton, Lahaina. RUN/wildfireguardian/research/kcf-validate/RESULTS.md row 2c already compares 13 official Korean order times with the model's road-cut time (no delay term), per A4. (system has: partial)
- **Solution (simplest version):** Simplest version: order-by = leave-by minus the p-th percentile of departure delay, with p in {50, 75, 90}; delay distribution taken from published surveys only; report order-by as a time interval over the E/U bounds.
- **Test:** Data: RLF leave-by; A4 order_times.csv (Camp NIST TN 2135 Table 10, Palisades LAFD, Eaton, Lahaina); delay distributions as a stated sweep, anchored on published numbers (Camp survey 93 min gap of means; Kincade block-group medians, literature only). A4 found no published individual delay percentiles in minutes, so p50 and p90 are assumptions, labelled as such. Metric: order-by minus documented order time per zone, and the delay at which the sign flips. Pass mark (can fail): the delay term moves order-by by more than the E/U width for at least 25% of zones at delay 60 min; otherwise the delay term is not decision-relevant on these fires. Sample: about 10 documented orders. Leakage guard: no Kincade data opened; sweep fixed before scoring; output is model output, not a judgement of anyone.
- **Data, downloads, compute:** On disk plus A4 tables; minutes.
- **Plain version:** Tell people to go early enough that the usual delay before they actually leave still fits before the last road is blocked.
- **One figure:** Timeline per Camp zone: leave-by interval, order-by interval for p50/p90, documented order time.
- **Why existing tools do not do it:** A5 (FIELD_OPERATIONAL.md section 4, vendor and agency pages read 8 Dec 2026): among 8 evacuation systems the strongest outputs are clearance times (Ladris, Perimeter, Genasys Traffic AI), turn-by-turn routes and NIFoS staged thresholds (prepare 8 h, leave 5 h before the predicted fire line); none of the pages describes a per-place leave-by time from blocked roads, a route guarantee or an error rate. The products may do more than their pages say. Korean text reform (Aug 2025) adds a when-where-how template but no timing standard (A5).
- **How crowded:** Moderate to high: trigger groups (Cova, Dennison, Li; Rein, Kalogeropoulos, Ronchi, Mitchell) and behaviour groups (Kuligowski, Lovreglio, Zhao, Wong, Lindell).
- **Risk, and what a negative result still shows:** Delay percentiles may not exist in published form (A4 so far). Documented order times are few. Wording risk: must not judge responders; the comparison is model output only.
- **Score:**
  - changes an evacuation decision (x3): 5. It is the order time itself.
  - gap is real after the kill search (x3): 2. PARTLY CLOSED (K3): trigger buffers with departure percentiles (Li 2018) and documented-order comparison (Mejrissi 2026) exist; leave-by from blocked roads and observed delays remain. (draft 3)
  - test can fail and runs on public data (x2): 2. Few documented orders; delay percentiles may be missing; pass mark is a relevance test.
  - a starting version fits in two nights (x2): 4. Arithmetic on existing outputs once delay numbers exist.
  - fits the system and the EAEV question (x2): 5. Turns leave-by into the order the user would show.
  - one sentence and one picture (x2): 5. Very easy to explain.
  - not crowded (x1): 2. Two active groups (triggers, behaviour).
  - low risk (x1): 2. Data gap and wording risk.
  - Total: 57 of 80.

### 8. R-e: Checker that rebuilds road blocking from raw raster and geometry  (score 57 of 80; draft 60)

- **Layers:** routing. **Merged from:** A3 G5 (new).
- **Gap:** The certificate checker trusts the solver's own blocking intervals, so self-consistent wrong certificates pass (5 of 5 planted, AUD); no checker in the literature rebuilds blocking times from the arrival raster and road geometry independently of the solver pipeline.
- **Closest work and what each lacks:**
  - McConnell et al. 2010 Certifying algorithms (W24, abstract): checkers trust the input instance.
  - Mehlhorn and Naher 1998 LEDA program checking (W25, title only).
  - Abdulaziz, Mehlhorn and Nipkow 2019 (W26, abstract): verified checker code, not the input pipeline.
  - StochSIPP 2026 (W10, read): 'certified-safe' assumes the supplied intervals are true.
  - Ronchi et al. 2023 (doi 10.1007/s11069-023-05913-2, abstract, K1): 24 verification tests for WUI evacuation models, 5 on layer interactions; no per-run certificate check, no blocking rebuild from the raster.
  - Alkassar et al. 2011 (doi 10.1524/itit.2011.0655, abstract, K1): checker tests that the witness proves the output for input x; does not check that x was built correctly.
- **Kill search:** **PARTLY CLOSED** (K1; RUN/work/K1/KILL_RESULTS.md).
  - Queries: OpenAlex semantic: certifying algorithm checker that also validates the input instance or preprocessing pipeline (50 hits); WebSearch: independent verification of evacuation route plan, recompute road blocking from raster (10 hits; Ronchi 2023); OpenAlex title: N-version programming (106 hits); OpenAlex semantic: certified shortest path under time windows with independently recomputed edge availability (50 hits).
  - Result: Independent re-implementation to cross-check a pipeline is standard practice (N-version programming, Lyu and He 1993, metadata only). WUI evacuation models have a verification protocol with layer-interaction tests (Ronchi 2023). Certifying-algorithm checkers check the witness against a given input, not the input build (Alkassar 2011). No wildfire certificate checker rebuilds blocking from the raster.
  - Evidence: 10.1007/s11069-023-05913-2; 10.1524/itit.2011.0655; 10.1109/24.229486.
  - What remains: A second, separately written blocking builder inside this system's checker, tested on planted input errors. Little is new as a method; the value is to this system.
- **Decision it changes:** Whether a shown leave-by time can be trusted when the blocking builder has a bug. The number that moves: share of planted data errors caught.
- **My current status:** RUN/wildfireguardian/research/kcf-theorem/checker.py (172 lines); /Users/jp/Desktop/wfg-exp-coupled-defense/verify_coupled_certificate.py; AUD/REPORT.md line 12: verifier not data independent. (system has: partial)
- **Solution (simplest version):** Simplest version: a second, separately written blocking builder (raster plus road polylines plus margin) inside the checker; recompute each certificate's intervals and compare.
- **Test:** Data: 126 CD certificates, RLF certificates, AUD planted cases plus 20 new planted errors (shifted cell, wrong margin, dropped edge). Pass mark: 100% planted errors rejected and 0 false rejections on existing valid certificates. Leakage guard: new builder written without reading the solver's builder code.
- **Data, downloads, compute:** On disk; one night.
- **Plain version:** Check the answer from the raw fire map, not from the solver's own notes.
- **One figure:** Confusion table: planted errors caught vs valid certificates accepted, old checker vs new.
- **Why existing tools do not do it:** Certifying-algorithm work checks outputs against a trusted instance (W24 to W26).
- **How crowded:** Low in wildfire; certifying algorithms are a known field.
- **Risk, and what a negative result still shows:** Low. Engineering more than research; a judge may see it as hygiene.
- **Score:**
  - changes an evacuation decision (x3): 2. Protects every leave-by but does not change one by itself.
  - gap is real after the kill search (x3): 2. PARTLY CLOSED (K1): design diversity is standard practice; only the use inside this checker remains. (draft 3)
  - test can fail and runs on public data (x2): 5. Planted-error test is clean and can fail.
  - a starting version fits in two nights (x2): 5. One night.
  - fits the system and the EAEV question (x2): 5. Closes an audit finding in the core.
  - one sentence and one picture (x2): 3. Needs a sentence on what a certificate is.
  - not crowded (x1): 4. Few.
  - low risk (x1): 5. Low risk.
  - Total: 57 of 80.

### 9. E-b: Zone order schedules trading unnecessary orders against missed orders  (score 53 of 80; draft 56)

- **Layers:** evacuation, detection, forecast. **Merged from:** E-b + the decision part of A1 G5 (false alarms in evacuation units).
- **Gap:** Exposed vs false-alarm persons, sequential vs fixed triggers and staged vs simultaneous orders are already tested on simulated scenarios in one region (Mejrissi 2026 package); no checked work traces this frontier on observed outcomes of several real fires, with zone orders driven by road-blocking leave-by times and detector false alarms counted in the same units.
- **Closest work and what each lacks:**
  - Mejrissi, Kouki, Missaoui and Latrach 2026 package (doi 10.5281/zenodo.23548251, v1.3 10.5281/zenodo.24144257, read, K3): cost = exposed + r x false-alarm persons; sequential F3 vs fixed buffers; staged vs simultaneous at matched false alarms; ELMFIRE and SUMO scenarios in NE Attica; primary row labelled inconclusive (n = 47 test scenarios); article not found.
  - Lovric and Dave 2026 (doi 10.1111/anzs.70054, abstract, K3): cost-loss thresholds for property-level warnings from fire danger ratings; no zones, roads or per-fire frontiers.
  - Cova et al. 2017 'Warning triggers in environmental hazards' (doi 10.1111/risa.12651, title only): who should be warned to do what and when.
  - Cova et al. 2005 (W37, abstract): trigger points from spread modelling; no observed outcomes.
  - Kalogeropoulos and Rein 2026 (abstract): probabilistic triggers from an ensemble on Fort McMurray; no unnecessary vs missed count.
  - Govil 2020 (read): 0.66 false detections per camera per day, 79% of notifications false; per notification, not per community.
  - Xie et al. 2024 WUI-PEM (doi 10.59297/cxte9636), Gamage et al. 2025 (doi 10.1016/j.ijdrr.2025.105625), Li, Cova and Dennison 2015 (doi 10.1016/j.compenvurbsys.2015.05.008): phased or staged zones (metadata only).
  - Jewson, Scher and Messori 2020 (doi 10.20944/preprints202002.0217.v1, abstract): decide-now-or-wait cost-loss, idealised.
- **Kill search:** **PARTLY CLOSED (most of the framing)** (K3; RUN/work/K3/KILL_RESULTS.md).
  - Queries: OpenAlex get_work doi 10.5281/zenodo.23548251; Zenodo public API record, package read with zipfile (README, protocol, result tables; nothing run); OpenAlex semantic: false alarms vs missed warnings trade-off, zones, probabilistic trigger evaluation on historical fires (50 hits).
  - Result: Mejrissi et al. 2026 package tests decision cost = exposed persons + r x false-alarm persons, sequential vs fixed distance or time triggers, staged vs simultaneous orders at matched false alarms, sweeps of r, on simulated scenarios (ELMFIRE, SUMO) in NE Attica with Mati 2018 and Attica 2024 anchors; its primary E1 row is labelled inconclusive. Lovric and Dave 2026 give cost-loss warning thresholds for properties.
  - Evidence: doi:10.5281/zenodo.23548251 (v1.3 doi:10.5281/zenodo.24144257); doi:10.1111/anzs.70054; doi:10.1016/j.compenvurbsys.2015.05.008.
  - What remains: Frontier on observed outcomes of several real fires; orders driven by a road-blocking leave-by time; detector false alarms counted in the same units. An extension, not an empty space.
- **Decision it changes:** Which zones get an order at each issue time. The number that moves: missed orders at a fixed rate of unnecessary orders.
- **My current status:** Roadlayer stages (5 h, 8 h) per village; no frontier analysis. RLF leave-by on 4 fires. (system has: partial)
- **Solution (simplest version):** Simplest version: rule 'order zone when forecast leave-by minus now is below B'; sweep B; count unnecessary and missed against the observed windows and final perimeters; compare with distance rings around the fire.
- **Test:** Data: Camp 2018, Creek 2020, Palisades 2025, Eaton 2025 (the 4 kept RLF fires; 941 reached communities in /Users/jp/Desktop/wfg-road-lost-first/results/communities.csv). Baseline: distance-ring triggers. Pass mark: leave-by schedule has fewer missed orders than the ring at equal unnecessary rate, fire-bootstrap CI excluding 0. Leakage guard: B grid fixed before scoring.
- **Data, downloads, compute:** On disk; minutes to hours.
- **Plain version:** Order too early and you cry wolf; too late and the road is gone. We draw that trade-off on real fires.
- **One figure:** Missed vs unnecessary curve, leave-by rule vs distance rings.
- **Why existing tools do not do it:** A5 (FIELD_OPERATIONAL.md section 4, vendor and agency pages read 8 Dec 2026): among 8 evacuation systems the strongest outputs are clearance times (Ladris, Perimeter, Genasys Traffic AI), turn-by-turn routes and NIFoS staged thresholds (prepare 8 h, leave 5 h before the predicted fire line); none of the pages describes a per-place leave-by time from blocked roads, a route guarantee or an error rate. The products may do more than their pages say.
- **How crowded:** High per A4 ('likely crowded'): staging, phased zones, sequential order rules.
- **Risk, and what a negative result still shows:** Depends on forecast quality (F-a); zones in RLF are census communities, not official zones.
- **Score:**
  - changes an evacuation decision (x3): 5. The order decision itself.
  - gap is real after the kill search (x3): 1. PARTLY CLOSED, most of the framing (K3): Mejrissi 2026 already tests exposed vs false-alarm persons and staged vs simultaneous orders. (draft 2)
  - test can fail and runs on public data (x2): 3. Frontier comparison can fail; 4 fires.
  - a starting version fits in two nights (x2): 4. Reuses F-a machinery.
  - fits the system and the EAEV question (x2): 4. Fits the roadlayer stages.
  - one sentence and one picture (x2): 4. Easy trade-off picture.
  - not crowded (x1): 2. Several staging and phasing groups.
  - low risk (x1): 3. Forecast dependence.
  - Total: 53 of 80.

### 10. F-c: Arrival bound for ember-led runs, tested on documented spotting  (score 53 of 80; draft 53)

- **Layers:** forecast, routing. **Merged from:** F-c + A2 G-F5.
- **Gap:** No checked work tests whether any arrival bound covers spot-fire-led arrival at roads on a fire with documented spotting distances.
- **Closest work and what each lacks:**
  - Wang, Wang and Zhou 2026 WUI-CAST (arXiv 2610.24553, read, K3): Bayesian network with lognormal ember transport and particle filter on Camp 06:30 to 12:00; 30-min forecasts scored on NIST building reports; no bound, no coverage, no roads.
  - Storey, Price, Sharples and Bradstock 2020 (doi 10.1071/wf19124, abstract, K3): 338 line-scan observations; source fire area best predicts maximum spotting distance; no bound tested at roads.
  - Lareau 2026 (doi 10.1029/2025jd045798, abstract): Camp spots mostly 1 to 5 km ahead, some 8 to 10 km; reconstruction, no bound. Not resolved by K3 tonight; kept from Part A.
  - Albini, Alexander and Cruz 2012 (doi 10.1071/wf11020, title only): maximum spotting distance from crown fire.
  - Trucchia 2019 RandomFront (title only): spotting in WRF-SFIRE, not tested on observed spots.
  - Juliano 2024 (read): Lahaina single coupled run, qualitative comparison.
- **Kill search:** **ALIVE** (K3; RUN/work/K3/KILL_RESULTS.md).
  - Queries: OpenAlex semantic: spotting distance, ember-driven arrival time prediction checked against observed spot fires, road blocking (50 hits); alphaXiv: bound or prediction of arrival time including long-range spotting, scored on real fires (12; WUI-CAST); Web: spot fires ahead of front, Camp Fire roads, conservative bound (17; NIST TN 2135, TN 2252 observations); OpenAlex semantic: Camp Fire community spread model with ember spotting vs NIST timeline (50).
  - Result: Spotting models and statistics are plentiful (Albini 2012 maximum spotting distance; Storey 2020, 338 line-scan observations). WUI-CAST (2026) forecasts ember-driven building ignition on Camp and scores against NIST reports, with no bound and no roads. No work builds a spotting-aware arrival bound and tests its coverage at roads. Lareau 2026, cited in the card, was not resolved by K3.
  - Evidence: arXiv:2610.24553; doi:10.1071/wf11020; doi:10.1071/wf19124.
  - What remains: Whole gap: spotting-aware conservative arrival bound with coverage tested against documented road blockings or spot fires.
- **Decision it changes:** Leave-by for communities downwind of a run. The number that moves: miss rate of the bound on spot-led road blockings.
- **My current status:** RUN/wildfireguardian/research/kcf-spot/RESULTS.md lines 30 to 33: spotting layer removed 0 of 258 unexplained misses (oracle ceiling 13). (system has: partial)
- **Solution (simplest version):** Simplest version: arrival bound = front-speed bound minus a spotting jump of fixed distance S from Albini-type maximum, applied downwind.
- **Test:** Data: Camp 2018 windows and 564 ROAD_BLOCKED NIST events. Baseline: R-a bound without spotting. Pass mark: at most 10% of documented blockings before the bound, with the bound not earlier than the no-spot bound by more than 2 h median. Sample: one fire. Leakage guard: S fixed from literature before reading Camp events.
- **Data, downloads, compute:** On disk; minutes.
- **Plain version:** Embers fly kilometres ahead; we test whether a simple jump rule keeps road blocking times on the safe side.
- **One figure:** Camp: documented blockings vs bound with and without the spotting jump.
- **Why existing tools do not do it:** Spotting models are not scored on road blocking (A2). A5: Prometheus does not model spotting (NRCan, 1 Apr 2026).
- **How crowded:** Low for coverage tests; spotting physics is active.
- **Risk, and what a negative result still shows:** High: the user's spotting layer already failed; one fire only; Lahaina dropped at gate G1; Uiseong descriptive only.
- **Score:**
  - changes an evacuation decision (x3): 4. Leave-by downwind of runs.
  - gap is real after the kill search (x3): 4. ALIVE (K3): no spotting-aware arrival bound with road coverage test found; WUI-CAST is near but has no bound. (unchanged)
  - test can fail and runs on public data (x2): 2. One usable fire.
  - a starting version fits in two nights (x2): 2. Bound is simple, data thin.
  - fits the system and the EAEV question (x2): 4. Extends R-a.
  - one sentence and one picture (x2): 4. Embers ahead of the front is easy to show.
  - not crowded (x1): 4. Thin.
  - low risk (x1): 1. kcf-spot failed already.
  - Total: 53 of 80.

### 11. R-d: Incremental deadline-field update when a new detection arrives  (score 53 of 80; draft 53)

- **Layers:** routing. **Merged from:** R-d + A3 G3.
- **Gap:** No checked work updates an exact all-departure-time deadline field only over the backward cone of arcs whose blocking moved earlier, with equality to a full recompute at every origin and second.
- **Closest work and what each lacks:**
  - Strasser, Wagner and Zeitz 2021 CATCHUp (W13, read): customization static; partial updates named as future work.
  - Thomas et al. 2026 RePEAT (W09, read): any-start-time plans for a fixed world.
  - Borgwardt et al. 2024 (W35, read): full re-solve per update, about 3 s to 93 s.
  - D* Lite (named in W09): single start time.
- **Kill search:** NOT SEARCHED (outside the 12 sent to the kill search; draft evidence only).
- **Decision it changes:** How fresh leave-by times are after a new detection. The number that moves: update latency.
- **My current status:** RUN/wildfireguardian/research/kcf-fastpath/ (1.8x to 2.6x on full runs); kcf-bench about 20 min for 9,722 cases. (system has: partial)
- **Solution (simplest version):** Simplest version: mark arcs whose interval shrank; propagate backward only from their tails; stop when labels do not change.
- **Test:** Data: kcf-theorem random graphs; RLF hourly update sequences (windows rebuilt with detections up to each hour). Pass mark: 0 mismatches; median speed-up at least 3x (fixed before running).
- **Data, downloads, compute:** On disk; one night.
- **Plain version:** When a new fire sighting arrives, update only the roads it affects, and prove the answer is unchanged.
- **One figure:** Speed-up vs fraction of arcs changed.
- **Why existing tools do not do it:** Full runs are already fast (seconds), so the decision value is small.
- **How crowded:** Moderate (dynamic shortest paths).
- **Risk, and what a negative result still shows:** Low risk, low value.
- **Score:**
  - changes an evacuation decision (x3): 2. Latency is already seconds.
  - gap is real after the kill search (x3): 3. Dynamic shortest paths are well studied; this field variant may not be. Not kill-searched (outside the 12); draft evidence only.
  - test can fail and runs on public data (x2): 5. Equality and speed can both fail.
  - a starting version fits in two nights (x2): 4. One night.
  - fits the system and the EAEV question (x2): 4. Core code.
  - one sentence and one picture (x2): 3. Engineering story.
  - not crowded (x1): 2. Dynamic SSSP is crowded.
  - low risk (x1): 4. Low.
  - Total: 53 of 80.

### 12. R-b: Latest staged departures under road capacity, with cut certificate  (score 50 of 80; draft 54)

- **Layers:** routing, evacuation. **Merged from:** R-b + A3 G4.
- **Gap:** Zone departure scheduling under road capacity with arcs closed at hazard times exists (Hasan and Van Hentenryck 2020, real flood case; Artigues et al. 2018, wildfire on synthetic instances); no checked work computes the latest feasible departure per zone with a flow witness and a min-cut proof that one step later is infeasible, checked independently, on a real fire's timing.
- **Closest work and what each lacks:**
  - Hasan and Van Hentenryck 2020 (doi 10.1002/net.21981, arXiv 2003.11005, abstract and part of text, K1): zone paths and departure times, arcs unavailable after hazard times, exact Benders; Hawkesbury-Nepean flood; no latest departure, no certificate, not wildfire.
  - Artigues, Hebrard, Pencole, Schutt and Stuckey 2018 (CEUR-WS Vol-2146 paper A4, read, K1): per-zone start time and rate, arc end times from a fire model, maximise slack; synthetic generator, no latest start times, no infeasibility certificate.
  - Borgwardt et al. 2024 (W35, arXiv 2410.14500, read): wildfire time-expanded max flow, re-solved on new fire data; no per-zone leave-by, no certificate.
  - Hoppe and Tardos 2000 (W28) and Ford and Fulkerson 1958 (W27): constant networks.
  - Chawla and Sheridan 2026 (W34, abstract): max flow over time with capacity changes; value only.
  - Lu, George and Shekhar 2005 CCRP (W30): heuristic, no bound.
  - Lu et al. 2026 Lahaina LWR (W39, read): simulated scenario switches.
  - A4: WUI-NITY (Wahlqvist 2021, doi 10.1016/j.ssci.2020.105145) and Pishahang 2026 GNN traffic surrogate (doi 10.1016/j.ssci.2026.107460): simulated clearance, no certificate.
- **Kill search:** **PARTLY CLOSED** (K1; RUN/work/K1/KILL_RESULTS.md).
  - Queries: OpenAlex semantic: evacuation scheduling latest departure times, zones, time-expanded network with hazard closures (50 hits); OpenAlex semantic: network flow over time with arc deadlines, zone departure scheduling, wildfire or flood (50 hits; Hasan 2020); alphaXiv: staged evacuation per zone with roads closing over time (15); WebSearch: Artigues Hebrard Pencole Schutt Stuckey wildfire arc deadlines (10); OpenAlex keyword: evacuation planning wildfires late evacuees scheduling (2).
  - Result: Zone departure scheduling under road capacity with arcs that become unavailable at hazard times is published: Hasan and Van Hentenryck 2020 (real flood case, exact Benders) and Artigues et al. 2018 (wildfire arc end times from a fire model, synthetic instances, maximising slack). Sbayti and Mahmassani 2006 stage departures to minimise clearance, no closures.
  - Evidence: 10.1002/net.21981; CEUR-WS Vol-2146 paper A4 (Artigues et al. 2018); HAL hal-02383753.
  - What remains: Latest per-zone departure under capacity with a flow witness and a min-cut proof that one step later is infeasible, independently checked, on a real fire.
- **Decision it changes:** Zone order times under congestion. The number that moves: capacity-aware minus free-flow leave-by per zone.
- **My current status:** /Users/jp/Desktop/wfg-exp-coupled-defense/src/fleet_milp.py, ctm_traffic.py (simulated worlds; demand assumed, AUD row A4); free-flow field in WG. (system has: partial)
- **Solution (simplest version):** Simplest version: time-expanded network at 1-min steps, arcs removed at E; binary search per zone order; max flow witness; min cut at L+1.
- **Test:** Data: Camp graph and windows; demand from Census 2020 pop in RLF communities.csv; capacities from OSM road class (stated). Pass mark: 0 checker errors on flows and cuts; independent CTM run of each schedule clears at least 95% of zones before their blocking. Leakage guard: capacities fixed from road class before running.
- **Data, downloads, compute:** On disk; time-expanded network may be large (9,869 nodes x minutes); two nights is tight.
- **Plain version:** When everyone leaves at once the roads clog; find the latest staggered schedule that still gets every zone out, with proof.
- **One figure:** Per zone: free-flow vs capacity-aware leave-by bars.
- **Why existing tools do not do it:** Flow-over-time evacuation tools give clearance times, not per-zone certified latest schedules (A3). A5 (FIELD_OPERATIONAL.md section 4, vendor and agency pages read 8 Dec 2026): among 8 evacuation systems the strongest outputs are clearance times (Ladris, Perimeter, Genasys Traffic AI), turn-by-turn routes and NIFoS staged thresholds (prepare 8 h, leave 5 h before the predicted fire line); none of the pages describes a per-place leave-by time from blocked roads, a route guarantee or an error rate. The products may do more than their pages say.
- **How crowded:** High (evacuation flow optimisation).
- **Risk, and what a negative result still shows:** Capacities and demand are assumptions; size; CTM is the user's own code.
- **Score:**
  - changes an evacuation decision (x3): 5. Zone order times under congestion.
  - gap is real after the kill search (x3): 2. PARTLY CLOSED (K1): zone scheduling with hazard arc closures exists (Hasan 2020, Artigues 2018); only latest departure plus certificate on a real fire remains. (draft 3)
  - test can fail and runs on public data (x2): 3. CTM check can fail, but CTM is not observed traffic.
  - a starting version fits in two nights (x2): 2. Large time-expanded network; tight.
  - fits the system and the EAEV question (x2): 4. Extends CD work.
  - one sentence and one picture (x2): 4. Clear story.
  - not crowded (x1): 1. Crowded: two groups already schedule zones with hazard closures, plus flow-over-time theory. (draft 2)
  - low risk (x1): 2. Assumed capacities and demand.
  - Total: 50 of 80.

### 13. F-e: Adaptive conformal buffers during blowups, checked per fire hour  (score 50 of 80; draft 54)

- **Layers:** forecast. **Merged from:** A2 G-F4 (new).
- **Gap:** Long-run adaptive conformal does not guarantee coverage over short windows and strongly adaptive variants exist for that (Bhatnagar et al. 2023), but no checked work tests either on per-fire, per-hour coverage of arrival at roads during a sudden run, where a static buffer missed 11 hours in a row.
- **Closest work and what each lacks:**
  - Gibbs and Candes 2021 ACI (arXiv 2106.00170, title only): method, long-run coverage.
  - Bhatnagar, Wang, Xiong and Bai 2023 (arXiv 2302.07869, abstract, K2): strongly adaptive online conformal with near-valid coverage on every interval of fixed length; no wildfire data.
  - Chen, Luo, Li and Meng 2025 (doi 10.1029/2025jh000830, abstract, K2): adaptive conformal for tropical cyclone rapid intensification; not wildfire, not arrival at roads.
  - Dayan 2026 (read): static CRC; temporal shift untested (stated by the author).
  - User's kcf-adaptive2 (online margin worse than fixed) and kcf-abstain (withholds all 11 hours from wind out of range; does not widen).
- **Kill search:** **PARTLY CLOSED** (K2; RUN/work/K2/KILL_RESULTS.md).
  - Queries: alphaXiv: adaptive or online conformal for hazard forecasting under sudden regime change, local coverage (12); OpenAlex keyword: (adaptive conformal OR online conformal) AND (wildfire OR fire spread OR flood OR hurricane OR extreme event), since 2021 (117 hits, top 20 read); OpenAlex get_work: Gibbs and Candes 2021; Bhatnagar et al. 2023.
  - Result: The method question is answered in general: long-run ACI does not guarantee coverage over short windows, and strongly adaptive online conformal targets every interval of fixed length (Bhatnagar et al. 2023). Nearest hazard analogue: adaptive conformal for tropical cyclone rapid intensification (Chen 2025).
  - Evidence: arXiv:2302.07869; arXiv:2106.00170; doi:10.1029/2025jh000830.
  - What remains: Wildfire test of ACI and strongly adaptive variants on per-fire, per-hour arrival coverage at roads during a run. The cited methods predict misses in the opening hours of a run, so a negative result is likely.
- **Decision it changes:** Whether an order is issued or held for human review during a blowup. The number that moves: longest run of missed hours, and buffer width on calm hours.
- **My current status:** RUN/wildfireguardian/research/kcf-margin/, kcf-adaptive{,2,3,4}/, kcf-abstain/ (A2 section 6). (system has: partial)
- **Solution (simplest version):** Simplest version: ACI with a step size fixed in advance on top of the kcf-margin score; compare with static.
- **Test:** Data: GOFER H-dev hourly (10 fires). Baseline: static split conformal. Pass mark: ACI cuts the longest miss run by at least half at no more than 1.5x median width. Leakage guard: step size fixed before scoring; 25 March 2025 (Uiseong) reported descriptively only, no choice made on it.
- **Data, downloads, compute:** kcf-margin derived files (H-dev rows only) or GOFER Zenodo; minutes.
- **Plain version:** Let the safety buffer grow fast when the fire suddenly runs, and check it hour by hour.
- **One figure:** Hourly miss/hit strip for one blowup, static vs adaptive.
- **Why existing tools do not do it:** ACI is a general method; no wildfire per-hour test found (A2).
- **How crowded:** Moderate (online conformal is active in ML).
- **Risk, and what a negative result still shows:** ACI reacts only after misses; the opening hours of a run may still be missed.
- **Score:**
  - changes an evacuation decision (x3): 4. Order or hold during a blowup.
  - gap is real after the kill search (x3): 2. PARTLY CLOSED (K2): the method question is answered (Bhatnagar 2023); only the wildfire per-fire-hour test remains. (draft 3)
  - test can fail and runs on public data (x2): 3. Can fail; 10 fires, few blowups among them.
  - a starting version fits in two nights (x2): 4. Small code on existing scores.
  - fits the system and the EAEV question (x2): 4. Drops into kcf-margin.
  - one sentence and one picture (x2): 3. Needs a strip plot.
  - not crowded (x1): 3. Online conformal is active.
  - low risk (x1): 1. The cited methods predict misses in the opening hours of a run, so a negative result is likely. (draft 2)
  - Total: 50 of 80.

### 14. E-c: Assisted evacuation timing and vehicles for care homes, Korea 2025  (score 46 of 80; draft 46)

- **Layers:** evacuation. **Merged from:** E-c as given.
- **Gap:** No checked work gives, for care homes and people without cars in Korean mountain villages, the latest dispatch time and the vehicle count needed so every assisted trip ends before its road is blocked.
- **Closest work and what each lacks:**
  - Kwon, Kim and Han 2025 (W48, abstract): Korean shelter system design, static.
  - Han et al. 2025 (W49, abstract): shelter access, LA 2025.
  - User's CD fleet MILP: simulated worlds, demand assumed (AUD).
  - A4: Wong, Broader and Shaheen 2020 (doi 10.7922/G29G5K2R, read): carless evacuation rated lowest among government actions; no model. Korean guideline and facility list not reached (A4: NOT RUN).
- **Kill search:** NOT SEARCHED (outside the 12 sent to the kill search; draft evidence only).
- **Decision it changes:** Dispatch time and number of vans per facility. The number that moves: latest dispatch time and vans needed.
- **My current status:** RUN/wildfireguardian/product/wfg-roadlayer/ lists care facilities per region; /Users/jp/Desktop/wfg-exp-coupled-defense/src/fleet_milp.py. (system has: partial)
- **Solution (simplest version):** Simplest version: per facility, leave-by from the field; vans needed = residents / seats x round trips feasible before leave-by.
- **Test:** Data: Uiseong-Andong and Yeongdeok roadlayer outputs (descriptive only, no tuning). Pass mark: none that can fail against an observation; Korean 2025 is descriptive only.
- **Data, downloads, compute:** On disk; car-ownership data not on disk.
- **Plain version:** How many vans, and by when, so every care home is out before its road is blocked.
- **One figure:** Per facility: latest dispatch time and vans needed.
- **Why existing tools do not do it:** A5 (FIELD_OPERATIONAL.md section 4, vendor and agency pages read 8 Dec 2026): among 8 evacuation systems the strongest outputs are clearance times (Ladris, Perimeter, Genasys Traffic AI), turn-by-turn routes and NIFoS staged thresholds (prepare 8 h, leave 5 h before the predicted fire line); none of the pages describes a per-place leave-by time from blocked roads, a route guarantee or an error rate. The products may do more than their pages say.
- **How crowded:** Low in Korea (A4 pending).
- **Risk, and what a negative result still shows:** No failable test on allowed data; facility occupancy unknown.
- **Score:**
  - changes an evacuation decision (x3): 4. Dispatch decisions.
  - gap is real after the kill search (x3): 3. A4 found little, but also could not reach Korean sources; evidence thin both ways. Not kill-searched (outside the 12); draft evidence only.
  - test can fail and runs on public data (x2): 1. Descriptive only.
  - a starting version fits in two nights (x2): 2. Data missing.
  - fits the system and the EAEV question (x2): 3. Uses CD and roadlayer.
  - one sentence and one picture (x2): 4. Clear.
  - not crowded (x1): 3. Unknown.
  - low risk (x1): 2. Weak data.
  - Total: 46 of 80.

### 15. D-c: Detection delay vs slope and view angle in Korean terrain  (score 42 of 80; draft 42)

- **Layers:** detection. **Merged from:** D-c + A1 G3. PARTLY CLOSED by Sung 2025 (geostationary vs polar timing, March 2025 Korean fires) and Jang 2019; also partly covered by KMA's 2025 detection-by-size figures (A5: fires under 1 ha found 1.3% by GK-2A alone, 9.8% with all satellites, 205 fires).
- **Gap:** Detection delay and misses as a function of slope, view angle, cloud and time of day for fast Korean fires, and what that delay does to village warning margins, have not been measured.
- **Closest work and what each lacks:**
  - Sung 2025 (doi 10.7780/kjrs.2025.41.3.6, read): mean lags GK2A 12.9 min to VIIRS 318.1 min over 9 events; no terrain conditioning.
  - Jang 2019 (doi 10.3390/rs11030271, read): Himawari-8 median 20 min; fires under 0.7 ha hard to detect.
  - Lindley 2020 (abstract): one clean US case.
  - Vanunu 2026c (abstract): about 12% FDC/VIIRS misalignment.
- **Kill search:** NOT SEARCHED (outside the 12 sent to the kill search; draft evidence only).
- **Decision it changes:** Whether a geostationary-only chain is enough for Korean mountain villages. The number that moves: warning margin per village.
- **My current status:** No detection layer; FIRMS Korea 2025 on disk (/Users/jp/Desktop/wfg-road-lost-first/raw/uiseong_andong_2025/firms/). (system has: none)
- **Solution (simplest version):** Simplest version: KFS fire records x Himawari hotspots x DEM slope; delay regression.
- **Test:** Data: Korean FIT fires (2022 to 2023) after the orchestrator's check; Himawari on AWS (keyless, not on disk); Copernicus DEM. GK2A needs a key. Korea 2025 descriptive only. Pass mark: slope effect sign fixed in advance.
- **Data, downloads, compute:** Himawari downloads may be large; two nights is tight.
- **Plain version:** Do satellites see Korean mountain fires later on steep slopes, and does that cost villages time?
- **One figure:** Delay vs slope scatter.
- **Why existing tools do not do it:** Sung 2025 measured delay but not terrain conditioning.
- **How crowded:** Moderate (Korean remote sensing groups: Im, Kang, Jang; Sung, Lee, Kim).
- **Risk, and what a negative result still shows:** Small n; data access; Korea 2025 cannot be used for choices.
- **Score:**
  - changes an evacuation decision (x3): 3. Indirect.
  - gap is real after the kill search (x3): 2. Partly closed by Sung 2025 and KMA's 2025 size-conditioned rates (A5); terrain conditioning remains. Not kill-searched (outside the 12); draft evidence only.
  - test can fail and runs on public data (x2): 2. Small n, downloads.
  - a starting version fits in two nights (x2): 2. Tight.
  - fits the system and the EAEV question (x2): 3. Korean regions are the product's regions.
  - one sentence and one picture (x2): 4. Clear.
  - not crowded (x1): 3. Active Korean groups.
  - low risk (x1): 2. Data.
  - Total: 42 of 80.

Dropped and merged candidates from drafting are listed in RUN/KILLED_GAPS.md.

## Build selection (proposed)

Rule (section 8): the best alive gap per layer, or a partly closed one with a real remainder; skip any that needs a sealed fire, a key or login, more than 2 GB of downloads or more than 3 h of compute. Six builds at most, F1 and F2 included.

| layer | gap | score | verdict | why |
|---|---|---|---|---|
| detection | D-a | 68 | ALIVE (narrowed) | Top detection gap. All inputs on disk (RLF windows, graphs, GOES FDC); no download; minutes of compute; no sealed fire (Kincade is literature only). Must cite Budden 2018. |
| forecast | F-a | 71 | ALIVE | Top gap overall. Baselines (persistence, fixed buffer, 10% wind rule) need only ERA5 point series from Open-Meteo (keyless, a few MB). torch is not installed, so the CNN is out of scope tonight. Cap issue times so the field runs stay under 3 h. |
| routing | R-a | 70 | ALIVE (narrowed) | One pass plus one field run per fire, minutes; all on disk; v fixed from fit fires or H-dev before test fires. Shaddy 2025 per-cell percentiles as an extra baseline only if its code is public. |
| evacuation | E-a | 57 | PARTLY CLOSED, real remainder | Best gap whose main layer is evacuation (E-b is mostly closed at 53). Remainder: order-by from the road-blocking leave-by and comparison with documented orders on Camp, Palisades, Eaton (and Lahaina descriptive). Delay percentiles are a labelled assumption sweep; Kincade numbers from papers only. |

Not selected: R-c (58, PARTLY CLOSED) is the next routing and evacuation choice if R-a or E-a must be skipped; F-b (61) is the next forecast choice; R-e (57) is checker hygiene, worth doing inside R-a's checker run but not as a gap.

Merges:
- **F1 (sensor simulation) absorbs D-a.** D-a's (R, D, A) sweep is F1's generic new sensor; F1's polar-orbiter check (within one overpass on at least 80% of fires) becomes D-a's simulator check. One build, one PROTOCOL.md.
- **F2 (whole chain on one fire) absorbs C-a.** C-a's error budget is F2's error-budget bars. F2 also takes the order-by step from E-a and the forecast layer from F-a's baselines, labelled as stand-ins where a layer used observed timing.
- Result: five builds (F1+D-a, F-a, R-a, E-a, F2+C-a), within the six allowed.
