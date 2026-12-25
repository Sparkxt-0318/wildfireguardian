# Run Record: Sub-Swarm 2 Traffic Realism & Zero-Overhead Country/Biome Dispatch Registry

- **Date/Time (KST):** 2026-12-25 12:35
- **Agent & Model:** `antigravity`
- **Commit(s):** `8985bfd..04714eb` on `campaign27/sw2-traffic-biome-registry` (rebased cleanly onto `campaign27/sw5-stress-audit-harness` @ `6349e3a`)
- **Status:** `completed`

## 1. Goal
Close Exp 15 Structural Gap 4 on 64 real California PeMS stations plus Uiseong KEC VDS with zero evaluation-day leakage, add opt-in multi-modal and contraflow-transition dynamics, and implement a zero-overhead (`<= 2%` latency and memory) compiled Country/Biome Dispatch Registry (US, KR, CA, AU) with strict cross-country isolation.

## 2. What Was Tried & Audited Results
All simulation outputs are model outputs on reconstructed fire timing in simulated scenarios.
- **Frozen Benchmark Harness (`scripts/bench_sw2_traffic_and_registry.py`):** 64 CA PeMS stations (`9,216` 5-min bins, `0` errors), Uiseong KEC Dataset 148 VDS, and 7-fire plus differentiated CA/AU 1-core alternating latency and `tracemalloc` peak memory.
- **Gap 4 Closure (`src/traffic_realism.py`, `full_realism` preset with zero unsourced constants):** Per-edge OSM/PeMS lane overrides, pre-fire day-of-week-matched mid-corridor on/off-ramps, zero-leakage physical capacity lower bound `max(lofo, routine_anchored)`, and mainline 1-lane OSM motorway sliver healing cut Silverado I-5 S2 RMSE from `59.49 / 53.82` down to `22.59 / 20.77 km/h` (`-62.0% / -61.4%`), pooled 64-station S2 RMSE from `14.97 / 26.38` to `12.00 / 17.46 km/h`, `dirMAE` from `0.0693` to `0.0341` (`-50.8%`), and flow Spearman from `+0.2995` to `+0.4783` (`+59.7%`, Glass `+0.8839`), with `G1 PASS` (`mass_err <= 4.18e-14`, `0` FIFO/mono/`S4>S3` violations).
- **Zero-Overhead Country/Biome Dispatch Registry (`src/biome_registry.py`):** Immutable compiled `BiomeProfile` records (`US_WUI_CANYON`, `KR_MOUNTAIN_PINE`, `CA_BOREAL_HIGHWAY`, `AU_EUCALYPTUS_BLACKOUT`) enforced by `_validate_profile_country_isolation` and `BiomeContaminationError`. 1-core alternating overhead passed `<= 2%` on both 7 native fires (`full_realism` med `-1.93%`, max `+0.66%`, peakMem `0.00%`; `registry_only` med `-0.73%`, max `+0.30%`, peakMem `0.00%`) and differentiated CA/AU biome compilations (`full_realism` med `-2.23%`, peakMem `+0.97%`; `registry_only` med `+0.78%`, max `+1.45%`, peakMem `+0.97%`).
- **Adversarial Interrogation & Fix Round 1:** Resolved all 11 run-proven `/pstack:interrogate` findings (Excel timestamp minute rounding fixing 22.2% dropped rows, removing unsourced `3.2x` HOV cap from defaults, fixing `S4 > S3` contraflow clearing drag, isolating non-shelter rail hubs from civilian sinks, deduplicating apparatus drag per contracted cell, resetting contraflow re-activation ramp, wiring ignored config fields and deleting dead fields, closing `BiomeContaminationError` bypasses, returning compiled `router.bundle`, and stripping ephemeral scratch paths). Full `pytest tests/` passed `279/279` (`20/20` SW2 tests).

## 3. What Failed / Was Rejected (Preserve Dead Ends!)
- Pure routine-anchored LOFO cap scale degraded Saturday rural Kincade US-101 (`7.29 -> 9.52 km/h`); replaced with physical lower bound `max(lofo, routine_anchored)`.
- Unconditional Daganzo asymmetric merge (`1.60/0.60` and `1.20/0.85`) starved unmetered rural US-101 evacuee ramps (Glass RMSE `13.57 -> 20.42 km/h`); reverted from default and retained opt-in for metered arterials.
- Unsourced `multilane_hov_max_mult=3.2` activated on `18/18` Silverado stations and `0/46` US-101 stations; disabled from default `full_realism` and marked `UNSOURCED`.

## 4. Files Created / Modified
- `src/traffic_realism.py`, `src/biome_registry.py`, opt-in hooks in `src/dynamic_router.py` and `src/exp18_adaptive_multiepoch_synthesis.py`
- `scripts/bench_sw2_traffic_and_registry.py`, `tests/test_sw2_traffic_biome.py`
- `data_sw2_traffic_biome/data_manifest.json` + 3 pre-fire station routine JSONs
- `results_sw2_traffic_biome/SW2_REPORT.md`, `results_sw2_traffic_biome/sw2_benchmark_summary.json`
- `NEEDS.md` (Section 10: PeMS D7 2025, raw KEC VDS, CA/AU loop detectors)

## 5. Open Questions & Recommended Next Step
Run hardened `scripts/wfg_campaign_gate.py` (Gates G0 through G5) on the rebased HEAD before pushing and opening ready stacked PR 2 off `campaign27/sw5-stress-audit-harness`.
