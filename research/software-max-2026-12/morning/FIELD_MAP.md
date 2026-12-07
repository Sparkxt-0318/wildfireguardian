# Field map: WildfireGuardian, 8 Dec 2026

One page per layer, then a page across layers and a page on operational systems, past ISEF projects and datasets. Each page is a short summary. The full files are in `field/`. Every number below is copied from those files or from tonight's build results, with the setting and caveat they give. Nothing here is new evidence.

Full files:
- Detection: [field/FIELD_DETECTION.md](field/FIELD_DETECTION.md)
- Forecast: [field/FIELD_FORECAST.md](field/FIELD_FORECAST.md)
- Routing: [field/FIELD_ROUTING.md](field/FIELD_ROUTING.md)
- Evacuation and across layers: [field/FIELD_EVACUATION.md](field/FIELD_EVACUATION.md)
- Operational systems: [field/FIELD_OPERATIONAL.md](field/FIELD_OPERATIONAL.md)
- Past ISEF projects: [field/ISEF_PRIOR.md](field/ISEF_PRIOR.md)
- Datasets: [field/DATASETS.md](field/DATASETS.md)
- My system today: [field/SYSTEM_INVENTORY.md](field/SYSTEM_INVENTORY.md)
- Gaps: [GAPS.md](GAPS.md), [gaps.csv](gaps.csv), [KILLED_GAPS.md](KILLED_GAPS.md). Builds: `wildfireguardian/research/software-max-2026-12/<build>/RESULTS.md` and `VERIFY.md`; summary in BUILD_RESULTS.md.

Short names used below: WG = `wildfireguardian/` (the clone in this folder); RLF = `/Users/jp/Desktop/wfg-road-lost-first`; CD = `/Users/jp/Desktop/wfg-exp-coupled-defense`; LAH = `/Users/jp/Desktop/wildfireguardian-lahaina`; ON5 = `/Users/jp/Desktop/wfg-overnight-20261205`; AUD = `/Users/jp/Desktop/wfg-exp4-audit`; SMX = `wildfireguardian/research/software-max-2026-12`.

---

## Page 1. Detection

Full file: [field/FIELD_DETECTION.md](field/FIELD_DETECTION.md) (A1, status PARTIAL).

**Taxonomy.** Polar orbiters (MODIS 1 km, VIIRS 375 m, about two looks a day per satellite). Geostationary imagers (GOES ABI, Himawari, GK-2A, MTG; about 2 km pixels, a scan every 1 to 15 min). New constellations (OroraTech, FireSat). Machine-learning detectors on geostationary data. Ground cameras with AI smoke detection (HPWREN and FIgLib, ALERTCalifornia, Pano AI). Drones and ground sensors. Lightning and human reports. Fire start and fire arrival time estimated from detections. Requirement and evaluation studies.

**State of the art, with settings.**
- GOES ABI fire product (ATBD v2.7, 2020): CONUS every 5 min, full disk every 10 or 15 min, product latency requirement 266 s. Smallest fire about 4,000 m2 at 800 K, sub-satellite point, clear sky.
- One clean US case, Kincade 2019 (Lindley 2020, abstract): the product registered the fire 5 min after ignition.
- Korea, Himawari-8 (Jang 2019): median 20 min after the reported start over 52 detected fires; fires under 0.7 ha are hard to see. March 2025 Korean fires (Sung 2025), mean lag over 9 events: GK2A model 12.9 min, Himawari 16.3 min, MODIS 210.1 min, VIIRS 318.1 min. Recall of the best model was only 0.329.
- Cameras: SmokeyNet on FIgLib (Dewangan 2022), test F1 82.59%, 3.12 min counted from the earliest labelled smoke frame, not from ignition, night fires removed. Live prototype (Govil 2020): median 13.5 min from visible smoke, about 0.66 false detections per camera per day, 79% of notifications false.
- Fire arrival time from detections: Farguell 2021, Dice about 0.82, POD about 0.86, FAR about 0.21 on the ten largest California 2020 fires; no interval on arrival time. Benali 2016: about 50% of ignition lags under 6 h.
- New constellations give stated targets, not results (FireSat: a 5 m by 5 m fire within 20 min once the full group flies).

**Open problems the field states.** Little evidence on operational efficacy and how it varies with sensor specs (Wilson 2026). Cloud, smoke, terrain and small fires. Fast windy fires unseen between overpasses (Chen 2022). Camera false alarms from low cloud and haze, no night data (Dewangan 2022). Low recall and a missed fire at the day-night transition in Korea (Sung 2025). No public benchmark scores a detector by warning time before a leave-by time.

**Where my system stands.** No detection module of its own; detections are inputs and labels. Claims carried, not rechecked: fire-start look-back labels gave an earlier onset on 45 of 240 fires, median lead 42 min (ON5 `overnight/staged/DDIR/e3/src/results/HEADLINE_NUMBERS.md`); the live detector alerted before the GOES product on 7 of 97 fires and gave no alert on 57 (Gate D1 failed). Camera work in `WG/research/camera-arrival/` fell short of its gate (best camera 7.7% visible burn against a 10% gate).

**What tonight's build found (F1-Da, sensors simulated on four real fires).** Verdict FAIL; verifier PASS WITH NOTES. The polar check passed (4 of 4 fires within one overpass), but the file calls this check weak. The GOES check failed: the simulated earliest look was within 30 min on only 1 of 3 fires, and the simulator was about an hour late on Palisades and Eaton because the burned-area model has nothing burned before the earliest report. The transfer test also failed (19.6% of grid points within 10 points, mark 80%). So every sensor number and every requirement curve from this build is unchecked. Files: `SMX/F1-Da/RESULTS.md`, `SMX/F1-Da/VERIFY.md`, `HARDWARE_REQUIREMENTS.md`.

---

## Page 2. Forecast

Full file: [field/FIELD_FORECAST.md](field/FIELD_FORECAST.md) (A2).

**Taxonomy.** Semi-empirical spread on a landscape (Rothermel, FARSITE, ELMFIRE, Prometheus and W.I.S.E., Wildfire Analyst; rules of thumb such as spread near 10% of the 10 m wind speed). Coupled fire-atmosphere models (WRF-Fire, WRF-SFIRE, FIRETEC, QUIC-Fire). Spotting and ember transport. Data assimilation. Ensembles and burn probability. Machine-learning next-day masks and emulators (NDWS, WildfireSpreadTS, Sim2Real-Fire, diffusion and flow-matching surrogates). Distribution-free methods (conformal risk control). Fuel inputs, including Korean crown fuels. Verification scores.

**State of the art, with settings.**
- NDWS (Huot 2022): best network AUC-PR 28.4% against 11.5% for persistence; the previous fire mask alone gave 22.9%. Most skill comes from where the fire already is.
- WildfireSpreadTS (as reported by Gopakumar 2026): the model with the highest AP (0.562) flags 4 to 5 times the observed area at threshold 0.5, and only 3 of 6 models beat persistence F1 (0.535) once thresholded. Single fold, one seed.
- W.I.S.E. on 19,848 fire-days in Canada (Bennett 2026, abstract): mean F1 0.259 with default settings; higher values use tuning on the observed day, so they show sensitivity, not forecast skill.
- Conformal risk control on NDWS (Dayan 2026): at a 5% false-negative target, 94.7% coverage while flagging 14.9% of pixels. Pixels pooled as if exchangeable, which the author lists as a violation; no fire-level split, no roads.
- Extreme runs are single case studies: Lahaina (Juliano 2024, one run, qualitative agreement); Camp spotting mostly 1 to 5 km ahead, some 8 to 10 km (Lareau 2026, abstract).
- Korean crown fuels (Song 2026): biomass from DBH only, adjusted R2 0.783 to 0.945, 67 trees; no canopy bulk density or base height, and the authors caution against direct use for crown fire behaviour.

**Open problems the field states.** Task-specific pixel metrics block comparison; the review asks for operational metrics, including lead time (Andrianarivony 2024). Report thresholded scores, persistence and area ratio (Gopakumar 2026). Pixel pooling breaks the conformal guarantee; shift is untested (Dayan 2026). Single deterministic runs for extreme WUI fires (Juliano 2024); models without ember transport miss spotting-led surges (Lareau 2026). Surrogates trained only on simulators.

**Where my system stands.** CNN forecast in `WG/forecast/` and `WG/research/forecast-v2/`: the routing default checkpoint c651_mc has Brier 0.009852, about 2x persistence, worse on 6 of 6 fires; the best checkpoint d4_wind is not shown to differ from persistence (CI includes zero, `criteria_pass: false`). Fire-level conformal buffer in `WG/research/kcf-margin/`: 3.8 km at 5 h and 5.0 km at 8 h from 28 fires, held-out miss 6.2% and 6.6% with wide intervals, and it missed every hour 10 to 20 KST on 25 March 2025. Abstention rule in `WG/research/kcf-abstain/`; spotting layer in `WG/research/kcf-spot/` removed 0 of 258 misses.

**What tonight's builds found.**
- **F-a (forecasts scored by leave-by error against persistence).** Verdict FAIL for both forecasts; verifier PASS WITH NOTES. On 4 fires and 124 issue times, persistence gave a leave-by time that was too late for almost every pair (unsafe share 0.987 under the U reference). The 3.8/5.0 km buffer (unsafe 0.102) and the 10% wind rule (unsafe 0.218) were far safer, but each gave up more than half the minutes that "leave now" gives up (mean minutes lost 253.4 and 189.3 against a cap of 149.3), so the minutes-lost criterion failed. The wind rule passed under the E reference only. Only 4 fires, so the intervals are too narrow. Files: `SMX/F-a/RESULTS.md`, `SMX/F-a/VERIFY.md`.
- **F-b (directional per-road buffer with fire-level conformal miss rate):** passed its committed mark, but the test was too weak to tell the buffers apart. Both buffers missed 0 hours on 4 test fires (alpha 0.1, 5 h). The directional buffer is 8.91 km and the radial one 9.40 km, a gap inside the leave-one-fire-out spread. The fitted shape is nearly circular. Verifier: PASS WITH NOTES. See BUILD_RESULTS.md.

---

## Page 3. Routing

Full file: [field/FIELD_ROUTING.md](field/FIELD_ROUTING.md) (A3).

**Taxonomy.** Paths on networks whose arcs are open only in time intervals, with waiting (Halpern and Priess 1974; Orda and Rom 1990; Dehne, Omran and Sack). All departure times at once (time-dependent profiles, contraction hierarchies, any-start-time SIPP). Safe-interval path planning from robotics. Uncertain timing (expected value, probabilistic latest departure, perturbed temporal graphs, contingent SIPP). Certifying algorithms and checkers. Evacuation as flow over time (quickest transshipment, CCRP, contraflow, lane-based flows). Wildfire-specific routing and triggers. Firefighter escape routes and safety zones. Refuge choice when roads are lost.

**State of the art, with settings.**
- Any-start-time SIPP (Thomas et al. 2026): the plan over all start times is at most linear in problem size when states are only safe or unsafe in time intervals; RePEAT solved 60.3% to 96.3% of grid-map instances in 30 min.
- Contingent SIPP (StochSIPP): 100% observed success on 50 small roadmaps, but beyond 6 simultaneous uncertain statuses it timed out.
- Exact time-dependent profiles on a 28.5 M node road graph (CATCHUp): profile about 4.7 s after about 1,040 s of customization on 16 cores.
- Perturbed temporal reachability is NP-hard and W[2]-hard in general (Enright et al.).
- Wildfire flow over time (Morrison et al.): plan update about 3 s to 93 s; fire modelled as circles growing at 1 m/min.
- Lahaina LWR traffic (Lu et al. 2026): reversing one southbound lane captures nearly all the gain.

**Open problems the field states.** Correlated uncertainty in contingent SIPP. Partial customization when traffic changes (CATCHUp). Faster road-to-fire distance and extrapolation of fire data for wildfire flow plans. Convective heating and terrain in safety-zone rules. No shared benchmark pairs a road graph with observed road-blocking times and a leave-by scoring rule.

**Where my system stands.** Exact backward search over all departure times with closures, reopenings and waiting: `WG/research/kcf-theorem/` (THEOREM.md, `checker.py`), vendored field `WG/research/harness-2026-11/F-3.1/deadline_field/core.py`, product `WG/product/wfg-roadlayer/`. 12,000 random graphs with 0 disagreements against brute force (test passed tonight). Time-dependent FIFO extension in LAH (`wfg/td_core.py`): 2,500 random networks, 0 mismatches (rerun tonight). Real fires in RLF: 513 of 941 communities with latest bounds against 218 of 941 with earliest bounds have the last road blocked at least 5 min before fire arrival, so observation width decides the answer. Known weakness: the checker is not data independent (5 of 5 planted self-consistent wrong certificates passed, AUD). The field's interval-path problem is old; what I did not find elsewhere, to my knowledge, is the combination of per-origin leave-by fields on real fire closures, a separate checker with infeasibility witnesses, and scoring against observed fires.

**What tonight's build found (R-a, earliest blocking bounds tightened by a maximum spread rate).** Verdict PASS against the committed mark; verifier PASS WITH NOTES. With v = 10 km/h, the earliest blocking bound moved later by a median of 9 to 20 min per fire, with 0 contradictions and 0 added misses on documented road blockings (1 of 42 independent events before the bound, the same as before). Communities lost at the start fell from 548 to 14 of 941, and the robust leave-by moved later by a median of 19 min. Two caveats: 41 of the 42 independent events are from Camp, and the v of 10 km/h is a stated choice from the 10% wind rule applied to a wind I chose, not a measured maximum. The sweep shows the bound fails badly at 4 km/h and below. Files: `SMX/R-a/RESULTS.md`, `SMX/R-a/VERIFY.md`.

---

## Page 4. Evacuation

Full file: [field/FIELD_EVACUATION.md](field/FIELD_EVACUATION.md) (A4, status PARTIAL).

**Taxonomy.** Protective action triggers and trigger buffers (Cova 2005, WUIVAC, PERIL, k-PERIL, ensemble triggers). WUI evacuation platforms and traffic simulation (WUI-NITY, agent-based models, LWR on Lahaina). Departure behaviour from surveys and passive mobility data. Evacuation time estimates, staged and zone orders. Shelter in place and temporary refuge areas. People without cars, care homes and hospitals. Korea.

**State of the art, with settings.**
- Camp Fire survey, n = 397 (Grajdura and Niemeier): mean awareness 8:00 AM, mean departure 9:33 AM; 19% reported getting an order on 8 Nov. The 93 min gap is a difference of means, not a delay percentile.
- Kincade GPS (Zhao 2022): survey compliance about 80% against GPS-inferred 46%; the authors call the gap unexplained. Delay after the zone order (Sun 2024): block-group medians averaging 2.684 h across 135 block groups. Kincade is a sealed fire in this project and is used as literature only.
- Palisades and Eaton (Jiang 2026): about 40% evacuated within 24 h; 8-hour bins limit timing precision.
- No source read tonight gives individual departure delay after an order as percentiles in minutes.
- Documented order times were collected for Camp 2018, Palisades and Eaton 2025, Lahaina 2023 and Uiseong-Andong 2025 (`work/A4/order_times.csv`); Creek 2020 not found.

**Open problems the field states.** How order timing relates to preparation time (Grajdura and Niemeier). The survey versus GPS compliance gap (Zhao 2022). Vulnerable and rural populations and empirically driven phased plans (Wong 2020). Triggers often set by landmarks with no safety factor (Mitchell 2022). Triggers depend on fire, human response and traffic together (Kalogeropoulos and Rein 2026). Several bottlenecks and live data in the Lahaina model (Lu 2026).

**Where my system stands.** Has: leave-by times and every safe departure time interval per village with certificates (`WG/product/wfg-roadlayer/`); staging at 5 h and 8 h; leave-by against observed fire timing on four fires (RLF); a comparison of Korean order times with the model's road cuts (`WG/research/kcf-validate/RESULTS.md`); CTM traffic, a van MILP and abort-safe routing in simulated worlds (CD `src/`). Lacks: any departure-delay term, census demand (assumed, AUD row A4), refuge or shelter in place, and people without cars outside simulated worlds.

**What tonight's build found (E-a, order-by time from leave-by minus an assumed delay).** Verdict FAIL against the committed mark; verifier PASS WITH NOTES. At an assumed 60 min delay, only 39 of 861 communities (4.5%, fire bootstrap 0.0% to 15.5%, 3 fires) had a delay larger than the width of their leave-by time interval; the mark was 25%. The width is large because RLF's earliest bounds put many road cells at t0, so many communities are lost at the start under bound E (Camp 264 of 394, Eaton 228 of 228). The delay is an assumption sweep, not data. No matched community had its documented order before the whole order-by interval. Files: `SMX/E-a/RESULTS.md`, `SMX/E-a/VERIFY.md`.

---

## Page 5. Across layers

Full file: the "Across layers" part of [field/FIELD_EVACUATION.md](field/FIELD_EVACUATION.md).

**Taxonomy.** Uncertainty carried from detection to orders; value of information; observing system simulation experiments (OSSE); decision-based verification; digital twins.

**State of the art.**
- Uncertainty chain: Cova 2016 frames who, what and when, with no test on fires. Kalogeropoulos and Rein 2026 build probabilistic triggers from a spread-model ensemble; detection delay is not in the abstract. Hurricane work (Regnier 2008; Davidson 2018) is context only.
- Value of information: Shahparvari 2026 (SSRN preprint) ranks bushfire sensing channels by the decision regret each removes, for pickup and shelter assignment, not leave-by times. Jewson 2020 and López 2018 are idealised or non-wildfire.
- OSSE: an OpenAlex search for OSSE plus wildfire detection returned 0 records. Nearest: Coppo 2015 (simulated geostationary fire detection) and LeVine 2022 (observing testbed, title and metadata only). Neither scores detection by an evacuation outcome, from what A4 read.
- Decision-based verification in wildfire evacuation is one fire at a time (Larsen 2010 on Cedar; Kalogeropoulos 2024 on Mati).
- Digital twins (FIRETWIN 2025, Zhong 2023) visualise or predict the fire; none gives leave-by or order times.

**Open problems the field states.** FIRETWIN needs operational implementation studies. Triggers depend on fire, response and traffic together. A4 found no wildfire work that carries detection, forecast and road-blocking uncertainty into an order time for real communities (to my knowledge; the kill search kept C-a ALIVE).

**Where my system stands.** RLF shows observation width moves the pooled share from 23% to 55%. kcf-validate's twin changed 12 misses to 11 with perfect detections, in my own simulator only.

**What tonight's build found (F2-Ca, the chain on Camp 2018 and the error budget).** Verdict FAIL; verifier PASS WITH NOTES. The layer that moves the warning margin most was not the same on all three fires: the road-blocking rule on Camp (share 0.623) and Palisades (0.868), the forecast on Eaton (0.555). On all three, blocking rule plus forecast made up at least 0.95 of the share, and detection and departure delay stayed at 0.03 or less (this was not the pass mark). Caveats: three of the four layers shift every community by the same error, the blocking alternative is one stated rule, the detection errors come from F1-Da's unchecked simulator, and the forecast errors from F-a, which failed. The observed-timing interval (bound U to E) moved leave-by by an RMS of 450.8 min on Camp, larger than any layer there. Files: `SMX/F2-Ca/RESULTS.md`, `SMX/F2-Ca/VERIFY.md`, `SMX/replay/camp_2018/`.

---

## Page 6. Operational systems, past ISEF projects, datasets

### Operational systems
Full file: [field/FIELD_OPERATIONAL.md](field/FIELD_OPERATIONAL.md) (A5; 30 systems, all sources read 8 Dec 2026; vendor numbers are vendor claims).
- Detection: FIRMS (NRT under 3 h worldwide; URT under 60 s in CONUS per NASA pages that also say 5 min), NOAA NGFS (5 to 30 min after ignition per NESDIS; README calls products experimental and its confidence field "currently always nominal"), GOES FDC, Himawari, KMA GK-2A, Korea Forest Service cameras (14 of 521 fires found before anyone else), ALERTCalifornia, Pano AI, FireSat, OroraTech, Dryad.
- Forecast: WFDSS, Technosylva, ELMFIRE and Pyrecast, Phoenix, Spark, Prometheus, CWFIS, EFFIS, the NIFoS spread prediction system, AFDRS. No forecast page read gives an error rate for arrival time at a road or house.
- Evacuation: Genasys Protect, Ladris, Perimeter, Watch Duty, WUI-NITY, California alert systems, Hazards Near Me NSW, Korean disaster texts. The strongest outputs are clearance times, turn-by-turn routes and staged thresholds. None of the documents read gives a per-place leave-by time from roads blocked by the fire, a route guarantee or a published error rate. This is about what the documents say; the products may do more.
- 14 of the 30 rows state no delay at all.
- Compared with my system: `WG/product/wfg-roadlayer/` gives every safe departure time interval, a leave-by time and a checked certificate per village, which no listed document describes. But it covers two Korean regions, runs offline from a given arrival raster, and its guarantee is only as good as that raster.

### Past ISEF projects
Full file: [field/ISEF_PRIOR.md](field/ISEF_PRIOR.md) (A6; ISEF abstracts 2019 to 2026, 49 projects kept).
- About 30 of 49 are fire occurrence, size or spread prediction, or low-cost detection hardware.
- Only five touch evacuation or routing. Closest: FireChain (2026; detection, spread with uncertainty bounds, and routing of crews with a learned scorer), an FDS-grounded evacuation route tool (2026; inside buildings, A*), a Kochi tsunami evacuation study (2021; no solver), a Hampton Roads hurricane traffic model (2023).
- A6 found none that searches exact time intervals on a road network.

### Datasets
Full file: [field/DATASETS.md](field/DATASETS.md) (A7; nothing downloaded by A7).
- Keyless and on disk: FIRMS country-year CSVs for the six study fires (RLF `raw/<fire>/firms/`); GOES-16/18 FDC netCDF for Camp (408), Palisades (2,216), Eaton (2,483), Lahaina (383), none for Creek; FEDS half-daily perimeters; OSM extracts and road graphs (RLF `raw/osm_extracts/`); NIST Camp tables and events (RLF `fires/camp_2018/`); FSRI Lahaina reports; Choi KFS_01 arrival raster (Korea, descriptive only).
- Keyless, not on disk: Copernicus DEM, Himawari raw segments, Open-Meteo ERA5, Census TIGER, LANDFIRE, MTBS, FPA FOD, Sim2Real-Fire. WildfireSpreadTS is 48.4 GB, too large for tonight's cap.
- Need a key or account: Korea Forest Service OpenAPI, KMA GK-2A fire product, FIRMS area API, Kaggle NDWS (a Hugging Face mirror exists).
- Not found: a public Camp Fire GPS evacuation dataset, a Lahaina traffic dataset, a Korean evacuation GPS dataset.
- Sealed: NIROPS parts b, c, d; Kincade 2019; the WFIGS 2021 perimeters without an IRWIN id.

### My system
Full file: [field/SYSTEM_INVENTORY.md](field/SYSTEM_INVENTORY.md) (A0). Test suites rerun tonight and what passed, best numbers with their files, and the known weaknesses: no forecast beats persistence; road blocking from cell contact has almost no specificity on Camp (22 of 23 passable reports marked blocked); observation width dominates on real fires; coupled-defense results are simulated worlds; the code bases are not merged.
