# Experiment 15 Pre-Registered Protocol: Leave-One-Fire-Out Wildfire Fundamental-Diagram Calibration, Routine Background Flow & Staggered Zone-Order Empirical Hindcast + Tighter-Capacity Counterfactual Stress Audit

**Branch:** `exp15-wildfire-fd-and-staged-hindcast` (branched from `exp6-pass4-and-certbind` at `ab8c840`)  
**Status:** Pre-registered and locked PRIOR to Phase B execution  
**Data Provenance Manifest:** [data_exp15/exp15_manifest.json](../data_exp15/exp15_manifest.json) (SHA-256 verified)  
**External Data Gaps Log:** [NEEDS.md](../NEEDS.md) Section 9  
**Frozen Asset Anchors:** Commit `2ae1507` (`src/pass4.py`, `src/pass4_memory.py`, `src/pass4_v3.py`, `src/ctm_traffic.py`, `src/hazard_interface.py`, `data_cache/`, `results/`, `results_exp10/`), commit `e2fcc20`, branch `main` (`94b3701`), and commit `ab8c840` (`results_exp13/`, `results_exp14/`) remain permanently untouched.

> **Mandatory Scientific Framing & Counterfactual Scope Statement:** Experiment 15 strictly separates two independent scientific evaluations. **Track 1 (Empirical PeMS Hindcast Ablation)** tests whether closing the three physical gaps discovered in Experiment 14 (wildfire fundamental-diagram capacity/speed drop, non-evacuee routine freeway through-traffic, and staggered historical sheriff/police zone evacuation orders combined with the 2018 Carr survey departure kernel) strictly out-of-sample (zero target-fire tuning or evaluation-day leakage) improves empirical hindcast fidelity across all 64 matched California Caltrans PeMS loop detectors (`kincade_2019`, `glass_2020`, `silverado_2020`) for both `S1` and `S2`. **Track 2 (Counterfactual Tighter-Capacity Stress Audit)** evaluates the locked Experiment 13/14 Layer 3 architecture (`S1..S4`, `G_lift`, and exact HiGHS TD MILP assisted rescue) under LOFO wildfire-degraded lane capacity (`A1` and `A3`) and a capacity-sensitivity sweep (`capacity_scale in {0.65, 0.75, 0.85, 1.00}` on `camp_fire_2018` and `palisades_2025`). **All Track 2 corridor redistributions, queue reductions, simulated entrapment changes, leave-by alerts, and MILP assisted-rescue pickups are strictly counterfactual model outputs in simulated scenarios, not claims of real-world lives saved.**

---

## 1. Zero-Leakage Calibration & Input Specification (Locked in `data_exp15/`)

All Experiment 15 inputs are generated deterministically by `scripts/prepare_exp15_inputs.py` and SHA-256-verified in `data_exp15/exp15_manifest.json`. Zero evaluation-day target-fire observations enter any parameter.

### 1.1 Leave-One-Fire-Out (LOFO) Fundamental-Diagram Calibration (`data_exp15/lofo_fundamental_diagram.json`)
Using frozen HCM motorway capacity `q_HCM = 1,980.0 veh/h/lane` (`ROAD_CLASS_SAT_FLOW_VPS_PER_LANE["motorway"] * 3600.0`) and measured 5-minute PeMS fundamental-diagram statistics (`data_exp14/<fire_id>/pems_parsed.json["fundamental_diagram"]`), each target fire `f in {kincade_2019, glass_2020, silverado_2020}` receives multipliers computed strictly from the other two fires `g != f`:

```text
cap_scale_lofo[f]   = mean_{g != f}( q_p99_evac[g] / 1980.0 )
speed_scale_lofo[f] = mean_{g != f}( v_ff_evac[g] / v_ff_routine[g] )
```

| Target Fire `f` | Training Fires `g != f` | Primary `cap_scale_lofo[f]` | Implied `q_cap` (veh/h/ln) | `speed_scale_lofo[f]` | Diagnostic Routine-Anchored LOFO `cap_scale_rout_lofo[f]` (Zero Eval-Day Leakage) |
| :--- | :--- | ---: | ---: | ---: | ---: |
| `kincade_2019` | `glass_2020`, `silverado_2020` | **`0.803838`** | `1,591.60` | **`0.992696`** | `0.659874` (`1,306.55` veh/h/ln) |
| `glass_2020` | `kincade_2019`, `silverado_2020` | **`0.760404`** | `1,505.60` | **`0.987574`** | `0.735265` (`1,455.82` veh/h/ln) |
| `silverado_2020` | `kincade_2019`, `glass_2020` | **`0.706061`** | `1,398.00` | **`0.990258`** | `0.878577` (`1,739.58` veh/h/ln) |

**Pre-Registered Diagnostic Comparator (`A3b_routine_anchored_lofo`):** Because rural/suburban 2-3 lane US-101 (`kincade_2019`, `glass_2020`) has a lower baseline routine capacity (`1,368-1,532 veh/h/ln`) than 5-6 lane urban Orange County I-5 (`1,804.8 veh/h/ln`), we also pre-register a clearly separated secondary diagnostic comparator:
`cap_scale_rout_lofo[f] = (q_p99_routine[f] / 1980.0) * mean_{g != f}(q_p99_evac[g] / q_p99_routine[g])`.
This comparator uses strictly pre-fire routine days on target fire `f` plus the other two fires' relative wildfire capacity drop (`-3.6%` to `-5.0%`), maintaining zero evaluation-day leakage while isolating cross-facility capacity shift from wildfire degradation. It is reported solely alongside (never replacing) the primary `A0..A3` ladder.

### 1.2 Pre-Fire Day-of-Week-Matched Routine Background Freeway Inflow (`data_exp15/<fire_id>/routine_background_flow.json`)
Extracted exclusively from pre-fire routine rows (`day < eval_date_local` and exact matching weekday) of the raw Zenodo PeMS workbooks at the upstream N/S freeway entry boundary stations, scaled per lane to CTM's modeled motorway lanes (`3.0` lanes) for exact per-lane dimensional consistency, and propagated via exact two-species `(n_evac, n_bg)` Daganzo CTM along edge-disjoint directed mainline paths visiting all `64/64` matched stations:

| Fire ID | Eval Date & Day | Pre-Fire Routine Days Used (Matched DOW) | Upstream N Boundary (`mean CTM vph`, Stns) | Upstream S Boundary (`mean CTM vph`, Stns) |
| :--- | :--- | :--- | :--- | :--- |
| `kincade_2019` | `2019-10-26` (Sat) | 4 Saturdays (`2019-09-28`, `10-05`, `10-12`, `10-19`) | `L1N` (`3,173 vph`, `12/12` US-101 N) | `L12S` (`2,289 vph`, `11/11` US-101 S) |
| `glass_2020` | `2020-09-28` (Mon) | 3 Mondays (`2020-08-31`, `09-14`, `09-21`) | `N2-415667` (`966 vph`, `12/12` US-101 N) | `S12-410545` (`1,089 vph`, `11/11` US-101 S) |
| `silverado_2020` | `2020-10-26` (Mon) | 2 Mondays (`2020-10-12`, `10-19`) | `L1N` (`3,993 vph`, `9/9` I-5 N) | `L9S` (`4,784 vph`, `9/9` I-5 S) |

### 1.3 Historical Spatial Zone-Wave Mobilization Schedules & Carr 2018 Departure Kernel
Each census-tract origin receives a documented order timestamp `t_order_s` strictly from published primary reports (`RFWUI-NITY2.pdf` Table 3 / Sonoma Operational Area 2020 AAR, `RFWUI-NITY3report.pdf` Tables 8 & 9, and `socoemergency.org` / Napa County public logs; zero PeMS peak fitting; coarse city/sector band provenance logged in `NEEDS.md` Section 9):
- **`kincade_2019` (`sim_start = 09:00 PDT`):** `W0` Geyserville `0 s` (Oct 23, `51` origins / `2,215` pop); `W1` Healdsburg & Windsor Zones 1-3 `3,600 s` (`10:00 PDT`, `77` origins / `44,639` pop); `W2` Larkfield/Airport/West Sonoma Zones 4-5-7 `34,200 s` (`18:30 PDT`, `55` origins / `60,640` pop); `W3` Santa Rosa Zones 6-8-10 `34,200 s` (`18:30 PDT` warning, `20` origins / `66,756` pop).
- **`glass_2020` (`sim_start = 00:00 PDT`):** `W0` Napa Deer Park / St. Helena `0 s` (Sep 27, `30` origins / `15,046` pop); `W1` East Santa Rosa / Oakmont / Rincon Valley `0 s` (`00:00 PDT`, `26` origins / `43,701` pop); `W2` Sonoma Zone 2Q1 / North & West Santa Rosa `16,440 s` (`04:34 PDT`, `56` origins / `66,048` pop); `W3` Calistoga `34,200 s` (`09:30 PDT`, `26` origins / `9,787` pop).
- **`silverado_2020` (`sim_start = 06:30 PDT`):** `W1` Irvine Orchard Hills & Portola Springs `9,000 s` (`09:00 PDT`, `19` origins / `77,798` pop); `W2` Irvine Woodbury & Trabuco `27,000 s` (`14:00 PDT`, `12` origins / `60,874` pop); `W3` Lake Forest Foothill/Baker Ranch Zones 1-3,9 `31,500 s` (`15:15 PDT`, `17` origins / `39,164` pop); `W4` Lake Forest Zones 4-6 & South Irvine Warning `36,000 s` (`16:30 PDT`, `30` origins / `101,039` pop).

Each origin's `t_order_s` is convolved with the external 2018 Carr Fire survey kernel (`data_exp15/carr_2018_departure_kernel.json`: `19.02%` empirical pre-order shadow lead PDF over `[-12, 0) h` + `80.98%` empirical post-order PDF over `[0, +12) h`) and normalized strictly to `sum(w_o) == 1.0` over `[0, H)` to preserve exact total origin demand conservation.

---

## 2. Track 1 Pre-Registered Progressive Ablation Ladder (All 64 Matched PeMS Stations)

Evaluated on `kincade_2019` (`23` stations), `glass_2020` (`23` stations), and `silverado_2020` (`18` stations) for BOTH unguided `S1` and congestion-reactive `S2` (zero cherry-picking; every station reported):

1. **`A0_baseline`**: Exact Experiment 14 baseline (`capacity_scale = 1.0`, `free_flow_speed_scale = 1.0`, single-wave `t = 0` S-curve, no background flow).
2. **`A1_lofo_wildfire_fd`**: `A0` + LOFO wildfire fundamental-diagram (`capacity_scale = cap_scale_lofo[f]`, `free_flow_speed_scale = speed_scale_lofo[f]`).
3. **`A2_lofo_fd_plus_routine_bg`**: `A1` + pre-fire day-of-week-matched routine boundary freeway through-traffic (`background_edge_inflow_vph` + `background_corridor_paths`).
4. **`A3_full_physical_hindcast`**: `A2` + historical multi-wave spatial zone orders + Carr 2018 empirical pre-order/post-order departure kernel (`per_origin_departure_weights`).
5. *(Diagnostic comparator: `A3b_routine_anchored_lofo` = `A3` using `cap_scale_rout_lofo[f]`.)*

### Dual Pre-Registered Congestion Onset Metrics
To resolve Experiment 14 Divergence 5 (self-referenced `p95(s_v)` collapse under permanent `S1` gridlock) while preserving full continuity with Experiment 14, every station and every ablation step reports BOTH onset thresholds side by side (`>= 2` consecutive 5-minute bins below threshold):
- **`onset_fixed_ff` (Primary Exp 15 Fixed Free-Flow Threshold):** `s_v(t) < min(80.0, 0.75 * v_free_routine)` where `v_free_routine` is the station's pre-fire matched-day-of-week median routine speed (identical physical km/h threshold for observed and simulated speeds).
- **`onset_p95` (Exp 14 Continuity Metric):** `s_v(t) < min(80.0, 0.75 * p95(s_v))` for simulated speeds vs. `min(80.0, 0.75 * v_free_routine)` for observed speeds.

All stations also report speed RMSE (median & IQR), min-speed MAE, normalized flow Spearman correlation, speed Spearman correlation, directional N/S flow-share MAE, and full honest reporting of every station or metric where `A1..A3` degrades fidelity.

---

## 3. Track 2 Pre-Registered Counterfactual Tighter-Capacity Stress Audit

All Track 2 evaluations use the exact locked Layer 3 protocol with **zero per-fire hyperparameter retuning**:
`lag_safety_buffer_s = 1800.0`, `gate_hold_horizon_s = 300.0`, `n_dispersion_batches = 6`, `gate_prob_threshold = 0.90`, `G_lift B = 10`, `FleetConfig(F=4, C_van=8, tau_load=600)`.

1. **Part 2A (External CA PeMS Fires under LOFO Tighter Capacity & Full Physical Hindcast):**
   Across `{kincade_2019, glass_2020, silverado_2020}` x `{historical_oracle, pass4_geo_m03}`, evaluate locked `{S1, S2, S3, S4}` + `G_lift(B=10)` + `solve_milp_deadline_rescue(F in {2, 4, 8})` + `Greedy(F=4)` + forecast arrival-lag shift sweep `{-30, 0, +30} min` on `S3` vs. `S4` under **`A1_lofo_wildfire_fd`** and **`A3_full_physical_hindcast`**, directly compared against Exp 14 **`A0_baseline`** (`HCM 1,980`).
2. **Part 2B (Nonlinear Capacity-Sensitivity Sweep on `camp_fire_2018` and `palisades_2025`):**
   Across `{camp_fire_2018, palisades_2025}` x `{historical_oracle, pass4_geo_m03}` (from Exp 13 bundles), sweep `capacity_scale in {0.65, 0.75, 0.85, 1.00}` (`free_flow_speed_scale = 1.0`) across `{S1, S2, S3, S4}` + `lag_shift in {-30, 0, +30} min` (`S3` vs. `S4`) + `MILP(F=4)` + `Greedy(F=4)` (`100%` edge-by-edge `verify_td_trips_valid`), quantifying nonlinear gridlock amplification and `S3`/`S4` entrapment/rescue resilience under wildfire-degraded lane capacity.
3. **Contention-Free 1-Core Gate `G2` Latency Audit (`results_exp15/g2_1core_latency_audit.json`):**
   Single-thread (`OMP/OPENBLAS/MKL/VECLIB/NUMEXPR_NUM_THREADS=1`) timing of full-graph `S4` routing update and `G_lift(B=10)` reverse tree under `A1` and `A3` on `{kincade_2019, glass_2020, silverado_2020}` plus `capacity_scale = 0.65` on `{camp_fire_2018, palisades_2025}`.

---

## 4. Pre-Registered Hard Verification Gates (`G1` - `G4`)

| Gate | Exact Requirement |
| :--- | :--- |
| **`G1` (Invariants & Immutability)** | Max CTM mass conservation relative error `< 1e-12` (evacuee, background, and combined); `0` civilian/VAN FIFO violations; `0` `CIV <= VAN <= ENG` monotonicity violations; `0` false last-exit lockouts; `0` VAN entrapments; `100%` `verify_td_trips_valid`; `0` diffs on all frozen files vs. `2ae1507` and `ab8c840`; `0` Layer 1/2 wildfire-physics AST imports in Layer 3; `0.0` bit-exact default backward compatibility (`RouterConfig()`, `build_shared_dynamic_ctm_network()`, `run_strategy_simulation()`). |
| **`G2` (1-Core Real-Time Latency)** | Contention-free 1-core full-graph `S4` routing update `<= 10.0 s` and `G_lift(B=10)` reverse routing `<= 1.0 s` across all audited fires and regimes. |
| **`G3` (Zero-Retuning Safety & MILP Dominance)** | Zero per-fire Layer 3 hyperparameter retuning; `100%` `S4_entrapped <= S3_entrapped + 1e-6` across all `{-30, 0, +30} min` lag shifts and `capacity_scale` levels; `100%` `MILP(S4) >= MILP(S3)` across `F in {2, 4, 8}` and `100%` `MILP >= Greedy` at `F = 4`. |
| **`G4` (Unfiltered Empirical Honesty)** | All `64/64` matched CA PeMS stations reported across `A0..A3` for `S1` and `S2` without cherry-picking, transparently reporting every station and metric where `A1..A3` worsens RMSE, correlation, or onset error. |
