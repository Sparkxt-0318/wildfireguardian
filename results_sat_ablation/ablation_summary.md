# Full $2^4 = 16$ Satellite-Layer Ablation Study — Results & Decision Report

**Generated (UTC):** 2026-12-17T17:56:01Z  
**Branch:** `research/sat-ablation-2026-12-18` (branched off `0aecd34`; `e2fcc20`, `main`, `src/`, `data_cache/`, `results/`, and `results_exp6/` untouched)  
**Protocol:** [`PROTOCOL_SAT_ABLATION.md`](PROTOCOL_SAT_ABLATION.md)  
**Framing Notice:** Every metric below is strictly **model output in retrospective replay or simulated scenarios** on public or read-only reconstructed inputs. No claim of real-world operational outcomes, agency approval, or what would have happened to real residents (101 people died in the real 2023 Lahaina fire) is made.

---

## 1. Executive Decision Summary

- **Baseline `[]` (3-fire primary pooled, `n = 229` blocked, `n = 329` passable):** Micro FNR = **`0.1135`** (`26/229` missed, 95% Wilson CI `[0.0787, 0.1612]`), Recall = `0.8865`, Macro FNR = `0.0713`, Micro FPR = `0.4742`, F1 = `0.6905`, mean p95 update latency = `274.84 ms`, max peak RSS = `532.3 MB` (max traced heap = `2.5 MB`, empty-process RSS = `102.27 MB`).
- **(a) Overall safest configuration (lowest pooled micro FNR):** **`M03_0011 [L1+L2]`** — Micro FNR = **`0.0175`** (`4/229` missed, 95% Wilson CI `[0.0068, 0.044]`, `ΔFN = -22` vs Baseline, `-84.6%` fewer misses), Macro FNR = `0.0337`, Micro FPR = `0.5228` (`Δ = +0.0486`), F1 = `0.7188`, mean p95 = `1090.81 ms`, max RSS = `532.5 MB`, max traced heap = `9.2 MB`, Δdisk = `+1.51 MB`. *(Four configs tie at `FN = 4/229`: `M03 [L1+L2]`, `M07 [L1+L2+L3]`, `M11 [L1+L2+L4]`, and `M15 [L1+L2+L3+L4]`; `M03` wins on lowest p95 latency, smallest heap, and smallest disk footprint. Lowest macro-averaged FNR is the same four-way tie at `0.0337`.)*
- **(b) Best cost-effective configuration:**
  - Normalized 3-objective Pareto knee (FNR, p95 latency, traced heap): **`M03_0011 [L1+L2]`** (FNR `0.0175`, p95 `1090.81 ms`, traced heap `9.2 MB`). *(Eliminates all 22 recoverable misses without paying `L3`/`L4*`'s `+24.9 MB` heap or `+19.7 MB` disk.)*
  - Best FN reduction per added ms: **`M02_0010 [L2]`** reduces `2` FN at **near-zero/noise-level latency overhead** (`Δp95 = -2.19 ms`, within single-run jitter; do not divide by a `<= 0` denominator). Among strictly positive-overhead (`Δp95 > 0`) configs: **`M10_1010 [L2+L4]`** (`4` FN / `+1.26 ms` = `3.18` FN/ms), while **`M03_0011 [L1+L2]`** yields `22` FN / `+815.98 ms` = `0.027` FN/ms overall (driven solely by un-thinned Uiseong 2-min GK-2A accumulation; on Camp-only, `22` FN / `+28.71 ms` = **`0.766` FN/ms**).
  - Best FN reduction per added MB: **`M02_0010 [L2]`** reduces `2` FN at **`+0.00 MB` traced heap** and `+0.20 MB` disk (`10.2` FN/MB disk). Among configs with strictly positive traced-heap delta (`> 0 MB`): **`M03_0011 [L1+L2]`** yields `22` FN / `+6.72 MB` = **`3.27` FN/MB heap** (`22` FN / `+1.51 MB` = **`14.6` FN/MB disk**; `22` FN / `+0.27 MB` pooled max RSS, noting pooled RSS is dominated by Uiseong's `~532 ± 7 MB` baseline process footprint).
- **Over-blocking / false last-exit lockout check:** Cutting `FN` `26 -> 4` under `M03 [L1+L2]` raises pooled micro FPR from `0.4742` (`156/329`) to `0.5228` (`172/329`, `+16` FP). On **Camp Fire**, `FP/23` rises from `20` to `23` (specificity `0.1304 -> 0.0000`, `FB hrs/943`: `515 -> 566`; `ENG`/`VAN` also `20 -> 23`) because strictly satellite-only `2 km` GOES discs + `wind_ellipse` advection (no NIST `FIRE_ARRIVAL` leakage) span Paradise's compact road grid (contrast Exp 6's `0.783` specificity using exact NIST arrival); Brier still drops `-40.9%` (`0.1947 -> 0.1150`) and burnover detection jumps `16/23 -> 23/23` (`12/23 -> 21/23` at `t-30`). On **Uiseong**, `FP/164` rises `64 -> 71` (`Exp FB all8`: `69.2 -> 71.2 h`) while local-4 (`RD9–RD12`) median lead time rises `51.0 -> 106.0 min` (`p05` `46.7 -> 91.0 min`). On **Lahaina**, all `+6` added FPs (`72 -> 78`) occur on the 39 outside-perimeter control checks (`10 -> 16`). On **Eaton**, `FP/268` rises `194 -> 215` while median lead time grows `+113.5 min` (`547.5 -> 661.0 min`). Thus `L1*` improves recall substantially without inflating false alarms far from the fire (`0/32,469` detections `> 10 km`), yet requires sub-kilometer perimeter confirmation or human review before locking out a final exit on coarse `2 km` satellite footprints alone.
- **(c) Layer-by-layer drop/keep recommendation (exact Shapley over all 16 configs, 3-fire pooled):**
  - **`L1*`:** Shapley Δ micro FNR = `-0.0844`, Δ macro FNR = `-0.0331`, Δ FPR = `+0.0395`, Δ p95 = `+838.59 ms`, Δ heap = `+2.65 MB`, Δ disk = `+1.31 MB` -> **KEEP (primary safety driver: -20 FN standalone; requires temporal pixel-dedup to eliminate Uiseong p95 spike)**.
  - **`L2*`:** Shapley Δ micro FNR = `-0.0080`, Δ macro FNR = `-0.0031`, Δ FPR = `+0.0076`, Δ p95 = `+31.29 ms`, Δ heap = `+0.03 MB`, Δ disk = `+0.20 MB` -> **KEEP (cheap, additive safety gain: -2 FN standalone and -2 FN on top of L1*, near-zero latency/RAM/disk)**.
  - **`L3`:** Shapley Δ micro FNR = `+0.0000`, Δ macro FNR = `+0.0000`, Δ FPR = `+0.0000`, Δ p95 = `-39.61 ms`, Δ heap = `+22.76 MB`, Δ disk = `+12.26 MB` -> **DROP for normal accuracy / OPTIONAL for outage confirmation only (0 FN change; +22.8 MB heap, +12.3 MB disk; upgrades 17 Camp & 10 Eaton sites during 120-min blackouts when an overpass exists)**.
  - **`L4*`:** Shapley Δ micro FNR = `-0.0036`, Δ macro FNR = `-0.0014`, Δ FPR = `+0.0015`, Δ p95 = `-10.56 ms`, Δ heap = `+6.23 MB`, Δ disk = `+7.44 MB` -> **DROP / DEFER (marginal FNR gain < 0.005: -1 FN standalone, -2 FN with L2*, 0 FN once L1*+L2* active; +6.2 MB heap, +7.4 MB disk; modest -0.7 h Uiseong FB / -1 Eaton FP benefit)**.
- **Verification:** Vehicle-class monotonicity violations (`CIV <= VAN <= ENG`) across all 64 worker runs = **`0`**. Bit-exact 2-run determinism: `camp_2018` = `True` (`969977da84835177`), `uiseong_2025` = `True` (`b2d1e99c8673ba0b`).

---

## 2. Exact Sensor-Date Mapping & Key/Archive Status

- `/Users/jp/Desktop/wildfire` is not present on this host; read-only repo caches and sibling repositories were used without modifying them.
- `/Users/jp/wildfireguardian-keys/keys.env` is **0 bytes (empty)**; missing API keys (`EARTHDATA_TOKEN` / `EARTHDATA_USERNAME`, `NMSC_API_KEY`, `NOAA_NGFS_ARCHIVE`) and verified HTTP 302 redirects to `urs.earthdata.nasa.gov` are logged in [`NEEDS.md`](../NEEDS.md). **Zero satellite downloads were fabricated.**
- Real open-access substitutes are marked with `*` (`L1*`, `L2*`, `L4*`). All Microsoft Planetary Computer (MPC) collections were fetched through MPC's official server-side TiTiler crop endpoint (`/api/data/v1/item/crop`, zero auth required) as exact EPSG:4326-warped grids aligned with each layer's 100–150 m physical aggregation radius: Sentinel-1 RTC (`L3`) at ~30 m (Lahaina/Eaton), ~40 m (Camp Fire, both adjacent same-orbit slices mosaicked to 100% valid coverage), and ~85 m (Uiseong 83×40 km pre-fire mask); MODIS `MOD09A1` (`L2*`) at native 500 m across all 4 fires (strictly `end_datetime < t0_utc`); Landsat C2 L2 (`L4*`, native `lwir11` is 100 m) and HLS `S30` at ~45 m (Lahaina/Eaton), ~60 m (Camp Fire), and ~100 m (Uiseong); ESA WorldCover 2021 at ~45 m (Lahaina) and ~100 m (Uiseong); and Lahaina Copernicus DEM GLO-30 at native ~30 m. LANDFIRE `LF2016`/`LF2024` (`CH/CBH/CBD`) was fetched from USGS LFPS v2 at native ~30 m (used directly for Camp Fire, Lahaina, and Eaton; strictly pre-fire), and Uiseong-Andong canopy height from UMD GLAD `GLCLU2000-2020 v2` (`40N_120E.tif`, Potapov et al. 2022, GEDI-calibrated 30 m, strictly pre-2025, decoded from official `legend.xlsx`: `25–47 -> DN-22 m`, `48 -> 26 m`, `125–148` wetland trees). GOES-16 (Camp Fire, `13:30–20:00Z`, 78 scans) and GOES-18 (Lahaina, `00:00–06:00Z`, 72 scans) 5-min `C07`/`C14` brightness temperatures were fetched from MPC `goes-cmi` (`unscale=true`, Kelvin). For Uiseong-Andong, real **GK-2A AMI L1B `LA`** 2-min `sw038`/`ir105` scans (`2025-03-25 05:00–10:30Z` = `14:00–19:30 KST`, `166/166` paired scans, `max_T38 = 400.06 K`, native 2 km GEOS patch `[31, 58]`, `1.10 MB`) were fetched from public AWS `noaa-gk2a-pds`. For Eaton, cached native 1-min GOES-18 `ABI-L2-FDCM2` (`9,676` hits) was parsed directly. Native 10 m un-averaged Sentinel-1 RTC would be ~9–16× larger on disk/RAM (Camp/Lahaina/Eaton).
- **`L1` / `L1*` spatial false-alarm audit (`0 / 32,469 = 0.00%` outside 10 km of baseline active-fire clusters):** Camp Fire `0/1,463` (max `4.12 km`, dedup `2.58×` off-nadir), Uiseong-Andong `0/20,844` (median `503.5 m`, p95 `1.34 km`, max `6.29 km`, dedup `1.000×` native grid), Lahaina `0/486` (max `2.55 km`, dedup `1.002×`), Eaton `0/9,676` (max `2.27 km`).

| Fire | `L1` / `L1*` Loaded | `L2*` (MODIS NDII / ERA5-Land) | `L3` Sentinel-1 RTC (Pre / Mid-fire) | `L4*` (CH / CBH / CBD / TVDI / HLS / WC) |
|---|---|---|---|---|
| Camp Fire 2018 (CA) | ABI RadC 5-min: 78 scans, 1463 det (+7 low-conf FDCC) | MODIS=True, ERA5=True | loaded=True, mid=2018-11-09T14:15:26.111866Z | CH/CBH/CBD/TVDI/HLS |
| Uiseong-Andong 2025 (KR) | GK-2A LA 2-min: 166 scans, 20844 det | MODIS=True, ERA5=True | loaded=True, mid=NONE (0 passes) | CH/TVDI/HLS/WC |
| Lahaina 2023 (HI) | ABI RadC 5-min: 72 scans, 486 det (+0 low-conf FDCC) | MODIS=True, ERA5=True | loaded=True, mid=NONE (0 passes) | CH/CBH/CBD/TVDI/HLS/WC |
| Eaton 2025 (CA, supp.) | Native GOES-18 FDCM2 1-min: 9676 hits (+15 low-conf FDCC) | MODIS=True, ERA5=True | loaded=True, mid=2025-01-09T01:50:53.692721Z | CH/CBH/CBD/TVDI/HLS |

---

## 3. All 16 Configurations — Primary 3-Fire Pooled Table (Camp + Uiseong + Lahaina)

Sorted by micro FNR (ascending), then macro FNR, then mean p95 latency. `★` denotes 3-objective Pareto Rank 1 (minimize micro FNR, mean p95 latency, max peak RSS). Detection metrics use `confirmed_blocked = blocked AND telemetry_observed` (fail-safe `UNKNOWN_UNOBSERVED` ticks prior to initial satellite detection are logged separately so a blind sensor cannot score 100% recall). *Measurement-noise note:* pooled `max RSS` is dominated by Uiseong's `~532 ± 7 MB` baseline process footprint (vs deterministic traced heap `2.5–34.2 MB` and Camp-only RSS `200.4–244.1 MB`), and Uiseong's single-run `L1*` `p95` has `~±250 ms` OS timing jitter (`2,600–3,342 ms`); consequently `M04 [L3]`, `M05 [L1+L3]`, and `M13 [L1+L3+L4]` enter the raw RSS/p95 Rank-1 set solely from noise, not because `L3` lowers runtime or memory. On Camp-only RSS, `L3` adds `+23.0 MB` (`200.4 -> 223.4 MB`; `+31.0 MB` traced heap).

| Rank | Config | Rem | TP | FN | FP | TN | Micro FNR (95% CI) | Recall | Macro FNR | FPR | Spec | F1 | Brier (obs) | Lead (min) | Ingest (s) | p95 (ms) | RSS (MB) | Heap (MB) | ΔDisk (MB) | Pareto (RSS/TM/Mac) |
|---:|---|---:|---:|---:|---:|---:|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|
| 1 | `M03_0011` [L1+L2] ★ | 2 | 225 | 4 | 172 | 157 | 0.0175 [0.0068, 0.044] | 0.9825 | 0.0337 | 0.5228 | 0.4772 | 0.7188 | 0.3786 | 243.3 | 14.84 | 1090.81 | 532.5 | 9.2 | 1.51 | R1 / R1 / R1 |
| 2 | `M15_1111` [L1+L2+L3+L4] ★ | 0 | 225 | 4 | 172 | 157 | 0.0175 [0.0068, 0.044] | 0.9825 | 0.0337 | 0.5228 | 0.4772 | 0.7188 | 0.3779 | 243.3 | 15.06 | 1094.55 | 530.2 | 34.2 | 21.20 | R1 / R2 / R1 |
| 3 | `M07_0111` [L1+L2+L3] | 1 | 225 | 4 | 172 | 157 | 0.0175 [0.0068, 0.044] | 0.9825 | 0.0337 | 0.5228 | 0.4772 | 0.7188 | 0.3786 | 243.3 | 14.92 | 1143.84 | 533.7 | 34.2 | 13.77 | R2 / R3 / R2 |
| 4 | `M11_1011` [L1+L2+L4] | 1 | 225 | 4 | 172 | 157 | 0.0175 [0.0068, 0.044] | 0.9825 | 0.0337 | 0.5228 | 0.4772 | 0.7188 | 0.3779 | 243.3 | 14.95 | 1225.83 | 531.0 | 17.6 | 8.94 | R2 / R2 / R2 |
| 5 | `M13_1101` [L1+L3+L4] ★ | 1 | 224 | 5 | 172 | 157 | 0.0218 [0.0094, 0.0501] | 0.9782 | 0.0354 | 0.5228 | 0.4772 | 0.7168 | 0.3780 | 236.7 | 15.01 | 979.55 | 531.7 | 34.1 | 21.00 | R1 / R1 / R1 |
| 6 | `M09_1001` [L1+L4] | 2 | 224 | 5 | 172 | 157 | 0.0218 [0.0094, 0.0501] | 0.9782 | 0.0354 | 0.5228 | 0.4772 | 0.7168 | 0.3780 | 236.7 | 14.89 | 1164.18 | 533.9 | 17.6 | 8.75 | R3 / R2 / R3 |
| 7 | `M01_0001` [L1] | 3 | 223 | 6 | 171 | 158 | 0.0262 [0.0121, 0.056] | 0.9738 | 0.0371 | 0.5198 | 0.4802 | 0.7159 | 0.3792 | 243.3 | 14.29 | 1116.45 | 531.9 | 9.2 | 1.31 | R2 / R2 / R2 |
| 8 | `M05_0101` [L1+L3] ★ | 2 | 223 | 6 | 171 | 158 | 0.0262 [0.0121, 0.056] | 0.9738 | 0.0371 | 0.5198 | 0.4802 | 0.7159 | 0.3792 | 243.3 | 14.93 | 1155.54 | 529.7 | 34.1 | 13.57 | R1 / R3 / R1 |
| 9 | `M10_1010` [L2+L4] ★ | 2 | 207 | 22 | 161 | 168 | 0.0961 [0.0643, 0.1412] | 0.9039 | 0.0645 | 0.4894 | 0.5106 | 0.6935 | 0.3761 | 214.0 | 0.59 | 276.09 | 520.8 | 17.0 | 7.63 | R1 / R1 / R1 |
| 10 | `M14_1110` [L2+L3+L4] | 1 | 207 | 22 | 161 | 168 | 0.0961 [0.0643, 0.1412] | 0.9039 | 0.0645 | 0.4894 | 0.5106 | 0.6935 | 0.3761 | 214.0 | 0.68 | 286.42 | 533.1 | 33.5 | 19.89 | R2 / R2 / R2 |
| 11 | `M02_0010` [L2] ★ | 3 | 205 | 24 | 161 | 168 | 0.1048 [0.0714, 0.1512] | 0.8952 | 0.0679 | 0.4894 | 0.5106 | 0.6891 | 0.3779 | 213.3 | 0.52 | 272.64 | 531.5 | 2.5 | 0.20 | R1 / R1 / R1 |
| 12 | `M06_0110` [L2+L3] | 2 | 205 | 24 | 161 | 168 | 0.1048 [0.0714, 0.1512] | 0.8952 | 0.0679 | 0.4894 | 0.5106 | 0.6891 | 0.3779 | 213.3 | 0.61 | 273.66 | 532.0 | 33.5 | 12.46 | R2 / R2 / R2 |
| 13 | `M08_1000` [L4] ★ | 3 | 204 | 25 | 157 | 172 | 0.1092 [0.075, 0.1562] | 0.8908 | 0.0696 | 0.4772 | 0.5228 | 0.6915 | 0.3718 | 208.0 | 0.57 | 272.10 | 535.1 | 17.0 | 7.44 | R1 / R1 / R1 |
| 14 | `M12_1100` [L3+L4] | 2 | 204 | 25 | 157 | 172 | 0.1092 [0.075, 0.1562] | 0.8908 | 0.0696 | 0.4772 | 0.5228 | 0.6915 | 0.3718 | 208.0 | 0.68 | 278.89 | 528.4 | 33.5 | 19.70 | R2 / R2 / R2 |
| 15 | `M04_0100` [L3] ★ | 3 | 203 | 26 | 156 | 173 | 0.1135 [0.0787, 0.1612] | 0.8865 | 0.0713 | 0.4742 | 0.5258 | 0.6905 | 0.3735 | 207.7 | 0.60 | 272.48 | 532.3 | 33.5 | 12.26 | R1 / R2 / R1 |
| 16 | `M00_0000` Baseline [] | 4 | 203 | 26 | 156 | 173 | 0.1135 [0.0787, 0.1612] | 0.8865 | 0.0713 | 0.4742 | 0.5258 | 0.6905 | 0.3735 | 207.7 | 0.51 | 274.84 | 532.3 | 2.5 | 0.00 | R3 / R2 / R3 |

### Supplemental 4-Fire Pooled Check (+ Eaton 2025, `n = 20` timed+placed `cause_fire=yes`)

| Config | TP | FN | Micro FNR | Macro FNR | FPR | F1 | p95 (ms) | RSS (MB) | Pareto (RSS/TM/Mac) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---|
| `M03_0011` [L1+L2] | 245 | 4 | 0.0161 | 0.0253 | 0.6482 | 0.5562 | 826.35 | 532.5 | R1 / R1 / R1 |
| `M15_1111` [L1+L2+L3+L4] | 245 | 4 | 0.0161 | 0.0253 | 0.6466 | 0.5568 | 828.55 | 530.2 | R1 / R2 / R1 |
| `M07_0111` [L1+L2+L3] | 245 | 4 | 0.0161 | 0.0253 | 0.6482 | 0.5562 | 865.57 | 533.7 | R2 / R3 / R2 |
| `M11_1011` [L1+L2+L4] | 245 | 4 | 0.0161 | 0.0253 | 0.6466 | 0.5568 | 927.15 | 531.0 | R2 / R2 / R2 |
| `M13_1101` [L1+L3+L4] | 244 | 5 | 0.0201 | 0.0266 | 0.6415 | 0.5571 | 742.22 | 531.7 | R1 / R1 / R1 |
| `M09_1001` [L1+L4] | 244 | 5 | 0.0201 | 0.0266 | 0.6415 | 0.5571 | 880.84 | 533.9 | R3 / R2 / R3 |
| `M01_0001` [L1] | 243 | 6 | 0.0241 | 0.0278 | 0.6399 | 0.5561 | 845.54 | 531.9 | R2 / R2 / R2 |
| `M05_0101` [L1+L3] | 243 | 6 | 0.0241 | 0.0278 | 0.6399 | 0.5561 | 874.54 | 529.7 | R1 / R3 / R1 |
| `M10_1010` [L2+L4] | 227 | 22 | 0.0884 | 0.0484 | 0.6030 | 0.5431 | 212.03 | 520.8 | R1 / R1 / R1 |
| `M14_1110` [L2+L3+L4] | 227 | 22 | 0.0884 | 0.0484 | 0.6030 | 0.5431 | 219.64 | 533.1 | R2 / R2 / R2 |
| `M02_0010` [L2] | 225 | 24 | 0.0964 | 0.0509 | 0.6047 | 0.5389 | 209.81 | 531.5 | R1 / R1 / R1 |
| `M06_0110` [L2+L3] | 225 | 24 | 0.0964 | 0.0509 | 0.6047 | 0.5389 | 210.22 | 532.0 | R2 / R2 / R2 |
| `M08_1000` [L4] | 224 | 25 | 0.1004 | 0.0522 | 0.5863 | 0.5443 | 209.12 | 535.1 | R1 / R1 / R1 |
| `M12_1100` [L3+L4] | 224 | 25 | 0.1004 | 0.0522 | 0.5863 | 0.5443 | 214.07 | 528.4 | R2 / R2 / R2 |
| `M04_0100` [L3] | 223 | 26 | 0.1044 | 0.0535 | 0.5863 | 0.5426 | 209.39 | 532.3 | R1 / R2 / R1 |
| `M00_0000` Baseline [] | 223 | 26 | 0.1044 | 0.0535 | 0.5863 | 0.5426 | 211.31 | 532.3 | R3 / R2 / R3 |

---

## 4. Per-Fire Results (All 16 Configurations)

### Camp Fire 2018 (CA)

| Config | TP/195 | FN | FP/23 | FNR | FPR | F1 | Brier | Lead med/p95 | Burnover @t/@t-30 | FB hrs /943 | p95 (ms) | RSS (MB) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| `M00_0000` Baseline [] | 171 | 24 | 20 | 0.1231 | 0.8696 | 0.8860 | 0.1947 | 161.0 / 1117.0 | 16 / 12 | 515 | 280.22 | 200.4 |
| `M01_0001` [L1] | 191 | 4 | 22 | 0.0205 | 0.9565 | 0.9363 | 0.1171 | 238.0 / 1213.5 | 23 / 21 | 552 | 307.31 | 201.4 |
| `M02_0010` [L2] | 173 | 22 | 21 | 0.1128 | 0.9130 | 0.8895 | 0.1889 | 163.0 / 1127.5 | 18 / 12 | 530 | 291.12 | 200.6 |
| `M03_0011` [L1+L2] | 193 | 2 | 23 | 0.0103 | 1.0000 | 0.9392 | 0.1150 | 238.0 / 1213.5 | 23 / 21 | 566 | 308.93 | 199.9 |
| `M04_0100` [L3] | 171 | 24 | 20 | 0.1231 | 0.8696 | 0.8860 | 0.1947 | 161.0 / 1117.0 | 16 / 12 | 536 | 291.34 | 223.4 |
| `M05_0101` [L1+L3] | 191 | 4 | 22 | 0.0205 | 0.9565 | 0.9363 | 0.1171 | 238.0 / 1213.5 | 23 / 21 | 573 | 330.13 | 233.2 |
| `M06_0110` [L2+L3] | 173 | 22 | 21 | 0.1128 | 0.9130 | 0.8895 | 0.1889 | 163.0 / 1127.5 | 18 / 12 | 549 | 295.87 | 223.4 |
| `M07_0111` [L1+L2+L3] | 193 | 2 | 23 | 0.0103 | 1.0000 | 0.9392 | 0.1150 | 238.0 / 1213.5 | 23 / 21 | 585 | 323.63 | 230.8 |
| `M08_1000` [L4] | 172 | 23 | 21 | 0.1179 | 0.9130 | 0.8866 | 0.1897 | 162.0 / 1127.5 | 17 / 12 | 522 | 288.23 | 200.4 |
| `M09_1001` [L1+L4] | 192 | 3 | 23 | 0.0154 | 1.0000 | 0.9366 | 0.1152 | 238.0 / 1213.5 | 23 / 21 | 558 | 320.51 | 211.8 |
| `M10_1010` [L2+L4] | 175 | 20 | 21 | 0.1026 | 0.9130 | 0.8951 | 0.1838 | 165.0 / 1131.0 | 18 / 13 | 537 | 300.35 | 206.8 |
| `M11_1011` [L1+L2+L4] | 193 | 2 | 23 | 0.0103 | 1.0000 | 0.9392 | 0.1150 | 238.0 / 1213.5 | 23 / 21 | 572 | 319.04 | 216.6 |
| `M12_1100` [L3+L4] | 172 | 23 | 21 | 0.1179 | 0.9130 | 0.8866 | 0.1897 | 162.0 / 1127.5 | 17 / 12 | 543 | 306.06 | 242.9 |
| `M13_1101` [L1+L3+L4] | 192 | 3 | 23 | 0.0154 | 1.0000 | 0.9366 | 0.1152 | 238.0 / 1213.5 | 23 / 21 | 579 | 321.60 | 238.9 |
| `M14_1110` [L2+L3+L4] | 175 | 20 | 21 | 0.1026 | 0.9130 | 0.8951 | 0.1838 | 165.0 / 1131.0 | 18 / 13 | 556 | 314.88 | 243.3 |
| `M15_1111` [L1+L2+L3+L4] | 193 | 2 | 23 | 0.0103 | 1.0000 | 0.9392 | 0.1150 | 238.0 / 1213.5 | 23 / 21 | 591 | 326.39 | 244.1 |

### Uiseong-Andong 2025 (KR)

| Config | Det/12 | FN | Loc tight/4 | FP/164 | FNR | FPR | F1 | Brier | Exp FB (all8/d3 h) | Lead med (min) | p95 (ms) | RSS (MB) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| `M00_0000` Baseline [] | 12 | 0 | 4 | 64 | 0.0000 | 0.3902 | 0.2727 | 0.2998 | 69.2 / 17.7 | 235.0 | 526.84 | 532.3 |
| `M01_0001` [L1] | 12 | 0 | 4 | 71 | 0.0000 | 0.4329 | 0.2526 | 0.3502 | 71.2 / 18.2 | 265.0 | 3022.13 | 531.9 |
| `M02_0010` [L2] | 12 | 0 | 4 | 68 | 0.0000 | 0.4146 | 0.2609 | 0.3188 | 70.5 / 18.0 | 250.0 | 508.78 | 531.5 |
| `M03_0011` [L1+L2] | 12 | 0 | 4 | 71 | 0.0000 | 0.4329 | 0.2526 | 0.3502 | 71.2 / 18.2 | 265.0 | 2945.40 | 532.5 |
| `M04_0100` [L3] | 12 | 0 | 4 | 64 | 0.0000 | 0.3902 | 0.2727 | 0.2998 | 69.2 / 17.7 | 235.0 | 508.84 | 532.3 |
| `M05_0101` [L1+L3] | 12 | 0 | 4 | 71 | 0.0000 | 0.4329 | 0.2526 | 0.3502 | 71.2 / 18.2 | 265.0 | 3119.30 | 529.7 |
| `M06_0110` [L2+L3] | 12 | 0 | 4 | 68 | 0.0000 | 0.4146 | 0.2609 | 0.3188 | 70.5 / 18.0 | 250.0 | 507.53 | 532.0 |
| `M07_0111` [L1+L2+L3] | 12 | 0 | 4 | 71 | 0.0000 | 0.4329 | 0.2526 | 0.3502 | 71.2 / 18.2 | 265.0 | 3090.42 | 533.7 |
| `M08_1000` [L4] | 12 | 0 | 4 | 64 | 0.0000 | 0.3902 | 0.2727 | 0.2998 | 68.5 / 17.5 | 235.0 | 511.69 | 535.1 |
| `M09_1001` [L1+L4] | 12 | 0 | 4 | 71 | 0.0000 | 0.4329 | 0.2526 | 0.3502 | 70.5 / 18.0 | 245.0 | 3155.02 | 533.9 |
| `M10_1010` [L2+L4] | 12 | 0 | 4 | 68 | 0.0000 | 0.4146 | 0.2609 | 0.3187 | 70.5 / 18.0 | 250.0 | 511.00 | 520.8 |
| `M11_1011` [L1+L2+L4] | 12 | 0 | 4 | 71 | 0.0000 | 0.4329 | 0.2526 | 0.3502 | 71.2 / 18.2 | 265.0 | 3341.66 | 531.0 |
| `M12_1100` [L3+L4] | 12 | 0 | 4 | 64 | 0.0000 | 0.3902 | 0.2727 | 0.2998 | 68.5 / 17.5 | 235.0 | 513.98 | 528.4 |
| `M13_1101` [L1+L3+L4] | 12 | 0 | 4 | 71 | 0.0000 | 0.4329 | 0.2526 | 0.3502 | 70.5 / 18.0 | 245.0 | 2600.30 | 531.7 |
| `M14_1110` [L2+L3+L4] | 12 | 0 | 4 | 68 | 0.0000 | 0.4146 | 0.2609 | 0.3187 | 70.5 / 18.0 | 250.0 | 527.32 | 533.1 |
| `M15_1111` [L1+L2+L3+L4] | 12 | 0 | 4 | 71 | 0.0000 | 0.4329 | 0.2526 | 0.3502 | 71.2 / 18.2 | 265.0 | 2940.17 | 530.2 |

### Lahaina 2023 (HI)

| Config | TP | FN | FP (pre/ctrl) | TN | FNR | FPR | F1 | Brier (obs) | Unobs (pos/neg) | Lead med/p95 | p95 (ms) | RSS (MB) |
|---|---:|---:|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| `M00_0000` Baseline [] | 20 | 2 | 72 (62/10) | 70 | 0.0909 | 0.5070 | 0.3509 | 0.6259 | 2/47 | 227.0 / 438.1 | 17.45 | 107.3 |
| `M01_0001` [L1] | 20 | 2 | 78 (62/16) | 64 | 0.0909 | 0.5493 | 0.3333 | 0.6702 | 2/47 | 227.0 / 447.6 | 19.93 | 112.0 |
| `M02_0010` [L2] | 20 | 2 | 72 (62/10) | 70 | 0.0909 | 0.5070 | 0.3509 | 0.6259 | 2/47 | 227.0 / 438.1 | 18.03 | 106.3 |
| `M03_0011` [L1+L2] | 20 | 2 | 78 (62/16) | 64 | 0.0909 | 0.5493 | 0.3333 | 0.6705 | 2/47 | 227.0 / 447.6 | 18.11 | 109.3 |
| `M04_0100` [L3] | 20 | 2 | 72 (62/10) | 70 | 0.0909 | 0.5070 | 0.3509 | 0.6259 | 2/47 | 227.0 / 438.1 | 17.27 | 118.0 |
| `M05_0101` [L1+L3] | 20 | 2 | 78 (62/16) | 64 | 0.0909 | 0.5493 | 0.3333 | 0.6702 | 2/47 | 227.0 / 447.6 | 17.20 | 124.7 |
| `M06_0110` [L2+L3] | 20 | 2 | 72 (62/10) | 70 | 0.0909 | 0.5070 | 0.3509 | 0.6259 | 2/47 | 227.0 / 438.1 | 17.59 | 123.3 |
| `M07_0111` [L1+L2+L3] | 20 | 2 | 78 (62/16) | 64 | 0.0909 | 0.5493 | 0.3333 | 0.6705 | 2/47 | 227.0 / 447.6 | 17.47 | 121.1 |
| `M08_1000` [L4] | 20 | 2 | 72 (62/10) | 70 | 0.0909 | 0.5070 | 0.3509 | 0.6259 | 2/47 | 227.0 / 433.3 | 16.37 | 117.6 |
| `M09_1001` [L1+L4] | 20 | 2 | 78 (62/16) | 64 | 0.0909 | 0.5493 | 0.3333 | 0.6685 | 2/47 | 227.0 / 447.6 | 17.03 | 118.1 |
| `M10_1010` [L2+L4] | 20 | 2 | 72 (62/10) | 70 | 0.0909 | 0.5070 | 0.3509 | 0.6259 | 2/47 | 227.0 / 433.3 | 16.92 | 116.9 |
| `M11_1011` [L1+L2+L4] | 20 | 2 | 78 (62/16) | 64 | 0.0909 | 0.5493 | 0.3333 | 0.6685 | 2/47 | 227.0 / 447.6 | 16.79 | 118.0 |
| `M12_1100` [L3+L4] | 20 | 2 | 72 (62/10) | 70 | 0.0909 | 0.5070 | 0.3509 | 0.6259 | 2/47 | 227.0 / 433.3 | 16.64 | 125.7 |
| `M13_1101` [L1+L3+L4] | 20 | 2 | 78 (62/16) | 64 | 0.0909 | 0.5493 | 0.3333 | 0.6685 | 2/47 | 227.0 / 447.6 | 16.75 | 132.6 |
| `M14_1110` [L2+L3+L4] | 20 | 2 | 72 (62/10) | 70 | 0.0909 | 0.5070 | 0.3509 | 0.6259 | 2/47 | 227.0 / 433.3 | 17.07 | 127.4 |
| `M15_1111` [L1+L2+L3+L4] | 20 | 2 | 78 (62/16) | 64 | 0.0909 | 0.5493 | 0.3333 | 0.6685 | 2/47 | 227.0 / 447.6 | 17.08 | 130.8 |

*Note (Lahaina):* Both remaining `FN` (`2/22`) occurred prior to the initial GOES-18 `FDCC`/`RadC` detection at `2023-08-09T01:23:55Z` (`15:23:55 HST`) and are counted in `Unobs (pos/neg) = 2/47` (strictly fail-safe `UNKNOWN_UNOBSERVED` until satellite telemetry observes the fire). On the secondary all-`cause_fire=yes` set (`n = 28`: `22` `ROAD_BLOCKED` + `3` entrapment + `2` rescue + `1` burnover), all 16 configs achieved `26/28 (0.9286)`.

### Eaton 2025 (CA, supp.)

| Config | TP | FN | FP (pre/ctrl) | TN | FNR | FPR | F1 | Brier (obs) | Unobs (pos/neg) | Lead med/p95 | p95 (ms) | RSS (MB) |
|---|---:|---:|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| `M00_0000` Baseline [] | 20 | 0 | 194 | 74 | 0.0000 | 0.7239 | 0.1709 | 0.6627 | 0/0 | 547.5 / 1002.3 | 20.73 | 113.7 |
| `M01_0001` [L1] | 20 | 0 | 211 | 57 | 0.0000 | 0.7873 | 0.1594 | 0.7272 | 0/0 | 642.5 / 1003.3 | 32.78 | 138.9 |
| `M02_0010` [L2] | 20 | 0 | 200 | 68 | 0.0000 | 0.7463 | 0.1667 | 0.6883 | 0/0 | 576.0 / 1003.0 | 21.30 | 116.0 |
| `M03_0011` [L1+L2] | 20 | 0 | 215 | 53 | 0.0000 | 0.8022 | 0.1569 | 0.7449 | 0/0 | 661.0 / 1003.5 | 32.98 | 139.2 |
| `M04_0100` [L3] | 20 | 0 | 194 | 74 | 0.0000 | 0.7239 | 0.1709 | 0.6627 | 0/0 | 547.5 / 1002.3 | 20.13 | 141.3 |
| `M05_0101` [L1+L3] | 20 | 0 | 211 | 57 | 0.0000 | 0.7873 | 0.1594 | 0.7272 | 0/0 | 642.5 / 1003.3 | 31.52 | 161.6 |
| `M06_0110` [L2+L3] | 20 | 0 | 200 | 68 | 0.0000 | 0.7463 | 0.1667 | 0.6883 | 0/0 | 576.0 / 1003.0 | 19.88 | 142.5 |
| `M07_0111` [L1+L2+L3] | 20 | 0 | 215 | 53 | 0.0000 | 0.8022 | 0.1569 | 0.7449 | 0/0 | 661.0 / 1003.5 | 30.75 | 161.6 |
| `M08_1000` [L4] | 20 | 0 | 193 | 75 | 0.0000 | 0.7201 | 0.1717 | 0.6599 | 0/0 | 540.0 / 1002.3 | 20.17 | 123.0 |
| `M09_1001` [L1+L4] | 20 | 0 | 211 | 57 | 0.0000 | 0.7873 | 0.1594 | 0.7265 | 0/0 | 637.5 / 1003.3 | 30.80 | 143.1 |
| `M10_1010` [L2+L4] | 20 | 0 | 199 | 69 | 0.0000 | 0.7425 | 0.1674 | 0.6828 | 0/0 | 571.0 / 1002.8 | 19.86 | 120.3 |
| `M11_1011` [L1+L2+L4] | 20 | 0 | 214 | 54 | 0.0000 | 0.7985 | 0.1575 | 0.7402 | 0/0 | 654.0 / 1003.3 | 31.12 | 144.6 |
| `M12_1100` [L3+L4] | 20 | 0 | 193 | 75 | 0.0000 | 0.7201 | 0.1717 | 0.6599 | 0/0 | 540.0 / 1002.3 | 19.60 | 148.3 |
| `M13_1101` [L1+L3+L4] | 20 | 0 | 211 | 57 | 0.0000 | 0.7873 | 0.1594 | 0.7265 | 0/0 | 637.5 / 1003.3 | 30.25 | 164.2 |
| `M14_1110` [L2+L3+L4] | 20 | 0 | 199 | 69 | 0.0000 | 0.7425 | 0.1674 | 0.6828 | 0/0 | 571.0 / 1002.8 | 19.28 | 147.9 |
| `M15_1111` [L1+L2+L3+L4] | 20 | 0 | 214 | 54 | 0.0000 | 0.7985 | 0.1575 | 0.7402 | 0/0 | 654.0 / 1003.3 | 30.57 | 165.9 |

### Strict Korea `AHI + VIIRS` Control (MODIS 1000 m Excluded)

| Config | Det/12 | Loc tight/4 | FP/164 | Exp FB all8 (h) |
|---|---:|---:|---:|---:|
| `M00_0000` Baseline [] | 12 | 4 | 60 | 64.8 |
| `M01_0001` [L1] | 12 | 4 | 69 | 69.5 |
| `M15_1111` [L1+L2+L3+L4] | 12 | 4 | 69 | 69.5 |

---

## 5. Exact Shapley & Paired Factorial Marginal Effects (3-Fire Pooled)

Verified efficiency: $\sum_k \phi_k = v([\text{L1..L4}]) - v([])$ across all 16 subsets. Negative $\Delta$FNR and $\Delta$FPR indicate improvement.

| Layer | Shapley Δ Micro FNR | Mean Marginal Δ Micro FNR | Shapley Δ Macro FNR | Shapley Δ FPR | Shapley Δ F1 | Shapley Δ p95 (ms) | Shapley Δ Ingest (s) | Shapley Δ Heap (MB) | Shapley Δ Disk (MB) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| `L1*` | -0.0844 | -0.0852 | -0.0331 | +0.0395 | +0.0261 | +838.59 | +14.21 | +2.65 | +1.31 |
| `L2*` | -0.0080 | -0.0087 | -0.0031 | +0.0076 | +0.0010 | +31.29 | +0.07 | +0.03 | +0.20 |
| `L3` | +0.0000 | +0.0000 | +0.0000 | +0.0000 | +0.0000 | -39.61 | +0.14 | +22.76 | +12.26 |
| `L4*` | -0.0036 | -0.0043 | -0.0014 | +0.0015 | +0.0012 | -10.56 | +0.14 | +6.23 | +7.44 |

*Latency-attribution note:* `L1*`'s `+838.59 ms` Shapley Δp95 comes almost entirely from Uiseong-Andong (`526.8 -> ~3,022 ms`, `5.7×`, while Uiseong median stays `167.2 vs 171.7 ms`; Camp `p95` is `+27.1 ms`, Lahaina `+2.5 ms`, Eaton `+12.1 ms`). Inside the frozen 4-hour rolling slice (`causal_slice_fast(max_age_s=14400 s)`), peak points rise `38.5×` from `502` (baseline) to `19,306` (`+GK-2A`), yet represent only **`324` unique pixel locations** across `20,844` pixel-scans (`64.3×` temporal redundancy). Retaining only the latest detection per burning grid cell would cap the slice at `<= 826` points while staying identical spatially (and even un-thinned, `3.0 s` is `~40×` faster than the `120 s` GK-2A scan cadence). The small negative Shapley Δp95 values for `L3` (`-39.61 ms`) and `L4*` (`-10.56 ms`) reflect single-run OS timing jitter on that `~3 s` Uiseong tail (e.g., `M13 = 2,600 ms` vs `M11 = 3,342 ms`), not a real speedup.

---

## 6. Optical/IR Outage Resilience Stress Test (`L3` SAR vs `HazardMemoryV2`)

Total silent false-OPEN transitions across all blackout scenarios: **`0`**. Total monotonicity violations: **`0`**.

| Scenario (120-min blackout shown; 30/60 min in JSON) | L3 | CIV Site-Ticks | Silent False-OPEN | `UNKNOWN_UNOBSERVED` | `PERSISTENT_HAZARD` | SAR-Confirmed (`POST_FRONT_DEBRIS`) | Unique SAR Sites |
|---|---|---:|---:|---:|---:|---:|---:|
| camp_2018 M1 120m | L3_OFF | 2892 | 0 | 216 | 2676 | 0 | 0 |
| camp_2018 M1 120m | L3_ON | 2892 | 0 | 216 | 2502 | 174 | 17 |
| camp_2018 M2 120m | L3_OFF | 2892 | 0 | 162 | 2676 | 0 | 0 |
| camp_2018 M2 120m | L3_ON | 2892 | 0 | 162 | 2494 | 167 | 17 |
| eaton_2025 M1 120m | L3_OFF | 240 | 0 | 12 | 228 | 0 | 0 |
| eaton_2025 M1 120m | L3_ON | 240 | 0 | 12 | 155 | 73 | 10 |
| eaton_2025 M2 120m | L3_OFF | 240 | 0 | 0 | 239 | 0 | 0 |
| eaton_2025 M2 120m | L3_ON | 240 | 0 | 0 | 148 | 70 | 10 |
| uiseong_2025 M1 120m | L3_OFF | 4632 | 0 | 1272 | 3360 | 0 | 0 |
| uiseong_2025 M1 120m | L3_ON | 4632 | 0 | 1272 | 3360 | 0 | 0 |
| uiseong_2025 M2 120m | L3_OFF | 4632 | 0 | 927 | 3392 | 0 | 0 |
| uiseong_2025 M2 120m | L3_ON | 4632 | 0 | 927 | 3392 | 0 | 0 |

*Note:* On `eaton_2025 M2 120m L3_ON`, `148 + 70 = 218` of `239` blocked CIV ticks fall in `PERSISTENT_HAZARD` or `POST_FRONT_DEBRIS`; the remaining `21` blocked ticks stayed in a stricter active-hazard blocked status (`p_passable <= 0.15`) on the frozen buffer because `apply_sar_burn_confirmation` never downgrades a lower `p_passable` (`0` silent false-OPEN; `1` of `240` ticks remained `OPEN` as never-blocked).

---

## 7. Simulated End-to-End Closed-Loop Routing (`CausalClosedLoopControllerV2`)

**Simulated closed-loop routing coupled to empirical satellite-layer metrics** (`camp_0830`, `uiseong_1400`, `lahaina_1500`; `n_cal = 20`, `n_oos = 10` per snapshot = 30 simulated OOS worlds/config). Feed parameters `(fire_coverage_frac, fire_delay_s)` equal each configuration's empirical `(recall, median_positive_lag_s)` on that fire; `delta_replan_s = 120 s` when `L1*` 2-min GK-2A is active on Uiseong (else `300 s`). Strictly model output in simulated scenarios.

No-replan `E3` reference (30 worlds): default staging = `29/30` zero-entrapment (`1` entrapments, `56.0` mean residents); green staging = `28/30` (`4` entrapments, `67.0` mean residents).

| Config | Default ZE/30 | Default Entrapments | Default Mean Residents | Green ZE/30 | Green Entrapments | Green Mean Residents |
|---|---:|---:|---:|---:|---:|---:|
| `M00_0000` Baseline [] | 29/30 | 1 | 55.5 | 28/30 | 3 | 66.1 |
| `M01_0001` [L1] | 29/30 | 1 | 55.5 | 28/30 | 3 | 66.1 |
| `M02_0010` [L2] | 29/30 | 1 | 55.5 | 28/30 | 3 | 66.1 |
| `M03_0011` [L1+L2] | 29/30 | 1 | 55.5 | 28/30 | 3 | 66.1 |
| `M04_0100` [L3] | 29/30 | 1 | 55.5 | 28/30 | 3 | 66.1 |
| `M05_0101` [L1+L3] | 29/30 | 1 | 55.5 | 28/30 | 3 | 66.1 |
| `M06_0110` [L2+L3] | 29/30 | 1 | 55.5 | 28/30 | 3 | 66.1 |
| `M07_0111` [L1+L2+L3] | 29/30 | 1 | 55.5 | 28/30 | 3 | 66.1 |
| `M08_1000` [L4] | 29/30 | 1 | 55.5 | 28/30 | 3 | 66.1 |
| `M09_1001` [L1+L4] | 29/30 | 1 | 55.5 | 28/30 | 3 | 66.1 |
| `M10_1010` [L2+L4] | 29/30 | 1 | 55.5 | 28/30 | 3 | 66.1 |
| `M11_1011` [L1+L2+L4] | 29/30 | 1 | 55.5 | 28/30 | 3 | 66.1 |
| `M12_1100` [L3+L4] | 29/30 | 1 | 55.5 | 28/30 | 3 | 66.1 |
| `M13_1101` [L1+L3+L4] | 29/30 | 1 | 55.5 | 28/30 | 3 | 66.1 |
| `M14_1110` [L2+L3+L4] | 29/30 | 1 | 55.5 | 28/30 | 3 | 66.1 |
| `M15_1111` [L1+L2+L3+L4] | 29/30 | 1 | 55.5 | 28/30 | 3 | 66.1 |

*Per-snapshot breakdown (identical across all 16 masks):* `camp_0830` `9/10` default (`1` ent, `58.4` res; no-replan `9/10`, `1` ent, `60.0` res) / `9/10` green (`1` ent, `61.6` res; no-replan `9/10`, `2` ent, `60.8` res — `-1` entrapment from closed-loop replanning); `uiseong_1400` `10/10` default (`28.0` res) / `10/10` green (`25.0` res); `lahaina_1500` `10/10` default (`80.0` res) / `9/10` green (`2` ent, `111.6` res; no-replan `9/10`, `2` ent, `115.2` res). Results are invariant across all 16 configurations because `median_positive_lag_s` is clamped to the `60 s` floor whenever median warning lead time is positive (early, `161–265 min` across all 3 fires) and the `E3` calibrated ensemble already absorbs `recall in [0.8769, 1.0000]`.

---

## 8. Figures & Limitations

- [`figures/fig1_pareto_frontier.png`](figures/fig1_pareto_frontier.png) — 3-objective Pareto frontier (micro FNR vs latency, micro FNR vs traced heap, macro FNR vs latency).
- [`figures/fig2_factorial_heatmap.png`](figures/fig2_factorial_heatmap.png) — 16-configuration × fire FNR & FPR heatmap.
- [`figures/fig3_marginal_shapley_effects.png`](figures/fig3_marginal_shapley_effects.png) — Exact Shapley marginal effects across all 16 subsets.
- [`figures/fig4_leadtime_and_outage.png`](figures/fig4_leadtime_and_outage.png) — Median warning lead time and 120-min optical blackout resilience.

### Honest Limitations & Open Gaps
1. **Audited Camp Fire 55-minute `GOES-16 ABI-L2-FDCC` L2 dropout (`15:17–16:02Z`):** Inspecting all 10 cached NOAA `FDCC` NetCDF files from `15:17:18Z` through `16:02:18Z` (`07:17–08:05 PST`, Nov 8, 2018 — every file present, HTTP 200, ~715–750 KB) shows `fire_px = 0` across the Camp Fire bounding box (Python slice `row=418:434, col=176:194`, 16×18 pixels) between `15:14:55Z` (`3` px) and `16:09:55Z` (`7` px). Across those 10 zero-fire scans (`15:17:18Z–16:02:18Z`; plus the preceding `15:12:18Z` scan in parentheses), NOAA's operational L2 mask rejected pixels as code `123` (`saturated_input_3.9um_pixel`: 30; 31 incl. `15:12Z`), code `170` (`no_background_value_could_be_computed`: 182; 182), code `240` (`cloud_edge_pixel_detected_by_along_scan_reflectivity_and_3.9um_threshold_test`: 1,169; 1,188), and code `245` (`cloud_edge_pixel_detected_by_along_scan_reflectivity_and_albedo_threshold_test`: 158; 158). Our `L1*` causal MIR–TIR detector read raw `C07`/`C14` brightness temperatures (`goes-cmi`) straight through that blind spot (`0` pre-ignition false alarms, `0/1,463` detections outside 10 km of the baseline cluster, max distance `4.1 km`). To prevent nearest-neighbor resampling inflation from GOES-16's off-nadir foreshortening (`3,778` raw 2-km grid cells -> `1,463` 4-connected native pixel centroids, `2.58×` ratio; Lahaina `487 -> 486`, `1.00×`), `detect_l1_mir_tir_anomalies` collapses 4-connected identical `(T_mir, T_tir)` cells to their single centroid per scan.
2. **Proxy layers (`*`):** NASA SMAP `SPL3SMP_E` and ECOSTRESS `L2T_LSTE`/`L4T_ESI` require Earthdata Login (HTTP 302 verified), NOAA NGFS has no public historical S3 archive for 2018–2025, and NMSC GK-2A L2 `FF` requires an API key. All are logged in [`NEEDS.md`](../NEEDS.md). Re-running with native SMAP/ECOSTRESS once credentials are provided could change `L2` and `L4` magnitudes.
3. **Sentinel-1 revisit geometry:** Zero causal mid-fire Sentinel-1 passes covered Uiseong-Andong (`Mar 22–28` gap) or Lahaina (`2023-08-09` asc 22 swath missed West Maui). Only Camp Fire (`2018-11-09 06:15 PST`) and Eaton (`2025-01-08 17:50 PST`, after the last timed Eaton event) had causal mid-fire SAR passes — highlighting the fundamental 6–12 day single-pair SAR revisit constraint.
4. **Spatial aggregation for download feasibility:** Sentinel-1 RTC was fetched via MPC TiTiler at 30–40 m (Camp/Lahaina/Eaton, equivalent to 3×3–4×4 multi-looking) and 85 m (Uiseong); native 10 m un-averaged Sentinel-1 RTC would be ~9–16× larger on disk/RAM (~72× on Uiseong). Landsat/HLS/WorldCover were fetched at 45–100 m (matching native 100 m TIRS and the 150 m patch radius), while LANDFIRE `CH/CBH/CBD` and Lahaina CopDEM were fetched at native ~30 m.
5. **Sample-size imbalance:** Micro-pooled 3-fire FNR (`n = 229`) is weighted 85% toward Camp Fire (`195`) vs Lahaina (`22`) and Uiseong (`12` corridors). Both micro- and macro-pooled rankings are reported alongside per-fire tables and 95% Wilson CIs.
6. **Coupled routing is simulated:** Section 7 feeds empirical `(recall, median_positive_lag_s)` into `CausalFeedConfig` inside simulated CTM + fire-ensemble worlds rather than re-running real traffic or real resident behavior.
7. **Static-layer archive metadata notes:** For Lahaina, the cached `l4_hls_ndvi.npz` composite includes `HLS.S30.T04QGJ.2023220T210929.v2.0` (`2023-08-08T21:09:29Z` = `11:09 HST`, between the `06:34 HST` morning fire and `14:55 HST` afternoon re-ignition); for US fires, `L4CanopyThermalLayer.query_static` reads LANDFIRE `LF2016`/`LF2024` directly and does not use `hls_ndvi` in any physics calculation (retained solely for uniform `L4` disk/RAM accounting). For Uiseong-Andong, `MOD09A1.A2025073` covers strictly pre-fire observations (DOY 73–80, Mar 14–21, 2025), while its standard archive production stamp (`2025085`, Mar 26) reflects retrospective 8-day composite latency (live operations would use NRT `MOD09A1N` or the prior composite).
8. **Uiseong-Andong `15:00–15:59 KST` L2 thinning & local-4 lead-time shift:** During the March 25 afternoon run, baseline active-fire counts dropped from `155` discs (`14:00–14:20 KST`) to `12–21` per 20-min bin during `15:00–15:59 KST` (eastmost edge lagging at `128.763–128.913°E`), whereas raw GK-2A `L1*` logged `452–969` detections per 20-min bin and reached `128.980°E` at `15:00 KST` — matching the exact longitude baseline reached 60 min later at `16:00 KST` (`128.980°E`), while aligning to `<= 0.01°` at `14:20`, `16:00`, `18:00`, `18:40`, and `19:00 KST`. Consequently, `L1*` lifted local-4 (`RD9–RD12`) median lead time from `51.0` to `106.0 min` (`RD9: 59->119`, `RD10: 45->75`, `RD11: 48->108`, `RD12: 54->104 min`) and overall 5th-percentile lead time `p05` from `46.65` to `90.95 min`, alongside `+7` pre-blocking hourly FPs (`64 -> 71 / 164`). *(Note on `PROTOCOL_SAT_ABLATION.md`: the frozen protocol listed `27` secondary Lahaina events assuming `4 entrapment + 1 burnover`; direct inspection of `events.csv` showed `3 entrapment + 2 rescue + 1 burnover` = `28` total `cause_fire=yes`, all scored above.)*
