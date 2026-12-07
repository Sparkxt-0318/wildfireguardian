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
