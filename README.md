# Coupled Corridor Defense & Multi-Trip Assisted Evacuation

Experimental framework and verification suite for **k-Token Parametric Backward Interval Search + Minimal Blocking-Corridor Hypergraph coupled to Multi-Trip Assisted Pickup**.

## Architecture

- **`src/model.py`**: Exact integer-second dynamic road network, inclusive-interval blocking arithmetic (supporting permanent blocking and road reopenings), forbidden turns, waitable nodes, loading dwell safety intervals, and monotone onset-delay corridor defense semantics.
- **`src/corridors.py`** (Part 1): Four road corridor abstractions analogous to Forest Service POD control lines:
  - `G1`: Single physical OSM/Overture road edge (directed pair).
  - `G2`: Topological super-edges contracting degree-2 chains between junctions and POIs.
  - `G3`: Contiguous fire-front cut-segments within length budget $L \in \{250, 500, 1000, 2000\}$ m.
  - `G4`: Articulation / bridge bottlenecks disconnecting villages from all shelters (`G4a` static bridges, `G4b` dynamic time-ordered last-exit bridges).
- **`src/solvers.py`** (Part 2):
  - `P1`: Naive full recomputation baseline over discrete delays $\{15, 30, 60\}$ min.
  - `P2`: Incremental localized re-propagation upstream/downstream from modified corridors (discrete and exact binary-search modes).
  - `P3`: Novel **k-Token Parametric Backward Interval Search + Forward-Backward Round-Trip Coupling**, propagating feasible time intervals tagged with parametric defense tokens $(c, m_c, \beta_c)$ representing $\delta_c(t) = \max(m_c, t - \beta_c)$ to extract the Minimal Blocking-Corridor Hypergraph in one structured layered pass (`P3-General` for arbitrary reopenings and `P3-Prefix` fast specialization under permanent blocking).
- **`src/oracle.py`**: Pure exhaustive state-space BFS brute-force oracle (zero interval algebra) for exact ground-truth verification.
- **`verify_coupled_certificate.py`**: Standalone Python standard-library-only verifier (zero solver imports) proving baseline infeasibility or exact expiry $T_0$, delayed-graph witness round-trip validity, and 1-second minimality of $\Delta_t^*$.
- **`src/fleet.py`** (Part 3): Multi-trip assisted-pickup van fleet dispatcher ($F, C_{\text{van}}, \tau_{\text{load}}$, unbounded vs constrained shelter capacity, $K$ defense crews), 15-minute crew reachability filter, extreme-regime human-review gate, and joint selection algorithms (`GREEDY`, `SYNERGY`, `EXACT_ILP`).
- **`src/baselines.py`** (Part 4): Human-commander baseline models (`H1` Nearest-Fire Triage, `H2` Village-Entrance Triage, `H3` Siloed Agencies).
- **`src/data_loader.py`**: Read-only data loaders for Uiseong-Andong (25 March 2025) and Camp Fire (Paradise, 8 November 2018).

## Reproduction

```bash
# 1. Unit tests
pytest -v tests

# 2. Brute-force oracle verification (2,400 synthetic dynamic graphs, target: 0 disagreements)
python3 scripts/run_oracle_verification.py

# 3. Part 1-4 real-event benchmarks
python3 scripts/run_part1_corridors.py
python3 scripts/run_part2_algorithms.py
python3 scripts/run_part3_fleet.py
python3 scripts/run_part4_bakeoff.py

# 4. Standalone certificate verification (stdlib-only, zero solver imports)
python3 verify_coupled_certificate.py results/certificates/*.json
```

See [MORNING_REPORT.md](MORNING_REPORT.md) for the full experimental findings, comparison tables, geographic case studies, honest failure modes, and architecture recommendations.
