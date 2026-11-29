# Experiment I: Formal Software Verification, Exhaustive Real-Event Certification, True Solver Mutation Testing, and Empirical Scaling Laws

**Scope**: Tiers 0, 1, and 2 (Baseline Assisted Evacuation, Forest Service Corridor Defense, Police Contraflow/Priority-Lane, and Abort-Safe Point-of-No-Return Certification) on the coupled stack `G3r_1000m + P3 + Exact Multi-Trip Fleet MILP + Abort-Safe PNR`.

**Machine & Environment**: Apple Silicon macOS (15 cores, 24 GB RAM), Python 3.13.13, `pytest 9.2.0`, `scipy 1.18.0`, `numpy 2.5.0`. All verification certificates are checked independently by [`verify_coupled_certificate.py`](verify_coupled_certificate.py), which uses Python standard-library modules only and has zero imports from `src/` or third-party solvers (verified by AST import audit in `tests/test_certificate_verifier.py`).

---

## Executive Summary

| Verification Pillar | Workload & Sample Size | Primary Metric | Result | Wall Time | Machine-Readable Artifact |
|---|---|---|---|---|---|
| **Part 1**: Exhaustive Real-Event Certificate Corpus | All `12` real-event snapshots (`8` Uiseong-Andong + `4` Camp Fire), `1,244` threatened village-snapshots at `severe (4x)` | Independent stdlib verification pass rate | **`1,244 / 1,244` (`100.00%`) `[VALID]`**, `0` failures; median verify `406.5 ms` (`p95 = 743.7 ms`) | `1,313.0 s` (12 workers; `540.0 s` verify CPU) | [`results/exp1_exhaustive_certs.json`](results/exp1_exhaustive_certs.json) & [`results/cert_corpus/`](results/cert_corpus/MANIFEST.json) |
| **Part 2**: True Solver-Code & Verifier-Code Mutation Audit | `37` AST-verified code-level semantic mutants across `6` core modules | Mutation Kill Score (Before → After new tests) | **`28/37` (`75.68%`) → `37/37` (`100.00%`)**, `0` non-equivalent survivors | `214.6 s` before; `129.6 s` after | [`results/exp1_mutation_audit.json`](results/exp1_mutation_audit.json) & [`tests/test_mutation_killers.py`](tests/test_mutation_killers.py) |
| **Part 3**: Adversarial Differential Fuzzing | `10,000` randomized dynamic graphs (`2,000` × `5` regimes; `18,018` village checks) vs. brute-force oracles | Oracle disagreements & invariant violations | **`0` disagreements, `0` invariant failures**; `2,196/2,196` certs `[VALID]`; `0` shock entrapments across `672` worlds | `11.2 s` (6 workers) | [`results/exp1_fuzz_10k.json`](results/exp1_fuzz_10k.json) |
| **Part 4**: Empirical Complexity & Scaling Laws | `1k, 5k, 25k, 50k, 100k` synthetic WUI networks (`2` seeds each) + `2` real events, single-core, `k ∈ {1, 2, 3}` | Power-law exponent (`P3` warm vs `P2-Exact`) | `k=1`: `E^1.068` vs `E^1.047`; `k=2`: `E^1.236` vs `E^1.908` (`93–98x` at `100k`); `k=3`: `E^1.484` vs `E^2.813` (`10,756–15,404x` at `100k`, `32,288x` on Camp Fire) | `348.2 s` (unbiased `P2` + verified `tracemalloc`) | [`results/exp1_scaling_laws.json`](results/exp1_scaling_laws.json) |

---

## Part 1: Exhaustive Real-Event Certificate Corpus (`1,244` Independent Certificates)

### 1.1 Protocol & Storage Architecture
[`scripts/run_exp1_exhaustive_certs.py`](scripts/run_exp1_exhaustive_certs.py) evaluates every threatened village-snapshot across all `12` real-event snapshots under `G3r_1000m + P3(k=2) + Exact MILP + Abort-Safe PNR` at `severe (4x)` civilian congestion (`8` Uiseong-Andong 2025 snapshots × `84` villages = `672`; `4` Camp Fire 2018 snapshots × `143` threatened villages = `572`; total **`1,244`** village-snapshots).

Every single village-snapshot emits a standalone `wfg-coupled-defense-cert-v1` JSON object containing the complete graph, corridor partition, Police contraflow set, baseline claim, defended witness (when ground-feasible), abort-safety PNR block (Part iv), and root-cause / ground-infeasibility proof (Part v). Each standalone JSON is individually parsed and verified in-process by `verify_coupled_certificate.verify_certificate(...)` with zero solver imports.

To stay well under `200 MB` on disk without sacrificing per-certificate independence, the full `1,244`-certificate corpus (`1,854.17 MB` uncompressed) is stored as 12 lossless `lzma`-compressed JSONL files (`5.17 MB`, `358.9x` compression ratio; directly accepted by `verify_coupled_certificate.py`) alongside `25` raw uncompressed JSON sample certificates (`40.40 MB`) covering every resolution tier, infeasibility sub-reason, and PNR phase under [`results/cert_corpus/samples/`](results/cert_corpus/samples/). Total disk footprint: **`45.57 MB`**. Standalone CLI spot-checks (`verify_coupled_certificate.py results/cert_corpus/samples/*.json` and `results/cert_corpus/camp_20181108_0900PST.certs.jsonl.xz`) independently confirmed `25/25` and `143/143` `[VALID]`.

### 1.2 Corpus-Wide Verification & Proof-Check Summary

| Metric | Value |
|---|---|
| Total standalone certificates generated & verified | **`1,244`** |
| Passed / Failed / Pass Rate | **`1,244` / `0` / `100.00%`** |
| Verification latency per certificate (min / p25 / median / p75 / p95 / p99 / max) | `118.6 ms` / `309.8 ms` / **`406.5 ms`** / `528.6 ms` / **`743.7 ms`** / `887.5 ms` / **`1,370.0 ms`** |
| Total independent verification CPU time (`1,244` certs) | `540.02 s` |
| End-to-end corpus generation + verification wall time (`12` workers) | `1,313.00 s` |
| Isolated single-certificate verifier `tracemalloc` peak memory (across 12 snapshots) | `63.10–73.03 MB` |
| Peak worker OS resident memory (`ru_maxrss`, multi-snapshot worker process) | `4,451.97 MB` |
| Raw standalone JSON size (min / p25 / median / p75 / p95 / max) | `1.17 MB` / `1.18 MB` / **`1.73 MB`** / `1.82 MB` / **`2.23 MB`** / `2.33 MB` |
| Exact 1-second hold minimality independently verified | `5 / 5` (`1` `TIER_1_FOREST` + `4` `JOINT_TIER_1_2`) |
| Single-agency infeasibility independently verified (neither Forest alone nor Police alone suffices) | `4 / 4` (`JOINT_TIER_1_2`) |
| Upper-bound ground infeasibility verified (simultaneous `3,600 s` holds on all admissible corridors on `g_free`) | `88 / 88` (`73` hold-cap/budget + `15` crew-unreachable) |
| Abort-safety PNR verified on unheld baseline `g0` | `815 / 815` (`706` `full_abort_safe`, `108` `outbound`, `1` `loading`, `0` `immediate_exposure`) |

### 1.3 Breakdown by Diagnosis Cause, Verified Resolution Tier, and Infeasibility Sub-Reason

| Diagnosis Cause | Count | Verified Resolution Tier | Count | Notes / Honest Findings |
|---|---:|---|---:|---|
| `OPEN_TIER0` | `746` | `TIER_0_BASELINE` | `746` | Baseline round-trip feasible at `4x` congestion; empty holds & Police; exact leave-by `T0` and earliest operational PNR verified |
| `CAUSE_FIRE_HOLDABLE` | `1` | `TIER_1_FOREST` | `1` | Uiseong `12:00 KST` `v23042` (`관덕리`); exact 1-s hold minimality verified |
| `CAUSE_CONGESTION_ONLY` | `66` | `TIER_2_POLICE` | `64` | Police contraflow unlocks round-trip; `0` Forest holds |
| `CAUSE_CONGESTION_ONLY` (buffer-blocked) | *(2 of 66)* | `GROUND_INFEASIBLE_TIERS_0_2` | `2` | **Honest failure case**: on `camp_20181108_0730PST`, `2` congestion-only villages require road segments whose fire arrival falls inside the `10`-minute Police arrival safety buffer (`POLICE_BUFFER_EXCEEDED_ON_CONGESTED_ROUTE`), so no admissible Police corridor unlocks them |
| `CAUSE_JOINT_FIRE_AND_CONGESTION` | `4` | `JOINT_TIER_1_2` | `4` | Uiseong `00:00/01:00/12:00 KST` (`사촌리`) + Camp `08:30 PST` (`Kilcrease Circle / Sean Court`); both single-agency infeasibility and 1-s minimality verified |
| `CAUSE_UNHOLDABLE_CUTOFF` | `427` | `GROUND_INFEASIBLE_TIERS_0_2` | `427` | `263` `ALREADY_BURNING_AT_T0`, `76` `VILLAGE_BURNS_BEFORE_VAN_LOADING`, `73` `EXCEEDS_HOLD_CAP_OR_CORRIDOR_BUDGET`, `15` `CREW_UNREACHABLE_BEFORE_FIRE` |
| **Total** | **`1,244`** | **Total** | **`1,244`** | **`1,244 / 1,244` (`100.00%`) `[VALID]`** |

### 1.4 Per-Snapshot Certificate Verification Table (All 12 Real-Event Snapshots)

| Snapshot | Threatened | Verified `[VALID]` | `T0` Base | `T1` Forest | `T2` Police | `Joint T1+2` | Ground Infeas. | PNR (`full` / `out` / `load`) | Verify Median (`ms`) | Verify p95 (`ms`) | Verify Max (`ms`) | Single-Cert `tracemalloc` (`MB`) | `.jsonl.xz` (`KB`) |
|---|---:|---:|---:|---:|---:|---:|---:|---|---:|---:|---:|---:|---:|
| Uiseong `00:00 KST` (`fire_discs`) | `84` | `84` | `48` | `0` | `0` | `1` | `35` | `47 / 2 / 0` | `444.9` | `750.3` | `1,233.8` | `63.1` | `487.1` |
| Uiseong `01:00 KST` (`fire_discs`) | `84` | `84` | `48` | `0` | `0` | `1` | `35` | `47 / 2 / 0` | `432.8` | `707.2` | `1,184.6` | `63.1` | `487.1` |
| Uiseong `12:00 KST` (`fire_discs`) | `84` | `84` | `43` | `1` | `2` | `1` | `37` | `44 / 3 / 0` | `475.7` | `762.5` | `1,362.1` | `64.6` | `454.6` |
| Uiseong `14:00 KST` (`fire_discs`) | `84` | `84` | `42` | `0` | `2` | `0` | `40` | `43 / 1 / 0` | `495.9` | `767.3` | `942.5` | `65.0` | `425.1` |
| Uiseong `15:00 KST` (`fire_discs`) | `84` | `84` | `35` | `0` | `0` | `0` | `49` | `33 / 2 / 0` | `416.7` | `715.5` | `766.5` | `68.2` | `458.4` |
| Uiseong `16:00 KST` (`fire_discs`) | `84` | `84` | `24` | `0` | `0` | `0` | `60` | `23 / 1 / 0` | `514.6` | `932.0` | `1,198.6` | `73.0` | `405.1` |
| Uiseong `18:00 KST` (`choi_raster`) | `84` | `84` | `42` | `0` | `1` | `0` | `41` | `41 / 2 / 0` | `453.2` | `754.1` | `896.2` | `63.1` | `427.6` |
| Uiseong `21:00 KST` (`choi_raster`) | `84` | `84` | `41` | `0` | `1` | `0` | `42` | `38 / 4 / 0` | `566.1` | `812.4` | `880.5` | `67.0` | `510.8` |
| Camp `07:30 PST` (`nist_rbf`) | `143` | `143` | `132` | `0` | `1` | `0` | `10` | `108 / 25 / 0` | `284.4` | `489.7` | `611.2` | `64.5` | `390.0` |
| Camp `08:00 PST` (`nist_rbf`) | `143` | `143` | `116` | `0` | `15` | `0` | `12` | `106 / 25 / 0` | `328.4` | `521.4` | `618.4` | `64.6` | `405.0` |
| Camp `08:30 PST` (`nist_rbf`) | `143` | `143` | `92` | `0` | `33` | `1` | `17` | `99 / 26 / 1` | `376.1` | `576.8` | `1,370.0` | `64.6` | `431.6` |
| Camp `09:00 PST` (`nist_rbf`) | `143` | `143` | `83` | `0` | `9` | `0` | `51` | `77 / 15 / 0` | `452.1` | `563.3` | `627.5` | `64.6` | `408.1` |
| **All 12 Snapshots** | **`1,244`** | **`1,244` (`100%`)** | **`746`** | **`1`** | **`64`** | **`4`** | **`429`** | **`706 / 108 / 1`** | **`406.5`** | **`743.7`** | **`1,370.0`** | **`63.1–73.0`** | **`5,290.5` (`5.17 MB`)** |

---

## Part 2: True Solver-Code & Verifier-Code Mutation Testing (`37` Mutants)

### 2.1 Methodology & Sandbox Guardrails
[`scripts/run_exp1_mutation_audit.py`](scripts/run_exp1_mutation_audit.py) injects `37` distinct, realistic code-level semantic faults directly into isolated temporary repository copies (each pre-validated for unique substring matching and valid `ast.parse()` syntax). Before testing any mutant, the harness verifies that an **unmutated sandbox** passes the entire test suite cleanly (`rc = 0`) and explicitly rejects collection/import errors (`rc = 2`), guaranteeing that every kill is caused by a true assertion failure rather than harness breakage.

### 2.2 Per-Module Kill Score (Before vs. After Adding Targeted Tests)

| Module | Mutants Defined | Killed Before (`32` tests) | Kill Score Before | Killed After (`42` tests) | Kill Score After |
|---|---:|---:|---:|---:|---:|
| [`src/solvers.py`](src/solvers.py) | `10` | `9` | `90.0%` | **`10`** | **`100.0%`** |
| [`src/fleet_milp.py`](src/fleet_milp.py) | `9` | `6` | `66.7%` | **`9`** | **`100.0%`** |
| [`src/abort_safety.py`](src/abort_safety.py) | `6` | `5` | `83.3%` | **`6`** | **`100.0%`** |
| [`src/diagnosis.py`](src/diagnosis.py) | `3` | `3` | `100.0%` | **`3`** | **`100.0%`** |
| [`src/traffic_contraflow.py`](src/traffic_contraflow.py) | `4` | `2` | `50.0%` | **`4`** | **`100.0%`** |
| [`verify_coupled_certificate.py`](verify_coupled_certificate.py) | `5` | `3` | `60.0%` | **`5`** | **`100.0%`** |
| **Total** | **`37`** | **`28 / 37`** | **`75.68%`** | **`37 / 37`** | **`100.00%`** |

**Honest Equivalent-Mutant Discovery**: During mutant construction, an initial narrow version of `SOL_09` that removed only the early `if load_end >= vb_v: continue` guard in `eval_round_trip_all_villages` proved to be a **redundant-guard equivalent mutant**, because the subsequent line `max_vdep = min(max_vdep, vb_v - 1)` independently enforced the exact same inequality (`load_end <= max_vdep <= vb_v - 1`). We documented this redundancy and upgraded `SOL_09` to drop `vb_v` (`vb_v = INF_TIME`), producing a genuinely non-equivalent fault that ignores village hazard arrival during loading and departure.

### 2.3 Complete 37-Mutant Audit Ledger

The `9` genuine non-equivalent mutants that survived the original `32`-test suite exposed real coverage gaps (reopening intermediate-edge blocking subtraction, Stage 1→2 pickup lock, Stage 0 trapped-equity sign, continuous tail abort-safety validation, conservative acceleration tightening, 10-minute Police buffer enforcement, dominating-graph replay, verifier forbidden-turn rejection, and verifier expired leave-by rejection). Adding `10` targeted mathematical/oracle/adversarial tests in [`tests/test_mutation_killers.py`](tests/test_mutation_killers.py) drove the kill score from **`75.68%` (`28/37`)** to **`100.00%` (`37/37`)**.

| Mutant ID | Module | Injected Semantic Fault | Before (`32` tests) | After (`42` tests) | Killing Test (After) |
|---|---|---|---|---|---|
| `SOL_01` | `src/solvers.py` | Drop singleton & 2D Pareto dominance pruning | KILLED | KILLED | `test_oracle_equivalence::test_oracle_equivalence_all_regimes` |
| `SOL_02` | `src/solvers.py` | Shift `P3-Prefix` hold offset by `-1 s` | KILLED | KILLED | `test_oracle_equivalence::test_oracle_equivalence_all_regimes` |
| `SOL_03` | `src/solvers.py` | Shift `P3-General` backward token merge by `+1 s` | KILLED | KILLED | `test_oracle_equivalence::test_oracle_equivalence_all_regimes` |
| `SOL_04` | `src/solvers.py` | Disable downward wait-closure in general backward DP | KILLED | KILLED | `test_oracle_equivalence::test_oracle_equivalence_all_regimes` |
| `SOL_05` | `src/solvers.py` | Drop Layer-2 (`k=2`) corridor-pair synergy seeding | KILLED | KILLED | `test_oracle_equivalence::test_oracle_equivalence_all_regimes` |
| `SOL_06` | `src/solvers.py` | Ignore forbidden turns in permanent Dijkstra | KILLED | KILLED | `test_oracle_equivalence::test_oracle_equivalence_all_regimes` |
| `SOL_07` | `src/solvers.py` | Skip blocking-interval subtraction in backward reopening | **SURVIVED** | **KILLED** | `test_mutation_killers::test_reopening_intermediate_edge_blocking_subtraction` |
| `SOL_08` | `src/solvers.py` | Swap `min`→`max` on leave-by bound | KILLED | KILLED | `test_oracle_equivalence::test_oracle_equivalence_all_regimes` |
| `SOL_09` | `src/solvers.py` | Skip village hazard `VBlock` dwell check (`vb_v = INF_TIME`) | KILLED | KILLED | `test_mutation_killers::test_village_dwell_hazard_blocks_loading_permanent_and_general` |
| `SOL_10` | `src/solvers.py` | Invert `max`/`min` in same-corridor `_merge_token` | KILLED | KILLED | `test_oracle_equivalence::test_oracle_equivalence_all_regimes` |
| `MILP_01` | `src/fleet_milp.py` | Weaken shelter capacity constraint to `2 * cap_s` | KILLED | KILLED | `test_fleet_milp::test_milp_matches_brute_force_exact_optimality` |
| `MILP_02` | `src/fleet_milp.py` | Drop anti-splitting & per-`(v, s)` batch lower bound | KILLED | KILLED | `test_fleet_milp::test_milp_trapped_equity_matches_brute_force` |
| `MILP_03` | `src/fleet_milp.py` | Disable baseline-incumbent monotonicity guard | KILLED | KILLED | `test_fleet_milp::test_milp_strict_monotonicity_200_synthetic_graphs` |
| `MILP_04` | `src/fleet_milp.py` | Relax Stage 1→2 pickup lock lower bound `P_star → 0` | **SURVIVED** | **KILLED** | `test_mutation_killers::test_milp_stage1_to_stage2_pickup_lock_preserves_max_pickups` |
| `MILP_05` | `src/fleet_milp.py` | Suppress lazy dynamic-detour lower-bound cut harvest | KILLED | KILLED | `test_fleet_milp::test_milp_matches_brute_force_exact_optimality` |
| `MILP_06` | `src/fleet_milp.py` | Invert Stage 0a trapped-equity objective sign (`-1 → +1`) | **SURVIVED** | **KILLED** | `test_mutation_killers::test_milp_stage0_trapped_equity_beats_higher_open_throughput` |
| `MILP_07` | `src/fleet_milp.py` | Skip village hazard & abort-safety checks in continuous tail | **SURVIVED** | **KILLED** | `test_mutation_killers::test_tail_completion_enforces_village_hazard_and_abort_safety` |
| `MILP_08` | `src/fleet_milp.py` | Drop shelter unload dwell (`DWELL_SHELTER_S = 0`) | KILLED | KILLED | `test_fleet_milp::test_milp_matches_brute_force_exact_optimality` |
| `MILP_09` | `src/fleet_milp.py` | Relax per-village demand trip cap `M_v → M_v + 5` | KILLED | KILLED | `test_fleet_milp::test_milp_matches_brute_force_exact_optimality` |
| `PNR_01` | `src/abort_safety.py` | Shift loading-phase PNR timestamp by `+1 s` | KILLED | KILLED | `test_abort_safety::test_pnr_all_four_phases_and_standalone_verification` |
| `PNR_02` | `src/abort_safety.py` | Omit loading-phase escape check (`if True:`) | KILLED | KILLED | `test_abort_safety::test_pnr_all_four_phases_and_standalone_verification` |
| `PNR_03` | `src/abort_safety.py` | Build `EscapeOracle` on defended `g_def` instead of `g_base` | KILLED | KILLED | `test_abort_safety::test_pnr_all_four_phases_and_standalone_verification` |
| `PNR_04` | `src/abort_safety.py` | Disable acceleration & early-shift tightening in `g_env` | **SURVIVED** | **KILLED** | `test_mutation_killers::test_conservative_escape_graph_strictly_tightens_accel_and_early_shift` |
| `PNR_05` | `src/abort_safety.py` | Drop entrapment exposure cap check in `make_abort_trip_filter` | KILLED | KILLED | `test_abort_safety::test_abort_safe_filter_in_exact_milp_dispatcher` |
| `PNR_06` | `src/abort_safety.py` | Omit abort witness escape legs (`[]`) | KILLED | KILLED | `test_abort_safety::test_pnr_all_four_phases_and_standalone_verification` |
| `DIAG_01` | `src/diagnosis.py` | Swap Tier 1 vs Tier 2 precedence on congestion-only villages | KILLED | KILLED | `test_diagnosis::test_all_five_failure_causes_zero_misclassifications` |
| `DIAG_02` | `src/diagnosis.py` | Skip `a = 0` already-burning village classification check | KILLED | KILLED | `test_diagnosis::test_all_five_failure_causes_zero_misclassifications` |
| `DIAG_03` | `src/diagnosis.py` | Omit Tier-1-only feasibility check before `JOINT` | KILLED | KILLED | `test_diagnosis::test_all_five_failure_causes_zero_misclassifications` |
| `TRAF_04` | `src/traffic_contraflow.py` | Drop 10-minute Police arrival safety buffer | **SURVIVED** | **KILLED** | `test_mutation_killers::test_police_corridor_enforces_10min_arrival_safety_buffer` |
| `TRAF_05` | `src/traffic_contraflow.py` | Fail to restore congested edge speed under contraflow | KILLED | KILLED | `test_full_loop::test_bpr_stress_monotonicity_and_100_police_monotonicity_checks` |
| `TRAF_06` | `src/traffic_contraflow.py` | Break BPR congestion monotonicity across stress levels | KILLED | KILLED | `test_full_loop::test_bpr_stress_monotonicity_and_100_police_monotonicity_checks` |
| `TRAF_07` | `src/traffic_contraflow.py` | Disable dominating-graph trip replay (`return None`) | **SURVIVED** | **KILLED** | `test_mutation_killers::test_replay_trips_on_dominating_graph_preserves_and_improves_schedule` |
| `VCC_01` | `verify_coupled_certificate.py` | Weaken 1-s minimality check (`delta - 1 → delta - 2`) | KILLED | KILLED | `test_certificate_verifier::test_certificate_pass_and_mutants_fail` |
| `VCC_02` | `verify_coupled_certificate.py` | Skip forbidden-turn validation in `StandaloneGraph.edge_ok` | **SURVIVED** | **KILLED** | `test_mutation_killers::test_verifier_rejects_forbidden_turn_in_witness` |
| `VCC_03` | `verify_coupled_certificate.py` | Skip unheld PNR tightness checks (`+1 s` / next checkpoint) | KILLED | KILLED | `test_abort_safety::test_adversarial_abort_safety_mutants_rejected` |
| `VCC_04` | `verify_coupled_certificate.py` | Accept expired or non-improving baseline `T0` / `T1` claims | **SURVIVED** | **KILLED** | `test_mutation_killers::test_verifier_rejects_expired_or_nonimproving_leave_by_claims` |
| `VCC_05` | `verify_coupled_certificate.py` | Skip single-agency infeasibility check for `JOINT_TIER_1_2` | KILLED | KILLED | `test_full_loop::test_part5_verifier_all_archetypes_and_adversarial_mutants` |

---

## Part 3: 10,000-Graph Property-Based Adversarial Differential Fuzzing

[`scripts/run_exp1_fuzz_and_scale.py`](scripts/run_exp1_fuzz_and_scale.py) (`--part fuzz`) generated **`10,000` randomized dynamic graphs** (`2,000` per adversarial regime) and verified exact equivalence against independent pure brute-force time-expanded BFS oracles, plus six formal invariants: (1) Pareto minimality & 1-second tightness, (2) hold / BPR / Police monotonicity, (3) soundness vs. brute-force and standalone certificate verifier, (4) completeness vs. brute-force oracle, (5) repeat determinism, and (6) zero-entrapment invariance of conservative PNR envelope `g_env` under all post-shock worlds (`S1a 1.5x`, `S1b 2.0x`, `S2 50% hold collapse`, `S3 early surprise block`).

| Regime | Adversarial Stress Structure | Graphs | Villages Checked | Oracle Disagreements | Invariant Failures | Key Coverage Metrics | CPU Time |
|---|---|---:|---:|---:|---:|---|---:|
| **R1** | Permanent blocking + directed cycles + true `D[e] = 0` zero-duration edges (`P3-Prefix`, `P3-General`, `P2-Exact` vs brute-force) | `2,000` | `3,015` | **`0`** | **`0`** | `12,200` `D=0` edges tested; `2,917` Pareto profiles verified | `3.98 s` |
| **R2** | Multiple road reopenings + late-opening shelters + waitable/non-waitable nodes (`P3-General`, `P2-Exact` vs brute-force) | `2,000` | `3,003` | **`0`** | **`0`** | `2,840` multi-reopening Pareto profiles verified | `6.03 s` |
| **R3** | Forced 2-corridor non-submodular bottlenecks + `25%` dense forbidden turns | `2,000` | `4,000` | **`0`** | **`0`** | `4,204` Pareto profiles; `522` strict 2-corridor synergies; **`522/522` standalone certs `[VALID]`** | `9.00 s` |
| **R4** | Coupled BPR congestion + Police contraflow + Forest Service holds (cross-agency 5-class diagnosis oracle) | `2,000` | `6,000` | **`0`** | **`0`** | All 5 causes hit: `398` Open, `1,886` Cong, `241` Fire, `1,681` Joint, `1,794` Unholdable; strict BPR & Police monotonicity | `36.57 s` |
| **R5** | Tight 1-second PNR boundaries + hold collapse + acceleration shocks (`g_env` invariance) | `2,000` | `2,000` | **`0`** | **`0`** | All 4 PNR phases hit (`326` full, `676` loading, `658` outbound, `340` immediate); **`1,674/1,674` Part(iv) certs `[VALID]`**; **`672/672` shock worlds `0` entrapments** | `0.38 s` |
| **Total** | **All 5 Adversarial Regimes** | **`10,000`** | **`18,018`** | **`0`** | **`0`** | **`2,196 / 2,196` standalone certs `[VALID]`; `0` entrapments** | **`11.25 s` wall** (`6` workers) |

---

## Part 4: Empirical Complexity & Scaling Laws (`1k` to `100k` Directed Edges + Real Events)

### 4.1 Experimental Protocol
[`scripts/run_exp1_fuzz_and_scale.py`](scripts/run_exp1_fuzz_and_scale.py) (`--part scale`) generates planar wildland-urban-interface (WUI) road networks with realistic degree-2 geometry chains (~`75 m` segments), arterial hierarchy, `~4%` intersection turn restrictions, radially advancing fire fronts affecting `~20%` of edges, `G3r_1000m` corridors, and genuinely trapped interior perimeter villages (`1–12` trapped per synthetic graph), across `5` sizes (`1,000`, `5,000`, `25,000`, `50,000`, `100,000` directed edges, `2` seeds each = `10` synthetic points) plus `2` real-event anchor networks (`real_camp_0830`: `32,722` edges, `M = 864`, `18` trapped; `real_uiseong_1200`: `43,826` edges, `M = 442`, `39` trapped).

**Measurement Hygiene**: Single-core `P3` cold and warm (median of `3` repeats) runtimes are measured with `tracemalloc` **disabled** (since `tracemalloc` adds `32x–150x` hash-table tracking overhead on dict-heavy label frontiers). Peak `tracemalloc` memory is measured in a separate isolated pass (`1k–25k` and real Camp re-verified to `0.01 MB` match against the full `1k–100k` uncontended `tracemalloc` pass, with bit-for-bit identical `active_frontier_labels_total` asserted on `50k`/`100k`). To eliminate first-corridor selection bias in `P2-Exact`, `P2` is timed on exact full `k=1` (for `M <= 60` and real events) and **unbiased uniform-random samples** of `25` corridors (`k=1` when `M > 60`), `25` distinct corridor pairs (`k=2`), and `25` distinct corridor triples (`k=3`) extrapolated linearly to $M$, $\binom{M}{2}$, and $\binom{M}{3}$.

### 4.2 Single-Core Runtime, `tracemalloc` Peak Memory, Frontier Size, and `P3` vs `P2` Speedup

*(Synthetic rows show the mean of the 2 seeds per size; both seeds are preserved individually in [`results/exp1_scaling_laws.json`](results/exp1_scaling_laws.json).)*

| Network | `E` | `M` | Trapped | `k` | `P3` Cold (`s`) | `P3` Warm (`s`) | `P3` `tracemalloc` (`MB`) | Active Frontier Labels | Max Labels / Edge | `P2-Exact` Full (`s`) | `P3 / P2` Speedup |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| `syn_1k` (2-seed avg) | `1,000` | `23.5` | `1` | `1` | `0.0016` | `0.0014` | `0.59` | `421` | `3.5` | `0.0013` | `0.9x` |
| `syn_1k` (2-seed avg) | `1,000` | `23.5` | `1` | `2` | `0.0025` | `0.0024` | `0.82` | `849` | `9.5` | `0.0117` | `4.8x` |
| `syn_1k` (2-seed avg) | `1,000` | `23.5` | `1` | `3` | `0.0037` | `0.0034` | `1.16` | `1,191` | `13.5` | `0.1194` | `36.0x` |
| `syn_5k` (2-seed avg) | `5,000` | `118.5` | `10` | `1` | `0.0079` | `0.0078` | `3.04` | `2,165` | `3.5` | `0.0063` | `0.8x` |
| `syn_5k` (2-seed avg) | `5,000` | `118.5` | `10` | `2` | `0.0170` | `0.0170` | `5.29` | `6,636` | `15.5` | `0.2943` | `17.3x` |
| `syn_5k` (2-seed avg) | `5,000` | `118.5` | `10` | `3` | `0.0509` | `0.0532` | `11.99` | `17,741` | `42.0` | `16.15` | `310.2x` |
| `syn_25k` (2-seed avg) | `25,000` | `529.0` | `12` | `1` | `0.0424` | `0.0427` | `14.79` | `11,156` | `5.0` | `0.0357` | `0.8x` |
| `syn_25k` (2-seed avg) | `25,000` | `529.0` | `12` | `2` | `0.1169` | `0.1190` | `27.84` | `37,342` | `12.5` | `6.95` | `58.4x` |
| `syn_25k` (2-seed avg) | `25,000` | `529.0` | `12` | `3` | `0.3834` | `0.3827` | `70.16` | `110,232` | `42.0` | `1,599.80` | `4,180.9x` |
| `syn_50k` (2-seed avg) | `50,000` | `838.0` | `12` | `1` | `0.0916` | `0.0919` | `29.77` | `23,040` | `5.0` | `0.0750` | `0.8x` |
| `syn_50k` (2-seed avg) | `50,000` | `838.0` | `12` | `2` | `0.2698` | `0.2987` | `62.46` | `89,562` | `17.0` | `23.24` | `77.8x` |
| `syn_50k` (2-seed avg) | `50,000` | `838.0` | `12` | `3` | `1.2608` | `1.2496` | `194.71` | `322,690` | `84.0` | `9,173.25` | `7,341.5x` |
| `syn_100k` (2-seed avg) | `100,000` | `1,234.0` | `12` | `1` | `0.2036` | `0.1977` | `60.30` | `49,053` | `5.0` | `0.1516` | `0.8x` |
| `syn_100k` (2-seed avg) | `100,000` | `1,234.0` | `12` | `2` | `0.6970` | `0.7064` | `137.64` | `209,055` | `20.5` | `67.51` | **`95.6x`** |
| `syn_100k` (2-seed avg) | `100,000` | `1,234.0` | `12` | `3` | `3.6536` | `3.7476` | `500.73` | `879,897` | `119.0` | `48,989.27` (`13.6 h`) | **`13,079.6x`** |
| **`real_camp_0830`** | **`32,722`** | **`864`** | **`18`** | `1` | `0.038` | `0.038` | `16.28` | `6,202` | `6` | `0.04` | `1.0x` |
| **`real_camp_0830`** | **`32,722`** | **`864`** | **`18`** | `2` | `0.058` | `0.057` | `23.13` | `19,936` | `16` | `4.11` | **`72.7x`** |
| **`real_camp_0830`** | **`32,722`** | **`864`** | **`18`** | `3` | `0.124` | `0.123` | `44.39` | `50,243` | `45` | `3,969.43` (`1.1 h`) | **`32,287.5x`** |
| **`real_uiseong_1200`** | **`43,826`** | **`442`** | **`39`** | `1` | `0.044` | `0.044` | `24.52` | `15,282` | `8` | `0.03` | `0.8x` |
| **`real_uiseong_1200`** | **`43,826`** | **`442`** | **`39`** | `2` | `0.088` | `0.087` | `39.66` | `46,268` | `36` | `5.00` | **`57.5x`** |
| **`real_uiseong_1200`** | **`43,826`** | **`442`** | **`39`** | `3` | `0.266` | `0.361` | `84.01` | `123,856` | `137` | `1,220.34` (`20.3 m`) | **`3,378.7x`** |

### 4.3 Fitted Power-Law Exponents vs. Theoretical Complexity Bounds

OLS log-log fits (`n = 10` synthetic networks from `1,000` to `100,000` directed edges) with two-sided 95% confidence intervals ($t_{0.975,\text{df}=8} = 2.306$):

| Token Budget `k` | `P3` Warm Runtime $\sim E^{\alpha}$ (95% CI, $R^2$) | `P3` Peak `tracemalloc` $\sim E^{\beta}$ (95% CI, $R^2$) | `P2-Exact` Runtime $\sim E^{\gamma}$ (95% CI, $R^2$) | Comparison vs. Theoretical Complexity Bound |
|---:|---|---|---|---|
| **`k = 1`** | **`E^1.068`** `[1.057, 1.079]` ($R^2 = 0.99985$) | **`E^1.001`** `[0.995, 1.006]` ($R^2 = 0.99995$) | **`E^1.047`** `[1.029, 1.065]` ($R^2 = 0.99958$) | Matches $O(E \log E \cdot \bar{F}_1)$ with near-constant $\bar{F}_1 \approx 0.42–0.49$ labels/edge; memory is strictly linear $O(E)$ |
| **`k = 2`** | **`E^1.236`** `[1.215, 1.257]` ($R^2 = 0.99958$) | **`E^1.104`** `[1.082, 1.126]` ($R^2 = 0.99940$) | **`E^1.908`** `[1.841, 1.974]` ($R^2 = 0.99816$) | Matches $O(L_2 E \log E \cdot \bar{F}_2)$ as $\bar{F}_2$ grows slowly (`0.85 → 2.09` labels/edge), beating `P2`'s $\binom{M}{2} \propto E^{1.91}$ by **`0.67` exponent orders** |
| **`k = 3`** | **`E^1.484`** `[1.400, 1.568]` ($R^2 = 0.99523$) | **`E^1.294`** `[1.234, 1.353]` ($R^2 = 0.99682$) | **`E^2.813`** `[2.708, 2.917]` ($R^2 = 0.99792$) | Matches $O(L_3 E \log E \cdot \bar{F}_3)$ (`1.19 → 8.80` labels/edge), beating `P2`'s $\binom{M}{3} \propto E^{2.81}$ by **`1.33` exponent orders** (`3.75 s` vs `13.6 h` at `100k`) |

---

## Honest Limitations & Operational Findings

1. **Single-Token (`k = 1`) Overhead Crossover**: For `k = 1`, localized incremental `P2-Exact` is slightly faster (`0.8x–1.0x`) than `P3-Prefix` because `P3` initializes full-graph `E`-length edge tables whereas `P2` only touches edges near each corridor. `P3`'s decisive asymptotic advantage (`58x–98x` at `k = 2` and `3,379x–32,288x` on real events at `k = 3`) comes from avoiding $\binom{M}{k}$ combinatorial subset enumeration.
2. **Real-Event Graphs Run Faster Than Synthetic Grids of Equal Size**: Real WUI road networks (`real_camp_0830` at `0.123 s` and `real_uiseong_1200` at `0.361 s` for `k = 3`) are significantly sparser in interior cycles than 4-regular synthetic grids (`syn_50k` at `1.25 s`), keeping real-event `k = 3` active frontiers `3x–6x` smaller (`1.54–2.83` vs `6.45` labels/edge).
3. **Police Buffer Infeasibility on Fast-Moving Fronts**: In Part 1, `2` of the `66` `CAUSE_CONGESTION_ONLY` villages on `camp_20181108_0730PST` cannot be cleared without violating the `10`-minute Police arrival safety buffer before flame arrival (`POLICE_BUFFER_EXCEEDED_ON_CONGESTED_ROUTE`). The verifier independently flags these as `GROUND_INFEASIBLE_TIERS_0_2`, underscoring that pre-incident staging or non-ground contingency escalation (subject to human review) is required when fire arrival is imminent.
4. **Full Verification Suite Confirmation**: Following completion of all 4 parts, `pytest -v tests` passed **`42 / 42`** tests in `98.6 s`, and `verify_coupled_certificate.py` passed **`65 / 65`** raw JSON certificates (`40` prior + `25` corpus samples) plus all **`1,244 / 1,244`** corpus certificates with `0` failures.
