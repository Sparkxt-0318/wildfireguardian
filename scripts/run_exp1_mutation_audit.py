"""Experiment I, Part 2: True Code-Level Solver & Verifier Mutation Testing Audit.

Programmatically injects 37 distinct, realistic, non-equivalent semantic faults (mutants)
directly into isolated sandboxed copies of our core modules:
  - src/solvers.py                   (10 mutants)
  - src/fleet_milp.py                ( 9 mutants)
  - src/abort_safety.py              ( 6 mutants)
  - src/diagnosis.py                 ( 3 mutants)
  - src/traffic_contraflow.py        ( 4 mutants)
  - verify_coupled_certificate.py    ( 5 mutants)

Each mutant is verified via `ast.parse()` and exact line-diff verification inside a fresh
temporary directory, then executed against the pytest suite (fail-fast with targeted test
module ordered first, followed by all remaining test modules in `tests/` so a surviving
mutant MUST pass EVERY single test in the suite!).

Supports transparent before/after kill-score auditing:
  - Phase A ("before"): original Sprint 1-7 test suite (excluding `tests/test_mutation_killers.py`)
  - Phase B ("after"):  full test suite including newly written mutation-killing tests

Outputs:
  - results/exp1_mutation_audit.json
"""
from __future__ import annotations

import argparse
import ast
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass
import difflib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


@dataclass(frozen=True)
class CodeMutant:
    mutant_id: str
    module: str
    category: str
    description: str
    replacements: tuple[tuple[str, str], ...]
    priority_tests: tuple[str, ...]  # Fast targeted test files to run first (still runs ALL tests before declaring SURVIVED!)


MUTANTS: list[CodeMutant] = [
    # =========================================================================
    # 1. src/solvers.py (10 semantic code mutants)
    # =========================================================================
    CodeMutant(
        mutant_id="SOL_01_drop_token_dom_pruning",
        module="src/solvers.py",
        category="solvers",
        description="Drop 2D Pareto dominance filtering & singleton dominance check in _pareto_filter_profile_map/_pareto_filter_2d",
        replacements=(
            (
                "            # Filter points strictly cheaper than k1 singletons\n"
                "            filt = [(d1, d2) for d1, d2 in pts if d1 < cap1 and d2 < cap2]\n"
                "            pf = _pareto_filter_2d(filt)",
                "            # MUTANT: drop singleton and 2D Pareto dominance pruning\n"
                "            pf = sorted(set(pts))",
            ),
        ),
        priority_tests=("tests/test_oracle_equivalence.py", "tests/test_mutation_killers.py"),
    ),
    CodeMutant(
        mutant_id="SOL_02_corrupt_p3_delay_offset_minus1",
        module="src/solvers.py",
        category="solvers",
        description="Off-by-1s (-1 s) hold offset bug in P3-Prefix forward/backward token seeding",
        replacements=(
            (
                "                d_need = t0 - bj + 1",
                "                d_need = t0 - bj",
            ),
            (
                "                        d_need = te - bj + 1",
                "                        d_need = te - bj",
            ),
            (
                "                beta = bj - 1",
                "                beta = bj",
            ),
        ),
        priority_tests=("tests/test_oracle_equivalence.py", "tests/test_certificate_verifier.py"),
    ),
    CodeMutant(
        mutant_id="SOL_03_corrupt_p3_delay_offset_plus1",
        module="src/solvers.py",
        category="solvers",
        description="Off-by-1s (+1 s inflation) hold offset bug in P3-General backward token merge",
        replacements=(
            (
                "                        merged = _merge_token(shifted, cid, 1, u_i - 1, k)",
                "                        merged = _merge_token(shifted, cid, 1, u_i - 2, k)",
            ),
        ),
        priority_tests=("tests/test_oracle_equivalence.py", "tests/test_mutation_killers.py"),
    ),
    CodeMutant(
        mutant_id="SOL_04_break_downward_wait_closure",
        module="src/solvers.py",
        category="solvers",
        description="Disable downward wait-closure in _baseline_backward_general and solve_p3_general",
        replacements=(
            (
                "            if g.waitable[hv]:\n"
                "                ext: list[tuple[int, int]] = []\n"
                "                for p_lo, p_hi in new_p:\n"
                "                    w = max_below_iv(g.W[hv], p_lo)",
                "            if False and g.waitable[hv]:\n"
                "                ext: list[tuple[int, int]] = []\n"
                "                for p_lo, p_hi in new_p:\n"
                "                    w = max_below_iv(g.W[hv], p_lo)",
            ),
            (
                "                # Downward wait-closure at waitable head node hv\n"
                "                if g.waitable[hv]:",
                "                # Downward wait-closure at waitable head node hv (MUTANT disabled)\n"
                "                if False and g.waitable[hv]:",
            ),
        ),
        priority_tests=("tests/test_oracle_equivalence.py", "tests/test_mutation_killers.py"),
    ),
    CodeMutant(
        mutant_id="SOL_05_drop_2corridor_synergy_merge",
        module="src/solvers.py",
        category="solvers",
        description="Drop Layer-2 corridor-pair seeding in P3-Prefix forward and backward passes",
        replacements=(
            (
                "                    elif k >= 2:\n"
                "                        if c < c2:\n"
                "                            f2_seeds.append((arr, delta + d_j, delta, d_j, j, (c, c2)))",
                "                    elif False and k >= 2:\n"
                "                        if c < c2:\n"
                "                            f2_seeds.append((arr, delta + d_j, delta, d_j, j, (c, c2)))",
            ),
            (
                "                    elif k >= 2:\n"
                "                        be1 = be - 1\n"
                "                        if nhi > nbeta and nhi > be1:",
                "                    elif False and k >= 2:\n"
                "                        be1 = be - 1\n"
                "                        if nhi > nbeta and nhi > be1:",
            ),
        ),
        priority_tests=("tests/test_oracle_equivalence.py", "tests/test_certificate_verifier.py"),
    ),
    CodeMutant(
        mutant_id="SOL_06_ignore_forbidden_turns",
        module="src/solvers.py",
        category="solvers",
        description="Ignore forbidden turns in permanent forward/backward Dijkstra propagation",
        replacements=(
            (
                "    succ = g.succ_edges\n"
                "    while pq:\n"
                "        t, e = heapq.heappop(pq)\n"
                "        if t != t_edge[e]:\n"
                "            continue\n"
                "        for j in succ[e]:",
                "    succ = [g.out[g.head[e_i]] for e_i in range(E)]\n"
                "    while pq:\n"
                "        t, e = heapq.heappop(pq)\n"
                "        if t != t_edge[e]:\n"
                "            continue\n"
                "        for j in succ[e]:",
            ),
            (
                "    pred = g.pred_edges\n"
                "    while pq:\n"
                "        neg_k, j = heapq.heappop(pq)",
                "    pred = [g.inc[g.tail[e_i]] for e_i in range(E)]\n"
                "    while pq:\n"
                "        neg_k, j = heapq.heappop(pq)",
            ),
        ),
        priority_tests=("tests/test_oracle_equivalence.py", "tests/test_mutation_killers.py"),
    ),
    CodeMutant(
        mutant_id="SOL_07_break_reopening_interval_subtraction",
        module="src/solvers.py",
        category="solvers",
        description="Skip blocking-interval subtraction during backward general reopening propagation",
        replacements=(
            (
                "        cand = subtract_iv((a, b), g.B[j])\n"
                "        if not cand:\n"
                "            continue\n"
                "        for s in g.pred_edges[j]:",
                "        cand = [(a, b)]\n"
                "        if not cand:\n"
                "            continue\n"
                "        for s in g.pred_edges[j]:",
            ),
        ),
        priority_tests=("tests/test_oracle_equivalence.py", "tests/test_mutation_killers.py"),
    ),
    CodeMutant(
        mutant_id="SOL_08_swap_min_max_leave_by",
        module="src/solvers.py",
        category="solvers",
        description="Swap min->max on edge blocking vs downstream leave-by bound in eval_round_trip_all_villages",
        replacements=(
            (
                "            if v in shelters and g.AN.get(v):\n"
                "                max_vdep = max(max_vdep, g.AN[v][0][1])\n"
                "            for j in g.out[v]:\n"
                "                if best_g[j] >= 0:\n"
                "                    cand = min(best_g[j] - g.D[j], B_start[j] - 1)",
                "            if v in shelters and g.AN.get(v):\n"
                "                max_vdep = max(max_vdep, g.AN[v][0][1])\n"
                "            for j in g.out[v]:\n"
                "                if best_g[j] >= 0:\n"
                "                    cand = max(best_g[j] - g.D[j], B_start[j] - 1)",
            ),
        ),
        priority_tests=("tests/test_oracle_equivalence.py", "tests/test_diagnosis.py"),
    ),
    CodeMutant(
        mutant_id="SOL_09_skip_village_dwell_check",
        module="src/solvers.py",
        category="solvers",
        description="Skip village hazard dwell & departure checks (vb_v) in eval_round_trip_all_villages",
        replacements=(
            (
                "            vb_v = g.VBlock[v][0][0] if g.VBlock[v] else INF_TIME\n"
                "            load_end = ta + task.tau_load\n"
                "            if load_end > g.H or load_end >= vb_v:\n"
                "                out[v] = []\n"
                "                continue\n"
                "            max_vdep = -1\n"
                "            if v in shelters and g.AN.get(v):\n"
                "                max_vdep = max(max_vdep, g.AN[v][0][1])\n"
                "            for j in g.out[v]:\n"
                "                if best_g[j] >= 0:\n"
                "                    cand = min(best_g[j] - g.D[j], B_start[j] - 1)\n"
                "                    if cand > max_vdep:\n"
                "                        max_vdep = cand\n"
                "            if vb_v < INF_TIME:\n"
                "                max_vdep = min(max_vdep, vb_v - 1)",
                "            vb_v = INF_TIME  # MUTANT: ignored village hazard VBlock during loading & departure\n"
                "            load_end = ta + task.tau_load\n"
                "            if load_end > g.H or load_end >= vb_v:\n"
                "                out[v] = []\n"
                "                continue\n"
                "            max_vdep = -1\n"
                "            if v in shelters and g.AN.get(v):\n"
                "                max_vdep = max(max_vdep, g.AN[v][0][1])\n"
                "            for j in g.out[v]:\n"
                "                if best_g[j] >= 0:\n"
                "                    cand = min(best_g[j] - g.D[j], B_start[j] - 1)\n"
                "                    if cand > max_vdep:\n"
                "                        max_vdep = cand\n"
                "            if vb_v < INF_TIME:\n"
                "                max_vdep = min(max_vdep, vb_v - 1)",
            ),
        ),
        priority_tests=("tests/test_mutation_killers.py", "tests/test_oracle_equivalence.py", "tests/test_diagnosis.py"),
    ),
    CodeMutant(
        mutant_id="SOL_10_corrupt_same_corridor_token_merge",
        module="src/solvers.py",
        category="solvers",
        description="Invert max/min when merging repeated token for the same corridor in _merge_token",
        replacements=(
            (
                "            out.append((tc, max(tm, m_new), min(tb, b_new)))",
                "            out.append((tc, min(tm, m_new), max(tb, b_new)))",
            ),
        ),
        priority_tests=("tests/test_oracle_equivalence.py", "tests/test_mutation_killers.py"),
    ),

    # =========================================================================
    # 2. src/fleet_milp.py (9 semantic code mutants)
    # =========================================================================
    CodeMutant(
        mutant_id="MILP_01_weaken_shelter_capacity_cap",
        module="src/fleet_milp.py",
        category="fleet_milp",
        description="Weaken shelter capacity constraint to 2x cap_s in MILP and certified trip builder",
        replacements=(
            (
                "            for s, ivs_list in sh_to_vs.items():\n"
                "                cap_s = ctx.snap.shelter_meta[s].capacity\n"
                "                _add([(off_r1 + ivs, 1.0) for ivs in ivs_list], -np.inf, float(cap_s))",
                "            for s, ivs_list in sh_to_vs.items():\n"
                "                cap_s = ctx.snap.shelter_meta[s].capacity\n"
                "                _add([(off_r1 + ivs, 1.0) for ivs in ivs_list], -np.inf, float(cap_s * 2))",
            ),
            (
                "        {s: ctx.snap.shelter_meta[s].capacity for s in ctx.snap.task.shelters}\n"
                "        if shelter_constrained",
                "        {s: ctx.snap.shelter_meta[s].capacity * 2 for s in ctx.snap.task.shelters}\n"
                "        if shelter_constrained",
            ),
        ),
        priority_tests=("tests/test_fleet_milp.py", "tests/test_mutation_killers.py"),
    ),
    CodeMutant(
        mutant_id="MILP_02_drop_anti_splitting_bound",
        module="src/fleet_milp.py",
        category="fleet_milp",
        description="Drop anti-splitting resident lower bound and realistic batch check in exact shelter MILP",
        replacements=(
            (
                "                # Anti-splitting: sum_s r_{v,s} >= C_van * (sum x_v - 1) + u_v\n"
                "                ent_anti = [(col, float(C_van)) for col in cols_v] + [(off_u1 + vi, 1.0)] + [(off_r1 + ivs, -1.0) for ivs in v_vs_list]\n"
                "                _add(ent_anti, -np.inf, float(C_van))",
                "                # MUTANT: drop anti-splitting bound\n"
                "                ent_anti = [(col, float(C_van)) for col in cols_v] + [(off_u1 + vi, 1.0)] + [(off_r1 + ivs, -1.0) for ivs in v_vs_list]\n"
                "                _add(ent_anti, -np.inf, float(C_van * 100))",
            ),
            (
                "                    # Per-(v,s) exact batch lower bound (prevents fake splitting like 6+6 across two shelters!):\n"
                "                    # C_van * sum x_{v,s} - sf_rem_v * rem_{v,s} - (C_van - 1) * part_{v,s} - r_{v,s} <= 0\n"
                "                    ent_vs_lb = (\n"
                "                        [(col, float(C_van)) for col in cols_vs]\n"
                "                        + ([(off_remvs1 + idx_vs, -sf_rem_v)] if sf_rem_v > 0 else [])\n"
                "                        + [(off_part1 + idx_vs, -float(C_van - 1)), (off_r1 + idx_vs, -1.0)]\n"
                "                    )\n"
                "                    _add(ent_vs_lb, -np.inf, 0.0)",
                "                    pass  # MUTANT: dropped per-(v,s) exact batch lower bound",
            ),
            (
                "            anti_split_ok = all(\n"
                "                v_trip_res[v] >= C_van * (cnt - 1) + 1\n"
                "                for v, cnt in v_trip_cnt.items()\n"
                "                if cnt >= 2\n"
                "            )",
                "            anti_split_ok = True",
            ),
        ),
        priority_tests=("tests/test_fleet_milp.py", "tests/test_mutation_killers.py"),
    ),
    CodeMutant(
        mutant_id="MILP_03_remove_monotonicity_guard",
        module="src/fleet_milp.py",
        category="fleet_milp",
        description="Disable baseline-incumbent monotonicity safety guard in solve_exact_fleet_milp",
        replacements=(
            (
                "    if baseline_incumbent:\n"
                "        cur_key = trips_objective_key(trips, trapped_s, cfg.priority_mode)",
                "    if False and baseline_incumbent:\n"
                "        cur_key = trips_objective_key(trips, trapped_s, cfg.priority_mode)",
            ),
        ),
        priority_tests=("tests/test_mutation_killers.py", "tests/test_fleet_milp.py"),
    ),
    CodeMutant(
        mutant_id="MILP_04_corrupt_stage1_to_stage2_pickup_lock",
        module="src/fleet_milp.py",
        category="fleet_milp",
        description="Weaken Stage 1 -> Stage 2 pickup lock from P_star to 0 (allows Stage 2 to trade away pickups for villages/arrival time)",
        replacements=(
            (
                "            rlb2.append(float(P_star))\n"
                "            rub2.append(float(P_star))\n"
                "            A2 = csc_matrix((V2, (R2, C2)), shape=(rid + 1, n_vars1))",
                "            rlb2.append(0.0)\n"
                "            rub2.append(float(P_star))\n"
                "            A2 = csc_matrix((V2, (R2, C2)), shape=(rid + 1, n_vars1))",
            ),
            (
                "        rlb2.append(float(P_star))\n"
                "        rub2.append(float(P_star))\n"
                "        rid2 += 1",
                "        rlb2.append(0.0)\n"
                "        rub2.append(float(P_star))\n"
                "        rid2 += 1",
            ),
        ),
        priority_tests=("tests/test_fleet_milp.py", "tests/test_mutation_killers.py"),
    ),
    CodeMutant(
        mutant_id="MILP_05_break_lazy_detour_cut_harvest",
        module="src/fleet_milp.py",
        category="fleet_milp",
        description="Suppress lazy dynamic-detour lower-bound cut harvesting in _replay_dynamic",
        replacements=(
            (
                "                    if do_dyn > prev_lb_v:\n"
                "                        if do_dyn > lb_out(cur, v, tc):\n"
                "                            out_lb_pts[(cur, v)].append((tc, do_dyn))\n"
                "                        cuts_added += 1",
                "                    if False and do_dyn > prev_lb_v:\n"
                "                        if do_dyn > lb_out(cur, v, tc):\n"
                "                            out_lb_pts[(cur, v)].append((tc, do_dyn))\n"
                "                        cuts_added += 1",
            ),
            (
                "                if do_dyn > prev_lb_v:\n"
                "                    if do_dyn > lb_out(cur, v, tc):\n"
                "                        out_lb_pts[(cur, v)].append((tc, do_dyn))\n"
                "                    cuts_added += 1",
                "                if False and do_dyn > prev_lb_v:\n"
                "                    if do_dyn > lb_out(cur, v, tc):\n"
                "                        out_lb_pts[(cur, v)].append((tc, do_dyn))\n"
                "                    cuts_added += 1",
            ),
            (
                "                    if di_dyn > lb_in(v, s, load_end):\n"
                "                        in_lb_pts[(v, s)].append((load_end, di_dyn))\n"
                "                        cuts_added += 1",
                "                    if False and di_dyn > lb_in(v, s, load_end):\n"
                "                        in_lb_pts[(v, s)].append((load_end, di_dyn))\n"
                "                        cuts_added += 1",
            ),
            (
                "        return all_ok, certified_seqs, cuts_added + bulk_cuts_added",
                "        return all_ok, certified_seqs, 0",
            ),
        ),
        priority_tests=("tests/test_fleet_milp.py", "tests/test_mutation_killers.py"),
    ),
    CodeMutant(
        mutant_id="MILP_06_invert_stage0_trapped_equity_weight",
        module="src/fleet_milp.py",
        category="fleet_milp",
        description="Invert Stage 0a trapped-village equity objective sign (minimizing instead of maximizing)",
        replacements=(
            (
                "                for col in tu_cols:\n"
                "                    c0a[col] = -1.0",
                "                for col in tu_cols:\n"
                "                    c0a[col] = 1.0",
            ),
        ),
        priority_tests=("tests/test_fleet_milp.py", "tests/test_mutation_killers.py"),
    ),
    CodeMutant(
        mutant_id="MILP_07_skip_tail_completion_validation",
        module="src/fleet_milp.py",
        category="fleet_milp",
        description="Skip abort-safety and village hazard checks in _complete_continuous_tail",
        replacements=(
            (
                "            if load_end >= vb or load_end > H or load_end > v_lb_all.get(v, -1):\n"
                "                continue",
                "            if load_end > H:\n"
                "                continue",
            ),
            (
                "            if abort_trip_ok_fn is not None and not abort_trip_ok_fn(cur_node, tc, out_e, v, ta, load_end, best_s, best_in_e, best_arr):\n"
                "                continue",
                "            if False and abort_trip_ok_fn is not None:\n"
                "                continue",
            ),
        ),
        priority_tests=("tests/test_mutation_killers.py", "tests/test_abort_safety.py"),
    ),
    CodeMutant(
        mutant_id="MILP_08_drop_shelter_unload_dwell",
        module="src/fleet_milp.py",
        category="fleet_milp",
        description="Drop shelter unload dwell (DWELL_SHELTER_S -> 0) in MILP turnarounds and trip validator",
        replacements=(
            (
                "from .data_loader import DWELL_SHELTER_S",
                "DWELL_SHELTER_S = 0  # MUTANT: dropped shelter unload dwell",
            ),
        ),
        priority_tests=("tests/test_fleet_milp.py", "tests/test_mutation_killers.py"),
    ),
    CodeMutant(
        mutant_id="MILP_09_drop_village_trip_cap",
        module="src/fleet_milp.py",
        category="fleet_milp",
        description="Relax per-village demand trip cap M_v in Stage 1 MILP",
        replacements=(
            (
                "        # Village trip count cap <= M_v\n"
                "        for vi, v in enumerate(act_vs):\n"
                "            mv = math.ceil(ctx.snap.village_meta[v].demand_residents / C_van)\n"
                "            cols = v_tr_cols[vi]\n"
                "            if cols:\n"
                "                _add([(col, 1.0) for col in cols], -np.inf, float(mv))",
                "        # MUTANT: relaxed village trip count cap\n"
                "        for vi, v in enumerate(act_vs):\n"
                "            mv = math.ceil(ctx.snap.village_meta[v].demand_residents / C_van)\n"
                "            cols = v_tr_cols[vi]\n"
                "            if cols:\n"
                "                _add([(col, 1.0) for col in cols], -np.inf, float(mv + 5))",
            ),
        ),
        priority_tests=("tests/test_fleet_milp.py", "tests/test_mutation_killers.py"),
    ),

    # =========================================================================
    # 3. src/abort_safety.py (6 semantic code mutants)
    # =========================================================================
    CodeMutant(
        mutant_id="PNR_01_shift_pnr_plus1",
        module="src/abort_safety.py",
        category="abort_safety",
        description="Shift loading-phase PNR timestamp by +1 s (violates unheld escape tightness)",
        replacements=(
            (
                "    pnr_t = max(arrive_village_t, lb_v)\n"
                "    legs, sh_node, sh_arr = oracle.reconstruct_escape_legs(village, pnr_t, last_edge=None)",
                "    pnr_t = max(arrive_village_t, lb_v) + 1\n"
                "    legs, sh_node, sh_arr = oracle.reconstruct_escape_legs(village, pnr_t - 1, last_edge=None)",
            ),
        ),
        priority_tests=("tests/test_abort_safety.py", "tests/test_mutation_killers.py"),
    ),
    CodeMutant(
        mutant_id="PNR_02_omit_loading_phase_escape_check",
        module="src/abort_safety.py",
        category="abort_safety",
        description="Omit loading-phase escape check (always claim full_abort_safe once outbound passes)",
        replacements=(
            (
                "    lb_v = oracle.escape_leave_by(village, last_edge=None)\n"
                "    if lb_v >= load_end_t:",
                "    lb_v = oracle.escape_leave_by(village, last_edge=None)\n"
                "    if True:",
            ),
        ),
        priority_tests=("tests/test_abort_safety.py", "tests/test_mutation_killers.py"),
    ),
    CodeMutant(
        mutant_id="PNR_03_use_defended_graph_for_escape",
        module="src/abort_safety.py",
        category="abort_safety",
        description="Build EscapeOracle on defended graph g_def instead of unheld baseline g_base",
        replacements=(
            (
                "    ob = oracle_base if oracle_base is not None else EscapeOracle(g_base, sh_set)",
                "    ob = EscapeOracle(g_def, sh_set)",
            ),
        ),
        priority_tests=("tests/test_abort_safety.py", "tests/test_diagnosis.py"),
    ),
    CodeMutant(
        mutant_id="PNR_04_corrupt_accel_scaling",
        module="src/abort_safety.py",
        category="abort_safety",
        description="Corrupt fire acceleration tightening in build_conservative_escape_graph (divide by 1.0 instead of accel_alpha)",
        replacements=(
            (
                "                a_acc = t_now + max(1, int(math.floor((a - t_now) / accel_alpha)))\n"
                "                a_shf = max(1, a - early_shift_s)\n"
                "                a_new = min(a_acc, a_shf)",
                "                a_acc = a  # MUTANT: ignored accel_alpha and early_shift_s\n"
                "                a_new = a_acc",
            ),
        ),
        priority_tests=("tests/test_abort_safety.py", "tests/test_mutation_killers.py"),
    ),
    CodeMutant(
        mutant_id="PNR_05_drop_exposure_cap_check",
        module="src/abort_safety.py",
        category="abort_safety",
        description="Drop entrapment exposure cap check inside make_abort_trip_filter",
        replacements=(
            (
                "        pnr = _compute_pnr_against_oracle(traj, oracle)\n"
                "        if pnr[\"entrapment_exposure_s\"] > max_entrapment_exposure_s:\n"
                "            return False",
                "        pnr = _compute_pnr_against_oracle(traj, oracle)\n"
                "        if False and pnr[\"entrapment_exposure_s\"] > max_entrapment_exposure_s:\n"
                "            return False",
            ),
            (
                "            v_esc_lb[v] = min(g_escape.H, lb_v + max_entrapment_exposure_s)",
                "            v_esc_lb[v] = g_escape.H",
            ),
            (
                "            v_esc_lb[v] = -1 if max_entrapment_exposure_s <= 0 else g_escape.H",
                "            v_esc_lb[v] = g_escape.H",
            ),
        ),
        priority_tests=("tests/test_abort_safety.py", "tests/test_mutation_killers.py"),
    ),
    CodeMutant(
        mutant_id="PNR_06_omit_abort_witness_legs",
        module="src/abort_safety.py",
        category="abort_safety",
        description="Omit abort witness escape legs in _compute_pnr_against_oracle",
        replacements=(
            (
                "            \"abort_witness_legs\": legs,\n"
                "            \"abort_shelter_node\": sh_node,\n"
                "            \"abort_shelter_arrive_t\": sh_arr,\n"
                "            \"entrapment_exposure_s\": 0,",
                "            \"abort_witness_legs\": [],\n"
                "            \"abort_shelter_node\": sh_node,\n"
                "            \"abort_shelter_arrive_t\": sh_arr,\n"
                "            \"entrapment_exposure_s\": 0,",
            ),
            (
                "        \"abort_witness_legs\": legs,\n"
                "        \"abort_shelter_node\": sh_node,\n"
                "        \"abort_shelter_arrive_t\": sh_arr,\n"
                "        \"entrapment_exposure_s\": max(0, load_end_t - pnr_t),",
                "        \"abort_witness_legs\": [],\n"
                "        \"abort_shelter_node\": sh_node,\n"
                "        \"abort_shelter_arrive_t\": sh_arr,\n"
                "        \"entrapment_exposure_s\": max(0, load_end_t - pnr_t),",
            ),
        ),
        priority_tests=("tests/test_abort_safety.py", "tests/test_mutation_killers.py"),
    ),

    # =========================================================================
    # 4. src/diagnosis.py & src/traffic_contraflow.py (7 semantic code mutants)
    # =========================================================================
    CodeMutant(
        mutant_id="DIAG_01_swap_tier1_vs_tier2_precedence",
        module="src/diagnosis.py",
        category="diagnosis_traffic",
        description="Swap Tier 1 vs Tier 2 precedence (classify congestion-only villages as FIRE_HOLDABLE if hold_c exists)",
        replacements=(
            (
                "        elif feas_free:\n"
                "            wit_f = reconstruct_round_trip_witness(g_free, task, v, prefer_latest_vdep=False)",
                "        elif feas_free and _find_minimal_hold_unlock(v, hg_c, adm_cong, k_max=k_max, max_hold_s=max_hold_s) is None:\n"
                "            wit_f = reconstruct_round_trip_witness(g_free, task, v, prefer_latest_vdep=False)",
            ),
        ),
        priority_tests=("tests/test_diagnosis.py", "tests/test_mutation_killers.py"),
    ),
    CodeMutant(
        mutant_id="DIAG_02_misclassify_a0_burning_village",
        module="src/diagnosis.py",
        category="diagnosis_traffic",
        description="Skip a=0 already-burning check in diagnose_villages (misclassifies burning village sub-reason)",
        replacements=(
            (
                "        if burning_t0:\n"
                "            cause = CAUSE_UNHOLDABLE_CUTOFF\n"
                "            sub_reason = \"ALREADY_BURNING_AT_T0\"",
                "        if False and burning_t0:\n"
                "            cause = CAUSE_UNHOLDABLE_CUTOFF\n"
                "            sub_reason = \"ALREADY_BURNING_AT_T0\"",
            ),
        ),
        priority_tests=("tests/test_diagnosis.py", "tests/test_mutation_killers.py"),
    ),
    CodeMutant(
        mutant_id="DIAG_03_omit_single_agency_infeas_check",
        module="src/diagnosis.py",
        category="diagnosis_traffic",
        description="Skip Tier-1-only check before classifying CAUSE_JOINT_FIRE_AND_CONGESTION",
        replacements=(
            (
                "            if hold_c is not None and pnr_ok_c:\n"
                "                cause = CAUSE_FIRE_HOLDABLE",
                "            if False and hold_c is not None and pnr_ok_c:\n"
                "                cause = CAUSE_FIRE_HOLDABLE",
            ),
        ),
        priority_tests=("tests/test_diagnosis.py", "tests/test_mutation_killers.py"),
    ),
    CodeMutant(
        mutant_id="TRAF_04_drop_10min_police_arrival_buffer",
        module="src/traffic_contraflow.py",
        category="diagnosis_traffic",
        description="Drop 10-minute Police arrival safety buffer when determining Police corridor admissibility",
        replacements=(
            (
                "                admissible = (eb > 0) and (margin_fire >= buffer_s) and (pol_t + buffer_s <= eff_peak_dl)\n"
                "            else:\n"
                "                margin_fire = None\n"
                "                admissible = (pol_t + buffer_s <= eff_peak_dl)",
                "                admissible = (eb > 0) and (margin_fire >= 0) and (pol_t <= eff_peak_dl)\n"
                "            else:\n"
                "                margin_fire = None\n"
                "                admissible = (pol_t <= eff_peak_dl)",
            ),
        ),
        priority_tests=("tests/test_mutation_killers.py", "tests/test_full_loop.py"),
    ),
    CodeMutant(
        mutant_id="TRAF_05_fail_to_restore_congested_edge_speed",
        module="src/traffic_contraflow.py",
        category="diagnosis_traffic",
        description="Fail to restore congested edge travel time in police_restored_edge_time",
        replacements=(
            (
                "    target = max(int(d_free), int(round(factor * int(d_free))))\n"
                "    return min(int(d_cong), target)",
                "    return int(d_cong)  # MUTANT: no speed restoration",
            ),
        ),
        priority_tests=("tests/test_full_loop.py", "tests/test_mutation_killers.py"),
    ),
    CodeMutant(
        mutant_id="TRAF_06_break_bpr_monotonicity",
        module="src/traffic_contraflow.py",
        category="diagnosis_traffic",
        description="Invert stress-level BPR congestion scaling (breaks D_mild <= D_severe <= D_gridlock)",
        replacements=(
            (
                "        mult = 1.0 + (m_peak - 1.0) * frac",
                "        mult = 1.0 + max(0.0, 7.0 - m_peak) * frac",
            ),
        ),
        priority_tests=("tests/test_full_loop.py", "tests/test_mutation_killers.py"),
    ),
    CodeMutant(
        mutant_id="TRAF_07_drop_police_monotone_replay",
        module="src/traffic_contraflow.py",
        category="diagnosis_traffic",
        description="Disable exact dominating-graph trip replay in replay_trips_on_dominating_graph",
        replacements=(
            (
                "    if not trips:\n"
                "        return []\n"
                "    by_van: dict[int, list[CertifiedTrip]] = {}",
                "    return None  # MUTANT: disabled dominating-graph replay\n"
                "    by_van: dict[int, list[CertifiedTrip]] = {}",
            ),
        ),
        priority_tests=("tests/test_mutation_killers.py", "tests/test_full_loop.py"),
    ),

    # =========================================================================
    # 5. verify_coupled_certificate.py (5 semantic code mutants)
    # =========================================================================
    CodeMutant(
        mutant_id="VCC_01_weaken_1s_minimality_check",
        module="verify_coupled_certificate.py",
        category="verifier",
        description="Weaken 1-second minimality check to delta - 2 (accepts +1 s inflated holds)",
        replacements=(
            (
                "                    reduced[cid] = delta - 1",
                "                    reduced[cid] = max(0, delta - 2)",
            ),
        ),
        priority_tests=("tests/test_certificate_verifier.py", "tests/test_mutation_killers.py"),
    ),
    CodeMutant(
        mutant_id="VCC_02_skip_forbidden_turn_check",
        module="verify_coupled_certificate.py",
        category="verifier",
        description="Skip forbidden-turn validation inside StandaloneGraph.edge_ok",
        replacements=(
            (
                "        if last is not None and (last, j) in self.forbidden:\n"
                "            return f\"forbidden turn ({last} -> {j})\"",
                "        if False and last is not None and (last, j) in self.forbidden:\n"
                "            return f\"forbidden turn ({last} -> {j})\"",
            ),
        ),
        priority_tests=("tests/test_mutation_killers.py", "tests/test_certificate_verifier.py"),
    ),
    CodeMutant(
        mutant_id="VCC_03_skip_unheld_pnr_tightness_check",
        module="verify_coupled_certificate.py",
        category="verifier",
        description="Skip unheld PNR tightness checks (+1 s loading and next-checkpoint outbound) in verify_abort_safety_block",
        replacements=(
            (
                "        if _can_escape_from_state(g0, village, pnr_t + 1, shelters, None, back_table):\n"
                "            return False, f\"loading PNR not tight: (village={village}, t={pnr_t + 1}) is STILL escapable on unheld g0\"",
                "        if False and _can_escape_from_state(g0, village, pnr_t + 1, shelters, None, back_table):\n"
                "            return False, \"skipped\"",
            ),
            (
                "        if _can_escape_from_state(g0, un, tn, shelters, None if (k_idx + 1) == m else len_nxt, back_table):\n"
                "            return False, f\"outbound PNR not tight: next checkpoint {k_idx + 1} (node={un}, t={tn}) is STILL escapable on unheld g0\"",
                "        if False and _can_escape_from_state(g0, un, tn, shelters, None if (k_idx + 1) == m else len_nxt, back_table):\n"
                "            return False, \"skipped\"",
            ),
        ),
        priority_tests=("tests/test_abort_safety.py", "tests/test_mutation_killers.py"),
    ),
    CodeMutant(
        mutant_id="VCC_04_accept_expired_leave_by",
        module="verify_coupled_certificate.py",
        category="verifier",
        description="Skip baseline T0 mismatch check and T1 <= T0 improvement check in verify_certificate",
        replacements=(
            (
                "        if actual_T0 != T0:\n"
                "            return False, [f\"Baseline claim expires_at_T0={T0}, but independent check found exact max T_0={actual_T0}.\"]",
                "        if False and actual_T0 != T0:\n"
                "            return False, []",
            ),
            (
                "            if T1 <= T0:\n"
                "                return False, [f\"Defense witness departure T1={T1} does not improve on baseline T_0={T0}\"]",
                "            if False and T1 <= T0:\n"
                "                return False, []",
            ),
        ),
        priority_tests=("tests/test_mutation_killers.py", "tests/test_certificate_verifier.py"),
    ),
    CodeMutant(
        mutant_id="VCC_05_skip_single_agency_infeas_check",
        module="verify_coupled_certificate.py",
        category="verifier",
        description="Skip single-agency infeasibility verification for JOINT_TIER_1_2 certificates",
        replacements=(
            (
                "        if cause == \"CAUSE_JOINT_FIRE_AND_CONGESTION\" and diag.get(\"verify_single_agency_infeasible\", False):",
                "        if False and cause == \"CAUSE_JOINT_FIRE_AND_CONGESTION\" and diag.get(\"verify_single_agency_infeasible\", False):",
            ),
        ),
        priority_tests=("tests/test_full_loop.py", "tests/test_mutation_killers.py"),
    ),
]


def _apply_mutant_to_text(orig: str, mutant: CodeMutant) -> tuple[str, list[str]]:
    mutated = orig
    for old, new in mutant.replacements:
        cnt = mutated.count(old)
        if cnt != 1:
            raise ValueError(
                f"Mutant {mutant.mutant_id} target snippet matched {cnt} times (expected exactly 1) in {mutant.module}:\n{old[:160]}"
            )
        mutated = mutated.replace(old, new, 1)
    if mutated == orig:
        raise ValueError(f"Mutant {mutant.mutant_id} produced no change!")
    # Confirm valid Python AST!
    ast.parse(mutated)
    diff = list(
        difflib.unified_diff(
            orig.splitlines(),
            mutated.splitlines(),
            fromfile=f"a/{mutant.module}",
            tofile=f"b/{mutant.module}",
            n=1,
            lineterm="",
        )
    )
    return mutated, diff


def _populate_sandbox(sb: Path, include_killers: bool) -> None:
    shutil.copytree(ROOT / "src", sb / "src", ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    shutil.copytree(ROOT / "tests", sb / "tests", ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    shutil.copytree(ROOT / "scripts", sb / "scripts", ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    shutil.copy2(ROOT / "verify_coupled_certificate.py", sb / "verify_coupled_certificate.py")
    if (ROOT / "data_cache").exists():
        os.symlink(ROOT / "data_cache", sb / "data_cache")
    if not include_killers:
        kf = sb / "tests" / "test_mutation_killers.py"
        if kf.exists():
            kf.unlink()


def _verify_unmutated_sandbox(include_killers: bool) -> None:
    """Guardrail: confirm the unmutated sandbox passes pytest with 0 failures and 0 collection errors."""
    with tempfile.TemporaryDirectory(prefix="wfg_mut_baseline_") as tmp:
        sb = Path(tmp)
        _populate_sandbox(sb, include_killers)
        env = dict(os.environ)
        env["OMP_NUM_THREADS"] = "1"
        env["OPENBLAS_NUM_THREADS"] = "1"
        env["MKL_NUM_THREADS"] = "1"
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        env["PYTHONPATH"] = str(sb)
        # Verify collection + fast tests pass cleanly in the sandbox
        cmd = [sys.executable, "-m", "pytest", "--collect-only", "-q"]
        proc = subprocess.run(cmd, cwd=str(sb), env=env, capture_output=True, text=True, timeout=60)
        if proc.returncode != 0:
            raise RuntimeError(f"Unmutated sandbox failed pytest collection!\n{proc.stdout}\n{proc.stderr}")
        # Run core fast suite to verify zero import/fixture issues
        fast_tests = [
            "tests/test_certificate_verifier.py",
            "tests/test_oracle_equivalence.py",
            "tests/test_diagnosis.py",
            "tests/test_abort_safety.py",
        ]
        if include_killers and (sb / "tests" / "test_mutation_killers.py").exists():
            fast_tests.append("tests/test_mutation_killers.py")
        proc2 = subprocess.run(
            [sys.executable, "-m", "pytest", "-q"] + fast_tests,
            cwd=str(sb), env=env, capture_output=True, text=True, timeout=120,
        )
        if proc2.returncode != 0:
            raise RuntimeError(f"Unmutated sandbox failed baseline tests!\n{proc2.stdout}\n{proc2.stderr}")


def _evaluate_one_mutant(args: tuple[CodeMutant, bool]) -> dict:
    mutant, include_killers = args
    t0 = time.perf_counter()
    with tempfile.TemporaryDirectory(prefix=f"wfg_mut_{mutant.mutant_id}_") as tmp:
        sb = Path(tmp)
        _populate_sandbox(sb, include_killers)

        target_path = sb / mutant.module
        orig_text = target_path.read_text(encoding="utf-8")
        mut_text, diff_lines = _apply_mutant_to_text(orig_text, mutant)
        target_path.write_text(mut_text, encoding="utf-8")

        # Build ordered test list: targeted priority test files first, then EVERY other test file in tests/
        all_test_files = sorted(f"tests/{p.name}" for p in (sb / "tests").glob("test_*.py"))
        ordered_tests: list[str] = []
        for pt in mutant.priority_tests:
            if pt in all_test_files and pt not in ordered_tests:
                ordered_tests.append(pt)
        for tf in all_test_files:
            if tf not in ordered_tests:
                ordered_tests.append(tf)

        env = dict(os.environ)
        env["OMP_NUM_THREADS"] = "1"
        env["OPENBLAS_NUM_THREADS"] = "1"
        env["MKL_NUM_THREADS"] = "1"
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        env["PYTHONPATH"] = str(sb)

        cmd = [sys.executable, "-m", "pytest", "-x", "--tb=short", "-q", "--no-header"] + ordered_tests
        try:
            proc = subprocess.run(
                cmd,
                cwd=str(sb),
                env=env,
                capture_output=True,
                text=True,
                timeout=300,
            )
            if proc.returncode == 2:
                raise RuntimeError(f"Pytest collection/usage error (rc=2) on {mutant.mutant_id}:\n{proc.stdout}\n{proc.stderr}")
            killed = proc.returncode != 0
            out_txt = (proc.stdout or "") + "\n" + (proc.stderr or "")
            killing_test = None
            failure_excerpt = ""
            if killed:
                for line in out_txt.splitlines():
                    if line.startswith("FAILED "):
                        killing_test = line.split("FAILED ", 1)[1].split(" - ")[0].strip()
                        break
                if killing_test is None:
                    for line in out_txt.splitlines():
                        if "::test_" in line and ("FAILED" in line or "ERROR" in line):
                            killing_test = line.strip()
                            break
                tail_lines = [ln for ln in out_txt.splitlines() if ln.strip()][-10:]
                failure_excerpt = "\n".join(tail_lines)[:600]
            timed_out = False
        except subprocess.TimeoutExpired:
            killed = True
            timed_out = True
            killing_test = "TIMEOUT (300s - infinite loop / hang induced by mutant)"
            failure_excerpt = "Subprocess timed out after 300s"

    wall_s = time.perf_counter() - t0
    return {
        "mutant_id": mutant.mutant_id,
        "module": mutant.module,
        "category": mutant.category,
        "description": mutant.description,
        "killed": killed,
        "timed_out": timed_out,
        "killing_test": killing_test,
        "failure_excerpt": failure_excerpt,
        "wall_s": round(wall_s, 3),
        "diff_lines": diff_lines[:24],
    }


def _run_phase(label: str, include_killers: bool, n_workers: int) -> dict:
    t0 = time.perf_counter()
    print(f"\n[Exp I Part 2 — {label}] Evaluating {len(MUTANTS)} code-level mutants ({n_workers} workers, include_killers={include_killers})...", flush=True)
    # Pre-validate all mutant diffs AND unmutated sandbox baseline before launching workers!
    for m in MUTANTS:
        _apply_mutant_to_text((ROOT / m.module).read_text(encoding="utf-8"), m)
    _verify_unmutated_sandbox(include_killers)
    print("  [SANDBOX BASELINE VERIFIED] Unmutated sandbox passes collection & core tests cleanly.", flush=True)

    with ProcessPoolExecutor(max_workers=n_workers) as pool:
        results = list(pool.map(_evaluate_one_mutant, [(m, include_killers) for m in MUTANTS]))

    n_tot = len(results)
    n_killed = sum(1 for r in results if r["killed"])
    n_survived = n_tot - n_killed
    by_module: dict[str, dict[str, int]] = {}
    for r in results:
        bm = by_module.setdefault(r["module"], {"total": 0, "killed": 0, "survived": 0})
        bm["total"] += 1
        if r["killed"]:
            bm["killed"] += 1
        else:
            bm["survived"] += 1
        status = "KILLED" if r["killed"] else "SURVIVED"
        kt = r["killing_test"] or "NONE"
        print(f"  [{status:8s}] {r['mutant_id']:44s} ({r['wall_s']:5.1f}s) <- {kt}", flush=True)

    wall_s = time.perf_counter() - t0
    kill_score = round(100.0 * n_killed / max(1, n_tot), 2)
    print(f"  => {label}: {n_killed}/{n_tot} killed ({kill_score:.2f}%), {n_survived} survived in {wall_s:.1f}s", flush=True)
    return {
        "label": label,
        "include_killers": include_killers,
        "total_mutants": n_tot,
        "killed": n_killed,
        "survived": n_survived,
        "kill_score_pct": kill_score,
        "surviving_ids": [r["mutant_id"] for r in results if not r["killed"]],
        "by_module": by_module,
        "wall_s": round(wall_s, 3),
        "mutants": results,
    }


def main() -> int:
    ap = argparse.ArgumentParser(description="True code-level mutation testing audit for Experiment I Part 2.")
    ap.add_argument("--mode", choices=("before", "after", "both"), default="both")
    ap.add_argument("--workers", type=int, default=min(10, os.cpu_count() or 4))
    args = ap.parse_args()

    out_path = ROOT / "results" / "exp1_mutation_audit.json"
    existing = json.loads(out_path.read_text(encoding="utf-8")) if out_path.exists() else {}

    t_all = time.perf_counter()
    if args.mode in ("before", "both"):
        before_res = _run_phase("BEFORE_NEW_KILLING_TESTS", include_killers=False, n_workers=args.workers)
        existing["before_new_killing_tests"] = before_res
    if args.mode in ("after", "both"):
        after_res = _run_phase("AFTER_NEW_KILLING_TESTS", include_killers=True, n_workers=args.workers)
        existing["after_new_killing_tests"] = after_res

    existing["experiment"] = "Experiment I Part 2: True Code-Level Solver & Verifier Mutation Testing"
    existing["total_mutants_defined"] = len(MUTANTS)
    existing["last_run_wall_s"] = round(time.perf_counter() - t_all, 3)

    out_path.write_text(json.dumps(existing, indent=2, ensure_ascii=False), encoding="utf-8")
    if args.mode in ("after", "both"):
        return 0 if existing["after_new_killing_tests"]["survived"] == 0 else 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
