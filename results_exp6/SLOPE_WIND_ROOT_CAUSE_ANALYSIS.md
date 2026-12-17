# PASS-4 v2 `use_slope_wind=False` Ablation — Root-Cause Diagnostic Analysis

**Branch:** `exp6-pass4-and-certbind` (base commit `c40d3f0`; read-only diagnostic — zero edits to `src/pass4.py`, `src/pass4_memory.py`, `results_exp6/PROTOCOL_EXP6_PASS4_V2.md`, `data_cache/`, or `results/`; zero parameter tuning)  
**Diagnostic script:** `scripts/diagnose_slope_wind_pass4.py`  
**Scope notice:** Every number below is strictly **model output in retrospective replay diagnostics** on read-only reconstructed inputs. No claim of real-world outcomes, operational safety, or independent verification is made.  
**Verification:** The instrumented mirror matched `src.pass4.evaluate_pass4_point` on **`7,764 / 7,764`** sampled evaluations (`0` mismatches, `max |Δp_passable| = 0.00e+00`, `max |Δp_thermal| = 0.00e+00`) and reproduced every Camp Fire and Korea ablation metric in `results_exp6/exp6_pass4_v2_results.json` identically (`180` vs `179` Camp `CIV` blocked hits; `71.83 h` vs `71.83 h` Korea `CIV` expressway pre-blocking false-block hours; Brier `0.11194` vs `0.11531` on Camp class-matched and `0.32846` vs `0.32842` on Korea `CIV` buffered).

---

## Executive Verdict

- **#1 Cause — Zero-distance front saturation (`front_dist == 0.0 m`), split by two distinct drivers across the two fires (plus `min_k` corridor masking on Korea):**
  - On **Camp Fire 2018**, **directional advection swamping (H1)** pushes **`79 / 180` (`43.9%`)** of `CIV` blocked hits (`79 / 85 = 92.9%` of thermal `HEAT_RAD` hits; `83 / 200 = 41.5%` on all `218` rows; `119 / 355 = 33.5%` on the `943` site-hours) all the way to `front_dist == 0.0 m` from `raw_dist >= 314.6 m` (`0 / 195` raw disc overlap), and via `adv_reach_impact` places **`136 / 180` (`75.6%`)** of blocked hits into advection-only `p_debris < 0.50` (`68` active-age + `68` post-front debris).
  - On **March 2025 Korea (`RD1–RD12`)**, **coarse raw satellite discs (`1,000–2,000 m`, H5) paired with `min_k` corridor-bottleneck aggregation (H4)**—*not* advection—dominate: **`265 / 431` (`61.5%`)** of `RD1–RD8` pre-blocking corridor-steps (`80 / 110 = 72.7%` deduplicated `RD1–RD3`; **`20 / 20 = 100.0%`** on local `RD9–RD12`) already contain a cell with `raw_dist == 0.0 m` *before* advection (vs only **`6 / 431 = 1.4%`** advection-only `front_dist == 0.0 m`). At the cell-step level, **`5,503 / 8,220` (`66.9%`)** of hard-thermal blocks are raw disc overlap vs `2,119 / 8,220` (`25.8%`) advection-only. All surviving cell-level `CIV` `blocked` flips (`77 / 60,602` unique cell-steps: `72` expressway, `6` local, `1` overlap) are masked **`100.0%`** at the corridor level (`257 / 257` expressway corridor-cell flips across `157 / 157` steps; `7 / 7` local across `6 / 6` steps), and **`100.0%`** of those masked steps already contain another cell with `raw_dist == 0.0 m`. Even turning `use_directional_advection=False` leaves **`0 / 1,884`** corridor-step flips (`69.17 h` vs `69.17 h`).
- **#2 Cause — Downstream `DEBRIS_POST`/`SMOKE_VIS` masking (H2) and `Delta` collapse to `1.0` / `{1.0, 2.0}` (H3):**
  - Inside the theoretical Campbell–Butler standoff band `Delta in (1, 10]`, **`72 / 79` (`91.1%`)** of Camp Fire blocked rows (`56` `DEBRIS_POST`, `16` `SMOKE_VIS`; `80 / 88 = 90.9%` on `n = 218`; `94 / 113 = 83.2%` on `n = 943`) and **`1,559 / 3,091` (`50.4%`)** of Korea active cell-steps (`48.4%` expressway, `59.5%` local) are already blocked under `use_slope_wind=False`. Among rows where `use_slope_wind=True` actually flips `hard_thermal_block`, **`1 / 2` (`50.0%`)** on Camp `n = 218` (`2 / 3 = 66.7%` on `n = 943` `CIV`) and **`123 / 197` (`62.4%`)** on Korea (`59.4%` expressway, `78.6%` local; `124 / 197 = 62.9%` including `1` soft joint block) are already blocked by `SMOKE_VIS` or `DEBRIS_POST`.
  - Independently, **Camp Fire's missing DEM (`eff_slope = 0.0%` on `100%`) plus sub-`8.9 m/s` single-point hourly wind (`max = 8.77 m/s`)** caps `Delta in {1.0, 2.0}` (`62.1%` stay at `1.0`), eliminating **`73 / 79` (`92.4%`)** of the theoretical `(1, 10]` band under `adv=True` and **`128 / 128` (`100.0%`)** under `adv=False` (where the `500 m / ±60 min` holdout forces `raw_dist >= 314.6 m > d_therm(Delta=2) = 240.0 m`, yielding `75` vs `75`). On **Korea**, **`23,737 / 38,600` (`61.5%`)** of active governing sources sit at `Delta = 1.0` (`66.4%` have `dz < 0 -> eff_slope = 0`; `68.0%` have hourly sustained KMA wind `<= 4.5 m/s`), and **`144 / 431` (`33.4%`)** of `RD1–RD8` pre-blocking steps are pure `DEBRIS_POST`.
- **Two decision-inert code equations (and why this is a null observability result, not proof against slope-wind physics):** In `src/pass4.py`, Butler (2014) convective attachment `conv_reach = 2.5 * L_f` is **mathematically dead** (`0` binding instances across every evaluation and the entire Campbell–Butler table; `max conv_eff / ssd_eff = 0.2505` under `extreme`), functioning strictly as a `HEAT_RAD -> HEAT_CONV` label toggle. Likewise, `q_eff = q_rad * max(1, Delta / 1.5)` never flips a thermal block independently of `ssd_eff` (`0` flux-only thermal blocks), instead deepening `p_passable` on already-blocked `front_dist == 0.0 m` cells (which accounts for the entire Korea `ENG` Brier shift `+0.00752` and `CIV` shift `+0.00004`). **Overall classification:** compound **model-coupling + missing-data** on Camp Fire, and **benchmark-resolution** (coarse discs + `min_k` TCP span + hourly sustained wind) on Korea.

### Ranked Summary of Masked-Row Shares (Production `adv=True`, `CIV`)

| Rank | Mechanism (Hypothesis) | Camp Fire Blocked (`n=195`, `180` hits) | Korea Expressways (`RD1–RD8`, `279×157`, `431` pre-block steps) | Korea Local (`RD9–RD12`, `116×157`, `20` pre-block steps) |
|---:|---|---|---|---|
| **1A** | Raw satellite disc overlap `raw_dist == 0.0 m` (H5/H1) | `0 / 180` (`0.0%`) | `3,725 / 5,914` (`63.0%`) hard-thermal; **`265 / 431` (`61.5%`)** pre-block | `1,903 / 2,497` (`76.2%`) hard-thermal; **`20 / 20` (`100.0%`)** pre-block |
| **1B** | Advection-only `front_dist == 0.0 m` (H1) | **`79 / 180` (`43.9%`)** (`92.9%` of thermal) | `1,708 / 5,914` (`28.9%`) hard-thermal; `6 / 431` (`1.4%`) pre-block | `471 / 2,497` (`18.9%`) hard-thermal; `0 / 20` (`0.0%`) pre-block |
| **1C** | Corridor `min_k` masking of surviving cell flips (H4) | N/A (pointwise scoring) | **`257 / 257` (`100.0%`)** flips (`157 / 157` steps; all have `raw_dist=0`) | **`7 / 7` (`100.0%`)** flips (`6 / 6` steps; all have `raw_dist=0`) |
| **2A** | `SMOKE_VIS` / `DEBRIS_POST` masking in `(1, 10]` band & on `ht` flips (H2) | **`72 / 79` (`91.1%`)** in `(1, 10]`; `1 / 2` (`50.0%`) `ht` flips; `136 / 180` (`75.6%`) adv-only `p_debris<0.5` | `1,228 / 2,538` (`48.4%`) in `(1, 10]`; **`101 / 170` (`59.4%`)** `ht` flips; `144 / 431` (`33.4%`) debris-only pre-block | `356 / 598` (`59.5%`) in `(1, 10]`; **`22 / 28` (`78.6%`)** `ht` flips |
| **2B** | `Delta` collapse (`Delta=1` or capped `<=2`) (H3) | `121 / 195` (`62.1%`) at `Delta=1`; **`73 / 79` (`92.4%`)** of `(1, 10]` above `Delta=2` ceiling | `17,306 / 27,900` (`62.0%`) at `Delta=1` (`65.3%` `dz<0`, `68.8%` `ws<=4.5`) | `7,021 / 11,600` (`60.5%`) at `Delta=1` (`69.6%` `dz<0`, `66.0%` `ws<=4.5`) |

*Note on Korea cell split:* `RD1–RD8` contain `279` unique cells (`43,803` cell-steps) and `RD9–RD12` contain `116` unique cells (`18,212` cell-steps), sharing `9` overlapping cells (`1,413` cell-steps) for `386` unique cells (`60,602` cell-steps) total (`279 + 116 - 9 = 386`). Across `157` 10-min steps, `100` ticks have `n_active > 0` (`38,600` unique cell-steps) and `57` ticks have `n_active == 0` (`22,002` unique cell-steps).

---

## Hypothesis 1: Advection Swamping (`adv_reach` Saturation)

**Code note (`src/pass4.py:576, 595, 598`):** When `use_burnout=True`, `active_mask` restricts flaming sources to `ages_s <= tau_res = 3600 s`. Consequently, `eff_age_adv = min(ages_s, 5400 s)` equals `ages_s <= 3600 s` for every active source—the `5400 s` horizon never binds for active sources under default settings (it would bind only if `use_burnout=False`). Even within `3600 s`, `v_head = max(0.40, 0.10 * wind_mps)` yields governing-source `adv_reach` with median `873.3 m` (p95 `1,951.8 m`, max `3,134.3 m`) on Camp Fire `n = 195`, median `394.5 m` (p95 `1,611.7 m`, max `4,016.7 m`) on Korea expressways, and median `941.5 m` (p95 `1,669.4 m`, max `4,021.3 m`) on Korea local roads. Crucially, `use_slope_wind=False` leaves `use_directional_advection=True` active.

### 1.1 Active Standoff Band & Zero-Distance Saturation (`CIV`, `adv=True` vs `adv=False`)

Each active evaluation (`n_active > 0`) is assigned to a mutually exclusive hierarchical band across all active sources (accounting for each source's exact burnout factor `phi_i` and `d_impinge = 2 * L_f`).

| Metric / Band (`CIV`) | Camp `218` (`adv=T`) | Camp `195` blk (`adv=T`) | Camp `943` site-h (`adv=T`) | Camp `195` blk (`adv=F`) | Korea Exp `279×157` (`adv=T`) | Korea Exp `279×157` (`adv=F`) | Korea Loc `116×157` (`adv=T`) | Korea Loc `116×157` (`adv=F`) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Total / active (`n_active>0`) | `218 / 218` | `195 / 195` | `943 / 736` | `195 / 195` | `43,803 / 27,900` | `43,803 / 27,900` | `18,212 / 11,600` | `18,212 / 11,600` |
| Blocked (`sw=T`) / active-blocked | `200 / 200` | `180 / 180` | `355 / 352` | `75 / 75` | `18,743 / 14,362` | `13,370 / 11,626` | `6,918 / 4,921` | `5,578 / 4,547` |
| Blocked, `n_active=0` (debris only; adv-only) | `0 (0)` | `0 (0)` | `3 (3)` | `0 (0)` | `4,381 (2,637)` | `1,744 (0)` | `1,997 (966)` | `1,031 (0)` |
| Blocked w/ `raw_dist == 0.0 m` (pre-adv) | `0` (`0.0%`) | `0` (`0.0%`) | `7` (`2.0%`) | `0` (`0.0%`) | `3,725` (`19.9%`) | `3,725` (`27.9%`) | `1,903` (`27.5%`) | `1,903` (`34.1%`) |
| Blocked w/ `fd == 0.0 m` **adv-only** | `83` (`41.5%`) | `79` (`43.9%`) | `119` (`33.5%`) | `0` (`0.0%`) | `1,708` (`9.1%`) | `0` (`0.0%`) | `471` (`6.8%`) | `0` (`0.0%`) |
| Blocked w/ `0 < fd < d_impinge` (raw / adv) | `0 / 0` | `0 / 0` | `0 / 0` | `0 / 0` | `1 / 39` | `55 / 0` | `0 / 10` | `9 / 0` |
| `fd <= d_therm(Delta=1)` (non-impinge) | `5` | `4` | `10` | `0` | `271` | `311` | `85` | `102` |
| **Band `Delta in (1, 2]`** (all / blk at `sw=F`) | `6` (`5`) | `6` (`5`) | `13` (`10`) | `0` (`0`) | `292` (`179`) | `333` (`203`) | `82` (`54`) | `156` (`120`) |
| **Band `Delta in (2, 3]`** (all / blk at `sw=F`) | `18` (`16`) | `13` (`11`) | `17` (`17`) | `7` (`3`) | `313` (`178`) | `335` (`198`) | `69` (`44`) | `96` (`54`) |
| **Band `Delta in (3, 10]`** (all / blk at `sw=F`) | `64` (`59`) | `60` (`56`) | `83` (`67`) | `121` (`54`) | `1,933` (`871`) | `2,315` (`1,046`) | `447` (`258`) | `547` (`297`) |
| **Total `(1, 10]` band** (`%` of active) | `88` (`40.4%`) | `79` (`40.5%`) | `113` (`15.4%`) | `128` (`65.6%`) | `2,538` (`9.1%`) | `2,983` (`10.7%`) | `598` (`5.2%`) | `799` (`6.9%`) |
| Already blocked (`sw=F`) inside `(1, 10]` | `80 / 88` (`90.9%`) | `72 / 79` (`91.1%`) | `94 / 113` (`83.2%`) | `57 / 128` (`44.5%`) | `1,228 / 2,538` (`48.4%`) | `1,447 / 2,983` (`48.5%`) | `356 / 598` (`59.5%`) | `471 / 799` (`58.9%`) |
| Beyond `d_therm(Delta=10)` (`gt_dtherm_10`) | `42` | `33` | `487` | `67` | `19,618` | `20,826` | `8,533` | `8,787` |
| Blocked w/ `p_debris<0.5` **adv-only** | `154` (`77.0%`) | `136` (`75.6%`) | `311` (`87.6%`) | `0` | `6,189` (`33.0%`) | `0` | `1,565` (`22.6%`) | `0` |
| `ht_flux_only` / `conv_binds_any` | `0 / 0` | `0 / 0` | `0 / 0` | `0 / 0` | `0 / 0` | `0 / 0` | `0 / 0` | `0 / 0` |

*Key check on Camp Fire `adv=False`:* On `Camp 195`, the `75` blocked hits without advection consist of **`0` thermal hits**, `54` `SMOKE_VIS`, and `21` `DEBRIS_POST` (`22` on `n = 218`, sourced from pre-holdout observations aged `65.0–205.0 min`, median `105.0 min`, outside the `±60 min` holdout interval). Because the strict `500 m / ±60 min` holdout leaves minimum active `dist = 502.1 m` (`raw_dist = 314.6 m`), **`0 / 218`** rows fall into `Delta in (1, 2]` (`d_therm(2) <= 240.0 m`), yet **`128 / 195` (`65.6%`)** sit in `(2, 10]` with **`71 / 128` (`55.5%`)** unmasked by smoke/debris. On `Camp 943` site-hours, `7` `raw_dist == 0.0 m` hours exist because the `41`-hour grid queries passable sites *outside* the `±60 min` holdout time interval of their report timestamp.

*Note on `flux_binds` (`src/pass4.py:674-676`):* `z_flux < z_ssd` occurs on `142 / 218` Camp rows (`83` hard-thermal at `fd = 0`, `59` far-field open rows where both sigmoids saturate near `1.0`) and `35,084 / 38,600` Korea active cell-steps, yet `z_flux <= 0` with `z_ssd > 0` (`ht_flux_only`) is **`0`** everywhere across `CIV`, `VAN`, and `ENG`.

### 1.2 Diagnostic 2×2 Factorial (`use_directional_advection` × `use_slope_wind`)

| Variant (`adv`, `sw`) | Camp `CIV / VAN / ENG` Hits (`/195`) | Camp `CM` Spec (`/23`) | Camp `FB h` `CIV / VAN / ENG / CM` (`/943`) | Camp `CM` Brier / BalBrier | Camp Burnovers `t / t-30` (`/23`) | Korea `CIV` Det (`/12`, `T`=`/4`) | Korea `CIV` Exp FB h (`all8 / dedup3`) | Korea `CIV` Brier (`buf / unbuf`) | Korea `VAN / ENG` Exp FB h & Brier | Korea `CIV` Cell-Steps Blocked (`/60,602`) |
|---|---|---:|---|---:|---|---|---:|---:|---|---:|
| **`(T, T)` (Full v2)** | **`180 / 98 / 80`** | `15` (`0.6522`) | `355 / 150 / 131 / 177` | `0.11194 / 0.20791` | `22 / 18` | `12 (8E/4L/4T)` | `71.83 / 18.33` | `0.32846 / 0.34338` | `45.83 (0.26534)` / `45.17 (0.25582)` | `25,069` |
| **`(T, F)` (`-slope_wind`)** | `179 / 97 / 80` | `15` (`0.6522`) | `354 / 146 / 128 / 175` | `0.11531 / 0.20901` | `22 / 18` | `12 (8E/4L/4T)` | `71.83 / 18.33` | `0.32842 / 0.34333` | `45.83 (0.26454)` / `45.17 (0.24830)` | `24,992` |
| **`(F, T)` (`-advection`)** | `75 / 30 / 3` | `23` (`1.0000`) | `92 / 36 / 11 / 28` | `0.50782 / 0.29754` | `7 / 13` | `12 (8E/4L/4T)` | `69.17 / 17.67` | `0.30166 / 0.31718` | `44.17 (0.24234)` / `44.17 (0.23396)` | `18,503` |
| **`(F, F)` (neither)** | `75 / 30 / 3` | `23` (`1.0000`) | `91 / 36 / 11 / 28` | `0.50903 / 0.29822` | `7 / 13` | `12 (8E/4L/4T)` | `69.17 / 17.67` | `0.30162 / 0.31713` | `44.17 (0.24154)` / `44.17 (0.22648)` | `18,437` |

*Factorial takeaway:* Disabling advection cuts Camp Fire `CIV` hits by **`-105`** (`180 -> 75`) and `ENG` hits by **`-77`** (`80 -> 3`), confirming advection—not `Delta`—carries Camp Fire's thermal recall. On Korea, disabling advection reduces `CIV` blocked cell-steps by `6,566` (`25,069 -> 18,503`, `-26.2%`), yet shifts `RD1–RD8` pre-blocking by only **`-2.67 h`** (`71.83 -> 69.17 h`, entirely `4` 10-min ticks = `0.67 h` on Route 55 shared by `RD3/RD4/RD7/RD8`: `06:50–07:00` debris + `14:50–15:00` thermal) and keeps `sw=T` vs `sw=F` **completely tied** at the corridor level (`69.17` vs `69.17 h`, `12/12` detected, identical onset errors across all `12` roads).

---

## Hypothesis 2: Mechanism Masking (Smoke & Post-Front Debris)

Across every dataset and class, `use_slope_wind` is strictly monotone (`0` `blocked` flips `True -> False`). Table 2.1 reports masking for rows where `use_slope_wind=True` changes `p_thermal` by `> 0.10` or flips `hard_thermal_block` (`False -> True`). Note that `src/pass4.py:735-739` also sets `p_debris = 0.15` (`CIV`) while `most_recent_burn_age <= tau_res` (active-age debris); where this differs from `in_post_front_debris` (`hard_debris_post`), both are noted.

### 2.1 Masking by `SMOKE_VIS` and `DEBRIS_POST` (`adv=True`)

| Corpus & Class | `ht` Flips (`F->T`) | `ht` Flips Masked by `SMOKE` / `DEBRIS` / Both (Any Hard) | `ht` Flips Already Blk (`sw=F`) | `|Δp_therm|>0.10` or `ht` Flip | Already Hard `SMOKE` or `DEBRIS` | Already Blk (`sw=F`, incl. `ht` / joint / active `p_deb`) | Stays Open Even `sw=T` | Net `blocked` Flips (`F->T`) | Dom. Mech Flips |
|---|---:|---|---:|---:|---:|---:|---:|---:|---:|
| Camp `218` `CIV` (`CM`) | `2` | `0 / 1 / 0` (`1`, `50.0%`) | `1` (`50.0%`) | `3` | `1 / 3` (`33.3%`) | `1 / 3` (`33.3%`) | `1` | **`1`** | `2` |
| Camp `218` `VAN` | `0` | `0` | `0` | `2` | `0 / 2` (`0.0%`) | `0 / 2` (`0.0%`) | `1` | **`1`** | `0` |
| Camp `218` `ENG` | `0` | `0` | `0` | `0` | `0` | `0` | `0` | **`0`** | `0` |
| Camp `943` `CIV` | `3` | `0 / 2 / 0` (`2`, `66.7%`) | `2` (`66.7%`) | `17` | `12 / 17` (`70.6%`)* | `16 / 17` (`94.1%`) | `0` | **`1`** | `3` |
| Camp `943` `CM` | `4` | `1 / 1 / 0` (`2`, `50.0%`) | `2` (`50.0%`) | `9` | `3 / 9` (`33.3%`)* | `5 / 9` (`55.6%`) | `2` | **`2`** | `4` |
| Camp `943` `VAN` / `ENG` | `4 / 3` | `0` / `1` (`33.3%`) | `0 / 1` | `13 / 7` | `1` / `1` | `5 / 2` | `4 / 2` | **`4 / 3`** | `4 / 4` |
| **Korea All `CIV`** | `197` | `29 / 56 / 38` (**`123`, `62.4%`**) | `124` (`62.9%`) | `517` | `331 / 517` (`64.0%`) | `363 / 517` (`70.2%`) | `77` | **`77`** | `2,623` |
| **Korea Exp `CIV`** | `170` | `28 / 46 / 27` (**`101`, `59.4%`**) | `102` (`60.0%`) | `436` | `261 / 436` (`59.9%`) | `292 / 436` (`67.0%`) | `72` | **`72`** | `1,794` |
| **Korea Loc `CIV`** | `28` | `1 / 10 / 11` (**`22`, `78.6%`**) | `22` (`78.6%`) | `84` | `71 / 84` (`84.5%`) | `73 / 84` (`86.9%`) | `5` | **`6`** | `887` |
| **Korea Exp `VAN` / `ENG`** | `101 / 35` | `33 (32.7%)` / `5 (14.3%)` | `45 / 12`† | `296 / 106` | `78 / 15` | `117 / 37` | `83 / 40` | **`96 / 29`** | `1,699 / 1,593` |
| **Korea Loc `VAN` / `ENG`** | `24 / 11` | `10 (41.7%)` / `1 (9.1%)` | `16 / 4`† | `61 / 27` | `20 / 2` | `37 / 9` | `10 / 9` | **`16 / 10`** | `880 / 858` |

*\*Includes `+1` additional row with active-age `p_debris < 0.50` (`13 / 17` on Camp `943` `CIV`; `4 / 9` on Camp `943` `CM`). †On `VAN`/`ENG`, `p_debris >= 0.55` never hard-blocks, so the gap between hard-smoke and `already blocked (sw=F)` is soft joint `p_thermal * p_smoke * p_debris < 0.50` (`12` exp / `6` loc `VAN`; `7` exp / `3` loc `ENG`).*  
*Under `adv=False`:* Camp `218` `CIV` has `0` `ht` flips and `3` rows with `|Δp_therm| > 0.10`, **`3 / 3` (`100%`)** already blocked by `SMOKE_VIS`. Korea All `CIV` has `212` `ht` flips with **`153 / 212` (`72.2%`)** already hard `SMOKE_VIS`/`DEBRIS_POST` (`156 / 212 = 73.6%` already blocked), leaving `66` net `blocked` flips (`51` exp, `15` loc).

**All 3 affected Camp `218` `CIV` rows (`adv=True`):**
1. **`W0435` (`11-08 08:40`, blocked label):** `ws=6.08`, `eff_wind=5.28 m/s`, `Delta=2.0`, `dist=756.0 m`, `adv_reach=333.7 m`, `fd=234.8 m`, `d_therm: 120.0 -> 240.0 m`, `p_therm: 0.946 -> 0.484`, `p_smoke=0.698`, `p_debris=1.0`, `p_passable: 0.661 -> 0.338`. **Only row that flips `blocked` (`179 -> 180`).**
2. **`W0758` (`11-08 09:52`, blocked label):** `ws=6.29`, `eff_wind=5.07 m/s`, `Delta=2.0`, `dist=2,138.3 m`, `adv_reach=1,880.6 m`, `fd=70.2 m`, `d_therm: 55.0 -> 99.0 m` (governing source switches), `p_therm: 0.727 -> 0.294`, `ht` flips `F -> T`, **masked by `DEBRIS_POST` (`p_debris=0.157`, `p_passable: 0.114 -> 0.046`)**. (For `VAN`, where `p_debris=0.558`, `W0758` is the lone row that flips `97 -> 98` via `p_passable: 0.534 -> 0.316`.)
3. **`W0288` (`11-08 08:01`, blocked label):** `ws=6.08`, `eff_wind=6.02 m/s`, `Delta=2.0`, `dist=1,686.7 m`, `adv_reach=1,304.4 m`, `fd=194.8 m`, `d_therm: 77.1 -> 154.2 m`, `p_therm: 0.990 -> 0.688`, `p_passable: 0.891 -> 0.619` (**stays open** even under `sw=True`).

*(The `2` Camp `943` class-matched false-block flips [`175 -> 177`] are both `ENG_RESPONDER` hours with `Delta=2.0`: `W1188` at `1560 min` [`fd=47.4 m`, `p: 0.698 -> 0.302`] and `W0249` at `1920 min` [`fd=28.5 m`, `p: 0.589 -> 0.268`]. The `1` `CIV` `943` flip [`354 -> 355`] is `W1188` at `1920 min` [`fd=58.3 m`, `p_therm: 0.512 -> 0.186`], which is mapped to `ENG` under class-matching.)*

---

## Hypothesis 3: Missing / Flat Terrain & Slope-Wind Distributions

### 3.1 Governing-Source (`worst_i`, `CIV`, `adv=True`) Distributions

| Corpus (`n_active > 0`) | Variable | min | p25 | median | p75 | p95 | max | Key Counts / Shares |
|---|---|---:|---:|---:|---:|---:|---:|---|
| **Camp `218`** (`n=218`) | `eff_slope` (`%`) | `0.00` | `0.00` | `0.00` | `0.00` | `0.00` | `0.00` | Flat fallback (`0 / 218` DEM; `0` `conv_reach>0`) |
| | `eff_wind` (`m/s`) | `0.00` | `0.22` | `3.09` | `5.11` | `7.06` | `8.67` | Ambient `ws`: `62` `<=4.5`, `156` `(4.5, 8.9]`, **`0` `>8.9`** (max `8.77`) |
| | `Delta` | `1.0` | `1.0` | `1.0` | `2.0` | `2.0` | `2.0` | `1.0`: `139` (`63.8%`); `2.0`: `79` (`36.2%`); `>=3.0`: **`0`** (`83` have all active sources at `1.0`) |
| **Camp `943`** (`n=736`) | `eff_slope` (`%`) | `0.00` | `0.00` | `0.00` | `0.00` | `0.00` | `0.00` | Flat fallback (`0 / 736` `conv_reach>0`) |
| | `eff_wind` (`m/s`) | `0.00` | `0.00` | `2.42` | `5.96` | `7.78` | `8.72` | Ambient `ws`: `184` `<=4.5`, `552` `(4.5, 8.9]`, **`0` `>8.9`** (max `8.77`) |
| | `Delta` | `1.0` | `1.0` | `1.0` | `2.0` | `2.0` | `2.0` | `1.0`: `460` (`62.5%`); `2.0`: `276` (`37.5%`); `>=3.0`: **`0`** |
| **Korea Exp `RD1–RD8`** (`n=27,900`) | `eff_slope` (`%`) | `0.00` | `0.00` | `0.00` | `18.63` | `46.80` | `72.98` | Static `road_slope` med `23.78%`; `path_slope` p95 `4.56%`; **`dz<0`: `18,222` (`65.3%`)** |
| | `eff_wind` (`m/s`) | `0.00` | `0.00` | `0.00` | `2.28` | `6.29` | `12.16` | Ambient `ws`: `19,182` (`68.8%`) `<=4.5`, `7,326` `(4.5, 8.9]`, `1,392` `>8.9` |
| | `Delta` | `1.0` | `1.0` | `1.0` | `1.5` | `3.0` | `10.0` | `1.0`: `17,306` (`62.0%`); `1.5`: `5,473`; `2–3`: `4,520`; `4–10`: `601` (`10.0`: `67`) |
| | `conv_reach > 0` | — | — | — | — | — | — | **`4,612 / 27,900` (`16.5%`)** (`2,650 / 11,956 = 22.2%` within `5 km`); `99.1%` (`4,571`) from `road_slope` only |
| **Korea Loc `RD9–RD12`** (`n=11,600`) | `eff_slope` (`%`) | `0.00` | `0.00` | `0.00` | `10.40` | `44.49` | `97.18` | Static `road_slope` med `23.71%`; `path_slope` p95 `2.15%`; **`dz<0`: `8,072` (`69.6%`)** |
| | `eff_wind` (`m/s`) | `0.00` | `0.00` | `2.37` | `3.42` | `8.79` | `12.18` | Ambient `ws`: `7,656` (`66.0%`) `<=4.5`, `2,088` `(4.5, 8.9]`, `1,856` `>8.9` |
| | `Delta` | `1.0` | `1.0` | `1.0` | `1.5` | `3.0` | `10.0` | `1.0`: `7,021` (`60.5%`); `1.5`: `1,900`; `2–3`: `2,340`; `4–10`: `339` (`10.0`: `78`) |
| | `conv_reach > 0` | — | — | — | — | — | — | **`1,493 / 11,600` (`12.9%`)** (`687 / 3,949 = 17.4%` within `5 km`); `99.4%` (`1,484`) from `road_slope` only |

*Within `5 km` of an active disc on Korea:* `Delta = 1.0` still accounts for `5,882 / 11,956` (`49.2%`) on expressways and `1,932 / 3,949` (`48.9%`) on local roads. Mapzen zoom-12 DEM coverage is complete (`0` tile misses on `386` road cells and `5,138` fire discs).

*Asymmetry in `src/pass4.py:640-641`:* `eff_slope = np.where(dz >= 0.0, np.maximum(road_slope_pct, path_slope), 0.0)` zeroes out `66.4%` (`25,643 / 38,600`) of active Korea governing pairs because mountain roads lie lower than ridge-top fire-disc centroids (`dz < 0`). Conversely, when `dz >= 0`, **`99.2%`** (`5,914 / 5,964`) of `eff_slope > 30%` triggers come from the undirected local `70 m` `road_slope_pct` rather than `path_slope > 30%` (`50 / 5,964 = 0.8%` overall; `9 / 1,493 = 0.6%` on `RD9–RD12`).

### 3.2 Why Butler (2014) `eff_slope > 30%` Did Not Move `RD9–RD12` Onset or Brier

`eff_slope > 30%` **does** trigger frequently on `RD9–RD12` (`1,493 / 11,600 = 12.9%` of active cell-steps; `687 / 3,949 = 17.4%` within `5 km`), yet it never alters onset or Brier for **three independent reasons**:

1. **`conv_reach` is mathematically dead inside `d_therm` (`src/pass4.py:666-671`):** For `vh = 15 m` and `I_B = 12,000 kW/m`, `ssd_eff = 120 * Delta * sqrt(phi)` strictly dominates `conv_reach = 2.5 * L_f` across the entire Campbell–Butler table and all `phi in [0.15, 1.0]`:
   - Under `extreme` (frozen default, `min Delta = 1.5` for `slope > 30%`): max `conv_eff / ssd_eff` is **`0.1252`** for `CIV` (`22.54 m` vs `180.0 m`, crown `phi=1.0`), **`0.1541`** for `VAN` (`18.03 m` vs `117.0 m`), and **`0.2505`** for `ENG` (`11.27 m` vs `45.0 m`). Even under `low` burning condition (`min Delta = 1.0`, crown `ENG`), the maximum ratio is **`0.3757`** (`11.27 m` vs `30.0 m`). Thus `conv_binds_any = 0` on every cell-step.
2. **Single-tick `AHI 2,000 m` jump skips the standoff band on all 4 local roads:** Just before onset, Yeongdeok ASOS 277 reads `ws = 2.6–3.4 m/s` (Light bin, `<= 4.5 m/s`), so `Delta` stays `1.0–1.5` (`d_therm <= 180.0 m`, `<= 360.0 m` even at `Delta = 3.0`). On the very next 10-min tick, a new `2,000 m`-radius AHI disc swallows `5–27` corridor cells directly to `raw_dist = 0.0 m`:

| Road (cells, rec KST) | Last Open Tick (`min_rd` / `min_fd`, `ws`, `Delta`, `p_T / p_F`) | Onset Tick (`min_rd` / `min_fd`, `n_rd0` / `n_fd0`, `conv>30` cells, `p_T / p_F`) | All-4 Factorial Onset Err (min) |
|---|---|---|---:|
| `RD9` (`16`, `19:09`) | `18:00`: `596.1 / 596.1 m`, `3.4 m/s`, `1.5`, `0.9314 / 0.9314` | `18:10`: `0.0 / 0.0 m`, `6 / 6`, `1` cell, `0.0002 / 0.0002` (`16/16` by `18:20`) | `-59.0` (all 4) |
| `RD10` (`8`, `18:25`) | `17:50`: `736.5 / 404.6 m`, `2.6 m/s`, `1.5`, `0.8142 / 0.8328` | `18:00`: `0.0 / 0.0 m`, `5 / 5`, `0` cells, `0.0002 / 0.0002` (`8/8` by `18:10`) | `-25.0` (all 4) |
| `RD11` (`81`, `18:58`) | `18:00`: `596.1 / 596.1 m`, `3.4 m/s`, `1.0`, `0.9379 / 0.9379` | `18:10`: `0.0 / 0.0 m`, `27 / 28`, `4` cells, `0.0000 / 0.0001` | `-48.0` (all 4) |
| `RD12` (`72`, `19:04`) | `18:00`: `1,586.0 / 1,586.0 m`, `3.4 m/s`, `1.5`, `0.9314 / 0.9314` | `18:10`: `0.0 / 0.0 m`, `25 / 26`, `5` cells, `0.0000 / 0.0001` | `-54.0` (all 4) |

3. **Hourly Brier grid only touches already-saturated or far-field ticks:** Across all `628` local `CIV` corridor-steps, only **`2`** have `|Δp_passable| > 0.01`, both off-hour and open on `RD10` (`17:50`: `0.81423` vs `0.83281`; `22:20`: `0.96371` vs `0.99836`). At hourly buffered calibration ticks (`n = 176`), `sw=T` vs `sw=F` mean squared-error change is **`+0.000047`** for `CIV` (`35` pre-blocking `y=1` hours nudged from `~0.0002` to `~0.00001` inside `fd = 0`, `sum Δsq = +0.00823`) and **`+0.007517`** for `ENG` (`39` pre-blocking `y=1` hours nudged from `~0.025` to `~0.0008` via `q_eff = q_rad * max(1, Delta/1.5)` inside `fd = 0`, `sum Δsq = +1.32732` vs `-0.00425` on `9` `y=0` rows).

---

## Hypothesis 4: Expressway Corridor Bottleneck (`min_k` TCP Span) Masking

On Korea, `RD2`, `RD5`, and `RD6` share the exact same `182` cells (Route 30); `RD1` is their `72`-cell eastern subset (east of Andong JC); `RD3`, `RD4`, `RD7`, and `RD8` share the exact same `98` cells (Route 55). `evaluate_corridor_tcp` takes `min_k p_passable_k` across every cell in the corridor (`src/pass4.py:833`).

### 4.1 Cell-Level vs Corridor-Level Disagreement (`sw=True` vs `sw=False`, `adv=True`)

| Group & Class | Cell-Level `blocked` Flips / Total Cell-Steps | Cell `|Δp|>0.10` / `|Δp|>0.01` | Corridor `blocked` Flips / Corridor-Steps | Corridor `|Δp|>0.10` / `>0.01` (max `|Δp|`) | Corridor-Cell Flips Masked by `sw=F` Blk (Steps) | Masked Steps Also Having `raw_dist=0` | `fd=0` Cells per Blk Corr-Step (med / p75 / max) |
|---|---:|---:|---:|---|---:|---:|---:|
| Exp `RD1–RD8` `CIV` | `72 / 43,803` (`0.16%`) | `210 / 500` | **`0 / 1,256`** | `0 / 0` (`0.00021`) | **`257 / 257`** (`157 / 157`, `100.0%`) | **`157 / 157` (`100.0%`)** | `4.0 / 35.0 / 139.0` |
| Exp Dedup `RD1–RD3` `CIV` | *(subset of `279`)* | — | **`0 / 471`** | `0 / 0` (`0.00021`) | **`90 / 90`** (`58 / 58`, `100.0%`) | **`58 / 58` (`100.0%`)** | `6.0 / 34.2 / 139.0` |
| Loc `RD9–RD12` `CIV` | `6 / 18,212` (`0.03%`) | `17 / 91` | **`0 / 628`** | `0 / 2` (`0.03465`) | **`7 / 7`** (`6 / 6`, `100.0%`) | **`6 / 6` (`100.0%`)** | `0.0 / 29.0 / 80.0` |
| Exp `RD1–RD8` `VAN` | `96 / 43,803` (`0.22%`) | `204 / 394` | **`0 / 1,256`** | `0 / 0` (`0.00304`) | **`343 / 343`** (`218 / 218`, `100.0%`) | **`218 / 218` (`100.0%`)** | `34.0 / 52.0 / 139.0` |
| Exp `RD1–RD8` `ENG` | `29 / 43,803` (`0.07%`) | `83 / 1,568` | **`0 / 1,256`** | `0 / 324` (`0.02519`) | **`106 / 106`** (`90 / 90`, `100.0%`) | **`90 / 90` (`100.0%`)** | `34.5 / 52.0 / 139.0` |
| Loc `RD9–RD12` `VAN` / `ENG` | `16 / 10` (of `18,212`) | `36 / 23` (`>0.10`) | **`0 / 0`** (of `628`) | `max 0.00288 / 0.02381` | **`26/26`** (`21/21`) / **`14/14`** (`11/11`) | `17/21` / `10/11` (`100%` `fd=0`) | `31.0` / `32.0` (med) |

*Under `adv=False`:* Corridor `blocked` flips remain **`0 / 1,884`** across all three classes (`CIV` exp `174 / 174` corridor-cell flips masked across `141 / 141` steps, loc `19 / 19` across `14 / 14`; `VAN` exp `270 / 270`, loc `26 / 26`; `ENG` exp `152 / 152`, loc `9 / 9`; `100.0%` of those masked steps contain a `raw_dist == 0.0 m` cell). Across all `2 × 3 × 1,884 = 11,304` `(adv, class, corridor, step)` evaluations, `use_slope_wind` causes **`0` corridor `blocked` flips**.

### 4.2 Pre-Blocking Corridor-Step Breakdown & Bottleneck Concentration (`CIV`, `adv=True`)

- **`RD1–RD8` pre-blocking (`431` steps = `71.83 h`):** `265` (`61.5%`) `raw_dist == 0.0 m`; `6` (`1.4%`) advection-only `fd == 0.0 m`; `4` (`0.9%`) thermal w/ `fd > 0` (`RD3/4/7/8` at `14:50`, `fd = 27.8 m <= d_therm(1) = 65.1 m`, `Delta = 1.0`); `12` (`2.8%`) smoke-only (`RD3/4/7/8` at `12:50` and `14:10–14:20`, `vis = 47.7 m` at `14:10`); `144` (`33.4%`) pure `DEBRIS_POST`.
- **`RD1–RD3` deduplicated pre-blocking (`110` steps = `18.33 h`):** `80` (`72.7%`) `raw_dist == 0.0 m`; `1` (`0.9%`) advection-only `fd == 0.0 m`; `1` (`0.9%`) thermal w/ `fd > 0`; `3` (`2.7%`) smoke-only; `25` (`22.7%`) pure `DEBRIS_POST`.
- **`RD9–RD12` pre-blocking (`20` steps = `3.33 h`):** **`20 / 20` (`100.0%`)** `raw_dist == 0.0 m`.
- **Bottleneck cell concentration (unique worst cells / top-1 / top-5 share of blocked steps):** `RD1` (`72` cells, `125` blk steps): `19` unique, `24.8% / 73.6%`; `RD2` (`182` cells, `132` steps): `27` unique, `18.9% / 57.6%`; `RD3` (`98` cells, `107` steps): `25` unique, `16.8% / 55.1%`; `RD9–RD12`: `5–17` unique, top-5 covers `72.7%–100.0%`. On `RD2` (`182` cells), up to `139` cells simultaneously sit at `fd = 0.0 m` (`85` at `raw_dist = 0.0 m`).

---

## Hypothesis 5: Wind & Spatial Resolution Coarseness

Although `3,008 / 3,764` (`79.9%`) of Korea fire discs across `2025-03-25 05:00`–`2025-03-26 08:00 KST` are VIIRS `375 m` (`FIRMS-N`: `1,357`, `FIRMS-N20`: `1,651`), polar-orbiting VIIRS only overpassed during `25 Mar 12–14 KST` and `26 Mar 01–02 KST` (last disc before `RD8` at `02:58 KST`, leaving `RD8` with `0` active discs at `07:55 KST`). During **`15:00–21:00 KST`**—when `RD1–RD7` and `RD9–RD12` were recorded blocked—there were **`0` VIIRS `375 m` discs** (only `AHI 2,000 m` and a `21:00` `FIRMS-Terra 1,000 m` pass, plus residual `14:xx` `FIRMS-Aqua 1,000 m` discs).

### 5.1 Alignment & Blurring at Exact Road-Blocking Timestamps (`CIV`, `adv=True`, Governing Source)

For disc radius `r` at distance `d`, angular half-width is `theta_blur = 180°` if `d <= r` (road inside disc) else `arcsin(r / d)`. Korea DEM `dz` ambiguity samples `25` Mapzen z12 points (center + `0.5 r` and `1.0 r` rings) inside the governing disc and tests whether `min_elev < road_elev < max_elev`.

| Metric (Active Governing Source) | Camp `195` Blocked (`n=195`) | Korea Exp `RD1–RD7` at Rec (`n=912`*) | Korea Exp Blocked Cells at Rec (`n=642`) | Korea Loc `RD9–RD12` at Rec (`n=177`) | Korea Loc Blocked Cells at Rec (`n=112`) |
|---|---:|---:|---:|---:|---:|
| `fire_radius_m` mix (`187.5 / 375 / 1000 / 2000`) | `195 / 0 / 0 / 0` (`100%` `187.5 m`) | `0 / 0 / 282 / 630` (**`69.1%` `2 km`**) | `0 / 0 / 202 / 440` (`68.5%` `2 km`) | `0 / 0 / 0 / 177` (**`100%` `2 km`**) | `0 / 0 / 0 / 112` (**`100%` `2 km`**) |
| Road inside disc (`d <= r`) | `0` (`0.0%`)† | `132` (`14.5%`) | `132` (`20.6%`) | **`75` (`42.4%`)** | **`75` (`67.0%`)** |
| Within `2 r` (`theta_blur >= 30°`) | `0` (`0.0%`) | `387` (`42.4%`) | — | **`144` (`81.4%`)** | — |
| `theta_blur` med / p75 / p95 (`deg`) | `9.5° / 13.9° / 18.3°` | `23.3° / 46.6° / 180.0°` | — | `62.2° / 180.0° / 180.0°` | — |
| Disc blur flips `cos_act` sign | `8` (`4.1%`) | `280` (`30.7%`) | `240` (`37.4%`) | **`85` (`48.0%`)** | **`84` (`75.0%`)** |
| Disc DEM relief span med / max (`m`) | N/A (no DEM) | `211.0 / 600.0` | — | **`395.0 / 573.0`** | — |
| `dz` sign ambiguous inside disc | N/A | **`660` (`72.4%`)** | **`491` (`76.5%`)** | **`101` (`57.1%`)** | **`84` (`75.0%`)** |
| `dz <= 0` yet disc has pixel `< road_elev` | N/A | `363` (`39.8%`) | — | `68` (`38.4%`) | — |
| `cos_act > 0` / `dz > 0` / **both** | `152 (77.9%)` / N/A / N/A | `541 / 307 / 220` (`24.1%`) | `343 / 218 / 157` (`24.5%`) | `130 / 33 / 16` (**`9.0%`**) | `65 / 33 / 16` (`14.3%`) |
| Wind station dist med / max (`km`) | `15.63 / 29.64` (`39.754, -121.419`) | `11.65 / 20.91` | — | `6.01 / 12.24` (`100%` stn `277`) | — |
| Hourly `|Δwd|` med / p95 (`deg`) | `4.0° / 22.0°` | `20.0° / 20.0°` | — | `20.0° / 20.0°` | — |
| `±30°` / `±1 h` flips `cos_act` sign | `36 (18.5%)` / `6 (3.1%)` | `165 (18.1%)` / `64 (7.0%)` | — | `23 (13.0%)` / `16 (9.0%)` | — |
| `±30°` / `±1 h` flips `eff_wind` `Delta` bin | **`69 (35.4%)` / `49 (25.1%)`** | `181 (19.8%)` / `123 (13.5%)` | — | **`120 (67.8%)` / `124 (70.1%)`** | — |

*\*`RD8` (`07:55 KST`, `98` cells) has `n_active = 0`, so `1,010 - 98 = 912`. At `RD1–RD8` onset (`n = 1,010`), `558` (`55.2%`) are `1,000 m` MODIS, `404` (`40.0%`) `2,000 m` AHI, and `48` (`4.8%`) `375 m` VIIRS; at `RD9–RD12` onset (`n = 177`), `177 / 177` (`100%`) are `2,000 m` AHI (`63` inside disc, `79` `cos` sign blur, `93` `dz` ambiguous, `26` both positive). †Enforced by the `500 m` holdout.*

**Hourly wind speed bias & station assignment:**
- **Korea sustained vs peak gusts (`kma_asos_hourly.json`, `25 Mar 06:00`–`26 Mar 08:00 KST`):** `102` valid hourly sustained `ws` readings have median **`2.15 m/s`** (p75 `4.17`, p95 `8.69`, max `12.2 m/s`), whereas the `32` reported hourly peak gusts (`gst_ws >= 0`) have median **`14.0 m/s`** (p75 `19.0`, p95 `25.0`, max `25.0 m/s`).
- **Missing `Cheongsong 276` & station rounding (`scripts/run_exp6_pass4_v2.py:888-893`):** `Cheongsong 276` dropped out `21:00–02:00 KST` (`21 / 27` hours present) and sits between the two road-graph boxes using `0.25°`-rounded station coordinates, receiving **`0 / 912`** expressway and **`0 / 177`** local cell assignments at recorded blocking times. All `RD9–RD12` cells were assigned to **Yeongdeok 277**, which reported `ws = 3.4 m/s` (`gst = 12.0 m/s`) at `18:00 KST` and `4.8 m/s` (`gst = 12.0 m/s`) at `19:00 KST` while inland **Cheongsong 276** reported `ws = 8.7 m/s` (`gst = 19.0 m/s`) at `18:00` and `8.5 m/s` (`gst = 25.0 m/s`) at `19:00 KST`. Because `3.4 m/s <= 4.5 m/s` falls in the Light bin, `124 / 177` (`70.1%`) of `RD9–RD12` cells flip Campbell–Butler wind bins under a `±1 h` shift.
- **Camp Fire single-point wind (`rlf_camp_2018.json`):** Single grid point at `(39.754, -121.419, elev 668 m)`, median `15.63 km` from the `195` blocked road locations, peaking at `8.77 m/s` (never entering the `> 8.9 m/s` High wind bin). Because median wind sits at `6.03 m/s` (`n = 195`), `eff_wind` hovers right around the `4.5 m/s` bin edge (`69 / 195 = 35.4%` flip bins under `±30°`, `49 / 195 = 25.1%` under `±1 h`).

---

## Engineering Classification & Single Cleanest Fix (Not Implemented)

### 1. Root-Cause Classification

| Category | Verdict | Evidence |
|---|---|---|
| **Model-coupling issue** | **PRIMARY on Camp Fire; secondary on Korea** | `use_directional_advection` consumes the same `wind_mps` and `cos_w` over `tau_res = 3,600 s` *before* `Delta` is evaluated, collapsing `43.9%` of Camp blocked hits to `fd = 0.0 m`, injecting `adv_reach_impact` into `DEBRIS_POST` (`75.6%` of Camp blocked hits), and staying active when `use_slope_wind=False` (confounding the ablation). Secondary defects: `conv_reach = 2.5 * L_f` is dead inside `max(..., ssd_eff)` (`0` binding); `eff_slope` zeroes `dz < 0` pairs (`66.4%`) while taking `99.2%` of `>30%` triggers from undirected `road_slope_pct`; `q_eff` scales `q_rad` without ever crossing `Q_crit` independently of `ssd_eff`. |
| **Missing-data issue** | **CO-PRIMARY on Camp Fire; minor on Korea** | No cached DEM exists for Camp Fire (`eff_slope = 0.0%` on `100%`), and the single wind record caps at `8.77 m/s`, restricting `Delta` to `{1.0, 2.0}`. Korea has full DEM coverage (`0` misses), though `Cheongsong 276` is missing `21:00–02:00 KST` and peak gusts (`gst_ws`) are unused. |
| **Benchmark-resolution issue** | **PRIMARY on Korea; contributing on Camp Fire** | Korea's afternoon run (`15:00–21:00 KST`) has `0` VIIRS `375 m` passes—`100%` of `RD9–RD12` and `69.1%` of `RD1–RD7` active evaluations use `2,000 m`-radius AHI discs that jump `5–27` cells straight to `raw_dist = 0.0 m` in one 10-min tick and span `211–395 m` of DEM relief. `min_k` corridor aggregation masks `100.0%` of surviving cell flips (`0 / 1,884` flips even when `adv=False`). On Camp Fire, the `500 m / ±60 min` holdout forces `raw_dist >= 314.6 m`, preventing *any* `Delta <= 2` block without advection. |

### 2. Single Cleanest Fix (and Evaluation Prerequisite)

Do **not** delete `use_slope_wind` or tune `Delta` constants against these two fires—the null result is a masking/observability artifact, and `src/pass4.py` remains frozen under `PROTOCOL_EXP6_PASS4_V2.md`. Under a future protocol addendum (`Exp 6 v3` / `Exp 7`):

- **Single cleanest model-side fix (`src/pass4.py`):** **Decouple front-arrival advection out of `evaluate_pass4_point` into the upstream arrival-time/perimeter layer** (so `wind_mps` is never applied once to `3,600 s` `adv_reach` and a second time to `Delta`), **and restrict `DEBRIS_POST` burnover impact (`src/pass4.py:731`) to observed/unadvected physical contact (`dist - f_rad <= debris_impact_margin_m`)** rather than `adv_reach_impact`. In the same decoupled contract, when `PASS-4` is invoked without an external propagated perimeter (as in raw-sighting Camp Fire replay), run an explicit upstream spread-rate/perimeter step (e.g., `R-a` / Eikonal) once before calling `PASS-4` strictly as a local standoff evaluator. *(Minor cleanup alongside it: drop or mark label-only the dead `conv_reach` term in `d_therm`.)*
- **Non-negotiable evaluation prerequisite (proved by the 2×2 factorial):** No edit inside `src/pass4.py` alone can make `use_slope_wind` move Korea's `71.83 h` expressway metric or Camp Fire's `adv=False` `75` vs `75` score under the current inputs. Before claiming positive or negative skill for `use_slope_wind`, re-evaluate under a frozen addendum with (1) a real Camp Fire DEM (e.g., USGS 3DEP) and exact-coordinate gust-aware winds, (2) sub-`500 m` fire perimeters/observations (not `2,000 m` AHI discs, which cannot resolve a `120–1,200 m` standoff band or a single-centroid `dz` sign), and (3) **segment-level** (not corridor-`min_k`) blocking metrics alongside corridor TCP metrics.

---

## Reproducibility Command

```bash
python3 scripts/diagnose_slope_wind_pass4.py --out-json /tmp/slope_wind_diag.json
```

Run time on this machine (`/Users/jp/miniforge3/bin/python3`, `numpy 2.5.0`): `27.16 s`, `7,764 / 7,764` mirror checks passed (`max_p_err = 0.00e+00`), and exact match on all reference ablation counts in `results_exp6/exp6_pass4_v2_results.json`.
