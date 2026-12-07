# FIELD_FORECAST: the fire-spread forecast layer

Task A2, WildfireGuardian overnight run, 8 Dec 2026. Written 01:20 to 01:45 CST.
Inclusion rules: `INCLUSION_RULES.md` (written before screening). Searches: `SEARCH_LOG.csv`. Works: `works.csv` (50 rows). Citation checks: `refs_checked.md`.

Status of the evidence. 37 completed queries over OpenAlex, Crossref, arXiv and web search. About 448 records screened by title and abstract (duplicates across sources included). 50 works extracted. 8 read in full or in large part (Dayan 2026, Gopakumar 2026, Huot 2022 results section, Song 2026, Juliano 2024, Farguell 2021, Yu 2026, Andrianarivony 2024). The rest were checked at abstract or record level; `works.csv` column `read_level` says which. A batch of 28 direct OpenAlex API queries failed with HTTP 429 and is logged as such. Every number below comes from a work marked in `refs_checked.md` or from a file path in the user's repos.

## 1. Taxonomy of approaches

1. Semi-empirical rate-of-spread laws and fire growth on a landscape. Rothermel 1972 surface spread; FARSITE (Finney 1998, elliptical Huygens growth); ELMFIRE (Lautenberger 2013, level set with automated calibration); Prometheus/W.I.S.E. on the Canadian FBP system (Bennett 2026); commercial Wildfire Analyst (Cardil 2023). Rules of thumb such as ROS near 10% of the 10 m wind speed (Cruz and Alexander 2019).
2. Coupled fire-atmosphere models. WRF-Fire (Coen 2013), WRF-SFIRE (Mandel 2011), FIRETEC (Linn 2002), QUIC-Fire (Linn 2020, fast, built for prescribed fire). Urban spread models driven by these winds, such as SWUIFT (Juliano 2024; Szasdi-Bardales 2025).
3. Spotting and ember transport. Reviews (Koo 2010), maximum spotting distance from crown fire (Albini, Alexander and Cruz 2012), statistical drivers of long-distance spotting (Storey 2020), spotting parameterisation inside WRF-SFIRE (Trucchia 2019), and observation-based reconstruction (Lareau 2026, Camp Fire).
4. Data assimilation. Ensemble Kalman filters on front markers (Rochoux 2015), EnKF with FARSITE (Srivas 2016), satellite detections into WRF-SFIRE (Mandel 2014), ensemble score filters (Shi 2026), and arrival-time estimation from active-fire pixels (Farguell 2021).
5. Ensembles and probabilistic output. Weather-scenario ensembles and burn probability (Finney 2011), ensemble generation and scoring (Allaire 2020), multi-model ensembles for evacuation triggers (Kalogeropoulos and Rein 2026).
6. Machine-learning spread models and emulators. Next-day mask prediction (Huot 2022 NDWS; Gerard 2023 WSTS; Lahrichi 2026 WSTS+; Guillen 2026 AFSeq), simulation-trained models (Li 2024 Sim2Real-Fire), generative surrogates (Yu 2026 diffusion; Shaddy 2026 flow matching for arrival time).
7. Distribution-free uncertainty. Conformal risk control applied to next-day fire masks (Dayan 2026), built on general methods: conformal risk control (Angelopoulos 2024), adaptive conformal inference under shift (Gibbs and Candes 2021), spatial conformal prediction (Mao 2023).
8. Fuels and fuel moisture inputs. Korean crown fuel allometry (Song 2026); fuel moisture models (screened, not extracted in detail tonight).
9. Verification. Overlap and distance scores on perimeters (Filippi 2013 and 2014; Duff 2016; Bennett 2026), ROS error (Cardil 2023), pixel AP and F1 against persistence (Huot 2022; Gopakumar 2026), coverage and flagged area under a risk target (Dayan 2026).

## 2. State of the art, with numbers and their settings

Operational physics models.
- Wildfire Analyst Enterprise, run automatically on 1,853 California initial-attack fires: ROS errors and biases described as reasonable, with fuel models under-predicting ROS in timber (Cardil 2023, abstract). ROS only; no arrival at roads; no persistence baseline.
- W.I.S.E. on 19,848 fire-days of 2,210 Canadian fires against satellite-derived daily boundaries: mean F1 0.259 with default settings, 0.498 when burn duration is tuned, 0.539 when wind direction and burn duration are tuned (Bennett 2026, abstract). The tuned runs use information from the observed day, so they show sensitivity, not forecast skill.
- Coupled runs of extreme WUI fires remain single case studies. Lahaina: WRF-LES at 100 m driving SWUIFT at 10 m and 5 min; agreement with witness reports and video is qualitative, there was one run, and no wind observation existed inside the area (Juliano 2024, read in full). Marshall: WRF-Fire coupled offline to SWUIFT; best match with high-resolution wind and varied building types (Szasdi-Bardales 2025, abstract level).

Machine learning on public benchmarks.
- NDWS: the best neural network reached AUC-PR 28.4% against 11.5% for persistence; the previous fire mask alone gave 22.9% (Huot 2022, results section). Most of the skill comes from where the fire already is.
- WSTS: persistence AP is 0.287 in the 2021 test year and 0.193 averaged over four years, as reported by Gopakumar 2026 from Gerard 2023. On fold 0, the model with the highest AP (0.562) flags 4 to 5 times the observed active-fire area at threshold 0.5, and only 3 of 6 models beat persistence F1 (0.535) once a threshold is applied (Gopakumar 2026, read in full). Single fold, one seed, two custom models tuned with test metrics visible (the authors say so).
- Newer datasets: WSTS+ adds four years (Lahrichi 2026); AFSeq has 1,194 events from 2023 to 2026 in 8 countries (Guillen 2026); Sim2Real-Fire has about 1M simulated and 1K real scenarios (Li 2024). None of these abstracts reports a decision-based score.

Probabilistic and distribution-free forecasts.
- Diffusion surrogate: on simulator test sets for the Chimney and Ferguson landscapes, hit rate 87.5% against 73.6% for the deterministic network (Chimney). Training and test data are synthetic cellular-automata runs with wind fixed at 5 m/s; no observed progression and no coverage test (Yu 2026).
- Flow matching: samples of fire arrival time in 3 h windows, recursive to 24 h, trained and scored against WRF-SFIRE runs, not observations; no coverage guarantee (Shaddy 2026, abstract).
- Conformal risk control on NDWS: at threshold 0.5 a U-Net covers 39% of next-day fire pixels; with CRC at a 5% false-negative target it covers 94.7% while flagging 14.9% of pixels (Dayan 2026, read in full). Pixels from all patches are pooled as if exchangeable, which the author lists as a violation; there is no fire-level split, no temporal-shift test, no arrival time and no road.
- Multi-model ensemble triggers for Fort McMurray 2016 (FARSITE, Prometheus/W.I.S.E., ELMFIRE, EPD, EPD-ConvLSTM): the models give different trigger boundaries, and under rapid spread the triggers lie beyond practical detection distances (Kalogeropoulos and Rein 2026, abstract). One fire; no coverage test against the observed fire in the abstract.

Arrival time from observations.
- SVM arrival time from MODIS/VIIRS Level-2 pixels on the 10 largest California 2020 fires: Sorensen 0.82, POD 0.86, FAR 0.21 against airborne IR perimeters; burned area tends to be over-estimated; no per-location uncertainty interval (Farguell 2021, read in large part).

Extreme runs and spotting.
- Camp 2018: radar and satellite show organised spotting; most spot fires landed 1 to 5 km ahead of the front and some 8 to 10 km (Lareau 2026, abstract). The author states that models without ember transport and plume feedback are limited.
- Lahaina 2023: downslope winds above 30 m/s, then a hydraulic jump moving inland that reversed winds and produced runs in several directions (Juliano 2024).

Korean fuels.
- Song 2026 (Forests 17:549): crown fuel biomass of Pinus densiflora from 67 destructively sampled trees at 7 sites, log-log regression on DBH only, adjusted R2 from 0.783 (branches over 4 cm) to 0.945 (total crown fuel), DBH 5 to 35 cm (read in full). It does not derive canopy bulk density or canopy base height, has no test on independent trees, and the authors caution that the estimates do not directly predict crown fire behaviour. Note: the first author, Song Jae-hak, is the reviewer named in PROJECT_MASTER_CONTEXT.md section 7.

## 3. Datasets and benchmarks (forecast layer)

| name | content | what it can test | limits |
|---|---|---|---|
| NDWS (Huot 2022) | 1 km MODIS next-day masks, US, 64x64 patches | pixel skill vs persistence | daily, coarse, no arrival time |
| WSTS (Gerard 2023), WSTS+ (Lahrichi 2026) | VIIRS 375 m daily, 607 fires 2018-2021, plus 4 years | multi-day pixel skill | VIIRS labels are detections, not burned area |
| AFSeq (Guillen 2026) | 1,194 events 2023-2026, 8 countries | multi-day sequences, small fires | new, not checked for keys tonight |
| Sim2Real-Fire (Li 2024) | 1M simulated, 1K real scenarios | sim-to-real transfer | simulated labels |
| Canadian Fire Spread Dataset (used by Bennett 2026) | daily satellite-derived boundaries | perimeter scores | Canada only |
| GOFER hourly perimeters, NIROPS IR (used in the user's repo) | hourly / airborne perimeters | arrival time at roads, buffers | see A7 for access |

A7 owns licences and access. Keyless use is not confirmed here for AFSeq, Sim2Real-Fire or the Canadian dataset.

## 4. How forecasts are verified, and what is missing

- Pixel scores dominate ML work (AP, F1, IoU). Gopakumar 2026 shows the AP ranking flips under a threshold and recommends reporting persistence and the predicted-to-observed area ratio. Persistence is a strong baseline on pixel scores (Huot 2022; Gopakumar 2026).
- Physics-model studies use overlap, Hausdorff distance or ROS error (Bennett 2026; Cardil 2023), and arrival-time agreement scores exist (Filippi 2013).
- Decision scores are rare. Dayan 2026 frames coverage and flagged area as evacuation quantities but on pixels. Kalogeropoulos and Rein 2026 turn ensemble spread into trigger boundaries for one fire. I found no work that scores a spread forecast by the error it causes in a leave-by time or in the set of roads blocked before people pass, against persistence. This search was 37 queries in one night; the kill search (Part B) should look again.

## 5. Open problems as the field states them

- Metrics: task-specific metrics block comparison; the review calls for composite and operational metrics, including agreement with managers' decisions and lead time (Andrianarivony 2024).
- Data: missing real-time fuel moisture and wind direction, label quality, under-covered regions, and doubt about simulator-trained models transferring to real fires (Andrianarivony 2024).
- Thresholds and calibration: work should report thresholded metrics, persistence and area ratio, and be checked against firefighters' judgement (Gopakumar 2026).
- Exchangeability and shift: pixel pooling breaks the conformal guarantee; temporal and geographic shift is untested; class imbalance collapses the three-way zones (Dayan 2026).
- Extreme WUI runs: single deterministic runs, no wind observations, call for ensembles and faster runs (Juliano 2024); models without ember transport and plume feedback miss spotting-led surges (Lareau 2026).
- Surrogates: trained and tested on simulators; future work on observational data (Yu 2026; Shaddy 2026).
- Korean crown fuels: more predictors, LiDAR, and testing on independent trees needed (Song 2026).

## 6. Where my system stands (honest, with paths)

Files read (read only): `/Users/jp/wildfireguardian-forecast/research/forecast-v2/RESULTS.json`, `.../forecast-v2/per_fire.csv`, `.../research/kcf-evidence/NEGATIVE_RESULTS.md`, `.../research/kcf-margin/RESULTS.md`, `.../research/kcf-abstain/RESULTS.md`, `.../research/kcf-spot/RESULTS.md`, `.../research/kcf-idea-forecast/RESULTS.md`, `.../research/kcf-gust/RESULTS.md`. The clone at `/Users/jp/Desktop/wfg-software-max/wildfireguardian` did not exist when I looked (01:03 CST), so I used `/Users/jp/wildfireguardian-forecast` (a checkout with the same forecast/ and research/ folders). `~/wildfireguardian-forecast-data` holds only `WildfireGuardian/wildfire_burned_area_hourly` at top level; not opened further.

Claim checks.
1. Claim (PROJECT_MASTER_CONTEXT.md section 3 and 7): "SMOKE scored worse than no new burn on all six US fires with airborne surveys." Partly true, worded too broadly. In `forecast-v2/per_fire.csv`, the routing default checkpoint `c651_mc` has negative Brier skill against persistence on 6 of 6 fires (from -0.41 to -5.45), and NEGATIVE_RESULTS.md row 2 gives its Brier as 0.009852, about 2x persistence. The selected model `d4_wind` has positive skill on 5 of 6 fires (negative on Lava, -0.045); its pooled Brier 0.004927 vs persistence 0.004997 has a 95% CI that includes zero (row 1), and `RESULTS.json` says `criteria_pass: false`, calibration failed, `report_status: HOLD`. Correct wording: the default checkpoint was worse than persistence on all six fires; the best checkpoint was not shown to differ from persistence.
2. Claim: "safety buffer 3.8 km at 5 h, held-out miss 6.2 to 6.6%, failed on 25 March 2025." True as written in `kcf-margin/RESULTS.md`: 3.8 km (5 h) and 5.0 km (8 h) set by split conformal over 28 California fires (GOFER hourly), leave-one-fire-out miss 6.2% and 6.6% (95% CI 0.6 to 22% and 0.7 to 23%). On 25 March 2025 it missed every hour 10 to 20 KST, with 5 h reach up to 40.1 km. Note the wide CIs from n = 28 fires; the fastest 10% of hours miss 17.5%.
3. The user's system already has a fire-level conformal buffer (kcf-margin), an abstention rule that withheld all 11 hours on 25 March from forecast 850 hPa wind beyond the calibration range (`kcf-abstain/RESULTS.md`), and a spotting layer that failed its tests (kcf-spot: 0 of 258 unexplained misses removed; oracle ceiling 13 of 258).

What this means for the field map. The user's forecast work is evaluated more strictly than most published ML spread work (preregistered protocols, persistence baselines, fire-level leave-one-out, negative results kept). The weaknesses are the same ones the field has: the buffer is radial (not per road, not directional), it fails under the regime shift that matters most (25 March), the spotting layer adds nothing measurable, and the CNN forecast does not beat persistence.

## 7. Check of the prompt's candidates F-a to F-d

- F-a (decision-error scoring against persistence and climatology): supported. Closest works score pixels, perimeters or ROS; the review literature asks for operational metrics. ALIVE on tonight's evidence.
- F-b (distribution-free buffers on arrival at road segments, fire as the exchangeable unit): partly closed. Dayan 2026 applies conformal risk control to spread maps (pixel unit, no arrival time); the user's own kcf-margin already uses split conformal with the fire as the unit on radial reach. What remains is the road-segment, directional arrival-time version with a tested miss rate on held-out fires.
- F-c (conservative arrival bound for ember-led runs): supported as a gap in the literature, but the user's kcf-spot test already failed on the same idea. High risk.
- F-d (Korean crown fuels from Song 2026): weak. Song 2026 gives biomass from DBH only, not canopy bulk density or base height, and the authors warn against direct use for crown fire behaviour. A test needs stand DBH maps; keyless access not confirmed. Lower priority.

## Candidate gaps

1. **G-F1. Road-segment fire-arrival safety buffers with fire-level conformal coverage.** Gap: a lower bound on fire arrival time at each road segment, set by split conformal or conformal risk control with the fire (not the pixel) as the exchangeable unit and a directional nonconformity score, with its miss rate tested on held-out fires. Closest: Dayan 2026 (CRC on NDWS pixels pooled across patches; no arrival time, no fire-level split, no roads); Shaddy 2026 (arrival-time ensembles scored against WRF-SFIRE, no coverage guarantee); Yu 2026 (synthetic data only, no coverage test); Kalogeropoulos and Rein 2026 (ensemble trigger boundaries, one fire, no miss-rate test in abstract); user's kcf-margin (fire-level conformal but radial km, not per road or direction). Decision changed: the leave-by time for each community, through the earliest time its exit road is blocked; the number that moves is the held-out share of road segments reached before the bound, and the median buffer in minutes.
2. **G-F2. Forecasts scored by leave-by-time error and missed blocked roads against persistence.** Gap: no checked work scores a spread forecast by the error it induces in leave-by times or in the set of roads blocked before departure, against "no new burn" persistence and a fixed buffer. Closest: Gopakumar 2026 (area ratio and F1 vs persistence; no roads, no timing); Huot 2022 (AUC-PR vs persistence); Bennett 2026 (F1, Hausdorff, no baseline in abstract); Filippi 2013 (arrival-time agreement, no decision); Andrianarivony 2024 (names operational metrics as an open problem). Decision changed: which forecast the router should trust at all; the number that moves is the share of communities whose computed leave-by time is later than the observed road blocking (unsafe) under each forecast. The user's SMOKE result (default checkpoint worse than persistence on 6 of 6 fires) suggests persistence may win here too, which is itself a reportable result.
3. **G-F3. A wind-rule baseline for arrival time at roads.** Gap: the field compares ML forecasts with persistence, which never predicts new arrival, but not with a parameter-free directional reach such as ROS near 10% of wind speed (Cruz and Alexander 2019) for arrival at roads. Closest: Cruz and Alexander 2019 (ROS only, no roads); Huot 2022 and Gopakumar 2026 (persistence only); Cardil 2023 (ROS error of an operational model, no simple baseline). Decision changed: whether any learned forecast earns its place in the leave-by computation; the number that moves is arrival-time error at road segments and the miss rate at equal buffer width.
4. **G-F4. Within-fire adaptive conformal buffers for blowups, checked per fire.** Gap: adaptive conformal inference (Gibbs and Candes 2021) guarantees long-run average coverage, but nobody has tested whether it keeps per-fire, per-hour coverage of road arrival during a sudden run such as 25 March 2025, where the static buffer missed 11 straight hours. Closest: Gibbs and Candes 2021 (method, long-run only); Dayan 2026 (static CRC, shift untested); user's kcf-adaptive2 (online Kalman margin worse than fixed) and kcf-abstain (withholds, does not widen). Decision changed: whether an order is issued or withheld for human review during a blowup; the number that moves is consecutive missed hours on the blowup day and the buffer width on calm days. Risk: ACI reacts only after misses, so the first hours of a run may still be missed; a negative result would show that the regime shift needs a forecast trigger, not only feedback.
5. **G-F5. Coverage of arrival bounds on fires with documented long-range spotting.** Gap: no checked work tests whether any arrival bound covers spot-fire-led arrival at roads on fires with documented spotting distances (Camp 2018: mostly 1 to 5 km, some 8 to 10 km). Closest: Lareau 2026 (observational reconstruction, no bound); Albini 2012 (maximum distance, not a coverage rate); Storey 2020 (drivers, no roads); Trucchia 2019 (spotting in WRF-SFIRE, not tested on observed spots); user's kcf-spot (failed, 0 of 258). Decision changed: leave-by times for communities downwind of a run; the number that moves is the miss rate of the bound on spot-led road blockings. High risk; a negative result would quantify how far spotting sits outside any buffer built from front speed.

Not listed as a gap: F-d (Song 2026 crown fuels). The work gives biomass, not the canopy variables a crown fire model needs, and the authors advise against direct behaviour use; the effect on any evacuation number is not yet testable on keyless data tonight.
