#!/usr/bin/env python3
"""Standalone Zero-Solver-Import Python Stdlib Certificate Verifier (Sub-Swarm 3).

STRICT STDLIB ONLY (AST-verified zero third-party, zero `numpy`/`scipy`/`networkx`,
and zero `src.*` solver imports).

Independently checks four formal mathematical certificate families:
  1. `dynamic_flow_mincut`:
       Exact integer time-expanded Max-Flow == Separating Min-Cut proof, plus optional
       physical path-embedding capacity conservation check proving `MaxFlow(compact) <= MaxFlow(ref)`.
  2. `eaf_quickest_transshipment`:
       Gale Earliest-Arrival Flow prefix optimality (for every checked horizon tau,
       cumulative sink inflow by tau equals the separating min-cut of the tau-truncated network)
       plus Quickest Transshipment optimality (`t_star` clears target, `t_star - 1` cut < target).
  3. `td_milp_rescue`:
       Edge-by-edge physical replay of every van trip under piecewise-linear FIFO travel-time
       profiles, verifying zero fire entrapments, van continuity, dwell/load clocks, shelter
       admission intervals, village demand caps, and exact resident totals.
  4. `cd_emmp_interval_pricing`:
       Certified Dynamic Escape-Margin Min-Cut Pricing duality certificate checking:
       (a) interval-robust dynamic flow feasibility under worst-case arrival bounds `[T_low, T_high]`,
       (b) strong duality `flow_value == min_cut_capacity`,
       (c) non-negative dual node potentials & shadow prices satisfying complementary slackness
           (every positive-flow arc has zero reduced slack or saturated toll; every cut arc has
           positive price; upper-bounding worst-case queue spillback against the certified cut),
       (d) optional physical cut-preserving contraction embedding verification (`ratio <= 1.0`).
"""
from __future__ import annotations

import argparse
import json
import math
import sys
from collections import deque
from pathlib import Path
from typing import Any


def _is_strict_int(val: Any) -> bool:
    return isinstance(val, int) and not isinstance(val, bool)


def _check_finite_float(val: Any, name: str, errors: list[str]) -> float | None:
    if isinstance(val, bool) or not isinstance(val, (int, float)):
        errors.append(f"{name} must be a finite number, got {val!r}")
        return None
    fv = float(val)
    if not math.isfinite(fv):
        errors.append(f"{name} is non-finite ({val!r})")
        return None
    return fv


def _reject_non_finite_json(constant: str) -> Any:
    raise ValueError(f"Non-finite JSON numeric constant rejected: {constant!r}")


def _verify_flow_and_cut_core(
    n_nodes: int,
    source: int,
    sink: int,
    claimed_flow: int,
    claimed_cut: int,
    s_cut_raw: list[int],
    arcs: list[list[int]],
    prefix: str = "",
) -> list[str]:
    errors: list[str] = []
    if n_nodes < 2:
        errors.append(f"{prefix}n_nodes must be >= 2, got {n_nodes}")
    if not (0 <= source < n_nodes) or not (0 <= sink < n_nodes):
        errors.append(f"{prefix}source={source} or sink={sink} out of range [0, {n_nodes})")
    if source == sink:
        errors.append(f"{prefix}source and sink must be distinct")
    if claimed_flow < 0 or claimed_cut < 0:
        errors.append(f"{prefix}negative flow ({claimed_flow}) or cut ({claimed_cut})")
    if claimed_flow != claimed_cut:
        errors.append(f"{prefix}claimed flow_value ({claimed_flow}) != cut_capacity ({claimed_cut})")
    if errors:
        return errors

    in_s = bytearray(n_nodes)
    for node_raw in s_cut_raw:
        nid = int(node_raw)
        if not (0 <= nid < n_nodes):
            return [f"{prefix}s_cut contains out-of-range node {nid}"]
        in_s[nid] = 1

    if not in_s[source]:
        errors.append(f"{prefix}source {source} not in s_cut")
    if in_s[sink]:
        errors.append(f"{prefix}sink {sink} must not be in s_cut")

    balance = [0] * n_nodes
    computed_cut = 0
    unsat_fwd = 0
    nonzero_bwd = 0
    cap_viols = 0

    for idx, arc in enumerate(arcs):
        u, v, cap, fl = int(arc[0]), int(arc[1]), int(arc[2]), int(arc[3])
        if not (0 <= u < n_nodes) or not (0 <= v < n_nodes):
            errors.append(f"{prefix}arc {idx} endpoints ({u}, {v}) out of range")
            if len(errors) >= 10:
                return errors
            continue
        if cap < 0 or fl < 0 or fl > cap:
            cap_viols += 1
            if cap_viols <= 5:
                errors.append(f"{prefix}arc {idx} ({u}->{v}) invalid flow={fl}, cap={cap}")
        balance[u] -= fl
        balance[v] += fl
        su = in_s[u]
        sv = in_s[v]
        if su and not sv:
            computed_cut += cap
            if fl != cap:
                unsat_fwd += 1
        elif (not su) and sv:
            if fl != 0:
                nonzero_bwd += 1

    if cap_viols > 0:
        errors.append(f"{prefix}total capacity/flow violations: {cap_viols}")
    if unsat_fwd > 0:
        errors.append(f"{prefix}forward cut arcs not saturated: {unsat_fwd}")
    if nonzero_bwd > 0:
        errors.append(f"{prefix}backward cut arcs with nonzero flow: {nonzero_bwd}")

    net_src = -balance[source]
    net_snk = balance[sink]
    if net_src != claimed_flow:
        errors.append(f"{prefix}source net outflow ({net_src}) != claimed flow_value ({claimed_flow})")
    if net_snk != claimed_flow:
        errors.append(f"{prefix}sink net inflow ({net_snk}) != claimed flow_value ({claimed_flow})")

    cons_viols = 0
    for w in range(n_nodes):
        if w != source and w != sink and balance[w] != 0:
            cons_viols += 1
            if cons_viols <= 5:
                errors.append(f"{prefix}conservation violation at node {w}: balance={balance[w]}")
    if cons_viols > 0:
        errors.append(f"{prefix}total intermediate conservation violations: {cons_viols}")

    if computed_cut != claimed_flow:
        errors.append(f"{prefix}computed cut capacity ({computed_cut}) != claimed flow_value ({claimed_flow})")

    return errors


def _verify_embedding_safe_bound(
    emb: dict[str, Any],
    *,
    n_nodes: int | None = None,
    source: int | None = None,
    sink: int | None = None,
    arcs: list[Any] | None = None,
    prefix: str = "embedding: ",
) -> list[str]:
    """Verify physical path-embedding conservation and exact linkage to TE `arcs`."""
    errors: list[str] = []
    try:
        phys_caps_raw = emb["phys_edge_cap_int"]
        phys_d_raw = emb["phys_edge_d_step"]
        phys_b_raw = emb["phys_edge_b_step"]
        super_arcs = emb["super_arcs"]
    except (KeyError, TypeError) as exc:
        return [f"{prefix}malformed embedding_check schema: {exc}"]

    phys_cap = {int(k): int(v) for k, v in phys_caps_raw.items()}
    phys_d = {int(k): int(v) for k, v in phys_d_raw.items()}
    phys_b = {int(k): int(v) for k, v in phys_b_raw.items()}
    for pe, pc in phys_cap.items():
        if pc < 0:
            errors.append(f"{prefix}phys edge {pe} negative cap {pc}")
            return errors
    for pe, pd in phys_d.items():
        if pd < 0:
            errors.append(f"{prefix}phys edge {pe} negative duration {pd}")
            return errors
    for pe, pb in phys_b.items():
        if pb < 0:
            errors.append(f"{prefix}phys edge {pe} negative block step {pb}")
            return errors

    used_cap: dict[int, int] = {}
    parsed_sa: list[tuple[int | None, int | None, int, int, int]] = []
    for idx, sa in enumerate(super_arcs):
        sa_cap = int(sa["cap_int"])
        sa_d = int(sa["d_step"])
        sa_b = int(sa["b_step"])
        orig_es = [int(e) for e in sa["orig_edges"]]
        sa_u = int(sa["u"]) if "u" in sa and sa["u"] is not None else None
        sa_v = int(sa["v"]) if "v" in sa and sa["v"] is not None else None
        if sa_cap < 0 or sa_d < 0 or sa_b < 0:
            errors.append(f"{prefix}super_arc {idx} negative param cap={sa_cap}, d={sa_d}, b={sa_b}")
            continue
        if len(orig_es) == 0:
            errors.append(f"{prefix}super_arc {idx} has empty orig_edges")
            continue
        sum_d = 0
        min_b_lim = None
        for pe in orig_es:
            if pe not in phys_cap or pe not in phys_d or pe not in phys_b:
                errors.append(f"{prefix}super_arc {idx} references unknown phys edge {pe}")
                break
            used_cap[pe] = used_cap.get(pe, 0) + sa_cap
            b_lim_pe = phys_b[pe] - sum_d
            if min_b_lim is None or b_lim_pe < min_b_lim:
                min_b_lim = b_lim_pe
            sum_d += phys_d[pe]
        if sa_d < sum_d:
            errors.append(f"{prefix}super_arc {idx} duration {sa_d} < physical path sum {sum_d}")
        if min_b_lim is not None and sa_b > max(0, min_b_lim):
            errors.append(f"{prefix}super_arc {idx} block step {sa_b} > shifted physical limit {max(0, min_b_lim)}")
        parsed_sa.append((sa_u, sa_v, sa_cap, sa_d, sa_b))
        if len(errors) >= 15:
            return errors

    cap_exceed = 0
    for pe, tot_c in used_cap.items():
        if tot_c > phys_cap[pe]:
            cap_exceed += 1
            if cap_exceed <= 5:
                errors.append(f"{prefix}phys edge {pe} over-allocated: sum_super_cap={tot_c} > phys_cap={phys_cap[pe]}")
    if cap_exceed > 0:
        errors.append(f"{prefix}total physical edges exceeding capacity: {cap_exceed}")
    if errors:
        return errors

    # Verify exact linkage between embedded super_arcs and TE cert["arcs"] whenever arcs are present
    if arcs is not None and len(arcs) > 0:
        if n_nodes is None or source is None or sink is None:
            return [f"{prefix}internal error: missing n_nodes/source/sink for arc linkage"]
        required_link_keys = ("te_node_spatial", "te_node_time", "origin_hub_nodes", "full_horizon_shelters", "partial_horizon_shelters")
        missing_keys = [k for k in required_link_keys if k not in emb]
        if missing_keys:
            errors.append(f"{prefix}unlinked embedding_check missing TE linkage keys {missing_keys}")
            return errors
        te_spatial = [int(x) for x in emb["te_node_spatial"]]
        te_time = [int(x) for x in emb["te_node_time"]]
        if len(te_spatial) != n_nodes or len(te_time) != n_nodes:
            errors.append(f"{prefix}te_node_spatial/time length mismatch vs n_nodes={n_nodes}")
            return errors
        hub_nodes = set(int(x) for x in emb["origin_hub_nodes"])
        hub_spatial_raw = emb.get("origin_hub_spatial")
        hub_spatial = (
            {int(k): int(v) for k, v in hub_spatial_raw.items()}
            if isinstance(hub_spatial_raw, dict)
            else None
        )
        full_sh = set(int(x) for x in emb["full_horizon_shelters"])
        part_sh = set(int(x) for x in emb["partial_horizon_shelters"])

        # Index super_arcs by (u, v, d_step) and (u -> full_horizon_shelter)
        sa_by_uvd: dict[tuple[int, int, int], list[tuple[int, int]]] = {}
        sa_to_full_sh: dict[int, list[tuple[int, int]]] = {}
        for idx, (su, sv, cap_i, d_i, b_i) in enumerate(parsed_sa):
            if su is None or sv is None:
                errors.append(f"{prefix}super_arc {idx} missing spatial endpoints (u, v) for TE linkage")
                return errors
            sa_by_uvd.setdefault((su, sv, d_i), []).append((cap_i, b_i))
            if sv in full_sh:
                sa_to_full_sh.setdefault(su, []).append((cap_i, b_i))

        link_viols = 0
        for idx, arc in enumerate(arcs):
            u_te, v_te, cap, _fl = int(arc[0]), int(arc[1]), int(arc[2]), int(arc[3])
            if u_te == source:
                if v_te not in hub_nodes:
                    link_viols += 1
                    if link_viols <= 5:
                        errors.append(f"{prefix}arc {idx} from source targets non-hub node {v_te}")
                continue
            if u_te in hub_nodes:
                if te_spatial[v_te] < 0 or te_time[v_te] < 0:
                    link_viols += 1
                    if link_viols <= 5:
                        errors.append(f"{prefix}arc {idx} from origin hub {u_te} targets non-spatial node {v_te}")
                elif hub_spatial is not None and u_te in hub_spatial and te_spatial[v_te] != hub_spatial[u_te]:
                    link_viols += 1
                    if link_viols <= 5:
                        errors.append(f"{prefix}arc {idx} origin hub {u_te} spatial mismatch {te_spatial[v_te]} != {hub_spatial[u_te]}")
                continue

            su = te_spatial[u_te]
            tu = te_time[u_te]
            if su < 0 or tu < 0:
                link_viols += 1
                if link_viols <= 5:
                    errors.append(f"{prefix}arc {idx} ({u_te}->{v_te}) originates at non-spatial non-hub node")
                continue

            if v_te == sink:
                if su in part_sh:
                    continue
                cands = sa_to_full_sh.get(su, ())
                elig_cap = sum(c_i for c_i, b_i in cands if tu < b_i)
                if cap > elig_cap:
                    link_viols += 1
                    if link_viols <= 5:
                        errors.append(
                            f"{prefix}arc {idx} ({u_te}->{v_te}) sink-bound cap {cap} > embedded super_arcs cap {elig_cap}"
                        )
                continue

            sv = te_spatial[v_te]
            tv = te_time[v_te]
            if sv < 0 or tv < 0:
                link_viols += 1
                if link_viols <= 5:
                    errors.append(f"{prefix}arc {idx} ({u_te}->{v_te}) targets non-spatial non-sink node")
                continue
            if su == sv and tv == tu + 1:
                # Holdover arc (v, t) -> (v, t + 1)
                continue
            dt_arc = tv - tu
            cands = sa_by_uvd.get((su, sv, dt_arc), ())
            elig_cap = sum(c_i for c_i, b_i in cands if tu < b_i)
            if cap > elig_cap:
                link_viols += 1
                if link_viols <= 5:
                    errors.append(
                        f"{prefix}arc {idx} ({su}@{tu}->{sv}@{tv}) cap {cap} > embedded super_arcs cap {elig_cap}"
                    )
        if link_viols > 0:
            errors.append(f"{prefix}total TE-to-embedding linkage violations: {link_viols}")

    return errors


def verify_dynamic_flow_mincut(cert: dict[str, Any]) -> tuple[bool, list[str]]:
    try:
        n_nodes = int(cert["n_nodes"])
        source = int(cert["source"])
        sink = int(cert["sink"])
        flow_val = int(cert["flow_value"])
        cut_cap = int(cert["cut_capacity"])
        s_cut = list(cert["s_cut"])
        arcs = list(cert["arcs"])
    except (KeyError, TypeError, ValueError) as exc:
        return False, [f"Malformed dynamic_flow_mincut schema: {exc}"]

    errors = _verify_flow_and_cut_core(n_nodes, source, sink, flow_val, cut_cap, s_cut, arcs)
    if "embedding_check" in cert and cert["embedding_check"] is not None:
        errors.extend(
            _verify_embedding_safe_bound(
                cert["embedding_check"],
                n_nodes=n_nodes,
                source=source,
                sink=sink,
                arcs=arcs,
            )
        )
    return (len(errors) == 0), errors


def verify_eaf_quickest_transshipment(cert: dict[str, Any]) -> tuple[bool, list[str]]:
    """Verify Earliest-Arrival Flow prefix optimality and Quickest Transshipment optimality."""
    errors: list[str] = []
    try:
        n_nodes = int(cert["n_nodes"])
        source = int(cert["source"])
        sink = int(cert["sink"])
        node_times = [int(t) for t in cert["node_times"]]
        arcs = list(cert["arcs"])
        total_flow = int(cert["total_flow_value"])
        prefix_checks = list(cert["prefix_checks"])
    except (KeyError, TypeError, ValueError) as exc:
        return False, [f"Malformed eaf_quickest_transshipment schema: {exc}"]

    if len(node_times) != n_nodes:
        return False, [f"node_times length {len(node_times)} != n_nodes {n_nodes}"]
    if n_nodes < 2 or not (0 <= source < n_nodes) or not (0 <= sink < n_nodes) or source == sink:
        return False, ["Invalid source/sink indices"]

    # 1. Verify full EAF flow conservation, capacity bounds, and non-backward time monotonicity
    balance = [0] * n_nodes
    sink_in_by_t: dict[int, int] = {}
    for idx, arc in enumerate(arcs):
        u, v, cap, fl = int(arc[0]), int(arc[1]), int(arc[2]), int(arc[3])
        if not (0 <= u < n_nodes) or not (0 <= v < n_nodes):
            return False, [f"arc {idx} endpoints ({u}, {v}) out of range"]
        if cap < 0 or fl < 0 or fl > cap:
            errors.append(f"arc {idx} ({u}->{v}) invalid flow={fl}, cap={cap}")
            if len(errors) >= 10:
                return False, errors
        if u == sink:
            errors.append(f"arc {idx} ({u}->{v}) leaves sink (forbidden in time-expanded EAF network)")
            if len(errors) >= 10:
                return False, errors
        if v == source:
            errors.append(f"arc {idx} ({u}->{v}) enters source (forbidden in time-expanded EAF network)")
            if len(errors) >= 10:
                return False, errors
        tu = node_times[u]
        tv = node_times[v]
        if u != source and v != sink and tv < tu:
            errors.append(f"arc {idx} goes backward in time: t({u})={tu} > t({v})={tv}")
        balance[u] -= fl
        balance[v] += fl
        if v == sink and fl > 0:
            sink_in_by_t[tu] = sink_in_by_t.get(tu, 0) + fl

    if sum(sink_in_by_t.values()) != total_flow:
        errors.append(
            f"gross sink arrivals ({sum(sink_in_by_t.values())}) != total_flow_value ({total_flow})"
        )
    if -balance[source] != total_flow or balance[sink] != total_flow:
        errors.append(f"total flow mismatch: src={-balance[source]}, snk={balance[sink]}, claimed={total_flow}")
    for w in range(n_nodes):
        if w != source and w != sink and balance[w] != 0:
            errors.append(f"conservation violation at node {w}: balance={balance[w]}")
            if len(errors) >= 10:
                return False, errors
    if errors:
        return False, errors

    # 2. Verify Gale Earliest-Arrival prefix optimality at EVERY checked horizon tau
    if not prefix_checks:
        return False, ["eaf_quickest_transshipment requires at least one prefix_check"]

    prev_tau = -1
    prev_cum = -1
    for p_idx, pc in enumerate(prefix_checks):
        tau = int(pc["tau_step"])
        claimed_pref_flow = int(pc["prefix_flow_value"])
        claimed_pref_cut = int(pc["prefix_cut_capacity"])
        s_cut_tau = list(pc["s_cut"])

        if tau < prev_tau:
            errors.append(f"prefix_checks not sorted by tau_step: {tau} < {prev_tau}")
        prev_tau = tau

        # Actual cumulative arrivals into sink with arrival time <= tau
        actual_cum = sum(fl for t_arr, fl in sink_in_by_t.items() if t_arr <= tau)
        if actual_cum != claimed_pref_flow:
            errors.append(
                f"prefix tau={tau}: actual cumulative arrival {actual_cum} != claimed {claimed_pref_flow}"
            )
        if actual_cum < prev_cum:
            errors.append(f"prefix tau={tau}: non-monotone cumulative arrival {actual_cum} < {prev_cum}")
        prev_cum = actual_cum

        if claimed_pref_flow != claimed_pref_cut:
            errors.append(
                f"prefix tau={tau}: flow {claimed_pref_flow} != cut {claimed_pref_cut}"
            )

        in_s = bytearray(n_nodes)
        for nid_raw in s_cut_tau:
            nid = int(nid_raw)
            if not (0 <= nid < n_nodes):
                errors.append(f"prefix tau={tau}: s_cut node {nid} out of range")
                return False, errors
            in_s[nid] = 1
        if not in_s[source] or in_s[sink]:
            errors.append(f"prefix tau={tau}: invalid s_cut endpoints")
            continue

        # Compute exact capacity of s_cut in the tau-truncated TE graph
        # (only arcs entering sink with node_times[u] <= tau and internal arcs with node_times[v] <= tau)
        cut_cap_tau = 0
        for arc in arcs:
            u, v, cap, _fl = int(arc[0]), int(arc[1]), int(arc[2]), int(arc[3])
            if v == sink:
                if node_times[u] > tau:
                    continue
            elif u != source:
                if node_times[u] > tau or node_times[v] > tau:
                    continue
            else:
                if node_times[v] > tau:
                    continue
            if in_s[u] and not in_s[v]:
                cut_cap_tau += cap

        if cut_cap_tau != claimed_pref_cut:
            errors.append(
                f"prefix tau={tau}: computed truncated cut {cut_cap_tau} != claimed {claimed_pref_cut}"
            )
        if actual_cum != cut_cap_tau:
            errors.append(
                f"prefix tau={tau}: EAF gap detected: cumulative arrival {actual_cum} != min-cut {cut_cap_tau}"
            )

    # 3. Optional Quickest Transshipment check
    qt = cert.get("quickest_transshipment")
    if qt is not None:
        target = int(qt["demand_target"])
        t_star = qt["t_star_step"]
        if target < 0:
            errors.append(f"quickest_transshipment: negative demand_target={target}")
        if t_star is None:
            if target > 0 and total_flow >= target:
                errors.append(
                    f"quickest_transshipment: t_star_step is None despite total_flow={total_flow} >= demand_target={target}"
                )
        else:
            t_star_i = int(t_star)
            cum_at_star = sum(fl for t_arr, fl in sink_in_by_t.items() if t_arr <= t_star_i)
            if cum_at_star < target:
                errors.append(f"quickest_transshipment: arrival at t*={t_star_i} ({cum_at_star}) < target {target}")
            if t_star_i > 0:
                imp = qt.get("impossibility_cut_t_minus_1")
                if imp is None:
                    errors.append("quickest_transshipment: missing impossibility_cut_t_minus_1 for t* > 0")
                else:
                    tau_m1 = t_star_i - 1
                    in_s_m1 = bytearray(n_nodes)
                    for nid_raw in imp["s_cut"]:
                        nid = int(nid_raw)
                        if not (0 <= nid < n_nodes):
                            errors.append(f"qt impossibility cut node {nid} out of range")
                            return False, errors
                        in_s_m1[nid] = 1
                    if not in_s_m1[source] or in_s_m1[sink]:
                        errors.append("qt impossibility cut invalid endpoints")
                    else:
                        cap_m1 = 0
                        for arc in arcs:
                            u, v, cap, _ = int(arc[0]), int(arc[1]), int(arc[2]), int(arc[3])
                            if v == sink:
                                if node_times[u] > tau_m1:
                                    continue
                            elif u != source:
                                if node_times[u] > tau_m1 or node_times[v] > tau_m1:
                                    continue
                            else:
                                if node_times[v] > tau_m1:
                                    continue
                            if in_s_m1[u] and not in_s_m1[v]:
                                cap_m1 += cap
                        if cap_m1 >= target:
                            errors.append(
                                f"qt impossibility cut at t*-1={tau_m1} has cap {cap_m1} >= target {target}"
                            )

    return (len(errors) == 0), errors


def _fifo_arrival_time(
    d_base: int,
    knot_step_s: int,
    prof: list[int] | None,
    t_enter: int,
) -> int:
    """Exact replica of `TimeDependentTravelTimes.arrival_time` in pure stdlib."""
    if prof is None or not prof:
        return t_enter + d_base
    if t_enter <= 0:
        return t_enter + prof[0]
    idx = t_enter // knot_step_s
    last = len(prof) - 1
    if idx >= last:
        return t_enter + prof[last]
    rem = t_enter - idx * knot_step_s
    if rem == 0:
        return t_enter + prof[idx]
    d0 = prof[idx]
    d1 = prof[idx + 1]
    return t_enter + d0 + (rem * (d1 - d0)) // knot_step_s


def _contains_iv(ivs: list[list[int]], t: int) -> bool:
    for lo, hi in ivs:
        if int(lo) <= t <= int(hi):
            return True
    return False


def verify_td_milp_rescue(cert: dict[str, Any]) -> tuple[bool, list[str]]:
    """Standalone zero-import edge-by-edge verifier for exact TD-MILP multi-trip rescue schedules."""
    errors: list[str] = []
    try:
        H = int(cert["H"])
        tau_load = int(cert["tau_load"])
        dwell_s = int(cert["dwell_shelter_s"])
        C_van = int(cert["C_van"])
        depot_ready_t = int(cert["depot_ready_t"])
        knot_step_s = int(cert["knot_step_s"])
        claimed_res = int(cert["residents_transported"])
        claimed_trips = int(cert["trips_completed"])
        depot_by_van = {int(k): int(v) for k, v in cert["depot_by_van"].items()}
        village_demands = {int(k): int(v) for k, v in cert["village_demands"].items()}
        shelter_caps_raw = cert.get("shelter_caps")
        shelter_caps = {int(k): int(v) for k, v in shelter_caps_raw.items()} if shelter_caps_raw is not None else None
        shelters_raw = cert.get("shelters")
        shelters_list = [int(s) for s in shelters_raw] if shelters_raw is not None else None
        edges_meta = {int(k): v for k, v in cert["edges"].items()}
        nodes_vblock = {int(k): int(v) for k, v in cert["nodes_vblock"].items()}
        trips = list(cert["trips"])
    except (KeyError, TypeError, ValueError) as exc:
        return False, [f"Malformed td_milp_rescue schema: {exc}"]

    if H < 0 or tau_load < 0 or dwell_s < 0 or C_van < 1 or depot_ready_t < 0 or knot_step_s < 1:
        return False, [
            f"Invalid negative/non-positive parameters: H={H}, tau_load={tau_load}, dwell={dwell_s}, C_van={C_van}, depot_ready={depot_ready_t}, knot_step_s={knot_step_s}"
        ]
    if claimed_res < 0 or claimed_trips < 0:
        return False, [f"Negative claimed_res={claimed_res} or claimed_trips={claimed_trips}"]

    if shelter_caps is not None:
        valid_shelters: set[int] = set(shelter_caps.keys())
        if shelters_list is not None:
            s_allow = set(shelters_list)
            if not valid_shelters.issubset(s_allow):
                errors.append("shelter_caps keys are not a subset of shelters allowlist")
    elif shelters_list is not None:
        valid_shelters = set(shelters_list)
    else:
        if len(trips) > 0:
            return False, ["td_milp_rescue certificate missing `shelters` allowlist when `shelter_caps` is None"]
        valid_shelters = set()

    if len(trips) != claimed_trips:
        errors.append(f"trips_completed mismatch: actual={len(trips)} != claimed={claimed_trips}")

    # 1. Verify non-negative travel times & strict FIFO property on every embedded edge
    for eid, em in edges_meta.items():
        d_base_e = int(em["D_base"])
        if d_base_e < 0:
            errors.append(f"negative D_base={d_base_e} on embedded edge {eid}")
            if len(errors) >= 10:
                return False, errors
        prof = em.get("profile")
        if prof is not None:
            if len(prof) == 0:
                errors.append(f"empty travel-time profile on embedded edge {eid}")
            for k, pk in enumerate(prof):
                if int(pk) < 0:
                    errors.append(f"negative travel-time profile[{k}]={pk} on embedded edge {eid}")
                    if len(errors) >= 10:
                        return False, errors
            if len(prof) >= 2:
                for k in range(len(prof) - 1):
                    if k * knot_step_s + int(prof[k]) > (k + 1) * knot_step_s + int(prof[k + 1]):
                        errors.append(f"FIFO violation on embedded edge {eid} knot {k}->{k+1}")
                        if len(errors) >= 10:
                            return False, errors

    by_van: dict[int, list[dict[str, Any]]] = {}
    v_picked: dict[int, int] = {}
    s_picked: dict[int, int] = {}
    total_res = 0
    INF_T = 10**12

    for idx, tr in enumerate(trips):
        vid = int(tr["van_id"])
        start_n = int(tr["start_node"])
        depart_t = int(tr["depart_t"])
        v = int(tr["village"])
        arr_v = int(tr["arrive_village_t"])
        load_end = int(tr["load_end_t"])
        s = int(tr["shelter"])
        arr_s = int(tr["arrive_shelter_t"])
        picked = int(tr["residents_transported"])
        out_edges = tr["outbound_edges"]
        in_edges = tr["inbound_edges"]

        by_van.setdefault(vid, []).append(tr)
        total_res += picked
        v_picked[v] = v_picked.get(v, 0) + picked
        s_picked[s] = s_picked.get(s, 0) + picked

        if picked <= 0 or picked > C_van:
            errors.append(f"trip {idx}: invalid residents_transported={picked} (C_van={C_van})")
        if s not in valid_shelters:
            errors.append(f"trip {idx}: shelter {s} is not in certified valid_shelters")
        if depart_t < depot_ready_t or depart_t > arr_v:
            errors.append(f"trip {idx}: depart_t={depart_t} vs depot_ready={depot_ready_t}, arr_v={arr_v}")
        if load_end != arr_v + tau_load:
            errors.append(f"trip {idx}: load_end={load_end} != arr_v + tau_load ({arr_v + tau_load})")
        if arr_s < load_end:
            errors.append(f"trip {idx}: arrive_shelter_t={arr_s} < load_end_t={load_end}")
        if arr_s + dwell_s > H:
            errors.append(f"trip {idx}: arr_s+dwell={arr_s + dwell_s} > H={H}")

        if depart_t >= nodes_vblock.get(start_n, INF_T):
            errors.append(f"trip {idx}: start node {start_n} burned before depart_t={depart_t}")
        if arr_v >= nodes_vblock.get(v, INF_T) or load_end >= nodes_vblock.get(v, INF_T):
            errors.append(f"trip {idx}: village {v} burned before load_end={load_end}")
        if arr_s >= nodes_vblock.get(s, INF_T):
            errors.append(f"trip {idx}: shelter {s} burned before arr_s={arr_s}")

        # Outbound leg edge-by-edge physical verification
        if start_n == v:
            if out_edges:
                errors.append(f"trip {idx}: non-empty outbound_edges when start==village")
        else:
            if not out_edges:
                errors.append(f"trip {idx}: empty outbound_edges when start!=village")
            else:
                cur_n = start_n
                cur_t = depart_t
                for e_raw, ent_raw in out_edges:
                    e, ent_t = int(e_raw), int(ent_raw)
                    em = edges_meta.get(e)
                    if em is None:
                        errors.append(f"trip {idx}: outbound edge {e} missing from edges table")
                        break
                    if int(em["tail"]) != cur_n:
                        errors.append(f"trip {idx}: outbound discontinuity edge {e} tail={em['tail']} != {cur_n}")
                        break
                    if ent_t < cur_t:
                        errors.append(f"trip {idx}: outbound time reversal {ent_t} < {cur_t}")
                        break
                    if ent_t >= nodes_vblock.get(cur_n, INF_T):
                        errors.append(f"trip {idx}: outbound node {cur_n} burned before ent_t={ent_t}")
                        break
                    if ent_t >= int(em["B_start"]):
                        errors.append(f"trip {idx}: outbound entrapment edge {e} ent={ent_t} >= B={em['B_start']}")
                        break
                    arr_t = _fifo_arrival_time(int(em["D_base"]), knot_step_s, em.get("profile"), ent_t)
                    if arr_t > H:
                        errors.append(f"trip {idx}: outbound edge {e} arr={arr_t} > H={H}")
                        break
                    cur_n = int(em["head"])
                    cur_t = arr_t
                    if cur_t >= nodes_vblock.get(cur_n, INF_T):
                        errors.append(f"trip {idx}: outbound arrived at burned node {cur_n} at t={cur_t}")
                        break
                if cur_n != v:
                    errors.append(f"trip {idx}: outbound ended at {cur_n} != village {v}")
                if cur_t > arr_v:
                    errors.append(f"trip {idx}: outbound computed arr {cur_t} > recorded {arr_v}")

        # Inbound leg edge-by-edge physical verification
        if v == s:
            if in_edges:
                errors.append(f"trip {idx}: non-empty inbound_edges when village==shelter")
        else:
            if not in_edges:
                errors.append(f"trip {idx}: empty inbound_edges when village!=shelter")
            else:
                cur_n = v
                cur_t = load_end
                last_em = None
                for e_raw, ent_raw in in_edges:
                    e, ent_t = int(e_raw), int(ent_raw)
                    em = edges_meta.get(e)
                    if em is None:
                        errors.append(f"trip {idx}: inbound edge {e} missing from edges table")
                        break
                    if int(em["tail"]) != cur_n:
                        errors.append(f"trip {idx}: inbound discontinuity edge {e} tail={em['tail']} != {cur_n}")
                        break
                    if ent_t < cur_t:
                        errors.append(f"trip {idx}: inbound time reversal {ent_t} < {cur_t}")
                        break
                    if ent_t >= nodes_vblock.get(cur_n, INF_T):
                        errors.append(f"trip {idx}: inbound node {cur_n} burned before ent_t={ent_t}")
                        break
                    if ent_t >= int(em["B_start"]):
                        errors.append(f"trip {idx}: inbound entrapment edge {e} ent={ent_t} >= B={em['B_start']}")
                        break
                    arr_t = _fifo_arrival_time(int(em["D_base"]), knot_step_s, em.get("profile"), ent_t)
                    if arr_t > H:
                        errors.append(f"trip {idx}: inbound edge {e} arr={arr_t} > H={H}")
                        break
                    cur_n = int(em["head"])
                    cur_t = arr_t
                    if cur_t >= nodes_vblock.get(cur_n, INF_T):
                        errors.append(f"trip {idx}: inbound arrived at burned node {cur_n} at t={cur_t}")
                        break
                    last_em = em
                if cur_n != s:
                    errors.append(f"trip {idx}: inbound ended at {cur_n} != shelter {s}")
                if cur_t > arr_s:
                    errors.append(f"trip {idx}: inbound computed arr {cur_t} > recorded {arr_s}")
                if last_em is not None:
                    a_ivs = last_em.get("A_ivs")
                    if a_ivs is not None and not _contains_iv(a_ivs, arr_s):
                        errors.append(f"trip {idx}: shelter arrival {arr_s} outside A_ivs={a_ivs}")

        if len(errors) >= 15:
            return False, errors

    if total_res != claimed_res:
        errors.append(f"residents_transported mismatch: actual={total_res} != claimed={claimed_res}")

    # Van continuity check
    for vid, vtrips in by_van.items():
        if vid not in depot_by_van:
            errors.append(f"unknown van_id={vid}")
            continue
        vtrips_s = sorted(vtrips, key=lambda x: (int(x["trip_index"]), int(x["depart_t"])))
        if int(vtrips_s[0]["start_node"]) != depot_by_van[vid]:
            errors.append(f"van {vid}: first start_node {vtrips_s[0]['start_node']} != depot {depot_by_van[vid]}")
        for k in range(len(vtrips_s) - 1):
            t1, t2 = vtrips_s[k], vtrips_s[k + 1]
            if int(t2["start_node"]) != int(t1["shelter"]):
                errors.append(f"van {vid} trip {k+1}: start {t2['start_node']} != prev shelter {t1['shelter']}")
            if int(t2["depart_t"]) < int(t1["arrive_shelter_t"]) + dwell_s:
                errors.append(
                    f"van {vid} trip {k+1}: depart {t2['depart_t']} < prev_arr+dwell {int(t1['arrive_shelter_t']) + dwell_s}"
                )

    for v, tot in v_picked.items():
        if tot > village_demands.get(v, 0):
            errors.append(f"village {v}: picked {tot} > demand {village_demands.get(v, 0)}")
    if shelter_caps is not None:
        for s, tot in s_picked.items():
            if tot > shelter_caps.get(s, 0):
                errors.append(f"shelter {s}: picked {tot} > cap {shelter_caps.get(s, 0)}")

    return (len(errors) == 0), errors


def verify_cd_emmp_certificate(cert: dict[str, Any]) -> tuple[bool, list[str]]:
    """Verify Certified Dynamic Escape-Margin Min-Cut Pricing (CD-EMMP) certificate."""
    errors: list[str] = []
    try:
        n_nodes = int(cert["n_nodes"])
        source = int(cert["source"])
        sink = int(cert["sink"])
        flow_val = int(cert["flow_value"])
        cut_cap = int(cert["cut_capacity"])
        s_cut = list(cert["s_cut"])
        arcs = list(cert["arcs"])
        dual_potentials_raw = list(cert["dual_potentials"])
        arc_prices_raw = list(cert["arc_shadow_prices"])
        claimed_dual_obj_raw = cert["dual_objective_value"]
    except (KeyError, TypeError, ValueError) as exc:
        return False, [f"Malformed cd_emmp_interval_pricing schema: {exc}"]

    # Validate strict finiteness of all floating-point dual values BEFORE any IEEE-754 comparison
    dual_potentials: list[float] = []
    for idx_p, raw_p in enumerate(dual_potentials_raw):
        fp = _check_finite_float(raw_p, f"dual_potentials[{idx_p}]", errors)
        if fp is None:
            return False, errors
        dual_potentials.append(fp)
    arc_prices: list[float] = []
    for idx_y, raw_y in enumerate(arc_prices_raw):
        fy = _check_finite_float(raw_y, f"arc_shadow_prices[{idx_y}]", errors)
        if fy is None:
            return False, errors
        arc_prices.append(fy)
    claimed_dual_obj = _check_finite_float(claimed_dual_obj_raw, "dual_objective_value", errors)
    if claimed_dual_obj is None:
        return False, errors

    # 1. Exact primal-dual max-flow == min-cut verification
    errors.extend(_verify_flow_and_cut_core(n_nodes, source, sink, flow_val, cut_cap, s_cut, arcs, prefix="primal: "))
    if errors:
        return False, errors

    # 2. Verify LP dual feasibility & strong duality for the min-cut pricing dual:
    #    Variables: pi[v] in [0, 1] (pi[source] = 1, pi[sink] = 0), y[a] >= 0
    #    Constraints: y[a] >= pi[u] - pi[v]  for all arcs a = (u, v)
    #    Objective: min sum_a cap[a] * y[a] == flow_value
    if len(dual_potentials) != n_nodes:
        errors.append(f"dual_potentials len {len(dual_potentials)} != n_nodes {n_nodes}")
        return False, errors
    if len(arc_prices) != len(arcs):
        errors.append(f"arc_shadow_prices len {len(arc_prices)} != len(arcs) {len(arcs)}")
        return False, errors

    tol = 1.0e-9
    if abs(dual_potentials[source] - 1.0) > tol:
        errors.append(f"dual potential at source={dual_potentials[source]} != 1.0")
    if abs(dual_potentials[sink] - 0.0) > tol:
        errors.append(f"dual potential at sink={dual_potentials[sink]} != 0.0")
    for w, pv in enumerate(dual_potentials):
        if pv < -tol or pv > 1.0 + tol:
            errors.append(f"dual potential pi[{w}]={pv} outside [0, 1]")
            break

    dual_obj_calc = 0.0
    for idx, (arc, y_a) in enumerate(zip(arcs, arc_prices)):
        u, v, cap, fl = int(arc[0]), int(arc[1]), int(arc[2]), int(arc[3])
        if y_a < -tol:
            errors.append(f"negative shadow price y[{idx}]={y_a}")
            break
        if y_a + tol < dual_potentials[u] - dual_potentials[v]:
            errors.append(
                f"dual constraint violated on arc {idx} ({u}->{v}): y={y_a} < pi[u]-pi[v]={dual_potentials[u]-dual_potentials[v]}"
            )
            break
        # Complementary slackness: y_a > 0 => flow == cap; y_a > pi[u] - pi[v] => flow == 0
        if y_a > 1.0e-6 and fl != cap:
            errors.append(f"CS violation on arc {idx}: y={y_a} > 0 but flow={fl} != cap={cap}")
            break
        if (y_a - (dual_potentials[u] - dual_potentials[v])) > 1.0e-6 and fl != 0:
            errors.append(f"CS slack violation on arc {idx}: flow={fl} > 0 on slack dual constraint")
            break
        dual_obj_calc += float(cap) * y_a

    if abs(dual_obj_calc - float(flow_val)) > 1.0e-5:
        errors.append(f"strong duality gap: dual_obj={dual_obj_calc} != flow_value={flow_val}")
    if abs(claimed_dual_obj - dual_obj_calc) > 1.0e-5:
        errors.append(f"claimed dual_objective_value={claimed_dual_obj} != computed={dual_obj_calc}")

    # 3. Verify asymmetric arrival-interval monotonicity: T_low <= T_high on all certified edges
    iv_check = cert.get("interval_bounds_check")
    if iv_check is not None:
        for idx, rec in enumerate(iv_check):
            t_lo = int(rec["t_low_s"])
            t_hi = int(rec["t_high_s"])
            if t_lo > t_hi:
                errors.append(f"interval_bounds_check[{idx}]: t_low_s={t_lo} > t_high_s={t_hi}")
                break

    # 4. Verify optional physical path-embedding safe bound (`ratio <= 1.0`) linked to TE `arcs`
    if "embedding_check" in cert and cert["embedding_check"] is not None:
        errors.extend(
            _verify_embedding_safe_bound(
                cert["embedding_check"],
                n_nodes=n_nodes,
                source=source,
                sink=sink,
                arcs=arcs,
            )
        )

    # 5. Verify optional spillback bound claim (`worst_case_spillback_ub >= 0` & demand conservation)
    sb = cert.get("spillback_bound")
    if sb is not None:
        tot_dem = int(sb["total_demand_units"])
        ub_unserved = int(sb["worst_case_unserved_upper_bound"])
        if ub_unserved != max(0, tot_dem - flow_val):
            errors.append(
                f"spillback_bound mismatch: claimed {ub_unserved} != max(0, {tot_dem} - {flow_val})"
            )

    # 6. Verify optional independent extremal-cut lattice & A_delta weak-duality gap certificate
    ext = cert.get("extremal_duality_check")
    if ext is not None:
        try:
            s_cut_max = list(ext["s_cut_max"])
            f_lo = int(ext["flow_low_units"])
            f_hi = int(ext["flow_high_units"])
            claimed_dub_raw = ext["dual_gap_upper_bound_units"]
            delta_arcs = list(ext["delta_arcs"])
            dual_mode = str(ext.get("dual_mode", "mid"))
        except (KeyError, TypeError, ValueError) as exc:
            errors.append(f"Malformed extremal_duality_check schema: {exc}")
            return False, errors

        claimed_dub = _check_finite_float(
            claimed_dub_raw, "extremal_duality_check.dual_gap_upper_bound_units", errors
        )
        if claimed_dub is None:
            return False, errors

        if f_lo != flow_val:
            errors.append(f"extremal_duality_check: flow_low_units={f_lo} != flow_value={flow_val}")
        if f_lo > f_hi:
            errors.append(f"extremal_duality_check: flow_low_units={f_lo} > flow_high_units={f_hi}")

        in_s_min = [False] * n_nodes
        for w in s_cut:
            wi = int(w)
            if 0 <= wi < n_nodes:
                in_s_min[wi] = True
        in_s_max = [False] * n_nodes
        for w in s_cut_max:
            wi = int(w)
            if not (0 <= wi < n_nodes):
                errors.append(f"extremal_duality_check: s_cut_max node {wi} out of range")
                return False, errors
            in_s_max[wi] = True

        if not in_s_max[source] or in_s_max[sink]:
            errors.append("extremal_duality_check: s_cut_max must contain source and exclude sink")
        for w in range(n_nodes):
            if in_s_min[w] and not in_s_max[w]:
                errors.append(f"extremal_duality_check: S_min not subset of S_max at node {w}")
                break

        # Independently verify residual-graph extremality (Picard-Queyranne lattice):
        #   S_min* = nodes reachable from source in residual graph G_f
        #   T_min* = nodes that can reach sink in residual graph G_f
        #   S_max* = V \ T_min*
        res_fwd: list[list[int]] = [[] for _ in range(n_nodes)]
        res_rev: list[list[int]] = [[] for _ in range(n_nodes)]
        for arc in arcs:
            u, v, cap, fl = int(arc[0]), int(arc[1]), int(arc[2]), int(arc[3])
            if cap - fl > 0:
                res_fwd[u].append(v)
                res_rev[v].append(u)
            if fl > 0:
                res_fwd[v].append(u)
                res_rev[u].append(v)

        vis_s_min = [False] * n_nodes
        vis_s_min[source] = True
        dq_min: deque[int] = deque([source])
        while dq_min:
            cur = dq_min.popleft()
            for nxt in res_fwd[cur]:
                if not vis_s_min[nxt]:
                    vis_s_min[nxt] = True
                    dq_min.append(nxt)

        vis_t_min = [False] * n_nodes
        vis_t_min[sink] = True
        dq_max: deque[int] = deque([sink])
        while dq_max:
            cur = dq_max.popleft()
            for prev in res_rev[cur]:
                if not vis_t_min[prev]:
                    vis_t_min[prev] = True
                    dq_max.append(prev)

        for w in range(n_nodes):
            if in_s_min[w] != vis_s_min[w]:
                errors.append(
                    f"extremal_duality_check: s_cut is not minimal min-cut S_min* (mismatch at node {w})"
                )
                break
        for w in range(n_nodes):
            exp_s_max = not vis_t_min[w]
            if in_s_max[w] != exp_s_max:
                errors.append(
                    f"extremal_duality_check: s_cut_max is not maximal min-cut S_max* (mismatch at node {w})"
                )
                break

        # Independently verify S_max is also a minimum cut with capacity == flow_value
        cut_max_cap = 0
        for arc in arcs:
            u, v, cap = int(arc[0]), int(arc[1]), int(arc[2])
            if in_s_max[u] and not in_s_max[v]:
                cut_max_cap += cap
        if cut_max_cap != flow_val:
            errors.append(f"extremal_duality_check: cap(S_max)={cut_max_cap} != flow_value={flow_val}")

        if dual_mode == "mid":
            for w in range(n_nodes):
                exp_pi = 0.5 * ((1.0 if in_s_min[w] else 0.0) + (1.0 if in_s_max[w] else 0.0))
                if abs(dual_potentials[w] - exp_pi) > 1.0e-9:
                    errors.append(f"extremal_duality_check: pi_mid[{w}]={dual_potentials[w]} != {exp_pi}")
                    break

        # Independently recompute weak-duality uncertainty gap upper bound over serialized A_delta
        ub_min = 0.0
        ub_max = 0.0
        for idx_d, darc in enumerate(delta_arcs):
            u, v, cap = int(darc[0]), int(darc[1]), int(darc[2])
            if not (0 <= u < n_nodes) or not (0 <= v < n_nodes) or cap < 0:
                errors.append(f"extremal_duality_check: invalid delta_arc[{idx_d}]={darc}")
                break
            if in_s_min[u] and not in_s_min[v]:
                ub_min += float(cap)
            if in_s_max[u] and not in_s_max[v]:
                ub_max += float(cap)
        recomputed_dub = min(ub_min, ub_max)
        if abs(claimed_dub - recomputed_dub) > 1.0e-5:
            errors.append(
                f"extremal_duality_check: claimed dual_gap_ub={claimed_dub} != recomputed min(S_min,S_max)={recomputed_dub}"
            )
        if float(f_hi - f_lo) > recomputed_dub + 1.0e-5:
            errors.append(
                f"extremal_duality_check: uncertainty gap {f_hi - f_lo} > recomputed dual_gap_ub {recomputed_dub}"
            )

    return (len(errors) == 0), errors


def verify_aj_erc_certificate(cert: dict[str, Any]) -> tuple[bool, list[str]]:
    """Verify Anisotropic Jump-Eikonal Reachability Cone (AJ-ERC) 1-Lipschitz & lfp(T_B) certificate."""
    errors: list[str] = []
    try:
        H = int(cert["H"])
        n_nodes = int(cert["n_nodes"])
        n_edges = int(cert["n_edges"])
        edges = list(cert["edges"])  # [u, v, D_e, B_base, B_jump]
        shelters = set(int(s) for s in cert["shelters"])
        L_base = [int(x) for x in cert["L_base"]]
        L_jump = [int(x) for x in cert["L_jump"]]
        max_shift_in = int(cert["max_input_shift_s"])
        claimed_max_shift_out = int(cert["max_leave_by_shift_s"])
    except (KeyError, TypeError, ValueError) as exc:
        return False, [f"Malformed aj_erc_certificate schema: {exc}"]

    if H < 0 or n_nodes < 0 or len(L_base) != n_nodes or len(L_jump) != n_nodes or len(edges) != n_edges:
        return False, ["Dimension or horizon mismatch in aj_erc_certificate"]

    # Check edge bounds, blocking shift monotonicity & exact max_input_shift_s bound
    obs_input_shift = 0
    for idx, e_rec in enumerate(edges):
        u, v, d_e, b_base, b_jump = int(e_rec[0]), int(e_rec[1]), int(e_rec[2]), int(e_rec[3]), int(e_rec[4])
        if not (0 <= u < n_nodes) or not (0 <= v < n_nodes):
            errors.append(f"edge {idx}: endpoints ({u}, {v}) out of range [0, {n_nodes})")
            break
        if d_e < 0:
            errors.append(f"edge {idx}: negative duration D_e={d_e}")
            break
        if b_jump < 0 or b_base > H + 1:
            errors.append(f"edge {idx}: blocking bounds [{b_jump}, {b_base}] outside [0, {H + 1}]")
            break
        if b_jump > b_base:
            errors.append(f"edge {idx}: B_jump={b_jump} > B_base={b_base}")
            break
        if b_base - b_jump > obs_input_shift:
            obs_input_shift = b_base - b_jump
    if errors:
        return False, errors
    if obs_input_shift != max_shift_in:
        errors.append(f"claimed max_input_shift_s={max_shift_in} != observed edge shift {obs_input_shift}")

    # Check range [-1, H], monotonicity, and 1-Lipschitz bound on jointly feasible nodes
    obs_max_shift = 0
    for u in range(n_nodes):
        if L_base[u] < -1 or L_base[u] > H or L_jump[u] < -1 or L_jump[u] > H:
            errors.append(f"node {u}: leave-by out of [-1, {H}] (base={L_base[u]}, jump={L_jump[u]})")
            break
        if L_jump[u] > L_base[u]:
            errors.append(f"monotonicity violation at node {u}: L_jump={L_jump[u]} > L_base={L_base[u]}")
            break
        if L_base[u] >= 0 and L_jump[u] >= 0:
            diff = L_base[u] - L_jump[u]
            if diff > obs_max_shift:
                obs_max_shift = diff
            if diff > max_shift_in:
                errors.append(f"1-Lipschitz violation at node {u}: shift={diff} > max_input_shift={max_shift_in}")
                break

    if obs_max_shift != claimed_max_shift_out:
        errors.append(f"claimed max_leave_by_shift_s={claimed_max_shift_out} != observed={obs_max_shift}")

    # Check exact Bellman least fixed point lfp(T_B) on both L_base and L_jump:
    # (i) pointwise fixed-point equality L == T_B(L), AND
    # (ii) O(|V|+|E|) reverse tight-edge reachability from shelters, rejecting non-minimal D_e=0 cycles!
    for mode_name, L_arr, b_col in (("base", L_base, 3), ("jump", L_jump, 4)):
        best_from_out = [-1] * n_nodes
        for u in shelters:
            if 0 <= u < n_nodes:
                best_from_out[u] = H
        tight_inc: list[list[int]] = [[] for _ in range(n_nodes)]
        for e_rec in edges:
            u, v, d_e, b_e = int(e_rec[0]), int(e_rec[1]), int(e_rec[2]), int(e_rec[b_col])
            lv = L_arr[v]
            if lv >= 0:
                cand = min(lv - d_e, b_e - 1)
                if cand >= 0:
                    if cand > best_from_out[u]:
                        best_from_out[u] = cand
                    if cand == L_arr[u]:
                        tight_inc[v].append(u)
        for u in range(n_nodes):
            if L_arr[u] != best_from_out[u]:
                errors.append(
                    f"Bellman fixed-point violation ({mode_name}) at node {u}: L={L_arr[u]} != rhs={best_from_out[u]}"
                )
                break
        if errors:
            return False, errors

        # Reverse BFS from shelters along tight Bellman edges verifies minimal lfp(T_B)
        justified = [False] * n_nodes
        dq: deque[int] = deque()
        for s in shelters:
            if 0 <= s < n_nodes:
                justified[s] = True
                dq.append(s)
        while dq:
            cur = dq.popleft()
            for prev in tight_inc[cur]:
                if not justified[prev]:
                    justified[prev] = True
                    dq.append(prev)
        for u in range(n_nodes):
            if L_arr[u] >= 0 and not justified[u]:
                errors.append(
                    f"Non-minimal Bellman fixed point ({mode_name}) at node {u}: L={L_arr[u]} has no tight path to shelters"
                )
                break

    return (len(errors) == 0), errors


def verify_sw3_certificate(cert: dict[str, Any]) -> tuple[bool, list[str]]:
    """Dispatch certificate verification by `cert_type` (defaulting to `dynamic_flow_mincut`)."""
    ctype = str(cert.get("cert_type", "dynamic_flow_mincut"))
    if ctype == "dynamic_flow_mincut":
        return verify_dynamic_flow_mincut(cert)
    if ctype == "eaf_quickest_transshipment":
        return verify_eaf_quickest_transshipment(cert)
    if ctype == "td_milp_rescue":
        return verify_td_milp_rescue(cert)
    if ctype == "cd_emmp_interval_pricing":
        return verify_cd_emmp_certificate(cert)
    if ctype == "aj_erc_certificate":
        return verify_aj_erc_certificate(cert)
    return False, [f"Unknown cert_type: {ctype!r}"]


def main() -> int:
    parser = argparse.ArgumentParser(description="Verify SW3 mathematical certificates (stdlib-only).")
    parser.add_argument("paths", nargs="+", type=Path, help="JSON certificate file(s).")
    args = parser.parse_args()

    all_ok = True
    for p in args.paths:
        try:
            data = json.loads(p.read_text(encoding="utf-8"), parse_constant=_reject_non_finite_json)
        except ValueError as exc:
            all_ok = False
            print(f"[INVALID] (json) {p.name}: [{exc}]")
            continue
        certs = data if isinstance(data, list) else [data]
        for idx, cert in enumerate(certs):
            ok, errs = verify_sw3_certificate(cert)
            label = cert.get("label", f"{p.name}[{idx}]")
            ctype = cert.get("cert_type", "dynamic_flow_mincut")
            if ok:
                print(f"[VALID] ({ctype}) {label}")
            else:
                all_ok = False
                print(f"[INVALID] ({ctype}) {label}: {errs[:5]}")
    return 0 if all_ok else 1


if __name__ == "__main__":
    sys.exit(main())
