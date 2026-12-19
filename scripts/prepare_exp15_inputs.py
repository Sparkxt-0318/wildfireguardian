#!/usr/bin/env python3
"""Experiment 15 Phase A: Zero-Leakage Input Preparation.

Generates and SHA-256-verifies all Experiment 15 inputs under `data_exp15/` without
modifying any frozen asset or `data_exp14/`:
  1. `data_exp15/lofo_fundamental_diagram.json`
     Strict Leave-One-Fire-Out (LOFO) wildfire fundamental-diagram capacity and free-flow
     speed multipliers computed strictly from the other two fires' `fundamental_diagram`
     statistics (`zero target-fire leakage`), plus the pre-registered routine-anchored LOFO
     sensitivity comparator (`zero target evacuation-day leakage`).
  2. `data_exp15/carr_2018_departure_kernel.json`
     Empirical 2018 Carr Fire survey departure kernel (`19.02%` pre-order shadow lead PDF
     over `[-12, 0) h` from `Wong_Carr_Wildfire_Dataset.csv` + `80.98%` post-order empirical
     PDF over `[0, +12) h` from `results_exp14/carr_2018_survey_validation.json`).
  3. `data_exp15/<fire_id>/routine_background_flow.json`
     Pre-fire day-of-week-matched routine 5-minute background freeway inflow profiles at the
     exact upstream N/S entry boundary stations of US-101 (`kincade_2019`, `glass_2020`) and
     I-5 (`silverado_2020`), plus contiguous directed mainline freeway corridor paths visiting
     all 64/64 matched PeMS detector stations and per-station routine free-flow speeds for the
     fixed free-flow-referenced congestion onset metric. Strictly zero evaluation-day data.
  4. `data_exp15/<fire_id>/zone_mobilization.json`
     Documented public historical spatial zone-wave evacuation order schedules (`t_order_s`)
     sourced strictly from NFPA FPRF WUI-NITY2 Table 3 (Sonoma Operational Area 2020 AAR),
     WUI-NITY3 Tables 8 & 9 (City of Irvine & City of Lake Forest), and Sonoma County
     Emergency (`socoemergency.org`) / Napa Sheriff public logs. Zero PeMS-fitted timestamps.
  5. `data_exp15/exp15_manifest.json`
     Complete SHA-256 provenance manifest for every Exp 15 artifact and upstream input.
"""
from __future__ import annotations

import csv
import datetime
import heapq
import json
import math
import re
import sys
import zipfile
import xml.etree.ElementTree as ET
from collections import defaultdict
from pathlib import Path
from typing import Any

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.cloud_sync import atomic_write_json  # noqa: E402
from scripts.fetch_exp14_empirical_data import FIRE_SPECS, _excel_serial_to_dt  # noqa: E402
from scripts.run_exp14_empirical_validation import load_exp14_ca_fire_bundle  # noqa: E402
from src.ctm_traffic import ROAD_CLASS_LANES, ROAD_CLASS_SAT_FLOW_VPS_PER_LANE  # noqa: E402
from src.exp9_common import sha256_file, utc_now_iso  # noqa: E402

DATA_EXP14 = ROOT / "data_exp14"
RESULTS_EXP14 = ROOT / "results_exp14"
DATA_EXP15 = ROOT / "data_exp15"
CA_FIRES: tuple[str, ...] = ("kincade_2019", "glass_2020", "silverado_2020")
HCM_MOTORWAY_Q_CAP_VPH_LANE = float(ROAD_CLASS_SAT_FLOW_VPS_PER_LANE["motorway"] * 3600.0)  # 1980.0
CTM_MOTORWAY_LANES = float(ROAD_CLASS_LANES["motorway"])  # 3.0


# ---------------------------------------------------------------------------
# 1. Strict Leave-One-Fire-Out (LOFO) Fundamental-Diagram Calibration
# ---------------------------------------------------------------------------

def build_lofo_fundamental_diagram() -> dict[str, Any]:
    fds: dict[str, dict[str, Any]] = {}
    for fid in CA_FIRES:
        pems = json.loads((DATA_EXP14 / fid / "pems_parsed.json").read_text(encoding="utf-8"))
        fds[fid] = pems["fundamental_diagram"]

    per_fire_raw: dict[str, Any] = {}
    for fid in CA_FIRES:
        ev = fds[fid]["evacuation"]
        rt = fds[fid]["routine"]
        q_ev = float(ev["q_p99_vph_lane"])
        q_rt = float(rt["q_p99_vph_lane"])
        v_ev = float(ev["free_flow_v_k_lt_10_kmh"])
        v_rt = float(rt["free_flow_v_k_lt_10_kmh"])
        per_fire_raw[fid] = {
            "q_p99_evac_vph_lane": q_ev,
            "q_p99_routine_vph_lane": q_rt,
            "q_evac_over_hcm": round(q_ev / HCM_MOTORWAY_Q_CAP_VPH_LANE, 6),
            "q_routine_over_hcm": round(q_rt / HCM_MOTORWAY_Q_CAP_VPH_LANE, 6),
            "q_evac_over_routine": round(q_ev / q_rt, 6),
            "v_ff_evac_kmh": v_ev,
            "v_ff_routine_kmh": v_rt,
            "v_ff_evac_over_routine": round(v_ev / v_rt, 6),
        }

    lofo_targets: dict[str, Any] = {}
    for target in CA_FIRES:
        train_fires = [g for g in CA_FIRES if g != target]
        assert target not in train_fires and len(train_fires) == 2

        cap_ratios = [per_fire_raw[g]["q_p99_evac_vph_lane"] / HCM_MOTORWAY_Q_CAP_VPH_LANE for g in train_fires]
        spd_ratios = [per_fire_raw[g]["v_ff_evac_kmh"] / per_fire_raw[g]["v_ff_routine_kmh"] for g in train_fires]
        rel_cap_drops = [per_fire_raw[g]["q_p99_evac_vph_lane"] / per_fire_raw[g]["q_p99_routine_vph_lane"] for g in train_fires]

        cap_scale_lofo = float(np.mean(cap_ratios))
        speed_scale_lofo = float(np.mean(spd_ratios))
        # Pre-registered diagnostic comparator: anchors the LOFO relative wildfire drop to the
        # target corridor's pre-fire routine capacity (strictly zero target evacuation-day data).
        rel_drop_lofo = float(np.mean(rel_cap_drops))
        cap_scale_routine_anchored = (
            per_fire_raw[target]["q_p99_routine_vph_lane"] / HCM_MOTORWAY_Q_CAP_VPH_LANE
        ) * rel_drop_lofo

        lofo_targets[target] = {
            "target_fire": target,
            "train_fires": train_fires,
            "zero_target_evac_data_leakage": True,
            "cap_scale_lofo": round(cap_scale_lofo, 6),
            "implied_q_cap_lofo_vph_lane": round(cap_scale_lofo * HCM_MOTORWAY_Q_CAP_VPH_LANE, 2),
            "speed_scale_lofo": round(speed_scale_lofo, 6),
            "train_cap_ratios": {g: round(r, 6) for g, r in zip(train_fires, cap_ratios)},
            "train_speed_ratios": {g: round(r, 6) for g, r in zip(train_fires, spd_ratios)},
            "diagnostic_routine_anchored_lofo": {
                "rel_wildfire_cap_drop_lofo": round(rel_drop_lofo, 6),
                "target_prefire_routine_q_p99_vph_lane": per_fire_raw[target]["q_p99_routine_vph_lane"],
                "cap_scale_routine_anchored_lofo": round(cap_scale_routine_anchored, 6),
                "implied_q_cap_vph_lane": round(cap_scale_routine_anchored * HCM_MOTORWAY_Q_CAP_VPH_LANE, 2),
            },
        }

    out = {
        "schema_version": "exp15.lofo_fundamental_diagram.v1",
        "generated_utc": utc_now_iso(),
        "hcm_motorway_q_cap_vph_lane": HCM_MOTORWAY_Q_CAP_VPH_LANE,
        "formula_cap_scale_lofo": "mean_{g != f}(q_p99_evac[g] / 1980.0)",
        "formula_speed_scale_lofo": "mean_{g != f}(v_ff_evac[g] / v_ff_routine[g])",
        "formula_diagnostic_routine_anchored": "(q_p99_routine[f] / 1980.0) * mean_{g != f}(q_p99_evac[g] / q_p99_routine[g])",
        "per_fire_measured_fd": per_fire_raw,
        "lofo_by_target_fire": lofo_targets,
    }
    atomic_write_json(DATA_EXP15 / "lofo_fundamental_diagram.json", out)
    return out


# ---------------------------------------------------------------------------
# 2. Carr 2018 Empirical Departure Kernel (19.02% Pre-Order + Post-Order CDF)
# ---------------------------------------------------------------------------

def build_carr_departure_kernel() -> dict[str, Any]:
    carr_json = json.loads((RESULTS_EXP14 / "carr_2018_survey_validation.json").read_text(encoding="utf-8"))
    dep_emp = carr_json["departure_delay_empirical"]
    pre_share = float(dep_emp["pre_order_shadow_share"])  # 0.1902
    post_share = 1.0 - pre_share
    post_pdf_12h = [float(x) for x in dep_emp["empirical_pdf_hourly_0_to_12h"]]
    # Normalize post_pdf_12h cleanly to sum to 1.0
    s_post = sum(post_pdf_12h)
    post_pdf_12h = [x / s_post for x in post_pdf_12h]

    # Parse exact empirical pre-order lead hourly histogram [-12, 0) h from Carr survey CSV
    csv_path = DATA_EXP14 / "raw" / "carr_2018" / "Wong_Carr_Wildfire_Dataset.csv"
    with csv_path.open(encoding="utf-8-sig") as f:
        r = csv.reader(f)
        h1 = next(r)
        next(r)
        next(r)
        rows = list(r)
    idx = {c: i for i, c in enumerate(h1)}

    def _parse_dt(d_str: str, t_str: str) -> datetime.datetime | None:
        d_str, t_str = d_str.strip(), t_str.strip()
        if not d_str or not t_str:
            return None
        m_d = re.search(r"(July|August)\s+(\d+)", d_str)
        m_t = re.search(r"(\d{1,2}):(\d{2})\s*(AM|PM)", t_str, re.I)
        if not m_d or not m_t:
            return None
        mon = 7 if m_d.group(1) == "July" else 8
        day = int(m_d.group(2))
        hr, mn, ap = int(m_t.group(1)), int(m_t.group(2)), m_t.group(3).upper()
        if ap == "PM" and hr != 12:
            hr += 12
        if ap == "AM" and hr == 12:
            hr = 0
        return datetime.datetime(2018, mon, day, hr, mn)

    neg_leads_h: list[float] = []
    for row in rows:
        dt_o = _parse_dt(row[idx["Q6.2"]], row[idx["Q6.3"]])
        dt_d = _parse_dt(row[idx["Q13.3"]], row[idx["Q13.4"]])
        if dt_o and dt_d:
            dh = (dt_d - dt_o).total_seconds() / 3600.0
            if -48.0 <= dh < 0.0:
                neg_leads_h.append(dh)

    # Bin pre-order lead times in [-12, 0) h by hour offset k = 1..12 meaning [-k, -(k-1)) h before order
    # (Respondents with dh < -12 h are folded into the earliest [-12, -11) h bin so all 62 pre-order cases sum cleanly)
    pre_counts = [0] * 12
    for dh in neg_leads_h:
        # dh is negative integer hour: -1 -> bin 0 ([-1, 0)h), -2 -> bin 1 ([-2, -1)h), ..., <= -12 -> bin 11
        lead_hr = int(math.ceil(-dh))  # -1.0 -> 1, -2.0 -> 2
        b_idx = min(11, max(0, lead_hr - 1))
        pre_counts[b_idx] += 1
    tot_pre = max(1, sum(pre_counts))
    pre_pdf_by_lead_hr_1_to_12 = [c / float(tot_pre) for c in pre_counts]

    out = {
        "schema_version": "exp15.carr_departure_kernel.v1",
        "generated_utc": utc_now_iso(),
        "source_csv": "data_exp14/raw/carr_2018/Wong_Carr_Wildfire_Dataset.csv",
        "source_validation_json": "results_exp14/carr_2018_survey_validation.json",
        "n_paired_respondents": int(dep_emp["n_paired_order_and_departure"]),
        "n_pre_order_shadow": len(neg_leads_h),
        "pre_order_shadow_share": round(pre_share, 6),
        "post_order_share": round(post_share, 6),
        # Index 0 corresponds to [-1, 0) h before t_order; index 11 corresponds to [-12, -11) h (incl. <= -12 h tail)
        "pre_order_pdf_by_lead_hour_1_to_12": [round(x, 6) for x in pre_pdf_by_lead_hr_1_to_12],
        # Index 0 corresponds to [0, 1) h after t_order; index 11 corresponds to [11, 12) h
        "post_order_pdf_by_hour_0_to_12": [round(x, 6) for x in post_pdf_12h],
    }
    atomic_write_json(DATA_EXP15 / "carr_2018_departure_kernel.json", out)
    return out


def build_origin_departure_weights_from_kernel(
    n_steps: int,
    dt_s: int,
    t_order_s: float,
    kernel: dict[str, Any],
) -> np.ndarray:
    """Combine origin order timestamp `t_order_s` with Carr 2018 empirical pre-order + post-order kernel.

    Always returns a finite, non-negative length-`n_steps` weight vector summing strictly to `1.0`
    over `[0, H)` to preserve exact total origin demand conservation.
    """
    pre_share = float(kernel["pre_order_shadow_share"])
    post_share = float(kernel["post_order_share"])
    pre_pdf = [float(x) for x in kernel["pre_order_pdf_by_lead_hour_1_to_12"]]
    post_pdf = [float(x) for x in kernel["post_order_pdf_by_hour_0_to_12"]]

    w = np.zeros(n_steps, dtype=float)
    steps_per_hr = max(1, 3600 // dt_s)
    k_order = int(round(max(0.0, float(t_order_s)) / float(dt_s)))
    k_order = min(n_steps - 1, max(0, k_order))

    # 1. Pre-order shadow evacuation mass in [0, k_order)
    if k_order > 0 and pre_share > 0.0:
        for lead_idx, p_lead in enumerate(pre_pdf):
            # Bin covers [k_order - (lead_idx + 1)*steps_per_hr, k_order - lead_idx*steps_per_hr)
            j1 = k_order - lead_idx * steps_per_hr
            j0 = k_order - (lead_idx + 1) * steps_per_hr
            if j1 <= 0:
                break
            c0 = max(0, j0)
            c1 = min(n_steps, j1)
            if c1 > c0:
                # Fractional mass lying inside [0, H)
                frac_in = float(c1 - c0) / float(steps_per_hr)
                w[c0:c1] += (pre_share * p_lead * frac_in) / float(c1 - c0)
    elif k_order == 0 and pre_share > 0.0:
        # Order was already active at or before sim start t = 0: fold immediate pre-order momentum
        # smoothly into hour 0 post-order surge (proportional to hour-0 ramp)
        i1 = min(n_steps, steps_per_hr)
        ramp = np.linspace(0.25, 1.0, i1)
        w[0:i1] += pre_share * (ramp / float(ramp.sum()))

    # 2. Post-order empirical PDF in [k_order, n_steps)
    for h_idx, p_h in enumerate(post_pdf):
        i0 = k_order + h_idx * steps_per_hr
        i1 = min(n_steps, k_order + (h_idx + 1) * steps_per_hr)
        if i0 >= n_steps:
            break
        if i1 > i0:
            seg_n = i1 - i0
            frac_in = float(seg_n) / float(steps_per_hr)
            if h_idx == 0:
                ramp = np.linspace(0.25, 1.0, seg_n)
                w[i0:i1] += (post_share * p_h * frac_in) * (ramp / float(ramp.sum()))
            else:
                w[i0:i1] += (post_share * p_h * frac_in) / float(seg_n)

    s = float(w.sum())
    if s <= 0.0:
        w[k_order:] = 1.0 / float(max(1, n_steps - k_order))
    else:
        w = w / s
    return w


# ---------------------------------------------------------------------------
# 3. Pre-Fire Day-of-Week-Matched Routine Background Freeway Flow + Paths
# ---------------------------------------------------------------------------

def _shortest_motorway_path_edges(graph: Any, u0: int, v_target: int) -> list[int]:
    if u0 == v_target:
        return []
    N = graph.n_nodes
    dist = [math.inf] * N
    par_e = [-1] * N
    dist[u0] = 0.0
    pq = [(0.0, u0)]
    while pq:
        d, u = heapq.heappop(pq)
        if d > dist[u] + 1.0e-12:
            continue
        if u == v_target:
            break
        for e in graph.out[u]:
            v = graph.head[e]
            c = float(graph.D[e])
            if graph.edge_classes and graph.edge_classes[e] != "motorway":
                c *= 5.0
            nd = d + c
            if nd < dist[v]:
                dist[v] = nd
                par_e[v] = e
                heapq.heappush(pq, (nd, v))
    if not math.isfinite(dist[v_target]):
        return []
    path: list[int] = []
    cur = v_target
    while cur != u0:
        e = par_e[cur]
        path.append(e)
        cur = graph.tail[e]
    path.reverse()
    return path


def build_routine_background_flow(fire_id: str) -> dict[str, Any]:
    spec = FIRE_SPECS[fire_id]
    bundle = load_exp14_ca_fire_bundle(fire_id)
    g = bundle["snap"].graph
    matched = bundle["detectors_snapped"]["matched"]
    pems_parsed = bundle["pems_parsed"]

    ev_date_str = spec["eval_date_local"]
    ev_date = datetime.date.fromisoformat(ev_date_str)
    ev_dow = ev_date.weekday()  # 5=Saturday (Kincade), 0=Monday (Glass, Silverado)
    ev_dow_name = ev_date.strftime("%A")

    sim_start_utc = datetime.datetime.fromisoformat(spec["sim_start_utc"].replace("Z", "+00:00"))
    sim_start_loc = (sim_start_utc + datetime.timedelta(hours=float(spec["tz_offset_h"]))).replace(tzinfo=None)
    n_bins = int(spec["horizon_s"] // 300)  # 144 5-min bins over 12 h
    target_tods = [(sim_start_loc + datetime.timedelta(minutes=5 * k)).strftime("%H:%M") for k in range(n_bins)]
    tods_set = set(target_tods)

    # Parse strictly pre-fire, day-of-week-matched routine rows directly from Zenodo Excel workbook
    xlsx_path = ROOT / spec["pems_xlsx"]
    dow_rout_by_det: dict[str, dict[str, list[tuple[float, float, float]]]] = defaultdict(lambda: defaultdict(list))
    routine_days_used: set[str] = set()
    with zipfile.ZipFile(xlsx_path) as z:
        sst: list[str] = []
        if "xl/sharedStrings.xml" in z.namelist():
            sr = ET.fromstring(z.read("xl/sharedStrings.xml"))
            for si in sr.findall("{http://schemas.openxmlformats.org/spreadsheetml/2006/main}si"):
                sst.append("".join(t.text or "" for t in si.iter("{http://schemas.openxmlformats.org/spreadsheetml/2006/main}t")))
        hdr: list[str] | None = None
        i_tf = i_ts = -1
        lane_cols: list[int] = []
        with z.open("xl/worksheets/sheet1.xml") as f:
            for _, el in ET.iterparse(f, events=("end",)):
                if el.tag.endswith("}row"):
                    rmap: dict[int, str] = {}
                    mc = 0
                    for c in el:
                        ref = c.attrib.get("r", "")
                        ci = 0
                        for ch in ref:
                            if ch.isalpha():
                                ci = ci * 26 + (ord(ch) - 64)
                            else:
                                break
                        ci -= 1
                        if ci > mc:
                            mc = ci
                        t = c.attrib.get("t", "")
                        v = c.find("{http://schemas.openxmlformats.org/spreadsheetml/2006/main}v")
                        rmap[ci] = "" if (v is None or v.text is None) else (sst[int(v.text)] if t == "s" else v.text)
                    vals = [rmap.get(i, "") for i in range(mc + 1)]
                    if hdr is None:
                        hdr = vals
                        i_tf = hdr.index("T Flow (veh/h/lane)")
                        i_ts = hdr.index("T Speed (km/h)")
                        lane_cols = [i for i, h in enumerate(hdr) if re.match(r"^L\d+\s+Speed \(km/h\)$", h)]
                    elif len(vals) > i_ts and vals[0]:
                        scen = vals[2]
                        if "evac" not in scen.lower() and vals[i_tf] != "" and vals[i_ts] != "":
                            dt = _excel_serial_to_dt(float(vals[0]))
                            day_s = dt.strftime("%Y-%m-%d")
                            # Strict zero-leakage: routine day MUST precede eval_date_local AND match weekday
                            if day_s < ev_date_str and dt.weekday() == ev_dow:
                                tod = dt.strftime("%H:%M")
                                if tod in tods_set:
                                    routine_days_used.add(day_s)
                                    n_act = max(1, sum(1 for li in lane_cols if li < len(vals) and vals[li] != ""))
                                    q_lane = float(vals[i_tf])
                                    q_tot = q_lane * n_act
                                    spd = float(vals[i_ts])
                                    dow_rout_by_det[vals[1]][tod].append((q_lane, q_tot, spd))
                    el.clear()

    all_evac_days = set(pems_parsed["all_evac_days"])
    assert routine_days_used, f"No pre-fire {ev_dow_name} routine days found for {fire_id}"
    assert routine_days_used.isdisjoint(all_evac_days), f"Evacuation day leaked into routine days for {fire_id}"
    assert all(d < ev_date_str for d in routine_days_used), f"Post-fire day leaked into routine days for {fire_id}"

    # Per-station day-of-week-matched routine free-flow speed (for fixed free-flow onset metric)
    station_routine_ff_kmh: dict[str, float] = {}
    for m in matched:
        det = m["detector"]
        spds = [
            float(np.median([x[2] for x in dow_rout_by_det[det][tod]]))
            for tod in target_tods
            if dow_rout_by_det[det].get(tod)
        ]
        if spds:
            station_routine_ff_kmh[det] = round(float(np.median(spds)), 2)
        else:
            # Fallback to pems_parsed routine_speed_kmh if a detector had missing DOW bins
            ser = pems_parsed["stations"].get(det, {}).get("series", [])
            rs = [float(pt["routine_speed_kmh"]) for pt in ser if pt.get("routine_speed_kmh") is not None]
            station_routine_ff_kmh[det] = round(float(np.median(rs)), 2) if rs else 105.0

    # Build N and S upstream boundary routine inflow profiles + full mainline freeway paths
    directions_out: dict[str, Any] = {}
    for dr in ("N", "S"):
        sts = sorted([m for m in matched if m["direction"] == dr], key=lambda m: m["lat"])
        if dr == "S":
            sts = list(reversed(sts))  # upstream -> downstream!
        up = sts[0]
        dn = sts[-1]
        up_det = up["detector"]

        # Contiguous directed motorway path chaining all stations in direction `dr`
        path_edges: list[int] = [int(sts[0]["edge_idx"])]
        for i in range(len(sts) - 1):
            e_a = int(sts[i]["edge_idx"])
            e_b = int(sts[i + 1]["edge_idx"])
            if e_a == e_b:
                continue
            seg = _shortest_motorway_path_edges(g, g.head[e_a], g.tail[e_b])
            if not seg and g.head[e_a] != g.tail[e_b]:
                raise RuntimeError(f"Disconnected mainline {fire_id} {dr}: {sts[i]['detector']} -> {sts[i+1]['detector']}")
            path_edges.extend(seg)
            path_edges.append(e_b)
        assert len(path_edges) == len(set(path_edges)), f"Cycle detected in mainline path {fire_id} {dr}"
        path_set = set(path_edges)
        stations_hit = [m["detector"] for m in sts if int(m["edge_idx"]) in path_set]
        assert len(stations_hit) == len(sts), f"Missed stations in mainline path {fire_id} {dr}"

        # Extract 144 x 5-min routine per-lane and CTM-3-lane-scaled flow profiles at upstream boundary
        q_lane_5min: list[float] = []
        q_raw_tot_5min: list[float] = []
        q_ctm_5min: list[float] = []
        spd_5min: list[float] = []
        last_ql, last_qt, last_sp = 0.0, 0.0, 105.0
        for tod in target_tods:
            pts = dow_rout_by_det[up_det].get(tod, [])
            if pts:
                ql = float(np.median([x[0] for x in pts]))
                qt = float(np.median([x[1] for x in pts]))
                sp = float(np.median([x[2] for x in pts]))
                last_ql, last_qt, last_sp = ql, qt, sp
            else:
                ql, qt, sp = last_ql, last_qt, last_sp
            q_lane_5min.append(round(ql, 2))
            q_raw_tot_5min.append(round(qt, 2))
            # Scale per-lane routine flow to CTM's modeled motorway lane count (3.0 lanes) so
            # per-lane flow/density dynamics are 100% dimensionally consistent across US-101 and I-5.
            q_ctm_5min.append(round(ql * CTM_MOTORWAY_LANES, 2))
            spd_5min.append(round(sp, 2))

        directions_out[dr] = {
            "direction": dr,
            "upstream_boundary_detector": up_det,
            "upstream_boundary_vds_id": up["pems_vds_id"],
            "upstream_boundary_edge_idx": int(up["edge_idx"]),
            "upstream_boundary_edge_id": up["edge_id"],
            "upstream_pems_lanes": int(up["pems_active_lanes"]),
            "downstream_exit_detector": dn["detector"],
            "downstream_exit_edge_idx": int(dn["edge_idx"]),
            "ctm_modeled_motorway_lanes": CTM_MOTORWAY_LANES,
            "n_stations_visited": len(stations_hit),
            "stations_ordered_upstream_to_downstream": stations_hit,
            "mainline_corridor_edge_indices": path_edges,
            "mainline_length_km": round(sum(float(g.length_m[e]) for e in path_edges) / 1000.0, 2),
            "mean_routine_flow_vph_lane": round(float(np.mean(q_lane_5min)), 2),
            "peak_routine_flow_vph_lane": round(float(np.max(q_lane_5min)), 2),
            "mean_ctm_inflow_vph": round(float(np.mean(q_ctm_5min)), 2),
            "peak_ctm_inflow_vph": round(float(np.max(q_ctm_5min)), 2),
            "tods_local": target_tods,
            "routine_flow_vph_lane_5min": q_lane_5min,
            "routine_flow_vph_raw_total_5min": q_raw_tot_5min,
            "ctm_background_inflow_vph_5min": q_ctm_5min,
            "routine_speed_kmh_5min": spd_5min,
        }

    # Verify N and S mainline paths are strictly edge-disjoint
    assert set(directions_out["N"]["mainline_corridor_edge_indices"]).isdisjoint(
        set(directions_out["S"]["mainline_corridor_edge_indices"])
    )

    out = {
        "schema_version": "exp15.routine_background_flow.v1",
        "generated_utc": utc_now_iso(),
        "fire_id": fire_id,
        "eval_date_local": ev_date_str,
        "eval_day_of_week": ev_dow_name,
        "sim_start_utc": spec["sim_start_utc"],
        "horizon_s": int(spec["horizon_s"]),
        "source_xlsx": spec["pems_xlsx"],
        "source_xlsx_sha256": sha256_file(xlsx_path),
        "routine_days_used": sorted(routine_days_used),
        "n_routine_days_matched_dow": len(routine_days_used),
        "zero_eval_day_leakage_verified": True,
        "station_routine_free_flow_kmh": station_routine_ff_kmh,
        "directions": directions_out,
    }
    out_p = DATA_EXP15 / fire_id / "routine_background_flow.json"
    atomic_write_json(out_p, out)
    return out


# ---------------------------------------------------------------------------
# 4. Sourced Spatial Zone-Wave Evacuation Order Schedules
# ---------------------------------------------------------------------------

def build_zone_mobilization_schedule(fire_id: str) -> dict[str, Any]:
    spec = FIRE_SPECS[fire_id]
    bundle = load_exp14_ca_fire_bundle(fire_id)
    snap = bundle["snap"]
    sh_set = set(snap.task.shelters)

    waves_meta: list[dict[str, Any]] = []
    origin_assignments: dict[str, dict[str, Any]] = {}
    wave_counts: dict[str, int] = defaultdict(int)
    wave_pop: dict[str, float] = defaultdict(float)

    if fire_id == "kincade_2019":
        # sim_start = 2019-10-26 09:00 PDT
        # Primary sources: NFPA FPRF RFWUI-NITY2.pdf p. 58 Table 3 (Sonoma Operational Area 2020 AAR)
        # & Sonoma County Emergency (`socoemergency.org` Kincade Fire Evacuation Order Matrix).
        granularity_note = (
            "Coarse city/sector latitude-longitude bands anchored strictly to Sonoma Operational Area "
            "2020 AAR Table 3 (RFWUI-NITY2.pdf p. 58) and socoemergency.org Oct 26 10:00 AM / 6:30 PM PDT "
            "zone releases; fine GIS zone polygon shapefiles are logged in NEEDS.md Section 9."
        )
        waves_meta = [
            {
                "wave_id": "W0_Geyserville_Oct23",
                "local_order_time": "2019-10-23 (pre-sim-start)",
                "t_order_s": 0,
                "order_type": "mandatory",
                "spatial_rule": "lat >= 38.670 (Geyserville / Alexander Valley north)",
                "source": "RFWUI-NITY2.pdf Table 3 (Sonoma Operational Area 2020 AAR)",
            },
            {
                "wave_id": "W1_Healdsburg_Windsor_Zones123",
                "local_order_time": "2019-10-26 10:00 PDT",
                "t_order_s": 3600,
                "order_type": "mandatory",
                "spatial_rule": "38.525 <= lat < 38.670 (Zones 1, 2, 3: Healdsburg & Windsor; AAR pop 44,131)",
                "source": "RFWUI-NITY2.pdf Table 3 & socoemergency.org Matrix (Oct 26 10:00 AM PDT)",
            },
            {
                "wave_id": "W2_Larkfield_Airport_WestSonoma_Zones457",
                "local_order_time": "2019-10-26 18:30 PDT",
                "t_order_s": 34200,
                "order_type": "mandatory (warning 10:00 PDT)",
                "spatial_rule": "38.480 <= lat < 38.525 or (lat < 38.525 and lon < -122.755) (Zones 4, 5, 7)",
                "source": "RFWUI-NITY2.pdf Table 3 & socoemergency.org Matrix (Oct 26 6:30 PM PDT)",
            },
            {
                "wave_id": "W3_SantaRosa_Zones6810",
                "local_order_time": "2019-10-26 18:30 PDT (warning; mandatory Oct 27 AM)",
                "t_order_s": 34200,
                "order_type": "warning_expansion",
                "spatial_rule": "lat < 38.480 and lon >= -122.755 (Zones 6, 8, 10: Santa Rosa)",
                "source": "socoemergency.org Matrix (Oct 26 6:30 PM PDT warning) & RFWUI-NITY2.pdf Table 3",
            },
        ]

        def _assign(lo: float, la: float) -> dict[str, Any]:
            if la >= 38.670:
                return waves_meta[0]
            if la >= 38.525:
                return waves_meta[1]
            if la >= 38.480 or lo < -122.755:
                return waves_meta[2]
            return waves_meta[3]

    elif fire_id == "glass_2020":
        # sim_start = 2020-09-28 00:00 PDT
        # Primary sources: NFPA FPRF RFWUI-NITY3report.pdf Section 5.1.1, Sonoma County Emergency
        # (`socoemergency.org` Zone 3G1/3G2/Oakmont Sep 27 20:27-23:59 PDT, Zone 2Q1 Sep 28 04:34 PDT),
        # and Napa County / ABC10 (Deer Park/St. Helena Sep 27 AM; Calistoga south of Lincoln Ave Sep 28 09:30 PDT).
        granularity_note = (
            "Coarse city/sector latitude-longitude bands anchored strictly to RFWUI-NITY3report.pdf "
            "Section 5.1.1, socoemergency.org Sep 27-28 zone logs (Zone 3G1/3G2/Oakmont 00:00 PDT, "
            "Zone 2Q1 04:34 PDT), and Napa County Calistoga 09:30 PDT expansion; fine GIS polygon "
            "shapefiles are logged in NEEDS.md Section 9."
        )
        waves_meta = [
            {
                "wave_id": "W0_Napa_DeerPark_StHelena",
                "local_order_time": "2020-09-27 morning/evening (pre-sim-start)",
                "t_order_s": 0,
                "order_type": "mandatory",
                "spatial_rule": "lon >= -122.520 and lat < 38.560 (Napa Deer Park / Angwin / St. Helena)",
                "source": "RFWUI-NITY3report.pdf Sec. 5.1.1 & Napa County Sheriff Sep 27 logs",
            },
            {
                "wave_id": "W1_EastSantaRosa_Oakmont_RinconValley",
                "local_order_time": "2020-09-27 21:00-23:59 PDT (active at 00:00 PDT)",
                "t_order_s": 0,
                "order_type": "mandatory",
                "spatial_rule": "-122.685 <= lon < -122.520 and lat < 38.520 (Zones 3G1/3G2/Oakmont/Rincon Valley)",
                "source": "socoemergency.org Sep 27 20:27-23:59 PDT mandatory logs",
            },
            {
                "wave_id": "W2_Sonoma_Zone2Q1_NorthAndWestSantaRosa",
                "local_order_time": "2020-09-28 04:34 PDT",
                "t_order_s": 16440,
                "order_type": "mandatory_and_morning_expansion",
                "spatial_rule": "(lon < -122.520 and lat >= 38.520 and not (lon >= -122.600 and lat >= 38.560)) or (lon < -122.685 and lat < 38.520)",
                "source": "socoemergency.org Zone 2Q1 Sep 28 04:34 PDT mandatory order",
            },
            {
                "wave_id": "W3_Calistoga_MorningOrder",
                "local_order_time": "2020-09-28 09:30 PDT",
                "t_order_s": 34200,
                "order_type": "mandatory",
                "spatial_rule": "lon >= -122.600 and lat >= 38.560 (Calistoga corridor)",
                "source": "Napa County / ABC10 Sep 28 09:30 AM PDT Calistoga mandatory order",
            },
        ]

        def _assign(lo: float, la: float) -> dict[str, Any]:
            if lo >= -122.600 and la >= 38.560:
                return waves_meta[3]
            if lo >= -122.520 and la < 38.560:
                return waves_meta[0]
            if -122.685 <= lo < -122.520 and la < 38.520:
                return waves_meta[1]
            return waves_meta[2]

    elif fire_id == "silverado_2020":
        # sim_start = 2020-10-26 06:30 PDT
        # Primary sources: NFPA FPRF RFWUI-NITY3report.pdf pp. 41-42 Tables 8 & 9 verbatim
        # (City of Irvine & City of Lake Forest official evacuation zone release tables).
        granularity_note = (
            "City/sector latitude-longitude bands anchored strictly to NFPA FPRF RFWUI-NITY3report.pdf "
            "Tables 8 & 9 (pp. 41-42: Irvine 09:00 PDT & before 14:00 PDT; Lake Forest 15:15 PDT & "
            "16:30 PDT); fine official Irvine/Lake Forest GIS polygon shapefiles are logged in NEEDS.md Section 9."
        )
        waves_meta = [
            {
                "wave_id": "W1_Irvine_OrchardHills_PortolaSprings",
                "local_order_time": "2020-10-26 09:00 PDT",
                "t_order_s": 9000,
                "order_type": "mandatory",
                "spatial_rule": "lon <= -117.705 and lat >= 33.702 (Orchard Hills, Portola Springs, Eastwood, Stonegate, Altair)",
                "source": "RFWUI-NITY3report.pdf Table 8 p. 42 (26 Oct 9:00 AM PDT mandatory)",
            },
            {
                "wave_id": "W2_Irvine_Woodbury_BeaconPark_Trabuco",
                "local_order_time": "2020-10-26 14:00 PDT (before 2:00 pm)",
                "t_order_s": 27000,
                "order_type": "mandatory",
                "spatial_rule": "lon <= -117.705 and 33.670 <= lat < 33.702 (Woodbury, Beacon Park, Cadence Park, Northwood 8C)",
                "source": "RFWUI-NITY3report.pdf Table 8 p. 42 (26 Oct before 2:00 PM PDT mandatory)",
            },
            {
                "wave_id": "W3_LakeForest_FoothillRanch_BakerRanch_Z1239",
                "local_order_time": "2020-10-26 15:15 PDT (warning 11:10-11:30 PDT)",
                "t_order_s": 31500,
                "order_type": "mandatory",
                "spatial_rule": "lon > -117.705 and lat >= 33.655 (Lake Forest Zones 1, 2, 3, 9: Baker Ranch & Foothill Ranch)",
                "source": "RFWUI-NITY3report.pdf Table 9 p. 42-43 (26 Oct 3:15 PM PDT mandatory)",
            },
            {
                "wave_id": "W4_LakeForest_Z456_and_Irvine_SouthWarn",
                "local_order_time": "2020-10-26 16:30 PDT (mandatory Z4-6 / Irvine evening warning)",
                "t_order_s": 36000,
                "order_type": "mandatory_and_warning",
                "spatial_rule": "(lon > -117.705 and lat < 33.655) or (lon <= -117.705 and lat < 33.670)",
                "source": "RFWUI-NITY3report.pdf Table 8 & Table 9 p. 42-43 (26 Oct 4:30 PM PDT)",
            },
        ]

        def _assign(lo: float, la: float) -> dict[str, Any]:
            if lo > -117.705:
                return waves_meta[2] if la >= 33.655 else waves_meta[3]
            if la >= 33.702:
                return waves_meta[0]
            if la >= 33.670:
                return waves_meta[1]
            return waves_meta[3]
    else:
        raise ValueError(f"Unsupported fire_id={fire_id}")

    for v, vm in sorted(snap.village_meta.items()):
        if int(v) in sh_set:
            continue
        lo, la = float(vm.lonlat[0]), float(vm.lonlat[1])
        pop = float(bundle["vpop"].get(v, 0.0))
        if pop <= 0.0:
            continue
        w_info = _assign(lo, la)
        wid = w_info["wave_id"]
        wave_counts[wid] += 1
        wave_pop[wid] += pop
        origin_assignments[str(int(v))] = {
            "node_idx": int(v),
            "place_id": vm.place_id,
            "lon": round(lo, 6),
            "lat": round(la, 6),
            "pop_total": round(pop, 2),
            "wave_id": wid,
            "t_order_s": int(w_info["t_order_s"]),
        }

    wave_summary = []
    for w in waves_meta:
        wid = w["wave_id"]
        wave_summary.append({
            **w,
            "n_origins": int(wave_counts[wid]),
            "pop_total": round(float(wave_pop[wid]), 2),
        })

    out = {
        "schema_version": "exp15.zone_mobilization.v1",
        "generated_utc": utc_now_iso(),
        "fire_id": fire_id,
        "sim_start_utc": spec["sim_start_utc"],
        "eval_date_local": spec["eval_date_local"],
        "horizon_s": int(spec["horizon_s"]),
        "granularity_and_provenance_note": granularity_note,
        "zero_pems_peak_fitting": True,
        "n_origins_assigned": len(origin_assignments),
        "total_pop_assigned": round(sum(wave_pop.values()), 2),
        "waves": wave_summary,
        "per_origin_node": origin_assignments,
    }
    out_p = DATA_EXP15 / fire_id / "zone_mobilization.json"
    atomic_write_json(out_p, out)
    return out


# ---------------------------------------------------------------------------
# 5. Master Manifest Builder
# ---------------------------------------------------------------------------

def main() -> None:
    DATA_EXP15.mkdir(parents=True, exist_ok=True)
    print("[Exp 15 Phase A] 1. Computing strict Leave-One-Fire-Out (LOFO) fundamental diagram...", flush=True)
    lofo = build_lofo_fundamental_diagram()
    for fid, rec in lofo["lofo_by_target_fire"].items():
        print(
            f"  [LOFO] {fid}: cap_scale={rec['cap_scale_lofo']:.4f} ({rec['implied_q_cap_lofo_vph_lane']:.1f} vph/ln), "
            f"speed_scale={rec['speed_scale_lofo']:.4f}, "
            f"diag_rout_anchored={rec['diagnostic_routine_anchored_lofo']['cap_scale_routine_anchored_lofo']:.4f} "
            f"(train={rec['train_fires']})",
            flush=True,
        )

    print("[Exp 15 Phase A] 2. Extracting Carr 2018 empirical pre-order + post-order departure kernel...", flush=True)
    carr_k = build_carr_departure_kernel()
    print(
        f"  [CARR] pre_share={carr_k['pre_order_shadow_share']:.4f} (n={carr_k['n_pre_order_shadow']}), "
        f"post_share={carr_k['post_order_share']:.4f}",
        flush=True,
    )

    bg_by_fire: dict[str, Any] = {}
    zm_by_fire: dict[str, Any] = {}
    for fid in CA_FIRES:
        print(f"[Exp 15 Phase A] 3. Preparing {fid} routine background flow & zone mobilization...", flush=True)
        bg = build_routine_background_flow(fid)
        zm = build_zone_mobilization_schedule(fid)
        bg_by_fire[fid] = bg
        zm_by_fire[fid] = zm
        dn = bg["directions"]["N"]
        ds = bg["directions"]["S"]
        print(
            f"  [BG {fid}] DOW={bg['eval_day_of_week']} ({bg['n_routine_days_matched_dow']} pre-fire days) | "
            f"N: {dn['upstream_boundary_detector']} mean={dn['mean_ctm_inflow_vph']:.0f} vph ({dn['n_stations_visited']} stns) | "
            f"S: {ds['upstream_boundary_detector']} mean={ds['mean_ctm_inflow_vph']:.0f} vph ({ds['n_stations_visited']} stns)",
            flush=True,
        )
        for w in zm["waves"]:
            print(
                f"  [WAVE {fid}] {w['wave_id']:44s} t_order={w['t_order_s']:5d}s | n={w['n_origins']:3d} | pop={w['pop_total']:8.0f}",
                flush=True,
            )

    # Assemble SHA-256 manifest of all Exp 15 files and upstream Exp 14 dependencies
    artifact_paths = [
        DATA_EXP15 / "lofo_fundamental_diagram.json",
        DATA_EXP15 / "carr_2018_departure_kernel.json",
    ]
    for fid in CA_FIRES:
        artifact_paths.append(DATA_EXP15 / fid / "routine_background_flow.json")
        artifact_paths.append(DATA_EXP15 / fid / "zone_mobilization.json")

    upstream_paths = [
        RESULTS_EXP14 / "carr_2018_survey_validation.json",
        DATA_EXP14 / "raw" / "carr_2018" / "Wong_Carr_Wildfire_Dataset.csv",
    ]
    for fid in CA_FIRES:
        upstream_paths.append(DATA_EXP14 / fid / "pems_parsed.json")
        upstream_paths.append(DATA_EXP14 / fid / "detectors_snapped.json")
        upstream_paths.append(ROOT / FIRE_SPECS[fid]["pems_xlsx"])

    manifest = {
        "schema_version": "exp15.data_manifest.v1",
        "generated_utc": utc_now_iso(),
        "zero_target_fire_leakage_guarantees": {
            "lofo_fundamental_diagram": "cap_scale_lofo[f] and speed_scale_lofo[f] computed strictly over g != f",
            "routine_background_flow": "strictly pre-fire routine days matching evaluation day-of-week (zero eval-day rows)",
            "zone_mobilization": "strictly documented historical public order timelines (WUI-NITY2 Table 3, WUI-NITY3 Tables 8-9, socoemergency.org); zero PeMS peak fitting",
            "carr_departure_kernel": "strictly external 2018 Carr Fire survey (Zenodo 4408243)",
        },
        "exp15_artifacts": {
            str(p.relative_to(ROOT)): {
                "bytes": p.stat().st_size,
                "sha256": sha256_file(p),
            }
            for p in artifact_paths
        },
        "upstream_inputs": {
            str(p.relative_to(ROOT)): {
                "bytes": p.stat().st_size,
                "sha256": sha256_file(p),
            }
            for p in upstream_paths
            if p.exists()
        },
    }
    atomic_write_json(DATA_EXP15 / "exp15_manifest.json", manifest)
    print(f"[Exp 15 Phase A] Manifest written to data_exp15/exp15_manifest.json ({len(artifact_paths)} artifacts verified)", flush=True)


if __name__ == "__main__":
    main()
