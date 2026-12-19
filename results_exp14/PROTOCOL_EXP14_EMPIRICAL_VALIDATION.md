# Experiment 14 Pre-Registered Protocol: Multi-Fire Empirical Evacuation Traffic & Route-Decision Validation Beyond Camp Fire

**Protocol Status:** Pre-registered and locked before Phase B simulation execution  
**Branch:** `exp14-empirical-evacuation-validation` (branched from `exp6-pass4-and-certbind` at `ba1266f`)  
**Frozen Invariant Anchor:** Commit `2ae1507` (`src/pass4.py`, `src/pass4_memory.py`, `src/pass4_v3.py`, `src/ctm_traffic.py`, `src/hazard_interface.py`, `data_cache/`, `results/`, `results_exp10/`, `results_exp13/` permanently untouched)  
**Data Provenance Manifest:** `data_exp14/exp14_data_manifest.json` (SHA-256 verified)  
**Honest External Gaps Log:** `NEEDS.md` Section 8  

---

## 1. Scientific Scope & Strict Separation of Two Questions

Experiment 14 tests WildfireGuardian's coupled hazard-traffic-routing-rescue architecture against real empirical wildfire evacuation sensor and survey observations beyond Camp Fire 2018. To prevent any methodological conflation between historical observation and counterfactual intervention, this protocol strictly separates two distinct scientific tracks:

### Track 1: Empirical Hindcast Fidelity (Model vs. Real Sensor Data)
Evaluates how accurately the frozen hydrodynamic engine (`SharedDynamicCTMNetwork`, built on `src/ctm_traffic.py` Daganzo CTM parameters without retuning) under unguided/myopic baseline routing (`S1` static familiar shortest path and `S2` congestion-reactive routing, plus a Carr 2018 empirically calibrated departure-CDF sensitivity check that leaves Layer 3 routing rules untouched) reproduces real measured traffic-detector observations across non-Camp-Fire evacuations:
1. **Congestion-onset timing error (minutes):** Simulated vs. measured first sustained speed drop (`< 75%` of free-flow/routine speed or `< 70 km/h` for `>= 10 min`) across empirically congested stations.
2. **Speed and flow time-series fidelity across ALL matched stations (zero cherry-picking):** Per-station and fire-level median/IQR speed RMSE (`km/h`), peak-congestion (minimum-speed) magnitude error (`km/h`), and Spearman/Pearson correlations of 5-minute speed and normalized flow time series.
3. **Observed fundamental-diagram degradation vs. CTM parameters:** Empirical evacuation vs. routine speed-density curves (`k`, `v`, `q`) compared directly against frozen `src/ctm_traffic.py` (`v_f`, `K_JAM = 135 veh/km/lane`, `q_cap = 1,980 veh/h/lane` motorway), documenting the real-world evacuation capacity drop (`1,229-1,462 veh/h/lane` measured vs. `1,980 veh/h/lane` textbook HCM) honestly.
4. **Directional and corridor flow-share MAE:** Simulated (`S1`, `S2`) vs. measured directional/corridor flow split across competing highway directions/exits (US-101 N vs. US-101 S on Kincade and Glass; I-5 N vs. I-5 S on Silverado; Seosan-Yeongdeok vs. Jungang Expressway on Uiseong-Yeongdeok).
5. **Empirical behavioral & timeline cross-checks:**
   - **2018 Carr Fire Evacuee Survey** (`n = 647` rows, `509` evacuees, Zenodo `4408243`): Empirical mandatory-order-to-departure delay CDF vs. logistic S-curve mobilization (`t_mob in {1800, 3600, 5400} s`), highway vs. arterial/local/rural route shares, GPS navigation adoption (`Q14.4`), vehicles per household (`Q13.7`), and non-driving/vulnerable assistance shares (`Q32.8_4/5`, `Q35.10`).
   - **2025 Uiseong-Andong & Yeongdeok Fire** (read-only KEC Dataset 148 derived VDS archive): Simulated `S1`/`S2` CTM corridor utilization and `PASS-4` road-blockage timing vs. measured VDS blockage-run onsets and `RD1-RD8` official expressway blockage timestamps.
   - **2023 Lahaina Fire** (read-only `data_cache/lahaina/` + 24 UL FSRI / Hawaii AG timeline anchors): Simulated `S1` queue onset and blockage progression along Honoapiilani Hwy (`HI-30`), Lahaina Bypass (`HI-3000`), Lahainaluna Rd, Keawe St, and Front St across `15:00-18:00 HST`.

### Track 2: Counterfactual Locked-Protocol Routing & Exact MILP Rescue Evaluation
Evaluates Experiment 13's exact locked Layer 3 hardened protocol on the newly grounded external fires (`kincade_2019`, `glass_2020`, `silverado_2020`) alongside `uiseong_yeongdeok_2025` with **zero per-fire Layer 3 hyperparameter retuning**:
- **Locked Layer 3 Parameters (identical to Experiment 13):**
  - `RouterConfig()` class defaults remain untouched (`lag_safety_buffer_s = 0.0`, `gate_hold_horizon_s = 0.0`, `survival_margin_discount = 0.0`, `strict_in_network_demand = None`).
  - Runtime locked evaluation config: `lag_safety_buffer_s = 1800.0`, `gate_hold_horizon_s = 300.0`, `n_dispersion_batches = 6`, `gate_prob_threshold = 0.90`, `update_interval_s = 300`, `dt_s = 15`, `knot_step_s = 300`, `min_dwell_s = 600`, `switch_threshold_frac = 0.15`.
  - Corridor-lift reverse routing: `G_lift` with `B = 10` risk buckets (`CorridorLiftConfig`).
  - Assisted-rescue fleet: `FleetConfig(F=4, C_van=8, tau_load=600)` primary plus sweep `F in {2, 4, 8}`, exact HiGHS `solve_milp_deadline_rescue` warm-started with Greedy incumbent at `F = 4`, 100% certified by `verify_td_trips_valid`.
  - Sensor tiers per new California fire: `historical_oracle` (CAL FIRE FRAP burned area perimeter combined with chronological GOES-17 `ABI-L2-FDCC` active-fire progression and documented CHP highway blockages, e.g., Silverado `SR-133`/`SR-241`/`SR-261`) and `pass4_geo_m03` (strictly causal `PASS4G4SpottingAdapter` driven by GOES-17 `ABI-L2-FDCC` + GOES-16 `ABI-L2-CMI` + ERA5-Land `3x3` hourly moisture/wind + MODIS `MOD09A1` NDII + Copernicus 30 m DEM + Exp 8 calibrated spotting kernel).
  - Forecast timing-lag robustness sweep: `lag_shift in {-30, 0, +30} min`.
- **Mandatory Counterfactual Labeling:** Every Track 2 metric (corridor load redistribution, queue spillback reduction at empirically congested PeMS detector stations, simulated entrapment vehicles, leave-by margins, and certified MILP rescue pickups) is strictly a **counterfactual model output in simulated scenarios**. No Track 2 output is claimed as real-world lives saved, and counterfactual `S3`/`S4` flows are never evaluated by claiming they should equal unguided historical `S1` detector counts.

---

## 2. Locked Validation Fires & Evaluation Time Intervals

| Fire ID | Event & Biome | Empirical Sensor / Survey Source | Evaluation Time Interval | Directed OSM Graph | ACS 5-Yr Demographics (`cons_err`) | Satellite / Weather Stack |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| `kincade_2019` | 2019 Kincade Fire (Sonoma County, CA; oak woodland / chaparral / wine-country WUI) | Zenodo `7410114` (24 Caltrans PeMS US-101 5-min stations; `23/24` snapped) | `2019-10-26 09:00-21:00 PDT` (`16:00Z-04:00Z`, `H = 12 h`) | `N = 7,312`, `E = 13,684` (`EPSG:32610`) | `215` origins, `174,250` pop, `37,596` 65+, `20,184` disab, `2,867` zv HH, `2,695` pickup (`0.0`) | GOES-17 FDCC (`1,961` px, `1,928` in burned area), GOES-16 CMI (`31` scans), ERA5 `3x3`, MODIS NDII, CopDEM 30 m |
| `glass_2020` | 2020 Glass Fire (Napa & Sonoma Counties, CA; coastal chaparral / conifer ridge WUI) | Zenodo `7483487` (25 Caltrans PeMS US-101 5-min stations; `23/25` snapped) | `2020-09-28 00:00-12:00 PDT` (`07:00Z-19:00Z`, `H = 12 h`) | `N = 7,110`, `E = 13,336` (`EPSG:32610`) | `138` origins, `134,582` pop, `32,493` 65+, `17,265` disab, `2,987` zv HH, `2,490` pickup (`0.0`) | GOES-17 FDCC (`3,534` px, `3,491` in burned area), GOES-16 CMI (`33` scans), ERA5 `3x3`, MODIS NDII, CopDEM 30 m |
| `silverado_2020` | 2020 Silverado Fire (Irvine / Lake Forest, Orange County, CA; coastal sage / Santa Ana urban WUI) | Zenodo `7500333` (18 Caltrans PeMS I-5 5-min stations; `18/18` snapped) | `2020-10-26 06:30-18:30 PDT` (`13:30Z-01:30Z`, `H = 12 h`) | `N = 17,178`, `E = 25,036` (`EPSG:32611`) | `78` origins, `278,875` pop, `40,654` 65+, `20,494` disab, `3,758` zv HH, `2,514` pickup (`0.0`) | GOES-17 FDCC (`1,157` px, `1,155` in burned area), GOES-16 CMI (`31` scans), ERA5 `3x3`, MODIS NDII, CopDEM 30 m |
| `uiseong_yeongdeok_2025` | 2025 Uiseong-Andong & Yeongdeok Fire (Gyeongbuk, KR; temperate mountain pine) | Read-only KEC Dataset 148 derived VDS archive (`70` active conzones, `150` blockage runs, `RD1-RD8`) | `2025-03-25 14:00-22:00 KST` (`05:00Z-13:00Z`, `H = 8 h`, + Mar 22-27 daily ratios) | `N = 23,158`, `E = 43,826` (`EPSG:5179`, cached Exp 13) | Real HRSL + MOIS 65+ (`47` origins, cached Exp 13) | GK-2A 2-min `L1*` + ERA5 `L2*` + MODIS NDII + Korea DEM (cached Exp 13) |
| `carr_2018` | 2018 Carr Fire (Redding / Shasta County, CA; behavioral survey) | Zenodo `4408243` (`Wong_Carr_Wildfire_Dataset.csv`, `n = 647`, `509` evacuees) | `2018-07-23..08-05` survey responses (`n = 326` paired order-to-departure) | Behavioral validation (no road simulation) | Survey demographics (`32.9%` 65+ HH, `19.7%` disability HH) | N/A (empirical evacuee survey) |
| `lahaina_2023` | 2023 Lahaina Fire (West Maui, HI; coastal C4 grass / downslope wind) | Read-only `data_cache/lahaina/` (24 UL FSRI / Hawaii AG / MFD anchors) | `2023-08-08 15:00-18:00 HST` (`01:00Z-04:00Z`, `H = 3 h` core) | Cached Lahaina graph (`data_cache/lahaina/lahaina_graph.json`) | Maui TIGERweb 2020 + ACS 5-yr (`data_exp13/lahaina_2023/`) | Cached Exp 13 `M03` + UL FSRI anchors |

---

## 3. Pre-Registered Matched Detector Stations & Snapped Directed OSM Edge IDs

All PeMS detector coordinates were snapped strictly to directed OSM mainline highway edges matching the exact highway route number (`US 101` or `I 5`) and travel-direction bearing (`N` or `S`) with hard rejection threshold `snap_distance_m <= 150.0 m`. Across all three California fires, **`64 / 67` stations matched (`max snap = 32.18 m`, `64 / 64` exact Caltrans `ca_meta.csv` lane-count agreement)** and **`3 / 67` unlocated stations (`N1-424573`, `S1-424611`, `L1S / 424611`) were transparently rejected**. All `64` matched directed edges are forcibly included in each fire's `SharedDynamicCTMNetwork` mesh so every matched detector has simulated 5-minute telemetry without cherry-picking.

### 3.1 Kincade Fire 2019 (`kincade_2019`, US-101 Sonoma County; `23/24` matched, `1` rejected)
*Coordinate provenance:* `corridor_ordered_sonoma_us101_dual_loop` (verified South-to-North dual-loop ordering along the 45 km Petaluma-to-Windsor US-101 corridor with `23/23` exact active-lane agreement; explicitly distinguished from explicit VDS IDs in Glass/Silverado). Median snap: `2.11 m`; max snap: `32.18 m`.

| Detector | VDS Anchor | Dir | Snapped OSM Edge (`idx`) | OSM Way ID | Snap Dist (m) | Bearing (deg) | Lanes (PeMS/Meta/OSM) |
| :--- | :--- | :--- | :--- | :--- | ---: | ---: | :--- |
| `L1N` | `406287` | N | `e6603` (`6459`) | `945983392` | 7.47 | 306.5 | `2 / 2 / 3` |
| `L2N` | `406553` | N | `e6830` (`6686`) | `951652488` | 1.42 | 314.0 | `3 / 3 / 3` |
| `L3N` | `406554` | N | `e6829` (`6685`) | `951651044` | 3.96 | 326.3 | `3 / 3 / 3` |
| `L4N` | `406557` | N | `e4367` (`4238`) | `31450980` | 8.88 | 8.5 | `3 / 3 / 3` |
| `L5N` | `406562` | N | `e5579` (`5445`) | `620247508` | 1.10 | 358.6 | `3 / 3 / 3` |
| `L6N` | `401598` | N | `e6738` (`6594`) | `950281054` | 1.62 | 0.3 | `3 / 3 / 3` |
| `L7N` | `401602` | N | `e5948` (`5812`) | `693686496` | 3.92 | 8.1 | `3 / 3 / 3` |
| `L8N` | `402129` | N | `e4590` (`4461`) | `48046705` | 2.47 | 331.7 | `3 / 3 / 3` |
| `L9N` | `409674` | N | `e5599` (`5465`) | `620247528` | 0.79 | 356.0 | `3 / 3 / 3` |
| `L10N` | `409673` | N | `e6632` (`6488`) | `948898628` | 32.18 | 320.9 | `3 / 3 / 3` |
| `L11N` | `409668` | N | `e2302` (`2183`) | `948580915` | 0.64 | 312.0 | `3 / 3 / 3` |
| `L12N` | `409678` | N | `e12011` (`11809`) | `945992361` | 4.28 | 323.6 | `3 / 3 / 3` |
| `L2S` | `416620` | S | `e6839` (`6695`) | `951652490` | 0.43 | 134.1 | `3 / 3 / 3` |
| `L3S` | `406577` | S | `e4580` (`4451`) | `48046695` | 1.06 | 146.2 | `3 / 3 / 3` |
| `L4S` | `409712` | S | `e5520` (`5386`) | `620247417` | 0.31 | 191.1 | `3 / 3 / 3` |
| `L5S` | `401766` | S | `e4664` (`4535`) | `123741514` | 0.95 | 179.1 | `3 / 3 / 3` |
| `L6S` | `401601` | S | `e6749` (`6605`) | `950688919` | 24.27 | 164.4 | `3 / 3 / 3` |
| `L7S` | `401599` | S | `e6712` (`6568`) | `950045054` | 5.14 | 180.2 | `3 / 3 / 3` |
| `L8S` | `402126` | S | `e8614` (`8470`) | `1390285880` | 0.88 | 163.3 | `3 / 3 / 3` |
| `L9S` | `409722` | S | `e6640` (`6496`) | `948898631` | 7.48 | 160.3 | `3 / 3 / 3` |
| `L10S` | `409733` | S | `e6612` (`6468`) | `948580913` | 2.44 | 132.4 | `3 / 3 / 3` |
| `L11S` | `409728` | S | `e12025` (`11823`) | `947239168` | 2.11 | 144.0 | `3 / 3 / 3` |
| `L12S` | `410545` | S | `e12070` (`11868`) | `1077664181` | 0.23 | 143.4 | `2 / 2 / 2` |

*Rejected (`1`):* `L1S` (`424611`, absent in `ca_meta.csv`).

### 3.2 Glass Fire 2020 (`glass_2020`, US-101 Sonoma County; `23/25` matched, `2` rejected)
*Coordinate provenance:* `exact_pems_vds_id_ca_meta` (NFPA FPRF `RFWUI-NITY3report.pdf` Table 5 + `ca_meta.csv`). Median snap: `1.63 m`; max snap: `32.18 m`.

| Detector | PeMS VDS | Dir | Snapped OSM Edge (`idx`) | OSM Way ID | Snap Dist (m) | Bearing (deg) | Lanes (PeMS/Meta/OSM) |
| :--- | :--- | :--- | :--- | :--- | ---: | ---: | :--- |
| `N2-415667` | `415667` | N | `e3767` (`3639`) | `186409232` | 1.63 | 310.6 | `2 / 2 / 3` |
| `N3-406287` | `406287` | N | `e5357` (`5149`) | `945983392` | 7.47 | 306.5 | `2 / 2 / 3` |
| `N4-406553` | `406553` | N | `e5523` (`5315`) | `951652488` | 1.42 | 314.0 | `3 / 3 / 3` |
| `N5-406554` | `406554` | N | `e5522` (`5314`) | `951651044` | 3.96 | 326.3 | `3 / 3 / 3` |
| `N6-406557` | `406557` | N | `e3306` (`3178`) | `31450980` | 8.88 | 8.5 | `3 / 3 / 3` |
| `N7-406562` | `406562` | N | `e4471` (`4273`) | `620247508` | 1.10 | 358.6 | `3 / 3 / 3` |
| `N8-401598` | `401598` | N | `e5431` (`5223`) | `950281054` | 1.62 | 0.3 | `3 / 3 / 3` |
| `N9-401602` | `401602` | N | `e4782` (`4582`) | `693686496` | 3.92 | 8.1 | `3 / 3 / 3` |
| `N10-402129` | `402129` | N | `e3535` (`3407`) | `48046705` | 2.47 | 331.7 | `3 / 3 / 3` |
| `N11-409674` | `409674` | N | `e10211` (`9957`) | `620247528` | 0.79 | 356.0 | `3 / 3 / 3` |
| `N12-409673` | `409673` | N | `e10750` (`10496`) | `948898628` | 32.18 | 320.9 | `3 / 3 / 3` |
| `N13-409668` | `409668` | N | `e10729` (`10475`) | `948580915` | 0.64 | 312.0 | `3 / 3 / 3` |
| `S2-416620` | `416620` | S | `e5532` (`5324`) | `951652490` | 0.43 | 134.1 | `3 / 3 / 3` |
| `S3-406577` | `406577` | S | `e3526` (`3398`) | `48046695` | 1.06 | 146.2 | `3 / 3 / 3` |
| `S4-409712` | `409712` | S | `e4412` (`4214`) | `620247417` | 0.31 | 191.1 | `3 / 3 / 3` |
| `S5-401766` | `401766` | S | `e3613` (`3485`) | `123741514` | 0.95 | 179.1 | `3 / 3 / 3` |
| `S6-401601` | `401601` | S | `e5442` (`5234`) | `950688919` | 24.27 | 164.4 | `3 / 3 / 3` |
| `S7-401599` | `401599` | S | `e5405` (`5197`) | `950045054` | 5.14 | 180.2 | `3 / 3 / 3` |
| `S8-402126` | `402126` | S | `e7024` (`6816`) | `1390285880` | 0.88 | 163.3 | `3 / 3 / 3` |
| `S9-409722` | `409722` | S | `e10758` (`10504`) | `948898631` | 7.48 | 160.3 | `3 / 3 / 3` |
| `S10-409733` | `409733` | S | `e10725` (`10471`) | `948580913` | 2.44 | 132.4 | `3 / 3 / 3` |
| `S11-409728` | `409728` | S | `e10697` (`10443`) | `947239168` | 2.11 | 144.0 | `3 / 3 / 3` |
| `S12-410545` | `410545` | S | `e10913` (`10659`) | `1077664181` | 0.23 | 143.4 | `2 / 2 / 2` |

*Rejected (`2`):* `N1-424573` and `S1-424611` (absent in `ca_meta.csv`).

### 3.3 Silverado Fire 2020 (`silverado_2020`, I-5 Orange County; `18/18` matched, `0` rejected)
*Coordinate provenance:* `exact_pems_vds_id_ca_meta` (NFPA FPRF `RFWUI-NITY3report.pdf` Table 13 + `ca_meta.csv`). Median snap: `3.73 m`; max snap: `21.37 m`. Note: OSM `lanes` on Orange County I-5 includes `1-2` HOV/carpool lanes reported separately by Caltrans PeMS (`HV` stations vs. mainline `ML` stations), explaining why OSM lanes exceed mainline PeMS lanes by `+1` to `+2` while `ca_meta.csv` mainline lanes match PeMS `18/18`.

| Detector | PeMS VDS | Dir | Milepost | Snapped OSM Edge (`idx`) | OSM Way ID | Snap Dist (m) | Bearing (deg) | Lanes (PeMS/Meta/OSM) |
| :--- | :--- | :--- | ---: | :--- | :--- | ---: | ---: | :--- |
| `L1N` | `1211107` | N | 84.518 | `e3072` (`3072`) | `124165078` | 4.60 | 9.4 | `4 / 4 / 5` |
| `L2N` | `1204472` | N | 85.308 | `e7456` (`7446`) | `493139849` | 3.45 | 359.1 | `4 / 4 / 5` |
| `L3N` | `1204586` | N | 89.888 | `e8225` (`8195`) | `993856990` | 4.01 | 302.1 | `6 / 6 / 7` |
| `L4N` | `1204672` | N | 92.258 | `e7438` (`7428`) | `493139833` | 2.32 | 322.0 | `5 / 5 / 7` |
| `L5N` | `1204861` | N | 96.308 | `e10699` (`10665`) | `30086015` | 1.45 | 317.0 | `5 / 5 / 6` |
| `L6N` | `1204924` | N | 97.338 | `e17613` (`17579`) | `627353551` | 1.59 | 331.5 | `5 / 5 / 6` |
| `L7N` | `1204982` | N | 98.818 | `e18783` (`18749`) | `839043264` | 4.12 | 324.7 | `5 / 5 / 6` |
| `L8N` | `1205135` | N | 101.491 | `e10795` (`10761`) | `32150982` | 6.27 | 307.6 | `5 / 5 / 6` |
| `L9N` | `1205175` | N | 103.051 | `e17641` (`17607`) | `658219594` | 4.56 | 322.7 | `5 / 5 / 7` |
| `L1S` | `1204458` | S | 84.105 | `e3075` (`3075`) | `124165081` | 14.92 | 173.0 | `6 / 6 / 7` |
| `L2S` | `1204565` | S | 89.455 | `e8195` (`8174`) | `970096357` | 2.05 | 123.4 | `5 / 5 / 6` |
| `L3S` | `1204621` | S | 90.895 | `e2720` (`2720`) | `32140555` | 2.82 | 136.4 | `5 / 5 / 7` |
| `L4S` | `1204701` | S | 93.145 | `e3128` (`3128`) | `172241441` | 6.53 | 147.1 | `6 / 6 / 7` |
| `L5S` | `1204841` | S | 95.885 | `e18556` (`18522`) | `777428650` | 11.29 | 156.6 | `5 / 5 / 6` |
| `L6S` | `1204904` | S | 97.035 | `e18755` (`18721`) | `838221734` | 1.45 | 152.2 | `5 / 5 / 6` |
| `L7S` | `1205105` | S | 100.288 | `e19776` (`19742`) | `1342424103` | 1.96 | 129.3 | `5 / 5 / 8` |
| `L8S` | `1205182` | S | 103.088 | `e20024` (`19990`) | `1415420812` | 21.37 | 157.4 | `5 / 5 / 6` |
| `L9S` | `1205230` | S | 104.088 | `e18133` (`18099`) | `759939616` | 2.30 | 118.2 | `5 / 5 / 5` |

---

## 4. Hard Verification Gates (Locked Before Phase B)

Every run and artifact produced in Phase B must pass all four pre-registered verification gates:

1. **Gate `G1` (Physical & Mathematical Invariants):**
   - CTM mass conservation relative error `< 1e-12` on 100% of runs.
   - `0` civilian FIFO violations and `0` VAN FIFO violations.
   - `0` `CIV <= VAN <= ENG` passability monotonicity violations.
   - `0` false last-exit lockouts.
   - `0` VAN entrapments.
   - `100%` edge-by-edge `verify_td_trips_valid` trip certification across all MILP rescue schedules.
   - `0` diffs against commit `2ae1507` on all permanently frozen paths (`src/pass4.py`, `src/pass4_memory.py`, `src/pass4_v3.py`, `src/ctm_traffic.py`, `src/hazard_interface.py`, `data_cache/`, `results/`, `results_exp10/`, `results_exp13/`).
   - `0` Layer 1/2 wildfire-physics imports in `src/dynamic_router.py` and `src/corridor_lift_router.py` (verified via AST inspection).
   - `RouterConfig()` default values untouched (`lag_safety_buffer_s == 0.0`, `gate_hold_horizon_s == 0.0`, `survival_margin_discount == 0.0`, `strict_in_network_demand is None`).

2. **Gate `G2` (Contention-Free 1-Core Operational Latency):**
   - Under strict single-thread environment pinning (`OMP/OPENBLAS/MKL/VECLIB/NUMEXPR_NUM_THREADS=1`), full-graph `S4` routing update latency `<= 10.0 s` and `G_lift` (`B = 10`) reverse routing latency `<= 1.0 s` on every new external fire graph (`kincade_2019`, `glass_2020`, `silverado_2020`).

3. **Gate `G3` (Out-of-Sample Safety & MILP Dominance Without Retuning):**
   - Zero per-fire Layer 3 hyperparameter retuning across all fires.
   - `S4_entrapped <= S3_entrapped + 1e-6` on `100%` of new external `(fire, tier, lag_shift in {-30, 0, +30} min)` runs.
   - `MILP(S4) >= MILP(S3)` across `F in {2, 4, 8}` and `MILP >= Greedy` at `F = 4` on `100%` of new external `(fire, tier)` pairs.

4. **Gate `G4` (Honest Empirical Hindcast Reporting):**
   - Report ALL `64` matched California PeMS stations (zero cherry-picking of best detectors), including median/IQR speed RMSE (`km/h`), peak-congestion magnitude error (`km/h`), normalized flow and speed Spearman/Pearson correlations, congestion-onset timing error (`min`), observed vs. CTM fundamental-diagram speed/capacity shift, and directional/corridor flow-share MAE (`S1` and `S2` vs. measured detectors).
   - Openly document physical divergences caused by non-evacuee background through-traffic on US-101/I-5, textbook HCM vs. wildfire-evacuation lane capacity (`1,980` vs. `1,229-1,462 veh/h/lane`), Caltrans ramp metering, unmodeled police contraflow, and mid-evacuation roadway collisions (e.g., Glass Fire `00:41 PDT` collision at `N13-409668`).
