# Experiment 19 Report: Global Zero-Shot 5-Biome Expansion (`n = 10 -> 14`), 3 Geostationary Constellations, and Fail-Closed Real-Data PeMS D7 Track

**Branch:** `exp19-global-zero-shot-5biome` (branched cleanly off commit `84a796e`, `exp18-adaptive-multiepoch-cartography`)  
**Author:** Siyeong Park  
**Date:** 2026-12-25  
**Protocol Reference:** `results_exp19/PROTOCOL_EXP19_GLOBAL_ZERO_SHOT.md` (pre-registered prior to executing Step 2 benchmarks)  
**Machine-Readable Provenance & Results:** `results_exp19/data_manifest.json` (`37` verified real files across `4` fires), `results_exp19/global_14fire_5biome_summary.json`, `results_exp19/vulnerability_regimes_14fire_origins.csv` (`2,804` feasible origins), `results_exp19/pems_d7_validation_summary.json`, `results_exp19/NEEDS.md`.

> **Mandatory Scope & Reconstructed-Scenario Disclaimer:** All routing, Cell Transmission Model (CTM), leave-by, time-expanded max-flow, min-cut certificate, and MILP assisted-evacuation metrics reported below are **model outputs on reconstructed fire timing in simulated scenarios**. They represent counterfactual engineering evaluations of evacuation graph dynamics and must never be interpreted as claims of real-world lives saved. Every input dataset is verified real observational data (`results_exp19/data_manifest.json`); zero synthetic perimeters, synthetic thermal hotspots, synthetic weather fields, or synthetic traffic speeds were generated. All gated historical traffic feeds requiring authenticated portal login failed closed and are documented verbatim in `results_exp19/NEEDS.md`.

---

## 1. Executive Summary & Hard Verification Gates (`G0`–`G3`)

Experiment 19 subjects the **frozen Experiment 18 Capstone architecture** (`C4_AMR_Graph`, `PASS4V3Config.g4_asymmetric_physical()`, `EXP8_CALIBRATED_SPOTTING_CFG`, `lag_safety_buffer_s = 1800`, `jam_mult_threshold = 2.5`, LOFO `cap_scale = 0.76`) to a **strictly zero-shot global stress test** across four previously unseen real wildfires spanning four countries (`US`, `KR`, `CA`, `AU`), three geostationary weather-satellite constellations (`GOES-18/19`, `GK-2A`, and newly integrated `Himawari-9`), and expanding the cross-biome evacuation atlas from 3 biomes (`n = 10`) to **5 biomes (`n = 14` fires, `2,804` feasible community origins, `1.134M` residents, `554k` vehicles, `42` stdlib-verified min-cut certificates)**.

No existing file in `src/` and no frozen Experiment 1–18 configuration was edited. The sole new module under `src/` is `src/satellite/himawari9_ahi_reader.py`, a pure L1B Band 7 (`3.9 um`) / Band 14 (`11.2 um`) JMA Himawari Standard Data (HSD) brightness-temperature decoder emitting the exact 5-key GOES/GK-2A schema directly into frozen M03.

| Hard Gate | Verification Criterion | Verified Result | Status |
|---|---|---|---|
| **G0 (Real-Data Provenance)** | 100% of ingested files in `data_manifest.json` have verifiable real external URLs + SHA-256 checksums, `is_synthetic: false`, `0` synthetic generators; gated feeds fail closed in `NEEDS.md`. | `37/37` real files across `4` fires cryptographically verified (`test_exp19_data_manifest_if_present`); PeMS D7 & KEC VDS cleanly fail-closed in `results_exp19/NEEDS.md`. | **PASS** |
| **G1 (Physical & Numerical Invariants)** | `max_mass_err <= 1e-12`, `0` FIFO / monotonicity / van-entrapment / unsafe-overestimate / AMR-drift / cut-false-disconnection violations, `100%` valid stdlib min-cut & MILP edge certificates. | `max_mass_err = 6.06e-14`, `0` FIFO, `0` monotonicity, `0` van entrapments, `0` unsafe leave-by overestimates, `max_amr_drift = 0.0` vs dense `C3`, `0` false disconnections across `100` mid-corridor cuts (`t = 0, 1800 s`), `42/42` stdlib min-cut certificates valid. | **PASS** |
| **G2 (Zero-Retuning Audit)** | `git diff 84a796e -- src/` empty for all existing files; only additive file under `src/` is `src/satellite/himawari9_ahi_reader.py`; zero edits to `results_exp1..18` / `data_exp1..18`. | `git diff 84a796e -- src/` completely empty; sole untracked/new `src/` file is `src/satellite/himawari9_ahi_reader.py` (AST-verified zero routing imports). | **PASS** |
| **G3 (Regression Integrity)** | Full `pytest` suite passes (`>= 259` existing tests + new Himawari-9, G0 manifest, and PeMS D7 schema tests). | `266 passed, 0 failed` (`259` existing + `7` new Exp 19 tests). | **PASS** |

---

## 2. Real-Data Corpus & Provenance (`n = 4` Unseen Fires + Fail-Closed PeMS D7 Track)

All four pre-registered unseen wildfires met every real-data provenance requirement; `sandy_2026` was retained as Fire 11 because all 8 timed CAL FIRE / FIRIS airborne heat perimeters (`183.86 -> 2,182.79 ac`), dual GOES-18 and GOES-19 5-min `ABI-L1b-RadC` archives (`114 + 114` scans), NOAA-20 VIIRS 375 m detections, ERA5, CopDEM 30 m, MODIS NDII, and US Census ACS 2024 5-year tract demographics were publicly retrieved and verified.

| # | Fire ID | Biome (5-Biome Atlas) | Graph (`N` / `E`) | Origins / Pop | Geostationary Feed (`scans`, `max T_MIR`) | Polar VIIRS (`n`, `GEO lead`) | Burned-Area Perimeter Source |
|---:|---|---|---:|---:|---|---|---|
| 11 | `sandy_2026` (Simi Valley, CA, US) | Chaparral/Timber Foothill Canyons (CA) | `7,085` / `14,793` | `222` / `150,332` (ACS 2024) | GOES-18 (`114`, `394.1 K`) & GOES-19 (`114`, `386.1 K`), `899` M03 det. | `48` NOAA S3 (`+128.8 min` GEO lead) | 8 timed CAL FIRE / FIRIS polygons (`183.9 -> 2,182.8 ac`) |
| 12 | `sancheong_2025` (Jirisan, KR) | Temperate Mountain Pine (KR) | `4,569` / `9,510` | `289` / `14,230` (KOSIS) | GK-2A 2-min `AMI-L1B-LA` (`353`, `367.1 K`), `716` M03 det. | `347` FIRMS (`+596.6 min` GEO lead) | Sentinel-2 L2A 20 m `dNBR` (`623.4 ha` high-severity core*) |
| 13 | `jasper_2024` (Jasper, AB, CA) | **Boreal / Subalpine Montane Conifer (CA)** *(New Biome 4)* | `886` / `1,806` | `138` / `25,000` (Parks Canada AAR) | GOES-18 10-min `ABI-L1b-RadF` (`90`, `411.0 K`), `752` M03 det. | `1,926` NOAA S3 (`+465.0 min` GEO lead) | NRCan `NBAC_2024_3` (`GID='2024_451'`, `31,644.6 ha`) + AAR Hwy 93N / 16E blockages |
| 14 | `pomonal_2024` (Grampians, VIC, AU) | **Dry Sclerophyll Eucalypt Woodland (AU)** *(New Biome 5)* | `4,095` / `8,704` | `114` / `2,126` (ABS 2021) | **Himawari-9 10-min `AHI-L1b-FLDK`** (`66`, `400.1 K`), `401` M03 det. *(New Constellation 3)* | `109` DEA (`+7.0 min` first lead; bridges `9.6 h` blackout) | DataVic DEECA `fire_history` (`W202413021` Bellfield, `2,221.9 ha`) |

*\*Data-scope transparency note on `sancheong_2025`:* The automated Sentinel-2 L2A `dNBR` polygon (`623.4 ha`) covers the high-severity overlap inside tile `T52SCE` on cloud-free `2025-03-14/17` vs `2025-04-11` imagery, whereas the cumulative multi-day Korea Forest Service (KFS) burned-area boundary across Sancheong-gun and Hadong-gun reached `3,397 ha`. All 34 Oracle-burned road edges and 716 real GK-2A 2-min M03 detections come strictly from real observations; an official KFS GIS vector shapefile upgrade is documented in `results_exp19/NEEDS.md`.

### Fail-Closed Gated Traffic Feeds (`palisades_2025_pems_d7`, `sandy_2026_pems_d7`, `sancheong_2025_kec_vds`)
Live probing on `2026-12-25` confirmed that Caltrans PeMS public unauthenticated feeds (`https://pems.dot.ca.gov/feeds/clhouse/d07/` and `/feeds/D7/Data/5min/`) expose only rolling recent months (`2026/11`–`2026/12` and current day) and return HTTP `404` for historical `2025/01` and `2026/05`. Similarly, KEC historical VDS (`data.ex.co.kr`) ignores historical `sumDate` without a registered `EX_API_KEY`. In strict compliance with the hard real-data-only policy, no login walls were bypassed and zero synthetic traffic speeds were generated. `scripts/run_exp19_pems_d7.py` verified `94` Palisades District 7 stations (`I-10`, `I-405`) and `77` Simi Valley stations (`SR-118`) in `ca_meta.csv`, verified schema parity with `data_exp14/*/pems_parsed.json` via unit test, wrote `results_exp19/pems_d7_validation_summary.json` (`overall_status: BLOCKED_REQUIRES_PEMS_PORTAL_LOGIN`), logged exact manual drop-in instructions in `results_exp19/NEEDS.md`, and omitted `fig4_palisades_pems_d7_validation`.

---

## 3. Zero-Shot Performance Across All 4 Unseen Fires (Model Outputs on Reconstructed Fire Timing in Simulated Scenarios)

### 3.1 Identical-Physics `Ref_Full` Replay, Rat-Running Suppression, MILP Rescue, and 1-Core Latency

Table 2 compares frozen `C4_AMR_Graph` against `Ref_Full`, `Arm_B_Macro_Shortcuts`, `C0_ArmC_Baseline` (Exp 17 1-hop), and `C3_ArmC_Plus` (dense Exp 18) under both **Historical Oracle** and **Causal Geostationary M03** hazard feeds (`S3` evacuation arrival rate, `S2` residential-shortcut rat-running `veh-h`, `S4` MILP assisted residents transported with `0` van entrapments and `100%` edge-certified schedules, and strictly sequential 1-core live coupled latency).

| Fire ID | Hazard Tier | `Ref_Full` `S3` Arr. | `Arm_B` `S3` Arr. | `C0` `S3` Arr. | `C3` / `C4_AMR` `S3` Arr. | `C4` vs `C3` Drift | `S2` Rat-Running (`Arm_B -> C4`, `veh-h`) | `C4` MILP `S4` (Cert.) | 1-Core Latency (`Ref -> C4`, `ms`) |
|---|---|---:|---:|---:|---:|---:|---|---:|---:|
| `sandy_2026` | Oracle | `99.00%` | `99.00%` | `99.00%` | **`99.00%`** | `0.0` | `703.2 -> 0.0` (`-100.0%`) | `726/2,294` (`100%`) | `53.4 -> 36.1` (`1.48x`) |
| `sandy_2026` | GOES-18/19 M03 | `96.49%` | `93.00%` | `91.36%` | **`95.25%`** | `0.0` | `663.6 -> 26.0` (`-96.1%`) | `507/2,294` (`100%`) | — |
| `sancheong_2025` | Oracle | `99.03%` | `96.17%` | `96.17%` | **`99.03%`** | `0.0` | `11.6 -> 0.3` (`-97.4%`) | `271/489` (`100%`) | `30.8 -> 30.2` (`1.02x`) |
| `sancheong_2025` | GK-2A 2-min M03 | `97.86%` | `95.13%` | `95.13%` | **`97.98%`** | `0.0` | `16.2 -> 0.9` (`-94.4%`) | `234/489` (`100%`) | — |
| `jasper_2024` | Oracle | `74.36%` | `72.95%` | `74.87%` | **`74.22%`** | `0.0` | `40.3 -> 45.6` (`+13.2%`*) | `73/368` (`100%`) | `14.5 -> 16.1` (`0.90x`) |
| `jasper_2024` | GOES-18 10-min M03 | `65.12%` | `66.63%` | `63.23%` | **`63.52%`** | `0.0` | `44.2 -> 39.6` (`-10.4%`) | `62/368` (`100%`) | — |
| `pomonal_2024` | Oracle | `100.00%` | `100.00%` | `100.00%` | **`100.00%`** | `0.0` | `3.4 -> 0.0` (`-100.0%`) | `47/115` (`100%`) | `39.1 -> 25.8` (`1.52x`) |
| `pomonal_2024` | Himawari-9 10-min M03 | `100.00%` | `99.35%` | `99.38%` | **`100.00%`** | `0.0` | `3.4 -> 0.0` (`-100.0%`) | `44/115` (`100%`) | — |
| `pomonal_2024` | Polar VIIRS Only | `99.99%` | `95.08%` | `95.17%` | **`99.99%`** | `0.0` | `3.4 -> 0.0` (`-100.0%`) | `44/115` (`100%`) | — |

*\*Honest single-throat nuance on `jasper_2024`:* With Icefields Parkway (Hwy 93N) and Yellowhead Highway East (Hwy 16E) blocked and `25,000` evacuees funneled into a single open mountain exit (`Yellowhead Highway 16 West`), Jasper's severe town-center congestion legitimately triggers `C4_AMR_Graph`'s congestion-gated local bypass (`Connaught Dr`), yielding `45.6 veh-h` (Oracle) / `39.6 veh-h` (M03) — comparable to `Ref_Full` (`37.9` / `39.2 veh-h`) — while outperforming `Arm_B` by `+1.27 pp` under Oracle (`74.22%` vs `72.95%`). Under causal GOES-18 M03 on Jasper, `C4_AMR_Graph` (`63.52%`) slightly trails `Ref_Full` (`65.12%`, `-1.60 pp`) and `Arm_B` (`66.63%`, `-3.11 pp`) while beating `C0` (`63.23%`). On the small `N = 886` Jasper graph, dual-map overhead adds `1.6 ms` (`14.5 -> 16.1 ms`, `0.90x`), still `6.2x` below the `100 ms` operational real-time budget. Across all 14 fires (including the 3 Exp 14 California networks newly timed under identical 1-core conditions: `kincade_2019` `63.1 ms` `1.83x`, `glass_2020` `57.9 ms` `1.96x`, `silverado_2020` `98.8 ms` `1.24x`), **14/14 fires run strictly under `100 ms` on a single core** (`4.2–98.8 ms`, CTM cell compression `43.7%–84.7%` on the 4 new fires).

### 3.2 Zero-Shot LOFO `cap_scale = 0.76` Sensitivity (`C4_AMR_Graph` vs `Arm_B`)

Under frozen LOFO `cap_scale = 0.76` (applied zero-shot to all 4 unseen fires):
- `sandy_2026`: Oracle `C4 = 99.00%` (`0.0 veh-h` rat-running) vs `Arm_B = 99.00%` (`1,056.3 veh-h`); M03 `C4 = 86.54%` (`14.9 veh-h`, `32.7` entrapped) vs `Arm_B = 90.42%` (`795.1 veh-h`, `28.0` entrapped) — an explicit `-3.88 pp` arrival vs `53.4x` rat-running reduction trade-off under simultaneous M03 uncertainty and 24% capacity degradation.
- `sancheong_2025`: Oracle `C4 = 99.03%` (`0.3 veh-h`) vs `Arm_B = 96.17%` (`8.0 veh-h`); M03 `C4 = 97.98%` (`0.5 veh-h`) vs `Arm_B = 95.13%` (`66.2 veh-h`) — `C4` dominates on both arrival (`+2.85 pp`) and rat-running (`-99.2%`).
- `jasper_2024`: Oracle `C4 = 65.90%` (`17.0 veh-h`) vs `Arm_B = 65.83%` (`20.6 veh-h`); M03 `C4 = 58.11%` (`12.9 veh-h`) vs `Arm_B = 59.31%` (`17.1 veh-h`).
- `pomonal_2024`: Oracle `C4 = 100.00%` (`0.0 veh-h`) vs `Arm_B = 100.00%` (`3.5 veh-h`); Himawari-9 M03 `C4 = 100.00%` (`0.0 veh-h`) vs `Arm_B = 99.35%` (`9.4 veh-h`); Polar VIIRS `C4 = 99.99%` (`0.0 veh-h`) vs `Arm_B = 95.09%` (`9.4 veh-h`).

### 3.3 Controlled Mid-Corridor Blockage Stress Tests (`100` Cuts x `2` Epochs = `200` Evaluations)

| Fire ID | Cuts Tested | Intact Spurious Shortcut Unlocks (`Arm_B` / `C0` / `C4`) | `t = 0 s` False Disconnections (`Arm_A` / `C0` / `C3` / `C4`) | `t = 1800 s` False Disconnections (`Arm_A` / `C0` / `C3` / `C4`) | `C4` Unsafe Overestimates |
|---|---:|---:|---:|---:|---:|
| `sandy_2026` | `25` | `1,461` / `18` / **`0`** | `25` / `0` / `0` / **`0`** | `25` / `0` / `0` / **`0`** | **`0`** |
| `sancheong_2025` | `25` | `525` / `11` / **`0`** | `150` / **`50`** / `0` / **`0`** | `150` / **`50`** / `0` / **`0`** | **`0`** |
| `jasper_2024` | `25` | `131` / `0` / **`0`** | `13` / `0` / `0` / **`0`** | `13` / `0` / `0` / **`0`** | **`0`** |
| `pomonal_2024` | `25` | `350` / `19` / **`0`** | `25` / `0` / `0` / **`0`** | `25` / `0` / `0` / **`0`** | **`0`** |
| **Pooled 4-Fire Zero-Shot Total** | **`100`** | **`2,467` / `48` / `0`** | **`213` / `50` / `0` / `0`** | **`213` / `50` / `0` / `0`** | **`0`** |

On `sancheong_2025` (a multi-hop Korean mountain valley topology), Exp 17 `C0` (1-hop portal recovery) suffered **`50` false origin disconnections** at both `t = 0 s` and `t = 1800 s`, whereas frozen Exp 18 `C2/C3/C4_AMR_Graph` multi-hop connected-component closure achieved **`0` false disconnections**, **`0` unsafe overestimates**, and **`0` spurious intact-network shortcut unlocks** across all 100 cuts (`200` cut-epoch evaluations).

---

## 4. Himawari-9 10-min Geostationary Integration & Pomonal 2024 Polar-Blackout Ablation

Using `src/satellite/himawari9_ahi_reader.py`, all `66/66` full-disk 10-minute Himawari-9 AHI Band 7 (`3.9 um`) and Band 14 (`11.2 um`) observations over `2024-02-13T01:09Z–12:09Z` (`12:09–23:09 AEDT`) were decoded from real JMA HSD binary segments (`max_Tmir = 400.13 K`, `401` active-fire pixel detections across `49` active scans: `246` absolute + `155` contextual) and fed directly into frozen M03 with zero threshold changes.

![Real Himawari-9 10-min L1B vs. Polar VIIRS Timeline and Rescue Impact on Pomonal 2024](figures/fig2_himawari9_pomonal_m03_rescue.png)

The Pomonal 2024 ablation reveals a **two-layer defense mechanism** (Figure 2):
1. **Real 9.58-Hour Polar VIIRS Evening Blackout:** S-NPP and NOAA-20 passed over the Grampians three times in the early afternoon (`03:16Z`, `04:00Z`, `04:55Z` = `14:16–15:55 AEDT`, just `7.0 min` after Himawari-9's first M03 trigger at `03:09:07Z`), and then had **zero overpasses for `9.58` hours (`04:55Z -> 14:30Z`, `15:55 -> 01:30+1 AEDT`)** during the peak afternoon/evening burnover into Pomonal. Himawari-9 continuously refreshed active fire detections every 10 minutes (`49` active scans) throughout the entire blackout.
2. **Router-Dependent Rescue:** Because the lucky early-afternoon VIIRS passes seeded the forward spotting envelope early, both Himawari-9 M03 and polar-only VIIRS achieved `100%` burned-road recall (`188/188` edges, median warning lead `120.25 min` vs reconstructed Oracle arrival). However, during the 9.6-hour evening polar blackout, baseline/1-hop routers suffered substantial degradation under polar-only VIIRS: **Himawari-9 M03 rescued `Arm_B` by `+4.27 pp` (`95.08% -> 99.35%`, cutting simulated entrapped vehicles by `-81.8%`, `22.0 -> 4.0`) and `C0` by `+4.21 pp` (`95.17% -> 99.38%`, `21.8 -> 3.9`)**. Frozen `C4_AMR_Graph` achieved **`100.00%` arrival (`0.0` entrapped)** under Himawari-9 M03 and `99.99%` (`0.1` entrapped) under polar-only VIIRS, confirming complementary value between continuous geostationary sensing and multi-hop safe routing.
3. **Cross-Constellation Early-Detection Lead Across All 4 Fires:** Whenever ignition occurred between polar overpasses, geostationary sensing delivered multi-hour causal leads over polar VIIRS: **`+596.6 min` (`+9.94 h`)** for GK-2A 2-min on `sancheong_2025`, **`+465.0 min` (`+7.75 h`)** for GOES-18 10-min on `jasper_2024`, **`+128.8 min` (`+2.15 h`)** for GOES-18/19 5-min on `sandy_2026`, and **`+7.0 min`** initial lead (plus `9.6 h` continuous evening coverage) for Himawari-9 10-min on `pomonal_2024`.

---

## 5. Pillar 3 Global 14-Fire, 5-Biome Escape-Margin Cartography (`2,804` Feasible Origins)

Merging the 4 unseen Exp 19 fires plus the 3 newly Pillar-3-cartographed Exp 14 California fires (`kincade_2019`, `glass_2020`, `silverado_2020`) with the frozen 7-fire Exp 18 atlas yields a unified **14-fire, 5-biome environmental evacuation atlas** (`2,804` feasible origins, `600` blocked at `t = 0`, `42/42` stdlib-verified min-cut certificates, `0` unsafe leave-by overestimates).

![14-Fire 5-Biome Regime Classification and Cross-Biome Structural Regime Shift](figures/fig1_5biome_regime_shift.png)

| Biome (5-Biome Atlas) | Fires (`n`) | Feasible Origins | Population | Regime I (Fire-Front / Standoff) | Regime II (Corridor-Throat Capacity) | Regime III (Queue-Spillback / Gridlock) |
|---|---:|---:|---:|---:|---:|---:|
| Chaparral/Timber Foothill Canyons (CA) | `7` | `2,050` | `982,044` | `84` (`4.10%`) | `1,964` (`95.80%`) | `2` (`0.10%`) |
| Temperate Mountain Pine (KR) | `4` | `458` | `111,563` | `18` (`3.93%`) | `440` (`96.07%`) | `0` (`0.00%`) |
| Dry Sclerophyll Eucalypt Woodland (AU) ★ | `1` | `114` | `2,126` | `17` (`14.91%`) | `97` (`85.09%`) | `0` (`0.00%`) |
| Boreal / Subalpine Montane Conifer (CA) ★ | `1` | `138` | `25,000` | `26` (`18.84%`) | `112` (`81.16%`) | `0` (`0.00%`) |
| Tropical Coastal Dry Grassland (Maui) | `1` | `44` | `13,130` | `26` (`59.09%`) | `18` (`40.91%`) | `0` (`0.00%`) |
| **Global 14-Fire Total (5 Biomes, 4 Countries)** | **`14`** | **`2,804`** | **`1,133,853`** | **`171` (`6.10%`)** | **`2,631` (`93.83%`)** | **`2` (`0.07%`)** |

**Zero-Shot Min-Cut Bottleneck Discovery:** Without any fire-specific tuning, the stdlib-verified time-expanded max-flow min-cut solver automatically isolated the real primary evacuation throats on all four unseen fires:
- **`jasper_2024` (Boreal/Subalpine):** `Yellowhead Highway (16)` accounted for **`90.35%` of total min-cut capacity** (`6,660 veh` across `111` cut arcs), collapsing median free-flow escape margin from `42.1 min` to `0.0 min` coupled (`Δ_throat = 30.9 min`, `p90 = 106.3 min`), while synchronized departure lifted CTM arrival from `74.22%` to `83.80%` (`+9.58 pp`).
- **`sandy_2026` (CA Chaparral Foothills):** `Ronald Reagan Freeway (CA 118)` (`27.66%`, `15,642 veh`), `Old Santa Susana Pass Road` (`11.15%`), `Erbes Road` (`10.06%`), and `Tapo Canyon Road` (`10.06%`); `1` origin (`0.46%`) fell into Regime III (Queue-Spillback Limited, `Δ_spill` up to `268.0 min`), matching Palisades (`0.18%`) as the only two Regime III origins across all `2,804` communities.
- **`sancheong_2025` (KR Mountain Pine):** Rural Jirisan valley connectors and `옥단로 (1005)` (`97.92%` Regime II, median `Δ_throat = 84.2 min`, synchronized CTM arrival `99.03% -> 100.00%`).
- **`pomonal_2024` (AU Dry Sclerophyll):** `Sloane Street` (`86.96%` of cut capacity) and `Sutherland Street` (`13.04%`), with `14.91%` Regime I fire-front-limited rural woodland origins (`median Δ_throat = 55.3 min`).

![S3 Evacuation Arrival Rates and 1-Core Coupled Live Latency Across All 14 Real Wildfires](figures/fig3_zero_shot_arrival_and_latency.png)

---

## 6. Honest Evaluation of Pre-Registered Hypotheses (`H1`–`H5`)

| Hypothesis | Pre-Registered Claim | Honest Verdict & Evidence |
|---|---|---|
| **H1 (Zero-Shot Cross-Biome & Multi-Constellation Transfer)** | Frozen `C4_AMR_Graph` + `PASS4V3Config.g4_asymmetric_physical()` transfers zero-shot with `0` G1 failures, `0.0` AMR drift, `< 100 ms` 1-core latency, competitive `S3` arrival, and strong rat-running suppression. | **CONFIRMED (with explicit zero-shot trade-offs noted).** `G1 = True` (`max_mass_err = 6.06e-14`, `0.0` drift vs dense `C3`), `14/14` fires strictly `< 100 ms` on 1 core (`16.1–36.1 ms` on the 4 unseen fires), `94%–100%` `S2` rat-running suppression on `sandy_2026`, `sancheong_2025`, and `pomonal_2024`, and `+2.3 to +2.9 pp` M03 `S3` arrival gains over `Arm_B` on `sandy_2026` and `sancheong_2025`. Explicit trade-offs: on `jasper_2024` (`N = 886`, single open exit), `C4` incurs `1.6 ms` dual-map overhead (`0.90x`), matches `Ref_Full` shortcut use (`39.6–45.6 veh-h`) under single-exit saturation, and trails `Arm_B` by `-3.11 pp` under GOES-18 M03 (`63.52%` vs `66.63%`); on `sandy_2026` LOFO `0.76` M03, `C4` trades `-3.88 pp` arrival for `53.4x` lower residential rat-running. |
| **H2 (Himawari-9 10-min M03 Rescue over Polar VIIRS on Pomonal 2024)** | Pure Himawari-9 Band 7/14 L1B decoding into frozen M03 bridges the `9.6 h` polar VIIRS blackout and improves causal detection and routing safety. | **CONFIRMED ON BASELINE/1-HOP ROUTERS; DUAL-LAYER NUANCE ON `C4_AMR_Graph`.** Himawari-9 (`401` detections across `49` scans) fired `+7.0 min` before the lucky early-afternoon VIIRS passes and continuously bridged the `9.58 h` evening blackout, rescuing `Arm_B`/`C0` by **`+4.3 pp` `S3` arrival (`-82%` simulated entrapped vehicles: `22.0 -> 4.0`)**. Because early VIIRS passes (`03:16–04:55Z`) seeded `100%` burned-road recall, `C4_AMR_Graph` reached `100.00%` (`0.0` entrapped) under Himawari-9 and `99.99%` (`0.1` entrapped) under polar VIIRS. Across the other 3 fires, geostationary constellations delivered `+128.8` to `+596.6 min` (`2.1–9.9 h`) first-detection leads over polar VIIRS. |
| **H3 (Zero-Shot Mid-Corridor Blockage Resilience)** | Frozen `C4_AMR_Graph` multi-hop CC closure yields `0` false disconnections and `0` unsafe overestimates across controlled cuts at `t = 0, 1800 s`. | **STRONGLY CONFIRMED.** Across `100` cuts (`200` evaluations), `C4_AMR_Graph` recorded **`0` false disconnections**, **`0` unsafe overestimates**, and **`0` spurious intact-network shortcut unlocks** (eliminating `213` `Arm_A` and `50` Exp 17 `C0` false disconnections on `sancheong_2025`). |
| **H4 (5-Biome Regime Cartography Continuity & Diversification)** | Expanding to 14 fires / 5 biomes reveals biome-dependent Regime I/II/III structure with `100%` stdlib-verified min-cut certificates. | **STRONGLY CONFIRMED.** Across `2,804` feasible origins (`42/42` valid certificates), Boreal/Subalpine (`jasper_2024`, `18.8%` R1 / `81.2%` R2) and Dry Sclerophyll (`pomonal_2024`, `14.9%` R1 / `85.1%` R2) occupy an intermediate structural band between dense CA/KR foothill corridors (`95.8%–96.1%` R2) and coastal grassland (`lahaina_2023`, `59.1%` R1). |
| **H5 (Zero-Shot PeMS D7 Traffic Validation at LOFO `cap_scale = 0.76`)** | Evaluated strictly on real observed Caltrans PeMS D7 loop files without bypassing login walls. | **`BLOCKED_EXTERNAL_AUTH` (FAIL-CLOSED).** Historical Jan 2025 (`palisades_2025`) and May 2026 (`sandy_2026`) D7 5-min files require authenticated Caltrans Clearinghouse login; zero synthetic data generated; drop-in parser verified and ready (`results_exp19/NEEDS.md`). |

---

## 7. Open Limitations & Reproducibility

1. **Auth-Gated Historical Traffic Archives:** Executing H5 (`palisades_2025` `I-10`/`I-405` and `sandy_2026` `SR-118`) and `sancheong_2025` KEC VDS requires authenticated downloads placed in `results_exp19/pems_d7/raw/` (exact filenames and commands in `results_exp19/NEEDS.md`).
2. **Single-Fire Representation in New Biomes 4 & 5:** Boreal/Subalpine (`jasper_2024`) and Dry Sclerophyll (`pomonal_2024`) currently contain `n = 1` fire each; multi-fire replication within each biome (e.g., Fort McMurray 2016, Black Saturday 2009 / Mallacoota 2019) is the logical next expansion.
3. **Sancheong Perimeter Scope & International Demographics:** Upgrading `sancheong_2025` from Sentinel-2 `T52SCE` `dNBR` (`623.4 ha` core) and municipal myeon counts to an official KFS cumulative shapefile (`3,397 ha`) and ri-level `KOSIS_API_KEY` tables will further refine Korean sub-valley attribution.
4. **Full Reproducibility:** Every Exp 19 artifact can be regenerated from commit `exp19-global-zero-shot-5biome` via `scripts/fetch_exp19_real_data.py`, `scripts/run_exp19_pems_d7.py`, `scripts/run_exp19_benchmark.py`, and `scripts/run_exp19_plots.py`, and validated by `pytest tests/`.
