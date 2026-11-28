"""Pytest suite verifying P1, P2, P3-General, and P3-Prefix against the brute-force oracle,
including leave_by_under() parametric response accuracy across random holds."""
from __future__ import annotations

import random
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts.run_oracle_verification import (
    gen_2corridor_synergy_graph,
    gen_adversarial_graph,
    gen_permanent_graph,
    gen_reopening_graph,
)
from src.oracle import brute_pareto_unlock_profiles, brute_round_trip_vdep_set
from src.solvers import solve_p1_discrete, solve_p2_incremental, solve_p3_parametric


def test_oracle_equivalence_all_regimes():
    rng = random.Random(4242)
    gens = [gen_permanent_graph, gen_reopening_graph, gen_2corridor_synergy_graph, gen_adversarial_graph]
    for gen in gens:
        for _ in range(40):
            g, task = gen(rng)
            hg_g = solve_p3_parametric(g, task, k=2, force_general=True)
            hg_a = solve_p3_parametric(g, task, k=2, force_general=False)
            hg_p2 = solve_p2_incremental(g, task, k=2, mode="exact")
            hg_p1d = solve_p1_discrete(g, task, k=2, discrete_delays=(2, 5, 10))
            hg_p2d = solve_p2_incremental(g, task, k=2, mode="discrete", discrete_delays=(2, 5, 10))
            for v in task.villages:
                base_o = brute_round_trip_vdep_set(
                    g, task.depot, task.depot_ready_t, v, task.tau_load, set(task.shelters)
                )
                par_o = brute_pareto_unlock_profiles(g, task, v, k=2)
                base_g = {t for a, b in hg_g.baseline_vdep[v] for t in range(a, b + 1)}
                assert base_g == base_o
                assert hg_g.pareto_unlock_by_village[v] == par_o
                assert hg_a.pareto_unlock_by_village[v] == par_o
                assert hg_p2.pareto_unlock_by_village[v] == par_o
                assert hg_p1d.pareto_unlock_by_village[v] == hg_p2d.pareto_unlock_by_village[v]


def test_p3_parametric_leave_by_under_matches_oracle():
    """Verify P3's O(1) parametric leave_by_under(holds) equals exact brute-force max t_vdep
    on permanent-blocking graphs for arbitrary single- and two-corridor hold durations."""
    rng = random.Random(9901)
    for _ in range(50):
        g, task = gen_permanent_graph(rng)
        hg = solve_p3_parametric(g, task, k=2)
        cids = g.defendable_corridor_ids()
        if not cids:
            continue
        # Test 5 random hold plans (size 1 and size 2)
        for _ in range(5):
            sz = rng.choice([1, min(2, len(cids))])
            chosen = rng.sample(cids, sz)
            holds = {c: rng.randint(1, g.H) for c in chosen}
            g_def = g.apply_defense(holds)
            for v in task.villages:
                oracle_set = brute_round_trip_vdep_set(
                    g_def, task.depot, task.depot_ready_t, v, task.tau_load, set(task.shelters)
                )
                oracle_lb = max(oracle_set) if oracle_set else None
                # Evaluate via P3 hyperedges + baseline
                best_lb = hg.baseline_leave_by[v]
                for he in hg.hyperedges_by_village[v]:
                    cand = he.leave_by_under(holds)
                    if cand is not None and (best_lb is None or cand > best_lb):
                        best_lb = cand
                assert best_lb == oracle_lb, f"Mismatch for holds={holds}, v={v}: P3={best_lb}, oracle={oracle_lb}"
