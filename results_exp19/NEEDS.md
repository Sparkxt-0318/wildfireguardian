# Experiment 19 — Missing / Gated Real Datasets (`NEEDS.md`, Fail-Closed Log)

Generated: `2026-12-25T11:18:09Z`  
Policy: **HARD REAL-DATA-ONLY / FAIL-CLOSED.** No login walls were bypassed and zero synthetic traffic speeds, loop counts, or placeholder JSONs were generated. Only verified public observational tracks were executed; the gated tracks below remain cleanly skipped until the real archive files are downloaded via authenticated portals and placed at the target paths below.

---

## 1. Caltrans PeMS District 7 Historical 5-Minute Station Files — BLOCKING `palisades_2025_pems_d7` & `sandy_2026` PeMS Sub-Tracks

- **Probed public endpoints (verified 2026-12-25T11:18:09Z):**
  - `https://pems.dot.ca.gov/feeds/clhouse/d07/` -> HTTP `200`, exposes ONLY rolling recent months `2026/11/` and `2026/12/` (`2025/` -> HTTP `404`; `2026/05/` -> HTTP `404`).
  - `https://pems.dot.ca.gov/feeds/D7/Data/5min/` -> HTTP `200`, exposes ONLY current-day rolling files (`5minagg_20261224*.txt`).
  - Checked Zenodo (`zenodo.org/api/records`), local `/Users/jp/Downloads`, and all existing repo `data_exp*` caches: zero historical Jan 2025 or May 2026 District 7 5-minute station files exist locally or on unauthenticated public mirrors.
- **Status:** `BLOCKED_REQUIRES_PEMS_PORTAL_LOGIN` (fail-closed; `fig4_palisades_pems_d7_validation` omitted until real D7 files are supplied; zero synthetic traffic generated).
- **Exact missing files & date ranges:**
  1. **`palisades_2025_pems_d7` (`SR-1` PCH, `I-10`, `I-405`; Jan 7-8, 2025 + routine baseline Tuesdays/Wednesdays Dec 2024):**
     - `d07_text_station_5min_2025_01_07.txt.gz`
     - `d07_text_station_5min_2025_01_08.txt.gz`
     - `d07_text_meta_2025_01_07.txt`
     - Optional routine baseline (prior 4 Tue/Wed): `d07_text_station_5min_2024_12_{10,11,17,18}.txt.gz`
     - Verified District 7 stations in `data_exp14/raw/pems_meta/ca_meta.csv` within Palisades corridor (`n = 85` on `I-10` / `I-405`; note `SR-1` PCH coastal detectors require the Jan 2025 `d07_text_meta_2025_01_07.txt` export): `759257 (I10-E, 3ln), 737229 (I10-E, 3ln), 737237 (I10-E, 3ln), 737246 (I10-E, 3ln), 737257 (I10-E, 4ln), 776518 (I10-E, 4ln), 765506 (I10-E, 4ln), 737278 (I10-E, 4ln), 764054 (I10-E, 4ln), 718410 (I10-E, 3ln), 764130 (I10-E, 3ln), 718412 (I10-E, 5ln)` ...
  2. **`sandy_2026` PeMS D7 (`SR-118` Simi Valley; May 18-20, 2026 + routine Mondays):**
     - `d07_text_station_5min_2026_05_18.txt.gz`
     - `d07_text_station_5min_2026_05_19.txt.gz`
     - `d07_text_station_5min_2026_05_20.txt.gz`
     - `d07_text_meta_2026_05_18.txt`
     - Verified `SR-118` District 7 stations in `ca_meta.csv` (`n = 65`): `760693 (SR118-E, 2ln), 772132 (SR118-E, 2ln), 772125 (SR118-E, 2ln), 772118 (SR118-E, 2ln), 760812 (SR118-E, 2ln), 760814 (SR118-E, 2ln), 764081 (SR118-E, 3ln), 760801 (SR118-E, 3ln), 760794 (SR118-E, 3ln), 764072 (SR118-E, 3ln), 760782 (SR118-E, 3ln), 760774 (SR118-E, 3ln)` ...
- **Exact Retrieval & Drop-In Instructions:**
  1. Log into the official Caltrans PeMS Data Clearinghouse: `https://pems.dot.ca.gov/?dnode=Clearinghouse`
  2. Select **Type:** `Station 5-Minute` and `Station Metadata`, **District:** `District 7`, **Year/Month:** `2025 / Jan` and `2026 / May`.
  3. Save the raw `.txt.gz` and metadata files under `results_exp19/pems_d7/raw/`.
  4. Run `python3 scripts/run_exp19_pems_d7.py` to parse into `results_exp19/pems_d7/palisades_2025/pems_parsed.json` (matching the exact `data_exp14/*/pems_parsed.json` schema), run zero-shot LOFO `cap_scale = 0.76` validation (`C4_AMR_Graph` vs `Arm_B`), and generate `fig4_palisades_pems_d7_validation.(png|pdf)`.

---

## 2. Korea Expressway Corporation (KEC) Historical VDS Loop Data (`sancheong_2025`)

- **Probed endpoint:** `https://data.ex.co.kr/openapi/trafficapi/trafficAll?key=test&type=json&sumDate=20250321&tmType=1` (as documented in repo `NEEDS.md` Section 6, `key=test` ignores historical `sumDate` and serves live-day records only; `/Users/jp/wildfireguardian-keys/keys.env` is 0 bytes / empty).
- **Status:** `BLOCKED_REQUIRES_EX_API_KEY` (fail-closed; skipped cleanly without synthesizing traffic speeds).
- **What is needed:** Registered `EX_API_KEY` and batch CSV export from `data.ex.co.kr` (Dataset 148 15-min VDS) for Tongyeong-Daejeon Expressway (`통영대전고속도로`, Danseong IC / Sancheong IC) covering `2025-03-21` through `2025-03-30`.

---

## 3. Fine-Grained Korean Sub-Municipal Ri-Level Demographics (`KOSIS_API_KEY`) & Official KFS Vector Perimeter (`sancheong_2025`)

- **Current real-data handling:** `sancheong_2025` uses real ESA Sentinel-2 L2A 20 m pre/post `dNBR` burned-area polygons (`2025-03-14/17` vs `2025-04-11`, cloud `< 2%`, cross-validated against real NASA FIRMS VIIRS 375 m detections and KFS official `3,397 ha` burned area) and published official pre-fire Sancheong-gun / Hadong-gun myeon totals (`Sicheon-myeon`, `Okjong-myeon`, `Danseong-myeon`, `Samjang-myeon`).
- **Optional upgrade:** Add `KOSIS_API_KEY` to `/Users/jp/wildfireguardian-keys/keys.env` and supply an official Korea Forest Service GIS shapefile (`산불피해구역 경계`) for Sancheong-Hadong March 2025 if ri-level precision is later desired.
