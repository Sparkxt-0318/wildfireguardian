"""JSON certificate generator for coupled corridor defense + round-trip assisted pickup.

Certificates conform to schema `wfg-coupled-defense-cert-v1` and are independently
verified by the standalone stdlib-only checker `verify_coupled_certificate.py`.
"""
from __future__ import annotations

from .model import DynamicGraph, RoundTripTask
from .solvers import eval_round_trip_all_villages, reconstruct_round_trip_witness


def serialize_graph_for_certificate(g: DynamicGraph, *, corridor_ids: list[int] | None = None) -> dict:
    """Serialize DynamicGraph into plain JSON-compatible dict for verify_coupled_certificate.py."""
    cids = sorted(g.corridors) if corridor_ids is None else sorted(set(corridor_ids))
    corridors_map: dict[str, list[int]] = {}
    for cid in cids:
        if cid in g.corridors:
            corridors_map[str(cid)] = list(g.corridors[cid].edges)
        else:
            corridors_map[str(cid)] = [e for e, ec in enumerate(g.corridor_of_edge) if ec == cid]

    return {
        "H": g.H,
        "n_nodes": g.n_nodes,
        "edges": [[g.tail[e], g.head[e], g.D[e]] for e in range(g.n_edges)],
        "waitable": [v for v, w in enumerate(g.waitable) if w],
        "forbidden": [[i, j] for i, j in sorted(g.forbidden)],
        "B": {str(e): [list(p) for p in ivs] for e, ivs in enumerate(g.B) if ivs},
        "W": {str(v): [list(p) for p in ivs] for v, ivs in enumerate(g.W) if ivs},
        "VBlock": {str(v): [list(p) for p in ivs] for v, ivs in enumerate(g.VBlock) if ivs},
        "A": {str(e): [list(p) for p in ivs] for e, ivs in enumerate(g.A) if ivs},
        "AN": {str(v): [list(p) for p in ivs] for v, ivs in g.AN.items() if ivs},
        "corridors": corridors_map,
    }


def build_coupled_certificate(
    g: DynamicGraph,
    task: RoundTripTask,
    village: int,
    corridor_holds: dict[int, int],
    *,
    event: str = "synthetic",
    snapshot: str = "",
    is_exact_minimal_delta: bool = True,
    target_vdep: int | None = None,
    metadata: dict | None = None,
    include_abort_safety: bool = False,
    g_15x: DynamicGraph | None = None,
    g_20x: DynamicGraph | None = None,
) -> dict:
    """Build a complete self-contained JSON certificate proving:
    (i)  baseline round-trip pickup is infeasible or expires at T_0, and
    (ii) delaying corridor_holds yields a valid witness round-trip route.
    """
    shelters = list(
        task.village_shelters[village]
        if (task.village_shelters is not None and village in task.village_shelters)
        else task.shelters
    )
    single_task = RoundTripTask(
        depot=task.depot,
        villages=[village],
        tau_load=task.tau_load,
        depot_ready_t=task.depot_ready_t,
        shelters=shelters,
    )

    base_ivs = eval_round_trip_all_villages(g, single_task)[village]
    if base_ivs:
        T0 = base_ivs[-1][1]
        wit0 = reconstruct_round_trip_witness(g, single_task, village, prefer_latest_vdep=True, target_vdep=T0)
        base_claim = {
            "feasible": True,
            "expires_at_T0": T0,
            "witness_at_T0": wit0,
        }
    else:
        base_claim = {
            "feasible": False,
            "expires_at_T0": None,
            "witness_at_T0": None,
        }

    g_def = g.apply_defense(corridor_holds)
    prefer_latest = bool(base_ivs) and target_vdep is None
    wit_def = reconstruct_round_trip_witness(
        g_def, single_task, village, prefer_latest_vdep=prefer_latest, target_vdep=target_vdep
    )
    if wit_def is None:
        raise ValueError(f"Could not reconstruct witness round-trip for village {village} under holds {corridor_holds}")

    cert = {
        "schema": "wfg-coupled-defense-cert-v1",
        "event": event,
        "snapshot": snapshot,
        "graph": serialize_graph_for_certificate(g, corridor_ids=list(corridor_holds.keys())),
        "task": {
            "depot": task.depot,
            "depot_ready_t": task.depot_ready_t,
            "village": village,
            "tau_load": task.tau_load,
            "shelters": shelters,
        },
        "baseline_claim": base_claim,
        "defense_claim": {
            "corridor_holds": {str(int(k)): int(v) for k, v in sorted(corridor_holds.items())},
            "is_exact_minimal_delta": bool(is_exact_minimal_delta),
            "unlocked_departure_T1": int(wit_def["village_depart_t"]),
            "witness_round_trip": wit_def,
        },
    }
    if include_abort_safety:
        from .abort_safety import analyze_trip_abort_safety
        cert["abort_safety"] = analyze_trip_abort_safety(
            g, g_def, wit_def, shelters, g_15x=g_15x, g_20x=g_20x
        )
    if metadata:
        cert["metadata"] = metadata
    return cert
