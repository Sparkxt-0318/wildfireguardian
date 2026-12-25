# Experiment 19 Pre-Registered Protocol: Global Zero-Shot 5-Biome Expansion (`n = 10 -> 14`) & Real-Data PeMS D7 Validation Track

**Branch:** `exp19-global-zero-shot-5biome` (branched cleanly off commit `84a796e`, `exp18-adaptive-multiepoch-cartography`)  
**Status:** Pre-registered and frozen PRIOR to executing Step 2 benchmarks  
**Author:** Siyeong Park  
**Strict Zero-Retuning Freeze:** Zero modifications to any existing file in `src/` or any frozen Exp 1-18 configuration (`git diff 84a796e -- src/` empty for all existing files; the ONLY permitted new `src/` file is `src/satellite/himawari9_ahi_reader.py`, a pure L1B Band 7 3.9 um / Band 14 11.2 um brightness-temperature decoder emitting the exact GOES/GK-2A schema into frozen M03).

> **Mandatory Hard Real-Data-Only & Counterfactual Scope Statement:** Every input dataset in Experiment 19 is strictly real, verifiable observational data (GOES-18/19, GK-2A 2-min, Himawari-9 10-min, VIIRS 375 m, OSM road networks, CopDEM 30 m, ERA5 hourly reanalysis, official agency/satellite burned-area perimeters, real census/agency evacuee counts, and real Caltrans PeMS D7 loop files where publicly retrievable). Zero synthetic fire perimeters, synthetic hotspots, synthetic weather/wind fields, synthetic loop speeds, or mock JSONs are permitted. Any real feed requiring portal authentication that is absent locally fails closed, is recorded verbatim in `results_exp19/NEEDS.md`, and is skipped cleanly without approximation. All routing, leave-by, min-cut flow, CTM, and escape-margin outputs are strictly **model outputs on reconstructed fire timing in simulated scenarios** and never claims of real-world lives saved. Terminology strictly follows `PROJECT_MASTER_CONTEXT.md` Section 2.2: roads are `"blocked"`, safe periods are `"time intervals"`, deadlines are `"leave-by"` times, margins are `"safety buffers"`, escalations require `"human review"`, and fire footprints are `"burned area"`.

---

## 1. Scientific Objective & Hypotheses (H1-H5)

Experiment 19 tests the frozen Experiment 18 Capstone architecture (`C4_AMR_Graph`, `PASS4V3Config.g4_asymmetric_physical()`, `EXP8_CALIBRATED_SPOTTING_CFG`, `lag_safety_buffer_s = 1800`, `jam_mult_threshold = 2.5`, LOFO `cap_scale = 0.76`) **strictly zero-shot** across 4 unseen real wildfires spanning 4 countries, 3 geostationary constellations, and expanding the cross-biome atlas from 3 biomes (`n = 10` fires) to **5 biomes (`n = 14` fires)**:

| # | Fire ID | Location & Country | Biome (5-Biome Atlas) | Geostationary Constellation | Official Perimeter / Real-Data Anchor |
|---|---|---|---|---|---|
| 11 | `sandy_2026` | Simi Valley, Ventura County, CA (US) | Chaparral/Timber Foothill Canyons (CA) | GOES-18 & GOES-19 5-min `ABI-L1b-RadC` | 8 timed CAL FIRE / FIRIS airborne heat perimeters (`183.9 -> 2,182.8 ac`), ACS 2024 |
| 12 | `sancheong_2025` | Sancheong-Hadong / Jirisan (KR) | Temperate Mountain Pine (KR) | GK-2A 2-min `AMI/L1B/LA` | Cloud-free Sentinel-2 L2A 20 m `dNBR` burned area (cross-checked vs KFS `3,397 ha`), KOSIS municipal counts |
| 13 | `jasper_2024` | Jasper National Park, Alberta (CA) | **Boreal / Subalpine Montane Conifer (CA)** *(New Biome 4)* | GOES-18 10-min `ABI-L1b-RadF` | NRCan CWFIS `NBAC_2024_R3` perimeter, Parks Canada / Jasper AAR (`25,000` evacuees, Hwy 16 W open, 93N & 16 E blocked) |
| 14 | `pomonal_2024` | Pomonal / Grampians, Victoria (AU) | **Dry Sclerophyll Eucalypt Woodland (AU)** *(New Biome 5)* | **Himawari-9 10-min `AHI-L1b-FLDK`** *(New Constellation 3)* | DataVic DEECA `fire_history` (`W202413021` Bellfield `2,213 ha`), DEA VIIRS 375 m, ABS 2021 Census |

Plus additive real-traffic track: **`palisades_2025_pems_d7`** (Caltrans PeMS District 7 5-min loop files on `SR-1` PCH, `I-10`, `I-405` for Jan 7-8, 2025, and `SR-118` for `sandy_2026` May 18-20, 2026 — executed strictly if real unauthenticated or local D7 files exist; otherwise fail-closed and logged in `results_exp19/NEEDS.md`).

### Pre-Registered Hypotheses (Evaluated Honestly in Final Report)
- **H1 (Zero-Shot Cross-Biome & Multi-Constellation Transfer):** Frozen `C4_AMR_Graph` + `PASS4V3Config.g4_asymmetric_physical()` + `EXP8_CALIBRATED_SPOTTING_CFG` transfers zero-shot to all 4 unseen fires (including 2 new biomes and Himawari-9) with `0` numerical/safety invariant failures (`G1`), `0.0` drift vs dense `C3`, `< 100 ms` 1-core live coupled latency (`G2` target), and competitive identical-physics `Ref_Full` `S3` arrival alongside substantial residential rat-running suppression vs `Arm_B`.
- **H2 (Himawari-9 10-min Geostationary M03 Rescue over Polar-Only VIIRS on Pomonal 2024):** On `pomonal_2024` (where polar S-NPP/NOAA-20 VIIRS suffers a real 9.5-hour afternoon/evening gap `04:57Z -> 14:31Z` AEDT 15:57 -> 01:31+1), 10-minute Himawari-9 Band 7/Band 14 L1B ingested via `src/satellite/himawari9_ahi_reader.py` eliminates multi-hour polar blind spots and delivers earlier causal fire detection and safer M03 routing/escape-margin behavior than polar-only VIIRS.
- **H3 (Zero-Shot Mid-Corridor Blockage Resilience):** Frozen `C2/C3/C4_AMR_Graph` multi-hop connected-component closure achieves `0` false origin disconnections and `0` unsafe late-departure overestimates across controlled mid-corridor blockage cuts (`t_cut = 0 s` and `1800 s`) on all 4 unseen topologies (including Jasper's severe single-exit mountain pass and Pomonal's rural woodland network).
- **H4 (5-Biome Regime Cartography Continuity & Diversification):** Merging the 4 new fires with Exp 18 (`n = 14`, 5 biomes) reveals biome-dependent Regime I / II / III structure across Boreal/Subalpine single-throat mountain evacuations (`jasper_2024` dominated by Regime II throat saturation under 25,000-person surge), Dry Sclerophyll rapid-onset rural woodland (`pomonal_2024` elevated Regime I standoff share), and California/Korean foothills (`sandy_2026`, `sancheong_2025`), with 100% stdlib-verified min-cut certificates.
- **H5 (Zero-Shot PeMS D7 Traffic Validation at LOFO `cap_scale = 0.76`):** Evaluated strictly on real observed PeMS D7 loop files if retrieved without bypassing login walls; if real PeMS D7 historical files are gated behind portal authentication, H5 is explicitly marked `BLOCKED_EXTERNAL_AUTH` (never approximated or scored on synthetic data) with exact retrieval instructions in `results_exp19/NEEDS.md`.

---

## 2. Hard Verification Gates (`G0`, `G1`, `G2`, `G3`)

| Gate | Requirement | Pass Criterion |
|---|---|---|
| **G0 (Real-Data Provenance)** | 100% of ingested datasets come from verifiable real external sources; fail-closed on auth walls. | Every file in `results_exp19/data_manifest.json` has external `source_url` (`https://`/`s3://`), `retrieved_utc`, `bytes`, verified `sha256`, `is_synthetic: false`; zero mock/synthetic generators invoked; every missing gated feed documented in `results_exp19/NEEDS.md`. |
| **G1 (Physical & Numerical Invariants)** | Mass conservation, FIFO strictness, vehicle monotonicity, AMR parity, safety bounds, min-cut certs. | `max_mass_err <= 1e-12`, `0` FIFO violations, `0` `CIV <= VAN <= ENG` inversions, `0` van entrapments (100% MILP edge-certified), `0` unsafe late-departure overestimates, `max_amr_drift < 1e-9` (target `0.0`), `100%` stdlib-verified min-cut certificates. |
| **G2 (Zero-Retuning Audit)** | Strict immutability of existing `src/` files and frozen Exp 1-18 configs. | `git diff 84a796e -- src/` shows zero edits to existing files; only new file under `src/` is `src/satellite/himawari9_ahi_reader.py`. |
| **G3 (Regression Integrity)** | Full test suite passes with new Himawari-9 + G0 manifest unit tests. | `>= 259` existing tests + all new Exp 19 tests pass with `0` failures. |
