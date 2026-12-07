# Experiment IV: Three-Biome Reconstructed-Timing Simulation (2023 Lahaina, Maui) and Warming-Scenario Sensitivity Test

**Scope:** Tiers 0, 1, and 2 (Coupled Assisted Evacuation, Forest/Firebreak Corridor Defense, Police Contraflow / Priority-Lane Traffic Control, Abort-Safe Point-of-No-Return Certification, and Closed-Loop Online Telemetry Replanning) evaluated **in simulated scenarios** built on 100% public data and reconstructed fire timing. Part B is a **warming-scenario sensitivity test** using fixed spread multipliers (`1.20` and `1.425` central, with low/high bounds) taken from published papers — no climate model output is used.
**Environment:** Apple Silicon macOS (15 cores, 24 GB RAM), Python `3.13.13`, `numpy 2.5.0`, `scipy 1.18.0`, `pytest 9.2.0`.  
**Data & Keys Provenance Note:** Neither `/Users/jp/Desktop/wildfire` nor `/Users/jp/wildfireguardian-keys/keys.env` was reachable on this host; because Experiment IV relies 100% on public datasets, no API keys were required. For Uiseong-Andong (`2025`) and Camp Fire (`2018`), `src/data_loader.py` and `src/fire_ensemble.py` used the strictly read-only `/Users/jp/wildfireguardian-forecast/` public rasters and cached ECMWF IFS 10 m anchor wind vectors (verified identical to Experiments I–III). For Lahaina (`2023`), `src/lahaina_loader.py` acquired the real West and Central Maui OpenStreetMap road network and civic POIs via the public Overpass API (ODbL) and anchored fire progression exclusively to published public timelines and post-fire burned area boundaries (cached deterministically under `data_cache/lahaina/`).

**Reproducibility Artifacts:**
- **Part A (2023 Lahaina, Maui Reconstructed-Timing Simulation):** [`src/lahaina_loader.py`](src/lahaina_loader.py) | [`scripts/run_exp4_lahaina_validation.py`](scripts/run_exp4_lahaina_validation.py) | [`results/exp4_lahaina_validation.json`](results/exp4_lahaina_validation.json) | `results/certificates/exp4__lahaina__*.json` (`18/18 [VALID]` via zero-solver-import checker)
- **Part B (3-Biome Warming-Scenario Sensitivity Test — Fixed Multipliers, No Climate Model Output):** [`src/climate_stress.py`](src/climate_stress.py) | [`scripts/run_exp4_climate_projection.py`](scripts/run_exp4_climate_projection.py) | [`results/exp4_climate_projection.json`](results/exp4_climate_projection.json) | `results/certificates/exp4__climate__*.json` (`18/18 [VALID]` via zero-solver-import checker)
- **Part C (Unit Tests & Zero-Solver-Import Verification):** [`tests/test_exp4_lahaina_and_climate.py`](tests/test_exp4_lahaina_and_climate.py) (`57/57` full repo `pytest` pass) | [`verify_coupled_certificate.py`](verify_coupled_certificate.py) (`126/126` total repo certificates `[VALID]`, `36/36` new Exp IV certificates `[VALID]`; numbers recomputed from committed files)

---

## Executive Summary

| Experiment IV Component | Scale & Compute | Headline Quantitative Model Output (In Simulated Scenarios) |
|---|---|---|
| **Part A: 2023 Lahaina, Maui Reconstructed-Timing Simulation (3rd Distinct Biome)** | Real West/Central Maui OSM graph (`3,156` nodes, `7,878` directed edges, `45` origins, `15` shelters), `3` replay snapshots (`15:00 / 15:20 / 15:40 HST`), `75` cal + `60` simulated OOS worlds + `18` certificates, `28.4 s` wall (`3` workers), `402.8 MB` max RSS | **Model output (in the simulation — 101 people died in the real fire; these numbers do not claim what would have happened to real people):** Dynamic CTM (`mass_err <= 7.06e-15`) produces `100%` simulated jam density (`7.50–8.00x` travel-time crawl) on **Honoapiilani Hwy**, **Lahaina Bypass**, **Keawe St**, and **Papalaua St**; in the simulation, Police contraflow (`600 s` setup) reduces simulated peak queues by **`16.7%–21.7%`** and increases simulated `15:00 HST` vehicle arrivals to shelters by **`+56.9%`** (`2,896 -> 4,545` simulated vehicles). Across `60` unseen OOS worlds in simulated scenarios, **`E3_cc100`** (`60/60`, `100.0%`, 95% Wilson CI `[94.0, 100.0]%`, `0` entrapments in simulated scenarios, `0.0%` optimism gap) and **`ClosedLoop_E3_300s`** (`60/60`, `0` entrapments in simulated scenarios, **`47.4` res = `+7.7%` over open-loop**, `10.9 ms` median latency) outperform `E2` (`58/60`, `2` entrap.), `E1` (`36/60`, `25` entrap.), and `E4` (`15/60`, `49` entrap.). Pooled across all **3 biomes on reconstructed fire timing (`15` snapshots, `180` simulated OOS worlds)**, `ClosedLoop_E3_300s` achieves **`180/180` (`100.0%`, CI `[97.9, 100.0]%`, `0` entrapments in simulated scenarios)**. |
| **Part B: Warming-Scenario Sensitivity Test (3 Biomes — Fixed Spread Multipliers, No Climate Model Output)** | `6` reconstructed snapshots across `3` biomes × `3` multiplier levels (`HIST 1.00x`, `SSP2-4.5` label `1.20x` central, `SSP5-8.5` label `1.425x` central) with low/central/high bounds = `18` cells, `900` cal (`M=50`) + **`360` simulated OOS worlds**, `12`-step tipping-point scans, `18` certificates, `527.3 s` wall (`6` workers), `1,985.7 MB` max RSS | **`0` monotonicity violations** across `1,019,736` checks (`1,013,112` edge + `6,624` village checks). In this warming-scenario sensitivity test, fixed multipliers shrink simulated `OPEN_TIER0` origins by **`-18.8%`** (`351 -> 285`, range `296–282`) at `1.20x` and **`-23.4%`** (`351 -> 269`, range `272–264`) at `1.425x`, driving a **`3.1×` increase in simulated congestion-blocked origins (`32 -> 100`)**. Running unadapted `1.00x` static `E2` plans under amplified spread increases simulated entrapments from `18` (`1.00x`) to `36` (`1.20x`, `+100%`) and `47` (`1.425x`, `+161%`); nominal `E1` reaches `127` simulated entrapments at `1.425x`. **`E3_cc100 (M=50)`** and **`ClosedLoop_E3_300s`** achieve **`240/240` (`100.0%`, CI `[98.4, 100.0]%`, `0` entrapments in simulated scenarios)** across all amplified sensitivity worlds (**`359/360 = 99.72%`** pooled across all `360` simulated worlds with `1` documented intra-cadence spotting tail on `Lahaina 15:00 HIST`). Tipping scans expose Lahaina's simulated coastal cliff at **`1.15x`** (`OPEN_TIER0` halves) and simulated ground-evacuation saturation (`>50% UNHOLDABLE`, **`PRE_FIRE_EVAC_REQUIRED`**) at **`1.75x`** on `Lahaina 15:20` vs. `2.50x` on `Camp 09:00`. |
| **Part C: Exhaustive Verification & Test Suite** | Zero-solver-import verifier across entire repo + full unit test suite (recomputed from committed files) | **`126 / 126` (`100.0%`)** repository certificates checked `[VALID]` (`36/36` new Exp IV certificates: `18/18` Lahaina med `0.056 s` / max `0.109 s`, `18/18` Warming-Sensitivity med `0.513 s` / max `1.429 s`). **`57 / 57` (`100.0%`)** `pytest -v tests` pass (`130.4 s`), including `5/5` new Exp IV tests. |

---

## Part A: Third Real Historical Wildfire — 8 August 2023 Lahaina, Maui (Coastal Grass-Wind Bottleneck)

### A.1 Public Data Provenance, Anchors, and Reproducible Cache

To test WildfireGuardian in a third distinct ecological and geometric regime—**non-native coastal guinea/buffel grass fuels + Hurricane Dora ENE-to-WSW downslope gap winds (`25–30 m/s` gusts, toward `245°`) + an ocean-pinched coastal highway corridor**—we built [`src/lahaina_loader.py`](src/lahaina_loader.py) from 100% public sources cached reproducibly under `data_cache/lahaina/`:

| Asset / Parameter | Public Provenance & Cache Fingerprint | Verified Scale |
|---|---|---|
| **Road Network** | Public OpenStreetMap via Overpass API (`lz4.overpass-api.de` & `overpass-api.de`, ODbL); `tile_west_maui.json` (`sha256: b54b81bb2762c50d...`) + `tile_central_maui.json` (`sha256: e5bdfe28004b5f56...`) merged into `maui_overpass_roads.json` (`20,162` OSM nodes, `2,673` ways, `sha256: 9fb9f425346cba43...`) and projected to UTM Zone 4N (`EPSG:32604`) in `lahaina_graph.json` (`sha256: 809624f8dd638b76...`) | `3,156` nodes, `7,878` directed edges, `1,821` intersections (deg `>= 3`), `mean_out_degree = 2.496`; covers Kapalua/Napili/Honokowai, Lahaina town (`Honoapiilani Hwy HI-30`, `Lahaina Bypass HI-3000`, `Keawe St`, `Papalaua St`, `Front St`, `Lahainaluna Rd`), Pali Hwy, Maalaea, Wailuku, and North Kihei |
| **Fire-Arrival Anchors (`24` control points)** | Hawaii Attorney General / UL Fire Safety Research Institute (FSRI) *Phase 1 Comprehensive Timeline* (Apr 2024) & *Phase 2 Incident Analysis* (Sep 2024); Maui Fire Department (MFD) *After-Action Report* (2024); NASA / USGS 2023 post-fire burned area perimeter; interpolated onto a `150 m` grid (`206 × 202`, `lahaina_arrival.npz`, `sha256: ba1083d515f9d815...`) | `A01` Upper Lahainaluna mauka grass gully (`14:55 HST`) -> `A03` Lahaina Bypass overpass (`15:12`) -> `A06–A07` Honoapiilani Hwy at Lahainaluna/Papalaua (`15:28–15:30`) -> `A09–A10` Keawe St (`15:38–15:42`) -> `A12–A15` Front St waterfront (`15:48–16:05`) -> `A18–A24` Wahikuli/Puamana evening limits (`16:25–19:10`); `580` reached cells (`13.05 km²` buffered envelope vs. ~`8.78 km²` USGS burned area; see Limitations) |
| **Wind Vector** | NWS Honolulu / NIST / FSRI Hurricane Dora + North Pacific High downslope ENE-to-WSW pressure gradient (`azimuth toward 245° WSW`) | Gusts `28.5 m/s` (`15:00 HST`), `29.0 m/s` (`15:20 HST`), `27.5 m/s` (`15:40 HST`) |
| **Demand, Shelters, & Staging Hubs** | US Census 2020 Lahaina CDP (`12,702`) + adjacent West Maui corridor neighborhoods; real OSM POIs (`maui_overpass_pois.json`, `117` civic facilities, `sha256: e532e3709f63cc9c...`) | `45` neighborhood origins (`17,200.8` total evacuating pop., `3,095.4` age `65+`, `544` assisted-pickup demand, `7,818.6` civilian vehicles); `15` unburned shelters (`7` North West Maui: Honokowai Park, Maui Prep, Napili Park, Kapalua; `8` South/Central Maui: Maalaea, War Memorial Gym, Baldwin HS, Kihei); `3` external MFD/MPD staging hubs (`Napili FS 11`, `Maalaea`, `Wailuku FS / MPD HQ`) |

### A.2 Five-Class Failure-Cause Diagnosis (`15:00`, `15:20`, `15:40 HST`)

Running the exact 5-class diagnosis (`diagnose_snapshot`, `k_max = 2`, `max_hold_s = 3,600 s`) across three traffic stress regimes (`mild 2x`, `severe 4x`, `gridlock 6x`) reveals how rapidly the coastal corridor compresses inside `45` minutes of the `14:55 HST` flare-up:

| Replay Snapshot (`Active / All Threatened`) | Stress Regime | `OPEN_TIER0` | `CONGESTION_ONLY` | `FIRE_HOLDABLE` | `JOINT` | `UNHOLDABLE` (`Active / All`) | Operational Interpretation |
|---|---|---:|---:|---:|---:|---:|---|
| **`15:00 HST`** (`44 / 45` threatened; `1` already burning) | `mild (2x)` | `38` | `1` | `0` | `0` | `5 / 6` | `86.4%` of active neighborhoods still open under free/mild flow |
| | `severe (4x)` | `37` | `2` | `0` | `0` | `5 / 6` | First congestion pinch emerges along Keawe / HI-30 |
| | `gridlock (6x)` | `33` | `6` | `0` | `0` | `5 / 6` | `6` neighborhoods transition to pure Tier 2 traffic failure |
| **`15:20 HST`** (`42 / 45` threatened; `3` already burning) | `mild (2x)` | `33` | `0` | `0` | `0` | `9 / 12` | Bypass breached (`15:12`); all traffic funnels onto HI-30 |
| | `severe (4x)` | `30` | `3` | `0` | `0` | `9 / 12` | Severe arterial queues begin locking central Lahaina |
| | **`gridlock (6x)`** | **`12`** | **`21`** | `0` | `0` | `9 / 12` | **Half (`21/42`) of active town fails strictly from coastal highway gridlock!** |
| **`15:40 HST`** (`35 / 45` threatened; `10` already burning) | `mild (2x)` | `10` | `1` | `0` | `0` | `24 / 34` | HI-30 breached (`15:28–15:30`); **`75.6%` (`34/45`) unholdable** |
| | `severe (4x)` | `9` | `2` | `0` | `0` | `24 / 34` | Residual escape restricted to northern Wahikuli fringe |
| | `gridlock (6x)` | `9` | `2` | `0` | `0` | `24 / 34` | Late-stage ground defense exhausted; pre-fire evacuation mandatory |

*Note:* Under static BPR (`4x/6x`), `FIRE_HOLDABLE = 0` because the `G3r_1000m` baseline partition without time-dependent CTM dynamics does not isolate a static holdable gap; however, under exact time-dependent **CTM + smoke** physics at `15:40 HST`, `solve_p3_prefix_td(..., k=2)` discovers and certifies a genuine 1-second minimal `k=2` Forest synergy unlock for `Hoapili Street / Huea Street` (`v604`, Section A.5).

### A.3 Dynamic CTM Coastal Bottleneck & Named-Corridor Simulation Output

**Model output (in the simulation — 101 people died in the real 8 August 2023 fire; none of these numbers claim what would have happened to real people):** Without hard-coding any congestion penalty, the first-order Cell Transmission Model (`dt = 15 s`, exact mass conservation `max_rel_err <= 7.06e-15`) produces simulated coastal gridlock and evaluates simulated Police contraflow (`POL:0 Honoapiilani Hwy` + `POL:1 Honoapiilani Hwy / Keawe St` at `15:00`; shifting south to `POL:3 Kai Hele Ku / Lahaina Bypass` at `15:20` & `15:40`) across setup delays `0 / 600 / 1,200 s`:

| Snapshot | CTM Base Peak Queue (`Veh`, Time) | Spillback Junction Steps (`Cells`) | Base Sim. Arrived / Fire-Stranded Veh. | Police Contraflow Peak Queue Red. (`0 s / 600 s / 1,200 s`) | Police Sim. Arrived Veh. (`0 s / 600 s / 1,200 s`) | Max Mass Rel. Err. | Pipeline Timing (`G3r / P3 / CTM / MILP`) |
|---|---:|---:|---:|---|---|---:|---|
| **`15:00 HST`** | `4,235.5` (`2,940 s`) | `16,816` (`98 / 138`) | `2,895.9 / 3,231.4` | **`20.09% / 16.69% / 11.17%`** | **`4,864.1 (+68.0%) / 4,544.8 (+56.9%) / 3,972.6 (+37.2%)`** | `6.64e-15` | `0.015 / 0.020 / 0.066 / 4.17 s` |
| **`15:20 HST`** | `3,129.0` (`2,895 s`) | `15,538` (`77 / 134`) | `2,746.7 / 2,408.5` | **`19.90% / 17.52% / 12.64%`** | `2,942.3 / 2,942.3 / 2,942.2` (`+7.1%`) | `7.06e-15` | `0.014 / 0.027 / 0.065 / 2.44 s` |
| **`15:40 HST`** | `2,301.8` (`2,940 s`) | `12,845` (`57 / 129`) | `2,103.9 / 1,996.3` | **`25.14% / 21.66% / 15.51%`** | `2,103.9 / 2,103.9 / 2,103.9` (`+0.0%`) | `4.73e-15` | `0.012 / 0.014 / 0.062 / 1.45 s` |

**Named Lahaina Corridor CTM Simulation Output at `15:00 HST` (Base vs. Police `600 s` Setup Delay):**

| Named OSM Corridor (`Directed Edges`, Centerline km) | Earliest Fire Block (`15:00 HST` Ref.) | CTM Peak Density $\rho_{\max}$ (`Base -> Pol 600s`) | CTM Peak Travel-Time Mult. (`Base -> Pol 600s`) | Model Output Note |
|---|---:|---:|---:|---|
| **Honoapiilani Highway (HI-30)** (`342`, `61.3 km`) | `1,816 s` (`15:30:16 HST`) | `1.000 -> 1.000` | `8.00x -> 7.60x` | Simulated jam (`39` loaded cells, `6.77x` mean crawl) |
| **Lahaina Bypass (HI-3000)** (`82`, `8.9 km`) | `370 s` (`15:06:10 HST`) | `1.000 -> 1.000` | `8.00x -> 8.00x` | Simulated jam (`21` loaded cells; blocked earliest in reconstruction) |
| **Keawe Street** (`44`, `1.6 km`) | `1,478 s` (`15:24:38 HST`) | **`1.000 -> 0.209`** | **`7.50x -> 1.00x`** | Model output: simulated travel-time multiplier drops to `1.00x` |
| **Papalaua Street** (`8`, `0.4 km`) | `1,877 s` (`15:31:17 HST`) | **`1.000 -> 0.000`** | **`7.56x -> 1.00x`** | Model output: simulated travel-time multiplier drops to `1.00x` |
| **Lahainaluna Road** (`38`, `2.3 km`) | `0 s` (`2` upper edges burning) | `0.962 -> 0.796` | `7.50x -> 7.50x` | Origin canyon spine in reconstruction |
| **Front Street** (`44`, `4.4 km`) | `2,599 s` (`15:43:19 HST`) | `0.000 -> 0.000`* | `1.00x -> 1.00x` | Local waterfront collector (shortest-path CTM routes exit eastbound via connector streets) |

*\*Note:* Model output: in shortest-path CTM routing toward North/South Maui shelters, simulated vehicles exit Front St eastbound via connector streets (`Papalaua St`, `Keawe St`) onto `HI-30` rather than traversing Front St longitudinally, concentrating simulated jam density on `Keawe St`, `Papalaua St`, `Lahaina Bypass`, and `Honoapiilani Hwy`. Model output: in the simulation at `15:00 HST`, activating Police contraflow with a `600 s` lag reduces simulated travel-time multipliers on `Keawe St` (`7.50x -> 1.00x`) and `Papalaua St` (`7.56x -> 1.00x`) before reconstructed fire timing reaches `HI-30` at `15:30 HST`, increasing simulated shelter-arriving vehicles from `2,896` to `4,545` (`+56.9%`). This is strictly a CTM simulation output on reconstructed timing and does not claim what would have happened to real people in the 2023 fire.

### A.4 Stochastic Fire Ensemble (`75` Calibration + `60` Held-Out OOS Worlds) & Closed-Loop Replanning

Across `25` calibration worlds (`75` total) and `20` held-out unseen OOS worlds (`60` total) per Lahaina snapshot (`wind 0.85–2.00x`, `±25°` shift, `2–4` ember spots `500–2,000 m` downwind, smoke ring `-50%` speed), `E3_cc100` automatically pre-stages both vans at **North West Maui Green hubs** (`Honokowai Beach Park Safe Zone` & `Maui Preparatory Academy, Napili`), avoiding the fire-exposed Pali/Central Maui south approach (`wall = 28.4 s`, `402.8 MB` max RSS):

| Policy | `75` Cal. Zero-Entrap. (`95%` Wilson CI) | Cal. Entrap. | `60` OOS Zero-Entrap. (`95%` Wilson CI) | OOS Entrap. (`Trips`) | OOS Safe Aborts (`Pro / Re`) | OOS Crew Reachable (`95%` CI) | Planned -> OOS Realized Res. (`3`-Snap Sum) | OOS Opt. Gap | Online Latency (`Med / p95 / Max`) |
|---|---|---:|---|---:|---|---|---:|---:|---|
| **`E4`: Siloed Human** | `22/75` (`29.3%`, `[20.2, 40.4]%`) | `57` | `15/60` (`25.0%`, `[15.8, 37.2]%`) | `49` (`580`) | `62` (`0 / 62`) | `0/60` (`0.0%`, `[0.0, 6.0]%`) | `232 -> 129.2` | `44.3%` | — |
| **`E1`: Det. Nominal** | `48/75` (`64.0%`, `[52.7, 73.9]%`) | `27` | `36/60` (`60.0%`, `[47.4, 71.4]%`) | `25` (`680`) | `49` (`0 / 49`) | `54/60` (`90.0%`, `[79.9, 95.3]%`) | `272 -> 175.2` | `35.6%` | — |
| **`E2`: Static `2.0x` PNR** | `73/75` (`97.3%`, `[90.8, 99.3]%`) | `2` | `58/60` (`96.7%`, `[88.6, 99.1]%`) | `2` (`160`) | `3` (`0 / 3`) | `60/60` (`100.0%`, `[94.0, 100.0]%`) | `60 -> 57.6` | `4.0%` | — |
| **`E3_cc95`: 95% Ensemble** | `75/75` (`100.0%`, `[95.1, 100.0]%`) | `0` | **`60/60` (`100.0%`, `[94.0, 100.0]%`)** | **`0`** (`120`) | `4` (`0 / 4`) | `58/60` (`96.7%`, `[88.6, 99.1]%`) | `48 -> 46.4` | `3.3%` | — |
| **`E3_cc100`: 100% + Green** | **`75/75` (`100.0%`, `[95.1, 100.0]%`)** | **`0`** | **`60/60` (`100.0%`, `[94.0, 100.0]%`)** | **`0`** (`120`) | **`0`** (`0 / 0`) | **`60/60` (`100.0%`, `[94.0, 100.0]%`)** | **`44 -> 44.0`** | **`0.0%`** | — |
| **`ClosedLoop_E2_300s`** | — | — | `59/60` (`98.3%`, `[91.1, 99.7]%`) | `1` (`160`) | `4` (`3 / 1`) | `60/60` (`100.0%`, `[94.0, 100.0]%`) | `60 -> 61.2` | `-2.0%` | `14.0 / 48.0 / 67.0 ms` |
| **`ClosedLoop_E3_300s`** | — | — | **`60/60` (`100.0%`, `[94.0, 100.0]%`)** | **`0`** (`120`) | `4` (`4 / 0`) | **`60/60` (`100.0%`, `[94.0, 100.0]%`)** | **`44 -> 47.4` (`+7.7%`)** | **`-7.7%`** | **`10.9 / 43.5 / 60.5 ms`** |

**Per-Snapshot Lahaina OOS Breakdown (`20` Unseen Worlds Each):**
- **`15:00 HST`:** `E4` `10/20` (`11` entrap., `30.8` res), `E1` `16/20` (`4` entrap., `86.4` res), `E2` `18/20` (`2` entrap., `25.6` res), `ClosedLoop_E2_300s` `19/20` (`1` entrap., `26.0` res), **`E3_cc100` `20/20` (`0` entrap., `12.0` res)**, **`ClosedLoop_E3_300s` `20/20` (`0` entrap., `16.6` res = `+38.3%` over open-loop `E3_cc100`)**.
- **`15:20 HST`:** `E4` `2/20` (`21` entrap.), `E1` `14/20` (`7` entrap.), `E2` `20/20` (`0` entrap., `16.0` res), **`E3_cc100` `20/20` (`0` entrap., `16.0` res)**, **`ClosedLoop_E3_300s` `20/20` (`0` entrap., `14.8` res)**.
- **`15:40 HST`:** `E4` `3/20` (`17` entrap.), `E1` `6/20` (`14` entrap.), `E2` `20/20` (`0` entrap., `16.0` res), **`E3_cc100` `20/20` (`0` entrap., `16.0` res)**, **`ClosedLoop_E3_300s` `20/20` (`0` entrap., `16.0` res)**.

*Key Operational Finding:* On Lahaina's compact coastal corridor, `ClosedLoop_E3_300s` replans in **`10.9 ms` median / `43.5 ms` p95 / `60.5 ms` max** (`> 4,900×` faster than the `300 s` telemetry cadence) and achieves **`+7.7%` MORE realized residents (`47.4` vs. `44.0`) than open-loop `E3_cc100`** with `0` entrapments—because live telemetry safely dispatches additional northern pickups in milder worlds after worst-case pre-staging protects against extreme gusts.

### A.5 Standalone Lahaina Certificates (`18 / 18 [VALID]`)

All **`18 / 18`** exported Lahaina certificates (`results/certificates/exp4__lahaina__*.json`) pass the zero-solver-import [`verify_coupled_certificate.py`](verify_coupled_certificate.py) (`median = 0.0559 s`, `max = 0.1086 s`), spanning all three ground tiers:
- **Tier 1 Exact 1-Second Minimal `k=2` Forest Synergy (`1` cert):** `exp4__lahaina__lahaina_20230808_1540HST__tier_1_forest_ctm_smoke__v604.json` (`Hoapili Street / Huea Street`, baseline infeasible under `15:40 HST` CTM + smoke; unlocked by holding Corridor `42` [`Ainakea Rd`] for `419 s` AND Corridor `55` [`Hoapili St`] for `251 s`; dropping either hold by `1 s` independently reverts feasibility; `PNR = loading @ 999 s`).
- **Tier 2 Police CTM Contraflow (`2` certs):** `exp4__lahaina__lahaina_20230808_1500HST__tier_2_police_ctm_smoke__v604.json` (`Hoapili St / Huea St`) and `...__v222.json` (`Hinau St / Honoapiilani Hwy`), both `full_abort_safe` (`0 s` exposure) under `POL:0 + POL:1` contraflow.
- **Tier 0 PNR-Certified Baseline (`15` certs):** `4` on `15:00 HST`, `6` on `15:20 HST` (including `Honoapiilani Hwy / Keawe St`, `Front St / Prison St`, `Honoapiilani Hwy / Prison St`), and `5` on `15:40 HST` (`Wahikuli Rd`, `Ainakea Rd`, `Honoapiilani Hwy / Kaniau Rd`), all `full_abort_safe` (`0 s` entrapment exposure).

---

## Cross-Biome Synthesis: Three Real Historical Wildfires Compared

| Metric | **Uiseong–Andong (`2025`, South Korea)** | **Camp Fire Paradise (`2018`, California)** | **Lahaina, Maui (`2023`, Hawaii)** | **Pooled 3 Real Biomes** |
|---|---|---|---|---|
| **Biome & Fuel-Wind Regime** | Temperate mountain pine forest + synoptic dry westerly wind | Sierra foothill chaparral/timber + Jarbo Gap NE katabatic wind | Coastal non-native grass/urban + Hurricane Dora ENE downslope wind | `3` distinct biomes, `3` continents/basins |
| **Road Topology (`Nodes / Dir. Edges`)** | `23,158 / 43,826` (`mean deg = 1.892`) | `14,440 / 32,722` (`mean deg = 2.266`) | `3,156 / 7,878` (`mean deg = 2.496`) | `40,754 / 84,426` |
| **Origins / Shelters / Local Single-Exit Ratio** | `84` villages / `29` shelters / **`69.05%`** (`58/84`) | `147` neighborhoods / `322` shelters / **`32.65%`** (`48/147`) | `45` neighborhoods / `15` shelters / **`20.00%`** (`9/45`, yet `100%` coastal egress funnels onto `HI-30` & Bypass) | `276` origins / `366` shelters |
| **5-Class Active Diagnosis (`Severe 4x`, Snap Sum)** | `8` snaps: `323 OPEN / 6 CONG / 1 FIRE / 3 JOINT / 100 UNH` | `4` snaps: `423 OPEN / 60 CONG / 0 FIRE / 1 JOINT / 64 UNH` | `3` snaps: `76 OPEN / 7 CONG / 0 FIRE / 0 JOINT / 38 UNH` (`gridlock`: `54 OPEN / 29 CONG / 38 UNH`) | `15` snaps: `822 OPEN / 73 CONG / 1 FIRE / 4 JOINT / 202 UNH` |
| **Dynamic CTM Peak Queue (`Pol 600s Red.`)** | `8,228–11,041` veh (`4.5%–9.8%`, `m_err <= 1.80e-14`) | `2,751–3,333` veh (`0.0%–18.4%`, `m_err <= 5.71e-15`) | `2,302–4,236` veh (**`16.7%–21.7%`**, `m_err <= 7.06e-15`) | Exact mass conservation `< 2e-14` across all `15` snaps |
| **OOS `E4` Siloed Human (`ZE`, Entrap.)** | `10/80` (`12.5%`, `120` ent) | `13/40` (`32.5%`, `40` ent) | `15/60` (`25.0%`, `49` ent) | `38/180` (`21.1%`, `[15.8, 27.6]%`, `209` ent) |
| **OOS `E1` Det. Nominal (`ZE`, Entrap.)** | `16/80` (`20.0%`, `116` ent) | `18/40` (`45.0%`, `22` ent) | `36/60` (`60.0%`, `25` ent) | `70/180` (`38.9%`, `[32.1, 46.2]%`, `163` ent) |
| **OOS `E2` Static `2.0x` PNR (`ZE`, Entrap.)** | `73/80` (`91.2%`, `8` ent) | `34/40` (`85.0%`, `6` ent) | `58/60` (`96.7%`, `2` ent) | `165/180` (`91.7%`, `[86.7, 94.9]%`, `16` ent) |
| **OOS `E3_cc100` Open-Loop (`ZE`, Entrap.)** | `79/80` (`98.8%`, `1` ent) | **`40/40` (`100.0%`, `0` ent)** | **`60/60` (`100.0%`, `0` ent)** | **`179/180` (`99.4%`, `[96.9, 99.9]%`, `1` ent)** |
| **OOS `ClosedLoop_E3_300s` (`ZE`, Entrap.)** | **`80/80` (`100.0%`, `0` ent)** | **`40/40` (`100.0%`, `0` ent)** | **`60/60` (`100.0%`, `0` ent)** | **`180/180` (`100.0%`, `[97.9, 100.0]%`, `0` ent)** |

**Cross-Biome Structural Insight (Model Output in Simulated Scenarios):** The three reconstructed events span opposite failure topologies: Uiseong-Andong is dominated by **local dead-end rural valleys** (`69.1%` single-exit villages, high Forest firebreak value); Paradise is dominated by **ridge-top arterial congestion** (`60` active `CONGESTION_ONLY` villages under severe flow across Skyway/Clark/Pentz); Lahaina combines a dense local town street grid (`20.0%` local single-exit) with an **ocean-pinched regional coastal funnel** where, in the simulation, Police contraflow produces the largest proportional simulated peak-queue reduction (`16.7%–21.7%`) until reconstructed fire timing crosses `HI-30` at `15:30 HST`, after which `75.6%` of neighborhoods enter `UNHOLDABLE`. Across all three reconstructed fire-timing sets in simulated scenarios (`180` held-out simulated OOS worlds), `ClosedLoop_E3_300s` eliminates `100.0%` (`209 -> 0`) of `E4` entrapments and `100.0%` (`16 -> 0`) of static `E2` entrapments.

---

## Part B: Warming-Scenario Sensitivity Test (Fixed Spread Multipliers Across All 3 Biomes — No Climate Model Output)

### B.1 Literature-Derived Spread Multipliers & Sensitivity Bounds

In [`src/climate_stress.py`](src/climate_stress.py), we run a **warming-scenario sensitivity test** using three fixed spread-rate multiplier tiers (`1.00x`, `1.20x` central, and `1.425x` central, with explicit **low / central / high** bounds) taken from published literature — **no CMIP6 or climate model output is used**. Literature informing the fixed multiplier ranges:
- **IPCC AR6 WGI Ch. 11** (Seneviratne et al., 2021) & **Ch. 12** (Ranasinghe et al., 2021): high confidence in anthropogenic vapor-pressure-deficit (VPD) drying and extreme Fire Weather Index (FWI) amplification across Western North America, East Asia, and leeward Pacific island rain shadows.
- **IPCC AR6 WGII Ch. 2** (Parmesan et al., 2022) & **Ch. 14** (Hicke et al., 2022): compounding WUI evacuation compression, denser smoke plumes, and suppression saturation under `+2.0°C` to `+4.0°C` warming.
- **Fire-Weather & Physical Scaling Literature:** Abatzoglou et al. (2019, *GRL*), Williams et al. (2019, *Earth's Future*), Jones et al. (2022, *Rev. Geophys.*), Jain et al. (2022, *Nat. Commun.*), **Rothermel (1972)** surface spread-rate sensitivity to wind and fine-fuel moisture, and **Albini (1979)** ember spotting-distance scaling with fireline intensity and wind speed.

| Scenario Label (Code Tag) | Reference Warming Label | Fixed Spread-Rate Multiplier (`Low / Central / High`) | Spotting Range (`Central`, `Low–High` Scale) | Downwind Smoke Speed Mult. (`Lead / Dist`) |
|---|---|---|---|---|
| **`HIST`** | Baseline Reconstructed Timing (`+0.0°C`) | `1.00x / 1.00x / 1.00x` | `500–2,000 m` (`1.00x`) | `0.50x` (`-50%`, `900 s / 500 m`) |
| **`SSP2_45_2050`** | Mid-Century Label (`+2.0°C`, fixed multiplier) | `1.15x / 1.20x / 1.25x` | `600–2,400 m` (`1.15x–1.25x`) | `0.45x` (`-55%`, `990 s / 550 m`) |
| **`SSP5_85_2090`** | Late-Century Label (`+4.0°C`, fixed multiplier) | `1.35x / 1.425x / 1.50x` | `700–2,800 m` (`1.35x–1.50x`) | `0.40x` (`-60%`, `1,080 s / 600 m`) |

We evaluated **6 reconstructed snapshots spanning all 3 biomes** (`Uiseong 12:00 KST`, `Uiseong 18:00 KST`, `Camp 08:00 PST`, `Camp 09:00 PST`, `Lahaina 15:00 HST`, `Lahaina 15:20 HST`) across all `3` fixed multiplier tiers (**18 central cells**, `M = 50` calibration + `20` held-out simulated OOS worlds per cell = **`900` cal + `360` simulated OOS worlds**; total wall time `527.3 s` on `6` workers, max RSS `1,985.7 MB`).

### B.2 Strict Monotonicity Verification & 5-Class Failure-Cause Migration (`HIST -> SSP2-4.5 -> SSP5-8.5`)

Across the 7-step ordered climate sensitivity ladder (`HIST 1.00x` -> `SSP2-4.5 low/central/high` -> `SSP5-8.5 low/central/high`), `verify_climate_monotonicity` confirmed **`0` monotonicity violations across `1,019,736` total checks** (`1,013,112` edge block-time checks + `3,312` free-flow village leave-by checks + `3,312` congested village leave-by checks).

**Pooled 5-Class Failure-Cause Distribution Across 6 Real Snapshots (`470` Active / `544` All Threatened Villages, Severe BPR):**

| Climate Scenario (`Bound`, Spread Scale) | `OPEN_TIER0` (`Δ vs HIST`) | `CONGESTION_ONLY` (`Δ vs HIST`) | `FIRE_HOLDABLE` | `JOINT` | `UNHOLDABLE` Active (`All`) |
|---|---:|---:|---:|---:|---:|
| **`HIST`** (`1.00x`) | `351` (`—`) | `32` (`—`) | `1` | `1` | `85` (`159`) |
| **`SSP2-4.5` Low** (`1.15x`) | `296` (`-55`, `-15.7%`) | `84` (`+52`, `+162.5%`) | `0` | `1` | `89` (`163`) |
| **`SSP2-4.5` Central** (`1.20x`) | **`285` (`-66`, `-18.8%`)** | **`94` (`+62`, `+193.8%`)** | `0` | `1` | `90` (`164`) |
| **`SSP2-4.5` High** (`1.25x`) | `282` (`-69`, `-19.7%`) | `94` (`+62`, `+193.8%`) | `0` | `3` | `91` (`165`) |
| **`SSP5-8.5` Low** (`1.35x`) | `272` (`-79`, `-22.5%`) | `100` (`+68`, `+212.5%`) | `0` | `3` | `95` (`169`) |
| **`SSP5-8.5` Central** (`1.425x`) | **`269` (`-82`, `-23.4%`)** | **`100` (`+68`, `+212.5%`)** | `1` | `3` | **`97` (`171`)** |
| **`SSP5-8.5` High** (`1.50x`) | `264` (`-87`, `-24.8%`) | `101` (`+69`, `+215.6%`) | `0` | `4` | `101` (`175`) |

**Exact Village-Level Transition Matrix (`HIST` -> `SSP5-8.5 Central`, All `544` Threatened Villages — Strictly Upper-Triangular, `0` Reversals):**

| `HIST` Class (Row Total) | -> `OPEN_TIER0` | -> `CONGESTION_ONLY` | -> `FIRE_HOLDABLE` | -> `JOINT` | -> `UNHOLDABLE` |
|---|---:|---:|---:|---:|---:|
| `OPEN_TIER0` (`351`) | `269` | **`81`** | **`1`** | `0` | `0` |
| `CONGESTION_ONLY` (`32`) | `0` | `19` | `0` | **`3`** | **`10`** |
| `FIRE_HOLDABLE` (`1`) | `0` | `0` | `0` | `0` | **`1`** |
| `JOINT` (`1`) | `0` | `0` | `0` | `0` | **`1`** |
| `UNHOLDABLE` (`159`) | `0` | `0` | `0` | `0` | `159` |

**Per-Biome `OPEN_TIER0` Degradation (`HIST -> SSP2-4.5 -> SSP5-8.5` Central):**
- **Korean Mountain Pine (`Uiseong 12:00 + 18:00`):** `85 -> 85 -> 84` (`-1.2%`), while `UNHOLDABLE` active climbs `23 -> 26 -> 26` (large rural spatial buffers absorb moderate spread increases before collapsing).
- **California Foothill Chaparral/Timber (`Camp 08:00 + 09:00`):** `199 -> 155 -> 141` (**`-58` villages, `-29.1%`**), as `CONGESTION_ONLY` triples (`24 -> 66 -> 75`) and `JOINT` rises `0 -> 1 -> 3`.
- **Hawaii Coastal Grass-Wind (`Lahaina 15:00 + 15:20`):** `67 -> 45 -> 44` (**`-23` villages, `-34.3%`** — the steepest proportional degradation), with `CONGESTION_ONLY` jumping nearly `5×` (`5 -> 26 -> 23`) and active `UNHOLDABLE` rising `14 -> 15 -> 19` (`+35.7%`).

### B.3 Three-Biome Warming-Scenario Sensitivity OOS Bake-Off (`360` Simulated OOS Worlds)

To measure both **unadapted sensitivity** and **adapted resilience in simulated scenarios**, we evaluated six policies on every `(snapshot × multiplier tier)` cell: `E4` (Siloed Human), `E1` (Nominal MILP), `E2_hist_unadapted` (`1.0x`-calibrated static `2.0x` PNR plan executed *without* recalibration to the higher spread multiplier), `E2_static_pnr` (static `2.0x` PNR recalibrated to the fixed spread multiplier, but blind to CTM+spotting+smoke), **`E3_cc100_M50`** (`M=50` Quantile + CTM + Smoke + Green Pre-Staging), and **`ClosedLoop_E3_300s`** (5-minute strictly causal online replanning).

**Table B.3a: Pooled Model Output by Fixed Spread-Multiplier Tier (`120` Simulated OOS Worlds Each; `360` Total):**

| Scenario (`OOS Worlds`) | Policy | Zero-Entrapment (`95%` Wilson CI) | Entrapped Worlds (`%`) | Total Entrap. | Safe Aborts | Crew Surv. | Planned -> Realized Res. (`Opt. Gap`) | Online Latency (`Med / p95`) |
|---|---|---:|---:|---:|---:|---:|---:|---|
| **`HIST`** (`120w`) | `E4_siloed_human` | `22/120` (`18.3%`, `[12.4, 26.2]%`) | `98` (`81.7%`) | `143` | `92` | `9/120` | `462 -> 173.2` (`62.5%`) | — |
| | `E1_det_nominal` | `51/120` (`42.5%`, `[34.0, 51.4]%`) | `69` (`57.5%`) | `102` | `66` | `93/120` | `529 -> 323.1` (`38.9%`) | — |
| | `E2_static_pnr` (= `E2_hist`) | `102/120` (`85.0%`, `[77.5, 90.3]%`) | `18` (`15.0%`) | `18` | `5` | `120/120` | `275 -> 233.2` (`15.2%`) | — |
| | **`E3_cc100_M50`** | **`119/120` (`99.2%`, `[95.4, 99.9]%`)** | **`1`** (`0.8%`*) | **`1`** | `0` | `119/120` | **`307 -> 303.4` (`1.2%`)** | — |
| | **`ClosedLoop_E3_300s`** | **`119/120` (`99.2%`, `[95.4, 99.9]%`)** | **`1`** (`0.8%`*) | **`1`** | `32` | `119/120` | `307 -> 281.1` (`8.4%`) | `69.7 / 272.9 ms` |
| **`SSP2-4.5`** (`+2.0°C`, `120w`) | `E4_siloed_human` | `30/120` (`25.0%`, `[18.1, 33.4]%`) | `90` (`75.0%`) | `143` | `106` | `5/120` | `466 -> 177.1` (`62.0%`) | — |
| | `E1_det_nominal` | `72/120` (`60.0%`, `[51.1, 68.3]%`) | `48` (`40.0%`) | `75` | `46` | `90/120` | `503 -> 315.0` (`37.4%`) | — |
| | `E2_hist_unadapted` | `88/120` (`73.3%`, `[64.8, 80.4]%`) | **`32` (`26.7%`)** | **`36`** | `15` | `118/120` | `295 -> 234.4` (`20.5%`) | — |
| | `E2_static_pnr` | `109/120` (`90.8%`, `[84.3, 94.8]%`) | `11` (`9.2%`) | `13` | `5` | `118/120` | `270 -> 259.1` (`4.0%`) | — |
| | **`E3_cc100_M50`** | **`120/120` (`100.0%`, `[96.9, 100.0]%`)** | **`0` (`0.0%`)** | **`0`** | `0` | **`120/120`** | **`232 -> 232.0` (`0.0%`)** | — |
| | **`ClosedLoop_E3_300s`** | **`120/120` (`100.0%`, `[96.9, 100.0]%`)** | **`0` (`0.0%`)** | **`0`** | `19` | **`120/120`** | `232 -> 210.4` (`9.3%`) | `139.7 / 366.3 ms` |
| **`SSP5-8.5`** (`+4.0°C`, `120w`) | `E4_siloed_human` | `24/120` (`20.0%`, `[13.8, 28.0]%`) | `96` (`80.0%`) | `145` | `38` | `6/120` | `413 -> 167.2` (`59.5%`) | — |
| | `E1_det_nominal` | `29/120` (`24.2%`, `[17.4, 32.6]%`) | **`91` (`75.8%`)** | **`127`** | `40` | `75/120` | `486 -> 270.1` (`44.4%`) | — |
| | `E2_hist_unadapted` | `79/120` (`65.8%`, `[57.0, 73.7]%`) | **`41` (`34.2%`)** | **`47`** | `23` | `118/120` | `295 -> 222.3` (`24.6%`) | — |
| | `E2_static_pnr` | `114/120` (`95.0%`, `[89.5, 97.7]%`) | `6` (`5.0%`) | `6` | `1` | `118/120` | `234 -> 223.3` (`4.5%`) | — |
| | **`E3_cc100_M50`** | **`120/120` (`100.0%`, `[96.9, 100.0]%`)** | **`0` (`0.0%`)** | **`0`** | `1` | **`120/120`** | **`196 -> 195.8` (`0.1%`)** | — |
| | **`ClosedLoop_E3_300s`** | **`120/120` (`100.0%`, `[96.9, 100.0]%`)** | **`0` (`0.0%`)** | **`0`** | `30` | **`120/120`** | `196 -> 164.8` (`15.9%`) | `140.3 / 359.6 ms` |
| **Pooled All `360` Worlds** | `E4_siloed_human` | `76/360` (`21.11%`, `[17.21, 25.62]%`) | `284` (`78.9%`) | `431` | `236` | `20/360` | `1,341 -> 517.4` (`61.4%`) | — |
| | `E1_det_nominal` | `152/360` (`42.22%`, `[37.23, 47.38]%`) | `208` (`57.8%`) | `304` | `152` | `258/360` | `1,518 -> 908.2` (`40.2%`) | — |
| | `E2_hist_unadapted` | `269/360` (`74.72%`, `[69.99, 78.93]%`) | `91` (`25.3%`) | `101` | `43` | `356/360` | `865 -> 690.0` (`20.2%`) | — |
| | `E2_static_pnr` | `325/360` (`90.28%`, `[86.78, 92.93]%`) | `35` (`9.7%`) | `37` | `11` | `356/360` | `779 -> 715.6` (`8.1%`) | — |
| | **`E3_cc100_M50`** | **`359/360` (`99.72%`, `[98.44, 99.95]%`)** | **`1` (`0.28%`)** | **`1`** | `1` | **`359/360`** | **`735 -> 731.2` (`0.5%`)** | — |
| | **`ClosedLoop_E3_300s`** | **`359/360` (`99.72%`, `[98.44, 99.95]%`)** | **`1` (`0.28%`)** | **`1`** | `81` | **`359/360`** | `735 -> 656.4` (`10.7%`) | `109.2 / 359.6 ms` |

*\*Transparent Forensic Audit of the Single Residual Entrapment (`1 / 360` worlds):* On `lahaina_1500hst × HIST` OOS member `m = 2` (`seed = 9266889`, `wind_mult = 1.801x`), a downwind ember spot ignited `1,583.6 m` ahead of the Lahainaluna head at **`t = 318 s`**—just `18 s` *after* the `t = 300 s` telemetry update—and reached edge `1920` (`node 488`) on Van 0's outbound leg at **`t = 550 s`**, `50 s` *before* the next `t = 600 s` telemetry tick. Because our closed-loop simulator enforces strict zero-clairvoyance causality (`test_causal_telemetry_zero_clairvoyance`), `ClosedLoop_E3_300s` cannot observe a spot ignition until `t = 600 s`. This single event cleanly quantifies a real physical boundary: on hyper-compressed coastal grass corridors where a `1.6 km` ember jump crosses town in `< 4 min`, guarding against intra-cadence spotting requires either sub-5-minute (`60–120 s`) aerial/sensor telemetry or pre-fire early evacuation.

**Table B.3b: Per-Biome × Climate Scenario OOS Zero-Entrapment (`40` Unseen Worlds per Biome × Scenario Cell):**

| Biome (`2` Snapshots × `20` OOS = `40w`) | Scenario | `E4` ZE (`Ent`) | `E1` ZE (`Ent`) | `E2_hist` ZE (`Ent`) | `E2_static` ZE (`Ent`) | **`E3_cc100_M50` ZE (`Ent`, Res)** | **`ClosedLoop_E3` ZE (`Ent`, Res)** |
|---|---|---:|---:|---:|---:|---:|---:|
| **Korean Mountain Pine** | `HIST` | `2/40` (`66`) | `7/40` (`60`) | `40/40` (`0`) | `40/40` (`0`) | **`40/40`** (`0`, `87.0`) | **`40/40`** (`0`, `79.9`) |
| (`Uiseong 12:00 + 18:00`) | `SSP2-4.5` | `8/40` (`59`) | `4/40` (`63`) | `31/40` (`13`) | `31/40` (`11`) | **`40/40`** (`0`, `80.0`) | **`40/40`** (`0`, `72.8`) |
| | `SSP5-8.5` | `7/40` (`63`) | `6/40` (`59`) | `24/40` (`22`) | `39/40` (`1`) | **`40/40`** (`0`, `64.0`) | **`40/40`** (`0`, `64.4`) |
| **CA Foothill Chaparral/Timber** | `HIST` | `8/40` (`46`) | `16/40` (`29`) | `25/40` (`15`) | `25/40` (`15`) | **`40/40`** (`0`, `124.0`) | **`40/40`** (`0`, `110.4`) |
| (`Camp 08:00 + 09:00`) | `SSP2-4.5` | `10/40` (`41`) | `37/40` (`3`) | `21/40` (`19`) | `38/40` (`2`) | **`40/40`** (`0`, `120.0`) | **`40/40`** (`0`, `106.0`) |
| | `SSP5-8.5` | `11/40` (`46`) | `18/40` (`23`) | **`17/40` (`23`)** | `35/40` (`5`) | **`40/40`** (`0`, `104.0`) | **`40/40`** (`0`, `73.2`) |
| **HI Coastal Grass-Wind** | `HIST` | `12/40` (`31`) | `28/40` (`13`) | `37/40` (`3`) | `37/40` (`3`) | `39/40` (`1`*, `92.4`) | `39/40` (`1`*, `90.8`) |
| (`Lahaina 15:00 + 15:20`) | `SSP2-4.5` | `12/40` (`43`) | `31/40` (`9`) | `36/40` (`4`) | `40/40` (`0`) | **`40/40`** (`0`, `32.0`) | **`40/40`** (`0`, `31.6`) |
| | `SSP5-8.5` | `6/40` (`36`) | **`5/40` (`45`)** | `38/40` (`2`) | `40/40` (`0`) | **`40/40`** (`0`, `27.8`) | **`40/40`** (`0`, `27.2`) |

### B.4 Warming-Sensitivity Resilience Recovery & Honest Safety–Throughput Tradeoff (In Simulated Scenarios)

Quantifying resilience recovery across all `240` amplified-spread simulated OOS worlds (`120` at `1.20x` `SSP2-4.5` label + `120` at `1.425x` `SSP5-8.5` label; fixed multipliers, no climate model output):
1. **`100.0%` Elimination of Warming-Sensitivity Entrapment Surges (In Simulated Scenarios):**
   - Executing `1.0x`-calibrated static PNR plans (`E2_hist_unadapted`) under amplified spread causes simulated entrapments to **double** at `1.20x` (`18 -> 36`, `+18` surge; `Camp 08:00` plunges to `2/20` zero-entrapment) and surge **`+161%`** at `1.425x` (`18 -> 47`, `+29` surge; `Camp 08:00` plunges to **`0/20`**, `Uiseong 18:00` to `11/20`).
   - Nominal planning (`E1`) collapses at `1.425x` to `29/120` (`127` simulated entrapments, `+25` surge; `Lahaina 15:20` and `Uiseong 12:00` both hit `0/20`).
   - **`E3_cc100_M50`** and **`ClosedLoop_E3_300s`** eliminate **`100.0%`** of simulated entrapments under the amplified spread tiers (`36 -> 0` at `1.20x`; `47 -> 0` at `1.425x`; `127 -> 0` vs. `E1`; `13 -> 0` and `6 -> 0` vs. recalibrated static `E2_static_pnr`), achieving **`240/240` (`100.0%`, 95% Wilson CI `[98.4, 100.0]%`, `0` entrapments in simulated scenarios)** and **`240/240` (`100.0%`)** simulated crew reachability across all amplified sensitivity worlds.
2. **Honest Throughput Envelope Under Compounding Warming:**
   - Pooled across all `360` worlds, **`E3_cc100_M50`** realizes **`731.2` residents** (`0.5%` optimism gap), **strictly outperforming BOTH `E2_static_pnr` (`715.6` res, `37` entrap.) AND `E2_hist_unadapted` (`690.0` res, `101` entrap.) AND `E4` (`517.4` res, `431` entrap.)**.
   - Under progressive warming (`HIST -> SSP2-4.5 -> SSP5-8.5`), certified safe throughput under `E3_cc100_M50` contracts honestly from `303.4 -> 232.0 (-23.5%) -> 195.8 (-35.5%)` residents (`ClosedLoop_E3_300s`: `281.1 -> 210.4 -> 164.8`)—because `M=50` CTM+smoke+spotting envelopes refuse to dispatch vans into corridors whose time intervals shrink below safe PNR safety buffers under `+2.0°C` / `+4.0°C` warming (whereas static `E2_static_pnr` over-dispatches `259.1` and `223.3` residents only by incurring `13` and `6` entrapments, and `E2_hist_unadapted` by incurring `36` and `47` entrapments). In other words, **coupled ground adaptation eliminates `100%` of climate-driven entrapment risk, but cannot create physical road time intervals once extreme fire-weather compresses the arrival clock—making the tipping-point scan essential to know when pre-fire evacuation must take over.**

### B.5 Physical Tipping Points Across All 3 Biomes (`PRE_FIRE_EVAC_REQUIRED`)

Scanning effective spread-rate amplification $\alpha \in \{1.00, 1.15, 1.20, 1.25, 1.35, 1.425, 1.50, 1.75, 2.00, 2.50, 3.00, 4.00\}\times$ under severe BPR (`diagnose_snapshot`, `k_max = 2`, fixed `HIST` active threatened pool for unconditional leave-by) exposes biome-specific physical tipping points:

| Biome & Snapshot (`HIST` Active Threatened) | $\alpha$ Where `OPEN_TIER0` Halves | Peak Ground-Defense Leverage (`FIRE + JOINT`) | $\alpha$ Where Post-Peak Defense Exhausts | $\alpha$ Where `>= 50%` Active `UNHOLDABLE` (`PRE_FIRE_EVAC_REQUIRED`) | Uncond. Mean Leave-By (`1.00x -> 1.43x -> 2.50x -> 4.00x`) | Dominant Physical Regime |
|---|---:|---:|---:|---:|---|---|
| **HI Coastal:** `Lahaina 15:20 HST` (`42`) | **`1.15x`** (`30 -> 12`, `SSP2-4.5` low!) | `0` (congested coastal funnel) | — | **`1.75x`** (`71.4%` unh; `>= 75%` at **`2.50x`**) | `196.2 -> 72.8 -> 68.4 -> 66.9 min` (med `113.3 -> 0.0 min` at `1.15x`) | **Hair-trigger cliff:** `+15%` warming halves open routes; `1.75x` collapses coastal evacuation |
| **HI Coastal:** `Lahaina 15:00 HST` (`44`) | **`2.00x`** (`37 -> 11`) | `0` | — | **`4.00x`** (`79.5%` unh) | `200.9 -> 185.1 -> 66.5 -> 64.7 min` (med -> `0.0 min` at `2.00x`) | `20 min` earlier launch buys `+0.85x`–`+2.25x` climate headroom! |
| **CA Foothill:** `Camp 09:00 PST` (`134`) | `> 4.00x` (`83 -> 47`) | **`8` villages** at `2.00x` | **`3.00x`** (`8 -> 0`) | **`2.50x`** (`53.7%` unh; `64.2%` at `3.00x`) | `182.1 -> 151.6 -> 143.8 -> 140.3 min` (med `97.3 -> 0.0 min` at `1.20x`) | **Coupled-defense interval (`1.75x–2.50x`)** peaks at `8` joint unlocks before saturating at `3.00x` |
| **CA Foothill:** `Camp 08:00 PST` (`137`) | **`2.00x`** (`116 -> 55`) | **`8` villages** at `2.00x` (`& 3.00x`) | `> 4.00x` (`7` at `4.00x`) | **`4.00x`** (`57.7%` unh) | `259.0 -> 182.7 -> 143.0 -> 138.3 min` (med `163.2 -> 0.0 min` at `2.00x`) | `60 min` earlier launch pushes pre-fire tipping point from `2.50x` to `4.00x` |
| **KR Pine:** `Uiseong 12:00 KST` (`60`) | `> 4.00x` (`43 -> 38`) | **`2` villages** at `1.00x` | **`1.15x`** (`2 -> 0`) | `> 4.00x` (`33.3%` unh at `4.00x`) | `296.0 -> 284.4 -> 271.9 -> 265.6 min` | Large valley-scale buffers preserve `66.7%` ground evac., but `k<=2` Forest unlocks saturate early |
| **KR Pine:** `Uiseong 18:00 KST` (`53`) | `> 4.00x` (`42 -> 40`) | **`1` village** at `2.00x` | **`2.50x`** (`1 -> 0`) | `> 4.00x` (`20.8%` unh at `4.00x`) | `338.6 -> 312.3 -> 285.2 -> 269.3 min` | Smooth leave-by contraction (`-69.3 min` by `4.00x`); `79.2%` remain ground-evacuable |

**Cross-Biome Sensitivity Insight (In Simulated Scenarios):** Comparing early vs. late launch times within the same reconstructed event (`Lahaina 15:00` vs. `15:20 HST`; `Camp 08:00` vs. `09:00 PST`) shows that in the simulation, **advancing evacuation triggers by `20–60` minutes expands spread-multiplier tolerance by `+1.50x` to `+2.25x`**—exceeding the fixed `1.20x` (`SSP2-4.5` label) and `1.425x` (`SSP5-8.5` label) sensitivity increments. Conversely, once reconstructed fire timing on the coastal corridor is `25` minutes past ignition (`Lahaina 15:20`), even a **`1.15x`** spread multiplier reduces simulated open routes by half (`30 -> 12`) and median leave-by (`113.3 -> 0.0 min`), indicating **`PRE_FIRE_EVAC_REQUIRED`** rather than post-ignition reactive dispatch in the simulation.

### B.6 Standalone Warming-Sensitivity Certificates (`18 / 18 [VALID]`)

All **`18 / 18`** exported warming-sensitivity certificates (`results/certificates/exp4__climate__*.json`, `1` per cell) passed standalone zero-solver-import verification (`median = 0.5126 s`, `max = 1.4294 s`), documenting concrete **spread-multiplier-driven defense escalation in simulated scenarios**:
- **`Lahaina 15:00 HST` (`v222`, `Hinau St / Honoapiilani Hwy`):** `TIER_2_POLICE_CTM_SMOKE` (`pol=[0, 1]`, `full_abort_safe`, `PNR = 1,502 s` in `HIST`, `1,539 s` in `SSP2-4.5`) **escalates under `SSP5-8.5` into `TIER_1_FOREST_CTM_SMOKE` exact 1-s minimal `k=2` synergy** (`holds = {1: 221 s, 3: 275 s}`, `PNR = outbound @ 965 s`).
- **`Camp 09:00 PST` (`v10116`, `Flatiron Rd`):** `TIER_0_BASELINE` (`v11790` in `HIST`) **escalates to `k=1` Tier 1 Forest hold (`{146: 380 s}`, `PNR = 3,807 s`) under `SSP2-4.5` and to `k=2` synergy (`{679: 3,513 s, 681: 3,413 s}`, `PNR = 1,902 s`) under `SSP5-8.5`**.
- **`Camp 08:00 PST` (`v12606`, `Eden Roc Dr`):** Exact minimal Forest hold increases from `618 s` (`SSP2-4.5`, `PNR = 2,626 s`) to `753 s` (`SSP5-8.5`, `PNR = 2,222 s`).
- **`Lahaina 15:20 HST`:** `TIER_0_BASELINE` (`Honoapiilani Hwy / Keawe St` in `HIST`) **escalates to `k=2` Forest synergy (`Honoapiilani Hwy / Prison St`, `{67: 365 s, 72: 179 s}`) under `SSP2-4.5`** and `k=1` (`Pua Niu Way / Wai Kulu Pl`, `{63: 106 s}`) under `SSP5-8.5`.
- **`Uiseong 12:00 KST`:** Exact 1-s minimal `k=2` synergy (`서변리`, `{15: 585 s, 32: 563 s}`) in `HIST`, `k=1` (`후평리`, `{10: 66 s}`) in `SSP2-4.5`, and `TIER_0_BASELINE` (`장림리`, `full_abort_safe`) in `SSP5-8.5`; **`Uiseong 18:00 KST`:** `관덕리` verified across all `3` scenarios (`PNR = 3,523 / 3,555 / 3,588 s`).

---

## Part C: Exhaustive Verification, Unit Tests, and Honest Limitations

### C.1 Complete Repository Verification Summary (Recomputed from Committed Files)
1. **Standalone Zero-Solver-Import Certificate Audit:** Running `/Users/jp/miniforge3/bin/python verify_coupled_certificate.py results/certificates/*.json` checked **`126 / 126` (`100.0%`, `0` invalid)** certificates across all four experiments (`30` Exp I core + `10` Exp I robust + `14` Exp II CTM/ensemble + `36` Exp III 20k topologies + `18` Exp IV Lahaina + `18` Exp IV Warming-Sensitivity; all `36/36` new Exp IV certificates checked in `8.44 s` total, `0.058 s` median, `1.205 s` max). *(Numbers recomputed from committed files by agents, not checked by an independent person.)*
2. **Full Pytest Regression & Experiment IV Unit Suite:** Running `/Users/jp/miniforge3/bin/pytest -v tests` passed **`57 / 57` (`100.0%`)** tests in `130.42 s`, including all `5` new tests in [`tests/test_exp4_lahaina_and_climate.py`](tests/test_exp4_lahaina_and_climate.py) covering Lahaina real OSM corridors and temporal fire progression, CTM exact mass conservation (`< 1e-6`) and coastal gridlock simulation, warming-sensitivity monotonicity (`0` violations across all 3 reconstructed-timing biomes), recovery metric invariants, and zero-solver-import verification of all `36` `exp4__*.json` certificates.

### C.2 Honest Data-Provenance and Modeling Limitations
1. **Lahaina Fire-Arrival Reconstruction vs. Airborne Infrared Rasters:** Because proprietary high-frequency airborne infrared perimeter rasters for the 8 August 2023 Lahaina wildfire are not publicly distributed, `src/lahaina_loader.py` reconstructs continuous fire-arrival times via thin-plate-spline RBF interpolation over `24` explicitly documented public FSRI Phase 1–2 / MFD / USGS timeline anchors. This conservative RBF buffer yields `580` reached `150 m` cells (`13.05 km²` / `3,225` acres) compared to the ~`8.78 km²` (`2,170` acres) USGS final burned area; local block-times are therefore smooth timeline reconstructions rather than exact parcel-level thermal observations. All Lahaina results are model outputs in simulated scenarios and make no claim about what would have happened to real people (101 people died in the real fire).
2. **Road Geometry Temporal Proxy & Structural Debris:** Present-day OpenStreetMap road geometry serves as the public proxy for 8 August 2023 West Maui roads, and CTM traffic dynamics do not model downed utility poles, power lines, or abandoned vehicles that physically obstructed specific Lahaina town streets (`Front St`, `Lahainaluna Rd`) before flame arrival.
3. **Warming-Scenario Sensitivity Test vs. Real Climate Model Output:** Part B does **not** run climate model (CMIP6 GCM) or mesoscale WRF-SFIRE / FARSITE output; it is strictly a **warming-scenario sensitivity test** applying fixed spread-rate multipliers (`1.20` and `1.425` central, with low/high bounds), spotting-distance scales, and smoke-speed multipliers taken from published literature to historical reconstructed fire-arrival fields. Fuel-type succession, post-fire land-use change, and future road-network expansions are held fixed at present-day conditions.
4. **Intra-Cadence Spotting Limit & Decision-Support Scope:** As demonstrated transparently by the single `1 / 360` residual entrapment on `Lahaina 15:00 HST × HIST` (`m = 2`, spot ignition at `318 s`, road block at `550 s` inside the `300–600 s` telemetry interval), `5`-minute causal telemetry cannot anticipate extreme ember jumps occurring strictly between updates. All WildfireGuardian Tiers 0–2 outputs are mathematically verifiable decision-support certificates intended strictly for **human review** by incident commanders, and do not represent agency adoption, operational approval, or guaranteed field outcomes.
