"""Unit tests for standalone verify_coupled_certificate.py (zero solver imports check + mutant rejection)."""
from __future__ import annotations

import ast
import copy
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.certificate import build_coupled_certificate
from src.model import CorridorInfo, DynamicGraph, RoundTripTask
from src.solvers import solve_p3_parametric
import verify_coupled_certificate as VCC


def test_verifier_has_zero_solver_or_third_party_imports():
    """Confirm verify_coupled_certificate.py uses Python stdlib ONLY (zero solver imports)."""
    tree = ast.parse((ROOT / "verify_coupled_certificate.py").read_text(encoding="utf-8"))
    allowed_stdlib = set(sys.stdlib_module_names) | {"__future__"}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                top = alias.name.split(".")[0]
                assert top in allowed_stdlib, f"Disallowed non-stdlib import: {alias.name}"
        elif isinstance(node, ast.ImportFrom):
            assert node.level == 0, "Relative import disallowed in standalone checker"
            top = (node.module or "").split(".")[0]
            assert top in allowed_stdlib, f"Disallowed non-stdlib import: {node.module}"


def _make_2corridor_cert_fixture():
    # depot 0 --(e0, D=2, C0 blocks @ 1)--> mid 1 --(e1, D=2, open)--> village 2
    # village 2 --(e2, D=2, C1 blocks @ 5)--> shelter 3
    H = 20
    g = DynamicGraph(
        H=H, n_nodes=4,
        tail=[0, 1, 2], head=[1, 2, 3], D=[2, 2, 2],
        waitable=[True, False, True, True],
        B=[[(1, H)], [], [(5, H)]],
        A=[[], [], [(0, H)]],
        corridor_of_edge=[0, None, 1],
        corridors={
            0: CorridorInfo(0, "C0", [0], 1, 200.0, 1, 1, defendable=True),
            1: CorridorInfo(1, "C1", [2], 1, 200.0, 5, 5, defendable=True),
        },
    )
    # depot_ready_t=1 => e0 entered at t=1 (blocked at 1 => needs C0 hold >= 1), arr village at 5,
    # tau_load=2 => load_end=7, e2 entered at t=7 (blocked at 5 => needs C1 hold >= 3)!
    task = RoundTripTask(depot=0, villages=[2], tau_load=2, depot_ready_t=1, shelters=[3])
    return g, task


def test_certificate_pass_and_mutants_fail():
    g, task = _make_2corridor_cert_fixture()
    hg = solve_p3_parametric(g, task, k=2)
    assert hg.baseline_leave_by[2] is None
    assert hg.pareto_unlock_by_village[2] == {(0, 1): [(1, 3)]}

    cert = build_coupled_certificate(g, task, 2, {0: 1, 1: 3}, is_exact_minimal_delta=True)
    ok, msgs = VCC.verify_certificate(cert, check_minimality=True)
    assert ok, msgs

    # Mutant 1: reduce C1 hold by 1s (3 -> 2): witness fails!
    m1 = copy.deepcopy(cert)
    m1["defense_claim"]["corridor_holds"]["1"] = 2
    assert not VCC.verify_certificate(m1, check_minimality=True)[0]

    # Mutant 2: inflate C1 hold by +1s (3 -> 4) while claiming minimal: minimality check catches it!
    m2 = copy.deepcopy(cert)
    m2["defense_claim"]["corridor_holds"]["1"] = 4
    assert not VCC.verify_certificate(m2, check_minimality=True)[0]
    # Same inflated hold passes when is_exact_minimal_delta=False
    m2["defense_claim"]["is_exact_minimal_delta"] = False
    assert VCC.verify_certificate(m2, check_minimality=True)[0]

    # Mutant 3: corrupt loading dwell duration
    m3 = copy.deepcopy(cert)
    m3["defense_claim"]["witness_round_trip"]["load_end_t"] -= 1
    assert not VCC.verify_certificate(m3, check_minimality=True)[0]

    # Mutant 4: lie about baseline feasibility
    m4 = copy.deepcopy(cert)
    m4["baseline_claim"]["feasible"] = True
    m4["baseline_claim"]["expires_at_T0"] = 7
    assert not VCC.verify_certificate(m4, check_minimality=True)[0]
