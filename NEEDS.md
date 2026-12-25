# NEEDS.md — Missing Inputs, Samples, Keys, and Unopened Primary Literature

This file tracks external resources that could not be accessed or verified during the current run so future runs or human collaborators can supply them without inventing formats, credentials, or unverified constants.

---

## 1. Operational NIFoS (`산불확산예측시스템`) Sample Output — BLOCKING `src/nifos_adapter.py`

- **Status:** Stopped before building `src/nifos_adapter.py` (per Siyeong's 2026-12-07 Correction Note Part 4: *"For `src/nifos_adapter.py`: do not invent the format of NIFoS output. If no real sample file exists, stop and write that in `NEEDS.md`."*).
- **What was searched:** Scanned `/Users/jp/Desktop/wfg-exp-coupled-defense` and read-only `/Users/jp/Desktop/wildfireguardian-forecast` and `/Users/jp/Desktop/wildfireguardian-lahaina`; no real NIFoS (`국립산림과학원 산불확산예측시스템`) export file (shapefile, GeoJSON, GeoTIFF, ASCII grid, or official format specification) exists on disk.
- **What is needed:** At least one genuine exported NIFoS spread-prediction file (e.g., GeoJSON/Shapefile isochrone polygons or arrival-time GeoTIFF/ASC raster) together with its CRS, attribute names, time units, and timestamp convention.

## 2. Missing Local Data & Credential Paths

- **`/Users/jp/Desktop/wildfire`:** Directory does not exist on this host (not mounted / unavailable in this environment). Existing cached road graphs and snapshots in `data_cache/` and read-only `/Users/jp/Desktop/wildfireguardian-forecast/` remain intact and untouched.
- **`/Users/jp/wildfireguardian-keys/keys.env`:** File exists on this host but is **0 bytes (empty)** (verified 2026-12-17). No external API keys or login tokens are configured. Missing credential names required for gated satellite archives are listed in Section 4 below.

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

## 4. Missing Satellite API Keys & Unreachable Historical Archives (Satellite-Layer Ablation, 2026-12-17)

Checked `/Users/jp/wildfireguardian-keys/keys.env` (exists, `0` bytes — empty) and probed official archives without bypassing authentication. The following key names and historical archive gaps prevented downloading certain native target products; no downloads were fabricated.

1. **`NASA_EARTHDATA_TOKEN` (or `NASA_EARTHDATA_USERNAME` + `NASA_EARTHDATA_PASSWORD`) — BLOCKING native NASA SMAP (`L2`) and NASA ECOSTRESS (`L4` thermal):**
   - **Verified granules & auth response (2026-12-17 via NASA CMR):**
     - `SPL3SMP_E` (SMAP Enhanced L3 9 km, v006): `8` granules for Camp Fire (`SMAP_L3_SM_P_E_20181108_R19240_001.h5`), `9` for Lahaina (`SMAP_L3_SM_P_E_20230809_R19240_001.h5`), `10` for Uiseong (`SMAP_L3_SM_P_E_20250325_R19240_002.h5`). Direct GET returned **`HTTP 302 -> https://urs.earthdata.nasa.gov/oauth/authorize`**.
     - `ECO_L2T_LSTE` / `ECO_L4T_ESI` (ECOSTRESS 70 m LST & Evaporative Stress Index): `20` granules for Camp Fire (latest v003 pre-fire), `20` `LSTE` / `12` `ESI` for Lahaina (`ECOv002_L4T_ESI_28631_003_04QGJ_20230725T004507_0712_02`), `20` `LSTE` / `18` `ESI` for Uiseong (`ECOv002_L4T_ESI_38033_005_52SDF_20250322T064323_0713_01`). Direct GET returned **`HTTP 302 -> https://urs.earthdata.nasa.gov/oauth/authorize`**.
   - **Ablation handling:** Replaced with real, strictly causal, unauthenticated open-access substitutes (`L2*`: MODIS `MOD09A1` 500 m NDII + ERA5-Land 9 km hourly soil moisture & T/RH; `L4*` thermal: Landsat C2 L2 `lwir11` LST + 30 m NDVI -> TVDI), labeled explicitly with `*`. Re-run with `NASA_EARTHDATA_TOKEN` to test native SMAP `SPL3SMP_E`/`SPL4SMGP` and ECOSTRESS `ECO_L2T_LSTE`/`ECO_L4T_ESI`.
2. **`NOAA_NGFS_ARCHIVE_URL` (no public historical AWS S3 bucket found) — BLOCKING native NOAA NGFS L2 (`L1`):**
   - **Verified probes (2026-12-17):** `noaa-nesdis-ngfs-pds` and `noaa-ngfs-pds` returned `HTTP 404 (NoSuchBucket)`; `noaa-goes16` and `noaa-goes18` contain `ABI-L1b-Rad*` and `ABI-L2-FDC*` but no `NGFS` prefix. Additionally, NGFS was not operational during Camp Fire (Nov 2018).
   - **Ablation handling:** Downloaded real `GOES-16 ABI-L1b-RadC` (2018) and `GOES-18 ABI-L1b-RadC` (2023) 5-min C07/C14 radiances and ran a frozen causal contextual+temporal MIR–TIR anomaly detector (`L1*`), plus real cached native 1-min `GOES-18 ABI-L2-FDCM2` on Eaton 2025.
3. **`KMA_NMSC_API_KEY` (KMA API Hub / NMSC `apihub.kma.go.kr`) — BLOCKING native GK-2A AMI L2 `FF` fire product (`L1` Korea):**
   - **Verified probe (2026-12-17):** `s3://noaa-gk2a-pds/AMI/L2/` is empty; `s3://noaa-gk2a-pds/AMI/L1B/LA/` **is** publicly accessible at 2-minute cadence (`500 × 500`, 2 km).
   - **Ablation handling:** Downloaded real 2-minute `GK-2A AMI L1B LA` `sw038` and `ir105` NetCDFs from `noaa-gk2a-pds` and ran the same frozen causal MIR–TIR anomaly detector (`L1*`).
4. **`USDA_CROPCASMA_LOGIN` / `NOAA_SMOPS_ARCHIVE` (secondary SMAP-blended soil moisture mirrors):**
   - `cloud.csiss.gmu.edu/Crop-CASMA/` redirected to `cat.csiss.gmu.edu/CropSmart/signin`; `cpc.ncep.noaa.gov/.../SMOPS/DATA/` and `ncei.noaa.gov/data/blended-global-surface-soil-moisture/` returned `HTTP 404`.
5. **Physical Sensor-Date Gaps (Not Missing Keys — Cannot Be Filled Retroactively):**
   - **GOES-18** launched March 2022 (did not exist for Camp Fire Nov 2018; used GOES-16).
   - **GOES-16 Mesoscale M1/M2** did not cover Camp Fire during `14:00–18:00 UTC` (morning run); M1 moved to California by `19:00 UTC`.
   - **GOES-18 Mesoscale M1/M2** did not cover Maui during Lahaina `2023-08-09 01:00–05:00 UTC`.
   - **NASA GEDI** launched Dec 2018 (post-dates Camp Fire Nov 2018; excluded from Camp Fire to prevent post-fire leakage; used `LF2016`).
   - **ESA Sentinel-1** had **0 mid-fire passes** covering West Maui during Lahaina (`2023-08-09 asc 22` swath missed West Maui; `contains=False`) and **0 mid-fire passes** covering Uiseong-Andong during `2025-03-22..03-28` (post-S1B 12-day gap `2025-03-21 -> 2025-04-02`).

---

## 5. Experiment 8 (Spotting Kernel) — Missing Historical Road-Blockage Logs, Weather, Forecasts & Paywalled PDFs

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

---

## 6. Experiment 9 — Gated, Key-Required, or Real-Time-Only External Endpoints (Probed 2026-12-17 UTC / 2026-12-18 KST)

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


---

## 7. Experiment 10 (Decoupled Dispersed Router — Phase 1 & Phase 2, 2026-12-18)

Logged without modifying Sections 1–6 above; all Exp 10 Phase 2 runs reused strictly frozen `src/hazard_interface.py` and `src/dynamic_router.py` with zero fabricated data.

1. **Authorized SJSU WIRC `WRF-SFIRE` NetCDF Outputs & Per-Cell Timing-Error Bounds — BLOCKING Live `WRFSFIREAdapter` Execution:**
   - **What exists:** `WRFSFIREAdapter` in `src/hazard_interface.py` defines and unit-tests the full NetCDF schema contract (`TIGN_G`, `U10`, `V10`, `FGRNHFX`, plus optional `FXLONG`, `FXLAT`, `XLONG`, `XLAT`, `Times`) without modifying Layer 3 router code.
   - **What is needed:** Authorized publishable `WRF-SFIRE` NetCDF runs (`wrfout_*` / arrival + wind + heat-flux grids) and per-cell arrival-time uncertainty bounds from Prof. Adam Kochanski / Angel Farguell Caus (SJSU WIRC) so `WRFSFIREAdapter.evaluate_tick` can be bound directly to physical coupled atmosphere-fire outputs and paired with an upstream arrival-time safety buffer.
2. **Pre-Cached GOES-18 `ABI-L2-CMI` / `FDCM2` + `L2*` Moisture Archive for Palisades 2025:**
   - **Observed gap in Exp 10 Phase 2:** `results_sat_ablation/sat_cache/` contains cached `M03 [L1*+L2*]` `.npz` bundles for `camp_2018`, `eaton_2025`, `uiseong_2025`, and `lahaina_2023`, but not `palisades_2025`. Consequently, `PASS4G4SpottingAdapter` on Palisades 2025 ran on VIIRS `detections.csv` + `cell_bounds.csv` `U_s` + ERA5 gusts + Copernicus DEM, encountering `11` full-unobserved early/gap ticks (`0` false lockouts via Last-Exit Protection, escalated to `human review`).
   - **What is needed:** Causal 1-min GOES-18 `ABI-L2-FDCM2` / 5-min `ABI-L2-CMI` + pre-fire MODIS `MOD09A1` NDII + ERA5-Land moisture `.npz` bundle for `2025-01-07..08` Pacific Palisades.
3. **Copernicus DEM GLO-30 Tiles for Uljin-Samcheok 2022 & Gangneung 2023:**
   - **Observed gap:** Local DEM tiles exist for Camp Fire, Palisades, Eaton, Lahaina, and Uiseong-Andong (`KoreaTerrainDEM`), but not for the Gangwon/north-Gyeongbuk coastal footprints of Uljin-Samcheok 2022 and Gangneung 2023 (evaluated with flat-terrain slope `0%` fallback in `PASS4G4SpottingAdapter`).
   - **What is needed:** Local Copernicus DEM GLO-30 `.npz` or GeoTIFF tiles covering `(36.93..37.85°N, 128.80..129.46°E)`.
4. **Machine-Readable Sub-Municipal Demographics (`KOSIS_API_KEY`) & ASOS Station Wind (`KMA_APIHUB_AUTH_KEY`) for Uljin 2022 & Gangneung 2023 (Re-Confirmed Blocking `is_real_data = true`):**
   - Both fires remain explicitly flagged `is_real_data = false` (`published_summary_pending_kosis_csv`, assumed `25%` age-65+ share) and rely on ERA5 hourly reanalysis gusts until `KOSIS_API_KEY` / `DATA_GO_KR_KEY` and `KMA_APIHUB_AUTH_KEY` (stations `130`, `106`, `105`) are populated in `/Users/jp/wildfireguardian-keys/keys.env`.
5. **Multi-Wave Evacuation Order Timestamps & Empirical GPS/CCTV Evacuation Travel-Time Distributions:**
   - Needed to replace single-wave logistic departure mobilization (`t_mob`) with zone-specific WEA/order release schedules and validate simulated civilian mean/p95 evacuation travel times against observed multi-fire vehicle trajectories (especially Palisades 2025, Eaton 2025, Uiseong 2025, Uljin 2022, and Gangneung 2023).

---

## 8. Experiment 14 (Multi-Fire Empirical Evacuation Validation Beyond Camp Fire, 2026-12-19)

Logged strictly without bypassing access controls or fabricating coordinates, timestamps, or sensor records.

1. **NASA FIRMS Annual Country CSV & NOAA JPSS S3 Historical VIIRS (2019-2020):**
   - **Observed behavior:** Keyless single-stream download of the 36 MB annual US country CSV from `firms.modaps.eosdis.nasa.gov` timed out (`curl rc=28`) under local per-stream throttling (~12 KB/s), and `noaa-jpss` S3 prefix `SNPP/VIIRS/VIIRS_I_Band_Active_Fires_EDR/2019/10/27/` returned 0 objects.
   - **Verified keyless data used:** Real causal 5-minute West-Coast **GOES-17 `ABI-L2-FDCC`** active-fire pixels directly from AWS S3 `noaa-goes17` (`1,961` pixels on Kincade 2019, `3,534` on Glass 2020, `1,157` on Silverado 2020), paired with 5-minute **GOES-16 `ABI-L2-CMI`** (`C07`/`C14`) patches from Microsoft Planetary Computer (`mpc:goes-cmi`), **CAL FIRE FRAP** official historic perimeters, **ERA5-Land** hourly `3x3` moisture/wind grids, pre-fire **MODIS `MOD09A1`** NDII, and **Copernicus DEM GLO-30** (`30 m`).
2. **GOES-17 `goes-cmi` Availability on Microsoft Planetary Computer (`mpc:goes-cmi`):**
   - **Observed behavior:** MPC STAC `goes-cmi` returned `0` `G17` CONUS/PACUS items for the 2019-2020 fire intervals, while `G16` CONUS returned `31-33` 5-minute `C07`/`C14` scans per fire (`max_Tmir = 310.97 K` Kincade, `356.70 K` Glass, `379.37 K` Silverado). Both GOES-17 native `ABI-L2-FDCC` and GOES-16 `ABI-L2-CMI` are strictly causal and archived with SHA-256 hashes in `data_exp14/exp14_data_manifest.json`.
3. **Unlocated Caltrans PeMS VDS Stations (`424573`, `424611`):**
   - **Observed behavior:** Public Caltrans clearinghouse `pems.dot.ca.gov/feeds/clhouse/d04/` exposes `station_5min/` and `station_raw/` without a `meta/` directory. Official station coordinates and lane counts were sourced from LargeST NeurIPS 2023 (`ca_meta.csv`, 8,600 CA PeMS stations). Stations `N1-424573` and `S1-424611` (Glass 2020) and `L1S / 424611` (Kincade 2019) are absent from `ca_meta.csv` and are transparently rejected from point-to-edge snapping (`23/25` Glass, `23/24` Kincade, `18/18` Silverado matched at `<= 32.18 m`) rather than estimating coordinates.
4. **Kincade 2019 Anonymized Station Labels (`L1N..L12N`, `L1S..L12S` in Zenodo `7410114`):**
   - **Observed gap:** Unlike Glass (`N2-415667`..`S12-410545`) and Silverado (explicit VDS table in NFPA FPRF `RFWUI-NITY3report.pdf` Table 13), Zenodo `7410114` omits numeric VDS IDs. Kincade station locations are anchored via verified South-to-North Sonoma US-101 dual-loop ordering with 100% active-lane (`23/23`) and routine-flow correspondence, explicitly tagged `corridor_ordered_sonoma_us101_dual_loop` (never conflated with `exact_pems_vds_id_ca_meta`). If the authors publish an explicit Kincade VDS ID lookup table, replace the `KINCADE_2019_CORRIDOR_ANCHORS` table directly.
5. **Unmodeled Non-Evacuee Through-Traffic, Ramp Metering, Police Contraflow, and Mid-Evacuation Collisions:**
   - Open PeMS 5-minute detectors on US-101 and I-5 capture combined evacuation traffic plus background commuter/intercity flow, Caltrans ramp metering, and unmodeled roadway collisions (e.g., the 131-minute `00:41 PDT` collision near `N13-409668` River Rd documented in `RFWUI-NITY3report.pdf` Appendix 1 during Glass Fire). Explicit timestamped zone-by-zone evacuation order release logs (per census tract / police zone) and background O-D matrices are needed to separate background commuter flow from evacuee demand cleanly.
6. **Raw Korean KEC Dataset 148 15-Minute CSV (`EX_API_KEY`):**
   - Continues from Section 6. Experiment 14 uses the verified read-only derived KEC Dataset 148 tables (`vds2_summary.json`, `vds2_closure_runs.csv`, `vds2_vs_official_events.csv`, `vds2_vs_model_RD.csv`, `kec_daily_sections.csv`) in `/Users/jp/wildfireguardian-forecast/research/kcf-validate/out/`.

---

## 9. Experiment 15 Missing Fine-Grained Evacuation Zone Polygon Feeds (2026-12-20)

Experiment 15 (`exp15-wildfire-fd-and-staged-hindcast`) encodes staggered historical evacuation order waves (`data_exp15/<fire_id>/zone_mobilization.json`) strictly from documented public reports (NFPA FPRF `RFWUI-NITY2.pdf` Table 3 / Sonoma Operational Area 2020 After Action Report, `RFWUI-NITY3report.pdf` Tables 8 and 9, and `socoemergency.org` / Napa County public logs) without inventing timestamps or fitting to PeMS sensor peaks. The following fine-grained public agency GIS datasets remain absent from open Zenodo archives and are approximated via documented city/sector latitude-longitude bands:

1. **Sonoma County & Napa County Sub-Zone GIS Shapefiles (`kincade_2019` Zones 1-10; `glass_2020` Zones 2Q1, 3G1, 3G2, Oakmont, Calistoga):**
   - **What is needed:** Official archived ESRI/GeoJSON polygon boundaries paired with exact Nixle/SoCoAlert timestamp logs for each Sonoma (`1A..10`) and Napa evacuation sub-zone during October 26-27, 2019 and September 27-28, 2020.
   - **Current handling:** Mapped transparently to documented coarse city/sector latitude-longitude bands in `data_exp15/{kincade_2019,glass_2020}/zone_mobilization.json` using exact published order times (`10:00 PDT` and `18:30 PDT` for Kincade; `00:00 PDT`, `04:34 PDT`, and `09:30 PDT` for Glass).
2. **City of Irvine & City of Lake Forest Sub-Zone GIS Polygons (`silverado_2020` Tables 8 & 9):**
   - **What is needed:** Official archived GIS polygon boundaries for Irvine zones (`1A-1D`, `4A-4B`, `5C-5D`, `6A-6I`, `8C-8F`, `9A-9D`, `40A-40C`, `51A-51J`) and Lake Forest zones (`1-9`) from October 26, 2020.
   - **Current handling:** Mapped transparently to documented city/sector latitude-longitude bands in `data_exp15/silverado_2020/zone_mobilization.json` using exact published order times (`09:00 PDT`, `14:00 PDT`, `15:15 PDT`, and `16:30 PDT` from `RFWUI-NITY3report.pdf` Tables 8 and 9).
3. **Regional Background O-D On-Ramp / Off-Ramp Matrices (US-101 & I-5):**
   - **What is needed:** Caltrans District 4 / District 12 regional O-D ramp-to-ramp flow tables to model mid-corridor routine non-evacuee on-ramp entries and off-ramp exits beyond upstream boundary freeway injection.
   - **Current handling:** Experiment 15 injects pre-fire day-of-week-matched routine through-traffic strictly at the upstream N/S freeway entry boundary stations (`L1N`/`L12S`, `N2-415667`/`S12-410545`, `L1N`/`L9S`) scaled per lane to CTM's modeled lanes (`3.0`), keeping zero evaluation-day leakage.

---

## 10. Sub-Swarm 2 Gated Real Traffic Loop Feeds for 2025 US & Non-US Biomes (2026-12-25)

Sub-Swarm 2 (`campaign27/sw2-traffic-biome-registry`) grounded all empirical traffic realism calibration and out-of-sample evaluation strictly on the 64 open Caltrans PeMS 5-minute stations (`data_exp14/{kincade_2019,glass_2020,silverado_2020}` + `ca_meta.csv` official lane metadata) and verified read-only KEC Dataset 148 expressway VDS tables for Uiseong-Andong 2025. To expand direct detector-level loop validation beyond those 4 fires without synthetic proxies, the following gated feeds remain needed:

1. **Caltrans PeMS District 7 5-Minute VDS Station Data for `palisades_2025` & `eaton_2025` (January 7-10, 2025 + Pre-Fire Tuesdays):**
   - **What is needed:** Authenticated Caltrans PeMS D7 `d07_text_station_5min_2025_01_*.txt.gz` and `d07_text_meta_2025_01_*.txt` covering I-10, SR-1 (Pacific Coast Hwy), I-210, and SR-134 (requires PeMS user login).
   - **Impact:** Enables direct 5-minute loop-detector speed/flow hindcasts on Palisades 2025 and Eaton 2025 matching the 64-station Kincade/Glass/Silverado protocol.
2. **Raw Korean KEC Dataset 148 15-Minute VDS CSVs (`EX_API_KEY`):**
   - **What is needed:** `EX_API_KEY` authenticated pull of 15-minute `conzone` VDS speed/volume series for `uiseong_yeongdeok_2025`, `uljin_samcheok_2022`, and `gangneung_2023` (expanding beyond the verified derived tables in `/Users/jp/wildfireguardian-forecast/research/kcf-validate/out/`).
   - **Impact:** Enables 15-minute station-level speed RMSE and pre-fire day-of-week mid-corridor ramp extraction on Korean mountain expressways (`KR_MOUNTAIN_PINE`).
3. **Canadian Provincial & Australian State Highway ATR Loop Archives (`CA_BOREAL_HIGHWAY`, `AU_EUCALYPTUS_BLACKOUT`):**
   - **What is needed:** Alberta Transportation Hwy 63 (`fort_mcmurray_2016`) / Hwy 16 (`jasper_2024`) hourly/15-min ATR counts and Victoria VicRoads / NSW TfNSW highway loop archives (`black_saturday_2009`, `black_summer_2019`).
   - **Current handling:** `CA_BOREAL_HIGHWAY` and `AU_EUCALYPTUS_BLACKOUT` profiles in `src/biome_registry.py` are compiled with strict country isolation, conservative leave-by safety margins, and unit-verified zero-contamination invariants; direct detector-level speed RMSE is explicitly deferred until ATR loop archives are provisioned.

---

## 11. Sub-Swarm 1 Optional Gated Sub-Daily Satellite Swath and Fuel-Moisture Feeds (2026-12-26)

Sub-Swarm 1 (`campaign27/sw1-env-svm-spotting`) built all 10 US NIROPS fires, Creek WRF-SFIRE, NIFC 2018 crew spots, and Korea 2025 cross-biome inputs strictly from keyless public archives (`data_sw1_env_svm/data_manifest.json`). The following authenticated NASA feeds are optional upgrades for tighter sub-daily clear-ground masks and live operational ingestion:

1. **NASA Earthdata LAADS `VNP14IMG` / `MOD14` L2 375 m Swath Granules (`NASA_EARTHDATA_TOKEN`):**
   - **What is needed:** Authenticated Earthdata bearer token to pull native 375 m overpass-level active-fire and clear-ground/cloud masks across 2020-2024 fires.
   - **Current handling:** Uses keyless daily 1 km MODIS `MOD14A1`/`MYD14A1` clear-ground and water masks (`FireMask == 5` / `3`) via Microsoft Planetary Computer TiTiler.
2. **NASA FIRMS Live NRT API (`FIRMS_MAP_KEY`) and SMAP L4 / ECOSTRESS L2 Fuel Moisture (`NASA_EARTHDATA_TOKEN`):**
   - **What is needed:** Authenticated `FIRMS_MAP_KEY` for live near-real-time VIIRS streaming and `NASA_EARTHDATA_TOKEN` for direct satellite soil/canopy moisture.
   - **Current handling:** Uses historical NOAA HMS / NASA FIRMS archives plus hourly Open-Meteo ERA5 2 m RH/T VPD proxies.


