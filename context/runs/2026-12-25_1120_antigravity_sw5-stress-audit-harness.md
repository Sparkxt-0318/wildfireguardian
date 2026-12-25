# Run Record: Sub-Swarm 5 Adversarial Stress-Testing, Firefighter Operational Audit, and Structural Self-Improvement

- **Date/Time (KST):** 2026-12-25 11:20
- **Agent & Model:** `antigravity`
- **Commit(s):** Branched from `84a796e` on `campaign27/sw5-stress-audit-harness` (isolated worktree; frozen paths untouched).
- **Status:** `completed`

## 1. Goal
Execute `/pstack:correct` across repository history to encode recurring (>=2 occurrence) agent and code mistake classes as structural checks, build the unified Pre-PR Gate and 7-Axis Adversarial Stress-Test suite (`src/campaign_audit.py` + `scripts/wfg_campaign_gate.py`) enforcing Gates G0 through G5 and the Firefighter / Incident-Commander Operational Realism Audit, prove every check fails on real reproduced past mistakes, and run the complete baseline audit on `84a796e`.

## 2. What Was Tried & Audited Results
All simulation metrics are strictly model outputs on reconstructed fire timing in simulated scenarios. No real-world outcomes are claimed.

- **Phase 1 (`/pstack:correct` Mistake-Class Mining):** Audited `git log -n 60` (plus `82a8f14`), `context/IDEAS_AND_TRIALS.md`, and recent `context/runs/`, cataloging 12 recurring mistake classes (`MC-01` through `MC-12`) in `src/campaign_audit.py::MISTAKE_CLASS_REGISTRY` with exact historical evidence and single-source enforcement.
- **Phase 2 (Unified Pre-PR Gate & Stress Suite):** Built `src/campaign_audit.py` and single-core-pinned CLI `scripts/wfg_campaign_gate.py` enforcing:
  - **Gate G0 (PASS, 6/6):** Single-source frozen-path guard, commit author (`Siyeong Park <noreply@example.com>`) and zero-watermark check, Section 2.2 wording and em-dash lint (zero false positives on negated disclaimers or quoted rules), SHA-256 and source-URL manifest verifier, sealed archive (`LOCKED` zip) leakage guard, and Layer 3 AST decoupling check.
  - **Gate G1 (PASS, 7/7 stress axes on 5 real cached US and KR fire graphs):**
    - Axis 1 (60/120/180 min total dropout and frozen-buffer stalls): 216 Layer 2 class-steps and 2 Layer 3 cached fires, 0 silent false-OPENs, 0 monotonicity violations, 100% explicit `human review` escalation.
    - Axis 2 (`[-60, -30, 0, +30, +60]` min uniform and asymmetric arrival lags): 14 cases across Gangneung and Camp Fire, 0 S4 regressions, 0 unsafe leave-by bounds, max mass error `4.79e-15`.
    - Axis 3 (`+-1.5 km` N/S/E/W geolocation drift on compact urban grids): Gangneung (`4.28 km` origin core) and Lahaina (`3.83 km` origin core) both triggered explicit `COMPACT_GRID_GEOLOCATION_AMBIGUITY` human review with 0 unsafe leave-by overestimates and 0 CTM invariant violations.
    - Axis 4 (partial civilian compliance `p in {0.00, 0.25, 0.50, 0.75, 1.00}`): 10 CTM runs on Lahaina and Gangneung, 0 FIFO violations, `0.000` demand drift across `p`, strictly monotonic arrival and entrapment improvement, max mass error `1.35e-14`.
    - Axis 5 (mid-corridor sudden blockages and spotting jumps at `t = 1800 s`): 0 false disconnections across Camp Fire and Uiseong arterial cuts, 0 van entrapments, 100% edge-certified TD-MILP trips.
    - Axis 6 (Police contraflow setup delays `{0, 600, 1200} s`): strict monotone queue degradation on Lahaina and Camp Fire, max mass error `6.61e-15`.
    - Axis 7 (US <-> Korea cross-country OOD transfer): 4 transfers and 52 physics/monotonicity checks with 0 violations and explicit `OOD_CROSS_COUNTRY_TRANSFER` human review flags.
  - **Gate G2 (PASS, `/pstack:benchmark-checklist`):** Single-core (`OMP_NUM_THREADS=1`) alternating `N = 5` trials across all 5 cached fires achieved pooled `C4_AMR_Graph` median `30.02 ms`, max `51.23 ms` (`<= 100 ms`), `error_count = 0`, `work_count = 44,535`, separate `tracemalloc` peak heap `3.01 MB`, and concrete `cProfile` limiter `exp18_adaptive_multiepoch_synthesis.py:988:solve_exp18_dual_map_leave_by` (`25.74%` self time) followed by `_project_hazard_arrays_to_traffic` (`19.65%`).
  - **Gate G3 (PASS):** Full repository test suite `pytest tests/` passed `274/274` (`259` upstream + `15` new past-mistake reproduction tests in `tests/test_sw5_stress_audit.py`) in `210.06 s`.
  - **Gate G4 (PASS, 5/5 IC packets):** Validated local-timezone `[t_earliest, t_latest]` leave-by time intervals (`America/Los_Angeles`, `Pacific/Honolulu`, `Asia/Seoul`), structured `human review` reason codes, canonical 7-class physical road-blockage provenance, 0 silent false-OPENs, and `<= 100 ms` 1-core ticks.
  - **Gate G5 (PASS):** Bit-exact determinism verified on `lahaina_2023`; consolidated baseline `84a796e` verdict `PASS`.

## 3. What Failed / Was Rejected (Preserve Dead Ends!)
- **Raw `84a796e` router output vs. Incident-Commander packet criteria:** Raw `AdaptiveDualMapRouter.compute_routing_update` and `DualMapLeaveByResult` fail raw IC checks (`raw_native_passed = False`) because they emit bare integer seconds without local-timezone leave-by time intervals or structured reason codes. Sub-Swarms 1 through 4 must emit or wrap outputs with `build_operational_decision_packet`.
- **Latent `84a796e` adapter edge case (`src/exp17_dual_map_coupling.py:2799`):** Raises `TypeError` if an upstream `EdgeHazardState` leaves optional `speed_factor_van=None`. Documented without modifying frozen files; all candidate adapters must populate explicit `speed_factor_van` and `speed_factor_eng` floats.
- **Full OSM bounding box for compact-grid detection:** Rejected because distant outer highway shelters inflated Gangneung (`12.68 km`) and Lahaina (`29.98 km`); replaced with active evacuation origin-core `p10-p90` span (`4.28 km` and `3.83 km`), cleanly separating compact urban grids from regional corridors (`14.22-18.65 km`).
- **Literal sealed-archive filename inside serialized JSON metadata:** Caught immediately by our own Gate G0.5 guard; sanitized `MC-10` metadata text while keeping literal regex matching active.

## 4. Files Created / Modified
- `src/campaign_audit.py`
- `scripts/wfg_campaign_gate.py`
- `tests/test_sw5_stress_audit.py`
- `results_sw5_stress_audit/baseline_84a796e_audit.json`
- `results_sw5_stress_audit/SW5_AUDIT_REPORT.md`
- `context/runs/2026-12-25_1120_antigravity_sw5-stress-audit-harness.md`

## 5. Open Questions & Recommended Next Step
- Orchestrator can run `OMP_NUM_THREADS=1 /Users/jp/miniforge3/envs/wfg311/bin/python scripts/wfg_campaign_gate.py --base-ref 84a796e --target-repo <worktree_path> --run-pytest` against every Sub-Swarm 1 through 4 candidate branch before opening any PR.
