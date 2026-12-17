#!/usr/bin/env python3
"""Experiment 6 Part 1A (CertBind v2) & Part 2B (Empirical R-a Spread Rate v) Runner.

- Audits `scripts/verify_coupled_certificate_v2.py` (AST stdlib-only check).
- Upgrades 10 representative real-event certificates (Camp, Uiseong `fire_discs`, Lahaina;
  Tier 0, Tier 1, Tier 2 Police, Joint Tier 1+2) to `wfg-coupled-defense-cert-v2` with
  genuine CTM step-snapshot conservation traces (mirrored from frozen `src/ctm_traffic.py`),
  on-disk SHA-256 `source_files` digests, independently derived 5-class `cause`, and
  explicit `active_police_corridors`.
- Runs subprocess CLI verification on all 10 valid certificates, the 5 core self-consistent
  audit tamper cases (T1-T5), 3 extended tamper cases (T6-T8), `07a` control, source-file
  tamper, raw v1 rejection, and a forged-manifest check.
- Audits all 126 frozen v1 certificates in `results/certificates/` read-only.
- Runs `src/empirical_spread_v.py` on the 19 allowlisted GOFER FIT+H-dev fires and evaluates
  held-out coverage, contradictions, leave-by shift, and the exact 34/42 shared NIST
  `Source #` label overlap audit on Camp, Creek, Palisades, and Eaton.

All numbers are model outputs in retrospective replay scenarios.
"""
from __future__ import annotations

import argparse
import ast
import copy
import csv
import json
import lzma
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

os.environ["OMP_NUM_THREADS"] = "1"
os.environ["OPENBLAS_NUM_THREADS"] = "1"
os.environ["MKL_NUM_THREADS"] = "1"

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import scripts.verify_coupled_certificate_v2 as v2
from src.corridors import build_corridors_g3_reach_aware
from src.ctm_traffic import (
    CTMNetwork,
    _scurve_departure_weights,
    build_snapshot_ctm,
)
from src.data_loader import load_camp_fire_snapshot, load_uiseong_andong_snapshot
from src.empirical_spread_v import (
    estimate_empirical_v_from_gofer,
    evaluate_ra_on_heldout_rlf_fires,
)
from src.fleet import CREW_REACH_BUFFER_S
from src.lahaina_loader import load_lahaina_snapshot
from src.model import INF_TIME
from src.robust_envelope import compute_crew_node_arrivals
from src.traffic_contraflow import (
    build_police_corridors,
    build_snapshot_congestion,
    clone_snapshot_with_graph,
)

FORBIDDEN_STDLIB = frozenset({"importlib", "subprocess", "os", "ctypes", "pickle", "socket", "urllib"})
FORBIDDEN_CALLS = frozenset({"exec", "eval", "__import__", "compile"})

SELECTED_V1_CERTS: list[dict] = [
    {
        "cert_id": "camp_0900_t0_v11790",
        "file": "exp2__camp_20181108_0900PST__setup600s__tier_0_baseline__v11790.json",
        "snap": ("camp", "09:00"),
        "ctm_setup_s": 0,
        "ctm_police": False,
        "source_files": ["data_cache/paradise_graph.json", "data_cache/paradise_arrival.npz"],
    },
    {
        "cert_id": "camp_0830_t1_v12606",
        "file": "exp2__camp_20181108_0830PST__setup600s__tier_1_forest_ctm_smoke__v12606.json",
        "snap": ("camp", "08:30"),
        "ctm_setup_s": 0,
        "ctm_police": False,
        "source_files": ["data_cache/paradise_graph.json", "data_cache/paradise_arrival.npz"],
    },
    {
        "cert_id": "camp_0830_t2_v12536",
        "file": "exp2__camp_20181108_0830PST__setup0s__tier_2_police_ctm_smoke__v12536.json",
        "snap": ("camp", "08:30"),
        "ctm_setup_s": 0,
        "ctm_police": True,
        "source_files": ["data_cache/paradise_graph.json", "data_cache/paradise_arrival.npz"],
    },
    {
        "cert_id": "uiseong_0000_t0_v6718",
        "file": "exp2__uiseong_fire_discs_20250324T1500Z_0000KST__setup600s__tier_0_baseline__v6718.json",
        "snap": ("uiseong", "2025-03-24T15:00:00+00:00"),
        "ctm_setup_s": 0,
        "ctm_police": False,
        "source_files": ["/Users/jp/wildfireguardian-forecast/research/kcf-replay/fire_discs.json"],
    },
    {
        "cert_id": "uiseong_1200_t1_v23042",
        "file": "exp2__uiseong_fire_discs_20250325T0300Z_1200KST__setup600s__tier_1_forest_ctm_smoke__v23042.json",
        "snap": ("uiseong", "2025-03-25T03:00:00+00:00"),
        "ctm_setup_s": 0,
        "ctm_police": False,
        "source_files": ["/Users/jp/wildfireguardian-forecast/research/kcf-replay/fire_discs.json"],
    },
    {
        "cert_id": "uiseong_1400_t2_v1018",
        "file": "exp2__uiseong_fire_discs_20250325T0500Z_1400KST__setup600s__tier_2_police_ctm_smoke__v1018.json",
        "snap": ("uiseong", "2025-03-25T05:00:00+00:00"),
        "ctm_setup_s": 600,
        "ctm_police": True,
        "source_files": ["/Users/jp/wildfireguardian-forecast/research/kcf-replay/fire_discs.json"],
    },
    {
        "cert_id": "lahaina_1520_t0_v2135",
        "file": "exp4__lahaina__lahaina_20230808_1520HST__tier_0_baseline__v2135.json",
        "snap": ("lahaina", "15:20"),
        "ctm_setup_s": 0,
        "ctm_police": False,
        "source_files": ["data_cache/lahaina/lahaina_graph.json"],
    },
    {
        "cert_id": "lahaina_1540_t1_v604",
        "file": "exp4__lahaina__lahaina_20230808_1540HST__tier_1_forest_ctm_smoke__v604.json",
        "snap": ("lahaina", "15:40"),
        "ctm_setup_s": 0,
        "ctm_police": False,
        "source_files": ["data_cache/lahaina/lahaina_graph.json"],
    },
    {
        "cert_id": "lahaina_1500_t2_v222",
        "file": "exp4__lahaina__lahaina_20230808_1500HST__tier_2_police_ctm_smoke__v222.json",
        "snap": ("lahaina", "15:00"),
        "ctm_setup_s": 600,
        "ctm_police": True,
        "source_files": ["data_cache/lahaina/lahaina_graph.json"],
    },
    {
        "cert_id": "camp_0830_joint_v13357",
        "file": "full_loop__camp_0830_joint_t1_t2__v13357.json",
        "snap": None,
        "ctm_setup_s": None,
        "ctm_police": False,
        "source_files": ["data_cache/paradise_graph.json", "data_cache/paradise_arrival.npz"],
    },
]


def audit_verifier_stdlib_ast(verifier_path: Path) -> dict:
    tree = ast.parse(verifier_path.read_text(encoding="utf-8"))
    imports: set[str] = set()
    banned_calls: list[dict] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                imports.add(alias.name.split(".")[0])
        elif isinstance(node, ast.ImportFrom):
            imports.add((node.module or "").split(".")[0])
        elif isinstance(node, ast.Call):
            if isinstance(node.func, ast.Name) and node.func.id in FORBIDDEN_CALLS:
                banned_calls.append({"line": node.lineno, "call": node.func.id})
    non_stdlib = sorted(imports - sys.stdlib_module_names - {"__future__"})
    banned_std = sorted(imports & FORBIDDEN_STDLIB)
    return {
        "pass": (len(non_stdlib) == 0 and len(banned_std) == 0 and len(banned_calls) == 0),
        "imports": sorted(imports),
        "non_stdlib": non_stdlib,
        "banned_stdlib": banned_std,
        "banned_calls": banned_calls,
    }


def record_ctm_conservation_trace(
    ctm_net: CTMNetwork,
    *,
    police_corridors: dict | None = None,
    active_police_pids: list[int] | None = None,
    setup_delay_s: int = 0,
    mobilization_horizon_s: int = 3600,
    snapshot_every_steps: int = 240,
) -> tuple[dict, float]:
    """Mirror the exact CTM step update of frozen `src/ctm_traffic.py` and emit step snapshots."""
    H = ctm_net.H
    dt = ctm_net.dt_s
    n_cells = len(ctm_net.cells)
    n_steps = max(1, H // dt)
    active_pids = sorted(set(active_police_pids or []))

    L_eff = np.array([c.eff_length_m for c in ctm_net.cells], dtype=float)
    vf = np.array([c.v_free_ms for c in ctm_net.cells], dtype=float)
    wb = np.array([c.w_back_ms for c in ctm_net.cells], dtype=float)
    q_base = np.array([c.q_cap_vps * dt for c in ctm_net.cells], dtype=float)
    n_jam_base = np.array([c.n_jam for c in ctm_net.cells], dtype=float)
    alpha_send = np.minimum(1.0, vf * float(dt) / L_eff)
    wave_recv = np.minimum(1.0, wb * float(dt) / L_eff)
    fire_block = np.array([c.fire_block_s for c in ctm_net.cells], dtype=np.int64)
    is_sink = np.array([c.is_sink for c in ctm_net.cells], dtype=bool)

    cell_pol_act = np.full(n_cells, INF_TIME, dtype=np.int64)
    if police_corridors and active_pids:
        for pid in active_pids:
            pinfo = police_corridors.get(pid)
            if pinfo is None or not pinfo.admissible or pinfo.police_travel_s is None:
                continue
            t_act = int(pinfo.police_travel_s) + int(setup_delay_s)
            for e in pinfo.edges:
                cid = ctm_net.edge_to_cell.get(e)
                if cid is not None and t_act < cell_pol_act[cid]:
                    cell_pol_act[cid] = t_act

    simple_u, simple_v = [], []
    complex_targets, diverge_sources = set(), set()
    for u in range(n_cells):
        outs = ctm_net.adj_out[u]
        if len(outs) == 1:
            v, _ = outs[0]
            if len(ctm_net.adj_in[v]) == 1:
                simple_u.append(u)
                simple_v.append(v)
            else:
                complex_targets.add(v)
        elif len(outs) > 1:
            diverge_sources.add(u)
            for v, _ in outs:
                complex_targets.add(v)
    simple_u_arr = np.array(simple_u, dtype=np.int64)
    simple_v_arr = np.array(simple_v, dtype=np.int64)
    sink_idx = np.where(is_sink)[0]
    merge_list = sorted(complex_targets)
    diverge_list = sorted(diverge_sources)
    merge_in_pairs = {}
    for v in merge_list:
        pairs = []
        for u in ctm_net.adj_in[v]:
            tf = 1.0
            for nxt, frac in ctm_net.adj_out[u]:
                if nxt == v:
                    tf = frac
                    break
            pairs.append((u, tf))
        merge_in_pairs[v] = pairs

    dep_w = _scurve_departure_weights(n_steps, dt, t_mob_s=mobilization_horizon_s)
    orig_ids = np.array(sorted(ctm_net.origin_cell_demand.keys()), dtype=np.int64)
    orig_dem = np.array([ctm_net.origin_cell_demand[int(c)] for c in orig_ids], dtype=float)
    orig_fire = np.array([ctm_net.origin_cell_fire_s.get(int(c), INF_TIME) for c in orig_ids], dtype=np.int64)

    n = np.zeros(n_cells, dtype=float)
    origin_buf = np.zeros(len(orig_ids), dtype=float)
    cum_injected = 0.0
    cum_arrived = 0.0
    max_mass_err = 0.0
    snapshots = []

    for step_idx in range(n_steps):
        t_cur = step_idx * dt
        open_mask = t_cur < fire_block
        pol_mask = open_mask & (t_cur >= cell_pol_act)
        cap_mult = np.where(pol_mask, 2.0, 1.0)
        q_t = np.where(open_mask, q_base * cap_mult, 0.0)
        n_jam_t = n_jam_base * cap_mult

        record_this = (step_idx % snapshot_every_steps == 0) or (step_idx == n_steps - 1)
        if record_this:
            n_pre = n.copy()
        enter_vec = None
        if len(orig_ids) > 0:
            w_step = dep_w[step_idx]
            if w_step > 0.0:
                can_mob = (t_cur < orig_fire) & open_mask[orig_ids]
                new_veh = np.where(can_mob, orig_dem * w_step, 0.0)
                origin_buf += new_veh
                cum_injected += float(new_veh.sum())
            avail_room = np.maximum(0.0, n_jam_t[orig_ids] - n[orig_ids])
            enter = np.where(open_mask[orig_ids], np.minimum(origin_buf, np.minimum(avail_room, q_t[orig_ids])), 0.0)
            n[orig_ids] += enter
            origin_buf -= enter
            enter_vec = enter

        S = np.where(open_mask, np.minimum(alpha_send * n, q_t), 0.0)
        R = np.where(open_mask, np.minimum(q_t, wave_recv * np.maximum(0.0, n_jam_t - n)), 0.0)
        inflow = np.zeros(n_cells, dtype=float)
        outflow = np.zeros(n_cells, dtype=float)

        if len(simple_u_arr) > 0:
            fl = np.minimum(S[simple_u_arr], R[simple_v_arr])
            outflow[simple_u_arr] += fl
            inflow[simple_v_arr] += fl

        div_allowed_S = {}
        for u in diverge_list:
            su = float(S[u])
            if su <= 1e-12:
                div_allowed_S[u] = 0.0
                continue
            lim = su
            for v, frac in ctm_net.adj_out[u]:
                if frac > 0.0:
                    lim = min(lim, float(R[v]) / frac)
            div_allowed_S[u] = max(0.0, lim)

        for v in merge_list:
            rv = float(R[v])
            demands = []
            tot_d = 0.0
            for u, frac in merge_in_pairs[v]:
                su_eff = div_allowed_S[u] if u in div_allowed_S else float(S[u])
                d_uv = su_eff * frac
                demands.append((u, d_uv, float(q_t[u]) + 1e-9))
                tot_d += d_uv
            if tot_d <= 1e-12:
                continue
            if tot_d <= rv + 1e-12:
                for u, d_uv, _ in demands:
                    outflow[u] += d_uv
                    inflow[v] += d_uv
            else:
                rem_r = rv
                active = list(demands)
                alloc = {u: 0.0 for u, _, _ in demands}
                while active and rem_r > 1e-12:
                    tot_p = sum(p for _, _, p in active)
                    next_act = []
                    used = 0.0
                    for u, d_rem, p in active:
                        share = rem_r * (p / tot_p)
                        if d_rem <= share + 1e-12:
                            alloc[u] += d_rem
                            used += d_rem
                        else:
                            alloc[u] += share
                            used += share
                            next_act.append((u, d_rem - share, p))
                    rem_r = max(0.0, rem_r - used)
                    if len(next_act) == len(active):
                        break
                    active = next_act
                for u, _, _ in demands:
                    fl = alloc[u]
                    outflow[u] += fl
                    inflow[v] += fl

        if len(sink_idx) > 0:
            sink_fl = S[sink_idx]
            outflow[sink_idx] += sink_fl
            cum_arrived += float(sink_fl.sum())

        n = np.maximum(0.0, n + inflow - outflow)
        if step_idx % 60 == 0 or step_idx == n_steps - 1:
            tot_present = float(n.sum() + origin_buf.sum() + cum_arrived)
            err = abs(tot_present - cum_injected) / max(1.0, cum_injected)
            if err > max_mass_err:
                max_mass_err = err

        if record_this:
            inflow_rec = inflow.copy()
            if enter_vec is not None:
                inflow_rec[orig_ids] += enter_vec
            # Physical lane storage retains 2x capacity once contraflow activates (even if fire
            # later sets q_t=0 and frozen src/ctm_traffic.py:781 clears pol_mask via open_mask).
            n_jam_phys = n_jam_base * np.where(t_cur >= cell_pol_act, 2.0, 1.0)
            snapshots.append({
                "step_idx": int(step_idx),
                "t_s": int(t_cur),
                "cell_n_before": n_pre.tolist(),
                "cell_inflow": inflow_rec.tolist(),
                "cell_outflow": outflow.tolist(),
                "cell_n_after": n.tolist(),
                "n_jam": n_jam_phys.tolist(),
                "origin_buf_sum": float(origin_buf.sum()),
                "cum_injected": float(cum_injected),
                "cum_arrived": float(cum_arrived),
            })

    trace = {
        "dt_s": int(dt),
        "n_cells": int(n_cells),
        "n_steps_total": int(n_steps),
        "snapshot_every_steps": int(snapshot_every_steps),
        "active_police_pids": active_pids,
        "setup_delay_s": int(setup_delay_s),
        "step_snapshots": snapshots,
    }
    return trace, float(max_mass_err)


def _run_cli(cert_path: Path, manifest_path: Path, *, allow_entry_only: bool = True, check_source: bool = True) -> dict:
    cmd = [
        sys.executable,
        str(ROOT / "scripts/verify_coupled_certificate_v2.py"),
        str(cert_path),
        "--manifest",
        str(manifest_path),
        "--base-dir",
        str(ROOT),
    ]
    if allow_entry_only:
        cmd.append("--allow-entry-only")
    if not check_source:
        cmd.append("--skip-source-files")
    t0 = time.perf_counter()
    proc = subprocess.run(cmd, capture_output=True, text=True, cwd=str(ROOT))
    dt_ms = round((time.perf_counter() - t0) * 1000.0, 2)
    lines = [ln.strip() for ln in (proc.stdout + "\n" + proc.stderr).splitlines() if ln.strip()]
    return {
        "exit_code": int(proc.returncode),
        "valid": bool(proc.returncode == 0 and lines and lines[0].startswith("[VALID]")),
        "wall_ms": dt_ms,
        "headline": lines[0] if lines else "",
        "detail": lines[1] if len(lines) > 1 else "",
        "messages": lines,
    }


def _recompute_vdep(g: v2.StandaloneGraphV2, task: dict) -> list[tuple[int, int]]:
    return v2._feasible_round_trip_vdep_intervals(g, task)


def _build_entry_witness(g: v2.StandaloneGraphV2, task: dict, vdep: int) -> dict:
    import heapq
    depot, t0 = int(task["depot"]), int(task.get("depot_ready_t", 0))
    village, tau = int(task["village"]), int(task["tau_load"])
    shelters = {int(s) for s in task["shelters"]}

    def _dijk(src: int, ts: int, accept):
        best = {}
        pq = []
        for j in g.out[src]:
            if g.edge_ok(None, j, ts, continuous_occupancy=False) is None:
                arr = ts + g.d_at(j, ts)
                if arr < best.get(j, (v2.INF,))[0]:
                    best[j] = (arr, None)
                    heapq.heappush(pq, (arr, j))
        while pq:
            t, e = heapq.heappop(pq)
            if t != best[e][0]:
                continue
            if accept(e, t):
                seq = []
                cur = e
                while cur is not None:
                    seq.append(cur)
                    cur = best[cur][1]
                seq.reverse()
                tt = ts
                legs = []
                for j in seq:
                    d = g.d_at(j, tt)
                    legs.append(["EDGE", int(j), int(tt), int(tt + d)])
                    tt += d
                return legs, g.head[e], tt
            u = g.head[e]
            for j in g.out[u]:
                if g.edge_ok(e, j, t, continuous_occupancy=False) is None:
                    arr = t + g.d_at(j, t)
                    if arr < best.get(j, (v2.INF,))[0]:
                        best[j] = (arr, e)
                        heapq.heappush(pq, (arr, j))
        return None

    ob = _dijk(depot, t0, lambda j, t: g.head[j] == village)
    assert ob is not None, "outbound witness failed"
    out_legs, _, v_arr = ob
    load_e = v_arr + tau
    ib = _dijk(village, vdep, lambda j, t: g.head[j] in shelters and v2._contains(g.A[j], t))
    assert ib is not None, "inbound witness failed"
    in_legs, sh, sh_t = ib
    return {
        "depot_depart_t": t0,
        "village_arrive_t": v_arr,
        "load_start_t": v_arr,
        "load_end_t": load_e,
        "village_depart_t": vdep,
        "shelter_node": sh,
        "shelter_arrive_t": sh_t,
        "outbound_legs": out_legs,
        "inbound_legs": in_legs,
    }


def _resolve_source_files(raw_paths: list[str]) -> list[dict[str, str]]:
    out = []
    for rp in raw_paths:
        p = Path(rp) if Path(rp).is_absolute() else (ROOT / rp)
        if not p.exists():
            # Fallback to first existing file under lahaina cache if filename differs
            if "lahaina_graph.json" in rp:
                cands = sorted((ROOT / "data_cache/lahaina").glob("*.json"))
                if cands:
                    p = cands[0]
                    rp = str(p.relative_to(ROOT))
        if not p.exists():
            raise FileNotFoundError(f"Source file for CertBind v2 missing: {p}")
        out.append({"path_rel": rp, "sha256": v2.file_sha256(p)})
    return out


def run_certbind_v2_suite(out_dir: Path) -> dict:
    verifier_path = ROOT / "scripts/verify_coupled_certificate_v2.py"
    ast_res = audit_verifier_stdlib_ast(verifier_path)
    out_dir.mkdir(parents=True, exist_ok=True)
    # Remove any stale cert files in out_dir
    for old in out_dir.glob("*.json*"):
        old.unlink()

    snap_cache: dict[tuple[str, str], tuple] = {}
    manifest_entries: dict[str, dict] = {}
    built_certs: dict[str, tuple[dict, Path]] = {}
    ctm_trace_checks: list[dict] = []
    valid_records: list[dict] = []

    for spec in SELECTED_V1_CERTS:
        cid = spec["cert_id"]
        v1_path = ROOT / "results/certificates" / spec["file"]
        cert = json.loads(v1_path.read_text(encoding="utf-8"))
        cert["schema"] = v2.SCHEMA_V2
        cert.setdefault("defense_claim", {})["blocking_semantics"] = "entry_time"

        fl = cert.get("full_loop_escalation")
        meta = cert.get("meta")
        if meta is None:
            meta = {}
            cert["meta"] = meta
        tier = str((fl or {}).get("resolution_tier") or meta.get("resolution_tier") or "")

        # Populate explicit active_police_corridors for Tier-2 Police certs if missing in v1
        pids = [int(p) for p in (fl or {}).get("tier2_police", {}).get("active_police_corridors", [])]
        if not pids and any(tier.startswith(pref) for pref in v2.POLICE_TIER_PREFIXES):
            pids = sorted(int(k) for k in cert["graph"].get("police_corridors", {}).keys())
            meta["active_police_corridors"] = pids

        # Compute exact independently derived 5-class diagnosis cause (fixes v1 hard-coded cause label)
        g0 = v2.StandaloneGraphV2(cert["graph"])
        b_ivs = _recompute_vdep(g0, cert["task"])
        g_free = v2.StandaloneGraphV2(cert["graph"], use_D_free=True)
        f_ivs = _recompute_vdep(g_free, cert["task"])
        holds = {int(k): int(v) for k, v in cert["defense_claim"]["corridor_holds"].items()}
        old_cause = (fl or {}).get("diagnosis", {}).get("cause") or meta.get("cause")
        exp_cause = v2.derive_expected_cause(bool(b_ivs), bool(f_ivs), holds, pids, True)
        if fl is not None and "diagnosis" in fl:
            fl["diagnosis"]["cause"] = exp_cause
        if "cause" in meta:
            meta["cause"] = exp_cause

        # Attach genuine CTM step-snapshot conservation trace for CTM certificates
        if spec["snap"] is not None:
            skey = spec["snap"]
            if skey not in snap_cache:
                ev, arg = skey
                if ev == "camp":
                    snap = load_camp_fire_snapshot(arg, tau_load=600)
                elif ev == "uiseong":
                    snap = load_uiseong_andong_snapshot(arg, source="fire_discs", tau_load=600)
                else:
                    snap = load_lahaina_snapshot(arg, tau_load=600)
                snap_sev, cres_sev = build_snapshot_congestion(snap, stress_level="severe")
                prot = set(snap.task.villages) | set(snap.task.shelters) | set(snap.staging_depots)
                crew_tn = compute_crew_node_arrivals(snap.graph, snap.staging_depots)
                g_c, _ = build_corridors_g3_reach_aware(snap.graph, 1000.0, crew_tn, CREW_REACH_BUFFER_S, prot)
                snap_c = clone_snapshot_with_graph(snap, g_c)
                pcorrs = build_police_corridors(
                    snap_sev.graph, cres_sev.D_free, cres_sev.edge_loads, snap.staging_depots, g_approach=g_c,
                )
                adm_pids = [
                    pid for pid, p in sorted(pcorrs.items(), key=lambda kv: (-kv[1].volume_weighted_delay, kv[0]))
                    if p.admissible
                ][:2]
                ctm_net, ctm_base = build_snapshot_ctm(snap_c, police_corridors=pcorrs, active_police_pids=[], setup_delay_s=0)
                snap_cache[skey] = (snap_c, pcorrs, adm_pids, ctm_net, ctm_base)

            snap_c, pcorrs, adm_pids, ctm_net, ctm_base = snap_cache[skey]
            ctm_block = cert["exp2_physics_ensemble"]["ctm_traffic"]
            active_for_trace = pids if spec["ctm_police"] else []
            if spec["ctm_police"]:
                _, ctm_ref = build_snapshot_ctm(
                    snap_c, police_corridors=pcorrs, active_police_pids=active_for_trace,
                    setup_delay_s=spec["ctm_setup_s"], ctm_net=ctm_net,
                )
            else:
                ctm_ref = ctm_base
            trace, trace_max_err = record_ctm_conservation_trace(
                ctm_net,
                police_corridors=pcorrs,
                active_police_pids=active_for_trace,
                setup_delay_s=spec["ctm_setup_s"] if spec["ctm_police"] else 0,
                snapshot_every_steps=240,
            )
            claimed_err_v1 = float(ctm_block["max_mass_conservation_rel_err"])
            assert ctm_ref.n_cells == int(ctm_block["n_cells"]), (
                f"{cid}: n_cells mismatch {ctm_ref.n_cells} vs {ctm_block['n_cells']}"
            )
            assert abs(trace_max_err - ctm_ref.max_mass_conservation_rel_err) <= 1e-16, (
                f"{cid}: mirror CTM err {trace_max_err} != ref {ctm_ref.max_mass_conservation_rel_err}"
            )
            ctm_block["ctm_trace"] = trace
            ctm_block["max_mass_conservation_rel_err"] = float(trace_max_err)
            ctm_trace_checks.append({
                "cert_id": cid,
                "n_cells": ctm_ref.n_cells,
                "n_snapshots": len(trace["step_snapshots"]),
                "v1_claimed_err": claimed_err_v1,
                "ref_err": ctm_ref.max_mass_conservation_rel_err,
                "trace_err": trace_max_err,
                "abs_diff_vs_ref": abs(trace_max_err - ctm_ref.max_mass_conservation_rel_err),
            })

        src_files = _resolve_source_files(spec["source_files"])
        ib = v2.build_input_binding(cert, source_files=src_files, cert_id=cid)
        cert["input_binding"] = ib
        manifest_entries[cid] = dict(ib)

        out_path = out_dir / f"{cid}.cert_v2.json.xz"
        with lzma.open(out_path, "wt", encoding="utf-8", preset=3) as fh:
            json.dump(cert, fh, separators=(",", ":"))
        built_certs[cid] = (cert, out_path)
        valid_records.append({
            "cert_id": cid,
            "source_v1": spec["file"],
            "tier": tier,
            "v1_cause": old_cause,
            "v2_derived_cause": exp_cause,
            "cause_repaired": old_cause != exp_cause,
            "active_police_corridors": pids,
            "has_ctm_trace": spec["snap"] is not None,
            "size_kb": round(out_path.stat().st_size / 1024.0, 1),
        })

    manifest = {"manifest_version": "certbind-v2", "certificates": manifest_entries}
    manifest_path = out_dir / "manifest.json"
    manifest_path.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")

    # Verify all 10 valid certificates via standalone subprocess CLI
    n_valid_entry = 0
    n_valid_cont = 0
    for rec in valid_records:
        _, cpath = built_certs[rec["cert_id"]]
        r_ent = _run_cli(cpath, manifest_path, allow_entry_only=True, check_source=True)
        r_cont = _run_cli(cpath, manifest_path, allow_entry_only=False, check_source=True)
        rec["cli_entry_valid"] = r_ent["valid"]
        rec["cli_entry_ms"] = r_ent["wall_ms"]
        rec["cli_entry_detail"] = r_ent["detail"]
        rec["cli_cont_valid"] = r_cont["valid"]
        rec["cli_cont_detail"] = r_cont["detail"]
        if r_ent["valid"]:
            n_valid_entry += 1
        if r_cont["valid"]:
            n_valid_cont += 1

    # --- Tamper Test Suite (5 Core T1-T5 + 3 Extended T6-T8 + 07a Control + Extra) ---
    c_t0 = copy.deepcopy(built_certs["lahaina_1520_t0_v2135"][0])
    c_t1 = copy.deepcopy(built_certs["lahaina_1540_t1_v604"][0])
    c_pc = copy.deepcopy(built_certs["lahaina_1500_t2_v222"][0])

    tamper_cases: list[tuple[str, str, str, dict, bool]] = []

    def _rehash_ib(c: dict) -> None:
        sf = c["input_binding"].get("source_files", [])
        cid = c["input_binding"]["cert_id"]
        c["input_binding"] = v2.build_input_binding(c, source_files=sf, cert_id=cid)

    # T1 (05a): delay all positive fire-block onsets +1800s, recompute T0 self-consistently
    c = copy.deepcopy(c_t0)
    def _shift(ivs):
        return [[lo, hi] if lo == 0 else [lo + 1800, hi] for lo, hi in ivs if lo == 0 or lo + 1800 <= hi]
    c["graph"]["B"] = {k: s for k, v in c["graph"]["B"].items() if (s := _shift(v))}
    c["graph"]["VBlock"] = {k: s for k, v in c["graph"]["VBlock"].items() if (s := _shift(v))}
    ivs = _recompute_vdep(v2.StandaloneGraphV2(c["graph"]), c["task"])
    c["baseline_claim"]["expires_at_T0"] = int(ivs[-1][1])
    c["baseline_claim"]["witness_at_T0"] = None
    _rehash_ib(c)
    tamper_cases.append(("T1_05a", "core", "All positive fire-block onsets delayed +1800s, T0 recomputed", c, False))

    # T2 (05b): D_td_defended erased (empty), police_corridors removed, self-consistent witness rebuilt
    c = copy.deepcopy(c_pc)
    c["defense_claim"]["corridor_holds"] = {}
    c["defense_claim"]["is_exact_minimal_delta"] = False
    c["defense_claim"]["D_td_defended"] = {"step_s": 300, "profiles": {}}
    c["graph"]["police_corridors"] = {}
    c["meta"].pop("active_police_corridors", None)
    gd = v2.StandaloneGraphV2(c["graph"], d_td_override=c["defense_claim"]["D_td_defended"])
    ivs_d = _recompute_vdep(gd, c["task"])
    wit = _build_entry_witness(gd, c["task"], int(ivs_d[-1][1]))
    c["defense_claim"]["witness_round_trip"] = wit
    c["defense_claim"]["unlocked_departure_T1"] = wit["village_depart_t"]
    _rehash_ib(c)
    tamper_cases.append(("T2_05b", "core", "D_td_defended erased (empty profiles), police corridors removed, witness rebuilt", c, False))

    # T3 (05c): police_corridors deleted on Tier-2 Police cert while keeping D_td_defended
    c = copy.deepcopy(c_pc)
    c["graph"]["police_corridors"] = {}
    _rehash_ib(c)
    tamper_cases.append(("T3_05c", "core", "graph.police_corridors deleted on Tier-2 Police cert; D_td_defended kept", c, False))

    # T4 (05d): fire blocks erased on held corridor edges, holds dropped, relabelled TIER_0_BASELINE
    c = copy.deepcopy(c_t1)
    held = {str(e) for cid_h in c["defense_claim"]["corridor_holds"] for e in c["graph"]["corridors"][cid_h]}
    c["graph"]["B"] = {k: v for k, v in c["graph"]["B"].items() if k not in held}
    c["defense_claim"]["corridor_holds"] = {}
    c["defense_claim"]["is_exact_minimal_delta"] = False
    c["graph"]["corridors"] = {}
    ivs5 = _recompute_vdep(v2.StandaloneGraphV2(c["graph"]), c["task"])
    c["baseline_claim"] = {"feasible": True, "expires_at_T0": int(ivs5[-1][1]), "witness_at_T0": None}
    c["meta"]["resolution_tier"] = "TIER_0_BASELINE"
    c["meta"]["cause"] = "OPEN_TIER0"
    _rehash_ib(c)
    tamper_cases.append(("T4_05d", "core", "Fire blocks erased on held corridor edges, relabelled TIER_0_BASELINE", c, False))

    # T5 (05e): D_td_defended set to 1 s on every edge (below D_free), witness rebuilt
    c = copy.deepcopy(c_pc)
    H = int(c["graph"]["H"])
    step = 300
    knots = (H + step - 1) // step + 1
    c["defense_claim"]["D_td_defended"] = {
        "step_s": step,
        "profiles": {str(e): [1] * knots for e in range(len(c["graph"]["edges"]))},
    }
    gd = v2.StandaloneGraphV2(c["graph"], d_td_override=c["defense_claim"]["D_td_defended"], enforce_dtd_ge_dfree=False)
    ivs_e = _recompute_vdep(gd, c["task"])
    wit_e = _build_entry_witness(gd, c["task"], int(ivs_e[-1][1]))
    c["defense_claim"]["witness_round_trip"] = wit_e
    c["defense_claim"]["unlocked_departure_T1"] = wit_e["village_depart_t"]
    _rehash_ib(c)
    tamper_cases.append(("T5_05e", "core", "D_td_defended set to 1 s on every edge (below D_free), witness rebuilt", c, False))

    # T6 (06): meta relabelled, ensemble inflated 10000/10000, CTM max_mass_conservation_rel_err=0.0, n_cells=999999
    c = copy.deepcopy(c_t0)
    c["meta"]["event"] = "camp_fire_2018"
    c["meta"]["village_name"] = "Paradise Town Hall"
    c["exp2_physics_ensemble"]["ensemble_certification"].update({
        "n_members": 10000, "zero_entrapment_worlds": 10000, "zero_entrapment_rate": 1.0,
    })
    c["exp2_physics_ensemble"]["ctm_traffic"]["max_mass_conservation_rel_err"] = 0.0
    c["exp2_physics_ensemble"]["ctm_traffic"]["n_cells"] = 999999
    _rehash_ib(c)
    tamper_cases.append(("T6_06", "extended", "meta relabelled, ensemble inflated 10000/10000, CTM n_cells/err falsified", c, False))

    # T7 (CTM mass leak): cell_n_after[0] += 50.0 while claiming max_mass_conservation_rel_err = 1e-15
    c = copy.deepcopy(c_t0)
    c["exp2_physics_ensemble"]["ctm_traffic"]["ctm_trace"]["step_snapshots"][-1]["cell_n_after"][0] += 50.0
    c["exp2_physics_ensemble"]["ctm_traffic"]["max_mass_conservation_rel_err"] = 1e-15
    _rehash_ib(c)
    tamper_cases.append(("T7_ctm_leak", "extended", "CTM cell_n_after[0] perturbed +50.0 vehicles with claimed err=1e-15", c, False))

    # 07a control & T8 (07b)
    wit_pc = c_pc["defense_claim"]["witness_round_trip"]
    used = {l[1] for l in wit_pc["outbound_legs"] + wit_pc["inbound_legs"]}
    far = [e for e in range(len(c_pc["graph"]["edges"])) if str(e) not in c_pc["graph"]["B"] and e not in used][-1]
    c_07a = copy.deepcopy(c_pc)
    c_07a["graph"]["B"][str(far)] = [[5, 6]]
    _rehash_ib(c_07a)

    c_07b = copy.deepcopy(c_07a)
    c_07b["baseline_claim"]["expires_at_T0"] = 2396
    c_07b["baseline_claim"]["witness_at_T0"] = None
    _rehash_ib(c_07b)
    tamper_cases.append(("T8_07b", "extended", f"2-s block B[{far}]=[[5,6]] added and T0 inflated to static-D 2396s", c_07b, False))

    tamper_results = []
    with tempfile.TemporaryDirectory(prefix="certbind_v2_test_") as tmp:
        tdir = Path(tmp)
        for tid, group, desc, cert_obj, expected_valid in tamper_cases:
            cp = tdir / f"{tid}.json"
            cp.write_text(json.dumps(cert_obj), encoding="utf-8")
            r_trusted = _run_cli(cp, manifest_path, allow_entry_only=True, check_source=True)
            # Also test against a forged manifest that accepts the attacker's new hashes
            forged = copy.deepcopy(manifest)
            forged["certificates"][cert_obj["input_binding"]["cert_id"]] = dict(cert_obj["input_binding"])
            fp = tdir / f"{tid}_forged_manifest.json"
            fp.write_text(json.dumps(forged), encoding="utf-8")
            r_forged = _run_cli(cp, fp, allow_entry_only=True, check_source=True)
            tamper_results.append({
                "id": tid,
                "group": group,
                "description": desc,
                "expected_valid": expected_valid,
                "trusted_manifest_valid": r_trusted["valid"],
                "trusted_manifest_reason": r_trusted["detail"],
                "rejected_under_trusted_manifest": not r_trusted["valid"],
                "forged_manifest_valid": r_forged["valid"],
                "forged_manifest_reason": r_forged["detail"],
                "rejected_even_under_forged_manifest": not r_forged["valid"],
            })

        # Control 07a (updated manifest hash) -> MUST PASS
        cp_07a = tdir / "07a_control.json"
        cp_07a.write_text(json.dumps(c_07a), encoding="utf-8")
        m_07a = copy.deepcopy(manifest)
        m_07a["certificates"][c_07a["input_binding"]["cert_id"]] = dict(c_07a["input_binding"])
        mp_07a = tdir / "07a_manifest.json"
        mp_07a.write_text(json.dumps(m_07a), encoding="utf-8")
        r_07a = _run_cli(cp_07a, mp_07a, allow_entry_only=True, check_source=True)

        # On-disk source-file tamper test -> MUST FAIL
        fake_src = tdir / "src_copy.json"
        fake_src.write_text('{"ok": true}\n', encoding="utf-8")
        c_sf = copy.deepcopy(c_t0)
        sf_entry = [{"path_rel": str(fake_src), "sha256": v2.file_sha256(fake_src)}]
        c_sf["input_binding"] = v2.build_input_binding(c_sf, source_files=sf_entry, cert_id="sf_test")
        m_sf = {"manifest_version": "certbind-v2", "certificates": {"sf_test": dict(c_sf["input_binding"])}}
        cp_sf = tdir / "sf_cert.json"
        mp_sf = tdir / "sf_manifest.json"
        cp_sf.write_text(json.dumps(c_sf), encoding="utf-8")
        mp_sf.write_text(json.dumps(m_sf), encoding="utf-8")
        r_sf_before = _run_cli(cp_sf, mp_sf, allow_entry_only=True, check_source=True)
        fake_src.write_text('{"ok": false}\n', encoding="utf-8")
        r_sf_after = _run_cli(cp_sf, mp_sf, allow_entry_only=True, check_source=True)

    # Audit all 126 existing frozen v1 certificates read-only
    v1_files = sorted((ROOT / "results/certificates").glob("*.json"))
    v1_audit = {
        "total_v1_files": len(v1_files),
        "raw_v1_accepted_by_v2": 0,
        "ground_witness_count": 0,
        "no_ground_witness_count": 0,
        "entry_time_valid": 0,
        "continuous_occupancy_valid": 0,
        "cause_checked": 0,
        "cause_mismatches": 0,
        "missing_active_police_corridors": 0,
    }
    for vf in v1_files:
        raw = json.loads(vf.read_text(encoding="utf-8"))
        ok_raw, _ = v2.verify_certificate_v2(raw, manifest=manifest, check_continuous_occupancy=False)
        if ok_raw:
            v1_audit["raw_v1_accepted_by_v2"] += 1
        fl = raw.get("full_loop_escalation") or {}
        meta = raw.get("meta") or {}
        tier = str(fl.get("resolution_tier") or meta.get("resolution_tier") or "")
        if tier in v2.NO_GROUND_WITNESS_TIERS:
            v1_audit["no_ground_witness_count"] += 1
            continue
        v1_audit["ground_witness_count"] += 1
        g0 = v2.StandaloneGraphV2(raw["graph"])
        b_ivs = _recompute_vdep(g0, raw["task"])
        gf = v2.StandaloneGraphV2(raw["graph"], use_D_free=True)
        f_ivs = _recompute_vdep(gf, raw["task"])
        holds = {int(k): int(v) for k, v in raw["defense_claim"]["corridor_holds"].items()}
        pids = [int(p) for p in fl.get("tier2_police", {}).get("active_police_corridors", [])] or [
            int(k) for k in raw["graph"].get("police_corridors", {}).keys()
        ]
        pf = float(fl.get("tier2_police", {}).get("emergency_lane_factor", 1.2))
        gd = v2.StandaloneGraphV2(
            raw["graph"], holds=holds, police_corridors_active=pids or None,
            police_factor=pf, d_td_override=raw["defense_claim"].get("D_td_defended"),
        )
        ok_e, _ = v2.verify_round_trip_witness(gd, raw["task"], raw["defense_claim"]["witness_round_trip"], continuous_occupancy=False)
        ok_c, _ = v2.verify_round_trip_witness(gd, raw["task"], raw["defense_claim"]["witness_round_trip"], continuous_occupancy=True)
        if ok_e:
            v1_audit["entry_time_valid"] += 1
        if ok_c:
            v1_audit["continuous_occupancy_valid"] += 1
        claimed_cause = fl.get("diagnosis", {}).get("cause") or meta.get("cause")
        if claimed_cause is not None:
            v1_audit["cause_checked"] += 1
            if claimed_cause != v2.derive_expected_cause(bool(b_ivs), bool(f_ivs), holds, pids, True):
                v1_audit["cause_mismatches"] += 1
        if any(tier.startswith(pref) for pref in v2.POLICE_TIER_PREFIXES):
            if not (fl.get("tier2_police", {}).get("active_police_corridors") or meta.get("active_police_corridors")):
                v1_audit["missing_active_police_corridors"] += 1

    core_rej = sum(1 for r in tamper_results if r["group"] == "core" and r["rejected_under_trusted_manifest"])
    ext_rej = sum(1 for r in tamper_results if r["group"] == "extended" and r["rejected_under_trusted_manifest"])
    return {
        "note": "CertBind v2 standalone verification & tamper suite (model outputs on frozen replay certificates).",
        "ast_stdlib_audit": ast_res,
        "valid_certificates": {
            "total": len(valid_records),
            "entry_time_valid": n_valid_entry,
            "continuous_occupancy_valid": n_valid_cont,
            "records": valid_records,
        },
        "ctm_trace_checks": ctm_trace_checks,
        "tamper_suite": {
            "core_rejected": core_rej,
            "core_total": 5,
            "extended_rejected": ext_rej,
            "extended_total": 3,
            "cases": tamper_results,
            "control_07a": {"valid": r_07a["valid"], "headline": r_07a["headline"], "detail": r_07a["detail"], "wall_ms": r_07a["wall_ms"]},
            "source_file_disk_tamper": {
                "before_valid": r_sf_before["valid"],
                "after_valid": r_sf_after["valid"],
                "after_reason": r_sf_after["detail"],
            },
        },
        "frozen_v1_corpus_audit": v1_audit,
        "verdicts": {
            "P1A_1_valid_certs": "PASS" if (len(valid_records) >= 9 and n_valid_entry == len(valid_records)) else "FAIL",
            "P1A_2_core_tamper_5_of_5": "PASS" if core_rej == 5 else "FAIL",
            "P1A_3_extended_tamper_and_07a": "PASS" if (ext_rej == 3 and r_07a["valid"]) else "FAIL",
            "P1A_4_ast_stdlib_only": "PASS" if ast_res["pass"] else "FAIL",
        },
    }


def _crosscheck_camp_events_coverage(eval_res: dict) -> dict | None:
    p = Path("/Users/jp/Desktop/wfg-software-max/wildfireguardian/research/software-max-2026-12/R-a/out/camp_2018/events_coverage.csv")
    if not p.exists():
        return None
    with p.open(encoding="utf-8") as fh:
        rows = [r for r in csv.DictReader(fh) if r["status"] == "scored"]
    s0 = [r for r in rows if r["shares_source"] == "0"]
    s1 = [r for r in rows if r["shares_source"] == "1"]
    camp = eval_res["per_fire"]["camp_2018"]
    return {
        "events_coverage_csv_path": str(p),
        "scored_total": len(rows),
        "shares_source_0_csv": len(s0),
        "shares_source_1_csv": len(s1),
        "matches_recomputed_indep_n": len(s0) == camp["independent_events"]["n"],
        "matches_recomputed_shared_n": len(s1) == camp["shared_source_events"]["n"],
        "miss_v10_csv_indep": sum(int(r["miss_v10"]) for r in s0),
        "matches_recomputed_miss_v10": sum(int(r["miss_v10"]) for r in s0) == camp["independent_events"]["miss_v_10"],
    }


def main() -> int:
    ap = argparse.ArgumentParser(description="Run Exp 6 Part 1A (CertBind v2) and Part 2B (Empirical R-a v).")
    ap.add_argument("--skip-certbind", action="store_true")
    ap.add_argument("--skip-v", action="store_true")
    args = ap.parse_args()

    res_dir = ROOT / "results_exp6"
    res_dir.mkdir(parents=True, exist_ok=True)

    if not args.skip_certbind:
        t0 = time.perf_counter()
        cb = run_certbind_v2_suite(res_dir / "certbind_v2")
        cb["wall_s"] = round(time.perf_counter() - t0, 2)
        (res_dir / "exp6_certbind_v2_results.json").write_text(json.dumps(cb, indent=2) + "\n", encoding="utf-8")
        print("CertBind v2 verdicts:", json.dumps(cb["verdicts"]))
        print("CertBind v2 valid:", cb["valid_certificates"]["entry_time_valid"], "/", cb["valid_certificates"]["total"],
              "cont:", cb["valid_certificates"]["continuous_occupancy_valid"],
              "core_rej:", cb["tamper_suite"]["core_rejected"], "/5",
              "ext_rej:", cb["tamper_suite"]["extended_rejected"], "/3",
              "07a:", cb["tamper_suite"]["control_07a"]["valid"])
        print("Frozen v1 audit:", json.dumps(cb["frozen_v1_corpus_audit"]))

    if not args.skip_v:
        t0 = time.perf_counter()
        est = estimate_empirical_v_from_gofer()
        ev = evaluate_ra_on_heldout_rlf_fires(est["v_emp_kmh"], include_leave_by=True)
        cc = _crosscheck_camp_events_coverage(ev)
        payload = {
            "note": "Model output in retrospective replay scenarios. Creek 2020 is listed as a US FIT fire in wfg-software-max/work/A0/ACCESS_SUMMARY.md but was never read during v_emp estimation (0 parameters taken from it).",
            "estimation": est,
            "heldout_evaluation": ev,
            "camp_events_coverage_crosscheck": cc,
            "verdicts": {
                "P2B_1_zero_leakage": "PASS" if (est["n_calibration_fires"] == 19 and est["sealed_or_test_fires_read"] == 0) else "FAIL",
                "P2B_2_coverage": ev["verdict_P2B_2_coverage"],
                "P2B_3_monotone_and_utility": ev["verdict_P2B_3_monotone_and_utility"],
            },
            "wall_s": round(time.perf_counter() - t0, 2),
        }
        (res_dir / "exp6_empirical_spread_v_results.json").write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
        print(f"Empirical v_emp = {est['v_emp_kmh']} km/h ({est['v_emp_mps']} m/s)")
        print("Part 2B verdicts:", json.dumps(payload["verdicts"]))
        print("Part 2B pooled:", json.dumps(ev["pooled"], indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
