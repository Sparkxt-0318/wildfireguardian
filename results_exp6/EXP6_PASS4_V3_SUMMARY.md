# Experiment 6 PASS-4 v3 Summary: Decoupled Upstream Propagation, Unadvected Debris & Input/Resolution Upgrade

**Branch:** `exp6-pass4-and-certbind` (frozen protocol addendum: `results_exp6/PROTOCOL_EXP6_PASS4_V3.md`, commit `65b0aad`; Phase 1 checkpoint: `facf85e`; `main` untouched at `94b3701`)  
**Module & Runner:** `src/pass4_v3.py`, `scripts/run_exp6_pass4_v3.py` (`617.42 s`), `results_exp6/exp6_pass4_v3_results.json`  
**Scope Notice:** All reported numbers are strictly **model output in retrospective replay scenarios** on read-only reconstructed inputs (`data_cache/`, `/Users/jp/wildfireguardian-forecast/`, `/Users/jp/Desktop/wildfire-route-evidence/`, `/Users/jp/Desktop/wfg-software-max/`). Frozen files (`src/pass4.py`, `src/pass4_memory.py`, `results_exp6/exp6_pass4_v2_results.json`, `results_exp6/PROTOCOL_EXP6_PASS4_V2.md`, `data_cache/`, `results/`) were NOT modified. Zero physical parameters or thresholds were tuned after execution.

---

## 1. Protocol Pass/Fail Verdicts (`PROTOCOL_EXP6_PASS4_V3.md`)

| Criterion | Verdict | Key Audited Metrics (Frozen Threshold) |
|---|---|---|
| **`V3-1` (Decoupling & Invariants)** | **PASS** *(raw v3)* / **FAIL** *(incl. frozen `HazardMemory`)* | **PASS on `src/pass4_v3.py`:** AST check `0` violations (`PASS4V3Config`, `evaluate_pass4_v3_point`, `compute_d_therm_v3` contain zero `adv_reach`, `use_directional_advection`, `advect_horizon_s`, `conv_reach`, `CONV_REACH_MULT`, `CONVECTIVE_ATTACH_LF_MULT`); fixed-front `min_front_dist_m` bit-identical for `wind_mps = 0` vs `25 m/s`; `0` advection-only `DEBRIS_POST` / `p_debris < 1.0` triggers; `d_therm` max error `0.0` (`<= 1e-12`); empty/future/dead/stale -> `UNKNOWN_UNOBSERVED`; **`0` raw class-monotonicity violations across all `1,699,472` `(site/cell, tick)` triples (`5,098,416` calls)**. **FAIL in composite check:** wrapping in frozen `src/pass4_memory.py` produced `1` Mode-2 cell-tick inversion (`yeongdeok_2025:2510 @ 19:10 KST`, repeated across `30/60/120 min` = `3`; Section 5). |
| **`V3-2` (Camp Fire 2018 — Copernicus DEM)** | **FAIL** (`5/7` sub-checks pass) | **PASS:** **`0`** DEM misses across `218` placed, `784` strict fire, and `23` burnovers; `v3_upstream_wind` (`dem=copernicus`) `ENG` spec **`0.8696`** (`20/23`, `>= 0.50`), class-matched spec **`0.8696`** (`20/23`, `>= 0.55`), CM false-block hours **`109`** (`< MR 856`), CM balanced Brier **`0.26773`** (`< MR 0.54236`). **FAIL:** `CIV` sensitivity **`0.5641`** (`110/195`, CI `[0.4939, 0.6318]`, `< 0.75`) and CM Brier **`0.35835`** (`>= MR 0.21560`) — driven by removing advection-only `DEBRIS_POST` (`73 -> 19` hits, Section 2.2) under the `500 m / ±60 min` holdout. |
| **`V3-3` (Korea `RD1–RD12` — Exact KMA)** | **FAIL** (`8/10` sub-checks pass) | **PASS:** Cheongsong `276` restored from `0` to **`39/279`** unique expressway (`117/1,010` corridor-cells) and **`49/116`** unique local (`94/177` corridor-cells); both `v3_local` and `v3_upstream_wind` (`sustained`, `CIV`) detect **`12/12`** (`>= 10/12`), **`4/4`** tight local `RD9–RD12` (`>= 3/4`), buffered Brier **`0.29983`** (`< MEASURED 0.65909`, **`-54.5%`**). **FAIL:** expressway `CIV` pre-blocking false-block hours are **`68.50 h`** (`-39.6%`, `v3_local`) and **`69.17 h`** (`-39.1%`, `v3_upstream_wind`) vs `MEASURED 113.50 h`, missing `<= 56.75 h` (`>= 50%` reduction; `VAN` and `ENG` both achieved **`-60.5%` to `-61.1%`**). |
| **`V3-4` (Sub-500 m Slope-Wind Observability)** | **PASS** | **`0`** downward `blocked` flips (`True -> False`) across all `2×2` pairs; **`>= 1`** observable upward `blocked` flip (`False -> True`) on **both** Camp Fire (`187.5 m`, Copernicus DEM: up to `1 CIV / 4 VAN` strict `218`, `3 CIV / 4 VAN / 1 ENG` `943`, `1 CIV / 3 VAN / 4 ENG` close-range) AND Korea VIIRS-only (`375 m`, `r_m <= 500 m`: **`36–63` `CIV`**, **`26–65` `VAN`**, **`31–44` `ENG`** flips). Also unlocked **`2` corridor-level `CIV` flips** on `RD10` (`-25 -> -45 min`) on full-disc Korea (`0` in v2). |
| **`V3-5` (Compatibility, Outages & Determinism)** | **PASS** *(compat/det/false-OPEN)* / **FAIL** *(frozen `HazardMemory` mono)* | `src/pass4.py` and `src/pass4_memory.py` unmodified; **`115/115`** `pytest` pass (`67` baseline + `23` `test_pass4_v2.py` + `15` `test_exp6_part1_and_v.py` + `10` `test_pass4_v3.py`); **`0.00%`** silent false-OPEN (`0 / 34,188` previously blocked outage ticks across all `12` Mode 1 & Mode 2 scenarios), **`0`** burnout-cap violations, **`100.0%`** stale human-review flagging; bit-exact deterministic SHA-256 (`496b0d1c4c57...`, `0` diffs). Composite `blackout_smoke_check.pass` recorded `False` solely because of the `3` frozen `HazardMemory` Mode-2 monotonicity inversions (`1` unique cell-tick × `3` durations). |

**Cross-check against v2 (`conv_reach` removal verification):** On legacy `0.25°` KMA coords without upstream propagation (`none__legacy025_sustained__swT`), v3 reproduces `SLOPE_WIND_ROOT_CAUSE_ANALYSIS.md`'s v2 `(adv=F, sw=T)` numbers **to the exact last digit** on Korea (`18,503` unique `CIV` cell-steps blocked, `69.17 h` expressway pre-blocking, `0.30166` buffered Brier) and on Camp (`none__flat__swT`: `75/195`, `23/23` CM spec, `92/28` FB h, `0.50782` CM Brier, `7/13` burnovers), confirming removing `conv_reach = 2.5 * L_f` changed `0` outputs while deleting a dead code branch.

---

## 2. Camp Fire 2018 Replay (Copernicus DEM GLO-30 vs Flat)

### 2.1 Real Offline DEM Coverage & `Delta` Range

- **Source:** `/Users/jp/Desktop/wfg-software-max/cache/F1-Da/dem/camp_2018_dem.npz` (Copernicus DEM GLO-30, tile `N39_00_W122_00`, decimated 3× to `1/1200°` ≈ `90 m`, shape `600 × 823`).
- **Misses:** **`0`** / `218` placed, **`0`** / `784` strict `FIRE_ARRIVAL`, **`0`** / `23` burnovers (**`0` total**).
- **Elevation & slope (`n = 218` placed):** elevation `54.8–923.2 m` (median `573.9 m`; sanity checks: Paradise `540.8 m`, Pulga `523.2 m`); central-difference slope (`±1/1200°` ≈ `180 m` span) `0.7%–57.7%` (median `5.7%`, p95 `27.2%`, **`11` rows `> 30%`**).
- **Wind caveat:** Cached `rlf_camp_2018.json` (single grid point `(39.754, -121.419, elev 668 m)`) contains only `wind_speed_10m` (max `8.77 m/s <= 8.9 m/s`) and `wind_direction_10m` (no `wind_gusts_10m`); no gusts were fabricated.
- **Campbell–Butler `Delta` unlocked by DEM (`CIV`, `n = 218`):** Under `wind_ellipse__flat__swT`, `Delta` was capped at `{1.0: 147, 2.0: 71}`; adding Copernicus DEM expanded it to `{1.0: 117, 1.5: 28, 2.0: 63, 2.5: 6, 3.0: 4}` (and up to **`5.0`** under `isotropic` `{1.0: 127, 1.5: 25, 2.0: 55, 2.5: 5, 3.0: 4, 5.0: 2}` and `none` `{..., 5.0: 1}`).

### 2.2 Strict `500 m / ±60 min` Holdout (`784` `FIRE_ARRIVAL`, `195` Blocked / `23` Passable, `943` Site-Hours)

| Variant (`mode / dem / sw`) | Blocked Hits `CIV / VAN / ENG` (`/195`) | Spec `CIV / VAN / ENG / CM` (`/23`) | FB h `CIV / CM` (`/943`; `CIV` `DEBRIS`) | CM Brier / BalBrier | Burnovers `t / t-30` (`/23`) |
|---|---|---|---|---:|---|
| *Frozen `Baseline MR`* | `170` (`0.8718`) / — / — | `1 / — / — / 1` | `856 / 856` | `0.21560 / 0.54236` | — |
| *Frozen `PASS-4 v2` (`adv=T, flat`)* | `180` (`0.9231`) / `98 / 80` | `3 / 16 / 19 / 15` | `355 / 177` | `0.11194 / 0.20791` | `22 / 18` |
| `none / copernicus / T` | `75` (`0.3846`) / `30 / 3` | `20 / 21 / 23 / 23` | `92 / 28` (`14`) | `0.50627 / 0.29667` | `7 / 13` |
| `none / copernicus / F` | `75` (`0.3846`) / `30 / 3` | `20 / 21 / 23 / 23` | `91 / 28` (`14`) | `0.50903 / 0.29822` | `7 / 13` |
| `isotropic / copernicus / T` | `142` (`0.7282`) / `125 / 118` | `10 / 11 / 11 / 11` | `195 / 157` (`7`) | `0.25382 / 0.36400` | `15 / 14` |
| `isotropic / copernicus / F` | `141` (`0.7231`) / `121 / 118` | `10 / 11 / 11 / 11` | `193 / 156` (`8`) | `0.25967 / 0.36349` | `15 / 14` |
| **`wind_ellipse / copernicus / T`** | **`110` (`0.5641`) / `76 / 66`** | **`18 / 19 / 20 / 20`** | **`155 / 109` (`10`)** | **`0.35835 / 0.26773`** | **`17 / 14`** |
| `wind_ellipse / copernicus / F` | `110` (`0.5641`) / `76 / 66` | `18 / 19 / 20 / 20` | `152 / 108` (`10`) | `0.36155 / 0.26827` | `17 / 14` |
| `none / flat / T` | `75` (`0.3846`) / `30 / 3` | `20 / 21 / 23 / 23` | `92 / 28` (`14`) | `0.50782 / 0.29754` | `7 / 13` |
| `isotropic / flat / T` | `142` (`0.7282`) / `122 / 118` | `10 / 11 / 11 / 11` | `194 / 156` (`8`) | `0.25546 / 0.36214` | `15 / 14` |
| `wind_ellipse / flat / T` | `110` (`0.5641`) / `76 / 66` | `18 / 19 / 20 / 20` | `153 / 109` (`10`) | `0.35923 / 0.26801` | `17 / 14` |

**Why Camp `wind_ellipse` sensitivity fell from `180/195` (v2) to `110/195` (v3):**
- In v2, the `180` blocked `CIV` hits came from `HEAT_RAD = 85`, **`DEBRIS_POST = 73`**, and `SMOKE_VIS = 22`. In v3 `wind_ellipse__copernicus__swT`, they are `HEAT_RAD = 67`, **`DEBRIS_POST = 19`** (`-54`), and `SMOKE_VIS = 24`. Restricting `DEBRIS_POST` to strictly unadvected physical contact removed the synthetic advection-only debris blocks (which `SLOPE_WIND_ROOT_CAUSE_ANALYSIS.md` flagged as `68` post-front advection-only hits), exposing that v2's `0.9231` recall under the `500 m / ±60 min` holdout depended heavily on projecting debris onto roads where no raw fire observation ever arrived. The remaining `-18` thermal shift (`85 -> 67`) reflects replacing v2's angular-cosine radial-reach approximation (`dist - r - dir_speed * dt`) with a true shifted filled ellipse (narrower laterally at `v_flank = 0.35 * v_head = 0.21 m/s` vs `isotropic`'s `0.40 m/s`).
- Simultaneously, `wind_ellipse` cut `CIV` false-block hours by **`-56.3%`** vs v2 (`355 -> 155`), CM false-block hours by **`-38.4%`** (`177 -> 109`), and raised `CIV` specificity `3/23 -> 18/23` and CM specificity `15/23 -> 20/23`.
- **Slope-wind `sw=T` vs `sw=F` flips (strict `500 m`):** `isotropic / copernicus` yields `1 CIV (ht=3) / 4 VAN` flips on `218` (vs `1 / 1` flat) and `2 CIV / 4 VAN / 1 ENG` on `943`; `wind_ellipse / copernicus` yields `0` on `218` and `3 CIV / 2 VAN / 1 ENG` on `943` (vs `1 / 2 / 1` flat); `none / copernicus` yields `0` on `218` and `1 CIV / 2 VAN / 0 ENG` on `943`.

### 2.3 Close-Range Sensitivities (Copernicus DEM — NOT Primary Scores)

Removing v2's `314.6 m` minimum raw-distance floor recovers recall even without upstream propagation and exposes thermal flips on `none`:

| Sensitivity & Mode (`sw=T`) | `CIV` Hits (`/195`) | Spec `CIV / ENG / CM` (`/23`) | CM Brier | `sw=T` vs `F` Flips (`CIV` [`ht`, `band0`], `VAN`, `ENG`) |
|---|---:|---|---:|---|
| `100 m / ±60 min` — `none` | `169` (`0.8667`) | `6 / 13 / 10` | `0.16495` | `0` (`ht=3`, `0/119`), `3 VAN`, `4 ENG` |
| `100 m / ±60 min` — `isotropic` | `183` (`0.9385`) | `4 / 5 / 4` | `0.13991` | `1` (`ht=2`, `1/20`), `0 VAN`, `1 ENG` |
| `100 m / ±60 min` — `wind_ellipse` | `182` (`0.9333`) | `4 / 7 / 6` | `0.13828` | `0` (`ht=0`, `0/29`), `0 VAN`, `0 ENG` |
| `distinct_source_50m` — `none` | `163` (`0.8359`) | `6 / 12 / 9` | `0.18689` | `0` (`ht=2`, `0/108`), `2 VAN`, `2 ENG` |
| `distinct_source_50m` — `isotropic` | `181` (`0.9282`) | `5 / 6 / 5` | `0.13903` | `1` (`ht=2`, `1/19`), `0 VAN`, `0 ENG` |
| `distinct_source_50m` — `wind_ellipse` | `180` (`0.9231`) | `6 / 8 / 7` | `0.13807` | `0` (`ht=0`, `0/29`), `0 VAN`, `1 ENG` |

---

## 3. March 2025 Korea Replay (`RD1–RD12`, Exact KMA Coords & Segment-Level Scoring)

### 3.1 KMA ASOS Station-Assignment Audit (`2025-03-25 18:00 KST`, All 4 Stations Live)

| Grouping | Legacy `0.25°` (`136 / 276 / 277 / 278`) | Exact v3 KMA (`136 / 276 / 277 / 278`) |
|---|---|---|
| Unique expressway cells (`279`) | `176 / 0 / 87 / 16` | `38 / 39 / 48 / 154` |
| Unique local cells (`116`) | `0 / 0 / 116 / 0` | `0 / 49 / 67 / 0` |
| Non-dedup expressway corridor-cells (`1,010`) | `685 / 0 / 261 / 64` | `152 / 117 / 144 / 597` |
| Non-dedup local corridor-cells (`177`) | `0 / 0 / 177 / 0` | `0 / 94 / 83 / 0` |
| All `60,602` unique cell-steps (incl. `276` outage `21:00–02:00 KST`) | `27,632 / 0 / 30,458 / 2,512` | `5,966 / 9,559 / 20,899 / 24,178` |

Inland **Cheongsong `276`** (`129.04010, 36.43510`) moved from **`0`** to **`9,559 / 60,602`** cell-steps (`RD9` and `RD10` 100% assigned to `276` when live), resolving the `~14 km` westward rounding error on Yeongdeok `277`.

### 3.2 Full Disc Set (`5,138` Discs): Corridor-TCP AND Segment-Level Metrics (`CIV`)

| Variant (`mode / wind / sw`) | Det (`/12`, `T`=`/4`) | Exp Pre-Blk FB h (`all8 / dedup3`) | Brier Buf (`n=176`) | Unique Seg Blk (`/60,602`; `DEBRIS`) | Exp / Loc Seg Blk (`/43,803`, `/18,212`) | Mean Frac Cells Blk at Rec (`Exp / Loc`) |
|---|---:|---:|---:|---:|---:|---:|
| *Frozen `MEASURED`* | `12` (`4`) | `113.50 / 31.50` | `0.65909` | — | — | — |
| *Frozen `PASS-4 v2` (`adv=T, leg`)* | `12` (`4`) | `71.83 / 18.33` | `0.32846` | `25,069` | `18,743 / 6,918` | — |
| `none / sustained / T` | `12` (`4`) | **`68.50 / 17.50`** (`-39.6%`) | `0.29983` | `18,567` (`10,378`) | `13,351 / 5,665` | `0.5903 / 0.7836` |
| `none / sustained / F` | `12` (`4`) | `68.50 / 17.50` | `0.29977` | `18,489` (`10,427`) | `13,291 / 5,647` | `0.5889 / 0.7836` |
| `isotropic / sustained / T` | `12` (`4`) | `69.17 / 17.67` (`-39.1%`) | `0.31876` | `20,117` (`9,647`) | `14,685 / 5,908` | `0.6811 / 0.7901` |
| `isotropic / sustained / F` | `12` (`4`) | `69.17 / 17.67` | `0.31870` | `20,021` (`9,677`) | `14,600 / 5,896` | `0.6792 / 0.7901` |
| `wind_ellipse / sustained / T` | `12` (`4`) | `69.17 / 17.67` (`-39.1%`) | `0.29983` | `19,254` (`9,964`) | `13,927 / 5,790` | `0.6230 / 0.7901` |
| `wind_ellipse / sustained / F` | `12` (`4`) | `69.17 / 17.67` | `0.29977` | `19,168` (`10,000`) | `13,855 / 5,773` | `0.6209 / 0.7901` |
| `none / gust_local / T` | `12` (`4`) | `68.50 / 17.50` | **`0.29676`** | `18,512` (`10,383`) | `13,371 / 5,590` | `0.5903 / 0.7836` |
| `none / gust_local / F` | `12` (`4`) | `68.50 / 17.50` | `0.29651` | `18,336` (`10,457`) | `13,237 / 5,548` | `0.5889 / 0.7836` |
| `isotropic / gust_local / T` | `12` (`4`) | `69.17 / 17.67` | `0.31896` | `20,133` (`9,639`) | `14,703 / 5,906` | `0.6824 / 0.7967` |
| `wind_ellipse / gust_local / T` | `12` (`4`) | `69.17 / 17.67` | `0.29839` | `19,258` (`9,948`) | `13,962 / 5,758` | `0.6223 / 0.7967` |
| `wind_ellipse / gust_both / T` | `12` (`4`) | `69.17 / 17.67` | `0.30173` | `19,767` (`9,535`) | `14,271 / 5,960` | `0.6315 / 0.7967` |
| `none / legacy025_sust / T` | `12` (`4`) | `69.17 / 17.67` | `0.30166` | `18,503` (`10,373`) | `13,370 / 5,578` | `0.5903 / 0.7836` |
| `wind_ellipse / legacy025_sust / T` | `12` (`4`) | `70.50 / 18.00` | `0.32008` | `19,187` (`9,936`) | `13,946 / 5,699` | `0.6258 / 0.7901` |

*Key Korea findings:*
- Removing advection-only `DEBRIS_POST` cut total `CIV` blocked cell-steps on `wind_ellipse` by **`-23.2%`** vs v2 (`25,069 -> 19,254`).
- Replacing `0.25°`-rounded stations with exact KMA coords lowered `RD3/RD4/RD7/RD8` pre-blocking false-block hours (`69.17 -> 68.50 h` on `none`, `70.50 -> 69.17 h` on `wind_ellipse`) and improved buffered Brier (`0.30166 -> 0.29983` on `none`, `0.32008 -> 0.29983` on `wind_ellipse`).
- **Corridor-level `RD10` slope-wind flip unlocked:** Whereas v2 had `0 / 11,304` corridor flips, assigning `RD10` (Route 34 황장재) to Cheongsong `276` (`ws = 8.7 m/s` at `18:00 KST` vs Yeongdeok `3.4 m/s`) produced **`2` corridor-step `CIV` flips** on both `isotropic / sustained` and `wind_ellipse / sustained`, shifting `RD10` onset from **`-25.0 min` (`HEAT_RAD`) to `-45.0 min` (`HEAT_CONV`)** (20 min earlier, before the `18:00 KST` AHI 2 km disc hit, remaining inside the tight `[-120, +30] min` interval).
- `VAN` and `ENG` (`sustained`, `sw=T`): `11/12` detected, `FB = 44.17–44.83 h` (`-60.5%` to `-61.1%` vs `MEASURED`), Brier `0.23416–0.24224`.

---

## 4. Sub-500 m Standoff-Band 2×2 Ablation (`use_slope_wind` True vs False)

*Note on Korea VIIRS timing:* `fire_discs.json` contains `4,270` discs with `r_m <= 500 m` (all `375 m` VIIRS S-NPP / NOAA-20), producing `30` active 10-min ticks (`11,580` unique active cell-steps) concentrated during `25 Mar 12–14 KST` and `26 Mar 01–02 KST` (`0` VIIRS passes occurred during the `15:00–21:00 KST` main run). Across every pair below, downward flips (`True -> False`) were **`0`**.

| Corpus & Config (`mode / wind`) | `CIV` Blk Flips (`Exp / Loc`) | `CIV` `ht` Flips | `CIV` in `0–1,200 m` Band | `CIV` in `120–1,200 m` Band | `VAN` Blk Flips | `ENG` Blk Flips | Corr `CIV` Flips |
|---|---:|---:|---:|---:|---:|---:|---:|
| Korea Full — `none / sustained` | `78` (`60 / 18`) | `218` | `78 / 5,254` | `61 / 4,637` | `99` | `49` | `0` |
| Korea Full — `isotropic / sustained` | `96` (`85 / 12`) | `170` | `96 / 3,671` | `77 / 3,181` | `93` | `49` | **`2`** (`RD10`) |
| Korea Full — `wind_ellipse / sustained` | `86` (`72 / 17`) | `180` | `86 / 4,474` | `72 / 3,896` | `90` | `49` | **`2`** (`RD10`) |
| Korea Full — `none / gust_local` | **`176`** (`134 / 42`) | `341` | `176 / 5,252` | `158 / 4,635` | **`186`** | **`74`** | `0` |
| Korea Full — `isotropic / gust_local` | `164` (`142 / 23`) | `249` | `164 / 3,665` | `139 / 3,175` | `156` | `69` | `0` |
| Korea Full — `wind_ellipse / gust_local` | `175` (`140 / 37`) | `282` | `175 / 4,473` | `157 / 3,895` | `174` | `70` | `0` |
| **Korea VIIRS `375 m` — `none / sustained`** | `36` (`25 / 11`) | `133` | `36 / 3,275` | `27 / 2,877` | `40` | `34` | — |
| **Korea VIIRS `375 m` — `isotropic / sustained`** | `38` (`31 / 9`) | `77` | `38 / 2,020` | `27 / 1,710` | `26` | `31` | — |
| **Korea VIIRS `375 m` — `wind_ellipse / sustained`** | `44` (`41 / 6`) | `100` | `44 / 2,651` | `33 / 2,263` | `40` | `31` | — |
| **Korea VIIRS `375 m` — `none / gust_local`** | `46` (`29 / 17`) | `161` | `46 / 3,274` | `35 / 2,876` | **`65`** | **`44`** | — |
| **Korea VIIRS `375 m` — `isotropic / gust_local`** | `39` (`32 / 9`) | `82` | `39 / 2,019` | `28 / 1,709` | `28` | `31` | — |
| **Korea VIIRS `375 m` — `wind_ellipse / gust_local`** | **`63`** (`47 / 19`) | `120` | `63 / 2,650` | `46 / 2,262` | `47` | `35` | — |

*(Note: `Exp + Loc` may slightly exceed unique total because `9` cells overlap between expressway and local corridors.)* Switching from sustained wind to prior-hour peak gusts (`gust_local`) more than doubles segment-level `CIV` slope-wind flips on full-disc Korea (`78–96 -> 164–176`) and increases VIIRS-only `wind_ellipse` flips from `44` to `63`.

---

## 5. Blackout Smoke Check (`HazardMemory`) & Preserved Dead Ends / Frozen-Code Finding

- **Sustained blackout smoke check (`12` scenarios: Camp `09:00 PST` & Korea `19:00 KST` × Modes 1 & 2 × `30 / 60 / 120 min`, `wind_ellipse`):** **`0 / 34,188` (`0.00%`)** silent false-OPENs, **`0`** burnout-cap violations, and **`100.0%`** stale human-review flagging (`1,146/1,146` Camp `60 m`, `3,438/3,438` Camp `120 m`, `1,296/1,296` Korea `60 m`, `3,888/3,888` Korea `120 m` in both modes).
- **Frozen `src/pass4_memory.py` Mode-2 monotonicity bug caught by v3 (left unmodified per protocol):** While `src/pass4_v3.py` itself had **`0`** class-monotonicity violations across all `5,098,416` raw evaluations, `korea_mode2_{30,60,120}m` logged `1` inversion each (`3` total) on **`yeongdeok_2025:2510` at `19:10 KST`**. Raw v3 outputs were strictly monotone (`CIV = 0.00156`, `VAN = 0.00600`, `ENG = 0.03643`). However, at `18:50 KST` (pre-blackout), `CIV` (`p0 = 0.348`) and `VAN` (`p0 = 0.658`) had already latched (`< 0.85`) while `ENG` had not. At `19:10 KST` (Mode 2 stalled heartbeat, `age = 20 min <= 30 min`), `src/pass4_memory.py:259-268` routed `CIV`/`VAN` into Branch 2 (`PERSISTENT_HAZARD`, lines `447–451`), returning `min(p_cap, UNCONFIRMED_CLEARANCE_P_CAP)` (`0.20` / `0.22`) without bounding below by `raw_eval.p_passable`, while `ENG` (`has_active_hazard = False`) stayed in Branch 1 and latched `0.03643 < 0.20`. *Recommended future fix (outside frozen scope):* in a future `HazardMemory v2`, take `min(p_cap, blackout_cap, raw_eval.p_passable)` when `raw_eval.telemetry_observed` is True, or route all 3 classes to Branch 2 synchronously whenever the feed heartbeat stalls.
- **Preserved tension 1 — Camp Fire holdout recall vs unadvected `DEBRIS_POST`:** Removing advection-only debris drops Camp strict `500 m / ±60 min` `CIV` sensitivity from `180/195` (`0.9231`) to `110/195` (`0.5641`, `FAIL` vs `>= 0.75`). With no external perimeter and a `500 m` exclusion hole around every road report, raw sightings cannot confirm local burnover on the held-out road; solving this without synthetic advection-only debris requires true high-resolution fire perimeters or an explicit upstream burned-area arrival model.
- **Preserved tension 2 — Camp Fire single-point wind (`<= 8.77 m/s`):** Even with Copernicus DEM resolving slopes up to `57.7%`, Camp's cached wind stops below the `> 8.9 m/s` High wind bin, keeping peak `Delta <= 5.0` (never reaching `6.0–10.0`).
- **Preserved tension 3 — Korea `RD1–RD8` `>= 50%` `CIV` reduction (`FAIL` at `-39.6%` / `-39.1%`):** Because morning fire hotspots burned near Route 30 before the `15:30`/`17:00 KST` official announcements and `RD6`/`RD8` are secondary/tertiary re-blockings, `CIV` expressway pre-blocking stays at `68.50–69.17 h` (dedup `RD1–RD3`: `17.50–17.67 h`, `-43.9%` to `-44.4%`). Without an external high-frequency perimeter during `15:00–21:00 KST` (`0` VIIRS passes), `2,000 m` AHI discs remain the dominant resolution bottleneck.
