# Field map: detection layer (A1)

Status: PARTIAL (see "Coverage and limits" at the end). Written 2026-12-08, 01:20 to 02:00 CST.
Every cited work is listed in refs_checked.md with how it was confirmed. Numbers below come from the work named next to them. "Read" means I opened the full text (or the full product document); "abstract" means I only confirmed the abstract.

## 1. Taxonomy of approaches

1. Polar-orbiting active fire. MODIS (1 km, Collection 6, Giglio 2016) and VIIRS (375 m I-band, Schroeder 2014). A given place is seen about twice a day per satellite. Sentinel-3 SLSTR adds more passes.
2. Geostationary active fire. GOES-R ABI with the FDC product (Schmidt, ATBD v2.7, 2020), Himawari-8/9 AHI, GK-2A AMI, MSG SEVIRI, MTG FCI. About 2 km pixels. Scans every 1 to 15 minutes depending on region and mode.
3. New constellations. OroraTech (thermal CubeSats, 200 m GSD, on-board detection; Pörtge 2026, Rötzer 2026), FireSat (Earth Fire Alliance, Google; stated target only), FireBird/BIROS (DLR).
4. Machine-learning detectors on satellite data. Mostly geostationary, aimed at lower latency or higher recall than the operational product (Jang 2019, Kang 2022, Zhang 2023, Sung 2025, Vanunu 2026a, 2026b).
5. Ground cameras with AI smoke detection. HPWREN and FIgLib (Dewangan 2022), ALERTCalifornia (formerly ALERTWildfire), Pano AI, older systems such as FireWatch and ForestWatch (Matthews 2011, as reported by Govil 2020). Tower siting by viewshed (Heyns 2019).
6. Drones and ground sensor networks. Drone routing for detection (Puech 2026), gas or line sensors, IoT nodes (many papers, few field numbers), analytic sensor count vs time to detection (Fierens 2009).
7. Lightning and human reports. Lightning networks near fire origins (Hatchett 2024). 911 calls are the usual reference that camera networks compare against (Govil 2020; ALERTCalifornia news).
8. Fire start and fire arrival time from detections. Date and ignition point from MODIS clusters (Benali 2016). Fire arrival time maps from first-detected and last-clear pixels (Mandel 2019; Farguell 2018, 2021). Ignition likelihood models (Haley 2018). Generative reconstructions with a GOES-derived ignition time (Shaddy 2024, 2026). Uses in coupled fire and air-quality runs (Lassman 2023).
9. Evaluation and requirement studies. Validation of GOES-16 FDC (Hall 2019), GOES/VIIRS misalignment (Vanunu 2026c), specular false alarms (sparkle dataset 2023), operational efficacy reviews (Wilson 2026), mission requirement documents (ATBD), simulation of geostationary detection (Coppo 2015), constellation trade-offs (Shah 2019; Memis 2023).

## 2. State of the art, with numbers and their settings

### Geostationary
- GOES-R ABI FDC (ATBD v2.7, Nov 2020, read). CONUS refresh 5 min. Full disk every 10 or 15 min by scan mode. Product latency requirement 266 s. Minimum detectable fire was first estimated at about 0.004 km2 (4,000 m2) for an 800 K fire at the sub-satellite point in clear sky; the ATBD adds that smaller fires are seen in practice. Processing stops at 80 degrees view angle; best results within 65. A temporal filter "trades off early detection" for confidence. Opaque cloud often hides the fire. Sun-glint zones are blocked.
- One documented ignition. Kincade 2019 (Lindley 2020, abstract): the FDC registered the fire 5 min after ignition. The hotspot was visible in raw SWIR 52 s after the camera network saw the heat source. This is one fire with a clean view.
- Korea. Himawari-8 (Jang 2019, read): median first detection 20 min, mean about 24 min after the reported start, over 52 detected fires; fires under 0.7 ha are hard to detect. March 2025 fires (Sung 2025, read): mean lag after the reported ignition, over 9 events seen by all products: GK2A model 12.9 min, Himawari WLF 16.3 min, GK2A FF 18.2 min, MODIS 210.1 min, VIIRS 318.1 min. For Uiseong: geostationary 22 to 36 min, polar 93 to 196 min. Recall of the best model was only 0.329. The abstract and results give different polar ranges.
- Machine learning against the operational product (abstracts). A CatBoost model on ABI had F1 0.16 to 0.38 above FDC, and was earlier than both VIIRS and FDC on 26 of 51 events, against 6 for FDC (Vanunu 2026a). On MTG FCI, 1 km models found fires up to 260 min earlier than baseline products (Vanunu 2026b). About 12% of fire events are spatially misaligned between FDC and VIIRS, which biases evaluations that treat VIIRS as the reference (Vanunu 2026c).
- False alarms. Solar plants and greenhouses reflect sunlight into ABI and cause FDC commission errors (sparkle dataset 2023, abstract).

### Polar-orbiting
- Time between looks. A European study measured a median of 7 to 9 h between polar observations, and a median 2.2 h from FIRMS detection to the public feed (Anastachas 2026, read; youth-organisation preprint, not peer-reviewed).
- FEDS (Chen 2022, read). VIIRS 375 m, 12-hourly perimeters, California 2012 to 2020. Burned-area ratio to FRAP 1.091 (2018), regional F1 0.884, positional uncertainty about 500 m (1 SD). The authors state that windy grass fires can spread unseen between overpasses, and that swath-edge pixels and plume parallax shift locations.

### New constellations (stated targets, not results)
- FireSat: a 5 m by 5 m fire within 20 min once the full 50+ satellite constellation flies (Google blog, 17 Mar 2025, read 8 Dec 2026).
- OroraTech: 10 satellites in Jan 2026, 200 m GSD, about 400 km swath, on-board detection, planned global revisit about 30 min (Pörtge 2026, EGU abstract).

### Ground cameras
- FIgLib and SmokeyNet (Dewangan 2022, read). 315 fire sequences, 101 HPWREN cameras, 30 stations, 2016 to 2021, frames about 60 s apart. Test F1 82.59%, precision 89.84%, recall 76.45%. Time to detection 3.12 min, counted from the first labelled smoke frame, not from ignition. Night fires removed. No false positives per camera-hour. The dataset is about half positive.
- Live prototype (Govil 2020, read). 65 HPWREN cameras for 9 days. Median 13.5 min from first visible smoke to detection (range 3 to 50). About 0.66 false detections per camera per day; 79% of notifications were false. On archived images of the Holy Fire 2018, detection came 8 min before the first 911 call.
- ALERTCalifornia (Route Fifty news, 1 Jul 2026, read 8 Dec 2026). 1,263 camera sensors. In more than half of about 3,600 CAL FIRE incidents in 2025 the system alerted officials before 911 callers. No delay or false-alarm numbers given.
- Pano AI (company page, read 8 Dec 2026). 6 MP dual camera with 30x zoom; cloud AI with human review of every detection. The page gives no delay or false-alarm numbers.

### Drones
- Puech 2026 (abstract). Joint siting and drone routing tested out of sample on 3,693 California ignitions (2021 to 2024): at a $100M five-year budget, 97.3% detected and 74% within the first hour.

### Fire start and arrival time from detections
- Benali 2016 (read). MODIS clusters inside known perimeters, five regions. About 50% of ignition lags under 6 h, 65% under 12 h, 81% under 24 h. Satellite ignitions were usually later than reported ones. Retrospective: it needs the final perimeter.
- Farguell 2021 (read). SVM in space and time on fire and clear-ground pixels. Ten largest California fires of 2020. Dice about 0.82, POD about 0.86, FAR about 0.21 against IR perimeters. No ignition-time estimate and no interval on arrival time.
- Mandel 2019 (abstract). Fire arrival time from "first detected" and "last clear" times as constraints, solved by optimisation; mentions soft constraints and a probabilistic reading.
- Shaddy 2026 (read). Ignition time is the earliest high-confidence GOES detection in a 12.8 km box. Training adds an ignition error drawn uniformly from 0 to 2 h, based on 17 fires. Dice 0.81 on 5 fires. No measured ignition error, no interval used downstream.

## 3. Datasets and benchmarks
- FIRMS archive (MODIS, VIIRS) by country and year: keyless. GOES-16/18 ABI L2 FDC on AWS: keyless. Himawari-8/9 on AWS: keyless.
- FIgLib (HPWREN smoke sequences, Dewangan 2022): public.
- FEDS perimeters (Chen 2022): public feature API.
- GK2A, Korean KFS fire records: access not checked tonight.
- No public benchmark scores a detector by warning time before a leave-by time. Benchmarks score pixels (F1, POD, FAR) or delay after first visible smoke.

## 4. Open problems as the field states them
- Little evidence on operational efficacy; research should measure how detection efficacy varies with sensor specs, deployment and environment; several technologies should be combined for redundancy (Wilson 2026, abstract).
- Need for integrated, interoperable EO systems and field-checked measurements (Pascolini-Campbell 2026, abstract).
- Cloud, smoke and terrain; small fires under 0.7 ha missed at 2 km (Jang 2019); fast windy fires unseen between overpasses, view-angle and parallax errors (Chen 2022).
- Cameras: false positives from low cloud and haze, no night data, datasets far from the real rate of smoke (Dewangan 2022); approximate start times make delay numbers estimates (Govil 2020).
- Fire arrival time: better handling of pixel footprint, confidence thresholds, adding GOES (Farguell 2021); fuel and weather conditioning and longer horizons (Shaddy 2026).
- Korea: low recall, missed fire at the day-night transition when spread was fastest, address-based reference points (Sung 2025).

## 5. Where WildfireGuardian stands (honest)
- No detection layer of its own. It uses FIRMS and GOES detections as inputs and labels.
- Fire-start look-back label: 45 of 240 fires got an earlier onset label, median lead 42 min over the first standard detection, fire bootstrap 95% 22 to 84 min. I traced this to /Users/jp/Desktop/wfg-overnight-20261205/overnight/staged/DDIR/e3/src/results/HEADLINE_NUMBERS.md (item 3; source file release/live-v0.1/onset_labels.csv, which I did not open). That file says the onset is the first frame distinguishable from background, not the true ignition, and that the false-onset control E1 could not be recomputed. Treat it as a claim.
- Live detector: Gate D1 failed, 7 of 97 fires alerted before the operational GOES product, 57 with no alert (same file, item 4).
- RESEARCH_GAP_AND_SOFTWARE_STRATEGY_2026-12-08.md, detection part, checked:
  - "120 min before operational GOES FDCC" is not in HEADLINE_NUMBERS.md. Not confirmed.
  - "geostationary scans every 2.5 to 5 min": the ATBD gives 5 min for CONUS and 10 or 15 min full disk. Himawari 2.5 min and ABI 1 min mesoscale were not checked tonight.
  - SmokeyNet numbers (83.62% accuracy, F1 82.83, 2.94 min) differ from the journal version I read (83.49%, 82.59, 3.12 min). Likely a different table or version; cite the journal table.
  - "Baldota et al. 2022" (arXiv 2212.14143) resolves in OpenAlex to Remote Sensing 2023, 15:2790, first author Bhamra.
  - FEDS 1.091 matches Chen 2022.
- Hardware folder exists at /Users/jp/Desktop/wfg-software-max/wildfireguardian/hardware (firmware, field logger); not read tonight.

## 6. Coverage and limits of this map
- Searches: see SEARCH_LOG.csv. The OpenAlex REST API rate-limited (HTTP 429 and truncated reads) on 10 queries; I reran those topics through the OpenAlex MCP tool and web search. Semantic Scholar queries also hit 429.
- Several key papers were closed or returned 403 (Koltunov 2012, Koltunov 2016, Hall 2019, Wooster 2021, Wilson 2026 full text). I use only their abstracts or metadata.
- Not covered in depth: SEVIRI and MTG operational products, Sentinel-3, crowd reports (Watch Duty), emergency-call timing studies, HPWREN ignition library details beyond FIgLib.

## Candidate gaps

Each gap: one technical sentence; closest works and what each lacks; the evacuation decision it changes.

**G1 (checks D-a). Detection requirements derived from leave-by times. Status: ALIVE (to my knowledge).**
Gap: no work derives the revisit R, delivery delay D, smallest detectable fire A and false-alarm rate that a sensor needs so that a stated share of communities on real fires and roads is warned at least a fixed margin before its leave-by time.
Closest: Puech 2026 optimises detection within one hour, not warning before a leave-by time. FireSat and OroraTech state revisit and size targets with no link to outcomes. The ABI ATBD sets latency (266 s) and size (about 0.004 km2) as product requirements, not outcome requirements. Wilson 2026 asks for efficacy vs sensor specs but gives no method. Sung 2025 and Jang 2019 measure delay only. Trigger-boundary work such as k-PERIL (Kalogeropoulos 2023, abstract) places a boundary where the fire is one evacuation time away and varies wind, weather and fuel, but its abstract does not include detection delay or sensor revisit; I did not read the full text.
Decision: the latest time to issue an evacuation order per community; the number that moves is the share of communities with a positive warning margin.

**G2 (checks D-b). Ignition time as an interval carried into leave-by times. Status: ALIVE, partly touched.**
Gap: the unknown time between ignition and first detection, bounded by the last clear look and the first detection, is not carried as an interval into road-blocking and leave-by computations, so no leave-by time is shown to hold for every ignition time consistent with the detections.
Closest: Benali 2016 gives point ignition dates with lags of hours and needs the final perimeter. Shaddy 2026 takes the earliest GOES detection as ignition and uses a 0 to 2 h uniform error only in training. Farguell 2021 gives no interval. Mandel 2019 uses first-detected and last-clear constraints but returns a most likely arrival time. None feeds a routing decision.
Decision: leave-by time per community; the number that moves is how many leave-by times stay valid across the ignition interval.

**G3 (checks D-c). Geostationary vs polar delay in steep Korean terrain. Status: PARTLY CLOSED.**
Gap: detection delay and misses as a function of slope, view angle, cloud and time of day for fast fires, and what that delay does to community warning margins, have not been measured.
What closes part of it: Sung 2025 already measured mean delays for March 2025 Korean fires (GEO 12.9 to 18.2 min, polar 210 to 318 min, 9 events) and Jang 2019 for earlier Korean fires (median 20 min). Remaining: conditioning on terrain and view angle (neither does), larger samples, and the step to warning margin. Lindley 2020 is one clean US case.
Decision: whether a geostationary-only warning chain is enough for Korean mountain villages; the number that moves is warning margin per village.

**G4 (new). Censored fire-arrival intervals at road segments with a coverage test.**
Gap: no published method turns first-detected and last-clear observations into a lower and upper bound on fire arrival time for each road segment and tests how often the observed arrival falls inside the bound.
Closest: Mandel 2019 and Farguell 2021 give point estimates of arrival time. Chen 2022 assumes everything between two perimeters burned and reports about 500 m position error. Shaddy 2026 gives a sample spread with no coverage test.
Decision: when each road is treated as blocked; the number that moves is the share of blocked roads missed, and the leave-by time.

**G5 (new). False-alarm budget stated in evacuation terms.**
Gap: detector false alarms are reported per notification, per camera-day or per pixel, never as unnecessary warnings per community per season traded against missed warnings before the leave-by time.
Closest: Govil 2020 (about 0.66 false detections per camera per day; 79% of notifications false). Dewangan 2022 (no false positives per camera-hour). Vanunu 2026a (F1 only). Sparkle dataset 2023 (counts of specular false alarms, no decision link). The project's own Gate D1 used a per pixel-site-day budget.
Decision: whether an automatic detection may trigger a warning before human confirmation; the number that moves is unnecessary warnings per community against margin gained.
