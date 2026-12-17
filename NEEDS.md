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
