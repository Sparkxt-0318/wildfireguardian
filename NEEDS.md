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

## 4. Experiment 9 — Gated, Key-Required, or Real-Time-Only External Endpoints (Probed 2026-12-17 UTC / 2026-12-18 KST)

All HTTP probes used strict timeouts `<= 30 s`. No login wall, CAPTCHA, or credential check was bypassed.

1. **US Census Bureau JSON API (`CENSUS_API_KEY`):**
   - **Endpoint probed:** `https://api.census.gov/data/2018/acs/acs5?get=NAME,B01003_001E&for=county:007&in=state:06`
   - **Observed result:** HTTP `302` redirect to `https://api.census.gov/data/missing_key.html` (header `x-datawebapi-keyerror: 1`). `/Users/jp/wildfireguardian-keys/keys.env` exists (0 bytes, no keys configured).
   - **Workaround used (official public keyless sources):** ACS 5-year 2014–2018 official bulk Summary Files from `https://www2.census.gov/programs-surveys/acs/summary_file/2018/data/5_year_seq_by_state/California/Tracts_Block_Groups_Only/`, Cartographic Boundary tract shapefiles (`cb_2018_06_tract_500k.zip`, `cb_2020_06_tract_500k.zip`), TIGERweb Decennial `POP100`/`HU100` (`returnGeometry=false`), and Census Reporter (`https://api.censusreporter.org/1.0/data/show/latest`, ACS 5-year 2020–2024). Add `CENSUS_API_KEY` to `keys.env` if direct `api.census.gov` JSON queries are later preferred.
2. **Caltrans PeMS Historical 5-Minute Traffic Archives (District 3 & District 7):**
   - **Endpoints probed:** `https://pems.dot.ca.gov/feeds/D3/Data/5min/` (Butte County, SR-99/SR-70) and `https://pems.dot.ca.gov/feeds/D7/Data/5min/` (Los Angeles County, PCH/I-10/I-210).
   - **Observed result:** HTTP `200`, transitional upgrade page states *"It does not replace the full PeMS interactive application or its historical reporting tools."* Both directory listings serve only rolling current-day files (e.g., `5minagg_20261217080000.txt`); historical `2018-11-08` (Camp Fire) and `2025-01-07..08` (Palisades & Eaton Fires) 5-min CSVs are not exposed without the full PeMS portal.
   - **What is needed:** Raw 5-min station aggregate files + station metadata (`d03_text_station_5min_2018_11_08.txt.gz`, `d07_text_station_5min_2025_01_07.txt.gz`, `d07_text_station_5min_2025_01_08.txt.gz`) once the upgraded PeMS historical reporting portal is accessible. For Camp Fire, NIST TN 2252 Supplement Appendix G (pp. 163–166) summarizes the four CA-99 PeMS VDS stations near Skyway.
3. **Korea Expressway Corporation Open API (`EX_API_KEY`) & Raw Historical VDS/Speed Files:**
   - **Endpoints probed:** `https://data.ex.co.kr/openapi/trafficapi/trafficAll?key=test&type=json&sumDate=20250325&tmType=1` and `https://data.ex.co.kr/openapi/odtraffic/trafficAmountByRealtime?key=test&type=json`
   - **Observed result:** Returns HTTP `400 Bad Request` (`Request Blocked`) without a standard User-Agent header; with a User-Agent header returns HTTP `200`, but ignores `sumDate=20250325` and returns only current-day (`sumDate=20261218`) national aggregate / real-time VDS sample records.
   - **What is needed:** Registered `EX_API_KEY` (and batch download from `data.ex.co.kr` for Dataset 148 15-min VDS & section speed CSVs) covering `2025-03-25..26` (Seosan–Yeongdeok & Jungang Expressways) and `2022-03-04..06` (Donghae Expressway). For March 2025, derived verified tables from Dataset 148 (4,658,008 rows) already cached in read-only `wildfireguardian-forecast/research/kcf-validate/out/vds/` were used.
4. **Korea ITS National Traffic Information Open API (`ITS_API_KEY`):**
   - **Endpoint probed:** `https://openapi.its.go.kr:9443/trafficInfo?apiKey=test&type=all&getType=json`
   - **Observed result:** HTTP `200` (20-item live sample for `apiKey=test`). Real-time link traffic feed only; does not expose historical `2025-03-25..26`, `2022-03-04..05`, or `2023-04-11` archives.
   - **What is needed:** Historical National Route 7 / Route 36 / Gyeongpo link speed archive from MOCT/ITS historical portal (`its.go.kr`, requires account request).
5. **Korea Meteorological Administration (KMA) API Hub (`KMA_APIHUB_AUTH_KEY`):**
   - **Endpoint probed:** `https://apihub.kma.go.kr/api/typ01/url/kma_sfctm2.php?tm=202203041200&stn=130&help=0`
   - **Observed result:** HTTP `401 Unauthorized` (`"유효한 인증키가 아닙니다."`).
   - **What is needed:** `KMA_APIHUB_AUTH_KEY` to fetch ASOS hourly/minute station observations for Uljin (`130`, March 2022), Donghae (`106`, March 2022), and Gangneung (`105`, April 2023). For Stage 3a (March 2025), real KMA ASOS stations (`136, 276, 277, 278`) are already cached locally in `kma_asos_hourly.json`. For Stages 3b and 3c, keyless Open-Meteo ERA5 hourly reanalysis (`wind_speed_10m`, `wind_direction_10m`, `wind_gusts_10m`) is used and clearly labeled as reanalysis rather than ASOS gauge observations.
6. **KOSIS / MOIS Open API Key (`KOSIS_API_KEY` / `DATA_GO_KR_KEY`) for 2022 Uljin–Samcheok & 2023 Gangneung Sub-Municipal Demographics:**
   - **Endpoints:** `https://kosis.kr/openapi/Param/statisticsParameterData.do` and `https://apis.data.go.kr/1741000/admmPpltnHhStus` (eup/myeon/dong registered population, 65+ elderly, households).
   - **What is needed:** Machine-readable CSV/API exports of 2022-02 (pre-fire) Uljin/Samcheok/Donghae and 2023-03 (pre-fire) Gangneung eup/myeon/dong population + 65+ elderly + zero-vehicle/disability counts to replace the coarse eup/myeon/dong published-summary / proxy counts in Stages 3b and 3c (Stage 3a already uses real HRSL + MOIS 65+ from `wildfireguardian-forecast`).
