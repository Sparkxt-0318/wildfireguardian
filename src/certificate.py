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


def build_full_loop_certificate(
    g_cong: DynamicGraph,
    D_free: list[int],
    task: RoundTripTask,
    village: int,
    *,
    resolution_tier: str,
    diagnosis_block: dict,
    corridor_holds: dict[int, int] | None = None,
    police_corridors: dict | None = None,
    active_police_pids: list[int] | None = None,
    police_factor: float = 1.2,
    police_reach_buffer_s: int = 600,
    police_peak_deadline_s: int | None = 3600,
    ground_infeasibility: dict | None = None,
    extra_corridor_ids: list[int] | None = None,
    extra_police_pids: list[int] | None = None,
    tier3_aviation: dict | None = None,
    tier3_tra: dict | None = None,
    node_coords: dict[int, tuple[float, float]] | None = None,
    node_fire_arrival_s: dict[int, int | None] | None = None,
    event: str = "synthetic",
    snapshot: str = "",
    is_exact_minimal_delta: bool = False,
    include_abort_safety: bool = False,
    include_length_m: bool = True,
    precomputed_base_gdict: dict | None = None,
    precomputed_base_ivs: list[tuple[int, int]] | None = None,
    precomputed_oracle_base=None,
    metadata: dict | None = None,
) -> dict:
    """Build a standalone JSON certificate conforming to `wfg-coupled-defense-cert-v1`
    with Part (v) `full_loop_escalation` covering Tier 0, Tier 1, Tier 2 Police contraflow,
    Joint Tier 1+2 synergy, Ground Tiers 0-2 infeasibility proof, Tier 3 flyable Helicopter,
    Tier 3 grounded -> TRA fallback, or honest PRE_FIRE_EVAC_REQUIRED proof."""
    from .traffic_contraflow import apply_police_contraflow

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

    base_ivs = (
        precomputed_base_ivs
        if precomputed_base_ivs is not None
        else eval_round_trip_all_villages(g_cong, single_task)[village]
    )
    if base_ivs:
        T0 = base_ivs[-1][1]
        wit0 = reconstruct_round_trip_witness(g_cong, single_task, village, prefer_latest_vdep=True, target_vdep=T0)
        base_claim = {"feasible": True, "expires_at_T0": T0, "witness_at_T0": wit0}
    else:
        base_claim = {"feasible": False, "expires_at_T0": None, "witness_at_T0": None}

    holds = {int(k): int(v) for k, v in (corridor_holds or {}).items() if int(v) > 0}
    act_pids = [int(p) for p in (active_police_pids or [])]
    all_cids = sorted(set(holds.keys()) | set(int(c) for c in (extra_corridor_ids or [])))
    all_pids = sorted(set(act_pids) | set(int(p) for p in (extra_police_pids or [])))

    if precomputed_base_gdict is not None:
        gdict = dict(precomputed_base_gdict)
        corridors_map: dict[str, list[int]] = {}
        for cid in all_cids:
            if cid in g_cong.corridors:
                corridors_map[str(cid)] = list(g_cong.corridors[cid].edges)
            else:
                corridors_map[str(cid)] = [e for e, ec in enumerate(g_cong.corridor_of_edge) if ec == cid]
        gdict["corridors"] = corridors_map
    else:
        gdict = serialize_graph_for_certificate(g_cong, corridor_ids=all_cids)
        gdict["D_free"] = [int(x) for x in D_free]
        if include_length_m:
            gdict["length_m"] = [round(float(x), 2) for x in g_cong.length_m]

    pol_map: dict[str, list[int]] = {}
    pol_margins: dict[str, dict] = {}
    if police_corridors and all_pids:
        for pid in all_pids:
            pinfo = police_corridors[pid]
            pol_map[str(pid)] = list(pinfo.edges)
            if pid in act_pids:
                pol_margins[str(pid)] = {
                    "police_travel_s": pinfo.police_travel_s,
                    "earliest_block_s": pinfo.earliest_block_s,
                    "peak_deadline_s": min(g_cong.H, police_peak_deadline_s) if police_peak_deadline_s is not None else g_cong.H,
                }
    if pol_map:
        gdict["police_corridors"] = pol_map

    if node_coords:
        gdict["node_coords"] = {str(int(k)): [float(v[0]), float(v[1])] for k, v in sorted(node_coords.items())}
    if node_fire_arrival_s:
        gdict["node_fire_arrival_s"] = {
            str(int(k)): (None if v is None else int(v))
            for k, v in sorted(node_fire_arrival_s.items())
            if v is not None
        }

    is_no_ground_witness = resolution_tier in (
        "GROUND_INFEASIBLE_TIERS_0_2",
        "TIER_3_HELICOPTER",
        "TIER_3_LOCAL_TRA",
        "PRE_FIRE_EVAC_REQUIRED",
    )
    wit_def = None
    g_def = g_cong
    if not is_no_ground_witness:
        g_pol = (
            apply_police_contraflow(g_cong, D_free, police_corridors, act_pids, factor=police_factor)
            if (police_corridors and act_pids)
            else g_cong
        )
        g_def = g_pol.apply_defense(holds) if holds else g_pol
        # For TIER_0_BASELINE, reconstruct earliest operational dispatch witness (so PNR reflects real dispatch!)
        prefer_latest = bool(base_ivs) and (resolution_tier != "TIER_0_BASELINE")
        wit_def = reconstruct_round_trip_witness(g_def, single_task, village, prefer_latest_vdep=prefer_latest)
        if wit_def is None:
            raise ValueError(
                f"Could not reconstruct ground witness for village {village} under holds={holds}, police={act_pids}"
            )

    fl_block: dict = {
        "resolution_tier": resolution_tier,
        "diagnosis": dict(diagnosis_block),
    }
    if act_pids or resolution_tier in ("TIER_2_POLICE", "JOINT_TIER_1_2"):
        fl_block["tier2_police"] = {
            "active_police_corridors": act_pids,
            "emergency_lane_factor": float(police_factor),
            "police_reach_buffer_s": int(police_reach_buffer_s),
            "corridor_margins": pol_margins,
        }
    if ground_infeasibility is not None:
        fl_block["ground_infeasibility"] = dict(ground_infeasibility)
    if tier3_aviation is not None:
        fl_block["tier3_aviation"] = tier3_aviation
    if tier3_tra is not None:
        fl_block["tier3_tra"] = tier3_tra

    cert: dict = {
        "schema": "wfg-coupled-defense-cert-v1",
        "event": event,
        "snapshot": snapshot,
        "graph": gdict,
        "task": {
            "depot": task.depot,
            "depot_ready_t": task.depot_ready_t,
            "village": village,
            "tau_load": task.tau_load,
            "shelters": shelters,
        },
        "baseline_claim": base_claim,
        "defense_claim": {
            "corridor_holds": {str(int(k)): int(v) for k, v in sorted(holds.items())},
            "is_exact_minimal_delta": bool(is_exact_minimal_delta) if holds else False,
            "unlocked_departure_T1": None if wit_def is None else int(wit_def["village_depart_t"]),
            "witness_round_trip": wit_def,
        },
        "full_loop_escalation": fl_block,
    }
    if include_abort_safety and wit_def is not None:
        from .abort_safety import analyze_trip_abort_safety
        g_esc = (
            apply_police_contraflow(g_cong, D_free, police_corridors, act_pids, factor=police_factor)
            if (police_corridors and act_pids)
            else g_cong
        )
        oracle_arg = precomputed_oracle_base if (not act_pids and precomputed_oracle_base is not None) else None
        ab = analyze_trip_abort_safety(g_esc, g_def, wit_def, shelters, oracle_base=oracle_arg)
        if act_pids:
            ab["escape_graph_mode"] = "with_police"
        cert["abort_safety"] = ab
    if metadata:
        cert["metadata"] = metadata
    return cert
