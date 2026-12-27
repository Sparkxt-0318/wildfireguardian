# Run Record: Consolidate Research Branches onto Lowercase main and Switch GitHub Default Branch

- **Date/Time (KST):** 2026-12-27 22:20
- **Agent & Model:** `antigravity` (`Gemini`)
- **Commit(s):** `f3f4e53`..`0787b8d` + handoff commit on `consolidation/main-2026-12-27`, promoted to `main` and pushed to `origin/main`
- **Status:** `completed`

## 1. Goal
Consolidate all finalized post-KCF research branches (`exp6-pass4-and-certbind`, `exp16` through `exp19`, `giscience-env-mapping-diagnostics`, `campaign27/sw1` through `sw5`, local uncommitted Dec 24 context edits, and `main` `0d88459` with the updated `README.md`) cleanly onto lowercase `main`, preserve frozen reproducibility commits with annotated tags on `origin`, verify the consolidated tree with `pytest` and import smoke checks, and switch GitHub's default branch from `Main` to `main`.

## 2. What Was Tried & Audited Results
- **Safety Tags Created & Verified on `origin` (Annotated, via `git ls-remote --tags origin`):**
  - `archive/Main-oct2026` -> `d311d5f77e14fac91d5437302d9c1a19e965c4a4` (created via GitHub Git Data API to avoid macOS APFS case-collision between `refs/remotes/origin/Main` and `refs/remotes/origin/main`).
  - `freeze/giscience2027-sw1-dbe2210` -> `dbe22105d4630c43b0f0e30989cf27606dc5c897`.
  - `freeze/giscience2027-exp19-601b40c` -> `601b40ca13ca6a3f0e251053be52ca0f8cbb17ca`.
  - `backup/pre-consolidation-2026-12-27` -> `11e4212b36633ce9140e9b50a3f5cb79f60d184e`.
- **DAG Audit & Chronological Staging Merge (`consolidation/main-2026-12-27`):**
  - Preserved local uncommitted edits on `exp6-pass4-and-certbind` (`11e4212`) in commit `f3f4e53` (`PROJECT_MASTER_CONTEXT.md`, `context/IDEAS_AND_TRIALS.md`, `context/runs/2026-12-24_2300_claude_isef-loop-prompt.md`).
  - Verified that `campaign27/sw5` (`6349e3a`) -> `sw2` (`f535884`) -> `sw4` (`e626054`) -> `sw3` (`ba3d984`) -> `sw1` (`dbe2210`) is already a linear chain off `exp18` (`84a796e`), and that the 5 GitHub PR merge commits (`b18a9f8`, `f20116e`, `ffd56a4`, `f02f30a`, `eacda65`) have empty tree diffs relative to those exact local tips.
  - Merged chronologically with zero Python code conflicts across all branches: `exp16` (`8b047d6`), `exp17` (`6f95d40`), `exp18` (`84a796e`), `exp19` (`601b40c`), `giscience-env-mapping-diagnostics` (`d133ba0`), `campaign27/sw1` (`dbe2210`, encompassing `sw5`/`sw2`/`sw4`/`sw3`/`sw1`), and `main` (`0d88459`).
  - Verified byte-for-byte parity of `README.md` with `0d88459:README.md` (zero MIT Solve content), valid JSON in `context/FRAMEWORK_STATE.json`, zero conflict markers across tracked files, and zero tracked files above 20 MB.
- **Verification Results (`wfg311`, Python 3.11.15, pytest 9.1.1):**
  - Key module import smoke checks: `19/19` imported cleanly (`exp16`..`exp19`, `himawari9_ahi_reader`, `sw1`..`sw5`, `verify_coupled_certificate`) and `12/12` CLI scripts passed `py_compile`.
  - Targeted `exp18`, `exp19`, `sw1`, `sw2`, `sw3` pytest suite: `61 passed, 1 skipped` (0 failed; 1 skip for gitignored Creek Fire cache).
  - `research/evacuation_evidence` unittests: `16/16` OK (`0.033 s`).
  - Standalone zero-solver-import certificate check (`verify_coupled_certificate.py results/certificates/*.json`): `126/126` `[VALID]`.
  - Full repository `pytest tests/`: `360 passed, 1 skipped, 3 failed` (`251.83 s`). Zero functional, physics, routing, traffic, MILP, or certificate failures; see Section 3 for the 3 branch-isolation / gitignored-cache meta-check failures.

## 3. What Failed / Was Rejected (Preserve Dead Ends!)
- **Full `git fetch --all --prune` over all 206 remote branches dropped sideband after 13m45s (88,740 objects from legacy October `Main` and historical branches) and risks macOS APFS case-collision between `origin/Main` and `origin/main`:** Resolved by fetching target research branches explicitly and creating annotated tag `archive/Main-oct2026` directly against `d311d5f7` via GitHub Git Data API.
- **Base `miniforge3` Python 3.13 shadowed `tests` via editable-installed `/Users/jp/forge-film/tests/__init__.py`:** Resolved by running the suite under the project conda environment `/Users/jp/miniforge3/envs/wfg311/bin/python`.
- **Three non-functional meta-check failures left untouched (no weakening of branch-freeze/lint tests during pure consolidation):**
  1. `tests/test_exp16_reachability_contraction_traffic.py::test_gate_g3_frozen_files_unmodified_against_base_commit`: checks `git diff 11e4212` across 16 paths; only `src/dynamic_router.py` changed due to opt-in SW2 (`f535884`) traffic-realism hooks (all defaults bit-exact, `test_sw2` 100% pass).
  2. `tests/test_sw4_prospective_2027.py::test_bottlenecks_exact_cut_arc_geolocation_way_ids_and_capacities`: requires gitignored `data_prospective_2027/{era5,dem,osm}` cache (stored in `wt-sw4-prospective-2027`, not tracked in git); all tracked SW4 tests including `39/39` min-cut certs passed.
  3. `tests/test_sw5_stress_audit.py::test_g0_on_current_worktree_passes`: runs SW5 pre-PR diff linter against `base_ref="84a796e"`, flagging pre-existing em-dashes, disclaimer wording, and worktree paths in frozen `exp19`/`giscience`/`README.md` (`0d88459`) plus missing gitignored SW1/SW4 caches.

## 4. Files Created / Modified
- Consolidated branch `consolidation/main-2026-12-27` promoted to lowercase `main` and pushed to `origin/main`.
- Merged conflicts resolved cleanly in `.gitignore`, `PROJECT_MASTER_CONTEXT.md`, `context/IDEAS_AND_TRIALS.md`, and `context/FRAMEWORK_STATE.json`.
- Created this run log `context/runs/2026-12-27_2220_antigravity_main-branch-consolidation.md` and ran `scripts/sync_context.py`.

## 5. Open Questions & Recommended Next Step
- After verifying GitHub `main` and safety tags, delete merged temporary branches (`exp16`..`exp19`, `giscience-env-mapping-diagnostics`, `campaign27/sw1`..`sw5`, etc.) only upon explicit user sign-off.
- In a dedicated follow-up PR, reconcile `test_exp16` against `f535884` (matching commit `11e4212`'s `test_exp9` precedent), add a clean `pytest.skip` guard when gitignored SW4 cache files are absent, and anchor SW5's `test_g0_on_current_worktree_passes` to the consolidated `main` baseline.
