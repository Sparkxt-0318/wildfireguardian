# Run Log: PASS-4 v3 Opt-In G4 Radiant-Heat & Asymmetric Avoidance Mode

- **Timestamp:** 2026-12-18 00:50 KST
- **Branch:** `exp7-radiant-heat-g4` (branched cleanly from `exp6-pass4-and-certbind` at `0aecd34`)
- **Scope:** Implement literature-grounded opt-in `G4` physical radiant-heat thresholds, AS 3959 / Rossi et al. (2011) tilted-wide solid-flame flux, and asymmetric `[0.50, 0.70)` avoidance / human-review band in `src/pass4_v3.py`, preserving frozen v3 defaults bit-for-bit.

## Motivation & 5-Group Diagnostic Summary (Model Outputs on Reconstructed Timing)
Prior mentor review flagged that legacy PASS-4 radiant-heat blocking underpredicts thermal hazards and risks False Negatives (failing to mark unsafe roads as blocked), especially in low-canopy or high-wind surface fires where narrow vertical flame sheets and firefighter-PPE civilian thresholds (`7.0 kW/m^2`) miss dangerous radiant exposure.

A 5-group diagnostic (`G0_Baseline` through `G4_Full+Asym070`) across three case studies confirmed that combining physical thresholds (`2.5 / 7.0 / 12.5 kW/m^2`) with tilted-wide flame geometry (`G3`) acts super-additively, and adding the `[0.50, 0.70)` asymmetric avoidance band (`G4`) further cuts False Negatives with minimal False Positive cost:
- **Korean forest stands (`FMC=6%`, `R=0.5 m/s`):** `QUERCUS_BROADLEAF` (`L_f=6.07 m`) CIV hard standoff increased from `23.9 m` (`G0`) to `83.7 m` (`G3`), with `102.1 m` avoidance boundary (`G4`); `PINUS_DENSIFLORA` (`L_f=23.19 m`) increased from `127.0 m` (`G0`) to `260.0 m` (`G3`) / `309.8 m` (`G4`).
- **Camp Fire 2018 (`VH=15 m`, `n_haz=56`, `n_safe=2060`):** `CIV` FNR dropped from `5.36%` (`3/56`) to `3.57%` (`2/56`) while FPR moved from `0.15%` (`3/2060`) to `0.24%` (`5/2060`); `VAN` FNR dropped `12.50% -> 8.93%`; `ENG` FNR dropped `19.64% -> 16.07%`.
- **Lahaina 2023 (`VH=4 m`, `28.5 m/s`, `n_haz=647`, `n_safe=346`):** `CIV` FNR dropped from `40.80%` (`264/647`, `G0`) to `29.37%` (`190/647`, `G3`) and `25.35%` (`164/647`, `G4`, `-15.45` percentage points) with `0.00%` FPR across all groups; `VAN` FNR dropped `43.74% -> 35.86%`; `ENG` FNR dropped `46.52% -> 39.72%`.

## Changes Made
1. **`src/pass4_v3.py`** (opt-in only; frozen defaults unchanged):
   - Added sourced physical radiant-heat constants `Q_CRIT_G4_PHYSICAL_KW_M2` (`CIV=2.5 kW/m^2` ISO 13571 / NFPA 502; `VAN=7.0 kW/m^2` Cohen & Butler 1998; `ENG=12.5 kW/m^2` AS 3959:2018 BAL-12.5) and tilted-wide constants (`G4_WIDE_FLAME_MIN_WIDTH_M=100.0`, `G4_WIDE_FLAME_LF_MULT=5.0`, `G4_MAX_TILT_DEG=45.0`, `G4_ASYMMETRIC_AVOID_P_THRESHOLD=0.70`).
   - Added vectorized `tilted_wide_radiant_flux_vec(...)` implementing the elementwise maximum of vertical, wind-tilted, and AS 3959 worst-case tilt view factors.
   - Extended `PASS4V3Config` with opt-in fields (`q_crit_civ_kw_m2`, `q_crit_van_kw_m2`, `q_crit_eng_kw_m2`, `use_tilted_wide_flame`, `p_passable_avoid_threshold`), `__post_init__` monotonicity validation, `q_crit_for(...)`, and `PASS4V3Config.g4_asymmetric_physical(**overrides)` preset.
   - Updated `evaluate_pass4_v3_point(...)` to route through `tilted_wide_radiant_flux_vec` and `cfg.q_crit_for(...)` when enabled, and to flag `requires_human_review=True` on unblocked segments in `[0.50, p_passable_avoid_threshold)` without hard-blocking last-exit corridors.
   - Preserved `PASS4Evaluation` dataclass schema, `src/pass4.py` (frozen v2), `data_cache/`, `results/`, and `V3-1` AST decoupling (`FORBIDDEN_V3_EVAL_NAMES`).
2. **`tests/test_pass4_v3_g4.py`**:
   - Added 7 unit and physics-invariance tests covering AST decoupling, default bit-for-bit legacy preservation, config validation/preset, tilted-wide flux dominance, strict `CIV <= VAN <= ENG` monotonicity across regimes, low-canopy radiant-heat FN catch, and the `[0.50, 0.70)` asymmetric avoidance band.

## Verification
- `tests/test_pass4_v3_g4.py`: `7/7` passed.
- Core `tests/test_pass4_v3.py` regression suite (6 pure-v3 tests): `6/6` passed.
- Frozen `src/pass4.py`, `src/pass4_memory.py`, `data_cache/`, and `results/` verified untouched via `git status`.
