# Experiment 10 Protocol: Decoupled Backend-Agnostic Dispersed Evacuation Router & Gated Emergency Corridor Reservation (Phase 1)

- **Status:** FROZEN BEFORE IMPLEMENTATION
- **Branch:** `exp10-decoupled-dispersed-router` (branched directly off `exp6-pass4-and-certbind` at `d6c7041`)
- **Scope:** Phase 1 — 3-Layer Decoupled Architecture (`src/hazard_interface.py`, `src/dynamic_router.py`), Unit & Invariant Verification (`tests/test_exp10_decoupled_router.py`), and Camp Fire 2018 Pilot (`scripts/run_exp10_pilot_camp.py`, `results_exp10/camp_fire_2018/summary.json`). Phase 2 will extend scaling and multi-biome evaluation to Uiseong-Andong 2025 (`43,826` edges).
- **Frozen Assets (Untouched):** `src/pass4.py`, `src/pass4_memory.py`, `src/pass4_v3.py`, `src/ctm_traffic.py`, `data_cache/`, `results/`, commit `e2fcc20`, and branch `Main`.

> **Scientific Honesty & Terminology Standard:** Every traffic, routing, passability, queue, entrapment-exposure, and assisted-rescue metric produced under this protocol is strictly a **model output on reconstructed fire timing in simulated scenarios**, never a claim about real-world outcomes for real people. Any failed verification gate or regression will be reported openly without post-hoc threshold edits. Roads are always described as **"blocked"** (never "closed" or "cut off"); safe windows are **"time intervals"**; uncertainty margins are **"safety buffers"**; escalation triggers **"human review"**.

---

## 1. Three-Layer Decoupled System Boundary

To ensure routing, traffic assignment, and assisted-rescue dispatch are strictly backend-agnostic and reusable across satellite sensing, historical reconstructions, and external agency/coupled atmosphere-fire models (e.g., SJSU WIRC WRF-SFIRE, NIFoS), Experiment 10 enforces a strict 3-layer boundary:

```text
Layer 1: Upstream Fire State
  (M03 [L1*+L2*] causal satellite stream w/ causal_slice_dedup,
   NIST TN 2135/2252 or Choi 375 m TOA arrival reconstruction,
   or WRF-SFIRE NetCDF: TIGN_G, U10, V10, FGRNHFX + DEM + wind)
        │
        ▼
Layer 2: Hazard Interface (`src/hazard_interface.py`)
  Adapters:
    1. PASS4G4SpottingAdapter  (PASS-4 v3 G4 + Exp 8 Spotting + M03 [L1*+L2*])
    2. HistoricalOracleAdapter (reconstructed fire arrival timing)
    3. WRFSFIREAdapter         (documented NetCDF interface stub for SJSU WIRC)
  Output contract per edge `e` and tick `t_eval_s`: `EdgeHazardState`
        │
        ▼
Layer 3: Dynamic Dispersed Router + CTM Traffic + Fleet Dispatch (`src/dynamic_router.py`)
  Consumes ONLY `EdgeHazardState` streams + static road graph + shelters +
  Exp 9 real Census/MOIS vulnerability overlays (`65+`, disability, zero-vehicle HH).
  Zero imports of Layer 1 sensors or Layer 2 combustion/spotting physics internals.
```

### 1.1 Layer 2 Data Contract: `EdgeHazardState`

Every `HazardAdapter.evaluate_tick(graph, t_eval_s, ...)` returns per-edge `EdgeHazardState` objects containing:

| Field | Type | Semantics & Invariant |
| :--- | :--- | :--- |
| `edge_id` | `int` | Directed edge index in `DynamicGraph` (`0 <= edge_id < E`). |
| `t_eval_s` | `float` | Strictly causal evaluation timestamp (seconds since episode start `t = 0`). |
| `p_passable_civ` | `float` | Coupled civilian passability probability in `[0.0, 1.0]` (`PASS-4 v3 G4 * (1 - P_spot)`). |
| `p_passable_van` | `float` | Coupled assisted-rescue van passability in `[0.0, 1.0]`, strictly `>= p_passable_civ`. |
| `p_passable_eng` | `float` | Coupled fire-engine passability in `[0.0, 1.0]`, strictly `>= p_passable_van`. |
| `p_spot` | `float` | Spot-fire ignition probability in `[0.0, 1.0]` over the spotting time interval. |
| `dominant_mechanism` | `str` | Primary hazard label (`NONE`, `HEAT_RAD`, `HEAT_CONV`, `SMOKE_VIS`, `DEBRIS_POST`, `SPOTTING`, `TELEMETRY_GAP`, `FIRE_ARRIVAL_ORACLE`). |
| `speed_factor` | `float` | Civilian travel-speed multiplier in `[0.0, 1.0]` (`0.0` when hard-blocked for `CIV`). |
| `t_block_est_s` | `float \| None` | Strictly causal estimated time (s since `t = 0`) when edge becomes blocked for `CIV`, or `None` if unthreatened within horizon `H`. |
| `telemetry_observed` | `bool` | `False` on dead/missing/stale telemetry (`UNKNOWN_UNOBSERVED` fail-safe); `True` when observed. |
| `requires_human_review` | `bool` | `True` when unobserved, in uncertain/avoidance band, spotting UQ crosses threshold, or escalated by last-exit protection. |
| `avoid_band_civ` | `bool` | `True` iff `0.50 <= p_passable_civ < 0.70` (G4 asymmetric civilian avoidance band). |
| `q_rad_kw_m2` | `float` | Estimated radiant heat flux (`kW/m^2`) at edge midpoint (supports `> 2.5` vs `<= 7.0 / 12.5 kW/m^2` thermal class separation). |
| `hard_fire_overlap` | `bool` | `True` iff edge is currently experiencing direct physical fire overlap (used by hazard-blind baseline `(S2)`). |
| `coarse_uncertainty_only` | `bool` | `True` when `CIV` blocking arises solely from coarse satellite footprint (`>= 1 km` radius without close-range sub-km contact), unobserved telemetry gap, or distant spotting uncertainty (consumed by the last-exit protection rule). |

### 1.2 Layer 2 Adapters

1. **`PASS4G4SpottingAdapter`:**
   - Wraps frozen `PASS4V3Config.g4_asymmetric_physical(...)` (`Q_CRIT = {CIV: 2.5, VAN: 7.0, ENG: 12.5} kW/m^2`, AS 3959 tilted-wide flame, `[0.50, 0.70)` avoid band) via `evaluate_pass4_v3_point`.
   - Wraps `src/spotting_kernel.py` (`evaluate_spotting_batch`, `couple_pass4_v3_with_spotting`) with the calibrated Exp 8 Sardoy/ELMFIRE + Schroeder parameters (`mu_0 = 5.6`, `sigma = 1.05`, `kappa_theta_max = 4.0`, `ember_flux_n0 = 3e-6 m^-2 s^-1`, `flaming_residence_s = 3600 s`).
   - Wraps `M03 [L1*+L2*]` (`causal_slice_dedup` per-pixel latest-timestamp deduplication and `L2MoistureLayer` moisture/ROS scaling from `results_sat_ablation/scripts/sat_layers.py`).
   - Uses spatial cell deduplication across in-range road edges and scatters results back to edges to maintain single-core runtime `<= 10.0 s` on county graphs.
   - Estimates causal `t_block_est_s` strictly from `t <= t_eval_s` causal fire positions and downwind-projected 10%-wind spread speed (zero future leakage).
2. **`HistoricalOracleAdapter`:**
   - Wraps reconstructed fire arrival timing (`DynamicGraph.B` from NIST TN 2135/2252 RBF or Choi 375 m TOA, or custom per-edge arrival maps) to isolate router performance from upstream fire-model error.
   - Maps lead time `lead_s = t_arr - t_eval_s` to monotonic `CIV <= VAN <= ENG` passabilities:
     - `lead_s <= 0` (active fire overlap): `hard_fire_overlap = True`, `p_civ = p_van = p_eng = 0.0` during flaming (`0 <= -lead_s <= 3600 s`), transitioning to `DEBRIS_POST` (`CIV = 0.15`, `VAN = 0.60`, `ENG = 0.80`) after `3600 s` when `use_burnout = True` (or staying `0.0` if `permanent_blocking = True`).
     - `0 < lead_s <= 300 s` (pre-arrival thermal tiering band, `q_rad` in `(2.5, 7.0] kW/m^2`): `CIV` thermally blocked (`p_civ` in `[0.20, 0.49]`), `VAN` passable (`[0.55, 0.78]`), `ENG` passable (`[0.75, 0.90]`), `hard_fire_overlap = False`.
     - `300 s < lead_s <= 1200 s` (pre-arrival avoidance band): `p_civ` ramps `[0.50, 0.70)` (`avoid_band_civ = True`), `p_van` in `[0.78, 0.94]`, `p_eng` in `[0.90, 0.98]`, `speed_factor` in `[0.70, 1.00]`.
     - `lead_s > 1200 s`: `p_civ` ramps smoothly `[0.70, 1.00]` through `3600 s`, `p_van >= p_civ`, `p_eng >= p_van`.
3. **`WRFSFIREAdapter` (Interface Stub):**
   - Subclasses `HazardAdapter` and exposes `WRFSFIREInputSpec` and `validate_dataset_schema(...)` documenting exact expected NetCDF variables (`TIGN_G`, `U10`, `V10`, `FGRNHFX` plus `FXLONG`, `FXLAT`, `XLONG`, `XLAT`, `Times`), units, and subgrid dimensions for drop-in SJSU WIRC integration without modifying Layer 3 router code.

---

## 2. Dynamic Dispersed Router, Hysteresis, Last-Exit Protection & 2-Stage Gated Reservation

### 2.1 Multi-Corridor Enumeration (`enumerate_exit_corridors`)

Before routing, extract spatially distinct, undirected-edge-disjoint exit corridors `C_1, ..., C_M` from the road graph connecting the evacuation core (fire-threatened origins, or interior origins above median free-flow distance to shelters when no fire-arrival hint is provided) to safe shelters:
- Iterative undirected-edge-disjoint shortest-path extraction (blocking both directed edge `e` and its `reverse_edge[e]` once claimed by a corridor, plus optional spatial separation filtering on real multi-kilometer networks so parallel residential stubs do not inflate corridor counts).
- Each `ExitCorridor` records `corridor_id`, `name`, `edges`, `reverse_edges`, `origin_node`, `shelter_node`, `length_m`, `free_flow_s`, `bottleneck_cap_vps`, and `centroid_xy`.

### 2.2 Dispersed Civilian Cost Function & Route-Switch Hysteresis

At each routing update tick `t_u` (default cadence `300 s`), edge `e` has normalized length weight $\ell_e = \max(0.25, \text{length}_m(e) / 350.0)$ and live congested travel time:
$$\tau_{\text{live}}(e, t_u) = \tau_{\text{free}}(e) \cdot \frac{m_{\text{CTM}}(e, t_u)}{\max(0.15, \text{speed\_factor}(e, t_u))}.$$

Under dispersed hazard-aware routing (`S3`, `S4`), incremental batch assignment (`B = 6` batches per update tick) tracks cumulative assigned civilian load $L_e$ against edge mobilization capacity $C_e = Q_e \cdot T_{\text{mob}}$ and scores each edge by:
$$J_e(t_u) = \tau_{\text{live}}(e, t_u)\left(1 + \alpha_{\text{disp}} \left(\frac{L_e}{C_e}\right)^{\gamma_{\text{disp}}}\right) + \lambda_{\text{risk}} \ell_e \big(-\ln \max(\varepsilon, p_{\text{civ}}(e, t_u))\big) + \lambda_{\text{avoid}} \ell_e \mathbb{I}_{\text{avoid}}(e, t_u)\frac{0.70 - p_{\text{civ}}}{0.20} + \lambda_{\text{eta}} \ell_e \max\!\left(0, 1 - \frac{t_{\text{blk}}(e) - t_u}{T_{\text{look}}}\right) + \beta_{\text{corr}} \tau_{\text{free}}(e)\frac{L_e}{D_{\text{tot}}}\mathbb{I}\big(p_{\text{civ}} < 0.95 \lor p_{\text{spot}} > 0.01\big)$$

Frozen default parameters:
- $\varepsilon = 10^{-6}$, $\alpha_{\text{disp}} = 2.5$, $\gamma_{\text{disp}} = 2.0$, $\lambda_{\text{risk}} = 450.0\text{ s}$, $\lambda_{\text{avoid}} = 180.0\text{ s}$, $\lambda_{\text{eta}} = 300.0\text{ s}$, $T_{\text{look}} = 1800.0\text{ s}$, $\beta_{\text{corr}} = 2.0$, $B = 6$ batches.
- **Route-switch hysteresis:** An origin keeps its current route `cur_route` unless (a) `cur_route` becomes blocked or newly reserved for `ENG`/`VAN` (immediate mandatory reroute), OR (b) both `t_u - last_switch_t >= min_dwell_s` (`600 s`) AND `J_cand <= (1 - switch_threshold_frac) * J_cur` (`switch_threshold_frac = 0.15`).

### 2.3 Last-Exit Protection Rule

1. Partition edges with `p_passable_civ < 0.50` into:
   - **Confirmed hard-blocked:** `telemetry_observed == True` AND `coarse_uncertainty_only == False`
   - **Coarse-uncertainty-blocked:** `telemetry_observed == False` OR `coarse_uncertainty_only == True`
2. First check reachability excluding both sets.
3. If any active civilian origin loses all exits (or zero enumerated exit corridors remain viable), **never hard-block the final remaining exit on coarse uncertainty alone**: re-admit coarse-uncertainty edges for those origins, route along **maximum survival margin** (minimizing $\sum -\ln \max(\varepsilon, p_{\text{civ}}(e, t_u))$, breaking ties by live travel time), and set `requires_human_review = True` and `last_exit_protection_triggered = True`.

### 2.4 Two-Stage Probabilistic Emergency-Corridor Activation Gate (`S4`)

- **Stage A (Capacity & Survival Over Remaining Evacuation Time Interval $[t_u, t_u + T_{\text{evac,rem}}]$):**
  For each enumerated exit corridor $i \in \{1, \dots, M\}$:
  - Bottleneck capacity $Q_i = \min_{e \in c_i} Q_e$ (veh/s).
  - Open duration $\Delta T_i = \max(0, \min(t_u + T_{\text{evac,rem}}, t_{\text{blk},i}) - t_u)$.
  - Clearable civilian capacity $\text{Cap}_i = Q_i \cdot \Delta T_i \cdot \bar{s}_i$.
  - Corridor survival probability $P_{\text{surv},i} = \min_{e \in c_i} p_{\text{civ}}(e, t_u)$ if viable (`>= 0.50`), else `0.0`.
- **Stage B (Probabilistic Clearance Gate & Fallback):**
  - For a candidate corridor $r$ (best serving emergency staging / vulnerable origins while maximizing remaining clearance probability), let $R = \{j \neq r : P_{\text{surv},j} \ge 0.50\}$.
  - Compute exact Poisson-binomial clearance probability via dynamic programming:
    $$P_{\text{clear}}(R, D_{\text{rem}}) = \mathbb{P}\!\left(\sum_{j \in R} \text{Cap}_j X_j \ge D_{\text{rem}}(t_u)\right), \quad X_j \stackrel{\text{ind}}{\sim} \text{Bernoulli}(P_{\text{surv},j}).$$
  - Activate dedicated `ENG`/`VAN` reservation on corridor $r$ **ONLY IF**:
    1. $|R| \ge 1$,
    2. All active civilian origins remain connected to shelters without $r$, AND
    3. $P_{\text{clear}}(R, D_{\text{rem}}) \ge \tau_{\text{gate}} = 0.90$.
  - **When the gate does NOT pass (tight bottlenecks):** Keep all safe civilian exits open to civilians. Restrict `ENG`/`VAN` priority exclusively to:
    1. Contraflow inbound lanes (opposing lanes of heavily loaded outbound civilian corridors, restoring emergency inbound travel speed without removing outbound civilian lanes), and
    2. Corridors thermally blocked for `CIV` (`q_rad > 2.5 kW/m^2` / `p_passable_civ < 0.50`) yet passable for `VAN`/`ENG` (`q_rad <= 7.0 / 12.5 kW/m^2`, i.e., `p_passable_van >= 0.50` or `p_passable_eng >= 0.50`).
  - **Automatic Release Rule:** Re-evaluate Stage A and Stage B at every update tick $t_u$. If any civilian exit becomes blocked mid-evacuation or $P_{\text{clear}}(R, D_{\text{rem}}(t_u)) < 0.90$ or any active civilian origin loses connectivity, immediately release the reservation and reopen corridor $r$ to civilian egress.

### 2.5 Deadline-Aware Multi-Trip Assisted Rescue (`F=4`, `C_van=8`, `tau_load=600 s`)

Using Exp 9 real Census/MOIS vulnerability overlays (`65+`, disability, zero-vehicle households), dispatch `F = 4` vans (`C_van = 8`, `tau_load = 600 s`) over the strictly FIFO `VAN` travel-time profiles `d_td_van` and `VAN`-passable dynamic graph `g_van`, prioritizing threatened origins by `(leave_by_deadline, -vulnerability_weight)` and certifying every trip edge-by-edge with zero fire-blocking violations.

---

## 3. Exact 4-Strategy Comparison on Identical Fixed Hazard Streams

All four strategies are executed on the **exact same pre-computed tick-by-tick `EdgeHazardState` stream**, identical CTM hydrodynamics (`dt = 15 s`, `knot_step = 300 s`, Camp Fire Exp 9 calibrated `t_mob = 3600 s`, `occupancy = 1.8`, ACS 2014–2018 real demographics `67,967` pop / `147` origins / `2,187` assisted pickup demand, `H = 8 h` from `08:00 PST`), and evaluated against the identical ground-truth reconstructed physical fire arrival in CTM:

| Strategy | Civilian Routing Policy | Hazard Awareness | Dispersion & Hysteresis | Emergency (`ENG`/`VAN`) Reservation |
| :--- | :--- | :--- | :--- | :--- |
| **(S1)** | Static free-flow shortest path per origin (fixed at `t = 0`) | None (encounters physical fire overlap in CTM) | No | None |
| **(S2)** | Congestion-only dynamic routing (Waze-style; minimizes live CTM travel time at every 300 s tick) | Hazard-blind except `hard_fire_overlap` | No | None |
| **(S3)** | Dispersed hazard-aware dynamic routing (full cost + last-exit protection) | Full `EdgeHazardState` (`p_civ`, `p_spot`, avoid band, causal ETA) | Yes (`B=6`, `min_dwell=600 s`, `thresh=15%`) | None |
| **(S4)** | Dispersed hazard-aware dynamic routing + 2-stage gated emergency corridor reservation | Full `EdgeHazardState` (`CIV`/`VAN`/`ENG` thermal tiering) | Yes | 2-stage probabilistic gate (`>= 0.90`) + auto-release + contraflow inbound & thermal `CIV`-blocked/`VAN`-passable fallback |

Camp Fire 2018 Pilot runs all 4 strategies under **both**:
1. `HistoricalOracleAdapter` (NIST TN 2135/2252 RBF reconstructed arrival field), and
2. `PASS4G4SpottingAdapter` (`PASS-4 v3` G4 + calibrated Exp 8 spotting + `M03 [L1*+L2*]` with `causal_slice_dedup`).

---

## 4. Hard Verification Gates

| Gate | Requirement | Pass Criterion |
| :--- | :--- | :--- |
| **(G1) Invariants** | Strict physical & mathematical invariants across all unit tests and Camp Fire pilot runs | `0` FIFO violations; CTM mass conservation relative error `< 1e-12`; `0` `CIV <= VAN <= ENG` passability monotonicity violations; `0` false last-exit lockouts under coarse uncertainty. |
| **(G2) Runtime** | Single-core routing update latency (`OMP/OPENBLAS/MKL/VECLIB/NUMEXPR_NUM_THREADS=1`) | `<= 10.0 s` per routing update on 1 CPU core (tested on Camp Fire `14,440` nodes / `32,722` edges in Phase 1, and Uiseong `43,826` edges in Phase 2). |
| **(G3) Routing Gain** | Simulated civilian evacuation improvement on Camp Fire 2018 without hurting civilian safety under gating | `(S3)` or `(S4)` reduces simulated civilian peak queue, corridor congestion, or entrapment exposure relative to BOTH `(S1)` and `(S2)` on Camp Fire 2018, without increasing simulated civilian entrapment when the emergency-corridor gate triggers. |
