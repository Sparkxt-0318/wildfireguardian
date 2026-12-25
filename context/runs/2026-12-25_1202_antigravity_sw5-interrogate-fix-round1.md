# Run Log: Sub-Swarm 5 Interrogate Fix Round 1

- **Date:** 2026-12-25 12:02 UTC
- **Agent:** antigravity
- **Branch:** `campaign27/sw5-stress-audit-harness`
- **Base Ref:** `84a796e`

## Goal

Fix every run-proven finding from Adversary 1 and Adversary 2 on `campaign27/sw5-stress-audit-harness` (`57631f0`), re-run every adversary reproducer to prove each failure mode is caught, regenerate the baseline `84a796e` 5-fire audit report, and commit cleanly without touching frozen files.

## What Worked

1. **Cross-worktree execution and Gate G3 defaults:** `scripts/wfg_campaign_gate.py` now re-execs external `--target-repo` audits in an isolated child process with `cwd=<CAND>` and `PYTHONPATH=<CAND>` (never putting `wt-sw5` on `sys.path`), loading `campaign_audit.py` via `spec_from_file_location` with absolute `from src.*` imports. Broken candidate worktrees fail Gates G1, G2, G4, and G5 with exit code 1 and structured JSON reports. Gate G3 defaults to the candidate repository's `tests/` directory (`208.23 s` PASS on `wt-sw2-traffic-biome`).
2. **Zero vacuous passes and real counts across Gate G1:** All 7 stress axes fail when 0 required fires execute (`--fires palisades_2025` exits 1 with `0/7` axes passed). Axes 4, 5, and 6 report real measured counts in their summaries. Axis 5 reads actual `released_previous` and `release_reason` keys from `gate_trace`.
3. **Real Axis 1, 2, 3, 7 and CTM invariant enforcement:**
   - `verify_ctm_invariants` inspects `d_td`, `d_td_civ`, and `d_td_van` profiles.
   - Axis 1 Layer 3 checks `AdaptiveDualMapRouter.compute_routing_update` output `requires_human_review` directly (no fixture OR) and checks `false_lockouts`.
   - Axis 2 compares lag-shifted buffered deadlines `B_tilde = max(0, B_hat - buf_s)` against ground-truth deadlines (`+180 min` lag with `60 min` buffer now fails on 19 Gangneung origins).
   - Axis 3 evaluates raw S3, raw unguarded S4 (transparently recording `84a796e` Gangneung `+31.12` and `+132.28` vehicle regressions), and `run_compact_grid_guarded_simulation` (suppressing S4 corridor reservations with 0 guarded regressions).
   - Axis 7 extracts real US fire wind, DEM slope, fuel moisture, and spread rate on `camp_fire_2018` (`6.08 m/s`, `14.641 deg`) and `palisades_2025` (`19.0 m/s`, `15.452 deg`), drives them through `korean_fuel_physics_v2`, feeds resulting parameters into US road PASS-4 + C4 evaluation, and checks actual operational packet OOD human-review signaling.
4. **Gate G2 and Gate G5 hardening:** Wired `--candidate-hook` into CLI and `run_full_campaign_audit`. Enforced Q4/Q7 non-trivial output validation and live work counts on both sides, separate `tracemalloc` and `cProfile` on both sides (catching 40 MB candidate under 10 MB cap), Mann-Whitney U plus noise-floor check on the 2% overhead guard, graceful empty-context failure, and Gate G5 determinism across both `solve_exp18_dual_map_leave_by` and `AdaptiveDualMapRouter.compute_routing_update`.
5. **Gate G0 bypass closures:** Added fail-closed `git rev-parse` base-ref check, `--no-renames` plus `src/hazard_interface.py` and `src/data_loader.py` in `FROZEN_CORE_FILES`, working-tree/merge/committer checks in G0.2, diff-aware prose linting plus all 10 wording bypass fixes in G0.3 (`wt-sw2-traffic-biome` now passes G0 `6/6`), full manifest path/hash/URL validation in G0.4 (all 66 SHA-256 hashes verified on `wt-sw1-env-svm`), case-insensitive/glob/tests/ipynb sealed-archive scanning in G0.5, and relative-import alias + new-router AST scanning in G0.6.
6. **Gate G4 builder and auditor fixes:** Handled `INF_TIME` safely (`OPEN_HORIZON`), marked overdue origins `BLOCKED_NOW`, checked CIV/VAN/ENG during blackouts, required explicit timezone/issue metadata for unknown fires, read real `unlocked_by_congestion` and `requires_human_review` keys, and closed status-smuggling, non-bool, negative-runtime, wrong-timezone, and `None`-crash auditor gaps.
7. **Non-tautological tests:** Replaced `test_mc08` and `test_mc12` with mutation-killing behavioral tests (`verify_s4_and_milp_monotonicity` and direct `run_gate_g2_benchmark` checks) and added 14 targeted regression tests.

## Verified Metrics (Model Outputs on Reconstructed Fire Timing in Simulated Scenarios)

- Full `pytest tests/`: `288 passed` in `218.88 s` (`29/29` in `tests/test_sw5_stress_audit.py`).
- Baseline `84a796e` full 5-fire audit (`results_sw5_stress_audit/baseline_84a796e_audit.json`): `OVERALL=PASS` in `290.43 s`, Gate G0 `6/6`, Gate G1 `7/7`, Gate G2 pooled median `26.34 ms` (max `46.36 ms`, peak heap `3.01 MB`, `errors=0`, `work=755464`), Gate G4 `5/5`, Gate G5 `leave_by_exact=True` and `router_exact=True`.
- Sibling worktree checks: `wt-sw2-traffic-biome` G0 `6/6 PASS` and G3 `pytest tests` `PASS`; `wt-sw1-env-svm` manifest audit `66/66` SHA-256 digests verified (`0` unresolved).
