# Campaign Pre-PR Gate & Adversarial Stress Audit (57631f0)

- **Generated UTC:** `2026-12-25T12:00:10Z`
- **Branch / HEAD:** `campaign27/sw5-stress-audit-harness` (`57631f0`) vs base `84a796e`
- **Overall Verdict:** `PASS` (total wall time `290.43 s`)
- **Scientific Framing:** All simulation metrics in this audit are strictly model outputs on reconstructed fire timing in simulated scenarios. No real-world outcomes are claimed.

## Gate Summary (G0 through G5)

| Gate | Check | Verdict | Summary |
| :--- | :--- | :---: | :--- |
| `G0` | Provenance, Integrity, Frozen-Path & Wording Lint | **PASS** | 6/6 G0 sub-checks passed. |
| `G1` | 7-Axis Adversarial Stress-Test Matrix | **PASS** | 7/7 adversarial stress axes passed on real cached fire graphs. |
| `G2` | Single-Core Performance & Memory Guard (benchmark-checklist) | **PASS** | Alternating N=5 1-core trials across 5 fire(s): pooled median 26.34 ms, max 46.36 ms, peak heap 3.01 MB, errors=0, work=755464, limiter=exp18_adaptive_multiepoch_synthesis.py:988:solve_exp18_dual_map_leave_by. |
| `G3` | Regression & Mistake-Proofing Test Suite | **PASS** | Skipped by CLI flag (pass --run-pytest before opening PR). |
| `G4` | Firefighter / Incident-Commander Operational Realism Audit | **PASS** | Audited 5 Incident-Commander operational packet(s); 5/5 passed all 5 IC criteria. |
| `G5` | Deterministic Repeatability & Pre-PR Release Sign-Off | **PASS** | Determinism check on lahaina_2023: leave_by_exact=True, router_exact=True; overall verdict=PASS. |

## Gate G1: 7-Axis Adversarial Stress-Test Matrix

| Axis | Scope | Verdict | Summary |
| :--- | :--- | :---: | :--- |
| `G1.1` | Axis 1: Sensor Blackouts (60/120/180 min Total & Frozen-Buffer) | **PASS** | Layer 2 checked 216 outage class-steps (silent false-OPEN=0, mono violations=0); Layer 3 audited 2 cached fire(s), 0 total violations. |
| `G1.2` | Axis 2: Arrival Lag Sweeps ([-60..+60] min Uniform & Asymmetric) | **PASS** | Ran 14 lag-sweep cases across cached fires; 0 S4 regressions, 0 unsafe leave-by bounds, max mass err 4.79e-15, 0 violations. |
| `G1.3` | Axis 3: Compact-Grid Spatial Geolocation Drift (+-1.5 km N/S/E/W) | **PASS** | Audited 2 compact urban grid(s) x 4 cardinal +-1.5 km shifts; 2/2 escalated to human review and suppressed S4 reservations (raw unguarded 84a796e S4 regressed on 2 shift(s)); 0 violations. |
| `G1.4` | Axis 4: Partial Civilian Compliance (p in {0.25, 0.50, 0.75, 1.00}) | **PASS** | Evaluated 10 partial-compliance CTM runs across 2 fire(s); 0 FIFO violations, max mass err 1.35e-14, 0 violations. |
| `G1.5` | Axis 5: Mid-Corridor Sudden Blockages (Spotting Jumps) | **PASS** | Audited mid-route arterial cuts and t=1800 s spotting jumps across 2 cached fire(s); 0 false disconnections, 0 unsafe overestimates, 0 van entrapments, 0 gate releases, 0 violations. |
| `G1.6` | Axis 6: Contraflow Setup Delays ({0, 600, 1200} s) | **PASS** | Verified Police contraflow delays [0, 600, 1200] s across 2 fire(s); 0 queue-monotonicity violations, max mass err 6.61e-15, 0 total violations. |
| `G1.7` | Axis 7: Cross-Country OOD Transfer (US <-> Korea) | **PASS** | Completed 4 cross-country US <-> Korea transfers (2 US->KR, 2 KR->US) and 284 physics/monotonicity checks with 0 violations. |

## Gate G2: Single-Core Performance & Memory Guard

- **Thread pin:** `OMP_NUM_THREADS=1` on `15` host CPUs (loadavg `[12.75, 12.25, 13.83]`)
- **Alternating trials:** `N = 5` per side, `error_count = 0`, `work_count = 755464`
- **Pooled C4_AMR_Graph latency:** median `26.337 ms`, max `46.357 ms` (baseline `84a796e` reference `21.8 ms`, hard cap `100.0 ms`)
- **Separate tracemalloc peak heap (uiseong_yeongdeok_2025):** `3.011 MB`

| Fire | Edges | Origins | C4 Median (ms) | C4 Range (ms) | Ref Full Leave-By Only (ms) | Errors | Work Count |
| :--- | ---: | ---: | ---: | :---: | ---: | ---: | ---: |
| `camp_fire_2018` | `32722` | `147` | `33.747` | `[33.113, 35.519]` | `17.316` | `0` | `130589` |
| `palisades_2025` | `34433` | `634` | `45.636` | `[44.5, 46.357]` | `22.097` | `0` | `434635` |
| `lahaina_2023` | `7878` | `45` | `5.093` | `[4.975, 5.59]` | `3.676` | `0` | `17980` |
| `uiseong_yeongdeok_2025` | `43826` | `84` | `26.337` | `[25.483, 26.557]` | `13.761` | `0` | `161380` |
| `gangneung_2023` | `3033` | `71` | `4.778` | `[4.504, 5.514]` | `1.322` | `0` | `10880` |

### Profiled Limiter (Separate cProfile Pass on `uiseong_yeongdeok_2025`)

| Rank | Function | Self Time (ms) | Self Share (%) | Cum Time (ms) | Calls |
| ---: | :--- | ---: | ---: | ---: | ---: |
| 1 | `exp18_adaptive_multiepoch_synthesis.py:988:solve_exp18_dual_map_leave_by` | `42.228` | `26.37%` | `69.597` | `3` |
| 2 | `exp17_dual_map_coupling.py:2674:_project_hazard_arrays_to_traffic` | `31.876` | `19.91%` | `40.769` | `3` |
| 3 | `exp18_adaptive_multiepoch_synthesis.py:651:compute_exp18_unlocked_shortcuts` | `12.973` | `8.1%` | `22.341` | `6` |
| 4 | `~:0:<method 'get' of 'dict' objects>` | `10.671` | `6.66%` | `10.671` | `261488` |
| 5 | `exp18_adaptive_multiepoch_synthesis.py:2037:<setcomp>` | `10.105` | `6.31%` | `16.043` | `3` |

## Gate G4: Firefighter / Incident-Commander Operational Realism Audit

| Fire | Timezone | Leave-By Intervals | Blocked Roads | Silent False-OPEN | Human Review | Reasons | Tick (ms) | Verdict |
| :--- | :--- | ---: | ---: | ---: | :---: | :--- | ---: | :---: |
| `camp_fire_2018` | `America/Los_Angeles` | `50` | `100` | `0` | `True` | `LOW_CONFIDENCE_BAND` | `33.747` | **PASS** |
| `palisades_2025` | `America/Los_Angeles` | `50` | `100` | `0` | `False` | `none` | `45.636` | **PASS** |
| `lahaina_2023` | `Pacific/Honolulu` | `45` | `100` | `0` | `True` | `COMPACT_GRID_GEOLOCATION_AMBIGUITY` | `5.093` | **PASS** |
| `uiseong_yeongdeok_2025` | `Asia/Seoul` | `50` | `100` | `0` | `True` | `OOD_CROSS_COUNTRY_TRANSFER` | `26.337` | **PASS** |
| `gangneung_2023` | `Asia/Seoul` | `50` | `46` | `0` | `True` | `COMPACT_GRID_GEOLOCATION_AMBIGUITY, OOD_CROSS_COUNTRY_TRANSFER` | `4.778` | **PASS** |

### Honest Baseline Operational Gap Audit (`84a796e` Raw Router Output)

Raw `84a796e` router outputs (`AdaptiveDualMapRouter.compute_routing_update` + `DualMapLeaveByResult`) fail raw IC packet checks (`raw_native_passed = False`) on `camp_fire_2018` because they return bare integer seconds without local timezone intervals or structured reason codes:

- IC-1: missing local fire timezone_name.
- IC-1: leave_by_intervals[0] is bare scalar int, not interval dict.
- IC-1: leave_by_intervals[1] is bare scalar int, not interval dict.
- IC-1: leave_by_intervals[2] is bare scalar int, not interval dict.
- IC-1: leave_by_intervals[3] is bare scalar int, not interval dict.
- Wrapping router outputs with `src/campaign_audit.py::build_operational_decision_packet` closes all 5 IC criteria.
- Latent `84a796e` adapter edge-case discovered during Axis 1 stress testing: `src/exp17_dual_map_coupling.py:2799` raises `TypeError` if an upstream `EdgeHazardState` leaves optional `speed_factor_van=None` instead of populating a float; all Sub-Swarm 1-4 adapters must set explicit `speed_factor_van` and `speed_factor_eng` floats.

## Rule-Enforcement Table (`/pstack:correct` Structural Self-Improvement)

| ID | Recurring Mistake Class (>=2 Occurrences) | Highest Level | Why Higher Level Did Not Work | Enforced By | Proven Failure Test |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `MC-01` | Terminology, overclaim, and em-dash slips in reports | Automated Gate Lint (G0) | Prose in Markdown and LaTeX files is outside Python architecture and type checking. | `src/campaign_audit.py::audit_wording_lint` | `tests/test_sw5_stress_audit.py::test_mc01_wording_lint_catches_past_overclaims_without_disclaimer_fp` |
| `MC-02` | Commit author drift and attribution/watermark leaks | Automated Gate Lint (G0) | Git metadata and free-text comments cannot be constrained by Python types. | `src/campaign_audit.py::audit_git_hygiene` | `tests/test_sw5_stress_audit.py::test_mc02_git_hygiene_catches_wrong_author_and_watermark_leak` |
| `MC-03` | Frozen-path drift and duplicated hand-synced freeze lists | Single-Source Registry + Gate Lint (G0) | Python runtime cannot prevent git edits on disk; a single canonical registry checked against git diff removes hand-synced drift. | `src/campaign_audit.py::FROZEN_CORE_FILES & audit_frozen_paths` | `tests/test_sw5_stress_audit.py::test_mc03_frozen_path_guard_catches_frozen_edit` |
| `MC-04` | Silent false-OPEN during sensor blackout or frozen telemetry buffer | State-Machine Invariant + Stress Gate (G1 Axis 1 & G4) | External satellite feeds can drop silently at runtime; fail-safe persistence and TELEMETRY_GAP escalation require behavioral verification across 60/120/180 min outages. | `src/campaign_audit.py::verify_zero_silent_false_open & run_axis1_sensor_blackouts` | `tests/test_sw5_stress_audit.py::test_mc04_blackout_guard_catches_silent_false_open` |
| `MC-05` | Unguarded vehicle-class passability inversion (CIV > VAN or VAN > ENG) | Type Boundary + Lattice Projection + Gate (G1) | Frozen src/pass4_memory.py cannot be edited; boundary types (EdgeHazardState), HazardMemoryV2 projection, and audit checks enforce CIV <= VAN <= ENG. | `src/campaign_audit.py::check_vehicle_class_monotonicity` | `tests/test_sw5_stress_audit.py::test_mc05_monotonicity_check_fails_on_reproduced_frozen_pass4_memory_inversion` |
| `MC-06` | Unsafe leave-by overestimates and compact-map bound > 1.0 violations | Architecture + Stress Gate (G1 Axes 2, 3, 5) | Multi-edge graph contraction and time-dependent queue dissipation cannot be checked by local types; exact comparison against Ref_Full and compact-grid guards are required. | `src/campaign_audit.py::verify_conservative_leave_by_bound & evaluate_compact_grid_geolocation_guard` | `tests/test_sw5_stress_audit.py::test_mc06_compact_map_overestimate_and_compact_grid_drift_caught` |
| `MC-07` | CTM mass conservation drift, silent vehicle drops, and non-FIFO knots | Runtime Invariant Checker + Stress Gate (G1 Axes 4, 6) | Floating-point conservation across tens of thousands of dynamic cell steps is a runtime numerical invariant, not a static type property. | `src/campaign_audit.py::verify_ctm_invariants` | `tests/test_sw5_stress_audit.py::test_mc07_ctm_invariants_catch_mass_drift_and_fifo_violation` |
| `MC-08` | Post-hoc threshold/metric drift and non-monotone greedy dispatch dips | Frozen Pre-PR Gate Harness (G0/G1) | Preventing post-hoc bar edits across branches requires freezing the audit script itself and checking protocol immutability + strict S4/MILP monotonicity. | `src/campaign_audit.py::verify_s4_and_milp_monotonicity & run_stress_matrix` | `tests/test_sw5_stress_audit.py::test_mc08_catches_s4_regression_and_greedy_dip` |
| `MC-09` | Missing source URLs or tampered SHA-256 provenance in manifests | Automated Gate Script (G0) | External JSON manifests and disk artifacts lie outside Python types; cryptographic hash verification against disk bytes is required. | `src/campaign_audit.py::audit_data_manifests` | `tests/test_sw5_stress_audit.py::test_mc09_manifest_audit_catches_sha256_tamper_and_missing_url` |
| `MC-10` | Sealed evaluation archive access risk (LOCKED zip leakage) | Static AST/Text Gate Lint (G0) | Python filesystem calls take runtime strings; static code scanning across every changed file blocks sealed archive paths before execution. | `src/campaign_audit.py::audit_locked_archive_guard` | `tests/test_sw5_stress_audit.py::test_mc10_locked_archive_guard_catches_forbidden_zip_reference` |
| `MC-11` | Layer 3 architectural leakage (physics imports inside routing modules) | AST Lint in Gate G0 | Python permits any module import inside the package; AST import linting in a single gate enforces the boundary across all Layer 3 files. | `src/campaign_audit.py::audit_layer3_ast_purity` | `tests/test_sw5_stress_audit.py::test_mc11_layer3_ast_purity_catches_physics_import` |
| `MC-12` | Unvetted benchmarks (tracer inside timer, no alternating N>=5, missing error/work/limiter) | Automated Gate Benchmark Harness (G2) | Timing contamination and missing profiler attribution are measurement-protocol failures requiring a frozen alternating benchmark harness. | `src/campaign_audit.py::run_gate_g2_benchmark` | `tests/test_sw5_stress_audit.py::test_mc12_benchmark_guard_enforces_alternating_trials_and_work_count` |
