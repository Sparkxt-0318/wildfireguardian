"""Independent recomputation of every feasible departure set with the least-fixed-point worklist of
wfg/verify_certificate.py (Inst.feasible, written from the theorem, not from the solver). All exit nodes are merged
into one destination node; exit nodes have no outgoing edges, so this changes no route."""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "wfg"))
import verify_certificate as vc  # noqa: E402


def recompute(inst, exit_edges, origins):
    S = inst.n_nodes
    head = list(inst.head)
    for j in exit_edges:
        head[j] = S
    o = vc.Inst.__new__(vc.Inst)
    o.H = inst.H
    o.D = list(inst.D)
    o.tail = list(inst.tail)
    o.head = head
    o.B = {j: list(b) for j, b in enumerate(inst.B) if b}
    o.W = {v: list(w) for v, w in enumerate(inst.W) if w}
    o.forbidden = set(inst.forbidden)
    o.waitable = {v for v in range(inst.n_nodes) if inst.waitable[v]}
    o.inc, o.out = {}, {}
    for j in range(len(head)):
        o.inc.setdefault(head[j], []).append(j)
        o.out.setdefault(o.tail[j], []).append(j)
    o._cache = {}
    return {name: vc._norm(o.feasible(v, S, [(0, inst.H)], [])) for name, v in origins.items()}
