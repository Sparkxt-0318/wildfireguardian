"""Experiment I, Parts 3 & 4:
  - Part 3: 10,000-Graph Property-Based Adversarial Differential Fuzzing (5 regimes x 2,000 graphs)
  - Part 4: Empirical Complexity & Scaling Law Benchmark (1k to 100k edges + Real Uiseong & Camp Fire)

Outputs:
  - results/exp1_fuzz_10k.json
  - results/exp1_scaling_laws.json
"""
from __future__ import annotations

import argparse
from concurrent.futures import ProcessPoolExecutor
import gc
import json
import math
import os
import random
import statistics
import sys
import time
import tracemalloc
from pathlib import Path

os.environ["OMP_NUM_THREADS"] = "1"
os.environ["OPENBLAS_NUM_THREADS"] = "1"
os.environ["MKL_NUM_THREADS"] = "1"

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import numpy as np

from src.abort_safety import (
    EscapeOracle,
    analyze_trip_abort_safety,
    build_conservative_escape_graph,
    build_hold_collapse_graph,
    build_post_shock_accel_graph,
    build_surprise_block_graph,
)
from src.certificate import build_coupled_certificate
from src.corridors import build_corridors_g3_reach_aware
from src.data_loader import DWELL_SHELTER_S, load_camp_fire_snapshot, load_uiseong_andong_snapshot
from src.diagnosis import (
    CAUSE_CONGESTION_ONLY,
    CAUSE_FIRE_HOLDABLE,
    CAUSE_JOINT_FIRE_AND_CONGESTION,
    CAUSE_UNHOLDABLE_CUTOFF,
    OPEN_TIER0,
    diagnose_villages,
)
from src.fleet import CREW_REACH_BUFFER_S, compute_crew_reachability
from src.model import INF_TIME, CorridorInfo, DynamicGraph, RoundTripTask, contains_iv, normalize_ivs
from src.oracle import _BruteEnv, brute_inbound_can_complete, brute_pareto_unlock_profiles, brute_round_trip_vdep_set
from src.robust_envelope import compute_crew_node_arrivals
from src.solvers import (
    eval_round_trip_all_villages,
    reconstruct_round_trip_witness,
    solve_p2_incremental,
    solve_p3_general,
    solve_p3_parametric,
    solve_p3_prefix,
)
from src.traffic_contraflow import (
    apply_police_contraflow,
    build_clear_graph,
    build_congested_graph,
    build_police_corridors,
    estimate_civilian_edge_loads,
)
import verify_coupled_certificate as VCC


# =============================================================================
# PART 3: 10,000-Graph Property-Based Adversarial Differential Fuzzing
# =============================================================================

def _expand_ivs(ivs: list[tuple[int, int]]) -> set[int]:
    out: set[int] = set()
    for a, b in ivs:
        out.update(range(a, b + 1))
    return out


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


def _check_pareto_minimality_invariant(
    g: DynamicGraph,
    task: RoundTripTask,
    v: int,
    pmap: dict[tuple[int, ...], list[tuple[int, ...]]],
    shelters: set[int],
) -> tuple[bool, str]:
    """Verify strict Pareto minimality & 1-second tightness of every unlock profile in pmap."""
    if () in pmap:
        if list(pmap.keys()) != [()] or pmap[()] != [()]:
            return False, f"Baseline feasible village {v} has non-empty non-trivial profiles: {pmap}"
        return True, "ok"
    # Check no point is dominated by any other point in same or subset corridor tuple
    items = [(S, pt) for S, pts in pmap.items() for pt in pts]
    for i, (S1, p1) in enumerate(items):
        if any(d <= 0 for d in p1):
            return False, f"Non-positive hold in profile {S1}:{p1}"
        # Soundness: applying holds unlocks v
        h1 = {S1[idx]: p1[idx] for idx in range(len(S1))}
        if not brute_round_trip_vdep_set(g.apply_defense(h1), task.depot, task.depot_ready_t, v, task.tau_load, shelters):
            return False, f"Soundness violation: profile {h1} does NOT unlock v={v}"
        # 1-second minimality: reducing any single coordinate by 1s fails
        for idx in range(len(S1)):
            h_red = dict(h1)
            if h_red[S1[idx]] == 1:
                del h_red[S1[idx]]
            else:
                h_red[S1[idx]] -= 1
            if brute_round_trip_vdep_set(g.apply_defense(h_red), task.depot, task.depot_ready_t, v, task.tau_load, shelters):
                return False, f"1s minimality violation: reducing {S1[idx]} in {h1} still unlocks v={v}"
        # Strict non-dominance across profiles
        m1 = dict(zip(S1, p1))
        for j, (S2, p2) in enumerate(items):
            if i == j:
                continue
            if set(S2).issubset(m1):
                if all(p2[k] <= m1[S2[k]] for k in range(len(S2))):
                    return False, f"Dominance violation: {S2}:{p2} dominates {S1}:{p1}"
    return True, "ok"


def _gen_r1_cycles_zero_dur(rng: random.Random) -> tuple[DynamicGraph, RoundTripTask]:
    """R1: Permanent blocking + explicit directed cycles + true zero-duration edges (D[e] == 0)."""
    n = rng.randint(5, 8)
    H = rng.randint(12, 20)
    tail, head, D = [], [], []
    edge_pairs: set[tuple[int, int]] = set()
    # Explicitly inject a directed cycle (potentially zero-duration!)
    cyc_len = rng.randint(2, min(4, n - 1))
    cyc_nodes = rng.sample(range(n), cyc_len)
    for idx in range(cyc_len):
        u = cyc_nodes[idx]
        w = cyc_nodes[(idx + 1) % cyc_len]
        edge_pairs.add((u, w))
        tail.append(u); head.append(w)
        D.append(0 if rng.random() < 0.55 else rng.randint(1, 2))
    # Additional random directed edges (including zero-duration edges!)
    for u in range(n):
        deg = rng.randint(2, min(4, n - 1))
        for w in rng.sample([x for x in range(n) if x != u], deg):
            if (u, w) in edge_pairs:
                continue
            edge_pairs.add((u, w))
            tail.append(u); head.append(w)
            D.append(0 if rng.random() < 0.25 else rng.randint(1, 3))
    E = len(tail)
    forb = {(i, j) for i in range(E) for j in range(E) if head[i] == tail[j] and rng.random() < 0.15}
    B = []
    for e in range(E):
        r = rng.random()
        if r < 0.50:
            B.append([(rng.randint(1, max(1, H - 2)), H)])
        elif r < 0.58:
            B.append([(0, H)])
        else:
            B.append([])
    depot = 0
    shelters = sorted(rng.sample(range(1, n), rng.randint(1, 2)))
    rem = [x for x in range(1, n) if x not in shelters]
    villages = sorted(rng.sample(rem, min(len(rem), rng.randint(1, 2))))
    waitable = [x in villages or x in shelters or (x == depot and rng.random() < 0.5) for x in range(n)]
    VBlock = [[] for _ in range(n)]
    W = [[] for _ in range(n)]
    for v in villages:
        if rng.random() < 0.35:
            vb = rng.randint(3, H)
            VBlock[v] = [(vb, H)]
            W[v] = [(max(vb - 1, 0), H)]
    sh_set = set(shelters)
    A = [[(0, rng.randint(max(5, H - 5), H))] if head[e] in sh_set else [] for e in range(E)]
    c_of_e, corrs = _make_corridors(E, rng.randint(2, 4), B, rng)
    g = DynamicGraph(
        H=H, n_nodes=n, tail=tail, head=head, D=D, waitable=waitable,
        forbidden=forb, B=B, W=W, VBlock=VBlock, A=A,
        corridor_of_edge=c_of_e, corridors=corrs,
    )
    task = RoundTripTask(depot=depot, villages=villages, tau_load=rng.randint(0, 2), depot_ready_t=rng.randint(0, 2), shelters=shelters)
    return g, task


def _gen_r2_reopenings_late_shelters(rng: random.Random) -> tuple[DynamicGraph, RoundTripTask]:
    """R2: Multiple road reopenings (2-3 blocking intervals) + late-opening shelters + mixed waiting."""
    n = rng.randint(5, 7)
    H = rng.randint(14, 20)
    tail, head, D = [], [], []
    for u in range(n):
        deg = rng.randint(2, min(4, n - 1))
        for w in rng.sample([x for x in range(n) if x != u], deg):
            tail.append(u); head.append(w); D.append(rng.randint(1, 3))
    E = len(tail)
    forb = {(i, j) for i in range(E) for j in range(E) if head[i] == tail[j] and rng.random() < 0.18}
    B = []
    for e in range(E):
        r = rng.random()
        if r < 0.30:
            a = rng.randint(0, max(1, H - 5))
            B.append([(a, min(H, a + rng.randint(1, 5)))])
        elif r < 0.65:
            a1 = rng.randint(0, max(1, H // 4))
            b1 = min(H - 4, a1 + rng.randint(1, 3))
            a2 = rng.randint(b1 + 2, max(b1 + 2, H - 2))
            b2 = min(H, a2 + rng.randint(1, 4))
            ivs = [(a1, b1), (a2, b2)]
            if b2 + 3 <= H and rng.random() < 0.35:
                ivs.append((b2 + 2, H))
            B.append(normalize_ivs(ivs, 0, H))
        else:
            B.append([])
    depot = 0
    shelters = sorted(rng.sample(range(1, n), rng.randint(1, 2)))
    rem = [x for x in range(1, n) if x not in shelters]
    villages = sorted(rng.sample(rem, min(len(rem), rng.randint(1, 2))))
    waitable = [rng.random() < 0.60 for _ in range(n)]
    W = [[] for _ in range(n)]
    VBlock = [[] for _ in range(n)]
    for u in range(n):
        if waitable[u] and rng.random() < 0.45:
            a = rng.randint(0, H - 2)
            W[u] = [(a, min(H, a + rng.randint(1, 4)))]
        if u != depot and rng.random() < 0.35:
            a = rng.randint(1, H - 2)
            VBlock[u] = [(a, min(H, a + rng.randint(1, 4)))]
    sh_set = set(shelters)
    A = []
    for e in range(E):
        if head[e] in sh_set:
            if rng.random() < 0.55:
                lo = rng.randint(3, max(3, H // 2))
                hi = rng.randint(lo, H)
                A.append([(lo, hi)])
            else:
                A.append([(0, rng.randint(max(5, H - 5), H))])
        else:
            A.append([])
    c_of_e, corrs = _make_corridors(E, rng.randint(2, 4), B, rng)
    g = DynamicGraph(
        H=H, n_nodes=n, tail=tail, head=head, D=D, waitable=waitable,
        forbidden=forb, B=B, W=W, VBlock=VBlock, A=A,
        corridor_of_edge=c_of_e, corridors=corrs,
    )
    task = RoundTripTask(depot=depot, villages=villages, tau_load=rng.randint(0, 2), depot_ready_t=rng.randint(0, 2), shelters=shelters)
    return g, task


def _gen_r3_synergy_forbidden(rng: random.Random) -> tuple[DynamicGraph, RoundTripTask]:
    """R3: Forced 2-corridor non-submodular bottlenecks + dense forbidden turns (25%)."""
    H = rng.randint(16, 26)
    n = 7  # 0:depot, 1:hub1, 2:v1, 3:v2, 4:hub2, 5:alt, 6:shelter
    tail, head, D, B, c_of_e = [], [], [], [], []

    def add_e(u, v, d, b_ivs, cid):
        tail.append(u); head.append(v); D.append(d); B.append(b_ivs); c_of_e.append(cid)
        return len(tail) - 1

    b0 = rng.randint(1, 4)
    b1 = rng.randint(4, 10)
    add_e(0, 1, rng.randint(1, 3), [(b0, H)], 0)
    add_e(1, 2, rng.randint(1, 2), [], None)
    add_e(1, 3, rng.randint(1, 2), [], None)
    add_e(2, 4, rng.randint(1, 2), [(b1, H)], 1)
    add_e(3, 4, rng.randint(1, 2), [(b1, H)], 1)
    add_e(4, 6, rng.randint(1, 2), [], None)
    # Trade-off bypass paths to create multi-point 2D Pareto frontiers & dense turn interactions
    if rng.random() < 0.75:
        add_e(0, 5, rng.randint(2, 4), [(rng.randint(1, 5), H)], 0)
        add_e(5, 2, rng.randint(1, 2), [(rng.randint(3, 9), H)], 1)
        add_e(5, 1, rng.randint(1, 2), [], None)
    if rng.random() < 0.65:
        add_e(2, 5, rng.randint(1, 2), [], None)
        add_e(5, 6, rng.randint(2, 4), [(rng.randint(5, 12), H)], 2)
        add_e(3, 6, rng.randint(2, 5), [(rng.randint(4, 10), H)], 2)
    if rng.random() < 0.50:
        add_e(4, 5, rng.randint(1, 2), [(rng.randint(4, 10), H)], 0)

    E = len(tail)
    forb = {(i, j) for i in range(E) for j in range(E) if head[i] == tail[j] and rng.random() < 0.25}
    A = [[(0, H)] if head[e] == 6 else [] for e in range(E)]
    cid_edges: dict[int, list[int]] = {}
    for e, c in enumerate(c_of_e):
        if c is not None:
            cid_edges.setdefault(c, []).append(e)
    corrs = {}
    for c, elist in cid_edges.items():
        onsets = [a for e in elist for a, _ in B[e] if a > 0]
        corrs[c] = CorridorInfo(c, f"C{c}", elist, len(elist), 100.0 * len(elist),
                                min(onsets) if onsets else None, max(onsets) if onsets else None, defendable=bool(onsets))
    g = DynamicGraph(
        H=H, n_nodes=n, tail=tail, head=head, D=D, waitable=[True] * n,
        forbidden=forb, B=B, A=A, corridor_of_edge=c_of_e, corridors=corrs,
    )
    task = RoundTripTask(depot=0, villages=[2, 3], tau_load=rng.randint(1, 3), depot_ready_t=rng.randint(0, 2), shelters=[6])
    return g, task


def _gen_r4_coupled_cong_police_forest(rng: random.Random) -> tuple[DynamicGraph, dict[int, float], RoundTripTask]:
    """R4: Coupled congestion + Police contraflow + Forest Service holds (cross-agency synergy fuzzing)."""
    n = 7  # 0:depot, 1:jct1, 2:jct2, 3:v1, 4:v2, 5:v3, 6:shelter
    H = rng.randint(24, 36)
    tail, head, D, B, lm, ecls, enms, rev, c_of_e = [], [], [], [], [], [], [], [], []

    def add_bi(u, v, d, b_s, cls, nm, cid=None):
        e1 = len(tail)
        tail.append(u); head.append(v); D.append(d)
        B.append([(b_s, H)] if b_s is not None else [])
        lm.append(float(d * 100)); ecls.append(cls); enms.append(nm); c_of_e.append(cid)
        e2 = len(tail)
        tail.append(v); head.append(u); D.append(d)
        B.append([(b_s, H)] if b_s is not None else [])
        lm.append(float(d * 100)); ecls.append(cls); enms.append(nm); c_of_e.append(cid)
        rev.extend([e2, e1])

    add_bi(0, 1, rng.randint(2, 4), rng.choice([None, rng.randint(3, 12)]), "secondary", "Arterial_A", 0)
    add_bi(1, 2, rng.randint(2, 5), rng.choice([None, rng.randint(4, 14)]), "tertiary", "Ridge_B", 1)
    add_bi(2, 6, rng.randint(2, 4), rng.choice([None, rng.randint(8, 22)]), "secondary", "Exit_C", 2)
    add_bi(1, 3, rng.randint(1, 3), rng.choice([None, rng.randint(4, 16)]), "tertiary", "Spur_3", 3)
    add_bi(2, 4, rng.randint(1, 3), rng.choice([None, rng.randint(4, 16)]), "tertiary", "Spur_4", 3)
    add_bi(3, 5, rng.randint(1, 3), rng.choice([None, 0, rng.randint(3, 14)]), "residential", "Lane_5", 1)
    if rng.random() < 0.6:
        add_bi(4, 6, rng.randint(2, 5), rng.choice([None, rng.randint(5, 18)]), "tertiary", "Bypass_4", 2)

    E = len(tail)
    A = [[(0, H - 1)] if head[e] == 6 else [] for e in range(E)]
    VBlock = [[] for _ in range(n)]
    for v in (3, 4, 5):
        r = rng.random()
        if r < 0.12:
            VBlock[v] = [(0, H)]  # burning at t=0
        elif r < 0.45:
            VBlock[v] = [(rng.randint(4, H - 2), H)]
    cid_edges: dict[int, list[int]] = {}
    for e, c in enumerate(c_of_e):
        if c is not None and B[e]:
            cid_edges.setdefault(c, []).append(e)
        else:
            c_of_e[e] = None
    corrs = {}
    for c, elist in cid_edges.items():
        onsets = [a for e in elist for a, _ in B[e] if a > 0]
        corrs[c] = CorridorInfo(c, f"C{c}", elist, len(elist), 100.0 * len(elist),
                                min(onsets) if onsets else None, max(onsets) if onsets else None, defendable=bool(onsets))
    g_free = DynamicGraph(
        H=H, n_nodes=n, tail=tail, head=head, D=D, waitable=[True] * n,
        B=B, VBlock=VBlock, A=A, length_m=lm, reverse_edge=rev,
        corridor_of_edge=c_of_e, corridors=corrs, edge_classes=ecls, edge_names=enms,
    )
    vpop = {v: rng.choice([400.0, 1200.0, 2200.0]) for v in (3, 4, 5)}
    task = RoundTripTask(depot=0, villages=[3, 4, 5], tau_load=rng.randint(1, 3), depot_ready_t=0, shelters=[6])
    return g_free, vpop, task


def _brute_can_escape_from_state(env: _BruteEnv, u: int, t: int, shelters: set[int], last_edge: int | None) -> bool:
    """Pure exhaustive BFS checking whether `(u, t, last_edge)` can reach any shelter on `env.g`."""
    g = env.g
    H = env.H
    if t < 0 or t > H or t in env.VB[u]:
        return False
    if u in shelters:
        if t in env.AN.get(u, ()) or any(t in env.A[inc_e] for inc_e in g.inc[u]):
            return True
    from collections import deque
    start = (u, last_edge, t, False)
    visited = {start}
    q = deque([start])
    while q:
        cur, le, tc, adm = q.popleft()
        if adm and cur in shelters and tc in env.A[le]:
            return True
        for j in g.out[cur]:
            if le is not None and (le, j) in g.forbidden:
                continue
            nt = tc + g.D[j]
            if nt <= H and tc not in env.B[j] and nt not in env.VB[g.head[j]]:
                nxt = (g.head[j], j, nt, True)
                if nxt not in visited:
                    visited.add(nxt)
                    q.append(nxt)
    return False


def _gen_r5_pnr_boundaries_shocks(rng: random.Random) -> tuple[DynamicGraph, RoundTripTask, dict[int, int]]:
    """R5: Tight 1-second PNR boundaries (immediate, outbound, v_arr, mid-loading, load_end-1, full_abort_safe)
    + hold collapse + acceleration shocks."""
    H = 60
    n = 6  # 0:depot, 1:jct1, 2:jct2, 3:village, 4:escape_mid, 5:shelter
    tail, head, D, B, c_of_e = [], [], [], [], []

    def add_e(u, v, d, b_s, cid=None):
        tail.append(u); head.append(v); D.append(d)
        B.append([(b_s, H)] if b_s is not None else [])
        c_of_e.append(cid)
        return len(tail) - 1

    # Outbound: 0 -> 1 -> 2 -> 3
    d01 = rng.randint(2, 5)
    d12 = rng.randint(2, 5)
    d23 = rng.randint(2, 5)
    tau = rng.randint(3, 8)
    t_arr1 = d01
    t_arr2 = d01 + d12
    t_arrv = t_arr2 + d23
    t_load_end = t_arrv + tau

    # Engineer exact PNR regime tightly around 1-second boundaries!
    regime = rng.randrange(6)
    # 0: immediate_exposure, 1: outbound@0, 2: outbound@1/2, 3: loading@v_arr, 4: loading@(load_end-1), 5: full_abort_safe@load_end
    if regime == 0:
        b_esc0, b_esc1, b_esc2, b_escv = 0, 0, 0, 0
    elif regime == 1:
        b_esc0 = rng.randint(1, 20)
        b_esc1 = max(1, t_arr1)          # blocked right at t_arr1 -> PNR at depot!
        b_esc2 = max(1, t_arr2)
        b_escv = max(1, t_arrv)
    elif regime == 2:
        b_esc0 = 30
        b_esc1 = t_arr1 + rng.randint(1, 5)
        b_esc2 = t_arr2                  # blocked right at t_arr2 -> PNR at jct1!
        b_escv = max(1, t_arrv - 1)
    elif regime == 3:
        b_esc0, b_esc1, b_esc2 = 40, 40, 40
        b_escv = t_arrv + 1              # escapable at t_arrv, NOT at t_arrv + 1 -> exact loading@v_arr!
    elif regime == 4:
        b_esc0, b_esc1, b_esc2 = 45, 45, 45
        b_escv = t_load_end              # escapable at load_end - 1, NOT at load_end -> exact 1s boundary!
    else:
        b_esc0, b_esc1, b_esc2 = 55, 55, 55
        # Half tight full_abort_safe right above load_end, half wide enough to pass g_env (2x + early_shift) for shock fuzzing!
        b_escv = (t_load_end + rng.randint(1, 6)) if rng.random() < 0.5 else min(H - 1, 2 * t_load_end + 8)

    add_e(0, 1, d01, None, None)
    add_e(1, 2, d12, None, None)
    add_e(2, 3, d23, None, None)
    # Escape edges to shelter 5 (via 4 or direct)
    add_e(0, 5, 2, b_esc0 if b_esc0 > 0 else 0, None)
    add_e(1, 5, 2, b_esc1 if b_esc1 > 0 else 0, None)
    add_e(2, 5, 2, b_esc2 if b_esc2 > 0 else 0, None)
    # Primary inbound edge from village 3 -> 4 -> 5 guarded by Corridor 0!
    b_in_hold = max(1, min(t_load_end - rng.randint(0, 3), b_escv))
    add_e(3, 4, 2, b_in_hold, 0)
    add_e(4, 5, 2, None, None)
    # Optional direct unheld village escape edge 3 -> 5
    if b_escv > 0:
        add_e(3, 5, 3, b_escv, None)
    # Optional forbidden turn on outbound -> escape
    forb = set()
    if rng.random() < 0.25:
        forb.add((0, 4))  # edge 0 (0->1) -> edge 4 (1->5) forbidden!

    E = len(tail)
    A = [[(0, H - 1)] if head[e] == 5 else [] for e in range(E)]
    corrs = {
        0: CorridorInfo(0, "C0", [6], 1, 200.0, b_in_hold, b_in_hold, defendable=(b_in_hold > 0)),
    }
    g = DynamicGraph(
        H=H, n_nodes=n, tail=tail, head=head, D=D, waitable=[True] * n,
        forbidden=forb, B=B, A=A, corridor_of_edge=c_of_e, corridors=corrs,
        node_xy=[(float(i * 100), 0.0) for i in range(n)],
        edge_names=[f"e{i}" for i in range(E)],
        reverse_edge=[None] * E,
    )
    holds = {0: max(1, t_load_end - b_in_hold + 2)} if (b_in_hold > 0 and b_in_hold <= t_load_end) else {}
    task = RoundTripTask(depot=0, villages=[3], tau_load=tau, depot_ready_t=0, shelters=[5])
    return g, task, holds


def _fuzz_chunk_worker(args: tuple[str, int, int, int]) -> dict:
    regime, start_idx, count, base_seed = args
    t0 = time.perf_counter()
    disagreements = 0
    invariant_failures = 0
    first_error: str | None = None
    extra_counts = {
        "villages_checked": 0,
        "pareto_profiles_checked": 0,
        "certs_verified": 0,
        "synergy_2corr_found": 0,
        "cross_agency_joint_found": 0,
        "zero_dur_edges_tested": 0,
        "shock_worlds_checked": 0,
        "pnr_phases": {},
        "diag_causes": {},
    }

    for offset in range(count):
        gi = start_idx + offset
        rng = random.Random(base_seed + gi * 7919)

        if regime == "R1":
            g, task = _gen_r1_cycles_zero_dur(rng)
            extra_counts["zero_dur_edges_tested"] += sum(1 for d in g.D if d == 0)
            sh_set = set(task.shelters)
            # Determinism + Prefix vs General vs P2 vs Oracle
            rt = eval_round_trip_all_villages(g, task)
            hg_p = solve_p3_prefix(g, task, k=2)
            hg_p2 = solve_p3_prefix(g, task, k=2)
            hg_g = solve_p3_general(g, task, k=2)
            hg_inc = solve_p2_incremental(g, task, k=2, mode="exact")
            if hg_p.pareto_unlock_by_village != hg_p2.pareto_unlock_by_village:
                invariant_failures += 1
                first_error = first_error or f"R1#{gi}: determinism mismatch"
            for v in task.villages:
                extra_counts["villages_checked"] += 1
                b_set = brute_round_trip_vdep_set(g, task.depot, task.depot_ready_t, v, task.tau_load, sh_set)
                if _expand_ivs(rt[v]) != b_set:
                    disagreements += 1
                    first_error = first_error or f"R1#{gi} v={v}: baseline rt mismatch"
                b_par = brute_pareto_unlock_profiles(g, task, v, k=2)
                if hg_p.pareto_unlock_by_village[v] != b_par or hg_g.pareto_unlock_by_village[v] != b_par or hg_inc.pareto_unlock_by_village[v] != b_par:
                    disagreements += 1
                    first_error = first_error or f"R1#{gi} v={v}: Pareto mismatch P3p={hg_p.pareto_unlock_by_village[v]} P3g={hg_g.pareto_unlock_by_village[v]} P2={hg_inc.pareto_unlock_by_village[v]} brute={b_par}"
                ok_inv, msg_inv = _check_pareto_minimality_invariant(g, task, v, hg_p.pareto_unlock_by_village[v], sh_set)
                if not ok_inv:
                    invariant_failures += 1
                    first_error = first_error or f"R1#{gi}: {msg_inv}"
                extra_counts["pareto_profiles_checked"] += sum(len(pts) for pts in b_par.values())
                # Monotonicity probe: +1 hold never shrinks feasible vdep set
                cids = g.defendable_corridor_ids()
                if cids:
                    c0 = cids[0]
                    s_base = _expand_ivs(rt[v])
                    s_held = _expand_ivs(eval_round_trip_all_villages(g.apply_defense({c0: 2}), task)[v])
                    if not s_base.issubset(s_held):
                        invariant_failures += 1
                        first_error = first_error or f"R1#{gi} v={v}: monotonicity violated"

        elif regime == "R2":
            g, task = _gen_r2_reopenings_late_shelters(rng)
            sh_set = set(task.shelters)
            rt = eval_round_trip_all_villages(g, task)
            hg_g = solve_p3_general(g, task, k=2)
            hg_g2 = solve_p3_general(g, task, k=2)
            hg_inc = solve_p2_incremental(g, task, k=2, mode="exact")
            if hg_g.pareto_unlock_by_village != hg_g2.pareto_unlock_by_village:
                invariant_failures += 1
                first_error = first_error or f"R2#{gi}: determinism mismatch"
            for v in task.villages:
                extra_counts["villages_checked"] += 1
                b_set = brute_round_trip_vdep_set(g, task.depot, task.depot_ready_t, v, task.tau_load, sh_set)
                if _expand_ivs(rt[v]) != b_set:
                    disagreements += 1
                    first_error = first_error or f"R2#{gi} v={v}: baseline rt mismatch"
                b_par = brute_pareto_unlock_profiles(g, task, v, k=2)
                if hg_g.pareto_unlock_by_village[v] != b_par or hg_inc.pareto_unlock_by_village[v] != b_par:
                    disagreements += 1
                    first_error = first_error or f"R2#{gi} v={v}: Pareto mismatch P3g={hg_g.pareto_unlock_by_village[v]} P2={hg_inc.pareto_unlock_by_village[v]} brute={b_par}"
                ok_inv, msg_inv = _check_pareto_minimality_invariant(g, task, v, hg_g.pareto_unlock_by_village[v], sh_set)
                if not ok_inv:
                    invariant_failures += 1
                    first_error = first_error or f"R2#{gi}: {msg_inv}"
                extra_counts["pareto_profiles_checked"] += sum(len(pts) for pts in b_par.values())
                # Also verify monotonicity on random corridor
                cids = g.defendable_corridor_ids()
                if cids:
                    c0 = cids[0]
                    if not b_set.issubset(_expand_ivs(eval_round_trip_all_villages(g.apply_defense({c0: 3}), task)[v])):
                        invariant_failures += 1
                        first_error = first_error or f"R2#{gi} v={v}: monotonicity violated"

        elif regime == "R3":
            g, task = _gen_r3_synergy_forbidden(rng)
            sh_set = set(task.shelters)
            hg_p = solve_p3_prefix(g, task, k=2)
            hg_g = solve_p3_general(g, task, k=2)
            for v in task.villages:
                extra_counts["villages_checked"] += 1
                b_par = brute_pareto_unlock_profiles(g, task, v, k=2)
                if hg_p.pareto_unlock_by_village[v] != b_par or hg_g.pareto_unlock_by_village[v] != b_par:
                    disagreements += 1
                    first_error = first_error or f"R3#{gi} v={v}: Pareto mismatch"
                ok_inv, msg_inv = _check_pareto_minimality_invariant(g, task, v, hg_p.pareto_unlock_by_village[v], sh_set)
                if not ok_inv:
                    invariant_failures += 1
                    first_error = first_error or f"R3#{gi}: {msg_inv}"
                extra_counts["pareto_profiles_checked"] += sum(len(pts) for pts in b_par.values())
                # Verify standalone certificate on every 2-corridor synergy unlock!
                for S, pts in b_par.items():
                    if len(S) == 2 and pts:
                        extra_counts["synergy_2corr_found"] += 1
                        holds = {S[0]: pts[0][0], S[1]: pts[0][1]}
                        cert = build_coupled_certificate(g, task, v, holds, is_exact_minimal_delta=True)
                        ok_c, msgs_c = VCC.verify_certificate(cert, check_minimality=True)
                        extra_counts["certs_verified"] += 1
                        if not ok_c:
                            disagreements += 1
                            first_error = first_error or f"R3#{gi} v={v}: cert failed {msgs_c}"
                        break

        elif regime == "R4":
            g_free, vpop, task = _gen_r4_coupled_cong_police_forest(rng)
            g_clear = build_clear_graph(g_free, dwell_shelter_s=1)
            loads = estimate_civilian_edge_loads(g_free, vpop, task.shelters)
            _, r_mild = build_congested_graph(g_free, loads, stress_level="mild")
            g_sev, r_sev = build_congested_graph(g_free, loads, stress_level="severe")
            _, r_grid = build_congested_graph(g_free, loads, stress_level="gridlock")
            # BPR strict monotonicity invariant
            for e in range(g_free.n_edges):
                if not (g_free.D[e] <= r_mild.D_cong[e] <= r_sev.D_cong[e] <= r_grid.D_cong[e]):
                    invariant_failures += 1
                    first_error = first_error or f"R4#{gi}: BPR monotonicity failed on edge {e}"
            pol_corrs = build_police_corridors(
                g_sev, r_sev.D_free, loads, [0], length_budget_m=800.0, buffer_s=1,
                peak_congestion_deadline_s=g_sev.H, g_approach=g_free,
            )
            adm_pids = sorted(pid for pid, p in pol_corrs.items() if p.admissible)
            # Police contraflow monotonicity invariant on round-trip sets
            if adm_pids:
                g_pol_all = apply_police_contraflow(g_sev, r_sev.D_free, pol_corrs, adm_pids)
                rt_sev = eval_round_trip_all_villages(g_sev, task)
                rt_pol = eval_round_trip_all_villages(g_pol_all, task)
                for v in task.villages:
                    if not _expand_ivs(rt_sev[v]).issubset(_expand_ivs(rt_pol[v])):
                        invariant_failures += 1
                        first_error = first_error or f"R4#{gi} v={v}: police contraflow violated monotonicity"
            # Run diagnose_villages (without crew reachability filter so pure graph brute-force oracle is 1-to-1)
            rep = diagnose_villages(
                g_sev, g_free, g_clear, task,
                staging_depots=[0], k_max=2, max_hold_s=g_sev.H,
                crew_reachability_filter=False, police_corridors=pol_corrs, D_free=r_sev.D_free,
            )
            sh_set = set(task.shelters)
            for v in task.villages:
                extra_counts["villages_checked"] += 1
                d = rep.villages[v]
                extra_counts["diag_causes"][d.cause] = extra_counts["diag_causes"].get(d.cause, 0) + 1
                # Independent pure brute-force 5-class diagnosis oracle!
                if contains_iv(g_sev.VBlock[v], 0):
                    exp_cause = CAUSE_UNHOLDABLE_CUTOFF
                elif not brute_round_trip_vdep_set(g_clear, task.depot, task.depot_ready_t, v, task.tau_load, sh_set):
                    exp_cause = CAUSE_UNHOLDABLE_CUTOFF
                elif brute_round_trip_vdep_set(g_sev, task.depot, task.depot_ready_t, v, task.tau_load, sh_set):
                    exp_cause = OPEN_TIER0
                elif brute_round_trip_vdep_set(g_free, task.depot, task.depot_ready_t, v, task.tau_load, sh_set):
                    exp_cause = CAUSE_CONGESTION_ONLY
                else:
                    bp_c = brute_pareto_unlock_profiles(g_sev, task, v, k=2)
                    if any(S and len(S) <= 2 for S in bp_c):
                        exp_cause = CAUSE_FIRE_HOLDABLE
                    else:
                        bp_f = brute_pareto_unlock_profiles(g_free, task, v, k=2)
                        if any(S and len(S) <= 2 for S in bp_f):
                            exp_cause = CAUSE_JOINT_FIRE_AND_CONGESTION
                            extra_counts["cross_agency_joint_found"] += 1
                        else:
                            exp_cause = CAUSE_UNHOLDABLE_CUTOFF
                if d.cause != exp_cause:
                    disagreements += 1
                    first_error = first_error or f"R4#{gi} v={v}: diagnosis {d.cause} != brute {exp_cause}"

        elif regime == "R5":
            g, task, holds = _gen_r5_pnr_boundaries_shocks(rng)
            sh_set = set(task.shelters)
            g_def = g.apply_defense(holds) if holds else g
            wit = reconstruct_round_trip_witness(g_def, task, 3, prefer_latest_vdep=False)
            if wit is None:
                continue
            extra_counts["villages_checked"] += 1
            ab = analyze_trip_abort_safety(g, g_def, wit, sh_set)
            ph = ab["pnr_phase"]
            extra_counts["pnr_phases"][ph] = extra_counts["pnr_phases"].get(ph, 0) + 1

            # Independently compute ground-truth PNR via pure brute-force BFS at every checkpoint & loading second!
            env_base = _BruteEnv(g)
            out_ckpts = [(task.depot, wit["depot_depart_t"], None)]
            le = None
            for leg in wit["outbound_legs"]:
                if leg[0] == "EDGE":
                    le = int(leg[1])
                    out_ckpts.append((g_def.head[le], int(leg[3]), le))
                elif leg[0] == "WAIT":
                    out_ckpts.append((int(leg[1]), int(leg[3]), le))
            m = len(out_ckpts) - 1
            v_arr = int(wit["village_arrive_t"])
            load_e = int(wit["load_end_t"])

            # Brute-force PNR
            if not _brute_can_escape_from_state(env_base, out_ckpts[0][0], out_ckpts[0][1], sh_set, None):
                exp_ph, exp_pnr = "immediate_exposure", None
            else:
                fail_k = None
                for k_i in range(1, m + 1):
                    uk, tk, lek = out_ckpts[k_i]
                    if not _brute_can_escape_from_state(env_base, uk, tk, sh_set, None if k_i == m else lek):
                        fail_k = k_i
                        break
                if fail_k is not None:
                    exp_ph, exp_pnr = "outbound", out_ckpts[fail_k - 1][1]
                else:
                    # Scan every loading second t in [v_arr, load_e]
                    last_ok = v_arr
                    for ts in range(v_arr, load_e + 1):
                        if _brute_can_escape_from_state(env_base, 3, ts, sh_set, None):
                            last_ok = ts
                        else:
                            break
                    if last_ok == load_e:
                        exp_ph, exp_pnr = "full_abort_safe", load_e
                    else:
                        exp_ph, exp_pnr = "loading", last_ok

            if ab["pnr_phase"] != exp_ph or ab["pnr_abort_hold_s"] != exp_pnr:
                disagreements += 1
                first_error = first_error or f"R5#{gi}: PNR mismatch got ({ab['pnr_phase']}, {ab['pnr_abort_hold_s']}) != brute ({exp_ph}, {exp_pnr})"

            # Verify standalone certificate Part (iv) passes when holds unlock or improve
            rt_base = eval_round_trip_all_villages(g, task)[3]
            if (not rt_base) or (int(wit["village_depart_t"]) > rt_base[-1][1]):
                cert = build_coupled_certificate(
                    g, task, 3, holds, is_exact_minimal_delta=False,
                    target_vdep=int(wit["village_depart_t"]), include_abort_safety=True,
                )
                ok_c, msgs_c = VCC.verify_certificate(cert, check_minimality=False)
                extra_counts["certs_verified"] += 1
                if not ok_c:
                    disagreements += 1
                    first_error = first_error or f"R5#{gi}: Part(iv) cert failed {msgs_c}"

            # Verify conservative escape envelope invariance across S1a (1.5x), S1b (2.0x), S2 (collapse), S3 (early shift)
            early_sh = 5
            g_env = build_conservative_escape_graph(g, accel_alpha=2.0, early_shift_s=early_sh, t_now=0)
            ab_env = analyze_trip_abort_safety(g_env, g_def, wit, sh_set)
            if ab_env["entrapment_exposure_s"] == 0:
                cr = {0: {"crew_travel_s": 0}}
                g_s1a, _ = build_post_shock_accel_graph(g, holds, cr, t_shock=2, alpha=1.5)
                g_s1b, _ = build_post_shock_accel_graph(g, holds, cr, t_shock=2, alpha=2.0)
                g_s2, _ = build_hold_collapse_graph(g, holds, collapse_fraction=0.5)
                g_s3, _ = build_surprise_block_graph(g, holds, cr, 0, 2, early_shift_s=early_sh)
                for sname, g_shk in (("S1a", g_s1a), ("S1b", g_s1b), ("S2", g_s2), ("S3", g_s3)):
                    extra_counts["shock_worlds_checked"] += 1
                    env_shk = _BruteEnv(g_shk)
                    for k_i in range(m + 1):
                        uk, tk, lek = out_ckpts[k_i]
                        if not _brute_can_escape_from_state(env_shk, uk, tk, sh_set, None if k_i == m else lek):
                            invariant_failures += 1
                            first_error = first_error or f"R5#{gi}: g_env zero-exposure violated under {sname} at ckpt {k_i}"
                            break
                    if not _brute_can_escape_from_state(env_shk, 3, load_e, sh_set, None):
                        invariant_failures += 1
                        first_error = first_error or f"R5#{gi}: g_env zero-exposure violated under {sname} at load_end"

    return {
        "regime": regime,
        "graphs": count,
        "disagreements": disagreements,
        "invariant_failures": invariant_failures,
        "first_error": first_error,
        "extra": extra_counts,
        "wall_s": round(time.perf_counter() - t0, 3),
    }


def run_part3_fuzzing(n_per_regime: int = 2000, n_workers: int = 12) -> dict:
    t0 = time.perf_counter()
    regimes = [
        ("R1", "Permanent blocking + directed cycles + zero-duration edges", 20260101),
        ("R2", "Multiple road reopenings + late-opening shelters + waiting", 20260201),
        ("R3", "Forced 2-corridor non-submodular bottlenecks + dense forbidden turns", 20260301),
        ("R4", "Coupled congestion + Police contraflow + Forest Service holds", 20260401),
        ("R5", "Tight 1-second PNR boundaries + hold collapse + acceleration shocks", 20260501),
    ]
    chunk_sz = max(50, n_per_regime // 10)
    jobs: list[tuple[str, int, int, int]] = []
    for rcode, _, seed0 in regimes:
        for start in range(0, n_per_regime, chunk_sz):
            jobs.append((rcode, start, min(chunk_sz, n_per_regime - start), seed0))

    print(f"[Exp I Part 3] Running {len(regimes) * n_per_regime:,} randomized dynamic graphs across 5 adversarial regimes ({n_workers} workers)...", flush=True)
    with ProcessPoolExecutor(max_workers=n_workers) as pool:
        chunk_res = list(pool.map(_fuzz_chunk_worker, jobs))

    by_reg: dict[str, dict] = {}
    for rcode, rdesc, _ in regimes:
        by_reg[rcode] = {
            "regime": rcode,
            "description": rdesc,
            "graphs": 0,
            "disagreements": 0,
            "invariant_failures": 0,
            "first_error": None,
            "villages_checked": 0,
            "pareto_profiles_checked": 0,
            "certs_verified": 0,
            "synergy_2corr_found": 0,
            "cross_agency_joint_found": 0,
            "zero_dur_edges_tested": 0,
            "shock_worlds_checked": 0,
            "pnr_phases": {},
            "diag_causes": {},
            "cpu_s": 0.0,
        }

    for cr in chunk_res:
        agg = by_reg[cr["regime"]]
        agg["graphs"] += cr["graphs"]
        agg["disagreements"] += cr["disagreements"]
        agg["invariant_failures"] += cr["invariant_failures"]
        if cr["first_error"] and agg["first_error"] is None:
            agg["first_error"] = cr["first_error"]
        agg["cpu_s"] = round(agg["cpu_s"] + cr["wall_s"], 3)
        ex = cr["extra"]
        for k in ("villages_checked", "pareto_profiles_checked", "certs_verified", "synergy_2corr_found", "cross_agency_joint_found", "zero_dur_edges_tested", "shock_worlds_checked"):
            agg[k] += ex[k]
        for k, v in ex["pnr_phases"].items():
            agg["pnr_phases"][k] = agg["pnr_phases"].get(k, 0) + v
        for k, v in ex["diag_causes"].items():
            agg["diag_causes"][k] = agg["diag_causes"].get(k, 0) + v

    tot_graphs = sum(r["graphs"] for r in by_reg.values())
    tot_dis = sum(r["disagreements"] for r in by_reg.values())
    tot_inv = sum(r["invariant_failures"] for r in by_reg.values())
    wall_s = time.perf_counter() - t0

    for rcode, _, _ in regimes:
        r = by_reg[rcode]
        print(
            f"  {rcode}: {r['graphs']:,} graphs | {r['villages_checked']:,} villages | "
            f"disagreements={r['disagreements']} inv_fails={r['invariant_failures']} | "
            f"certs={r['certs_verified']} | cpu={r['cpu_s']:.1f}s",
            flush=True,
        )
        if r["first_error"]:
            print(f"    ERROR: {r['first_error']}", flush=True)

    summary = {
        "experiment": "Experiment I Part 3: 10,000-Graph Property-Based Adversarial Differential Fuzzing",
        "total_graphs": tot_graphs,
        "total_disagreements": tot_dis,
        "total_invariant_failures": tot_inv,
        "invariants_verified": [
            "pareto_minimality_and_1s_tightness",
            "monotonicity_holds_and_bpr_and_police",
            "soundness_vs_bruteforce_and_standalone_verifier",
            "completeness_vs_bruteforce_oracle",
            "determinism_repeat_equivalence",
            "conservative_pnr_zero_entrapment_under_shocks",
        ],
        "wall_s": round(wall_s, 3),
        "n_workers": n_workers,
        "regimes": [by_reg[r[0]] for r in regimes],
    }
    (ROOT / "results" / "exp1_fuzz_10k.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(f"[Exp I Part 3 DONE] {tot_graphs:,} graphs | disagreements={tot_dis} | inv_fails={tot_inv} | wall={wall_s:.1f}s", flush=True)
    return summary


# =============================================================================
# PART 4: Empirical Complexity & Scaling Law Benchmark (1k to 100k Edges)
# =============================================================================

def build_synthetic_wui_network(target_edges: int, seed: int = 2026) -> tuple[DynamicGraph, RoundTripTask, list[int]]:
    """Generate a realistic planar WUI road network with approximately `target_edges` directed edges
    matching real OSM/Overture road topology (planar junction grid with degree-2 geometry chains of
    ~60 m edges, arterial hierarchy, ~4% forbidden turns, radially spreading wildfire front affecting
    ~20% of edges, safe peripheral staging depots & shelters, interior threatened villages, and G3r_1000m corridors)."""
    rng = random.Random(seed)
    # Each undirected link between junctions is subdivided into `sub_n = 3` geometry edges (6 directed edges per link)
    # On an R x C junction grid, undirected links ~= 2*R*C - (R+C), so directed edges ~= 12*R*C - 6*(R+C)
    sub_n = 3
    side = max(7, int(round(math.sqrt(target_edges / (4.0 * sub_n)))))
    R = side
    C = max(7, int(round(target_edges / (4.0 * sub_n * R))))
    # Keep physical junction spacing realistic (~220-260 m, so each subdivided edge is ~75 m matching Camp/Uiseong!)
    junc_spacing_m = max(180.0, min(300.0, 16000.0 / max(R, C)))

    node_xy: list[tuple[float, float]] = [(c * junc_spacing_m, r * junc_spacing_m) for r in range(R) for c in range(C)]
    tail: list[int] = []
    head: list[int] = []
    D: list[int] = []
    lm: list[float] = []
    rev: list[int | None] = []
    ecls: list[str | None] = []
    enms: list[str | None] = []
    sways: list[int | None] = []

    def add_bi_edge(u: int, v: int, dist_m: float, cls: str, speed_ms: float, way_id: int, nm: str):
        dt = max(1, int(round(dist_m / speed_ms)))
        e1 = len(tail)
        tail.append(u); head.append(v); D.append(dt); lm.append(round(dist_m, 1))
        ecls.append(cls); enms.append(nm); sways.append(way_id)
        e2 = len(tail)
        tail.append(v); head.append(u); D.append(dt); lm.append(round(dist_m, 1))
        ecls.append(cls); enms.append(nm); sways.append(way_id)
        rev.extend([e2, e1])

    def add_road_chain(u: int, v: int, n_seg: int, cls: str, speed_ms: float, way_id: int, nm: str):
        ux, uy = node_xy[u]
        vx, vy = node_xy[v]
        prev = u
        for k_s in range(1, n_seg + 1):
            if k_s < n_seg:
                frac = k_s / float(n_seg)
                nx = ux + frac * (vx - ux) + rng.uniform(-3.0, 3.0)
                ny = uy + frac * (vy - uy) + rng.uniform(-3.0, 3.0)
                nxt = len(node_xy)
                node_xy.append((nx, ny))
            else:
                nxt = v
            dist_m = max(15.0, math.hypot(node_xy[nxt][0] - node_xy[prev][0], node_xy[nxt][1] - node_xy[prev][1]))
            add_bi_edge(prev, nxt, dist_m, cls, speed_ms, way_id, nm)
            prev = nxt

    art_step = max(3, R // 5)
    for r in range(R):
        is_art_r = (r % art_step == 0)
        for c in range(C):
            u = r * C + c
            if c + 1 < C:
                cls = "primary" if is_art_r else ("secondary" if r % 2 == 0 else "tertiary")
                spd = 16.0 if is_art_r else (12.0 if cls == "secondary" else 9.0)
                add_road_chain(u, u + 1, sub_n, cls, spd, r + 1, f"EW_Rd_{r}")
            if r + 1 < R:
                is_art_c = (c % art_step == 0)
                cls = "primary" if is_art_c else ("secondary" if c % 2 == 0 else "tertiary")
                spd = 16.0 if is_art_c else (12.0 if cls == "secondary" else 9.0)
                add_road_chain(u, u + C, sub_n, cls, spd, R + c + 1, f"NS_Rd_{c}")

    # Top up with local residential cul-de-sac spurs to hit target_edges tightly
    way_counter = R + C + 10
    junc_ids = list(range(R * C))
    rng.shuffle(junc_ids)
    idx_j = 0
    while len(tail) + 2 <= target_edges:
        u = junc_ids[idx_j % len(junc_ids)]
        idx_j += 1
        ux, uy = node_xy[u]
        ang = rng.uniform(0.0, 2.0 * math.pi)
        sp_len = rng.uniform(45.0, 95.0)
        w = len(node_xy)
        node_xy.append((ux + sp_len * math.cos(ang), uy + sp_len * math.sin(ang)))
        add_bi_edge(u, w, sp_len, "residential", 7.5, way_counter, f"Spur_{way_counter}")
        way_counter += 1

    N = len(node_xy)
    E = len(tail)
    # Realistic ~4% forbidden turns at intersections (degree >= 3)
    out_map: list[list[int]] = [[] for _ in range(N)]
    inc_map: list[list[int]] = [[] for _ in range(N)]
    for e in range(E):
        out_map[tail[e]].append(e)
        inc_map[head[e]].append(e)
    forb: set[tuple[int, int]] = set()
    for u in range(R * C):
        if len(out_map[u]) >= 3 and rng.random() < 0.08:
            e_in = rng.choice(inc_map[u])
            e_out = rng.choice(out_map[u])
            if rev[e_in] != e_out:
                forb.add((e_in, e_out))

    # Radially propagating wildfire front affecting ~20% of edges (matching real Camp 18% / Uiseong 30%!)
    H = 8 * 3600
    max_x = (C - 1) * junc_spacing_m
    max_y = (R - 1) * junc_spacing_m
    fx, fy = 0.35 * max_x, 0.45 * max_y
    r_burn_t0 = 0.08 * min(max_x, max_y)
    r_max_8h = 0.30 * min(max_x, max_y)
    spread_ms = (r_max_8h - r_burn_t0) / float(H)

    def _fire_arrival_at(x: float, y: float) -> int | None:
        dx = (x - fx) / 1.35
        dy = (y - fy)
        dist = math.hypot(dx, dy)
        if dist <= r_burn_t0:
            return 0
        if dist > r_max_8h:
            return None
        return max(1, int(math.ceil((dist - r_burn_t0) / max(spread_ms, 1e-6))))

    B: list[list[tuple[int, int]]] = [[] for _ in range(E)]
    for e in range(E):
        x1, y1 = node_xy[tail[e]]
        x2, y2 = node_xy[head[e]]
        fa = _fire_arrival_at(0.5 * (x1 + x2), 0.5 * (y1 + y2))
        if fa is not None and fa <= H:
            B[e] = [(fa, H)]

    # Safe peripheral staging depots & shelters on unburned outer corners/edges
    depots = [0, (R - 1) * C + (C - 1)]
    shelters = sorted({
        0, C - 1, (R - 1) * C, (R - 1) * C + (C - 1),
        (R // 2) * C + (C - 1), (R - 1) * C + (C // 2),
    })
    shelters = [s for s in shelters if _fire_arrival_at(*node_xy[s]) is None] or [C - 1]
    depot = depots[0] if _fire_arrival_at(*node_xy[depots[0]]) is None else shelters[0]

    # Threatened villages positioned near the advancing fire perimeter
    n_vill = min(80, max(16, int(round(16 * math.log10(max(100, target_edges))))))
    cand_vs = []
    for u in range(R * C):
        if u in shelters or u == depot:
            continue
        fa = _fire_arrival_at(*node_xy[u])
        if fa is not None and 1800 <= fa <= H - 1200:
            cand_vs.append(u)
    rng.shuffle(cand_vs)
    villages = sorted(cand_vs[:n_vill])

    waitable = [False] * N
    VBlock: list[list[tuple[int, int]]] = [[] for _ in range(N)]
    W: list[list[tuple[int, int]]] = [[] for _ in range(N)]
    for u in set(villages) | set(shelters) | {depot}:
        waitable[u] = True
        fa = _fire_arrival_at(*node_xy[u])
        if fa is not None and fa <= H:
            VBlock[u] = [(fa, H)]
            W[u] = [(max(fa - 1, 0), H)]
    sh_set = set(shelters)
    A = [[(0, H - DWELL_SHELTER_S)] if head[e] in sh_set else [] for e in range(E)]

    g = DynamicGraph(
        H=H, n_nodes=N, tail=tail, head=head, D=D, waitable=waitable,
        forbidden=forb, B=B, W=W, VBlock=VBlock, A=A,
        length_m=lm, reverse_edge=rev, node_xy=node_xy,
        edge_names=enms, edge_classes=ecls, source_ways=sways,
    )
    prot = set(villages) | sh_set | {depot}
    crew_tn = compute_crew_node_arrivals(g, [depot])
    gc, _ = build_corridors_g3_reach_aware(g, 1000.0, crew_tn, CREW_REACH_BUFFER_S, prot)
    # Append up to 12 genuinely trapped interior perimeter nodes (baseline round-trip infeasible)
    # without altering gc topology or corridor partition, so P2-Exact evaluates real trapped villages.
    trapped_cands = []
    for u in range(gc.n_nodes):
        if u == depot or u in sh_set or u in set(villages) or len(gc.out[u]) < 2:
            continue
        bs = [gc.B[e][0][0] for e in gc.out[u] if gc.B[e]]
        if len(bs) == len(gc.out[u]) and 1 <= max(bs) <= 2400:
            trapped_cands.append(u)
    rng.shuffle(trapped_cands)
    if trapped_cands:
        rt_probe = eval_round_trip_all_villages(
            gc, RoundTripTask(depot=depot, villages=trapped_cands[:200], tau_load=600, depot_ready_t=0, shelters=shelters)
        )
        trapped_pick = [u for u in trapped_cands[:200] if not rt_probe[u]][:12]
        for u in trapped_pick:
            gc.waitable[u] = True
            fa_u = _fire_arrival_at(*node_xy[u])
            if fa_u is not None and fa_u <= H:
                gc.VBlock[u] = [(fa_u, H)]
                gc.W[u] = [(max(fa_u - 1, 0), H)]
        villages = sorted(set(villages) | set(trapped_pick))
    task = RoundTripTask(depot=depot, villages=villages, tau_load=600, depot_ready_t=0, shelters=shelters)
    return gc, task, [depot]


def _benchmark_p2_unbiased(
    gc: DynamicGraph,
    task: RoundTripTask,
    *,
    is_real: bool,
    n_samples: int = 30,
    seed: int = 2026,
) -> dict[str, dict]:
    """Unbiased uniform-random sample timing of exact P2-Incremental (_IncrementalEvaluator) for k=1,2,3.
    Avoids first-corridor selection bias and guarantees trapped villages are genuinely evaluated."""
    from src.solvers import _IncrementalEvaluator

    rng = random.Random(seed)
    cids = gc.defendable_corridor_ids()
    M = len(cids)
    H = gc.H
    t0_init = time.perf_counter()
    ev = _IncrementalEvaluator(gc, task)
    t_init = time.perf_counter() - t0_init
    trapped = [v for v in task.villages if not ev.base_vdep[v]]
    assert len(trapped) >= 1, f"Expected >= 1 trapped village for P2 benchmark, got 0 (M={M})"

    # k = 1
    k1_min: dict[tuple[int, int], int] = {}
    if is_real or M <= 60:
        t0 = time.perf_counter()
        for c in cids:
            ch = ev.evaluate_holds({c: H})
            for v in trapped:
                if not ch.get(v):
                    continue
                lo, hi = 1, H
                while lo < hi:
                    mid = (lo + hi) // 2
                    if ev.evaluate_holds({c: mid}).get(v):
                        hi = mid
                    else:
                        lo = mid + 1
                k1_min[(v, c)] = lo
        dt1 = time.perf_counter() - t0
        p2_k1_meas = t_init + dt1
        p2_k1_full = p2_k1_meas
        p2_k1_mode = "measured_full"
    else:
        s1 = rng.sample(cids, min(n_samples, M))
        t0 = time.perf_counter()
        for c in s1:
            ch = ev.evaluate_holds({c: H})
            for v in trapped:
                if not ch.get(v):
                    continue
                lo, hi = 1, H
                while lo < hi:
                    mid = (lo + hi) // 2
                    if ev.evaluate_holds({c: mid}).get(v):
                        hi = mid
                    else:
                        lo = mid + 1
                k1_min[(v, c)] = lo
        dt1 = time.perf_counter() - t0
        p2_k1_meas = t_init + dt1
        p2_k1_full = t_init + dt1 * (M / len(s1))
        p2_k1_mode = f"measured_uniform_sample_{len(s1)}_of_{M}_extrapolated"

    # k = 2 (uniform random unordered pairs without replacement)
    pairs_total = M * (M - 1) // 2
    pair_set: set[tuple[int, int]] = set()
    target_p = min(n_samples, pairs_total)
    while len(pair_set) < target_p:
        a, b = rng.sample(cids, 2)
        pair_set.add((a, b) if a < b else (b, a))
    t0 = time.perf_counter()
    for c1, c2 in sorted(pair_set):
        ch = ev.evaluate_holds({c1: H, c2: H})
        for v in trapped:
            if not ch.get(v):
                continue
            max_d1 = (k1_min[(v, c1)] - 1) if (v, c1) in k1_min else H
            max_d2 = (k1_min[(v, c2)] - 1) if (v, c2) in k1_min else H
            if max_d1 < 1 or max_d2 < 1:
                continue
            if not ev.evaluate_holds({c1: max_d1, c2: max_d2}).get(v):
                continue
            # One exact Pareto anchor binary search (lower bound on full Pareto sweep cost)
            lo1, hi1 = 1, max_d1
            while lo1 < hi1:
                m1 = (lo1 + hi1) // 2
                if ev.evaluate_holds({c1: m1, c2: max_d2}).get(v):
                    hi1 = m1
                else:
                    lo1 = m1 + 1
            lo2, hi2 = 1, max_d2
            while lo2 < hi2:
                m2 = (lo2 + hi2) // 2
                if ev.evaluate_holds({c1: lo1, c2: m2}).get(v):
                    hi2 = m2
                else:
                    lo2 = m2 + 1
    dt2 = max(1e-6, time.perf_counter() - t0)
    p2_k2_meas = dt2
    p2_k2_full = p2_k1_full + dt2 * (pairs_total / max(1, target_p))
    p2_k2_mode = f"measured_uniform_sample_{target_p}_of_{pairs_total}_extrapolated"

    # k = 3 (uniform random unordered triples without replacement)
    triples_total = M * (M - 1) * (M - 2) // 6
    tri_set: set[tuple[int, int, int]] = set()
    target_t = min(n_samples, triples_total)
    while len(tri_set) < target_t:
        a, b, c = sorted(rng.sample(cids, 3))
        tri_set.add((a, b, c))
    t0 = time.perf_counter()
    for c1, c2, c3 in sorted(tri_set):
        ch = ev.evaluate_holds({c1: H, c2: H, c3: H})
        for v in trapped:
            if not ch.get(v):
                continue
            m1 = (k1_min[(v, c1)] - 1) if (v, c1) in k1_min else H
            m2 = (k1_min[(v, c2)] - 1) if (v, c2) in k1_min else H
            m3 = (k1_min[(v, c3)] - 1) if (v, c3) in k1_min else H
            if m1 < 1 or m2 < 1 or m3 < 1:
                continue
            if not ev.evaluate_holds({c1: m1, c2: m2, c3: m3}).get(v):
                continue
            lo1, hi1 = 1, m1
            while lo1 < hi1:
                mid = (lo1 + hi1) // 2
                if ev.evaluate_holds({c1: mid, c2: m2, c3: m3}).get(v):
                    hi1 = mid
                else:
                    lo1 = mid + 1
            lo2, hi2 = 1, m2
            while lo2 < hi2:
                mid = (lo2 + hi2) // 2
                if ev.evaluate_holds({c1: lo1, c2: mid, c3: m3}).get(v):
                    hi2 = mid
                else:
                    lo2 = mid + 1
            lo3, hi3 = 1, m3
            while lo3 < hi3:
                mid = (lo3 + hi3) // 2
                if ev.evaluate_holds({c1: lo1, c2: lo2, c3: mid}).get(v):
                    hi3 = mid
                else:
                    lo3 = mid + 1
    dt3 = max(1e-6, time.perf_counter() - t0)
    p2_k3_meas = dt3
    p2_k3_full = p2_k2_full + dt3 * (triples_total / max(1, target_t))
    p2_k3_mode = f"measured_uniform_sample_{target_t}_of_{triples_total}_extrapolated"

    return {
        "n_trapped": len(trapped),
        "1": {"measured_s": p2_k1_meas, "full_s": p2_k1_full, "mode": p2_k1_mode},
        "2": {"measured_s": p2_k2_meas, "full_s": p2_k2_full, "mode": p2_k2_mode},
        "3": {"measured_s": p2_k3_meas, "full_s": p2_k3_full, "mode": p2_k3_mode},
    }


def _ols_power_law(xs: list[float], ys: list[float]) -> dict:
    """Fit log(y) = a + alpha * log(x) via OLS; return exponent alpha, R^2, and 95% CI."""
    lx = np.log(np.array(xs, dtype=float))
    ly = np.log(np.array(ys, dtype=float))
    n = len(lx)
    xm, ym = float(lx.mean()), float(ly.mean())
    sxx = float(((lx - xm) ** 2).sum())
    sxy = float(((lx - xm) * (ly - ym)).sum())
    alpha = sxy / max(sxx, 1e-12)
    a = ym - alpha * xm
    pred = a + alpha * lx
    ss_res = float(((ly - pred) ** 2).sum())
    ss_tot = float(((ly - ym) ** 2).sum())
    r2 = 1.0 - ss_res / max(ss_tot, 1e-12)
    # 95% confidence interval for slope (t_{0.975, df=n-2})
    df = max(1, n - 2)
    se = math.sqrt((ss_res / df) / max(sxx, 1e-12)) if n > 2 else 0.0
    # Exact small-df t critical values (two-sided 95%)
    t_crit_table = {1: 12.706, 2: 4.303, 3: 3.182, 4: 2.776, 5: 2.571, 6: 2.447, 8: 2.306, 10: 2.228, 12: 2.179, 13: 2.160}
    t_crit = t_crit_table.get(df, 1.96 + 2.4 / df)
    return {
        "exponent": round(alpha, 4),
        "ci95_lo": round(alpha - t_crit * se, 4),
        "ci95_hi": round(alpha + t_crit * se, 4),
        "r_squared": round(r2, 5),
        "prefactor": round(math.exp(a), 8),
        "n_points": n,
    }


def _benchmark_single_network(
    label: str,
    is_real: bool,
    gc: DynamicGraph,
    task: RoundTripTask,
    warm_repeats: int = 3,
    prior_mem_row: dict | None = None,
    reuse_mem_over: int = 0,
) -> dict:
    """Single-core cold/warm runtime, peak tracemalloc memory, frontier stats, and unbiased P3 vs P2 speedup for k=1,2,3."""
    n_edges = gc.n_edges
    n_nodes = gc.n_nodes
    n_corrs = len(gc.defendable_corridor_ids())
    n_vill = len(task.villages)
    per_k: dict[str, dict] = {}

    p2_res = _benchmark_p2_unbiased(
        gc, task, is_real=is_real, n_samples=25, seed=2026 + n_edges + n_corrs
    )

    for k in (1, 2, 3):
        # Cold single-core pass WITHOUT tracemalloc distortion
        import gc as pygc
        pygc.collect()
        hg_cold = solve_p3_parametric(gc, task, k=k, max_delta=3600, track_memory=False)
        assert hg_cold.method == "P3_prefix", f"Unexpected fallback to {hg_cold.method} on {label}"
        cold_s = float(hg_cold.stats["wall_s"])

        # Warm repeats (without tracemalloc overhead)
        warm_times = []
        for _ in range(warm_repeats):
            hg_w = solve_p3_parametric(gc, task, k=k, max_delta=3600, track_memory=False)
            warm_times.append(float(hg_w.stats["wall_s"]))
        warm_med = statistics.median(warm_times)

        front_tot = int(hg_cold.stats.get("active_frontier_labels_total", 0))
        # Dedicated peak tracemalloc pass (measured separately so cold_s/warm_s stay pure!)
        if (
            reuse_mem_over > 0
            and n_edges > reuse_mem_over
            and prior_mem_row is not None
            and str(k) in prior_mem_row.get("by_k", {})
            and int(prior_mem_row["by_k"][str(k)]["active_frontier_labels_total"]) == front_tot
        ):
            peak_mb = float(prior_mem_row["by_k"][str(k)]["p3_peak_mem_mb"])
        else:
            pygc.collect()
            hg_mem = solve_p3_parametric(gc, task, k=k, max_delta=3600, track_memory=True)
            peak_mb = float(hg_mem.stats["peak_mem_bytes"]) / (1024 * 1024)

        p2_k = p2_res[str(k)]
        p2_meas_s = float(p2_k["measured_s"])
        p2_full_s = float(p2_k["full_s"])
        p2_mode_lbl = str(p2_k["mode"])

        speedup_vs_p2 = p2_full_s / max(warm_med, 1e-6)
        per_k[str(k)] = {
            "k": k,
            "p3_cold_s": round(cold_s, 5),
            "p3_warm_median_s": round(warm_med, 5),
            "p3_peak_mem_mb": round(peak_mb, 3),
            "p3_pushes": int(hg_cold.stats["pushes"]),
            "p3_pops": int(hg_cold.stats["pops"]),
            "p3_pruned": int(hg_cold.stats["pruned"]),
            "active_frontier_labels_total": front_tot,
            "active_frontier_max_per_edge": int(hg_cold.stats.get("active_frontier_max_per_edge", 0)),
            "active_frontier_mean_per_edge": float(hg_cold.stats.get("active_frontier_mean_per_edge", 0.0)),
            "active_frontier_by_layer": hg_cold.stats.get("active_frontier_by_layer", {}),
            "p2_measured_s": round(p2_meas_s, 5),
            "p2_full_s": round(p2_full_s, 4),
            "p2_timing_mode": p2_mode_lbl,
            "p3_speedup_over_p2": round(speedup_vs_p2, 2),
        }
        print(
            f"  {label:18s} E={n_edges:7,d} M={n_corrs:3d} tr={p2_res['n_trapped']:2d} k={k} | "
            f"P3 cold={cold_s:6.3f}s warm={warm_med:6.3f}s peak={peak_mb:6.2f}MB "
            f"front={front_tot:6d} (max/e={per_k[str(k)]['active_frontier_max_per_edge']:2d}) | "
            f"P2={p2_full_s:10.2f}s ({speedup_vs_p2:9.1f}x)",
            flush=True,
        )

    return {
        "label": label,
        "is_real": is_real,
        "n_nodes": n_nodes,
        "n_edges": n_edges,
        "n_corridors": n_corrs,
        "n_villages": n_vill,
        "n_trapped": p2_res["n_trapped"],
        "by_k": per_k,
    }


def run_part4_scaling(reuse_mem_over: int = 0) -> dict:
    t0 = time.perf_counter()
    print("\n[Exp I Part 4] Running single-core empirical complexity & scaling law benchmark (1k to 100k edges + Real Events)...", flush=True)
    prior_by_label: dict[str, dict] = {}
    out_path = ROOT / "results" / "exp1_scaling_laws.json"
    if reuse_mem_over > 0 and out_path.exists():
        prev = json.loads(out_path.read_text(encoding="utf-8"))
        for r in prev.get("synthetic_benchmarks", []) + prev.get("real_event_benchmarks", []):
            prior_by_label[r["label"]] = r

    sizes = [1_000, 5_000, 25_000, 50_000, 100_000]
    syn_rows = []
    for sz in sizes:
        # 2 seeds per size for tight OLS slope + CI, median aggregated per size too
        for s_idx in range(2):
            lbl = f"syn_{sz//1000}k_s{s_idx}"
            gc_net, task, _ = build_synthetic_wui_network(sz, seed=202600 + sz + s_idx * 17)
            row = _benchmark_single_network(
                lbl, False, gc_net, task, warm_repeats=3,
                prior_mem_row=prior_by_label.get(lbl), reuse_mem_over=reuse_mem_over,
            )
            row["target_edges"] = sz
            syn_rows.append(row)

    # Real-event anchor points: Camp Fire 08:30 PST (~33k edges) and Uiseong 12:00 KST (~44k edges)
    real_rows = []
    for rlabel, snap in (
        ("real_camp_0830", load_camp_fire_snapshot("08:30", tau_load=600)),
        ("real_uiseong_1200", load_uiseong_andong_snapshot("2025-03-25T03:00:00+00:00", source="fire_discs", tau_load=600)),
    ):
        g = snap.graph
        prot = set(snap.task.villages) | set(snap.task.shelters) | set(snap.staging_depots)
        crew_tn = compute_crew_node_arrivals(g, snap.staging_depots)
        gc_r, _ = build_corridors_g3_reach_aware(g, 1000.0, crew_tn, CREW_REACH_BUFFER_S, prot)
        real_rows.append(
            _benchmark_single_network(
                rlabel, True, gc_r, snap.task, warm_repeats=3,
                prior_mem_row=prior_by_label.get(rlabel), reuse_mem_over=reuse_mem_over,
            )
        )

    # Fit empirical power-law scaling exponents over synthetic 1k..100k points for k=1, 2, 3
    scaling_fits: dict[str, dict] = {}
    for k in (1, 2, 3):
        ks = str(k)
        xs = [float(r["n_edges"]) for r in syn_rows]
        t_warm = [float(r["by_k"][ks]["p3_warm_median_s"]) for r in syn_rows]
        t_cold = [float(r["by_k"][ks]["p3_cold_s"]) for r in syn_rows]
        mems = [max(0.01, float(r["by_k"][ks]["p3_peak_mem_mb"])) for r in syn_rows]
        p2_ts = [float(r["by_k"][ks]["p2_full_s"]) for r in syn_rows]
        scaling_fits[ks] = {
            "p3_warm_time_vs_E": _ols_power_law(xs, t_warm),
            "p3_cold_time_vs_E": _ols_power_law(xs, t_cold),
            "p3_peak_mem_vs_E": _ols_power_law(xs, mems),
            "p2_full_time_vs_E": _ols_power_law(xs, p2_ts),
        }

    wall_s = time.perf_counter() - t0
    out = {
        "experiment": "Experiment I Part 4: Empirical Complexity & Scaling Law Benchmark (1k-100k Edges)",
        "theoretical_bound": "O(L_k * E * log(E) * F_bar) for P3-Prefix vs O(C(M, k) * log(H) * E_local) for P2-Exact",
        "synthetic_sizes": sizes,
        "synthetic_benchmarks": syn_rows,
        "real_event_benchmarks": real_rows,
        "scaling_fits_synthetic": scaling_fits,
        "wall_s": round(wall_s, 3),
    }
    out_path.write_text(json.dumps(out, indent=2), encoding="utf-8")
    print(f"[Exp I Part 4 DONE] wall={wall_s:.1f}s", flush=True)
    for k in (1, 2, 3):
        f = scaling_fits[str(k)]
        print(
            f"  k={k}: P3 warm ~ E^{f['p3_warm_time_vs_E']['exponent']:.3f} "
            f"[{f['p3_warm_time_vs_E']['ci95_lo']:.3f}, {f['p3_warm_time_vs_E']['ci95_hi']:.3f}] (R2={f['p3_warm_time_vs_E']['r_squared']:.4f}) | "
            f"Mem ~ E^{f['p3_peak_mem_vs_E']['exponent']:.3f} | "
            f"P2 ~ E^{f['p2_full_time_vs_E']['exponent']:.3f}",
            flush=True,
        )
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description="Experiment I Parts 3 (10k Fuzzing) and 4 (Scaling Laws).")
    ap.add_argument("--part", choices=("fuzz", "scale", "both"), default="both")
    ap.add_argument("--n-per-regime", type=int, default=2000)
    ap.add_argument("--workers", type=int, default=min(12, os.cpu_count() or 4))
    ap.add_argument("--reuse-mem-over", type=int, default=0, help="Reuse verified tracemalloc peak from prior run when E > threshold and frontier matches bit-for-bit.")
    args = ap.parse_args()

    rc = 0
    if args.part in ("fuzz", "both"):
        fres = run_part3_fuzzing(n_per_regime=args.n_per_regime, n_workers=args.workers)
        if fres["total_disagreements"] > 0 or fres["total_invariant_failures"] > 0:
            rc = 1
    if args.part in ("scale", "both"):
        run_part4_scaling(reuse_mem_over=args.reuse_mem_over)
    return rc


if __name__ == "__main__":
    sys.exit(main())
