#!/usr/bin/env python3
"""Standalone Zero-Solver-Import Stdlib Verifier for Experiment 16 Flow & Min-Cut Certificates.

Imports ONLY Python standard library modules (AST-verified in tests).
Independently checks:
  1. Valid source/sink indices and distinctness.
  2. Exact integer capacity bounds `0 <= flow <= cap` on every arc.
  3. Exact integer flow conservation `sum_in(v) == sum_out(v)` at every intermediate node.
  4. Exact source outflow == sink inflow == claimed `flow_value`.
  5. Explicit separating s-t cut `S_cut` (`source in S_cut`, `sink not in S_cut`):
     - Every forward crossing arc `(u in S_cut, v not in S_cut)` is saturated (`flow == cap`),
     - Every backward crossing arc `(u not in S_cut, v in S_cut)` carries zero flow (`flow == 0`),
     - Exact integer equality `sum_{u in S_cut, v not in S_cut} cap == flow_value == cut_capacity`.

By the Max-Flow Min-Cut Theorem, passing all 5 checks is a solver-independent mathematical
proof of global optimality of the time-expanded dynamic flow bound.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any


def verify_flow_and_mincut_certificate(cert: dict[str, Any]) -> tuple[bool, list[str]]:
    """Independently verify a time-expanded max-flow and separating min-cut certificate."""
    errors: list[str] = []
    try:
        n_nodes = int(cert["n_nodes"])
        source = int(cert["source"])
        sink = int(cert["sink"])
        claimed_flow = int(cert["flow_value"])
        claimed_cut = int(cert["cut_capacity"])
        s_cut_raw = cert["s_cut"]
        arcs = cert["arcs"]
    except (KeyError, TypeError, ValueError) as exc:
        return False, [f"Malformed certificate schema: {exc}"]

    if n_nodes < 2:
        errors.append(f"n_nodes must be >= 2, got {n_nodes}")
    if not (0 <= source < n_nodes) or not (0 <= sink < n_nodes):
        errors.append(f"source={source} or sink={sink} out of range [0, {n_nodes})")
    if source == sink:
        errors.append("source and sink must be distinct")
    if claimed_flow < 0 or claimed_cut < 0:
        errors.append(f"negative flow ({claimed_flow}) or cut ({claimed_cut})")
    if claimed_flow != claimed_cut:
        errors.append(f"claimed flow_value ({claimed_flow}) != claimed cut_capacity ({claimed_cut})")

    if errors:
        return False, errors

    in_s = bytearray(n_nodes)
    for node_raw in s_cut_raw:
        nid = int(node_raw)
        if not (0 <= nid < n_nodes):
            errors.append(f"s_cut contains out-of-range node {nid}")
            return False, errors
        in_s[nid] = 1

    if not in_s[source]:
        errors.append("source not in s_cut")
    if in_s[sink]:
        errors.append("sink must not be in s_cut")

    balance = [0] * n_nodes
    computed_cut = 0
    unsat_forward = 0
    nonzero_backward = 0
    cap_violations = 0

    for idx, arc in enumerate(arcs):
        u, v, cap, fl = int(arc[0]), int(arc[1]), int(arc[2]), int(arc[3])
        if not (0 <= u < n_nodes) or not (0 <= v < n_nodes):
            errors.append(f"arc {idx} endpoints ({u}, {v}) out of range")
            if len(errors) >= 10:
                return False, errors
            continue
        if cap < 0 or fl < 0 or fl > cap:
            cap_violations += 1
            if cap_violations <= 5:
                errors.append(f"arc {idx} ({u}->{v}) capacity/flow violation: flow={fl}, cap={cap}")
        balance[u] -= fl
        balance[v] += fl
        su = in_s[u]
        sv = in_s[v]
        if su and not sv:
            computed_cut += cap
            if fl != cap:
                unsat_forward += 1
        elif (not su) and sv:
            if fl != 0:
                nonzero_backward += 1

    if cap_violations > 0:
        errors.append(f"total capacity/flow violations: {cap_violations}")
    if unsat_forward > 0:
        errors.append(f"forward cut arcs not saturated: {unsat_forward}")
    if nonzero_backward > 0:
        errors.append(f"backward cut arcs with nonzero flow: {nonzero_backward}")

    net_source_out = -balance[source]
    net_sink_in = balance[sink]
    if net_source_out != claimed_flow:
        errors.append(f"source net outflow ({net_source_out}) != claimed flow_value ({claimed_flow})")
    if net_sink_in != claimed_flow:
        errors.append(f"sink net inflow ({net_sink_in}) != claimed flow_value ({claimed_flow})")

    cons_violations = 0
    for w in range(n_nodes):
        if w != source and w != sink and balance[w] != 0:
            cons_violations += 1
            if cons_violations <= 5:
                errors.append(f"flow conservation violation at node {w}: balance={balance[w]}")
    if cons_violations > 0:
        errors.append(f"total intermediate flow conservation violations: {cons_violations}")

    if computed_cut != claimed_flow:
        errors.append(f"computed cut capacity ({computed_cut}) != claimed flow_value ({claimed_flow})")

    return (len(errors) == 0), errors


def main() -> int:
    parser = argparse.ArgumentParser(description="Verify Experiment 16 flow/min-cut JSON certificate(s).")
    parser.add_argument("paths", nargs="+", type=Path, help="Path(s) to JSON certificate file(s).")
    args = parser.parse_args()

    all_ok = True
    for p in args.paths:
        data = json.loads(p.read_text(encoding="utf-8"))
        certs = data if isinstance(data, list) else [data]
        for idx, cert in enumerate(certs):
            ok, errs = verify_flow_and_mincut_certificate(cert)
            label = cert.get("label", f"{p.name}[{idx}]")
            if ok:
                print(f"[VALID] {label}: flow={cert['flow_value']} == cut={cert['cut_capacity']} ({len(cert['arcs'])} arcs)")
            else:
                all_ok = False
                print(f"[INVALID] {label}: {errs[:5]}")
    return 0 if all_ok else 1


if __name__ == "__main__":
    sys.exit(main())
