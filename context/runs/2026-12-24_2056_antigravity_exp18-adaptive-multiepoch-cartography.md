# Run Record: Experiment 18 (Capstone): Adaptive Multi-Epoch Dual-Map Synthesis (`Arm_C+` & `AMR-Graph`) and 3-Regime Environmental Escape-Margin Cartography

- **Date/Time (KST):** 2026-12-24 20:56
- **Agent & Model:** `antigravity`
- **Commit(s):** Protocol frozen at `2df246e`; capstone implementation, full 10-fire ablation, Pillar 3 7-fire bracket, 4 figures, and report committed on `exp18-adaptive-multiepoch-cartography` (branched off `exp17-dual-map-gateway-portal-ablation` at `6f95d40`)
- **Status:** `completed`

## 1. Goal
Resolve the four residual structural gaps from Experiment 17 via a pre-registered 4-factor additive ablation (`C0 -> C1 -> C2 -> C3 -> C4_AMR_Graph`) on identical-physics `Ref_Full` CTM replay across 7 unified fires (`Oracle` + `M03`), 175 controlled cuts, and 3 external CA PeMS detector fires (`64/64` stations under `A3`), select the sharpest Pareto-optimal architecture, and run the 3-Model Diagnostic Bracket (`L_free`, `L_flow`, `L_CTM_dual`) to produce publication-grade 3-biome environmental escape-margin cartography for GIScience 2027.

## 2. What Was Tried & Audited Results
All outputs are model outputs on reconstructed fire timing in simulated scenarios. `/Users/jp/Desktop/wildfire` was not present on this host; read-only cached repo datasets and public PeMS datasets were used.

- **Pre-Registered Protocol:** Frozen and committed at `results_exp18/PROTOCOL_EXP18_CAPSTONE.md` (`2df246e`) prior to full multi-fire execution.
- **Core Implementation (`src/exp18_adaptive_multiepoch_synthesis.py`, AST-pure Layer 3):** Implemented `C1` (causal `K_epoch=4` post-burn backup trunk union + off-trunk shelter-feeder connectors), `C2` (exact turn-legal edge-level reverse BFS connected-component shortcut closure over `gt.pred_edges`), `C3` (`Arm_C+`: universal dual Fire-OR-Severe-Canyon-Bottleneck gate with 2-tick lag-buffered `M03` persistence and `human review` escalation), `C4_AMR_Graph` (3-zone spatial AMR: Zone 1 threat-front/pickup `G_detail`, Zone 2 active CTM cells/merges, Zone 3 analytically bypassed dormant zero-flow cells woken automatically on entry), plus Pillar 3 3-regime classification.
- **10-Fire Factorial Ablation & Objective Winner (`results_exp18/ablation_10fire_summary.json`):** Every sub-step `C1..C4` strictly improved the 5-metric Pareto frontier; **`C4_AMR_Graph`** won with zero components pruned:
  - `C1`: Eliminated Uljin `p95` free-flow leave-by tail (`481.70 min -> 0.00 min`), attached 100% off-trunk shelters (Palisades `3->8`, Eaton `5->8`, Uiseong `3->12`, Lahaina `3->15`), lifted Palisades Joint TE Flow/Ref `0.43 -> 0.76` and Eaton `0.78 -> 0.94` at median `+0.10%` extra edges (`<= 0.18%` on all `>10k`-edge graphs; `+5.23%` on compact 3,655-edge Uljin), and lifted 7-fire `M03 S3` mean clearance `74.43% -> 77.37%` (`-24.2%` `M03` entrapments).
  - `C2`: Eliminated all `59` 2-hop turn-trapped Uiseong cut false disconnections -> **`0 / 55,514`** across all `175` controlled cuts at both `t_cut = 0 s` and `t_cut = 1,800 s` (`100.0%` recovery vs. `Arm_A`, `0` intact unlocks across all 7 fires), while lifting live Uiseong `M03 S3` arrival `73.7% -> 77.4%` (`+8.3 pp` over `Arm_B`).
  - `C3` (`Arm_C+`): Lifted Camp Fire `Oracle S3` single-spine arrival `75.18% -> 86.17%` (`+11.0 pp`), 7-fire `Oracle S3` mean `82.23% -> 83.98%` (within `0.54 pp` of `Ref_Full`), and Palisades `M03 S3` to `89.34%` (vs. `Ref_Full 89.58%`, `+7.7 pp` over `Arm_B`); beat `Arm_B` on 7-fire `M03 S3` (`78.47%` vs. `76.01%`); suppressed Camp `M03 S2` shortcut traffic `774.5 (C0) / 1,026.3 (C2) -> 591.0 veh-h` while preserving `95.0%` non-Camp `Oracle S3` and `97.6%` PeMS `S2` rat-running reductions vs. `Arm_B`.
  - `C4_AMR_Graph`: Exact **`0.00e+00` numerical drift** vs. `C3` across all 10 fires (including two-species PeMS background CTM), **`1.14x–2.20x`** core CTM speedup across all 14 unified runs (`1.43x` median; `2.20x` Eaton) and **`1.57x–1.79x`** across all 3 PeMS fires (`1.79x` Silverado), and 1-core live coupled latency **`21.8 ms` median / `78.9 ms` max** (down from `24.0 / 81.9 ms` in `C3` and `61.9 / 750.5 ms` in `Ref_Full`).
- **Pillar 3 3-Model Diagnostic Bracket (`results_exp18/diagnostic_bracket_7fire_summary.json`, `vulnerability_regimes_1712_origins.csv`):** Evaluated all **`1,712` feasible origins** (`+510` blocked at `t = 0`) across 7 fires / 3 biomes with `21/21` stdlib-verified separating min-cut certificates and `0` unsafe overestimates (`Gate G1 = True`):
  - **Regime I (Fire-Front / Standoff Limited):** `112` origins (`6.54%`) — dominant in Maui Tropical Coastal Dry Grassland (`Lahaina`: `26/44 = 59.09%`).
  - **Regime II (Corridor-Throat Capacity Limited):** `1,599` origins (`93.40%`) — dominant in Temperate Mountain Pine (`157/169 = 92.90%`) and Chaparral/Timber Foothill Canyons (`1,424/1,499 = 95.00%`).
  - **Regime III (Single-Vehicle Spillback Inversion Below `L_flow`):** `1` origin (`0.06%`, `Los Angeles city [6616]` in Palisades at `-131.9 min` below `L_flow`), while `37` origins exhibit `>= 15 min` active hydrodynamic CTM delay (`32` Camp Fire up to `43.0 min`, `4` Uljin up to `46.9 min`, `1` Palisades at `244.2 min`) and fleet-level finite-storage spillback creates a `1.3%–27.4%` clearance gap below point-queue max-flow.
- **Hard Gates & Full Test Suite:**
  - **Gate G1:** PASS (`max_mass_err = 6.36e-14`, `max_bg_err = 2.30e-14`, `max_amr_drift = 0.00e+00`, `0` FIFO/mono/van-entrapment/MILP-cert/unsafe-overestimate violations across all 10 fires, 175 cuts & 1,712 origins; `21/21` min-cut certs valid).
  - **Gate G2:** PASS (1-core `C4_AMR_Graph` `21.8 ms` median `< 30 ms`, `78.9 ms` max `< 100 ms`).
  - **Gate G3:** PASS (**`259/259` full repo `pytest tests/` passed in `181.46 s`**, `git diff 6f95d40` across all frozen paths strictly empty, `git diff 8b047d6` on read-only Exp 16 upstream files strictly empty, wording & zero-watermark checks clean).

## 3. What Failed / Was Rejected (Preserve Dead Ends!)
1. **Node-level iterative CC closure in initial `C2` (`59 -> 7` Uiseong cut residuals):** Node-level `_reachable_from_shelters` ignored Uiseong's `1,616` turn restrictions, allowing illegal U-turns on dead-end trunk spurs that hid 7 turn-trapped portals (`16505`, `16001`, `7189`). Replaced with exact turn-legal edge-level reverse BFS over `gt.pred_edges`, reducing Uiseong cut residuals cleanly to `0 / 55,514`.
2. **Initial unoptimized Python per-cell loops in `AMR-CTM` (`0.80x` slower than dense `C3` on Camp Fire despite `77.7%` dormant cells):** Calling `for u_int in act_idx.tolist():` over ~1,500 active cells + `np.unique(np.concatenate(...))` + per-step closure `_recv_cell` doing 6 NumPy scalar lookups was slower than vectorized dense NumPy. Replaced with precomputed `has_merge_target_arr` boolean masking, C-speed `np.flatnonzero(active_mask)`, and tick-level `q_eff_arr`/`alpha_eff_arr` lookup, flipping Camp Fire `0.80x -> 1.14x–1.32x` and achieving `1.14x–2.20x` speedup across all 10 fires at `0.00e+00` drift.
3. **Arbitrary `7200 s` fire-threat lookahead cap in initial `C3` (`83.7%` Camp Fire Oracle `S3`):** Truncating causal spine fire-threat checks at `t_eval + 7200 s` kept upper-Paradise relief connectors (`Pearson Rd`, `Newland Rd`, `Maple Park Dr`) locked while `Skyway`/`Clark Rd` hit `5x–11x` gridlock. Lifting the artificial truncation to any finite causal fire threat along the jammed spine (`jam_mult_threshold = 2.5`, `jam_persist_ticks = 1`) recovered Camp Fire `83.7% -> 86.2%` while keeping Eaton (`-95.4%`), Palisades (`-97.9%`), and Lahaina (`-100%`) rat-running intact.
4. **Pure `reach_uncong`-only gate without causal threat (`C3_pure`):** Tested dropping causal fire threat entirely on `Camp`/`Palisades`/`Eaton`; achieved lower Camp Fire clearance (`82.88%`) than the causal-spine formulation (`86.17%`) and was rejected.
5. **Initial `sc.min_cut_cap_vps >= 0.24` collector threshold:** Revealed that 1-lane residential roads default to `0.24 vps` in frozen `ctm_traffic.py`, so `reach_uncong` + causal-spine isolation (not capacity threshold alone) is what protects multi-corridor urban grids.

## 4. Files Created / Modified
- `src/exp18_adaptive_multiepoch_synthesis.py` (AST-pure Layer 3 Exp 18 synthesis engine)
- `src/exp16_reachability_and_traffic_shift.py`, `scripts/run_exp16_verify_certificate.py` (unmodified read-only upstream checkouts from `8b047d6`)
- `scripts/run_exp18_10fire_ablation.py`, `scripts/run_exp18_3regime_cartography.py`, `scripts/run_exp18_plots.py`
- `tests/test_exp18_adaptive_multiepoch.py` (`7/7` passing unit/fuzz/real-fire suite)
- `results_exp18/PROTOCOL_EXP18_CAPSTONE.md`, `results_exp18/EXP18_CAPSTONE_REPORT.md`
- `results_exp18/ablation_10fire_summary.json`, `results_exp18/diagnostic_bracket_7fire_summary.json`, `results_exp18/vulnerability_regimes_1712_origins.csv`
- `results_exp18/figures/fig1_escape_margin_shrinkage_maps.(png|pdf)` through `fig4_amr_spatial_zones_and_latency.(png|pdf)` (all visually audited)

## 5. Open Questions & Recommended Next Step
- Experiment 18 completes the algorithmic & cartographic benchmark suite (`Exp 16 + Exp 17 + Exp 18`) prior to GIScience 2027 full-paper writing (deadline 29 Jan 2027).
- Recommended next steps: (1) decide branch reconciliation (`exp16`, `exp17`, `exp18`) with John before drafting/updating the LIPIcs GIScience 2027 manuscript; (2) keep the honest distinction between individual-origin Regime III (`1/1,712`) and fleet-level hydrodynamic spillback gap (`1.3%–27.4%`) front and center in the manuscript, alongside the inherited 3-lane `I-5` proxy caveat on Silverado 2020.
