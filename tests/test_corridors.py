"""Unit tests for Part 1 corridor abstractions (G1, G2, G3, G4)."""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.corridors import (
    build_corridors_g1,
    build_corridors_g2,
    build_corridors_g3,
    build_corridors_g4,
)
from src.model import DynamicGraph


def _make_chain_and_loop_graph() -> DynamicGraph:
    """Graph with:
    - a degree-2 bridge chain 0 -- 1 -- 2 -- 3 (village at 0, junction at 3)
    - a 2-edge parallel loop from junction 3 to shelter 6 via 4 (top) and 5 (bottom)
    All edges bidirectional, length 200 m each, threatened at various times.
    """
    H = 3600
    n = 7
    undir = [
        (0, 1, 200.0, 2000, "Valley Rd"),
        (1, 2, 200.0, 2020, "Valley Rd"),
        (2, 3, 200.0, 2040, "Valley Rd"),
        (3, 4, 200.0, 900, "North Loop"),
        (4, 6, 200.0, 950, "North Loop"),
        (3, 5, 200.0, 1500, "South Loop"),
        (5, 6, 200.0, 1550, "South Loop"),
    ]
    tail, head, D, length_m, B, rev, names = [], [], [], [], [], [], []
    for u, v, lm, bt, nm in undir:
        ef = len(tail)
        er = ef + 1
        tail.extend([u, v])
        head.extend([v, u])
        D.extend([20, 20])
        length_m.extend([lm, lm])
        B.extend([[(bt, H)], [(bt, H)]])
        rev.extend([er, ef])
        names.extend([nm, nm])
    A = [[(0, H)] if head[e] == 6 else [] for e in range(len(tail))]
    return DynamicGraph(
        H=H, n_nodes=n, tail=tail, head=head, D=D,
        waitable=[True] * n, B=B, A=A,
        length_m=length_m, reverse_edge=rev, edge_names=names,
    )


def test_g1_counts_physical_edges():
    g = _make_chain_and_loop_graph()
    g1, meta = build_corridors_g1(g)
    assert meta["n_defendable_corridors"] == 7
    assert meta["compression_ratio_vs_g1"] == 1.0


def test_g2_contracts_degree2_chains():
    g = _make_chain_and_loop_graph()
    g2, meta = build_corridors_g2(g, protected_nodes={0, 6})
    # Chain 0-1-2-3 (1 super-edge), North 3-4-6 (1 super-edge), South 3-5-6 (1 super-edge) -> 3 corridors
    assert meta["n_defendable_corridors"] == 3
    lengths = sorted(c.length_m for c in g2.corridors.values())
    assert lengths == [400.0, 400.0, 600.0]


def test_g3_respects_length_budgets():
    g = _make_chain_and_loop_graph()
    g3_250, m250 = build_corridors_g3(g, 250.0, protected_nodes={0, 6})
    g3_500, m500 = build_corridors_g3(g, 500.0, protected_nodes={0, 6})
    g3_1000, m1000 = build_corridors_g3(g, 1000.0, protected_nodes={0, 6})
    # With 200 m edges, 250 m allows 1 edge per corridor (7 corridors)
    assert m250["n_defendable_corridors"] == 7
    assert max(c.length_m for c in g3_500.corridors.values()) <= 500.0
    assert m500["n_defendable_corridors"] < m250["n_defendable_corridors"]
    assert m1000["n_defendable_corridors"] <= m500["n_defendable_corridors"]
    assert max(c.length_m for c in g3_1000.corridors.values()) <= 1000.0


def test_g4_static_vs_dynamic_bridges():
    g = _make_chain_and_loop_graph()
    # Static bridge: ONLY the 0-1-2-3 chain disconnects village 0 from shelter 6!
    g4a, ma = build_corridors_g4(g, villages=[0], shelters=[6], dynamic=False)
    assert ma["n_defendable_corridors"] == 1
    c0 = next(iter(g4a.corridors.values()))
    assert "Valley Rd" in c0.road_names

    # Dynamic bridge: once North Loop (blocked at 900s) is gone, South Loop (blocked at 1500s)
    # ALSO becomes a bridge separating village 0 from shelter 6!
    g4b, mb = build_corridors_g4(g, villages=[0], shelters=[6], dynamic=True)
    assert mb["n_defendable_corridors"] == 2
    rnames = {nm for c in g4b.corridors.values() for nm in c.road_names}
    assert "Valley Rd" in rnames and "South Loop" in rnames
