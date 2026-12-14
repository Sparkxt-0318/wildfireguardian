# WildfireGuardian — Integrated Master Context & Multi-Agent Handoff

**Last updated:** 8 December 2026, 02:05 KST  
**Owner:** Siyeong Park (Shanghai American School; Korean; sole participant; prospective Environmental Science major)  
**Primary Active Workspace:** `/Users/jp/Desktop/wfg-exp-coupled-defense` (local git branch `main` with no upstream, base HEAD `e2fcc20`; remote branch `research/coupled-defense-2026-11-30` on `https://github.com/Sparkxt-0318/wildfireguardian.git`, pushed 7 Dec at `e2fcc20` — push ONLY via `git push origin main:research/coupled-defense-2026-11-30`)

> **How any agent should use this file:** Read this document first before taking any action. It is the single source of truth linking the historical Korea Code Fair foundation (up to 29 Nov 2026) and the post-KCF ISEF research stack (Experiments I–IV, manuscript, ISEF `EAEV` strategy, hardware analysis, and expert outreach). Whenever you complete a major experiment or decision, append a dated entry to **Section 10 (Living Log)** and update the "Last updated" line.

---

## 1. Executive Summary & Current Status (7 Dec 2026)

**WildfireGuardian** is a research project on wildfire assisted evacuation for elderly and non-driving residents. Starting from a Korea Code Fair (KCF) Bronze Award and winning a **ticket to Regeneron ISEF 2027 (May 2027, Los Angeles)**, the project evolved from one-way evacuation routing (`wildfireguardian` `Main`, frozen at `d311d5f7`) into a unified, forecast-agnostic, multi-agency decision framework (`wfg-exp-coupled-defense`):

1. **Core Algorithmic Breakthrough (`P3` + Exact MILP + Abort-Safe PNR):** From any agency's fire-arrival forecast, WildfireGuardian partitions threatened roads into reachability-aware POD-scale corridors (`G3r_1000m`), runs **$k$-Token Parametric Backward Interval Search (`P3`)** to compute exact continuous minimum hold durations $\Delta_t^*(C)$ and non-submodular multi-corridor synergies in one pass, couples Forest Service road holds + Police contraflow (with hydrodynamic **Cell Transmission Model** queue spillback and setup lag) to a strictly monotone **Multi-Trip MILP Van Dispatcher**, and certifies **Abort-Safe Point-of-No-Return (PNR)** escape routes across a stochastic fire ensemble (wind shift, ember spotting, smoke slowdown) plus **strictly causal 5-minute closed-loop online replanning**.
2. **Standalone Zero-Solver-Import Verification:** Every recommendation and impossibility proof is backed by a standalone JSON certificate checked by `verify_coupled_certificate.py` (Python stdlib only, zero solver imports): **`1,244/1,244` (100.0%)** exhaustive real-event certificates + **`126/126` (100.0%)** milestone/cross-biome/warming-sensitivity certificates checked `[VALID]`, **`37/37` (100.0%)** true code-level mutation kill score, **`10,000`-graph** zero-disagreement fuzzing, and **`57/57`** `pytest` pass (all figures recomputed from committed files, not checked by an independent person).
3. **3-Biome Reconstructed-Timing & Warming-Scenario Sensitivity Evaluation (`EAEV` Focus):** Evaluated in simulated scenarios built on reconstructed fire timing from three historical wildfires — **Uiseong-Andong 2025** (South Korea, temperate mountain pine), **Camp Fire 2018** (California, foothill chaparral/timber), and **Lahaina 2023** (Hawaii, coastal grass-wind bottleneck) — achieving **`180/180` (100.0%, 0 entrapments in simulated scenarios)** held-out OOS zero-entrapment under `ClosedLoop_E3_300s`, and **`240/240` (100.0%, 0 entrapments in simulated scenarios)** in a **warming-scenario sensitivity test** using fixed spread multipliers (`1.20` and `1.425`) taken from literature (no climate model output is used).
4. **Target ISEF Category & Strategy:** **Earth and Environmental Sciences (`EAEV`)** as a solo finalist (aligned with prospective Environmental Science major; candidate fit for **Gordon E. Moore Award `$50k`**, **Peggy Scripps Award**, and verified active 2026 SAOs **COMAP / Association of Old Crows / Westlake / Ricoh / INCOSE / Midjourney / Non-Trivial** — see [`ISEF_SAO_AND_EAEV_ANALYSIS_2026-12-08.md`](ISEF_SAO_AND_EAEV_ANALYSIS_2026-12-08.md); legacy INFORMS/AMS/NOAA/AFRL/EPA/Oracle targets were absent in 2026).

---

## 2. Standing Rules (Mandatory for All Agents)

### 2.1 Git, Isolation, and Attribution Rules
1. **Frozen Repos (READ ONLY):** Never modify or push to `Sparkxt-0318/wildfireguardian` branch `Main` (`d311d5f7`), `Sparkxt-0318/wildfireguardiandata` (`9f60233`), or `/Users/jp/Desktop/wildfire` (separate account `movinggk`).
2. **Active Repo & Exact Push Rule:** All new research lives in `/Users/jp/Desktop/wfg-exp-coupled-defense`. On GitHub, the branch `research/coupled-defense-2026-11-30` exists at `e2fcc20` (pushed 7 Dec). Local `main` has no upstream. **Push ONLY with:**
   ```bash
   git push origin main:research/coupled-defense-2026-11-30
   ```
   **NEVER push a branch named `main`.** GitHub already has `Main`, and two branch names differing only in capitalization break clones on macOS.
3. **Immutable History & Shared Read Directories:** **Do NOT amend or rewrite `e2fcc20` or anything before it.** Two other runs rely on this folder: an audit pinned to `e2fcc20` (in `~/Desktop/wfg-exp4-audit`) and a run that reads cached road graphs here (in `~/Desktop/wfg-road-lost-first`). **Do NOT move, rename, or rewrite `data_cache/` or `results/`.**
4. **Commit Hygiene:** Always commit as `Siyeong Park <noreply@example.com>`. **Never** add watermarks, `"Generated with"`, or `"Co-Authored-By"` lines to commits, PRs, or files.
5. **Keys & Security:** Never print, commit, or write API keys into any file. Read keys from `/Users/jp/wildfireguardian-keys/keys.env` if needed; log missing key names to `NEEDS.md`.
6. **Standard Agent Prompt Header Block:** Include verbatim in all autonomous runs:
   ```text
   Rules for this run. Do not add any watermark or attribution line (no "Generated with", no "Co-Authored-By") to commits, pull requests or files. No hard stop: work until done and push at least once a day. Data: my data folder is /Users/jp/Desktop/wildfire on this computer (the finals forecast and physics workspace, with its data under data/). Read it first. It is a separate git repository that belongs to another account: read only, never commit, push or write inside it. Keys: read them from /Users/jp/wildfireguardian-keys/keys.env; if a key is missing, write its name to NEEDS.md and continue. Never print or commit a key. If the folder cannot be reached from where you run, say so and use the repo.
   ```

### 2.2 Wording, Terminology & Scientific Integrity Rules
- **Terminology:** Roads are **"blocked"** (never "closed" or "cut off"). Use **"time interval"** (not "window"), **"leave-by"**, **"safety buffer"**, **"human review"**, **"burned area"**. Use singular voice ("I", "my") in talks/first-person drafts.
- **Forbidden Claims & Strict Framing:**
  - Never claim `"first"` (say `"to my knowledge"`), agency adoption/approval, `"lives saved"`, `"people who would have escaped"`, calibrated SMOKE forecast, or tested hardware.
  - Never claim `"CMIP6 / IPCC AR6 climate stress"` or `"climate projections"` unless real climate model output is used — Experiments IV's fixed spread multipliers (`1.20` and `1.425`) are a **"warming-scenario sensitivity test"**.
  - Whenever citing simulated OOS zero-entrapment figures (`180/180`, `240/240`, `120/120`, `0/800`, `0 entrapments`), state explicitly **"in simulated scenarios"** on reconstructed fire timing.
  - For Lahaina (101 people died in the real fire), never state what would have happened to real people (e.g., do not write `"+56.9% civilian escapes"` or `"contraflow clears Keawe St"` as real-world outcomes); write **"model output: in the simulation, ..."**.
  - Never cite past ISEF statistics without an opened source link.
  - Never cite a paper or constant without opening the primary source and confirming the exact number (`REFERENCES_CHECK.md`); mark any unverified constant explicitly **`UNSOURCED`**.
- **Honest Framing:** Always distinguish **mathematical exactness** (0 disagreements + verified certificates for given inputs) from **physical fireground safety** (forecast approximation, human review gate, replay-only evaluation).
- **Workflow Distinction:** Reserve **sprints** for quick trial-and-error prototypes; run **Full Experiments** for publication-grade validation with large sample sizes, 95% Wilson CIs, and zero shortcuts.

---

## 3. Historical Foundation (Frozen Pre-ISEF Work, Through 29 Nov 2026)

These assets won Bronze at Korea Code Fair Finals (17 Nov 2026) and earned the ISEF ticket (28 Nov 2026 interview), and remain frozen as background/contextual work:
- **One-Way Backward Routing (`wildfireguardian` `Main`, `d311d5f7`):** Exact backward all-departure-times interval search (`129×` faster than forward baseline: `43.6 h -> 20.3 min` across 9,722 queries; `0/12,000` random-graph disagreements; `172`-line stdlib `checker.py`). *Reported in the 4 Dec review-response run (`wildfireguardian-review-response`, not yet re-checked):* an outside Dijkstra baseline agreed with the method on all `5,353` cases checked, and the method was about `10×` faster over all cases and about `2×` faster on the `200`-case samples.
- **Historical Road-Blocking Checks (Camp Fire 2018 & March 2025 Korea):** On Camp Fire 2018 road-report validation, `170/195` reported road closures were flagged in advance (median `2 h 33 min`, mean `4.21 h`), recall `0.87`, precision `0.89`, F1 `0.88`, **specificity `0.04`** (22 of 23 passable roads also blocked — motivating ground-truth/telemetry work); `21/23` burnover sites flagged. *Reported in the 4 Dec review-response run (`wildfireguardian-review-response`, not yet re-checked):* on March 2025 Korea, the model blocked `6` of the `14` officially closed road-hours.
- **Safety Buffer & Human-Review Gate (`kcf-abstain`):** Calibrated on 28 California fires (`3.8 km` at 5 h, `5.0 km` at 8 h; held-out miss `6.2%–6.6%`). Failed on 25 March 2025 (`40.1 km` in 5 h vs. `17.3 km` max calibration), triggering the mandatory **human review** gate (`10/12` extreme replay hours).
- **Forecast (`SMOKE` preprint — frozen, decoupled):** 19-channel CNN spread-kernel model originally evaluated on Wapiti 2024 (`Brier 0.0084` vs. FARSITE `0.0238`, AP `0.146` vs. `0.063`, uncalibrated low bin). *Reported in the 4 Dec review-response run (`wildfireguardian-review-response`: `REPLY_ko.md`, `REPLY_en.md`, `REPORT.md`, not yet re-checked):* **`SMOKE` scored worse than `"no new burn"` on all six US fires with airborne surveys; its Wapiti gain holds only on the `24` early intervals; and the FARSITE comparison did not give both models equal inputs.** Decoupled from the coupled-defense routing core so the router is forecast-agnostic; however, decoupling does **not** answer open questions about uncertainty in real observations.
- **Data Pipeline (`wildfireguardiandata`, `firewitness` — frozen):** Rule-based US wildfire record verification (`4,343` verified of `207,508` unlabelled records, `0.21%` placebo FP), `42 min` median earlier GOES fire-start look-back label (`45/240` fires), and `2.66M` FPA FOD records cleaned in `7.9 min` (linking F1 `0.91`).
- **Web Demo (`wildfireguardian-rehearsal-web` — deprioritized):** FastAPI + React + MapLibre replay demo (low priority relative to research depth & ISEF).

---

## 4. Core Post-KCF Research Stack (`wfg-exp-coupled-defense`)

All modules live under `/Users/jp/Desktop/wfg-exp-coupled-defense/src/` and are audited across **Tiers 0, 1, and 2** (with **Tier 3** Weather-Gated Aviation & Local TRA retained as a supplementary extension):

| Module | File | Core Technical Function |
| :--- | :--- | :--- |
| **Corridor Abstraction** | `src/corridors.py` | `G3r_1000m`: partitions threatened OSM edges by Forest Service crew reachability (`15-min` safety buffer) *before* clustering into `1,000 m` POD-scale corridors (eliminates reachability poisoning). |
| **Parametric Solver (`P3`)** | `src/solvers.py` | Single-pass **$k$-Token Parametric Backward Interval Search** (`P3-General` for arbitrary reopenings, `P3-Prefix` for permanent blocking) computing exact continuous 1-s minimal hold vectors $\Delta_t^*(C)$ and Minimal Blocking-Corridor Hypergraph capturing non-submodular 2-corridor synergies. |
| **Exact Multi-Trip MILP** | `src/fleet_milp.py`, `src/fleet.py` | Replaces non-monotone EDF with HiGHS space-time hub MILP (exact 1-s Boland-DDD on small graphs; 2-stage lexicographic ceil-rounded MILP + dynamic lazy-cut replay + continuous-time tail completion on county graphs). Supports `throughput_first` and `trapped_equity_first` Pareto frontier. |
| **Abort-Safe PNR Recourse** | `src/abort_safety.py` | Unheld escape oracle computing exact **Point-of-No-Return (PNR)** timestamps and exposure seconds under hold collapse or wind/spotting/smoke shocks; separates **Green Auto-Prep** (`0`-exposure safe hubs) from **Red Commander Sign-Off**. |
| **Failure Diagnosis & Police** | `src/diagnosis.py`, `src/traffic_contraflow.py` | Exact 5-class failure diagnosis (`OPEN_TIER0`, `CONGESTION_ONLY`, `FIRE_HOLDABLE`, `JOINT_FIRE_AND_CONGESTION`, `UNHOLDABLE_CUTOFF`) + Police contraflow token (`10-min` arrival buffer). |
| **Hydrodynamic CTM Traffic** | `src/ctm_traffic.py` | First-order macroscopic Cell Transmission Model (`350 m` cells, `10–15 s` CFL step, logistic S-curve departures, backward junction spillback, Police setup lag `0/600/1200 s`, integer FIFO projection, mass error `< 2e-14`). |
| **Stochastic Fire Ensemble** | `src/fire_ensemble.py` | Reproducible `M`-member simulated ensemble anchored to ECMWF IFS (Uiseong), NIST Jarbo Gap (Camp), and Hurricane Dora (Lahaina) winds: speed `0.85–2.0x`, `±25°` shift, `500–2,000 m` ember spotting, `-50%` downwind smoke-visibility ring, + strictly causal closed-loop replanning. |
| **3rd Biome & Warming Sensitivity** | `src/lahaina_loader.py`, `src/climate_stress.py` | Public Overpass OSM + 24-anchor FSRI/MFD/USGS 2023 Lahaina fire-timing reconstruction (`3,156` nodes, `7,878` edges) + warming-scenario sensitivity test applying fixed spread multipliers (`1.20x` and `1.425x` central, with low/high bounds) taken from literature (no climate model output) and tipping-point scans. |
| **Korean Fuel & Radiation Physics** | `src/korean_fuel_physics.py` | Literature-grounded Korean stand-type fuel & Butler–Cohen solid-flame radiative model under Experiment V validation audit (every constant sourced or marked `UNSOURCED`; compared against measured flame lengths & radiant fluxes). |
| **Tier 3 Extension (Supp.)** | `src/aerial_tra.py` | Weather/night-gated helicopter MILP (`20 m/s` VFR ceiling) + `<= 2 km` foot-walk Local TRA fallback + `PRE_FIRE_EVAC_REQUIRED` impossibility proofs. |
| **Zero-Import Verifier** | `verify_coupled_certificate.py` | Standalone Python stdlib-only verifier (AST-verified zero solver imports) checking Parts (i)–(vi): baseline expiry, FIFO route, 1-s $\Delta_t^*$ minimality, unheld PNR tightness, diagnosis, CTM mass conservation, and ensemble metadata. |

---

## 5. Audited Quantitative Results Ledger (Experiments I–IV)

All numbers below were **recomputed from committed files** (`commit e2fcc20`, `57/57` pytest pass, `126/126` repo certificates `[VALID]` via the zero-solver-import verifier; not checked by an independent person):

### 5.1 Experiment I — Formal Verification, True Code Mutation & Scaling (`794705d`)
- **Exhaustive Real-Event Certificate Corpus:** **`1,244 / 1,244` (`100.00%`) `[VALID]`** across all 12 Uiseong + Camp snapshots at `severe 4x` (median verify `406.5 ms`, `45.6 MB` lossless `.jsonl.xz`).
- **True Code-Level Mutation Testing:** `37` AST-verified semantic faults injected across all 6 core modules -> `28/37` (`75.68%`) initially killed -> **`37/37` (`100.00%`)** after adding 10 targeted tests (`tests/test_mutation_killers.py`).
- **Adversarial Differential Fuzzing:** **`10,000` randomized dynamic graphs** (`18,018` village checks across 5 regimes) -> **`0` oracle disagreements**, **`0` invariant failures**, `2,196/2,196` synthetic certificates `[VALID]`.
- **Empirical Scaling Laws (`1k–100k` edges, single core):** `P3` scales as **$E^{1.068}$** (`k=1`), **$E^{1.236}$** (`k=2`, `95.6×` faster than `P2`'s $E^{1.908}$ at `100k`), and **$E^{1.484}$** (`k=3`, **`13,080×`** at `100k`: `3.75 s` vs. `13.6 h`; **`32,288×`** on real Camp Fire `08:30 PST`: `0.123 s` vs. `1.1 h`).

### 5.2 Fleet Saturation, Synergies & Dynamic CTM vs. Static BPR (`9b41865`, `9faa05f`, `b466854`, `8b118fa`)
- **Exact MILP vs. Legacy EDF:** `0/476` monotonicity violations; Exact MILP baseline (`237` pickups, `0` crews) beat EDF baseline (`198`) by `+39` and EDF+11 crews (`211`) by `+26`, cutting nominal crew commitments `11 -> 3` (`0.0%` lexicographic wasted holds).
- **Non-Submodular Synergies & 3-Agency Coupling:** `11/17` trapped unlocks in the reconstructed replay snapshots required `k=2` Forest corridor pairs (`추목로`, `일직점곡로`, `Clark Rd`); under `severe 4x` congestion, Joint Forest+Police lifted simulated pickups `194 -> 229` (`+35` vs. `+0` Forest-only, `+25` naive Police `H_POL`), unlocked `18` trapped villages vs. `1` for `H_POL`, and uncovered `4` super-additive Forest+Police synergies.
- **Static BPR 4× Dual Bias vs. Dynamic CTM (`997` villages, `863,555` spillback steps, `mass_err = 1.80e-14`):** BPR underestimates leave-by on **`52.16%`** of villages at `t=0` (missing `48` CTM-feasible villages) AND overestimates `1.5×`-shock PNR on **`78.61%`** of trips (falsely certifying `48/762` trips safe; replaying BPR plans on nominal CTM causes **`4` entrapments and `-104` residents in simulated scenarios**). A `20-min` Police setup delay erases `93%–98%` of Camp Fire simulated peak queue relief and cuts dynamic Police gain by **`38.4%`** (`+125 -> +77` res).

### 5.3 Experiment II & III — Stochastic Ensemble, Breakdown Sweep, Convergence, Closed-Loop & Generalization (`8b118fa`, `238fc78`)
- **300 Cal / 120 OOS Simulated Stochastic Worlds (Uiseong + Camp):** In simulated scenarios on reconstructed fire timing, `E3_cc100` achieved **`100.0%` cal / `99.2%` OOS (`119/120`, 1 entrapment, `730.4` res, `0.8%` gap)** vs. `E2` (`89.2%`, `14` ent.), `E1` (`28.3%`, `138` ent.), `E4` (`19.2%`, `160` ent.).
- **3,200-World Spotting × Smoke Sweep (Simulated Scenarios):** Static `E2` degrades to `24.0%` OOS entrapment (`17.00%` pooled); Ensemble PNR alone (`E3_noGr`) drops to `1.50%`; adding **Green Pre-Staging (`E3_Gr+Ens`)** cuts OOS entrapment another `70.8%` to **`0.44%` (`7/1,600`, CI `[0.21, 0.90]%`)** while lifting simulated throughput **`+17.9%`**.
- **Sample Complexity (`800` Unseen OOS Worlds in Simulated Scenarios, Exp III-A):** OOS entrapment drops from `17.00%` (`E2`) to `0.25%` (`M=10`), `0.38%` (`M=25`), and **`0/800` (`0.00%`, CI `[0.00, 0.48]%`) at `M=50`** (`53.4 s` cal) and **`M=100`**, retaining `96.5%` simulated throughput (`219.0` vs. `196.7` for `E2`).
- **Closed-Loop Online Replanning (`120` Exp II OOS Worlds in Simulated Scenarios, Exp III-B):** Strictly causal telemetry closes `E3_cc100` to **`120/120` (`100.0%`, `0` entrapments in simulated scenarios)** at **`178.6 ms` median / `408.2 ms` p95** latency (`287×` faster than `300 s` cadence), trading `12.7%` throughput (`730.4 -> 637.8`) via `72` proactive aborts; closed-loop `E2` still suffers `3/10` entrapments on Uiseong `14:00 KST`.
- **Sensitivity Ablations (`56` cells, `0` monotonicity violations, Exp III-C):** Fleet `F ∈ {1,2,4,8}` scales `258 -> 407 -> 593 -> 817` res (`100%` corridor saturation on Uiseong `18:00` at `F=8`; Paradise remains van-limited); `L = 1,000 m` confirmed best under `G3r`.
- **Cross-Topology Generalization (`3 × 20k` Synthetic WUI Archetypes in Simulated Scenarios, Exp III-D):** `E3_cc100` hits **`75/75` cal / `30/30` OOS (`100.0%`, `0` entrapments in simulated scenarios, `337.6` res)** across Single-Canyon (`100%` single-exit), Coastal Bottleneck (`85.5%`), and Suburban Grid (`0%`), with `36/36` `[VALID]` certificates.

### 5.4 Experiment IV — 2023 Lahaina Reconstructed-Timing Simulation & Warming-Scenario Sensitivity Test (`e2fcc20`)
- **Lahaina 2023 Reconstructed-Timing Simulation (`3,156` nodes, `7,878` edges, `60` simulated OOS worlds):** Model output: in the simulation, CTM (`mass_err <= 7.06e-15`) produces `100%` jam density (`7.50–8.00x` simulated travel-time crawl) on **Honoapiilani Hwy**, **Lahaina Bypass**, **Keawe St**, and **Papalaua St**; in the simulation, Police contraflow (`600 s` lag) reduces simulated travel-time multipliers on Keawe St and Papalaua St to `1.00x`, reduces simulated peak queues by **`16.7%–21.7%`**, and increases simulated `15:00 HST` vehicle arrivals to shelters by **`+56.9%`** (model outputs on reconstructed timing — not claims about what would have happened to real people; 101 people died in the real fire). In simulated scenarios, both `E3_cc100` (`60/60`, `0` entrapments) and `ClosedLoop_E3_300s` (`60/60`, `0` entrapments, `47.4` res = `+7.7%` over open-loop, `10.9 ms` med latency) outperform `E2`/`E1`/`E4`. **Pooled across reconstructed fire timing from 3 historical wildfires (`15` snaps, `180` simulated OOS worlds): `ClosedLoop_E3_300s = 180/180 (100.0%, 0 entrapments in simulated scenarios)`**.
- **Warming-Scenario Sensitivity Test (`360` Simulated OOS Worlds, `0 / 1,019,736` Monotonicity Violations):** Applying fixed spread multipliers (`1.20` central for `SSP2-4.5` and `1.425` central for `SSP5-8.5`, taken from published papers — no climate model output is used) shrinks simulated `OPEN_TIER0` counts by **`-18.8%` / `-23.4%`** (steepest in Lahaina `-34.3%` and Camp `-29.1%`) and triples congestion blocks (`32 -> 100`). Unadapted static `E2` entrapments in simulated scenarios surge `+100%` (`18 -> 36`) and `+161%` (`18 -> 47`); `E1` hits `127`. **`E3_cc100 (M=50)`** and **`ClosedLoop_E3_300s`** achieve **`240/240` (`100.0%`, `0` entrapments in simulated scenarios)** across all warmed sensitivity worlds (`359/360 = 99.72%` pooled, with `1` documented intra-cadence `1.58 km` spotting jump on `Lahaina 15:00 HIST`).
- **Spread-Amplification Tipping Points (Simulated Scenarios):** `Lahaina 15:20` halves open routes at `1.15x` and reaches `>=50% UNHOLDABLE` at `1.75x` (vs. `2.50x` on `Camp 09:00`); advancing launch by `20–60 min` adds `+1.50x` to `+2.25x` spread-multiplier headroom in the simulation.

---

## 6. ISEF 2027 Strategy & Hardware Position

- **Category:** **Earth and Environmental Sciences (`EAEV`)**, solo finalist (aligned with prospective Environmental Science major; avoids uncalibrated hardware prototype claims in `ENEV`). *(Note: unsourced past-ISEF percentage statistics were removed on 7 Dec 2026 per integrity rules.)*
- **Target Top & Special Awards (Audited 8 Dec 2026 against 2024–2026 Official Releases — [`ISEF_SAO_AND_EAEV_ANALYSIS_2026-12-08.md`](ISEF_SAO_AND_EAEV_ANALYSIS_2026-12-08.md)):** **Gordon E. Moore Award (`$50,000`)**, **Peggy Scripps Award (`$10,000`)**, plus verified active 2026 SAOs for a solo South Korean `EAEV` finalist: **COMAP** (`3` `EAEV` wins in 2026), **Association of Old Crows** (`EAEV053` in 2026 + South Korea 1st in 2025), **Westlake Univ. / ASU / Florida Tech / Missouri S&T**, **Ricoh USA** (`$10,000`, verify intl eligibility), and cross-category **INCOSE**, **Midjourney** (`2` solo Korean wins in 2026), **Non-Trivial Ventures**, **Society Alumni**, and **PTOS**. *(Correction: legacy targets **INFORMS, AMS Meteorological, NOAA, AFRL, Oracle Academy, EPA, USAID, National Geographic** gave `0` awards in 2026 and are absent from the 2026 SAO roster; **NRDC** sponsored 2026 `EAEV` Grand Awards rather than an SAO; **Sigma Xi** is `100%` team-only and **ONR** is US-only. Re-check 2027 SAO roster upon publication, and verify ISEF 2027 post-affiliate methodology scope before including new Track B methods.)*
- **Hardware Status (Paused Until After Exp V):** Existing owned parts (Raspberry Pi, InfiRay P2 Pro `8–14 µm` LWIR thermal, heat-flux disc, TI IWR6843AOP `60 GHz` mmWave radar, Bambu Lab 3D printer) are **not** presented untested. If pursued in Jan–Feb 2027, the strongest ISEF framing is a **bench-calibrated Roadside LoRa Corridor Sentinel** (or HIL sensor-fusion rig) tested safely indoors under **ISEF Form 3 (Risk Assessment)** (ceramic IR heat lamp + non-toxic theatrical glycerin fog, zero open flames).

---

## 7. Expert Outreach & Stakeholder Status

- **송재학 박사과정 (Lab Manager, Prof. Kim Sung-yong's Forest Management Lab, Gyeongkuk National University, `comebackno1@gknu.ac.kr`):** Sent detailed 4-point technical review on **27 Nov 2026** (reviewing the old 20 Nov KCF poster + SMOKE draft). **Status: His four points are NOT yet fully addressed.** A simulated ensemble does not answer a question about uncertainty in real observations, and validation of the current physical model must precede adding downstream complexity:
  1. *Spread-model satellite uncertainty & fair FARSITE comparison:* **Open / Not resolved.** Decoupling from `SMOKE` removes it from the new routing core, but a simulated ensemble does not answer uncertainty in real observations. *Reported in the 4 Dec review-response run (`wildfireguardian-review-response`: `REPLY_ko.md`, `REPLY_en.md`, `REPORT.md`, not yet re-checked):* `SMOKE` scored worse than `"no new burn"` on all six US fires with airborne surveys; its Wapiti gain holds only on the `24` early intervals; and the FARSITE comparison did not give both models equal inputs.
  2. *Physical validity & sources of combustion/heat-flux parameters:* **In progress under narrowed Experiment V (items a–d).** *Reported in the 4 Dec review-response run (not yet re-checked):* only the conifer fuel values come from Korean measurements, and there is no fuel-moisture term; flame temperature alone moves the safe distance between `133` and `308 m`.
  3. *Routing metrics, baselines, spread direction, road passability, traffic, heat:* **Partially investigated; still open against real ground truth.** *Reported in the 4 Dec review-response run (not yet re-checked):* an outside Dijkstra baseline agreed with the method on all `5,353` cases checked (about `10×` faster over all cases, about `2×` on the `200`-case samples), and on March 2025 the model blocked `6` of the `14` officially closed road-hours.
  4. *Validate current assumptions before adding 3D complexity; account for Korean forest stands (`임상`) & Korea's official spread system (`산불확산예측시스템`):* **In progress under narrowed Experiment V (validating parameter sources, sensitivity ranges, and measured flame/flux comparisons BEFORE building corridor-thinning ROI or inventing any NIFoS format).**
  - **Reply Rule:** **Do NOT draft or send any reply to Song Jae-hak.** Siyeong decides that reply, and it will be based on the review-response run.
- **임정호 교수님 (UNIST, `ersgis@unist.ac.kr`):** Siyeong sent ISEF qualification update on **6 Dec 2026**.
- **Other Warm Contacts (from Master Context):** Hwang Hee-cheol (Uiseong Senior Welfare Center), Ahn Hee-young & Dr. Cha Seong-eun (NIFoS), Kwak Kyung-hwan (Kangwon National University), Falko Kuester (UCSD), Volker Radeloff (UW-Madison), John P. Wilson (USC), Andrea Bertozzi (UCLA). *(Reminder: per ISEF rules, keep expert feedback strictly as technical consultation/mentorship — do NOT run human-subjects surveys without prior IRB approval.)*

---

## 8. File & Artifact Map (`/Users/jp/Desktop/wfg-exp-coupled-defense`)

| Artifact | Path | Status |
| :--- | :--- | :--- |
| **This Master Context** | `PROJECT_MASTER_CONTEXT.md` | Corrected (7 Dec 2026) |
| **Source Verification Ledger** | `REFERENCES_CHECK.md` | Active (Exp V citation & source opening audit) |
| **2018–2026 Gap & Software Strategy** | `RESEARCH_GAP_AND_SOFTWARE_STRATEGY_2026-12-08.md` | Completed (8 Dec 2026; 25 verified PDFs + Top 3 breakthroughs + hardware API hook) |
| **ISEF SAO & EAEV Competitive Analysis** | `ISEF_SAO_AND_EAEV_ANALYSIS_2026-12-08.md` | Completed (8 Dec 2026; 2024–2026 official releases, 45-org roster, Track A/B gate) |
| **Missing Data / Files Log** | `NEEDS.md` | Active (tracks missing NIFoS real sample file, etc.) |
| **Manuscript (LaTeX / BibTeX)** | `manuscript/main.tex`, `manuscript/references.bib` | Through Exp III; Part 3 wording overclaims fixed (no Exp V additions until reviewed) |
| **Manuscript (Editable Word / MD)** | `manuscript/WILDFIREGUARDIAN_COUPLED_DEFENSE_MANUSCRIPT.docx`, `.md` | Through Exp III; Part 3 wording overclaims fixed in `.md` (no Exp V additions until reviewed) |
| **Publication Figures (5 PNG + PDF)** | `manuscript/figures/fig1`–`fig5`, `manuscript/generate_figures.py` | Frozen through Exp III |
| **Experiment Reports** | `MORNING_REPORT.md`, `ROBUST_AND_EXACT_FLEET_REPORT.md`, `EQUITY_AND_ABORT_SAFETY_REPORT.md`, `FULL_LOOP_ESCALATION_REPORT.md`, `EXPERIMENT_I_VERIFICATION_REPORT.md`, `EXPERIMENT_II_PHYSICS_ENSEMBLE_REPORT.md`, `EXPERIMENT_III_REVIEWER_PROOF_REPORT.md`, `EXPERIMENT_IV_CROSS_BIOME_CLIMATE_REPORT.md` | Committed through `e2fcc20`; Part 3 overclaims corrected |
| **Verified Certificates** | `results/certificates/*.json` (`126/126` `[VALID]`), `results/cert_corpus/` (`1,244/1,244` `[VALID]`) | Immutable from `e2fcc20`; do not rewrite `results/` |
| **Core Source & Tests** | `src/*.py`, `scripts/*.py`, `tests/*.py` (`57/57` pass), `verify_coupled_certificate.py` | Clean & passing |

---

## 9. Active Roadmap & Next Actions

1. **Active — Narrowed Experiment V (Fuel-Physics Source Audit & Measured Validation ONLY):** Execute ONLY items 4a–4d until Siyeong reviews them:
   - (a) Complete parameter table for every constant in `src/korean_fuel_physics.py` (value, unit, line number, full reference, opened-source check, `UNSOURCED` where none).
   - (b) Full citation check replacing every vague citation with an opened primary reference or removing it (`REFERENCES_CHECK.md`).
   - (c) Sensitivity table (flame length, radiant flux at `10`, `30`, `100 m`, and safe separation distance across sourced ranges per Korean stand type).
   - (d) Comparison with published measured flame lengths and radiant fluxes (with exact `model / measured` ratios).
   - **Stop there:** Do NOT build corridor-thinning ROI, new certificates, or Exp V manuscript changes until Siyeong reads a, c, and d. Do NOT invent NIFoS output format without a real sample file (`NEEDS.md`).
2. **Song Jae-hak Reply:** Owned exclusively by Siyeong (based on the 4 Dec `wildfireguardian-review-response` run). Agents must NOT draft or send any reply.
3. **Manuscript & Figures (`v2` — Paused Until After Exp V Review):** Hold Exp IV–V manuscript additions until Siyeong reviews Experiment V items a, c, and d.
4. **Decide Hardware Track (Jan–Feb 2027):** Decide whether to build/bench-calibrate the Form 3-compliant Roadside LoRa Corridor Sentinel / HIL fusion rig.
5. **ISEF `EAEV` Deliverables (Mar–May 2027):** Finalize ISEF abstract, Quad Chart, poster board, SRC forms (`1`, `1A`, `1B`, `2A`, plus `3` if hardware tested), and arXiv preprint.

---

## 10. Living Log

- **2026-11-29 (`d540f6b`–`b466854`):** Built `G3r_1000m`, `P3 (k=2)`, Exact HiGHS MILP + tail completion, `trapped_equity_first` Pareto frontier, Abort-Safe PNR certification, 5-class Failure Diagnosis, Police Contraflow, and Tier 3 Aviation/TRA extension.
- **2026-11-30 (`794705d`, `8b118fa`):** Completed **Full Experiment I** (`1,244/1,244` exhaustive real certificates, `37/37` true code mutation kill score, `10,000`-graph zero-disagreement fuzzing, `1k–100k` scaling laws up to `32,288×`) and **Full Experiment II** (Dynamic CTM queue spillback vs. static BPR dual bias, `300`-world cal / `120`-world OOS simulated stochastic fire ensemble, `3,200`-world spotting × smoke sweep cutting simulated OOS entrapment to `0.44%`).
- **2026-12-04–05 (`238fc78`, `4efe685`):** Completed **Full Experiment III** (`800`-world sample complexity hitting `0/800` in simulated scenarios at `M=50`, `120`-world strictly causal closed-loop replanning hitting `120/120` in simulated scenarios at `178.6 ms` median, `56`-cell zero-violation sensitivity ablation, `3×20k` cross-topology generalization hitting `30/30` OOS in simulated scenarios). Drafted complete manuscript (`main.tex`, `.md`, `.docx`) + 5 audited 300-DPI figures.
- **2026-12-06 (`e2fcc20`):** Confirmed ISEF 2027 qualification; selected **`EAEV`** category. Completed **Full Experiment IV** (3rd reconstructed wildfire timing: 2023 Lahaina, Maui OSM + CTM + `60` simulated OOS worlds -> `180/180` pooled 3-biome zero-entrapment in simulated scenarios under `ClosedLoop_E3_300s`; warming-scenario sensitivity test applying fixed spread multipliers `1.20` and `1.425` across `360` simulated OOS worlds -> `240/240` warmed zero-entrapment in simulated scenarios, `0/1,019,736` monotonicity violations, `126/126` repo certificates `[VALID]`, `57/57` pytest pass).
- **2026-12-07 (initial setup):** Audited 송재학 박사과정's 27 Nov 2026 email review; initially drafted Full Experiment V and created `PROJECT_MASTER_CONTEXT.md`.
- **2026-12-07 (Siyeong Correction Note applied):** Corrected git rules (`research/coupled-defense-2026-11-30` pushed at `e2fcc20`; push only via `git push origin main:research/coupled-defense-2026-11-30`; never push `main`; never amend/rewrite `e2fcc20` or touch `data_cache/`/`results/`); corrected Song Jae-hak status (his 4 points are NOT fully addressed; added unverified 4 Dec `wildfireguardian-review-response` findings to Sections 3 & 7; banned drafting/sending replies); fixed overclaiming wording across master context, reports, and manuscript (`warming-scenario sensitivity test`, `in simulated scenarios`, `recomputed from committed files`, Lahaina `model output: in the simulation, ...`, removed unsourced ISEF `+27 pts` claim); narrowed Experiment V strictly to parameter table (4a), opened-source citation check + `REFERENCES_CHECK.md` (4b), stand sensitivity table (4c), and model-vs-measured flame/flux comparison (4d), removing speculative NIFoS adapter and logging missing NIFoS sample file in `NEEDS.md`.
- **2026-12-08 (`antigravity` deep research & ISEF strategy):** Audited 2018–2026 wildfire response literature and operational platforms (`25` verified PDFs in gitignored `sources/` + `2` full-text PMC XMLs; unopened items explicitly tagged `UNOPENED`), conducted brutal code-and-evidence self-audit across all 4 stages (including sibling `wfg-exp4-audit`, `wildfireguardian-forecast`, `wfg-road-lost-first`, and `wfg-overnight-20261205`), synthesized Top 3 zero-proprietary-data software breakthroughs (`CA-Eikonal-ACI-VoI`, `PASS-4`, `P3-HyperBenders + CL-DRO-PNR + CertBind v2`) + `CorridorSentinelPacket v1` hardware API contract in [`RESEARCH_GAP_AND_SOFTWARE_STRATEGY_2026-12-08.md`](RESEARCH_GAP_AND_SOFTWARE_STRATEGY_2026-12-08.md), and parsed all 2024–2026 official Society for Science Special & Grand Award HTML releases (`1,099` special award entries + `45`-org 2026 SAO roster) in [`ISEF_SAO_AND_EAEV_ANALYSIS_2026-12-08.md`](ISEF_SAO_AND_EAEV_ANALYSIS_2026-12-08.md), correcting outdated SAO assumptions and enforcing the Track A (qualifying affiliate scope) vs. Track B (publication/R&D) governance split.

### Auto-Synced Multi-Agent Run Index (`context/runs/`)

<!-- AUTO-RUN-INDEX:START -->
- [`2026-12-14_2256_antigravity_exp6-pass4-v2.md`](context/runs/2026-12-14_2256_antigravity_exp6-pass4-v2.md) — **Experiment 6 PASS-4 v2 (Probabilistic Traversability & Conservative Hazard Persistence)** | `antigravity` (`Gemini 4 Neon`) | `completed` | `900ac04`, `2e8315f`, and implementation/benchmark commit on `exp6-pass4-and-certbind` (`main` untouched at `94b3701`)
- [`2026-12-08_0357_claude_software-max.md`](context/runs/2026-12-08_0357_claude_software-max.md) — **Software-max overnight run (field map, gap register, six builds)** | `claude` (Claude Opus 5.5, orchestrator; Opus and Sonnet sub-agents) | `completed` | branch `research/software-max-2026-12-08` on `Sparkxt-0318/wildfireguardian`, based on Main `d311d5f7`, pushed at `33dde940`; bundle `/Users/jp/Desktop/wfg-software-max/bundles/software-max-2026-12-08.bundle`. Nothing was committed in this workspace.
- [`2026-12-08_0205_antigravity_deep-gap-and-isef-strategy.md`](context/runs/2026-12-08_0205_antigravity_deep-gap-and-isef-strategy.md) — **2018–2026 Wildfire Deep Research Gap Analysis, Brutal Self-Audit, Software Breakthrough Blueprint & ISEF SAO/EAEV Strategy** | `antigravity` (`Gemini 4 Neon`) | `completed` | local commit on `main` above `2354d21` (`e2fcc20` untouched; `data_cache/`, `results/`, `src/` untouched)
- [`2026-12-07_2314_codex_eaev-four-year-award-review.md`](context/runs/2026-12-07_2314_codex_eaev-four-year-award-review.md) — **Four-year EAEV award review and competition scope** | codex (GPT-6) | completed | Documentation run based on 82a8f14.
- [`2026-12-07_2155_antigravity_correction-note-and-exp5-audit.md`](context/runs/2026-12-07_2155_antigravity_correction-note-and-exp5-audit.md) — **Siyeong Correction Note & Narrowed Experiment V Fuel-Physics Audit (4a–4d)** | `antigravity` (`Gemini`) | `completed` (stopped cleanly at Experiment V narrowed-scope boundary per Correction Note Part 4) | New commit on top of `e2fcc20` (unmodified base; pushed via `git push origin main:research/coupled-defense-2026-11-30`)
- [`2026-12-07_2100_gemini_shared-context-setup.md`](context/runs/2026-12-07_2100_gemini_shared-context-setup.md) — **Initialize Shared Multi-Agent Context System** | `gemini` | `completed` | `pending` (base `e2fcc20`)
<!-- AUTO-RUN-INDEX:END -->
