# Run Record: Sub-Swarm 4 Prospective 2027 US and South Korea Forecast Suite

- **Date/Time (KST):** 2026-12-25 13:48
- **Agent & Model:** `antigravity`
- **Commit(s):** `322f450..1c2d600` on `campaign27/sw4-prospective-2027` (rebased cleanly onto `campaign27/sw2-traffic-biome-registry` @ `f535884`)
- **Status:** `completed`

## 1. Goal
Build a pre-registered, cryptographically sealed (SHA-256) prospective 2027 wildfire hazard and evacuation forecast suite for both South Korea (Gangwon, Gyeongbuk, Gyeongnam) and the United States (California and Maui) using 100% real public and cached inputs so exact locked predictions can be audited leak-free after the 2027 fire season.

## 2. What Was Tried & Audited Results
All simulation outputs are model outputs in pre-registered 2027 conditional scenarios (not ignition-date predictions and no claims of fatality reductions).
- **13 Real Basins & Data Provenance (`results_prospective_2027/data_manifest.json`):** 7 US basins (Napa Glass, Butte Paradise, Sonoma Kincade, LA Eaton, LA Palisades, Orange Silverado, Maui Lahaina) and 6 South Korea basins (Goseong-Sokcho, Sancheong-Hadong, Uljin-Samcheok, Miryang, Uiseong-Andong, Gangneung) built from 55 real inputs (ERA5 2016-2026, USDM 2026, complete 2018-2025 CAL FIRE FRAP and NIFC+WFIGS histories, KR VIIRS 2019-2025, Copernicus DEM 30 m, OSM road graphs, ACS 5-year US demographics, and MOIS/HRSL + transparently flagged `*` municipal census fallback on 5 KR basins).
- **Escape-Margin Cartography & Certified Bottlenecks (`2,788` feasible origins):** `Regime_I = 79` (`2.83%`), `Regime_II = 2,709` (`97.17%`, median `delta_throat = 180.50 min`, p90 `282.50 min`), `Regime_III = 0` under S3 dispersal; `39/39` (`100%`) stdlib-verified dynamic separating min-cut certificates (`.json.xz`, `<= 8.17 MiB`), `0` MILP van entrapments, `390/390` (`100%`) zero-exposure Abort-Safe PNR trips (`1.5x` and `2.0x` acceleration).
- **Cryptographic Pre-Registration & Post-Season Scorer (`scripts/score_prospective_2027_postseason.py`):** Full canonical manifest payload sealed under `manifest_root_digest = eb81199ec75dd72f6a82fa8f472f61d263ad1358b53dc0aac6c6712dfd2966d3` (`check_code=True` default, unlisted-file guard, `--expected-root-sha256` pinning). Replay self-test passed (`22/22` bottleneck recall, `65/65` leave-by coverage, `0` late violations).
- **Adversarial Interrogation & Fix Round 1:** Resolved all 7 run-proven `/pstack:interrogate` findings plus all 6 SW5 G0 checks (fixed `14/14` contracted-index `Unnamed_*_E*` bottlenecks and `26/55` named bottlenecks to exact `cert[1]` cut-crossing arcs at `0.0-0.1 m` error; sealed full canonical manifest metadata; hardened scorer anti-substring, spatial radius, boolean, NaN, and date guards; upgraded US history to complete 2018-2025 FRAP + WFIGS 50 km circle with 0 `@` drafts; stripped all local/worktree paths and `"lives saved"` disclaimers). `G0 6/6 PASS` and `20/20` targeted `pytest` PASS.

## 3. What Failed / Was Rejected (Preserve Dead Ends!)
- Initial `vpd * gust` wind selector picked summer sea breeze on Eaton instead of NE Santa Ana; replaced with Fosberg/HDW kinetic-aridity `(wg**2) * vpd / rh_min` top 10%, sustained wind, and signed Copernicus DEM 30 m ray slope.
- One-way sink-only shelter node `1095` in `kr_gw_gangneung` caused `MILP F4 = 0`; fixed by filtering staging depots to `out_deg > 0` on the scenario graph (`MILP F4 = 263`, `PNR 30/30`).
- Global road-name medians and uncontracted `g_scen[e_idx]` indexing displaced `39/69` bottlenecks `> 500 m` from actual cut arcs; replaced with direct `cert[1]` cut-arc extraction via `c2.new_edge_orig_edges` (`0` bottlenecks `> 500 m`).

## 4. Files Created / Modified
- `src/prospective_2027.py`, `scripts/fetch_prospective_2027_data.py`, `scripts/build_prospective_2027_suite.py`, `scripts/plot_prospective_2027_figures.py`, `scripts/score_prospective_2027_postseason.py`, `tests/test_sw4_prospective_2027.py`
- `results_prospective_2027/` (`PROSPECTIVE_2027_MANIFEST.json`, `data_manifest.json`, `PROSPECTIVE_2027_REPORT.md`, `prospective_2027_suite_summary.json`, 13 basin JSONs, 13 `.json.xz` certificates, 2 `300 DPI` PNG figures)

## 5. Open Questions & Recommended Next Step
Run full hardened `scripts/wfg_campaign_gate.py` (Gates G0 through G5) on the rebased HEAD before pushing and opening ready stacked PR 3 off PR 248. Gated keys recommended to operator: `KOSIS_API_KEY`, `KMA_APIHUB_AUTH_KEY`, `NIFoS` operational sample.
