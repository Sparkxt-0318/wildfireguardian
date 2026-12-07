# FIELD_EVACUATION: the evacuation layer, and across layers

A4, 8 Dec 2026, 01:18 to about 02:40 CST. Status: PARTIAL (see "Limits of this map" at the end).

Files beside this one: `INCLUSION_RULES.md` (written before screening), `SEARCH_LOG.csv` (61 logged queries over Crossref, arXiv, OpenAlex and web search), `SCREENING.csv` (372 unique records from the REST searches, screened by the written rules; plus about 170 records seen through OpenAlex MCP queries, logged in `SEARCH_LOG.csv`), `works.csv` (47 works), `departure_delay.csv`, `order_times.csv`, `refs_checked.md`. Raw query output: `raw2/`. Text extracted from PDFs I read: `pdf/`.

Read levels (column `read_level` in works.csv): 7 works read in full (Grajdura NCST report, Zhao 2022 arXiv, Sun 2024 arXiv, Jiang 2026 arXiv, Wong 2020 report, Lu 2026 arXiv, FIRETWIN arXiv), 2 agency reports read in the relevant part (NIST TN 2135 Table 10; LAFD Palisades after-action report), 16 at abstract level, the rest title and metadata only. Elsevier, SAGE and Springer full texts were refused from this network (HTTP 403 or JavaScript wall), so most trigger-model papers are at abstract level. This is just below the target of 8 full reads; I count 7 full plus 2 partial.

Kincade 2019 is a sealed fire in this project. Three Kincade papers are cited as literature only. No Kincade data was opened.

---

## 1. Taxonomy of approaches

1. **Protective action triggers and trigger buffers.** A trigger is a line on the landscape: when the fire reaches it, a zone is told to act. The buffer is set by reversing fire travel time from the community.
   - Deterministic: Cova et al. 2005; WUIVAC (Dennison et al. 2006); evaluation on the 2003 Cedar Fire (Larsen et al. 2010); household-level staging (Li et al. 2015); fire plus traffic simulation (Li et al. 2018).
   - With evacuation time and a safety factor: PERIL (Mitchell et al. 2022).
   - Stochastic or probabilistic: k-PERIL (Kalogeropoulos et al. 2023), ensembles of spread models at Fort McMurray (Kalogeropoulos and Rein 2026), stochastic decision triggers (Ramirez et al. 2019).
   - After the fact: a framework for "dire" evacuations applied to Mati 2018 (Kalogeropoulos et al. 2024).
   - Conceptual frame: who should be warned, to do what, and when (Cova et al. 2016).
2. **WUI evacuation platforms and traffic simulation.**
   - Platforms: an open multi-physics framework (Ronchi et al. 2019) and WUI-NITY (Wahlqvist et al. 2021), with a verification test suite (Ronchi et al. 2023).
   - Traffic: review (Intini et al. 2019); agent-based models (Siam et al. 2022; Ma and Lee 2025 on damaged networks); a Berkeley simulation supported by survey data (Zhao and Wong 2021); a GNN surrogate for probabilistic planning (Pishahang et al. 2026).
   - Macroscopic LWR network model of Lahaina with optimised junctions (Lu et al. 2026).
3. **Departure behaviour and warning response.**
   - Surveys: Camp Fire (Grajdura et al. 2021); California 2017 to 2019 (Wong et al. 2020); Marshall Fire (Forrister et al. 2023); expected preparation time in three WUI communities (Jing et al. 2026 preprint).
   - Passive mobility data: GPS for Kincade (Zhao et al. 2022); Meta population tiles for Palisades and Eaton (Jiang et al. 2026); network mobility data for Canadian fires and Jasper 2024 (Borody and Wong 2025; Borody et al. 2026).
   - Review of 124 studies of evacuation travel behaviour (Atas et al. 2026).
4. **Evacuation time estimates, staged and zone orders.** ETE for part-time residents (Li 2022); staged evacuation with transient populations (Gamage et al. 2025); phased zone methodology WUI-PEM (Xie et al. 2024); timing of a three-level notification system (Liu et al. 2026 preprint); a sequential "order now or wait" rule tested against fixed triggers in NE Attica (Mejrissi 2026, data and code record only; the article was not found tonight).
5. **Shelter in place and temporary refuge.** Evacuate versus shelter-in-place modelling (Cova et al. 2011); Camp Fire notification, evacuation, traffic and temporary refuge areas (NIST TN 2252, Maranghides et al. 2023; not opened tonight).
6. **People without cars, care homes, hospitals.** Thin in what I reached tonight. Wong et al. 2020 report that respondents rated evacuation of carless people lowest among government actions (conclusion, p.58). A supported-evacuation optimisation preprint exists (arXiv 2608.05413, title only, not resolved, so not cited as evidence). The Camp Fire log records the hospital evacuation at 08:25 (NIST TN 2135 Table 10, p.52).
7. **Korea.** No peer-reviewed Korean evacuation-behaviour paper on the 2025 fires was found in Crossref by title. The best timing record I could reach is the official disaster-text (재난문자) export already in the project (see order_times.csv). The Korean evacuation guideline was not reached tonight: NOT RUN.

## 2. State of the art, with numbers and their settings

Only numbers I read in the source. Page or table in brackets.

**Departure timing.**
- **Camp Fire 2018 survey, n = 397** (Grajdura and Niemeier 2022 NCST report, p.32):
  - mean time residents became aware of the fire: 8:00 AM (SD 71 min);
  - mean departure: 9:33 AM; median departure: 9:00 AM;
  - 19% of respondents reported getting an evacuation order on 8 Nov;
  - receiving the CodeRed notice went with a 47 min longer preparation period (p = 0.00383).
  - Derived, not printed in the source: the gap between the two means is 93 min. This is a difference of means, not a delay percentile.
- **Kincade 2019, GPS** (Zhao et al. 2022, Sec.4.4.1). Of all evacuees: 38% left under an order, 33% left on their own before any order, 23% were shadow evacuees from outside the zones, and 7% left on a warning. Survey compliance was about 80%; GPS-inferred compliance was 46%. The authors call this gap unexplained.
- **Kincade 2019, GPS, delay after the zone's order or warning** (Sun et al. 2024, arXiv 2402.06639, Table 1 p.12; Kincade is literature only).
  - Delay is departure minus the zone's order or warning time, set to 0 for those who left before it (Eq.1).
  - Across 135 block groups (778 evacuees), the block-group median delay averaged 2.684 h (SD 3.500 h, range 0 to 17.047 h).
  - This is a spread of medians across places, not individual percentiles.
- **Palisades and Eaton 2025, Meta tiles** (Jiang et al. 2026). Cumulative evacuation reached about 40% within 24 h in both fires. The data come in 8-hour bins, and the authors say this limits timing precision.
- **California 2017 to 2019 surveys, n = 37, 175 and 254 evacuees** (Wong et al. 2020).
  - Night departures (6 PM to 6 AM): 51% to 73%.
  - Carr Fire: 78.3% left on a single day (Table 13).
- **Finding for the build:** no source I read tonight gives individual wildfire departure delay after an order or warning as percentiles in minutes. The closest is Sun et al. 2024: block-group medians, Kincade, in hours. departure_delay.csv records this row by row. Two candidate sources could not be read: Forrister et al. 2023 (delay time regression) and Borody and Wong 2025 (departure curves). They must be read before E-a can use a published p50 or p90.

**Traffic.** Lu et al. 2026, on the Lahaina network: reversing one southbound lane lets 685 more vehicles out in the congested regime, and a fourth lane adds nothing (Sec.6). Travel demand is a congestion parameter on source roads. It is not a departure-time distribution.

**Documented order times** (order_times.csv). All local times; UTC is in the table.
- **Camp 2018**, incident log (NIST TN 2135 Table 10, pp.51 to 52):
  - 06:55, request for a Pulga order;
  - 08:02, call for immediate evacuation of all of Paradise;
  - 08:16, orders on the radio for zones 3, 2, 7, 8, 13 and 14.
- **Palisades 2025:** the earliest orders were issued at 12:07 (LAFD after-action report, p.32). Jiang et al. 2026 Table A1 gives 12:00.
- **Eaton 2025:**
  - earliest order at 19:27 on 7 Jan (Jiang et al. 2026, Table A1);
  - East Altadena at 20:00;
  - West Altadena at 03:25 on 8 Jan (LAist, 18 May 2026; also Jiang et al. 2026).
- **Lahaina 2023**, EAS and WEA orders (Maui Now timeline, 22 Apr 2024):
  - Kulalani at 16:00;
  - Kelawea Mauka at 16:10.
  - Field directives started at 15:06 to 15:07.
- **Uiseong-Andong 2025**, official texts:
  - earliest Uiseong evacuation order text at 12:50:32 on 22 Mar;
  - Andong Gilan-myeon texts at 21:29 on 22 Mar and 16:12 on 25 Mar.
  - The source is a user-supplied export; its portal is not stated.
- **Creek 2020:** NOT FOUND.

## 3. Datasets and benchmarks

- **Survey microdata.** Camp Fire survey (Grajdura; access not checked). LA 2025 household evacuation survey dataset (Blumenberg et al. 2026, DesignSafe DOI 10.17603/ds2-5493-2446; access terms not checked).
- **Passive mobility.**
  - Meta Data for Good population and movement tiles: open and privacy-protected according to Jiang et al. 2026, but an account may be needed. Not checked tonight, so not usable in a keyless build without confirmation.
  - GPS panels: commercial.
- **Incident timelines.** NIST TN 2135 and TN 2252 for Camp (public PDFs). LAFD and LA County after-action reports for Palisades and Eaton (public PDFs). FSRI timeline for Lahaina (public PDF at ul.org; not opened tonight). Korean disaster texts (already in the clone, research/kcf-validate/inputs/).
- **Benchmarks.** No shared benchmark for wildfire evacuation timing was found. The nearest thing is the WUI evacuation model verification suite (Ronchi et al. 2023), which checks model behaviour against expected answers, not against observed evacuations.

## 4. Open problems as the field states them

- **Order timing and preparation time.** Grajdura and Niemeier say future work would benefit from understanding how order timing relates to preparation time (NCST report p.33).
- **Survey versus GPS compliance.** The gap (about 80% versus 46% at Kincade) needs research (Zhao et al. 2022, Sec.4.4.3).
- **Wong et al. 2020** list these gaps: wildfire evacuation behaviour, vulnerable populations, rural communities, cascading threats and recovery. They also ask for empirically driven phased evacuation plans (Recommendation 8).
- **Triggers in practice.** They are often set by landmarks, with no safety factor and no account of fire spread or evacuation time (Mitchell et al. 2022, abstract).
- **Dire evacuations.** There was no formal way to define or quantify them before Kalogeropoulos et al. 2024 (abstract).
- **Probabilistic triggers.** Triggers depend on fire behaviour, human response and evacuation dynamics together (Kalogeropoulos and Rein 2026, abstract).
- **Coarse mobility data.** The 8-hour bins limit departure-time precision (Jiang et al. 2026, p.33).
- **Lahaina traffic model** (Lu et al. 2026, Sec.6): next steps are several competing bottlenecks and real-time assimilation of phone or vehicle data.
- **Digital twins.** FIRETWIN states that it still needs operational implementation studies (Raha et al. 2025, conclusion).

## 5. Where my system stands

Paths are taken from RUN/work/A0/SYSTEM_INVENTORY.md and were checked tonight where marked.

- **Has.**
  - Exact leave-by times and every safe departure time interval per village, with certificates: `RUN/wildfireguardian/product/wfg-roadlayer/` and `research/kcf-theorem/`.
  - Staging at fixed 5 h and 8 h thresholds, and care facilities listed as origins (roadlayer README, per A0).
  - Leave-by against observed fire arrival on Camp, Creek, Palisades and Eaton: `/Users/jp/Desktop/wfg-road-lost-first/`. The pooled share of communities whose last road is blocked at least 5 min before fire arrival is 23% to 55%, depending on the timing bound (A0 section 4).
  - A comparison of official Korean order times with the model's last road cut, order minus median road-cut time for 13 orders: `research/kcf-validate/RESULTS.md` row 2c (read tonight). Example values there: EV7 −203 min, EV10 +10 min.
  - CTM traffic, fleet MILP for vans and abort-safe routing: `/Users/jp/Desktop/wfg-exp-coupled-defense/src/`.
  - Time-dependent travel on the Lahaina network of Lu et al.: `/Users/jp/Desktop/wildfireguardian-lahaina/`.
- **Lacks.**
  - No departure-delay term anywhere. An order-by time would be the leave-by time minus a stated delay percentile; the system does not compute one.
  - Demand is assumed, not from census (Experiment IV audit, A0 section 3.3).
  - The LAH report says leave-by times move by up to 100 min with the traffic model's demand settings (A0 section 2.4). So departure timing is a known major input that the system does not estimate.
  - Shelter in place or refuge is not modelled.
  - People without cars appear only through the van MILP in simulated worlds.
- **Related preprint.** "A Backward Search for All Feasible Departure Times in Wildfire Evacuation Routing" (Preprints.org 202612.0606, author Park, Dec 2026) showed up in Crossref. It reads like this project's own method. I did not resolve it beyond Crossref metadata, so it is not cited as evidence.

---

## Across layers

**Uncertainty carried from detection to orders.**
- **Cova et al. 2016** frame warnings as who, what and when, set off by a preset environmental condition (abstract). It is conceptual, with no test on fires.
- **Kalogeropoulos and Rein 2026** build probabilistic triggers from an ensemble of spread models. The ensemble covers the forecast; detection delay is not mentioned in the abstract.
- **Hurricanes.** Regnier 2008 ties evacuation decision lead time to track forecast uncertainty. Davidson et al. 2018 use scenario ensembles for evacuation decision support. Both are hurricane work, so they are context only.
- I found no wildfire work tonight that carries detection timing uncertainty, then forecast uncertainty, then road-blocking uncertainty into an order time for real communities. This is "to my knowledge", and the kill search must test it.

**Value of information.**
- **López et al. 2018** use a valuation approach to pick forecast thresholds for early action (abstract). It is humanitarian work, not wildfire.
- **Jewson et al. 2020** extend the cost-loss model to "decide now or wait for the next forecast" (abstract). The setting is idealised.
- **Shahparvari 2026** (SSRN preprint) ranks bushfire sensing channels by the decision regret each removes per unit cost. A signal counts only if it lands before the transport plan is due (abstract). This is the closest VOI work to this project. It concerns pickup and shelter assignment, not fire arrival or leave-by times.
- **Lazo et al. 2010** give a framework for the value of better hurricane forecasts to household evacuation (title and metadata).

**Observing system simulation experiments (OSSE).**
- An OpenAlex keyword search for OSSE plus wildfire detection returned 0 records (SEARCH_LOG.csv). The Crossref OSSE hits were weather and air quality OSSEs.
- Nearest works: Coppo 2015 simulates fire detection by geostationary infrared imagers; LeVine et al. 2022 describe a testbed for observing strategies with a FireSat+ example (title and metadata).
- Neither, from what I read, scores detection by an evacuation outcome. This supports checking D-a and F1, not assuming them.

**Decision-based verification.**
- The decision side comes from humanitarian and meteorology work (López et al. 2018; Jewson et al. 2020).
- In wildfire evacuation, the nearest are trigger evaluations on past fires: Larsen et al. 2010 on Cedar, and Kalogeropoulos et al. 2024 on Mati. Their scores (numbers not read) are about one fire each.
- Inside this project, kcf-validate row 2c already scores order times against model road cuts.

**Digital twins.**
- **Zhong et al. 2023:** a reduced-order twin with data assimilation for global fire prediction. No evacuation output.
- **Li et al. 2024:** a review of twins for wildland fire management.
- **FIRETWIN (Raha et al. 2025):** an Unreal Engine twin driven by CAWFE output for the 2014 King Fire. Its check is a match of the reconstruction to historical perimeters, as the authors describe it. It produces no evacuation timing and carries no uncertainty (read in full).
- Twin work I reached is about visualising and predicting the fire, not about leave-by or order times.

**What the across-layer gap looks like.** One chain, scored by one decision number: the order-by time per community. Each layer's uncertainty gets a stated share of that number's error, checked on real fires. Pieces exist separately: VOI for transport (Shahparvari), probabilistic triggers (Kalogeropoulos and Rein), and passive departure data (Jiang; Zhao). I did not find them joined.

---

## Candidate gaps

Each gap has a decision it changes and a test that could fail. Replays describe model output against documented times. They say nothing about what any official should have done.

**G-E1 (checks E-a). Order-by time from a published delay distribution, compared with documented order times.**
- *Gap.* For each community, order-by = leave-by (from observed fire timing) minus the p50 and p90 of published wildfire departure delay after an order. Report how often the documented order time falls after it, on Camp, Palisades, Eaton, Lahaina and Uiseong-Andong.
- *Closest work.*
  - PERIL and k-PERIL (Mitchell 2022; Kalogeropoulos 2023): triggers include evacuation time. In the abstracts I saw no observed delay distribution and no scoring against documented order times; the cases are rural communities.
  - Kalogeropoulos et al. 2024: one fire (Mati).
  - Liu et al. 2026: simulated notification timing; a comparison with documented orders was not seen in the abstract.
  - kcf-validate row 2c: order versus road cut, with no delay term.
- *Evidence that the input is missing.* No source read tonight gives individual delay percentiles in minutes. The nearest is a spread of block-group medians (Kincade: mean 2.684 h, max 17.047 h). Grajdura and Niemeier name order timing versus preparation time as future work.
- *Decision changed.* The order-by time per zone. It moves earlier by the chosen delay percentile.
- *Test.* Pass mark fixed before results. Sensitivity over the delay percentile, since published percentiles may stay missing. Must report when the answer flips.
- *Risk.* The p50 and p90 may not exist in the literature. Then the result is a curve over assumed delays, labelled as assumed.

**G-E2 (checks E-b). Zone order schedules that trade unnecessary orders against missed orders, scored on past fires.**
- *Closest work.*
  - Li 2015: household staging.
  - Gamage 2025: staged model.
  - Xie 2024 WUI-PEM: phased zones.
  - Liu 2026: three-level notifications.
  - Mejrissi 2026: "order now or wait" against fixed triggers in Attica. Only the data record was found; its method and results are unknown. The kill search must open the article.
  - Jewson 2020: idealised decide-now-or-wait.
- *What they lack, from what I read.* A test on several real fires with documented order times and observed fire timing.
- *Decision changed.* Which zones get an order at each issue time.
- *Status.* Likely crowded. PARTLY CLOSED is possible.

**G-E3 (checks E-c). Assisted evacuation timing and vehicle count for care facilities and carless households, Korea 2025.**
- *Closest work.* Wong 2020 (carless evacuation rated lowest; no model), the supported-evacuation preprint (not resolved), and the van MILP in CD (simulated worlds).
- *Gap.* Vehicles needed so every care facility's last pickup is before its leave-by time, on real Korean roads and documented order times.
- *Evidence tonight is thin.* The Korean facility list and guideline were not reached. Rank it low until those are found.

**G-C1 (checks C-a). Error budget in minutes of order-by time, by layer, on real fires.**
- *Gap.* Vary each layer's uncertainty in turn: detection delay, fire arrival bounds, road blocking rule and departure delay. Measure how far the order-by time moves.
- *Closest work.*
  - Shahparvari 2026: decision regret per sensing channel, but transport plans in synthetic bushfire settings.
  - Kalogeropoulos and Rein 2026: forecast ensemble only.
  - kcf-validate twin: perfect detections changed 12 misses to 11, my own simulator only.
  - RLF: observation width moves the pooled share from 23% to 55%.
- *Decision changed.* Which layer to improve first.
- *Evidence.* In this project, observation width already dominates (RLF). Departure delay is a separate input of 0 to 90+ min that no layer carries today. Its size is not known from published percentiles.

**G-C2 (checks C-b). One decision score per fire.**
- *Score.* The share of communities whose computed leave-by time, minus the delay term, still held under the observed fire.
- *Closest work.* Larsen 2010 and Kalogeropoulos 2024 (single fires); López 2018 (not wildfire); RLF (has the leave-by half, not the delay half).
- *Status.* PARTLY CLOSED inside my own system. RLF already gives the leave-by half; what is new is adding departure delay and order times. Probably best merged with G-E1.

---

## Limits of this map

- **Paywalls.** Most trigger and traffic papers are at abstract level, because publisher sites refused downloads from this network.
- **Missing delay sources.** Forrister 2023 and Borody and Wong 2025 are the two most likely sources of delay distributions, and both are unread.
- **Orders not found.** Creek 2020: no order time found. Eaton east-side times come from an arXiv paper citing CAL FIRE, not from an agency page. The LA County after-action PDFs did not download.
- **Korean order times** come from a user-supplied export whose portal is not stated, as recorded in the clone.
- **Screening** used keyword rules written before screening, applied to titles and abstracts (SCREENING.csv, `rule` column). Included records were then checked by eye only in the list printed in my log, not one by one.
