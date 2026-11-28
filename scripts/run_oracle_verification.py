"""Verify P1, P2 (discrete & exact), and P3 (General & Prefix) against the brute-force oracle
on >= 2,000 diverse random and adversarial dynamic graphs.

Includes:
- Regime A: Permanent blocking + forbidden turns + waitable villages (tests P3-Prefix == P3-General == P2 == Oracle)
- Regime B: Road reopenings + late-opening shelters + mixed waitability + forbidden turns (tests P3-General == P2 == Oracle)
- Regime C: Forced 2-corridor non-submodular bottlenecks (series cuts, outbound+inbound splits, multi-village synergies)
- Regime D: Adversarial edge cases (same-corridor outbound+inbound, t=0 already blocked, tight horizons, zero dwell)
- Standalone certificate verification + mutant rejection via verify_coupled_certificate.py

Usage:
  python3 scripts/run_oracle_verification.py [--n-total 2400] [--seed 20261129]
"""
from __future__ import annotations

import argparse
import copy
import json
import random
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.certificate import build_coupled_certificate
from src.model import CorridorInfo, DynamicGraph, RoundTripTask, normalize_ivs
from src.oracle import brute_pareto_unlock_profiles, brute_round_trip_vdep_set
from src.solvers import (
    eval_round_trip_all_villages,
    solve_p1_discrete,
    solve_p2_incremental,
    solve_p3_parametric,
)
import verify_coupled_certificate as VCC


def _make_corridors(edges_count: int, n_corridors: int, B: list[list[tuple[int, int]]], rng: random.Random):
    corridor_of_edge: list[int | None] = [None] * edges_count
    cid_edges: dict[int, list[int]] = {}
    for e in range(edges_count):
        if B[e] and rng.random() < 0.85:
            c = rng.randrange(n_corridors)
            corridor_of_edge[e] = c
            cid_edges.setdefault(c, []).append(e)
        elif rng.random() < 0.15:
            c = rng.randrange(n_corridors)
            corridor_of_edge[e] = c
            cid_edges.setdefault(c, []).append(e)
    corridors: dict[int, CorridorInfo] = {}
    for c, elist in cid_edges.items():
        onsets = [a for e in elist for a, _ in B[e] if a > 0]
        corridors[c] = CorridorInfo(
            corridor_id=c,
            name=f"C{c}",
            edges=elist,
            undirected_count=len(elist),
            length_m=float(100 * len(elist)),
            earliest_block_s=min(onsets) if onsets else None,
            latest_block_s=max(onsets) if onsets else None,
            defendable=bool(onsets),
        )
    return corridor_of_edge, corridors


def gen_permanent_graph(rng: random.Random) -> tuple[DynamicGraph, RoundTripTask]:
    """Regime A: Permanent blocking (M1-M4) with forbidden turns and waitable villages."""
    n = rng.randint(5, 9)
    H = rng.randint(14, 24)
    tail, head, D = [], [], []
    # Ensure basic connectivity with random directed edges
    for u in range(n):
        deg = rng.randint(2, min(4, n - 1))
        nbrs = rng.sample([v for v in range(n) if v != u], deg)
        for v in nbrs:
            tail.append(u)
            head.append(v)
            D.append(rng.randint(1, 3))
    E = len(tail)
    forb: set[tuple[int, int]] = set()
    for i in range(E):
        for j in range(E):
            if head[i] == tail[j] and rng.random() < 0.18:
                forb.add((i, j))

    # Permanent blocking intervals [b, H]
    B: list[list[tuple[int, int]]] = []
    for e in range(E):
        r = rng.random()
        if r < 0.50:
            b = rng.randint(1, max(1, H - 3))
            B.append([(b, H)])
        elif r < 0.58:
            B.append([(0, H)])  # already blocked at t=0
        else:
            B.append([])

    depot = 0
    shelters = sorted(rng.sample(range(1, n), rng.randint(1, 2)))
    rem_nodes = [v for v in range(1, n) if v not in shelters]
    villages = sorted(rng.sample(rem_nodes, min(len(rem_nodes), rng.randint(1, 3))))

    # Waitable villages (matching WildfireGuardian semantics for P3-Prefix testing)
    waitable = [False] * n
    for v in villages:
        waitable[v] = True
    for s in shelters:
        waitable[s] = True
    if rng.random() < 0.5:
        waitable[depot] = True

    VBlock: list[list[tuple[int, int]]] = [[] for _ in range(n)]
    W: list[list[tuple[int, int]]] = [[] for _ in range(n)]
    for v in villages:
        if rng.random() < 0.4:
            vb = rng.randint(4, H)
            VBlock[v] = [(vb, H)]
            W[v] = [(max(vb - 1, 0), H)]

    A: list[list[tuple[int, int]]] = [[] for _ in range(E)]
    sh_set = set(shelters)
    for e in range(E):
        if head[e] in sh_set:
            hi = rng.randint(max(6, H - 6), H)
            A[e] = [(0, hi)]

    n_corr = rng.randint(2, 5)
    c_of_e, corridors = _make_corridors(E, n_corr, B, rng)

    g = DynamicGraph(
        H=H, n_nodes=n, tail=tail, head=head, D=D, waitable=waitable,
        forbidden=forb, B=B, W=W, VBlock=VBlock, A=A,
        corridor_of_edge=c_of_e, corridors=corridors,
    )
    task = RoundTripTask(
        depot=depot,
        villages=villages,
        tau_load=rng.randint(1, 3),
        depot_ready_t=rng.randint(0, 2),
        shelters=shelters,
    )
    return g, task


def gen_reopening_graph(rng: random.Random) -> tuple[DynamicGraph, RoundTripTask]:
    """Regime B: Arbitrary dynamic blocking with road reopenings, late-opening shelters, mixed waitability, forbidden turns."""
    n = rng.randint(5, 8)
    H = rng.randint(14, 22)
    tail, head, D = [], [], []
    for u in range(n):
        deg = rng.randint(2, min(4, n - 1))
        nbrs = rng.sample([v for v in range(n) if v != u], deg)
        for v in nbrs:
            tail.append(u)
            head.append(v)
            D.append(rng.randint(1, 3))
    E = len(tail)
    forb: set[tuple[int, int]] = set()
    for i in range(E):
        for j in range(E):
            if head[i] == tail[j] and rng.random() < 0.20:
                forb.add((i, j))

    # Multi-interval blocking with reopenings!
    B: list[list[tuple[int, int]]] = []
    for e in range(E):
        r = rng.random()
        if r < 0.35:
            # Single transient block that reopens!
            a = rng.randint(0, max(1, H - 5))
            b = rng.randint(a, min(H, a + rng.randint(1, 6)))
            B.append([(a, b)])
        elif r < 0.65:
            # Two blocks with an open gap between them (reopens then re-blocks!)
            a1 = rng.randint(0, max(1, H // 3))
            b1 = rng.randint(a1, min(H - 3, a1 + 3))
            a2 = rng.randint(b1 + 2, max(b1 + 2, H - 2))
            b2 = rng.randint(a2, H)
            B.append(normalize_ivs([(a1, b1), (a2, b2)], 0, H))
        else:
            B.append([])

    depot = 0
    shelters = sorted(rng.sample(range(1, n), rng.randint(1, 2)))
    rem_nodes = [v for v in range(1, n) if v not in shelters]
    villages = sorted(rng.sample(rem_nodes, min(len(rem_nodes), rng.randint(1, 2))))

    waitable = [rng.random() < 0.55 for _ in range(n)]
    W: list[list[tuple[int, int]]] = [[] for _ in range(n)]
    VBlock: list[list[tuple[int, int]]] = [[] for _ in range(n)]
    for v in range(n):
        if waitable[v] and rng.random() < 0.45:
            a = rng.randint(0, H - 2)
            b = rng.randint(a, min(H, a + 4))
            W[v] = [(a, b)]
        if v != depot and rng.random() < 0.35:
            a = rng.randint(1, H - 2)
            b = rng.randint(a, min(H, a + 4))
            VBlock[v] = [(a, b)]

    A: list[list[tuple[int, int]]] = [[] for _ in range(E)]
    sh_set = set(shelters)
    for e in range(E):
        if head[e] in sh_set:
            if rng.random() < 0.45:
                # Late-opening shelter!
                lo = rng.randint(3, max(3, H // 2))
                hi = rng.randint(lo, H)
                A[e] = [(lo, hi)]
            else:
                A[e] = [(0, rng.randint(max(5, H - 5), H))]

    n_corr = rng.randint(2, 4)
    c_of_e, corridors = _make_corridors(E, n_corr, B, rng)

    g = DynamicGraph(
        H=H, n_nodes=n, tail=tail, head=head, D=D, waitable=waitable,
        forbidden=forb, B=B, W=W, VBlock=VBlock, A=A,
        corridor_of_edge=c_of_e, corridors=corridors,
    )
    task = RoundTripTask(
        depot=depot,
        villages=villages,
        tau_load=rng.randint(0, 3),
        depot_ready_t=rng.randint(0, 2),
        shelters=shelters,
    )
    return g, task


def gen_2corridor_synergy_graph(rng: random.Random) -> tuple[DynamicGraph, RoundTripTask]:
    """Regime C: Explicit 2-corridor non-submodular bottlenecks where holding either C0 or C1
    alone unlocks 0 villages, while holding BOTH unlocks 2-3 villages (plus optional bypass/reopening)."""
    # Topology:
    # depot(0) --[C0 or open]--> hub1(1) --[v_branch]--> v1(2), v2(3) --[C1]--> hub2(4) --[C2]--> shelter(5)
    # Plus random alternate paths that may have trade-off Pareto frontiers in (d0, d1)!
    H = rng.randint(18, 28)
    n = 7  # 0:depot, 1:hub1, 2:v1, 3:v2, 4:hub2, 5:alt_mid, 6:shelter
    tail, head, D, B = [], [], [], []
    corridor_of_edge: list[int | None] = []

    def add_e(u, v, d, b_ivs, cid):
        tail.append(u)
        head.append(v)
        D.append(d)
        B.append(b_ivs)
        corridor_of_edge.append(cid)
        return len(tail) - 1

    mode = rng.choice(["out_in_split", "series_in", "pareto_tradeoff", "shared_same_corridor"])
    if mode == "out_in_split":
        # Outbound requires C0, inbound requires C1 -> holding either alone unlocks 0; both unlock v1 & v2!
        add_e(0, 1, rng.randint(2, 3), [(1, H)], 0)
        add_e(1, 2, rng.randint(1, 2), [], None)
        add_e(1, 3, rng.randint(1, 2), [], None)
        add_e(2, 4, rng.randint(1, 2), [(rng.randint(1, 4), H)], 1)
        add_e(3, 4, rng.randint(1, 2), [(rng.randint(1, 4), H)], 1)
        add_e(4, 6, rng.randint(1, 2), [], None)
        # Optional noisy distractor corridor C2
        add_e(0, 5, 2, [(1, H)], 2)
        add_e(5, 6, 2, [], None)
    elif mode == "series_in":
        # Outbound is open, inbound must cross C0 THEN C1 in series!
        add_e(0, 2, rng.randint(1, 3), [], None)
        add_e(0, 3, rng.randint(1, 3), [], None)
        add_e(2, 1, rng.randint(1, 2), [(rng.randint(1, 4), H)], 0)
        add_e(3, 1, rng.randint(1, 2), [(rng.randint(1, 4), H)], 0)
        add_e(1, 4, rng.randint(1, 2), [(rng.randint(2, 6), H)], 1)
        add_e(4, 6, rng.randint(1, 2), [], None)
        # Add reverse/forbidden turn edge
        add_e(1, 5, 1, [], None)
        add_e(5, 4, 2, [(1, H)], 2)
    elif mode == "pareto_tradeoff":
        # Two different 2-corridor routes using (C0, C1) in OPPOSITE order -> creates multi-point 2D Pareto frontier!
        # Path A: 2 -> 1 (C0 early, D=1) -> 4 (C1 late, D=4) -> 6
        # Path B: 2 -> 5 (C1 early, D=1) -> 4 (C0 late, D=4) -> 6
        add_e(0, 2, 2, [], None)
        add_e(0, 3, 2, [], None)
        add_e(2, 1, 1, [(2, H)], 0)
        add_e(1, 4, 4, [(3, H)], 1)
        add_e(2, 5, 1, [(2, H)], 1)
        add_e(5, 4, 4, [(3, H)], 0)
        add_e(3, 1, 1, [(2, H)], 0)
        add_e(4, 6, 1, [], None)
    else:
        # shared_same_corridor: outbound AND inbound cross SAME corridor C0 (dead-end valley!),
        # plus optional second corridor C1 on exit!
        add_e(0, 1, 2, [(1, H)], 0)
        add_e(1, 2, 1, [], None)
        add_e(2, 1, 1, [], None)
        add_e(1, 4, 2, [(2, H)], 0)  # SAME corridor C0 on return!
        add_e(1, 3, 2, [], None)
        add_e(3, 4, 2, [(1, H)], 1)
        add_e(4, 6, 2, [(rng.randint(2, 6), H)] if rng.random() < 0.6 else [], 1)

    E = len(tail)
    forb: set[tuple[int, int]] = set()
    for i in range(E):
        for j in range(E):
            if head[i] == tail[j] and tail[i] == head[j]:
                forb.add((i, j))  # forbid immediate U-turns

    waitable = [True if v in (0, 2, 3, 6) else (rng.random() < 0.4) for v in range(n)]
    A = [[(0, H)] if head[e] == 6 else [] for e in range(E)]
    cid_edges: dict[int, list[int]] = {}
    for e, c in enumerate(corridor_of_edge):
        if c is not None:
            cid_edges.setdefault(c, []).append(e)
    corridors = {
        c: CorridorInfo(
            corridor_id=c, name=f"C{c}", edges=el, undirected_count=len(el),
            length_m=float(200 * len(el)),
            earliest_block_s=min((a for e in el for a, _ in B[e] if a > 0), default=None),
            latest_block_s=max((a for e in el for a, _ in B[e] if a > 0), default=None),
            defendable=any(a > 0 for e in el for a, _ in B[e]),
        )
        for c, el in cid_edges.items()
    }
    g = DynamicGraph(
        H=H, n_nodes=n, tail=tail, head=head, D=D, waitable=waitable,
        forbidden=forb, B=B, A=A, corridor_of_edge=corridor_of_edge, corridors=corridors,
    )
    task = RoundTripTask(depot=0, villages=[2, 3], tau_load=rng.randint(1, 3), depot_ready_t=rng.randint(0, 2), shelters=[6])
    return g, task


def gen_adversarial_graph(rng: random.Random) -> tuple[DynamicGraph, RoundTripTask]:
    """Regime D: Edge cases — non-waitable villages, zero dwell, village=shelter AN, mixed t=0 blocks."""
    g, task = gen_reopening_graph(rng)
    # Randomly inject adversarial corner features
    if rng.random() < 0.3:
        task.tau_load = 0
    if rng.random() < 0.3:
        g.waitable = [False] * g.n_nodes
    if rng.random() < 0.25 and task.villages:
        # Make one village also a shelter with a late AN acceptance!
        v0 = task.villages[0]
        if v0 not in task.shelters:
            task.shelters.append(v0)
        lo = rng.randint(4, max(4, g.H - 4))
        g.AN[v0] = [(lo, g.H)]
    if rng.random() < 0.25:
        # Add t=0 un-delayable block to an existing corridor edge
        for e in range(g.n_edges):
            if g.corridor_of_edge[e] is not None and g.B[e]:
                g.B[e] = normalize_ivs([(0, 2)] + g.B[e], 0, g.H)
                break
    return g, task


def run_verification(n_total: int = 2400, seed: int = 20261129, n_certs: int = 300) -> dict:
    rng = random.Random(seed)
    n_a = n_total // 4
    n_b = n_total // 4
    n_c = n_total // 4
    n_d = n_total - (n_a + n_b + n_c)

    regimes = (
        [("A_permanent", gen_permanent_graph)] * n_a
        + [("B_reopening", gen_reopening_graph)] * n_b
        + [("C_2corridor_synergy", gen_2corridor_synergy_graph)] * n_c
        + [("D_adversarial", gen_adversarial_graph)] * n_d
    )

    t0 = time.perf_counter()
    disagreements: list[dict] = []
    counts = {
        "total_graphs": 0,
        "total_village_queries": 0,
        "by_regime": {},
        "p3_prefix_tested": 0,
        "p3_general_tested": 0,
        "p2_exact_tested": 0,
        "p2_discrete_tested": 0,
        "p1_discrete_tested": 0,
        "synergy_2corridor_villages_found": 0,
        "multi_point_pareto_2d_found": 0,
        "certs_verified": 0,
        "certs_failed": 0,
        "mutants_tested": 0,
        "mutants_caught": 0,
    }
    disc_grid = (2, 5, 10)
    certs_done = 0

    for idx, (rname, gen_fn) in enumerate(regimes):
        g, task = gen_fn(rng)
        counts["total_graphs"] += 1
        counts["by_regime"][rname] = counts["by_regime"].get(rname, 0) + 1

        # 1. Brute-force Oracle ground truth for every village (k=2)
        oracle_base = {}
        oracle_pareto = {}
        for v in task.villages:
            counts["total_village_queries"] += 1
            oracle_base[v] = brute_round_trip_vdep_set(
                g, task.depot, task.depot_ready_t, v, task.tau_load, set(task.shelters)
            )
            oracle_pareto[v] = brute_pareto_unlock_profiles(g, task, v, k=2)
            # Track non-submodular 2-corridor synergies & multi-point 2D Pareto frontiers
            for S, pts in oracle_pareto[v].items():
                if len(S) == 2:
                    if (S[0],) not in oracle_pareto[v] and (S[1],) not in oracle_pareto[v]:
                        counts["synergy_2corridor_villages_found"] += 1
                    if len(pts) >= 2:
                        counts["multi_point_pareto_2d_found"] += 1

        # 2. Test P3-General on EVERY graph
        hg_p3g = solve_p3_parametric(g, task, k=2, force_general=True)
        counts["p3_general_tested"] += 1
        for v in task.villages:
            got_base = {t for a, b in hg_p3g.baseline_vdep[v] for t in range(a, b + 1)}
            if got_base != oracle_base[v]:
                disagreements.append({
                    "graph_idx": idx, "regime": rname, "solver": "P3_general_base", "village": v,
                    "oracle": sorted(oracle_base[v]), "got": sorted(got_base),
                })
            if hg_p3g.pareto_unlock_by_village[v] != oracle_pareto[v]:
                disagreements.append({
                    "graph_idx": idx, "regime": rname, "solver": "P3_general_pareto", "village": v,
                    "oracle": oracle_pareto[v], "got": hg_p3g.pareto_unlock_by_village[v],
                })

        # 3. Test P3-Prefix whenever permanent-blocking preconditions hold
        hg_p3a = solve_p3_parametric(g, task, k=2, force_general=False)
        if hg_p3a.method == "P3_prefix":
            counts["p3_prefix_tested"] += 1
            for v in task.villages:
                got_base = {t for a, b in hg_p3a.baseline_vdep[v] for t in range(a, b + 1)}
                if got_base != oracle_base[v]:
                    disagreements.append({
                        "graph_idx": idx, "regime": rname, "solver": "P3_prefix_base", "village": v,
                        "oracle": sorted(oracle_base[v]), "got": sorted(got_base),
                    })
                if hg_p3a.pareto_unlock_by_village[v] != oracle_pareto[v]:
                    disagreements.append({
                        "graph_idx": idx, "regime": rname, "solver": "P3_prefix_pareto", "village": v,
                        "oracle": oracle_pareto[v], "got": hg_p3a.pareto_unlock_by_village[v],
                    })

        # 4. Test P2-Exact on EVERY graph
        hg_p2e = solve_p2_incremental(g, task, k=2, mode="exact")
        counts["p2_exact_tested"] += 1
        for v in task.villages:
            if hg_p2e.pareto_unlock_by_village[v] != oracle_pareto[v]:
                disagreements.append({
                    "graph_idx": idx, "regime": rname, "solver": "P2_exact_pareto", "village": v,
                    "oracle": oracle_pareto[v], "got": hg_p2e.pareto_unlock_by_village[v],
                })

        # 5. Test P1-Discrete & P2-Discrete against each other AND against exact discrete-grid oracle
        if idx % 3 == 0:
            hg_p1d = solve_p1_discrete(g, task, k=2, discrete_delays=disc_grid)
            hg_p2d = solve_p2_incremental(g, task, k=2, mode="discrete", discrete_delays=disc_grid)
            counts["p1_discrete_tested"] += 1
            counts["p2_discrete_tested"] += 1
            for v in task.villages:
                if hg_p1d.pareto_unlock_by_village[v] != hg_p2d.pareto_unlock_by_village[v]:
                    disagreements.append({
                        "graph_idx": idx, "regime": rname, "solver": "P1_vs_P2_discrete", "village": v,
                        "p1": hg_p1d.pareto_unlock_by_village[v], "p2": hg_p2d.pareto_unlock_by_village[v],
                    })
                # Also cross-check P1-Discrete against brute-force oracle evaluated on disc_grid!
                for S, pts in hg_p1d.pareto_unlock_by_village[v].items():
                    if not S:
                        continue
                    for d_tup in pts:
                        holds = dict(zip(S, d_tup))
                        # Must be feasible in brute-force oracle
                        if not brute_round_trip_vdep_set(
                            g.apply_defense(holds), task.depot, task.depot_ready_t, v, task.tau_load, set(task.shelters)
                        ):
                            disagreements.append({
                                "graph_idx": idx, "regime": rname, "solver": "P1_discrete_soundness",
                                "village": v, "holds": holds,
                            })

        # 6. Build and independently verify certificates + mutants via verify_coupled_certificate.py
        if certs_done < n_certs:
            for v in task.villages:
                if certs_done >= n_certs:
                    break
                pmap = hg_p3g.pareto_unlock_by_village[v]
                # Prefer 2-corridor unlocks when available, else 1-corridor unlocks
                cands = [(S, pts[0]) for S, pts in pmap.items() if len(S) == 2]
                if not cands:
                    cands = [(S, pts[0]) for S, pts in pmap.items() if len(S) == 1]
                if not cands:
                    continue
                S, d_tup = cands[0]
                holds = dict(zip(S, d_tup))
                cert = build_coupled_certificate(
                    g, task, v, holds, event="synthetic", snapshot=f"{rname}_{idx}",
                    is_exact_minimal_delta=True,
                )
                ok, msgs = VCC.verify_certificate(cert, check_minimality=True)
                certs_done += 1
                if ok:
                    counts["certs_verified"] += 1
                else:
                    counts["certs_failed"] += 1
                    disagreements.append({
                        "graph_idx": idx, "regime": rname, "solver": "certificate_verify",
                        "village": v, "holds": holds, "msgs": msgs,
                    })
                # Test 3 adversarial mutants on every 10th certificate
                if certs_done % 10 == 0:
                    # Mutant 1: reduce a hold by 1s (should FAIL!)
                    m1 = copy.deepcopy(cert)
                    first_k = next(iter(m1["defense_claim"]["corridor_holds"]))
                    m1["defense_claim"]["corridor_holds"][first_k] -= 1
                    counts["mutants_tested"] += 1
                    if not VCC.verify_certificate(m1, check_minimality=True)[0]:
                        counts["mutants_caught"] += 1
                    # Mutant 2: inflate a hold by +1s while still claiming is_exact_minimal_delta=True (should FAIL!)
                    m2 = copy.deepcopy(cert)
                    m2["defense_claim"]["corridor_holds"][first_k] += 1
                    counts["mutants_tested"] += 1
                    if not VCC.verify_certificate(m2, check_minimality=True)[0]:
                        counts["mutants_caught"] += 1
                    # Mutant 3: lie that baseline was feasible (should FAIL!)
                    m3 = copy.deepcopy(cert)
                    m3["baseline_claim"]["feasible"] = True
                    m3["baseline_claim"]["expires_at_T0"] = 0
                    counts["mutants_tested"] += 1
                    if not VCC.verify_certificate(m3, check_minimality=True)[0]:
                        counts["mutants_caught"] += 1

        if disagreements:
            # Stop early on first disagreement during debugging or record up to 10
            if len(disagreements) >= 10:
                break

        if (idx + 1) % 400 == 0:
            print(
                f"Progress {idx + 1}/{len(regimes)}: disagreements={len(disagreements)}, "
                f"p3_prefix={counts['p3_prefix_tested']}, synergies={counts['synergy_2corridor_villages_found']}, "
                f"certs={counts['certs_verified']}/{certs_done}, elapsed={time.perf_counter() - t0:.1f}s",
                flush=True,
            )

    elapsed = time.perf_counter() - t0
    report = {
        "seed": seed,
        "elapsed_s": round(elapsed, 2),
        "disagreements_count": len(disagreements),
        "counts": counts,
        "sample_disagreements": disagreements[:5],
    }
    return report


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--n-total", type=int, default=2400)
    ap.add_argument("--seed", type=int, default=20261129)
    ap.add_argument("--n-certs", type=int, default=300)
    ap.add_argument("--out", type=str, default=str(ROOT / "results/oracle_verification.json"))
    args = ap.parse_args()

    rep = run_verification(n_total=args.n_total, seed=args.seed, n_certs=args.n_certs)
    out_p = Path(args.out)
    out_p.parent.mkdir(parents=True, exist_ok=True)
    out_p.write_text(json.dumps(rep, indent=2), encoding="utf-8")
    print(json.dumps(rep, indent=2))
    return 0 if rep["disagreements_count"] == 0 and rep["counts"]["certs_failed"] == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
