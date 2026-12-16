# Experiment 6 Frozen Protocol Addendum: PASS-4 v3 (Decoupled Upstream Propagation, Unadvected Debris & Input/Resolution Upgrade)

**Branch:** `exp6-pass4-and-certbind`  
**Parent Protocols:** `results_exp6/PROTOCOL_EXP6.md`, `results_exp6/PROTOCOL_EXP6_PASS4_V2.md`  
**Motivating Diagnostic:** `results_exp6/SLOPE_WIND_ROOT_CAUSE_ANALYSIS.md` (commit `1d709b3`)  
**Status:** FROZEN PRIOR TO PASS-4 v3 IMPLEMENTATION AND BENCHMARK EXECUTION  
**Scope Rule:** All reported numbers are strictly **model output in retrospective replay scenarios** on public or read-only reconstructed inputs. No claim of real-world outcomes, "lives saved", "first", or "independently verified" is permitted.

---

## 1. Purpose, Backward Compatibility & Surgical Scope

`SLOPE_WIND_ROOT_CAUSE_ANALYSIS.md` showed that PASS-4 v2's near-null `use_slope_wind=False` ablation (`180` vs `179` Camp Fire `CIV` blocked hits; `71.83 h` vs `71.83 h` Korea `CIV` expressway pre-blocking false-block hours; `0 / 11,304` corridor `blocked` flips) was a compound **model-coupling + missing-data + benchmark-resolution** artifact—not evidence against slope-wind physics.

This addendum freezes **PASS-4 v3** under a strictly surgical three-fix scope:

1. **Fix 1 — Decouple front-arrival advection out of PASS-4:** Remove `adv_reach`, `use_directional_advection`, and `advect_horizon_s` from `PASS4V3Config` and `evaluate_pass4_v3_point`. `evaluate_pass4_v3_point` acts strictly as a **local standoff evaluator** against a pre-supplied `UpstreamFront` geometry so it never advances a fire front or applies `wind_mps` to front distance. When evaluating raw-sighting replays without an external perimeter, run the standalone `propagate_fire_front_upstream` step once **before** calling `evaluate_pass4_v3_point`.
2. **Fix 2 — Unadvected `DEBRIS_POST` & removal of dead `conv_reach`:**
   - Trigger `DEBRIS_POST` (and `p_debris < 1.0`) strictly on **unadvected physical fire contact** (`dist_raw - rad_raw <= debris_impact_margin_m`), never on upstream-advected reach.
   - Remove the mathematically dead `conv_reach = 2.5 * L_f` term from `d_therm` (and omit `CONV_REACH_MULT` / `CONVECTIVE_ATTACH_LF_MULT` from `evaluate_pass4_v3_point`). In `sources/butler_2014_safety_zones.pdf` (p. 2) and `sources/campbell_2022_ssde_fire.pdf` (Table 1, p. 3), Campbell–Butler $\Delta \in [0.8, 10.0]$ already integrates convective and radiative slope-wind enlargement; in v2 `conv_reach` never bound (`max conv_eff / ssd_eff = 0.2505` under `extreme`, `0` binding instances). Retain `eff_slope > 30.0%` or `max_delta >= 3.0` strictly as the diagnostic `HEAT_CONV` vs `HEAT_RAD` mechanism label on thermal blocks.
3. **Fix 3 — Upgraded benchmark inputs, segment-level scoring & sub-500 m 2×2 ablation:**
   - **Korea (`RD1–RD12`):** Replace v2's `0.25°`-rounded KMA ASOS station coordinates with exact official KMA coordinates so inland **Cheongsong 276** is assigned where closest, and evaluate both sustained hourly wind (`ws`) and prior-hour peak gusts (`gst_ws`, falling back to `ws` when `gst_ws < 0`).
   - **Camp Fire 2018:** Load the real offline cached DEM `/Users/jp/Desktop/wfg-software-max/cache/F1-Da/dem/camp_2018_dem.npz` (Copernicus DEM GLO-30 decimated 3× to `1/1200°` ≈ `90 m`, tile `N39_00_W122_00`) and compare against v2's flat-terrain fallback. Because cached `rlf_camp_2018.json` contains only single-point hourly `wind_speed_10m` and `wind_direction_10m` (no gust series), no Camp Fire gusts are fabricated.
   - **Metrics & observability:** Report **both** segment-level (individual road cell) and corridor-TCP metrics on Korea, plus a clean 2×2 ablation (`use_slope_wind` True vs False) on sub-500 m fire observations (`187.5 m` Camp Fire `FIRE_ARRIVAL` sightings and `375 m` Korea VIIRS `r_m <= 500 m` discs) where the `120–1,200 m` standoff band is observable.

**Backward Compatibility & Non-Tuning Guard:**
- Frozen files `src/pass4.py`, `src/pass4_memory.py`, `scripts/run_exp6_pass4_v2.py`, `tests/test_pass4_v2.py`, `results_exp6/PROTOCOL_EXP6_PASS4_V2.md`, and `results_exp6/exp6_pass4_v2_results.json` MUST NOT be modified. All v3 logic lives in new module `src/pass4_v3.py`, returning the existing `PASS4Evaluation` dataclass and reusing `evaluate_corridor_tcp` and `HazardMemory` directly.
- All other v2 physical and probabilistic constants (`q_eff`, `tau_res = 3600.0 s`, `phi_burn`, `DEBRIS_CLEARANCE_S = 10800.0 s`, `DEBRIS_IMPACT_MARGIN_M = 30.0 m`, `gaussian_puff_visibility_m`, `UNKNOWN_UNOBSERVED`, `UNCONFIRMED_CLEARANCE_P_CAP`) remain unchanged from `PROTOCOL_EXP6_PASS4_V2.md` with zero tuning on test fires.

**Mandatory Terminology:** Use `"blocked"` (never `"closed"` or `"cut off"`, except verbatim raw CSV schema labels like `"ROAD_CLOSED"`), `"time interval"` (not `"window"`), `"leave-by"`, `"safety buffer"`, `"burned area"`, and `"human review"`.

---

## 2. Exact Mathematical Specification

### 2.1 Standalone Upstream Front Propagation (`propagate_fire_front_upstream`)

Given raw fire observations `{ (x_{f,i}, t_{f,i}, r_i, z_{f,i}) }` (default `r_i = 187.5 m` if omitted) and evaluation timestamp `t_eval_s`:

1. **Strict causality:** Retain only observations with `t_{f,i} <= t_eval_s`. Let age $\tau_i = t_{\text{eval}} - t_{f,i} \ge 0$. If none exist, return an empty `UpstreamFront` (so `evaluate_pass4_v3_point` returns `UNKNOWN_UNOBSERVED` / `TELEMETRY_GAP`).
2. **Effective propagation elapsed time:**
   $$\Delta t_i = \begin{cases} \min(\tau_i,\, \tau_{\text{res}},\, \tau_{\text{adv}}), & \text{if } \text{use\_burnout} = \text{True}, \\ \min(\tau_i,\, \tau_{\text{adv}}), & \text{if } \text{use\_burnout} = \text{False}, \end{cases}$$
   with frozen $\tau_{\text{res}} = 3600.0\text{ s}$ and $\tau_{\text{adv}} = 5400.0\text{ s}$ (so extinguished observations do not continue expanding after $\tau_{\text{res}}$).
3. **Propagated ellipse geometry** `(centers_xy, semi_major_m, semi_minor_m, axis_unit_xy)` paired with preserved raw unadvected `(raw_fire_xy, raw_fire_t_s, raw_fire_radius_m, raw_fire_elev_m)`:
   - **`mode = "none"` (`v3_local`):** Zero upstream propagation. $\mathbf{c}_i = \mathbf{x}_{f,i}$, $a_i = b_i = r_i$, $\hat{\mathbf{u}}_i = (1, 0)$. Zero wind used.
   - **`mode = "isotropic"` (`v3_upstream_iso`):** Wind-free isotropic expansion at frozen $v_{\text{iso}} = 0.40\text{ m/s}$ (`MIN_HEAD_SPREAD_MPS`, `UNSOURCED` — inherited from v2). $\mathbf{c}_i = \mathbf{x}_{f,i}$, $a_i = b_i = r_i + v_{\text{iso}} \Delta t_i$, $\hat{\mathbf{u}}_i = (1, 0)$. **Strictly zero wind double-counting** with Campbell–Butler $\Delta$.
   - **`mode = "wind_ellipse"` (`v3_upstream_wind`):** Explicit decoupled Cruz & Alexander (2019) 10%-wind ellipse (`WIND_SPREAD_RULE_FRAC = 0.10` `SOURCED`; `FLANK_SPREAD_RATIO = 0.35`, `BACK_SPREAD_RATIO = 0.15`, `MIN_HEAD_SPREAD_MPS = 0.40 m/s` `UNSOURCED` — all inherited from v2):
     $$v_{\text{head}} = \max(0.40,\; 0.10 \cdot U_{10,\text{up}}), \qquad v_{\text{flank}} = 0.35\, v_{\text{head}}, \qquad v_{\text{back}} = 0.15\, v_{\text{head}},$$
     $$\mathbf{c}_i = \mathbf{x}_{f,i} + \tfrac{1}{2}(v_{\text{head}} - v_{\text{back}}) \Delta t_i\, \hat{\mathbf{u}}_{\text{up}}, \qquad a_i = r_i + \tfrac{1}{2}(v_{\text{head}} + v_{\text{back}}) \Delta t_i, \qquad b_i = r_i + v_{\text{flank}} \Delta t_i,$$
     where $\hat{\mathbf{u}}_{\text{up}}$ is the downwind unit vector from `wind_from_deg`. Note explicitly: when `wind_ellipse` is paired with `evaluate_pass4_v3_point` on the same benchmark, ambient wind enters two architecturally separate modules (upstream front position and local standoff $\Delta$); `v3_local` and `v3_upstream_iso` provide strictly wind-free front-propagation baselines.
   - *(Note: `wind_ellipse` is a true filled ellipse shifted downwind rather than v2's angular-cosine radial-reach approximation `dist - r - dir_speed * dt`.)*

### 2.2 Exact Point-to-Filled-Ellipse Distance & Local Standoff (`evaluate_pass4_v3_point`)

For road point $\mathbf{x} = (x, y)$ and active propagated ellipse $i$ ($(\mathbf{c}_i, a_i, b_i, \hat{\mathbf{u}}_i)$ with $a_i \ge b_i \ge 0$):
- Project $\mathbf{x} - \mathbf{c}_i$ into ellipse-aligned coordinates $(p, q)$ where $p = (\mathbf{x} - \mathbf{c}_i) \cdot \hat{\mathbf{u}}_i$ and $q = - (x - c_{i,x}) \hat{u}_{i,y} + (y - c_{i,y}) \hat{u}_{i,x}$.
- If $|a_i - b_i| \le 10^{-9}\text{ m}$ (circles, including `"none"` and `"isotropic"`): $d_{\text{front},i} = \max(0.0, \sqrt{p^2 + q^2} - a_i)$, and outward unit vector matches $(\mathbf{x} - \mathbf{c}_i) / \max(10^{-9}, \|\mathbf{x} - \mathbf{c}_i\|)$.
- Otherwise, if $a_i > 0$, $b_i > 0$, and $(p / a_i)^2 + (q / b_i)^2 \le 1.0$: $d_{\text{front},i} = 0.0$ (road lies inside the propagated front).
- Otherwise (strictly outside): map to first quadrant $(e_0, e_1) = (a_i, b_i)$, $(y_0, y_1) = (|p|, |q|)$ and solve Eberly's strictly convex secular equation
  $$g(s) = \left(\frac{e_0 y_0}{s + e_0^2}\right)^2 + \left(\frac{e_1 y_1}{s + e_1^2}\right)^2 - 1 = 0$$
  using safeguarded Newton–Raphson on $[s_{\text{lo}}, s_{\text{hi}}]$ (with bisection fallback when $y_0 = 0$ or $y_1 = 0$, tolerance $10^{-12}$, max 60 iterations) to obtain exact closest point $(x_0^*, x_1^*)$, restore signs to world coordinates $\mathbf{x}_i^*$, set $d_{\text{front},i} = \|\mathbf{x} - \mathbf{x}_i^*\|_2$, and compute local outward unit normal $\hat{\mathbf{n}}_i = (\mathbf{x} - \mathbf{x}_i^*) / d_{\text{front},i}$ (falling back to $(\mathbf{x} - \mathbf{x}_{f,i}) / \max(1.0, \|\mathbf{x} - \mathbf{x}_{f,i}\|)$ when $d_{\text{front},i} = 0$).

Inside `evaluate_pass4_v3_point`:
- **Thermal standoff (Fix 2 — `conv_reach` removed):**
  - Local wind alignment: $\cos\theta_{w,i} = \hat{\mathbf{n}}_i \cdot \hat{\mathbf{u}}_{\text{local}}$, $U_{\text{eff},i} = U_{10,\text{local}} \cdot \max(0.0, \cos\theta_{w,i})$.
  - Local slope alignment (unchanged from v2): when `road_elev_m` and `raw_fire_elev_m` are provided, `dz = road_elev_m - raw_fire_elev_m`, `path_slope = 100 * dz / max(dist_raw, 30.0)` for `dz > 0`, `eff_slope = max(road_slope_pct, path_slope)` for `dz >= 0` else `0.0`; when elevation is absent, `eff_slope = max(0.0, road_slope_pct)` for `cos_w > 0` else `0.0`.
  - $\Delta_i = \text{campbell\_butler\_delta\_vec}(\text{eff\_slope}_i, U_{\text{eff},i}, \text{burn\_condition})$ when `use_slope_wind=True`, else `1.0`.
  - $\text{SSD}_{\text{eff},i} = 8.0 \cdot \text{VH} \cdot \Delta_i \cdot \sqrt{\phi_{\text{burn}}(\tau_i)}$ and $d_{\text{impinge},i} = 2.0\, L_{f,i}$.
  - Thermal separation distance (no `conv_reach` branch):
    $$d_{\text{therm},i}(c) = \max\!\left(d_{\text{impinge},i},\; \text{SSD}_{\text{eff},i} \cdot m_{\text{SSD}}(c)\right).$$
  - Diagnostic mechanism label on `hard_thermal_block` (`z_therm[worst_i] <= 0`): `HEAT_CONV` if `eff_slope[worst_i] > 30.0` or `max_delta >= 3.0`, else `HEAT_RAD` (label-only; does not change `d_therm` or `p_thermal`).
  - `q_rad_act`, `q_eff_act`, `z_ssd`, `z_flux`, `p_thermal`, and the class-independent `CIV` reference `latest_impact_t` clock match v2 identically (with `d_therm_ref` also omitting `conv_reach`).
- **Smoke visibility:** Anchored on raw active source coordinates `raw_fire_xy` and `raw_fire_radius_m` (identical to v2, avoiding double-shifting smoke plumes).
- **Post-front debris (Fix 2 — strictly unadvected):**
  When `use_burnout=True`, compute raw edge distance $d_{\text{raw},i} = \|\mathbf{x} - \mathbf{x}_{f,i}\|_2$ and raw radius $r_i = \text{raw\_fire\_radius\_m}_i$ across all causal observations ($\tau_i \ge 0$):
  $$\text{burned\_here}_i \iff \left(d_{\text{raw},i} - r_i\right) \le \text{debris\_impact\_margin\_m} \quad (30.0\text{ m}).$$
  Upstream ellipse expansion NEVER sets `burned_here_i`. Remaining `p_debris` linear ramp (`CIV (0.15, 0.45)`, `VAN (0.55, 0.90)`, `ENG (0.75, 0.95)`) and `DEBRIS_POST` status rules are identical to v2.
- **Telemetry guard & timestamp validation:** If `not telemetry_alive`, `telemetry_last_update_s` stale (`> 1800.0 s`), or `front.n_sources == 0`, return `UNKNOWN_UNOBSERVED` (`TELEMETRY_GAP`, `blocked=True`, `requires_human_review=True`, `p_passable=0.25`). Non-causal `telemetry_last_update_s > t_eval_s` or any `raw_fire_t_s > t_eval_s` or mismatched `front.t_eval_s != t_eval_s` raises `ValueError`.
- **Optional raw convenience wrapper:** `evaluate_pass4_v3_from_observations(...)` is permitted solely for callers wanting to chain `propagate_fire_front_upstream` -> `evaluate_pass4_v3_point` explicitly, keeping both layers separate and passing `upstream_wind_mps` / `local_wind_mps` independently.

---

## 3. Upgraded Benchmark Inputs & Provenance

### 3.1 Korea Exact KMA ASOS Station Coordinates & Gust Handling

Replaces v2's `0.25°`-rounded lookup (`scripts/run_exp6_pass4_v2.py:888-893`):

| KMA Station ID | Name | Legacy v2 (`lon, lat`) | Exact v3 KMA ASOS (`lon, lat`) | Notes |
|---:|---|---|---|---|
| `136` | Andong (안동) | `(128.75, 36.50)` | `(128.70733, 36.57293)` | Complete `120/120` rows |
| `276` | Cheongsong (청송군공동협력기상관측소) | `(129.00, 36.50)` | `(129.04010, 36.43510)` | Drops out `2025-03-25 21:00`–`2025-03-26 02:00 KST` (`114/120` rows); live nearest-station fallback used during outage |
| `277` | Yeongdeok (영덕) | `(129.25, 36.50)` | `(129.40926, 36.53337)` | Complete `120/120` rows (old rounded coord was ~14 km too far west) |
| `278` | Uiseong (의성) | `(128.75, 36.25)` | `(128.68864, 36.35610)` | Complete `120/120` rows |

- **Source:** `/Users/jp/wildfireguardian-forecast/research/kcf-gust/work/kma_asos_hourly.json` (read-only).
- **Wind modes:**
  - `sustained`: `ws` (m/s), `wd_deg = (wd * 10.0) % 360.0` (rows with `ws < 0` or `wd < 0` skipped).
  - `gust`: if `gst_ws >= 0`, use `gst_ws` and `(gst_wd * 10.0) % 360.0` (falling back to `wd_deg` if `gst_wd < 0`); if `gst_ws < 0` (missing), fall back to `ws` and `wd_deg`. Strictly causal: queries latest hourly stamp `tm <= floor_hour(dt_kst)`; KMA `gst_tm` records the peak gust time within `(tm - 1 h, tm]`, so `gst_tm <= tm <= dt_kst`.
  - When combining `v3_upstream_wind` with `gust`, pass **sustained** `(ws, wd)` to `propagate_fire_front_upstream` (matching Cruz & Alexander 2019 sustained 10-m open-wind calibration) and **gust** `(gst_ws, gst_wd)` to `evaluate_pass4_v3_point` (also reporting one `gust_both` sensitivity row).
  - Also report a legacy `0.25°` vs exact KMA station-assignment delta table.

### 3.2 Camp Fire 2018 Offline Copernicus DEM

- **Source:** `/Users/jp/Desktop/wfg-software-max/cache/F1-Da/dem/camp_2018_dem.npz` (metadata `dem_fetch.json`: Copernicus DEM GLO-30 on AWS open data, tile `N39_00_W122_00`, decimated 3× to `step = 1/1200°` ≈ `90 m`, shape `600 × 823` float32, `lon0 = -121.90833333333335`, `lat1 = 39.998333333333335`, `0.29%` NaN outside observation bbox).
- **Sampling:** Fractional grid coordinates `c = (lon - lon0) / step`, `r = (lat1 - lat) / step`. Bilinear interpolation over the enclosing `2 × 2` patch when all 4 corners are finite (fallback to nearest finite corner; fallback to `None` / `0.0%` only if out of bounds or all-NaN, logged in miss counter). Local `road_slope_pct` via central finite difference over `±step` (~180 m span), capped at `120.0%`.
- **Wind:** Cached `/Users/jp/Desktop/wfg-software-max/cache/F-b/wind/rlf_camp_2018.json` is a single grid point at `(39.754, -121.419, elev 668 m)` containing only `wind_speed_10m` (max `8.77 m/s`) and `wind_direction_10m` (no `wind_gusts_10m`). No Camp Fire gust series is fabricated; this limitation is reported explicitly.
- **Comparison:** Evaluate both `dem = "copernicus"` and `dem = "flat"` (`road_elev_m = None`, `fire_elev_m = None`, `road_slope_pct = 0.0`).

---

## 4. Benchmark Evaluation Matrix (`scripts/run_exp6_pass4_v3.py`)

1. **Camp Fire 2018 (`kcf-camp`, `195` blocked / `23` passable + `23` burnovers, `943` site-hours):**
   - **Primary (strict `500 m / ±60 min` holdout, `784` `FIRE_ARRIVAL` inputs):** Full factorial `upstream_mode in ("none", "isotropic", "wind_ellipse")` × `use_slope_wind in (True, False)` × `dem in ("copernicus", "flat")`. Compare against frozen `M0`, `MR`, and `PASS-4 v2` (`results_exp6/exp6_pass4_v2_results.json`). Also report `DEBRIS_POST` counts on `195` blocked and `943` site-hours, and metrics inside the `120–1,200 m` standoff band (`0 < min_front_dist_m <= 1200.0`).
   - **Close-range sensitivities (clearly labeled as sensitivities, NOT primary scores):**
     - `100 m / ±60 min` holdout (per-row exclusion of `FIRE_ARRIVAL` within `100 m` and `±60 min`),
     - `distinct_source_50m` holdout (per-row causal `FIRE_ARRIVAL` with `source != scored_source` and `dist > 50 m`),
     across `upstream_mode in ("none", "isotropic", "wind_ellipse")` × `use_slope_wind in (True, False)` under `dem = "copernicus"`, so the `120–1,200 m` standoff band is evaluated without v2's `314.6 m` minimum raw-distance floor.
2. **March 2025 Korea (`RD1–RD12`, `157` 10-min steps `2025-03-25 06:00`–`2025-03-26 08:00 KST`, `386` unique cells):**
   - **Full disc set (`5,138` discs):** Exact KMA coords, `upstream_mode in ("none", "isotropic", "wind_ellipse")` × `use_slope_wind in (True, False)` × `wind_mode in ("sustained", "gust")` (plus `v3_upstream_wind` `gust_both` sensitivity and `legacy_025` `sustained` comparison).
   - **Corridor-TCP metrics:** `RD1–RD12` detections (`/12`, expressway `/8`, local `/4`, tight local `[-120, +30] min` `/4`), expressway pre-blocking false-block hours (`all8` and deduplicated `RD1–RD3`), buffered (30 min) and unbuffered hourly Brier / balanced Brier, per-road onset errors.
   - **Segment-level metrics:** Unique cell-steps blocked (`/60,602` total; `/43,803` expressway; `/18,212` local; `9` overlap cells), pre-blocking blocked cell-hours (expressway & local), mean/median fraction of corridor cells blocked at recorded blocking time, `DEBRIS_POST` cell-steps, cell-level `hard_thermal_block` and net `blocked` flips (`sw=T` vs `sw=F`) overall and inside the `120–1,200 m` standoff band (`0 < min_front_dist_m <= 1200.0`), and exact KMA station-assignment counts (`136`, `276`, `277`, `278`).
3. **Korea Sub-500 m VIIRS-Only 2×2 Ablation (`r_m <= 500 m`, all `375 m` detections):**
   - Filter `fire_discs.json` strictly to `r_m <= 500.0` (`4,270` discs total; active during `25 Mar 12–14 KST` and `26 Mar 01–02 KST`; `0` discs during `15:00–21:00 KST`, noted explicitly).
   - Evaluate `386` unique road cells across the `157` 10-min steps (reporting segment-level metrics over ticks with `n_active_viirs > 0`) for `upstream_mode in ("none", "isotropic", "wind_ellipse")` × `wind_mode in ("sustained", "gust")` × `use_slope_wind in (True, False)`. Report active cell-steps, standoff-band cell-steps (`0 < min_front_dist_m <= 1200.0`), `hard_thermal_block` flips, net `blocked` flips (`CIV`/`VAN`/`ENG`), and `|Δp_passable| > 0.10` counts.
4. **Sustained Blackout Smoke Check (`HazardMemory`) & Determinism:**
   - Run `HazardMemory` over Camp Fire (`218` sites, 10-min ticks `07:30–16:00 PST`, anchor `09:00 PST`) and Korea (`386` cells, 10-min ticks `14:00–02:00 KST`, anchor `19:00 KST`) for `30 / 60 / 120 min` Mode 1 total feed drop and Mode 2 frozen buffer aging under `v3_upstream_wind` (`CIV`/`VAN`/`ENG`), verifying `0.0%` silent false-OPEN rate and `0` burnout-cap violations.
   - Verify SHA-256 bit-exact determinism across two independent evaluations of Camp Fire `v3_upstream_wind` (`218 × 3`).

---

## 5. Frozen Pass/Fail Criteria

| Criterion | Metric & Frozen Threshold |
|---|---|
| **`V3-1` (Decoupling & Invariants)** | AST check confirms `evaluate_pass4_v3_point` and `PASS4V3Config` contain zero `adv_reach`, `use_directional_advection`, `advect_horizon_s`, `conv_reach`, `CONV_REACH_MULT`, or `CONVECTIVE_ATTACH_LF_MULT`; fixed-`UpstreamFront` single-source `min_front_dist_m` is bit-identical across `wind_mps = 0` vs `25 m/s`; `0` advection-only `DEBRIS_POST` / `p_debris < 1.0` triggers; `d_therm` equals `max(2.0 * L_f, ssd_eff * m_SSD)` within `1e-12`; `0` vehicle-class monotonicity violations (`CIV <= VAN <= ENG`); `0` causality leaks; empty/future-only/dead/stale -> `UNKNOWN_UNOBSERVED`. |
| **`V3-2` (Camp Fire Replay — Copernicus DEM)** | `0` DEM misses across `218` placed, `784` strict fire, and `23` burnover points. On strict `500 m / ±60 min` holdout under `v3_upstream_wind` (`dem=copernicus`): `CIV` sensitivity `>= 0.75`, `ENG` specificity `>= 0.50`, class-matched specificity `>= 0.55`, class-matched false-block hours `< MR` (`856`), class-matched Brier `< MR` (`0.21560`), AND balanced Brier `< MR` (`0.54236`). (`v3_local` and `v3_upstream_iso` reported alongside.) |
| **`V3-3` (Korea `RD1–RD12` Replay — Exact KMA)** | Exact KMA lookup assigns Cheongsong `276` to `> 0` expressway AND `> 0` local corridor cells (fixing v2's `0`). For `v3_local` and `v3_upstream_wind` (`sustained`, `CIV`): `>= 10/12` detected, `>= 3/4` tight local `RD9–RD12` in `[-120, +30] min`, `>= 50%` expressway (`RD1–RD8`) pre-blocking false-block-hour reduction vs frozen `MEASURED` (`113.50 h`, i.e., `<= 56.75 h`), AND buffered Brier `< MEASURED` (`0.65909`). *(Sub-checks reported individually; any miss recorded verbatim as `FAIL`.)* |
| **`V3-4` (Sub-500 m Slope-Wind Observability)** | Across every 2×2 pair (`use_slope_wind=True` vs `False`, fixed `UpstreamFront`, `burn_condition="extreme"`), `0` downward `blocked` flips (`True -> False`), AND strictly `>= 1` observable net `blocked` flip (`CIV`, `VAN`, or `ENG`) on BOTH Camp Fire (Copernicus DEM, `187.5 m` sightings) AND Korea VIIRS-only (`r_m <= 500 m`, `375 m` discs). *(Tests observability, not tuned accuracy; all metric shifts are reported honestly.)* |
| **`V3-5` (Compatibility, Outages & Determinism)** | `src/pass4.py` and `src/pass4_memory.py` unmodified; `100%` of `pytest` passes (`67` baseline + `23` `test_pass4_v2.py` + `test_exp6_part1_and_v.py` + `test_pass4_v3.py`); `0.0%` silent false-OPEN rate and `0` burnout-cap violations on the `30 / 60 / 120 min` sustained blackout smoke check (`HazardMemory`); bit-exact deterministic SHA-256 across repeated replays (`0` diffs). |

**Failure Policy:** Any criterion failing its frozen threshold is recorded verbatim as **`FAIL`** in `results_exp6/EXP6_PASS4_V3_SUMMARY.md` and `context/IDEAS_AND_TRIALS.md`. No physical parameter or threshold may be tuned after executing `scripts/run_exp6_pass4_v3.py`.
