# Experiment 6 Part 1 & Part 2B Summary: CertBind v2, Zero-Clairvoyance Closed-Loop, Deterministic HiGHS & Empirical R-a Spread Rate `v`

**Branch:** `exp6-pass4-and-certbind` (parent protocol: `results_exp6/PROTOCOL_EXP6.md`; base `main` untouched at `94b3701`)  
**Scope Notice:** All reported numbers are strictly **model output in retrospective replay or simulated scenarios** on public or read-only reconstructed inputs (`data_cache/`, `/Users/jp/Desktop/wfg-software-max/`, `/Users/jp/Desktop/wfg-road-lost-first/`). Zero frozen files (`data_cache/`, `results/`, frozen Exp I–V modules/scripts, `src/pass4.py`, `results_exp6/exp6_pass4_v2_results.json`, `results_exp6/PROTOCOL_EXP6_PASS4_V2.md`) were modified. No claim of real-world outcomes, operational safety, or independent verification is made.

---

## 1. Protocol Pass/Fail Verdicts (`PROTOCOL_EXP6.md`)

| Criterion | Verdict | Key Audited Metrics (Frozen Threshold) |
|---|---|---|
| **`P1A-1` (CertBind v2 valid certs)** | **PASS** *(entry-time)* | **`10/10`** valid CertBind v2 certificates (`>= 9`, Camp / Uiseong `fire_discs` / Lahaina, Tier 0 / Tier 1 / Tier 2 Police / Joint T1+T2) pass CLI under `--allow-entry-only` (matching frozen `src/solvers.py` witness semantics). **`1/10`** (`uiseong_1400_t2_v1018`) passes strict continuous occupancy across `[t_enter, t_exit]`; reported transparently below. |
| **`P1A-2` (5 core self-consistent tampers)** | **PASS** | **`5/5`** (`T1_05a`, `T2_05b`, `T3_05c`, `T4_05d`, `T5_05e`) rejected via CLI against trusted manifest (`T2`, `T3`, `T5` also rejected even under a forged manifest). |
| **`P1A-3` (Extended tampers + `07a` control)** | **PASS** | **`3/3`** (`T6_06`, `T7_ctm_leak`, `T8_07b`) rejected under **both** trusted and forged manifests; `07a` control passes (`251.88 ms`, exact `T_0 = 2243 s`, fixing v1's latent `2396 s` static-`D` bug). On-disk source-file tamper test also rejected. |
| **`P1A-4` (Stdlib-only AST)** | **PASS** | `scripts/verify_coupled_certificate_v2.py` imports `11` stdlib modules only (`__future__`, `argparse`, `bisect`, `gzip`, `hashlib`, `heapq`, `json`, `lzma`, `math`, `pathlib`, `sys`); `0` third-party, `0` banned stdlib, `0` `exec`/`eval`/`__import__`/`compile`. |
| **`P1B-1` (AST zero-clairvoyance)** | **PASS** | **`0`** forbidden symbols in `CausalClosedLoopController`, `CausalObservation`, helper functions, and `CausalTelemetryFeed`; planted leaky controller (`esc_oracle_true.spec.wx`) and leaky feed (`.profiles`) both rejected by unit tests. |
| **`P1B-1b` (Hidden-future invariance)** | **PASS** | **`4/4`** snapshots (`t_cut = 1800 s`, `6` ticks each) bit-exact identical observations, controller state digests, and van states when mutating `B`, `VBlock`, `D_td` strictly `> t_cut` and inserting `+25` brand-new profiled edges. |
| **`P1B-2` (`CL_E3` `>= 90%` zero-entrapment, `< 1.0 s` med latency)** | **PASS** (`van_art`) / **FAIL** (`primary`, `full_delayed`) | **PASS:** `CL_E3_default_van_art` **`37/40`** (`92.5%`, `0.68 ms`), `CL_E3_green_van_art` **`36/40`** (`90.0%`, `0.82 ms`). **FAIL:** `CL_E3_default_primary` **`34/40`** (`85.0%`, `10.30 ms`), `CL_E3_green_primary` **`34/40`** (`85.0%`, `36.48 ms`), `CL_E3_green_full_delayed` **`35/40`** (`87.5%`, `36.38 ms`). Apples-to-apples `E3_green_causal_noreplan` is **`38/40`** (`95.0%`). All latencies are `< 1.0 s`; root cause of `primary`/`full_delayed` shortfall is documented in Section 3.3. |
| **`P1C-1` (Deterministic HiGHS)** | **PASS** | **`5/5`** repeated runs across all **`8/8`** instances (`4` snapshots × `E1_nominal` / `E2_abort_safe_2x`, 5th repeat under 2 concurrent CPU-stress threads; `52` MILP calls/repeat, `260` total) produce identical schedule SHA-256 digests, identical solver-log SHA-256 digests, `0` differing objective tuples, and `0` differing `mip_node_count` values (`37.66 s`). |
| **`P2B-1` (Empirical `v` zero-leakage)** | **PASS** | `v_emp` estimated strictly from **`19`** allowlisted GOFER `.npz` fires (`9` FIT + `10` H-dev); `allowlist_log.json` confirms `5,088` non-allowlisted records never decoded; `0` sealed or test fires opened (also verified via monkeypatched `np.load` guard). |
| **`P2B-2` (Held-out R-a coverage `<= 5.0%`)** | **PASS** *(see `34/42` caveat)* | At `v_emp = 15.0411 km/h`, `source_id`-independent miss rate is **`1/42` (`2.38%`)**, fire-cluster bootstrap 95% CI `[0.0%, 2.44%]` (`0` misses added vs base `E`; lone miss `N2501`). **Caveat:** `34/42` (`34/41` Camp) share an exact NIST `Source #` label with `points.csv`; only `8/42` (`0/8` miss, `n < 20`) are strictly non-overlapping (Section 5.3). |
| **`P2B-3` (Monotonicity & tightening utility)** | **PASS** | **`0`** cells moved earlier (`E' >= E` on `3,643/3,643`), **`0`** contradictions (`E' > U`), **`0`** earlier leave-by shifts; cells at `E = t0` tightened from **`863 -> 3` (`99.65%` `>= 50%`)**. |

**Regression Suite:** Full `pytest` ran `90/90` existing baseline + PASS-4 v2 tests passing, and `15/15` new tests in `tests/test_exp6_part1_and_v.py` pass (`105/105` total across the repository). *(Note: during the full suite run, `test_closed_loop_overrun_hold_requires_received_edge` initially failed on a `CorridorInfo` keyword typo fixed concurrently; the targeted `tests/test_exp6_part1_and_v.py` re-run confirmed `15/15` pass.)*

---

## 2. Part 1A: `CertBind v2` (`scripts/verify_coupled_certificate_v2.py`)

**Runner & Artifacts:** `scripts/run_exp6_certbind_and_v.py` (`72.65 s`), `results_exp6/certbind_v2/manifest.json` + 10 `.cert_v2.json.xz` certificates (~2.7 MB total), `results_exp6/exp6_certbind_v2_results.json`.

### 2.1 Valid CertBind v2 Certificates (`10/10` Entry-Time, `1/10` Continuous Occupancy)

| Certificate ID | Tier | v1 Cause → v2 Derived | CTM Trace | Size (KB) | CLI Entry-Time (`ms`) | CLI Continuous Occupancy |
|---|---|---|---:|---:|---|---|
| `camp_0900_t0_v11790` | `TIER_0_BASELINE` | `OPEN_TIER0` | Yes | `321.5` | **PASS** (`425.1`) | FAIL (edge 26860 `[3461, 3477]`) |
| `camp_0830_t1_v12606` | `TIER_1_FOREST_CTM_SMOKE` | `CAUSE_FIRE_HOLDABLE` | Yes | `325.7` | **PASS** (`517.7`) | FAIL (edge 28604 `[3611, 3667]`) |
| `camp_0830_t2_v12536` | `TIER_2_POLICE_CTM_SMOKE` | `CAUSE_CONGESTION_ONLY` | Yes | `326.5` | **PASS** (`443.1`) | FAIL (edge 28436 `[3439, 3451]`) |
| `uiseong_0000_t0_v6718` | `TIER_0_BASELINE` | `OPEN_TIER0` | Yes | `413.5` | **PASS** (`866.6`) | FAIL (edge 11237 `[4439, 4449]`) |
| `uiseong_1200_t1_v23042` | `TIER_1_FOREST_CTM_SMOKE` | `CAUSE_FIRE_HOLDABLE` | Yes | `414.2` | **PASS** (`1304.3`) | FAIL (edge 25566 `[3022, 3028]`) |
| `uiseong_1400_t2_v1018` | `TIER_2_POLICE_CTM_SMOKE` | `CAUSE_CONGESTION_ONLY` | Yes | `507.5` | **PASS** (`1154.5`) | **PASS** |
| `lahaina_1520_t0_v2135` | `TIER_0_BASELINE` | `OPEN_TIER0` | Yes | `69.9` | **PASS** (`105.2`) | FAIL (edge 1950 `[1639, 1653]`) |
| `lahaina_1540_t1_v604` | `TIER_1_FOREST_CTM_SMOKE` | `CAUSE_FIRE_HOLDABLE` | Yes | `68.3` | **PASS** (`135.2`) | FAIL (edge 236 `[1444, 1526]`) |
| `lahaina_1500_t2_v222` | `TIER_2_POLICE_CTM_SMOKE` | `CAUSE_CONGESTION_ONLY` → **`OPEN_TIER0`** | Yes | `74.6` | **PASS** (`119.4`) | FAIL (edge 1924 `[2363, 2407]`) |
| `camp_0830_joint_v13357` | `JOINT_TIER_1_2` | `CAUSE_JOINT_FIRE_AND_CONGESTION` | No | `249.4` | **PASS** (`300.3`) | FAIL (edge 29670 `[3102, 3108]`) |

*Entry-time vs continuous-occupancy semantics:* `verify_certificate_v2` defaults to `check_continuous_occupancy=True` and the CLI supports `--allow-entry-only`. Because frozen `src/solvers.py` generates entry-time-tight witnesses (allowing entry immediately before an edge ignites), `9/10` witnesses ignite mid-traversal on one leg and each v2 certificate records `defense_claim.blocking_semantics = "entry_time"`. On `lahaina_1500_t2_v222`, the exporter repaired v1's mislabelled `cause` (`CAUSE_CONGESTION_ONLY` → `OPEN_TIER0`, since baseline `T_0 = 2243 s` is feasible) and populated missing `meta.active_police_corridors = [0, 1]`.

### 2.2 Independent CTM Mass-Conservation Replay & Frozen `src/ctm_traffic.py:781` Finding

- Across all **`9/9`** CTM-backed certificates (`9` snapshots each; `129–1,026` cells), the pure-stdlib replay matched both `v1_claimed_err` and frozen `run_ctm_simulation` with **`abs_diff_vs_ref = 0.0`** (max relative errors `3.36e-15` to `1.59e-14`, well below the `1e-6` bound; per-cell tolerance `1e-9`).
- **Frozen solver defect caught by CertBind v2 (`src/ctm_traffic.py:781`):** On `lahaina_1500_t2_v222` (cell `117`), police contraflow doubles `n_jam` (`48.519 -> 97.038`) and the cell fills to `95.812` vehicles (`1.9747×`). When fire blocks cell `117`, `pol_mask = open_mask & (t_cur >= cell_pol_act)` turns `False`, dropping `n_jam_t` back to `48.519` while `q_t = 0` traps `95.812` vehicles inside (network mass conservation remains `8.40e-15`). Because `src/ctm_traffic.py` is frozen, `record_ctm_conservation_trace` leaves CTM dynamics untouched and records physical lane storage `n_jam_phys = n_jam_base * where(t_cur >= cell_pol_act, 2.0, 1.0)`.

### 2.3 Tamper Suite (`5/5` Core + `3/3` Extended + `07a` Control) & Frozen v1 Corpus Audit

| Case | Group | Tamper Description | Trusted Manifest | Forged Manifest | Primary Rejection Mechanism |
|---|---|---|---|---|---|
| **`T1_05a`** | Core | Delay positive fire-block onsets `+1,800 s`, recompute `T_0` | **REJECTED** | Accepted | `graph_canonical_sha256` mismatch vs manifest |
| **`T2_05b`** | Core | Erase `D_td_defended`, remove police corridors, rebuild witness | **REJECTED** | **REJECTED** | Missing non-empty `active_police_corridors` (pre-manifest guard) |
| **`T3_05c`** | Core | Delete `graph.police_corridors` on Tier-2 cert; keep `D_td_defended` | **REJECTED** | **REJECTED** | Missing non-empty `graph.police_corridors` (pre-manifest guard) |
| **`T4_05d`** | Core | Erase fire blocks on held corridor edges, relabel `TIER_0_BASELINE` | **REJECTED** | Accepted | `graph_canonical_sha256` mismatch vs manifest |
| **`T5_05e`** | Core | Set `D_td_defended = 1 s` (`< D_free`), rebuild witness | **REJECTED** | **REJECTED** | Sub-free-flow `d=1 s < D_free[0]=13 s` (pre-manifest guard) |
| **`T6_06`** | Extended | Relabel `meta`, inflate ensemble `10000/10000`, falsify CTM `n_cells`/`err` | **REJECTED** | **REJECTED** | `meta_ensemble_sha256` mismatch; CTM `n_cells` mismatch under forged manifest |
| **`T7_ctm_leak`** | Extended | Perturb `cell_n_after[0]` by `+50.0` with claimed `err = 1e-15` | **REJECTED** | **REJECTED** | `meta_ensemble_sha256` mismatch; step 8 cell 0 conservation failure (`50.0 != 0.0`) |
| **`T8_07b`** | Extended | Add 2-s block `B[7877]=[[5,6]]`, inflate `T_0` to static-`D` `2396 s` | **REJECTED** | **REJECTED** | `graph_canonical_sha256` mismatch; `2396 != 2243` exact `T_0` under forged manifest |
| **`07a`** | Control | Add 2-s block `B[7877]=[[5,6]]`, keep true `T_0 = 2243 s`, update manifest | **PASS** (`251.9 ms`) | — | General non-permanent `D_td` backward solver matches exact `T_0` |

- **On-disk source-file tamper:** `before_valid = True`, `after_valid = False` (SHA-256 mismatch when modifying a copied source file).
- **Read-only audit of frozen `126` v1 certificates:** `0/126` raw v1 files accepted by v2 (unbound schema); `120` ground-witness + `6` no-ground-witness (Tier-3/PRE_FIRE); `120/120` pass entry-time witness checks; **`60/120`** pass continuous-occupancy checks; **`15/92`** have hard-coded `cause` mismatches; **`6/6`** Exp II/IV Tier-2 Police certificates lack `active_police_corridors`.

---

## 3. Part 1B: Zero-Clairvoyance Closed-Loop Replanning (`scripts/run_exp6_closed_loop_clean.py`)

### 3.1 Observation-Scope Fix & Causality Guarantees

Replaced the draft omniscient `_build_observation` with a planning-time `CausalFeedTopology` (built strictly from `g_nom` and `initial_holds`) and `CausalTelemetryFeed`:
- Delivers only packets with `received_t <= t_tel`, quantized to delivery ticks (`300 s` cadence) after `fire_delay_s = 300 s` / `speed_delay_s = 300 s`.
- Partial non-arterial fire coverage (`fire_coverage_frac` = `0.50` primary, `0.0` van+arterial, `1.0` full delayed), fixed arterial speed detectors (`speed_sensor_stride = 2`), corridor crew monitors (`0 s` lag), and completed van-probe traversals (`t_arr <= t_tel`). Speed lookups snap `t_meas` downward to a knot `<= t_tel - speed_delay_s` (zero forward interpolation) and never inspect `d_td_real.profiles`.
- `overrun_hold_cids` is derived solely from received blocked edges (never `surv_holds`, `B_unheld`, or `V_unheld`).
- Continuous-time `IN_TRANSIT` van state (with deferred `pending_recheck`), loading-phase burn checks, and idle-shelter burn checks prevent peeking at `V_true[head]` or emitting van-probe receipts before arrival.

**Feed-Coverage Audit (World 0, `CL_E3_green_primary`):**

| Snapshot | Total Edges | Speed Sensors | Configured Fire Edges | `d_td_real` Profiled | True Blocked by End | Received Blocked by End | Invariance (`t_cut=1800 s`, `+25` edges) |
|---|---:|---:|---:|---:|---:|---:|---|
| `camp_0830` | `32,722` | `710` | `16,651` | `6,700` | `6,184` | `2,142` | **PASS** (`6` ticks) |
| `uiseong_1400` | `43,826` | `1,834` | `22,793` | `27,114` | `23,805` | `10,440` | **PASS** (`6` ticks) |
| `lahaina_1500` | `7,878` | `652` | `4,261` | `1,068` | `1,000` | `545` | **PASS** (`6` ticks) |
| `lahaina_1520` | `7,878` | `652` | `4,261` | `1,066` | `1,000` | `414` | **PASS** (`6` ticks) |

### 3.2 Equal-Staging Pooled Results (`4` Snapshots × `10` OOS Worlds = `40` Simulated Worlds, `n_cal = 20`)

*Comparator note:* Open-loop `E1`/`E2`/`E3` call frozen `verify_trips_on_td_world`, which supplies a **true-world detour oracle** when an edge is blocked (optimistic baseline relative to causal policies). `E3_green_causal_noreplan` is the apples-to-apples zero-clairvoyance comparator.

| Policy | Staging | Zero-Entrapment (`/40`) | 95% Wilson CI | Entrapments | Mean Assisted Residents/World | Proactive / Reactive Aborts | Median / p95 Latency (ms) | `P1B-2` Verdict |
|---|---|---:|---|---:|---:|---:|---:|---|
| `E1_default` *(opt. oracle)* | Default | `11/40` (`27.5%`) | `[0.1611, 0.4284]` | `50` | `31.50` | `0 / 0` | — | Baseline |
| `E2_default` *(opt. oracle)* | Default | `37/40` (`92.5%`) | `[0.8014, 0.9742]` | `3` | `48.70` | `0 / 0` | — | Baseline |
| `E3_default` *(opt. oracle)* | Default | `40/40` (`100.0%`) | `[0.9124, 1.0000]` | `0` | `48.00` | `0 / 0` | — | Baseline |
| `CL_E3_default_primary` | Default | `34/40` (`85.0%`) | `[0.7093, 0.9294]` | `6` | `34.30` | `24 / 2` | `10.30 / 177.83` | **FAIL** |
| **`CL_E3_default_van_art`** | Default | **`37/40` (`92.5%`)** | `[0.8014, 0.9742]` | `4` | `41.00` | `8 / 2` | `0.68 / 122.55` | **PASS** |
| `E1_green` *(opt. oracle)* | Green | `15/40` (`37.5%`) | `[0.2422, 0.5297]` | `42` | `27.50` | `0 / 0` | — | Baseline |
| `E2_green` *(opt. oracle)* | Green | `37/40` (`92.5%`) | `[0.8014, 0.9742]` | `3` | `22.70` | `0 / 0` | — | Baseline |
| `E3_green` *(opt. oracle)* | Green | `39/40` (`97.5%`) | `[0.8712, 0.9956]` | `1` | `54.25` | `0 / 0` | — | Baseline |
| **`E3_green_causal_noreplan`** | Green | **`38/40` (`95.0%`)** | `[0.8350, 0.9862]` | `4` | `54.25` | `0 / 2` | `9.50 / 164.11` | Causal ctrl |
| `CL_E3_green_primary` | Green | `34/40` (`85.0%`) | `[0.7093, 0.9294]` | `7` | `41.92` | `15 / 2` | `36.48 / 188.65` | **FAIL** |
| **`CL_E3_green_van_art`** | Green | **`36/40` (`90.0%`)** | `[0.7695, 0.9604]` | `5` | `45.70` | `8 / 2` | `0.82 / 121.23` | **PASS** |
| `CL_E3_green_full_delayed` | Green | `35/40` (`87.5%`) | `[0.7389, 0.9454]` | `6` | `39.33` | `19 / 2` | `36.38 / 184.82` | **FAIL** |

**Per-Snapshot Zero-Entrapment (`/10`):**
- `camp_0830`: `E1_def 1`, `E2_def 10`, `E3_def 10`, `CL_def_prim 7`, `CL_def_va 9`, `E1_grn 1`, `E2_grn 10`, `E3_grn 10`, `E3_grn_norep 9`, `CL_grn_prim 9`, `CL_grn_va 9`, `CL_grn_full 9`.
- `uiseong_1400`: `E1_def 2`, `E2_def 7`, `E3_def 10`, `CL_def_prim 7`, `CL_def_va 8`, `E1_grn 3`, `E2_grn 7`, `E3_grn 10`, `E3_grn_norep 10`, `CL_grn_prim 6`, `CL_grn_va 8`, `CL_grn_full 7`.
- `lahaina_1500`: `E1_def 5`, `E2_def 10`, `E3_def 10`, `CL_def_prim 10`, `CL_def_va 10`, `E1_grn 6`, `E2_grn 10`, `E3_grn 9`, `E3_grn_norep 9`, `CL_grn_prim 9`, `CL_grn_va 9`, `CL_grn_full 9`.
- `lahaina_1520`: `E1_def 3`, `E2_def 10`, `E3_def 10`, `CL_def_prim 10`, `CL_def_va 10`, `E1_grn 5`, `E2_grn 10`, `E3_grn 10`, `E3_grn_norep 10`, `CL_grn_prim 10`, `CL_grn_va 10`, `CL_grn_full 10`.

### 3.3 Why `CL_E3` Fell Below `90%` Under `primary` and `full_delayed` (Preserved Finding)

More fire-report telemetry paradoxically *reduced* zero-entrapment rate (`E3_green_causal_noreplan` `38/40` → `van_art` `36/40` → `primary` `34/40` / `full_delayed` `35/40`) and assisted residents (`54.25` → `41.92`). A read-only inspection of all `7` entrapment records in `CL_E3_green_primary` shows:
- **`4/7` (all `4` on `uiseong_1400`) are conservative-oracle self-incapacitations at unburned nodes (`true_V_burned = False`):** `w0` `van 1` `loading_no_causal_escape` (node `6415`, `t=2400`), `w4` `van 1` `loading_no_causal_escape` (`6415`, `2400`), `w6` `van 1` `proactive_no_causal_escape` (`14983`, `1501`), and `w7` `van 1` `loading_no_causal_escape` (`6415`, `2400`). Ingesting delayed/partial fire reports drives the controller's `hat_alpha` (`<= 2.8×`) acceleration ratio and `900 m` anomaly projection to mark escape routes blocked in `oracle_obs`, so when a proactive abort returns no certified escape path, the simulator conservatively marks the van `INCAPACITATED` without allowing it onto an uncertified edge.
- **`3/7` are physical true-world encounters:** `camp_0830 w0` `van 1` `abort_node` (`11712`, `t=1544`, `true_V_burned = True`), `lahaina_1500 w1` `van 0` `outbound_node` (`543`, `t=657`, `true_V_burned = True`), and `lahaina_1500 w1` `van 1` `outbound_edge` (`386`, edge `1705`, `t=848`, `true_V_burned = False`).

Because `E3_green_causal_noreplan` already starts from a conservative worst-case `n_cal = 20` calibration envelope, stacking uncalibrated global `hat_alpha` scaling on top induces false-alarm proactive aborts (`15–24`) and self-incapacitations. Per protocol, we did **not** relax the simulator or retune `hat_alpha`; `P1B-2` is reported honestly as **`FAIL`** on `primary`/`full_delayed` and **`PASS`** on `van_art`. *(Note: run wall time was `480.44 s` for closed-loop; `37.66 s` for HiGHS; minor bit-exact caching/vectorization was applied to `CausalTelemetryFeed`, `_clone_graph_from_causal_arrays`, and `assimilate`, plus a 1-line `wilson_ci95` 3-tuple unpacking fix.)*

---

## 4. Part 1C: Deterministic HiGHS Reproducibility (`src/deterministic_milp.py`)

Options enforced via scoped context manager patching `src.fleet_milp.milp` and `src.fleet.milp` (restored in `finally`): `time_limit` stripped (`None`), `node_limit = 2000`, `random_seed = 42`, `threads = 1`, `presolve = True`. Repeat 5 ran under `2` concurrent CPU-stress worker threads.

| Instance | Repeats | MILP Calls / Run | `mip_node_counts` (All Identical) | Objective `(trips, villages, res, -arr_sum)` | Schedule SHA-256 (prefix) | Median Wall (ms) | Verdict |
|---|---:|---:|---|---|---|---|---|
| `camp_0830__E1_nominal` | `5/5` | `3` | `[1, 1, 1]` | `[11, 11, 88, -117646]` | `778f9c3671ba` | `2588.2` | **PASS** |
| `camp_0830__E2_abort_safe_2x` | `5/5` | `10` | `[1] × 10` | `[8, 5, 56, -61134]` | `693b09b278e1` | `784.9` | **PASS** |
| `uiseong_1400__E1_nominal` | `5/5` | `4` | `[1] × 4` | `[9, 5, 61, -109230]` | `be94cc44831c` | `664.7` | **PASS** |
| `uiseong_1400__E2_abort_safe_2x` | `5/5` | `13` | `[1] × 13` | `[4, 4, 32, -27299]` | `1641d25267ec` | `670.5` | **PASS** |
| `lahaina_1500__E1_nominal` | `5/5` | `6` | `[1] × 6` | `[9, 8, 72, -75972]` | `44bfdf50ded7` | `416.5` | **PASS** |
| `lahaina_1500__E2_abort_safe_2x` | `5/5` | `10` | `[1] × 10` | `[3, 3, 24, -12832]` | `82210ab6776d` | `152.9` | **PASS** |
| `lahaina_1520__E1_nominal` | `5/5` | `3` | `[1, 1, 1]` | `[7, 6, 56, -49060]` | `4ed7bba6adf3` | `169.9` | **PASS** |
| `lahaina_1520__E2_abort_safe_2x` | `5/5` | `3` | `[1, 1, 1]` | `[3, 3, 24, -12870]` | `9054490baa70` | `79.4` | **PASS** |

All `8/8` instances had `unique_schedule_hashes = 1` and `unique_solver_logs = 1` across `52` MILP calls/repeat (`260` total solves). *(Note: every instance solved at the root/node-1 of HiGHS B&B under `node_limit=2000`; harder instances requiring deeper branching would still share deterministic `node_limit`, `random_seed=42`, `threads=1` without wall-clock `time_limit` drift.)*

---

## 5. Part 2B: Empirical R-a Spread Rate `v` (`src/empirical_spread_v.py`)

**Artifact:** `results_exp6/exp6_empirical_spread_v_results.json` (`175.1 s`).

### 5.1 Calibration on 19 Allowlisted GOFER Fires (Zero Leakage)

- **Files opened:** exact `19` `.npz` files (`9` `FIT`: `Antelope`, `August_Complex`, `Dixie`, `McCash`, `Monument`, `North_Complex`, `Red_Salmon_Complex`, `River_Complex`, `SQF_Complex`; `10` `H-dev`: `Beckwourth_Complex`, `Bobcat`, `CZU_Lightning_Complex`, `Glass`, `July_Complex`, `KNP_Complex`, `LNU_Lightning_Complex`, `Slater_and_Devil`, `Tamarack`, `Zogg`). `allowlist_log.json` confirms `5,088` non-allowlisted records were never decoded; `0` sealed or test fires were read.
- **Primary conformal upper bound ($\alpha = 0.05$, rank `19/19`, `15 km` separate-ignition filter):** **`v_emp = 15.0411 km/h` (`4.1781 m/s`)**, set by `CZU_Lightning_Complex` (`H_DEV`).
- **Internal `FIT -> H-dev` check:** `v_fit_max = 14.8113 km/h` (`August_Complex`); **`1/10`** H-dev fires and **`1/748` (`0.134%`)** active hours exceed it.
- **Leave-one-fire-out CV:** **`1/19` (`5.26%`)** fires exceed the remaining 18-fire max.

| Estimator / Sensitivity | `v` (km/h) | `v` (m/s) | Notes |
|---|---:|---:|---|
| **`conformal_19fires_15km_filter` (primary `v_emp`)** | **`15.0411`** | **`4.1781`** | Rank `19/19` (`CZU_Lightning_Complex`) |
| `conformal_19fires_5km_filter` | `10.8625` | `3.0174` | `LNU_Lightning_Complex` |
| `conformal_19fires_unfiltered` | `56.3728` | `15.6591` | Includes distinct multi-complex ignitions |
| `conformal_19fires_3h_avg` | `6.2218` | `1.7283` | `Tamarack` |
| `p99_median_across_fires` | `4.8522` | `1.3478` | Median of per-fire 99th-percentile 1-h rate |
| `assumed_ra_100kmh_wind_rule` (prior R-a) | `10.0000` | `2.7778` | Frozen R-a comparator |

### 5.2 Held-Out RLF Evaluation & Leave-By Shift (`camp_2018`, `creek_2020`, `palisades_2025`, `eaton_2025`)

*Split note:* `creek_2020` is labeled as a US FIT fire in `wfg-software-max/work/A0/ACCESS_SUMMARY.md`, but was **never read** during `v_emp` estimation (`0` parameters taken from it). At `v = 10.0 km/h`, results reproduce `R-a/RESULTS.md` identically (`lost_at_start 548 -> 14`, `positive_lead 218 -> 179`, pooled median leave-by shift `+19.00 min`, `indep_miss 1/42`, `shared_miss 9/215`, `0` contradictions).

| Fire | Cells (`E=t0` base → `v_emp`) | Med Gain (min, `v_emp` / `v=10`) | Contradictions | `source_id`-Indep Miss (base / `v_emp` / `v=10`) | Shared-Source Miss | Reached Origins | `lost_at_start` (base → `v_emp` / `v=10`) | `positive_lead` (base → `v_emp` / `v=10`) | Med Leave-By Shift vs Base (`v_emp` / `v=10`, min) | Med `v_emp - v_10` (min) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| `camp_2018` | `1,551` (`602 → 1`) | `11.99 / 18.03` | `0` | `1 / 1 / 1` of `41` (`N2501`) | `8/209` | `394` | `264 → 0 / 0` | `78 → 76 / 80` | `+53.42 / +80.85` | `-27.45` |
| `creek_2020` | `1,533` (`24 → 0`) | `6.38 / 9.59` | `0` | `0 / 0 / 0` of `0` | `1/2` | `80` | `0 → 0 / 0` | `51 → 28 / 28` | `+12.89 / +19.13` | `-5.92` |
| `palisades_2025` | `360` (`40 → 1`) | `5.84 / 8.78` | `0` | `0 / 0 / 0` of `1` | `0/0` | `239` | `56 → 17 / 11` | `89 → 64 / 69` | `+3.45 / +4.93` | `-1.77` |
| `eaton_2025` | `199` (`197 → 1`) | `13.05 / 19.63` | `0` | `0 / 0 / 0` of `0` | `0/4` | `228` | `228 → 3 / 3` | `0 → 1 / 2` | `+10.41 / +15.94` | `-5.68` |
| **Pooled** | **`3,643` (`863 → 3`, `99.65%`)** | — | **`0`** | **`1/42` (`2.38%`, CI `[0.0, 0.0244]`)** | **`9/215`** | **`941`** | **`548 → 20 / 14`** | **`218 → 169 / 179`** | **`+12.72 / +19.00`** | **`-5.93`** |

*Pooled monotonicity:* `0` earlier cell bounds (`E' >= E` for `100%` of cells) and `0` earlier leave-by violations at both `v_emp` and `v = 10.0 km/h`. Because `v_emp = 15.0411 km/h` is more conservative (faster) than the assumed `10.0 km/h`, it shifts leave-by deadlines slightly earlier relative to `v = 10.0` (pooled median `-5.93 min`, Camp `-27.45 min`) while still shifting `921` reached communities strictly later than the un-tightened base bound `E` (`lost_at_start 548 -> 20`).

*Speed sweep (`source_id`-independent misses `/42`):* `2.0 km/h`: `36` (`85.71%`); `4.0`: `14` (`33.33%`); `6.0`: `1` (`2.38%`); `10.0`: `1` (`2.38%`); `15.0411`: `1` (`2.38%`); `20.0`: `1` (`2.38%`); `40.0`: `1` (`2.38%`).

### 5.3 Shared NIST `Source #` Label Overlap Audit (`34/42`)

Cross-checking against `/Users/jp/Desktop/wfg-software-max/wildfireguardian/research/software-max-2026-12/R-a/out/camp_2018/events_coverage.csv` matched on all counts (`250` scored Camp events: `41` `shares_source = 0`, `209` `shares_source = 1`, `1` miss at `v = 10.0`). Within the `42` `source_id`-independent events (`41` Camp `S05` + `1` Palisades):
- **`34/41` Camp (`34/42` pooled) share an exact NIST `Source #` label with `points.csv`:** `31` `TD-*` entries (matching `R-a/VERIFY.md`) plus **`3` non-`TD` entries** (`N0179`: `911-111-1`, `N1113`: `PPD-02`, `N1272`: `PPD-02`). The lone miss `N2501` (`TD-201`) lies inside this overlapping `34` (`1/34` miss under base `E`, `v_emp`, and `v = 10`).
- **Only `8/42` are strictly non-overlapping (`7` Camp + `1` Palisades):** Camp labels `TD-300`, `VTD-31`, `VTD-32` (`5× VTD-32`, `1× VTD-31`, `1× TD-300`), with **`0/8` misses** under base `E`, `v_emp`, and `v = 10`. Because `n = 8 < 20`, `P2B-2`'s `n >= 20` pooled denominator holds under the original `source_id`-independence rule (`42`) but **not** under strict NIST `Source #` de-duplication (`8`); both denominators are reported explicitly.
