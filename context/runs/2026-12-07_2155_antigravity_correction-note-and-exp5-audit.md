# Run Record: Siyeong Correction Note & Narrowed Experiment V Fuel-Physics Audit (4a–4d)

- **Date/Time (KST):** 2026-12-07 21:55
- **Agent & Model:** `antigravity` (`Gemini`)
- **Commit(s):** New commit on top of `e2fcc20` (unmodified base; pushed via `git push origin main:research/coupled-defense-2026-11-30`)
- **Status:** `completed` (stopped cleanly at Experiment V narrowed-scope boundary per Correction Note Part 4)

## 1. Goal
Apply all five parts of Siyeong's 2026-12-07 Correction Note (git safety rules, Song Jae-hak review status and 4 Dec review-response findings, overclaim wording fixes across master context/reports/manuscript, narrowed Experiment V deliverables 4a–4d strictly grounded in opened primary PDFs, and `AGENTS.md` hand-off), stopping before corridor-thinning ROI, new certificates, `src/nifos_adapter.py`, or manuscript additions until Siyeong reviews Parts 4a, 4c, and 4d.

## 2. Explicit List of Every Change Caused by Siyeong's Correction Note

### Part 1 — Git & Workspace Integrity
- Preserved commit `e2fcc20` and all prior history without amending or rewriting.
- Left `data_cache/` and `results/` 100% untouched (zero moves, renames, or rewrites) so the parallel audit (`~/Desktop/wfg-exp4-audit`) and road-lost-first run (`~/Desktop/wfg-road-lost-first`) remain intact.
- Updated `.gitignore` to ignore `sources/` (uncommitted downloaded reference PDFs).
- Updated git rules in `PROJECT_MASTER_CONTEXT.md` (branch `research/coupled-defense-2026-11-30` exists on GitHub at `e2fcc20`; push strictly via `git push origin main:research/coupled-defense-2026-11-30`; never push `main`).

### Part 2 — Song Jae-hak Status & 4 Dec Review-Response Findings
- Corrected `PROJECT_MASTER_CONTEXT.md` (preserving existing history and adding a dated `2026-12-07` Living Log entry):
  - Removed `"Fully addressed by Experiments I–IV"` and `"Addressed by decoupling from SMOKE + stochastic fire ensemble"` (explicitly noting that a simulated ensemble does not answer uncertainty in real observations).
  - Added the four reported (not yet re-checked) findings from the 4 Dec `wildfireguardian-review-response` run to Sections 3 and 7: (1) SMOKE scored worse than "no new burn" on all six US fires with airborne surveys, Wapiti gain holds only on the 24 early intervals, and FARSITE comparison lacked equal inputs; (2) only conifer fuel values came from Korean measurements with no moisture term, and flame temperature alone moved safe distance across `133–308 m`; (3) an outside Dijkstra baseline agreed on all `5,353` cases checked (`~10×` faster overall, `~2×` on `200`-case samples); (4) March 2025 Korea model blocked `6` of `14` officially closed road-hours.
  - Confirmed zero reply drafted or sent to Song Jae-hak.

### Part 3 — Wording Overclaim Fixes Across Master Context, Reports & Manuscript
- Replaced `"CMIP6 / IPCC AR6 climate stress"` / climate-projection phrasing with **"warming-scenario sensitivity test"** (noting fixed spread multipliers `1.20` and `1.425` from papers, with no climate model output used).
- Framed `"Validated across three real wildfires"`, `"180/180"`, `"240/240"`, `"120/120"`, `"0 entrapments"`, etc. explicitly as **"in simulated scenarios"** on reconstructed fire timing.
- Changed Section 5 and report certificate/audit wording from `"independently verified"` to **"recomputed from committed files"** / **"recomputed"** (agent recomputation, not external human check).
- Removed real-people claims about Lahaina (e.g., `"+56.9% civilian escapes"`, `"contraflow clears Keawe St"` as real-world outcomes; 101 people died in the real fire) and framed all Lahaina outputs strictly as **"model output: in the simulation, ..."**.
- Removed unsourced `"+27 pts computational lift"` and past-ISEF statistic from `PROJECT_MASTER_CONTEXT.md`.
- Files updated for wording only (zero Experiment V manuscript additions): `PROJECT_MASTER_CONTEXT.md`, `EXPERIMENT_II_PHYSICS_ENSEMBLE_REPORT.md`, `EXPERIMENT_III_REVIEWER_PROOF_REPORT.md`, `EXPERIMENT_IV_CROSS_BIOME_CLIMATE_REPORT.md`, `manuscript/main.tex`, `manuscript/WILDFIREGUARDIAN_COUPLED_DEFENSE_MANUSCRIPT.md`.

### Part 4 — Narrowed Experiment V Scope (4a–4d Only; Hard Stop Enforced)
- **Deleted premature drafts** created prior to the correction note: deleted `src/nifos_adapter.py` (no real NIFoS sample file exists on disk; documented in `NEEDS.md`) and `scripts/run_exp5_korean_fuel_study.py` (corridor-thinning ROI / certificates paused).
- **Downloaded, SHA-256-verified, and opened 12 primary PDFs** in gitignored `sources/` (`REFERENCES_CHECK.md`): Won et al. (2006, RMRS-P-41), Song et al. (2026, *Forests* 17(5):549), Rothermel (1972, INT-115), Andrews & Rothermel (1982, INT-131), Rothermel (1991, INT-438), Cohen & Butler (1998), Scott & Reinhardt (2001, RMRS-RP-29), Scott & Burgan (2005, RMRS-GTR-153), Butler (2010), Frankman et al. (2013), Butler (2014), and Butler et al. (2016, RxCADRE 2012).
- **Refactored `src/korean_fuel_physics.py`** strictly against opened sources:
  - Replaced unverified prompt fuel loads with Won et al. (2006) Table 8 Uiseong-gun measurements (`PINUS_DENSIFLORA` `0.765 / 0.862 / 1.099 kg/m²`, `MIXED_STAND` `0.917 kg/m²`, `QUERCUS_BROADLEAF` `1.101 kg/m²` — catching the p. 305 Abstract print typo `1.01 t/ha`) and Song et al. (2026) Tables 1 & 3 *P. densiflora* crown biomass (`0.639 / 1.234 / 2.276 kg/m²` for `<= 0.5 cm`) and actively managed Korean pine stands (`PINUS_DENSIFLORA_MANAGED`: Yeongju & Yangyang `CBH 5.0–8.8 m`, `w_c 0.682–1.185 kg/m²`).
  - Removed all vague / unopened citations (`Kim, S.-Y., Jang, M.-N., Yoon, S.-H., Lee, B.-D. et al. (2011, 2012...)`, wrong-journal `Jang et al. (2011)`, unopened `Kim et al. (2020)`, `NIFoS Korean Fuel Models`, `Agee & Skinner`, `AS 3959`, TNO Yellow Book).
  - Explicitly marked every unconfirmed constant **`UNSOURCED`** (including `Q_VAN_CRIT_KW_M2 = 12.0`, `DEFAULT_RECEIVER_HEIGHT_M = 1.5`, `I_DIRECT_ATTACK_LEGACY_KW_M = 4000.0`, `ROADSIDE_THINNING_BUFFER_M = 30.0`, `OSM_ROAD_HALF_WIDTH_M`, `FRONT_WIDTH_PROP_RATIO = 3.5`, `MIXED_STAND` crown scaling, `QUERCUS_BROADLEAF` non-crowning assumption, `THINNED_CORRIDOR` target parameters, and behavioral ROS/spotting multipliers).
- **Generated `EXPERIMENT_V_FUEL_PHYSICS_AUDIT.md`** via deterministic `scripts/run_exp5_fuel_physics_audit.py`:
  - **4a:** Exhaustive 76-entry parameter provenance table with AST-verified exact line numbers (`51` opened/derived/proxy-confirmed, `1` partially confirmed, `23` `UNSOURCED`, `1` pure numerical solver parameter).
  - **4b:** Citation audit summary linked to `REFERENCES_CHECK.md` (12 opened sources with URLs & SHA-256 hashes + 10 unopened source entries).
  - **4c:** Stand-type sensitivity tables across all 5 Korean stand classes, `low/central/high` bounds, `FMC ∈ {6%, 10%, 15%}`, `R_ref ∈ {0.15, 0.50, 1.00} m/s`, `T_f ∈ {1078, 1200, 1400} K`, and `W ∈ {20 m, 3.5·L_f, 375 m}` reporting `L_f` (Byram & Thomas), `q(10 / 30 / 100 m)`, and `D_safe(7 kW/m²)`. For central `PINUS_DENSIFLORA` at `FMC = 6%, R_ref = 0.50 m/s`, `D_safe` spans `22.1 m` to `254.5 m` (`~11.5×`) across flame-length, width, and temperature assumptions (reaching `337.5 m` at `R_ref = 1.00 m/s`).
  - **4d:** Model-vs.-measured comparison tables (`Model / Measured` ratios) against Frankman et al. (2013, 12 burns), Butler et al. (2016, RxCADRE 2012, 4 plots), Morandini et al. (2006) & ICFME (as reported in opened Butler 2010 & Butler 2014), and Butler (2014) Table 2 historical fires:
    - Surface flame length (`Byram`): median `2.59×` (`1.43×–4.99×`) on Frankman 2013 and `3.70×` (`2.07×–4.36×`) vs. RxCADRE flame height (reflecting post-frontal `W_a > W_f`).
    - Crown flame length (`Rat Creek`, `Mill Creek`): Byram underpredicts at `0.46×–0.54×` (`median 0.50×`), while Thomas (1963) brackets from above at `1.62×–1.69×` (`median 1.65×`).
    - Flame emissive power (`T_f = 1200 K, eps = 1.0` = `117.6 kW/m²`): overpredicts thin RxCADRE surface fires by `2.87×–8.11×` (`1.83×–3.31×` with `eps(D_f)`), matches vigorous surface/brush peaks at `0.89×–1.31×`, and **underpredicts** crown peaks (`189–300 kW/m²`) at `0.39×–0.62×` (`0.73×–1.15×` at `1400 K`).
    - Key terrain caveat: Won et al. (2006, p. 309) measures `99.5%` of Uiseong-gun forest slopes `> 20°` (`> 36.4%`), exceeding Butler (2014, p. 296)'s `30%` convective-attachment threshold where radiative-only safety distances can underpredict total heating.
- **Added `tests/test_exp5_korean_fuel_physics.py`** (`10/10` passed in `0.04 s`, including 5 96-point 2-D Gauss-Legendre numerical quadrature view-factor checks to `< 1e-6`, Butler & Cohen benchmark, USFS & Korean field data checks, citation hygiene, and byte-for-byte sync of `EXPERIMENT_V_FUEL_PHYSICS_AUDIT.md`; all `57/57` existing repository tests also passed -> **`67/67` total pytest pass**).

## 3. What Failed / Was Rejected (Preserve Dead Ends!)
- Direct `fs.usda.gov/rm/pubs/...` URLs returned HTTP 403; resolved cleanly via `https://research.fs.usda.gov/download/treesearch/<ID>.pdf`.
- Two USDA Treesearch IDs guessed earlier (`50417` mangrove biomass; `46887` Armillaria) were mismatched and deleted immediately upon inspecting page 1.
- Paywalled / slow / HTML-wrapped papers (Van Wagner 1977 mirror, Stocks et al. 2004 mirror, KoreaScience `JAKO201319069190085`, MDPI `13/9/1372` / `16/9/1449` / `15/7/1189`, `oak.go.kr` `10622`, `Kim et al. 2020`, `Agee & Skinner 2005`, `Hirsch & Martell 1996`) were NOT bypassed and NOT cited as opened; all are logged in `REFERENCES_CHECK.md` Section 2 and `NEEDS.md`.
- Pre-correction draft `src/nifos_adapter.py` and `scripts/run_exp5_korean_fuel_study.py` were deleted (stopped per Correction Note Part 4).
- External paths `/Users/jp/Desktop/wildfire` and `/Users/jp/wildfireguardian-keys/keys.env` are unreachable on this host (logged in `NEEDS.md`).

## 4. Files Created / Modified
- **Created:** `EXPERIMENT_V_FUEL_PHYSICS_AUDIT.md`, `REFERENCES_CHECK.md`, `NEEDS.md`, `src/korean_fuel_physics.py`, `scripts/run_exp5_fuel_physics_audit.py`, `tests/test_exp5_korean_fuel_physics.py`, `context/runs/2026-12-07_2155_antigravity_correction-note-and-exp5-audit.md`.
- **Modified:** `.gitignore`, `PROJECT_MASTER_CONTEXT.md`, `context/IDEAS_AND_TRIALS.md`, `EXPERIMENT_II_PHYSICS_ENSEMBLE_REPORT.md`, `EXPERIMENT_III_REVIEWER_PROOF_REPORT.md`, `EXPERIMENT_IV_CROSS_BIOME_CLIMATE_REPORT.md`, `manuscript/main.tex`, `manuscript/WILDFIREGUARDIAN_COUPLED_DEFENSE_MANUSCRIPT.md`.
- **Uncommitted local cache (gitignored):** 12 verified primary PDFs in `sources/`.
- **Untouched:** `data_cache/`, `results/`.

## 5. Open Questions & Recommended Next Step
- **Awaiting Siyeong's review** of `EXPERIMENT_V_FUEL_PHYSICS_AUDIT.md` (4a, 4c, 4d), `REFERENCES_CHECK.md` (4b), and `NEEDS.md` before authorizing any corridor-thinning ROI (`T0–T3`), new certificates, or manuscript updates.
- To replace remaining `UNSOURCED` parameters and unblock `src/nifos_adapter.py`, supply: (1) a real NIFoS (`산불확산예측시스템`) export sample, (2) Korean species-specific calorific value & thinning field PDFs (`NEEDS.md`), and (3) a decision on whether to carry uncertainty intervals (e.g., `T_f ∈ [1078, 1400] K`, Byram vs. Thomas crown flames, convective slope adjustment) into any downstream corridor-defendability gate.
