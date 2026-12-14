# Codex Sprint One-Pager (Dec 13–14, 2026)

**Scope:** 11 logged Codex (`GPT-6`) runs plus 18 newest commits in `research/sourcefield` across three isolated worktree branches (`research/spotting-and-routing-2026-12-13`, `research/ember-calibration-forks-2026-12-13`, `research/continuation-and-spotting-2026-12-13` up to `83efb88`).
**Safety Check:** Zero AI watermarks. Frozen `main` (`21aa785`), `data_cache/`, `results/`, `67/67` core tests, and `1,244/1,244` certificates were never modified.

---

## 1. What Happened (The Big Picture)
Codex stress-tested four core layers of WildfireGuardian using public US, Korean, Australian, Portuguese, and Japanese wildfire records:
1. **Audits of earlier code & results** (Camp Fire `R-a` coverage labels, `src/fire_ensemble.py` spotting generator, and draft Exp 6 files).
2. **Routing speed & post-stop safety** (opt-in adaptive route repair and what happens when a vehicle is blocked mid-trip).
3. **Spotting distance & the 50 m target** (trying to predict spot-fire jump distributions within 50 m `W_1` error across Australia, US, and Japan).
4. **Probabilistic spread & satellite detection** (local-front spread models on California/Korea/Portugal and GOES-18 thermal detection queues).

---

## 2. What Worked (Verified Wins Worth Keeping)

| Area | What Worked | Verified Numbers | Caveat / Scope |
|---|---|---|---|
| **Adaptive route repair** | Opt-in session-based recalculation inside the full single-vehicle pickup solver (`src/adaptive.py`). | **63.9% faster** on 240 localized edits (`2.353 s` vs. `7.272 s` fresh / `7.925 s` shared; beat both on `239/240`); **0 discrepancies** across >30M label checks. | Keep opt-in: runs 9.3%–16.2% slower on broad or chronological input changes. |
| **Detached burned-area occurrence (US)** | Predicting *whether* a new detached patch appears on the next aerial map using fire history (prior detached marks = `54.55%` of gain, expansion = `30.75%`, zone = `3.04%`). | **23.24% lower Brier** (`0.19649` to `0.15083`) across 2,221 intervals / 198 US incident families (`142/198` improved); also improved on 2025 NIFC (`0.23217` to `0.19063` strict; `0.27065` to `0.21284` native). | Strict 2025 test is small (29 pairs; flipping 2 labels erases the lead). |
| **Local-front spread (Uiseong)** | Tracking local fire-front evolution vs. archived default convolution `c651`. | **35.06% lower raw Brier** (`0.17079` to `0.11090`); **11.03% lower** after 3-hour log-odds adjustment (`0.10646` to `0.09472`). | Uiseong map has a 10.87-h clock uncertainty; retrospective only. |
| **GOES-18 denser review queue** | Denser scan schedule plus wider search at identical review budget (`917,585` slots across 1,061 issues). | **+10.37% more future detections** (`1,086/3,771` vs. `984/3,771`; `10/12` date wins). | Compute rose ~2.8x (`8.27 s` vs. `2.96 s`); pooled fit (`1,092`) beat regional (`1,086`). |
| **Stability fix & code audits** | Bounded interpolation on distance forecasts; static audits caught real bugs early. | Worst 2%-area perturbation shift cut from **`8,405 m` to `29.86 m`** (math cap `32.33 m`). Caught road-splitting spotting bias (`1,448/4,096` = `35.35%` changed vs. `0/4,096` line source) and 34/42 shared source labels in Camp `R-a`. | Stability fix did not lower predictive error (`134.27 m`). |

---

## 3. What Did Not Work Yet (Proven Limits & Dead Ends)
- **The 50 m spot-distance target is mathematically unreachable with the current archived features and distributions:**
  - Single-CDF-per-source CRPS hindsight floor on 1,790 Australian gaps is **`204.99 m`** (best observed `233.80 m`; best `W_1` reached `187.31–190.01 m` with MODIS shape/motion, heavily driven by one Aberfeldy record).
  - Arbitrary mixtures of scaled regional laws have a **`77.88 m`** floor.
  - Fixing *only* distances `>= 500 m` still leaves **`94.04 m`** (chronological) / **`119.12 m`** (region omitted).
  - Even an oracle picking or remixing across all **37 archived forecasts** at every threshold leaves **`120.47 m`** (chronological) / **`162.34 m`** (region omitted).
  - **International shift (Japan 1983, 50 spots):** Pooled Australian law missed by **`330.38 m` `W_1`** (best hindsight regional mixture still missed by **`315.18 m`**).
- **Geographic/weather switching & country-level specialists failed transfer:** Region-only rules worsened 2023–24 NIFC Brier (`0.11322` to `0.14284`), hard weather switches and online multiplicative updates worsened spread Brier, and full-map GOES-18 state-dependent log-loss gain (`3.59%`) missed the `5%` target while Brier worsened `+0.25%`.
- **Post-stop continuation without legal waiting sites:** Blocking the next road after pickup left `446/1,795` with an immediate detour (`1,349` unresolved), and requiring even 1 second of waiting dropped it to **8** because `438` junctions lacked legal waiting permission. Never silently treat a junction as a safe waiting bay.
- **Experiment 6 (`exp6-pass4-and-certbind`) is still unfinished:** Protocol is committed (`f806acb`) and 5 draft scripts exist (`src/pass4.py`, `src/deterministic_milp.py`, `src/empirical_spread_v.py`, `scripts/verify_coupled_certificate_v2.py`, `scripts/run_exp6_closed_loop_clean.py`), but **zero benchmark results** have been run yet, and Codex flagged 2 draft bugs (`pass4.py` returning `OPEN` on empty/future-only inputs; `run_exp6_closed_loop_clean.py` leaking all modeled blockages/speeds to date).

---

## 4. Recommended Next Moves
1. **Stop tuning Australian spot-distance regressions on the same 105 sources.** Use Codex's impossibility proofs in your paper/ISEF defense to justify why live plume/active-edge telemetry (future hardware) is needed to break the ~78–120 m statistical floor.
2. **Finish Experiment 6 (`exp6-pass4-and-certbind`).** Fix the 2 draft bugs Codex caught in `src/pass4.py` and `scripts/run_exp6_closed_loop_clean.py`, then run `PASS-4` and `CertBind v2` so your #1 software bottleneck (road-blocking physics) has audited results.
3. **Cleanly commit the 11 untracked Codex run logs** in `context/runs/` so your shared context stays tidy.
