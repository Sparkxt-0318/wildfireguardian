# NEEDS.md — Missing Inputs, Samples, Keys, and Unopened Primary Literature

This file tracks external resources that could not be accessed or verified during the current run so future runs or human collaborators can supply them without inventing formats, credentials, or unverified constants.

---

## 1. Operational NIFoS (`산불확산예측시스템`) Sample Output — BLOCKING `src/nifos_adapter.py`

- **Status:** Stopped before building `src/nifos_adapter.py` (per Siyeong's 2026-12-07 Correction Note Part 4: *"For `src/nifos_adapter.py`: do not invent the format of NIFoS output. If no real sample file exists, stop and write that in `NEEDS.md`."*).
- **What was searched:** Scanned `/Users/jp/Desktop/wfg-exp-coupled-defense` and read-only `/Users/jp/Desktop/wildfireguardian-forecast` and `/Users/jp/Desktop/wildfireguardian-lahaina`; no real NIFoS (`국립산림과학원 산불확산예측시스템`) export file (shapefile, GeoJSON, GeoTIFF, ASCII grid, or official format specification) exists on disk.
- **What is needed:** At least one genuine exported NIFoS spread-prediction file (e.g., GeoJSON/Shapefile isochrone polygons or arrival-time GeoTIFF/ASC raster) together with its CRS, attribute names, time units, and timestamp convention.

## 2. Missing Local Data & Credential Paths

- **`/Users/jp/Desktop/wildfire`:** Directory does not exist on this host (not mounted / unavailable in this environment). Existing cached road graphs and snapshots in `data_cache/` and read-only `/Users/jp/Desktop/wildfireguardian-forecast/` remain intact and untouched.
- **`/Users/jp/wildfireguardian-keys/keys.env`:** File/directory does not exist on this host. No external API keys were required for the narrowed Experiment V physics and literature audit (`4a–4d`); if future runs require external APIs (e.g., Korea Forest Service / NIFoS Open API, KMA weather API, or paid literature APIs), provide their key names in `keys.env`.

## 3. Unopened Primary Literature (Needed to Replace Remaining `UNSOURCED` or Non-Korean Proxy Constants)

No paywalls, HTTP 403 blocks, or anti-bot HTML checks were bypassed. The following primary sources are needed to replace remaining `UNSOURCED` or North American proxy parameters in `src/korean_fuel_physics.py`:

1. **Korean species-specific heat of combustion / calorific value & moisture of extinction (`Pinus densiflora`, `Quercus variabilis`, `Quercus mongolica`, `Quercus serrata`):**
   - Primary bomb-calorimetry / cone-calorimetry PDFs (e.g., `oak.go.kr` `article_seq=10622` and MDPI *Forests* `15/7/1189` timed out during download; KoreaScience PDF links returned HTML wrappers). Needed to verify whether Korean *P. densiflora* resinous needles vs. *Quercus* litter justify species-specific `H` (`kJ/kg`) and `M_x` instead of the opened USDA FS `18,000–19,500 kJ/kg` and `0.25–0.35` bounds.
2. **Korean pre-season forest thinning (`산불예방숲가꾸기`) before/after surface & canopy fuel measurements:**
   - Primary Korean thinning studies (e.g., MDPI *Forests* `13/9/1372` and `16/9/1449` returned HTML pages; Goseong thinning study on `earticle.net` is paywalled; Agee & Skinner 2005 is paywalled). Needed to replace all `UNSOURCED` fuel-reduction parameters in `THINNED_CORRIDOR` and `ROADSIDE_THINNING_BUFFER_M = 30.0 m`.
3. **Korean mixed-stand (`침활혼효림`) & broadleaf (`참나무류`) canopy fuel and foliar-moisture measurements:**
   - `Kim et al. (2013)` (`koreascience.kr/article/JAKO201319069190085`), `Kim et al. (2020)` (*J. Environ. Sci. Manag.* 23(1):19–28, `ukdr.uplb.edu.ph/journal-articles/5545`), `Jang et al. (2011)` (*J. Korean For. Soc.* 100:402–407), and Korean broadleaf/mixed fuel studies. Needed to replace the `UNSOURCED` 50% conifer scaling in `MIXED_STAND` and non-Korean `85–120%` foliar moisture bounds.
4. **Published vehicle-cab brief-transit thermal radiation threshold (`Q_VAN_CRIT_KW_M2 = 12.0`):**
   - Currently `UNSOURCED`. Needs an opened peer-reviewed vehicle-burnover / glazing-failure / cabin-heat-flux study (e.g., CSIRO / Bushfire CRC vehicle survival testing) before any `q_van` threshold is used operationally.
5. **Original primary PDFs currently verified via secondary USDA FS / IJWF manuals (optional direct check):**
   - `Byram (1959)` book chapter; `Van Wagner (1977, 1993)` (*CJFR*); `Butler & Cohen (1998a, 1998b, 2000)`; `Stocks et al. (2004)` (*CJFR* 34:1548–1560, individual ICFME plot table); `Butler et al. (2004)` (*CJFR* 34:1577–1587); `Hirsch & Martell (1996)` (*IJWF* 6:199–220); `Morandini et al. (2006)` (*Fire Safety Journal* 41:229–235).
6. **Parcel-level Korean Forest Type Map (`임상도` 1:5,000, Korea Forest Service):**
   - Needed whenever spatial stand mapping moves beyond the public Copernicus LC100 375 m proxy.

---

## 4. Experiment 8 (Spotting Kernel) — Missing Historical Road-Blockage Logs, Weather, Forecasts & Paywalled PDFs

Logged during the 2026-12-18 Experiment 8 audit (`exp8-spotting-kernel`); no timestamps, weather values, or paywalled literature coefficients were fabricated.

1. **Uljin-Samcheok 2022 Timestamped Road-Blockage Log (Route 7 & Donghae Expressway) — BLOCKING Uljin Road-Level Scoring:**
   - **What exists on disk:** Road graph (`/Users/jp/wildfireguardian-forecast/data/routing/graphs/uljin_2022/graph.json`), VIIRS 2022 detections (`kcf-spot/DATA/firms/viirs-{snpp,jpss1}_2022_Republic_of_Korea.csv`, `2,221` rows), hourly wind (`kcf-spot/WORK/wind/KFS_02.json`), and Choi 375 m reconstructed TOA raster (`KFS_02_pswt_ok_toa.tif`, used for spatial FSS only).
   - **What is needed:** Verified CSV/JSON of official timestamped road-blockage (and reopening/passable) events for National Route 7 (`국도 7호선`) and Donghae Expressway (`동해고속도로`) during 4–13 March 2022, with coordinates/IC bounds, timestamps (KST/UTC), and source citations.
2. **Explicit Passable-Road Eyewitness Reports for Hold-Out Fires (Lahaina 2023, Yeongdeok 2025, Palisades 2025):**
   - Only Camp Fire 2018 contains an explicit paired `ROAD_PASSABLE` table (`n = 23`, `kcf-camp/out/test1_road_state.csv`). On Yeongdeok 2025, Lahaina 2023, and Palisades 2025, negative controls in Exp 8 are deduplicated pre-blocking open-road checkpoints (strictly preceding the earliest reported blockage by `30–60 min`). Explicit timestamped responder/civilian passable-road observations are needed for true negative-class verification.
3. **High-Resolution Local Station RH, Temperature, Live Fuel Moisture (LFM), and Gust Records:**
   - **Camp Fire 2018:** `rlf_camp_2018.json` provides hourly 10-m Open-Meteo/ERA5 wind only (`<= 9.3 m/s`, no gusts, no RH/temperature). Missing: Jarbo Gap RAWS / Paradise station 10-min/hourly wind gusts, 2-m temperature, RH, and 1-h dead / live FMC (Exp 8 uses assumed regime `FMC = 5%`, `T = 18 °C` with `{3, 5, 8}%` sensitivity).
   - **Lahaina 2023:** `rlf_lahaina_2023.json` provides hourly 10-m wind (`~8.4–9.4 m/s`, strongly underestimating Hurricane Dora downslope gusts ~`25 m/s`), with no RH/temperature/LFM. Missing: West Maui / Lahaina RAWS or Kahului/Kapalua ASOS observations (Exp 8 uses assumed `FMC = 5%`, `T = 30 °C` and reports a `2.5×` gust-sensitivity check).
   - **Palisades 2025:** `rlf_palisades_2025.json` provides hourly 10-m wind only (`<= 10.25 m/s`, no Santa Ana gusts or RH/temp/LFM). Missing: Topanga/Temescal/Will Rogers RAWS hourly/10-min records.
   - **Uljin-Samcheok 2022:** `KFS_02.json` provides hourly wind/gusts only, no RH/temperature/LFM. Missing: KMA ASOS Uljin (`130`) / Donghae (`106`) hourly `ta`, `hm`, `ws`, `gst_ws`.
   - **Live Fuel Moisture (LFM) grids/measurements** for all evaluated fires (Exp 8 uses `permanentwater_cover_percent_375m.tif` on Korea for non-receptive masking and verifies the strict binary LFM gate via unit tests).
4. **Continuous Hourly Agency / ML Spread-Forecast Archives for Tier 2 Evaluation:**
   - On-disk `c651` `HAZARD.json` packets (`latest_inputs_try02/packets/`) cover only 1-h intervals at `2025-03-23 01Z`, `2025-03-24 09Z`, `2025-03-25 17Z` (Uiseong) and `2025-03-25 19Z/23Z`, `2025-03-26 08Z` (Yeongdeok), which do not overlap the `RD1–RD12` blockage timestamps (`2025-03-25 06:30–13:00Z`). No operational NIFoS, WRF-SFIRE, ELMFIRE, or FARSITE forecast archive is present on disk for Camp, Uiseong, Yeongdeok, Lahaina, or Palisades blockage timestamps. Exp 8 therefore evaluates Tier 2 using the repository's causal kinematic wind-ellipse propagator (`src/pass4_v3.propagate_fire_front_upstream`, 60-min lead).
5. **Unopened / Paywalled Primary Literature for Spotting Constants (Tagged `UNSOURCED` in `src/spotting_kernel.py`):**
   - `Sardoy et al. (2008)` (*Combust. Flame* 154:478–488, doi:10.1016/j.combustflame.2008.05.006) — exact flaming-on-landing fraction $f_{\text{state}}$ and verified $\mu$ units (resolving Perryman 2013 / Pagnini & Mentrelli 2014 unit discrepancy).
   - `Ellis (2015)` (*Int. J. Wildland Fire* 24(2):225–235, doi:10.1071/WF14048) — verbatim logistic regression coefficients for flaming vs. glowing dry-eucalypt litter ignition.
   - `Speer, Quaife & Sun (2026)` (*Models of Wildland Fire and Ember Spread*, arXiv) — full-text verification of Fokker-Planck burnout/diffusivity constants.
   - `Tian et al. (2025)` (*Int. J. Wildland Fire* 34(6), doi:10.1071/WF24133) — tandem-firebrand ignition enhancement factor (beyond Poisson independence).
   - **Korean *Pinus densiflora* firebrand ignition-probability dataset/curve:** No validated ignition curve exists in open literature; required to narrow the `[0.45, 1.60]` multiplier uncertainty band in `FUEL_CLASSES["korean_pinus_densiflora"]`.
