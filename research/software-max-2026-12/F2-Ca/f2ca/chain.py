"""The chain on one fire, written as one JSON or GeoJSON file per layer (PROTOCOL 3). Writes only into the replay
folder and RUN/work/F2-Ca. Every layer carries a label: observed timing, model output, or unchecked."""
from __future__ import annotations

import csv
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np

from . import core
from . import solver

RLF = Path("/Users/jp/Desktop/wfg-road-lost-first")
A4_ORDERS = core.RUN / "work/A4/order_times.csv"
EA_ZONES = core.SMX / "E-a/zones.csv"
EA_COMMS = core.SMX / "E-a/communities_orderby.csv"


def _utc(t0, s):
    if s is None:
        return None
    return (t0 + timedelta(seconds=float(s))).strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse(s):
    return datetime.strptime(s, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)


def _read(p):
    with open(p) as fh:
        return list(csv.DictReader(fh))


def _dump(obj, path):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, separators=(",", ":"), default=float))
    size = path.stat().st_size
    if size > 5_000_000 and "/replay/" in str(path):
        raise RuntimeError("%s is over 5 MB" % path)
    return size


def detection_layer(name, t0):
    """Observed first detections (GOES FDC from F1-Da's check, FIRMS from RLF detections.csv) and the simulator's
    intervals between its E and U area bounds (unchecked: F1-Da verdict FAIL)."""
    f1 = json.loads(core.F1DA_RESULTS.read_text())
    dets = [r for r in _read(RLF / "fires" / name / "inputs/detections.csv")]
    firms = sorted(((_parse(r["acq_utc"]) - t0).total_seconds(), r["sensor"]) for r in dets
                   if _parse(r["acq_utc"]) >= t0)
    c1 = f1["C1"]["per_fire"][name]
    goes = f1["C2"]["per_fire"][name]
    sim = {k: {"E_s": f1["detection_s"]["E"][name][k], "U_s": f1["detection_s"]["U"][name][k]}
           for k in f1["detection_s"]["U"][name]}
    fj = json.loads((RLF / "fires" / name / "inputs/fire.json").read_text())
    return {
        "layer": "detection", "fire": name, "t0_utc": fj["t0_utc"], "t0_note": fj.get("t0_note", ""),
        "observed": {
            "label": "observed timing",
            "goes_fdc_first_s": goes["obs_s"], "goes_fdc_first_utc": _utc(t0, goes["obs_s"]),
            "goes_source": "F1-Da RESULTS.json C2 (observed GOES-16 FDC first detection)",
            "firms_first_in_rlf_detections_s": firms[0][0] if firms else None,
            "firms_first_in_rlf_detections_sensor": firms[0][1] if firms else None,
            "firms_first_in_rlf_detections_utc": _utc(t0, firms[0][0]) if firms else None,
            "polar_first_overpass_with_detection_s": c1["t_obs_s"], "polar_first_sat": c1["sat_obs"],
        },
        "simulated": {"label": "model output, unchecked (F1-Da verdict FAIL: GOES check and transfer test failed)",
                      "alert_delay_s": core.ALERT_S,
                      "setups_detection_interval_s": sim},
        "chain_uses": {"t_det_s": goes["obs_s"], "why": "observed GOES FDC first detection; alert delay added later"},
    }


def road_layers(fire, name, t0, Lalt_close):
    """Fire arrival time intervals per road cell (observed timing) and blocked-road time intervals under the
    cell-contact rule and the stated neighbour rule."""
    from wfgrl.common import transformer
    fj = json.loads((RLF / "fires" / name / "inputs/fire.json").read_text())
    inv = transformer(int(fj["metric_epsg"]), 4326)
    rows = _read(RLF / "fires" / name / "out/cell_bounds.csv")
    arr, blk = [], []
    for r in rows:
        c = int(r["cell"])
        lon, lat = inv.transform(float(r["cx"]), float(r["cy"]))
        g = {"type": "Point", "coordinates": [round(lon, 6), round(lat, 6)]}
        arr.append({"type": "Feature", "geometry": g, "properties": {
            "cell": c, "arrival_E_s": int(r["E_s"]), "arrival_U_s": int(r["U_s"]), "E_utc": r["E_utc"],
            "U_utc": r["U_utc"], "E_kind": r["E_kind"], "U_kind": r["U_kind"]}})
    cxy = {int(r["cell"]): (float(r["cx"]), float(r["cy"])) for r in rows}
    nb_E, nb_U = Lalt_close["E"], Lalt_close["U"]
    for c in sorted(set(nb_E) | set(nb_U) | set(cxy)):
        x, y = cxy.get(c) or fire.lat.centre(c)
        lon, lat = inv.transform(x, y)
        b = fire.bounds.get(c)
        blk.append({"type": "Feature", "geometry": {"type": "Point", "coordinates": [round(lon, 6), round(lat, 6)]},
                    "properties": {"cell": c,
                                   "contact_blocked_from_E_s": b[0] if b else None,
                                   "contact_blocked_from_U_s": b[1] if b else None,
                                   "neighbour_blocked_from_E_s": nb_E.get(c), "neighbour_blocked_from_U_s": nb_U.get(c)}})
    ev = [r for r in _read(RLF / "fires" / name / "inputs/events.csv") if "ROAD" in r["type"]]
    reports = [{"type": "Feature", "geometry": {"type": "Point", "coordinates": [float(r["lon"]), float(r["lat"])]},
                "properties": {"event_id": r["event_id"], "type": r["type"], "t_utc": r["t_utc"],
                               "t_s": (_parse(r["t_utc"]) - t0).total_seconds() if r["t_utc"] else None,
                               "place": r["place_text"], "source": r["source_id"]}}
               for r in ev if r["lon"] and r["lat"]]
    return ({"type": "FeatureCollection", "layer": "fire arrival per road cell", "label": "observed timing (RLF E/U "
             "bounds from public observations; untightened, R-a not used unless stated in RESULTS.md)",
             "features": arr},
            {"type": "FeatureCollection", "layer": "blocked roads", "label": "model output on observed timing; a cell "
             "is blocked from a time inside [from_E, from_U] and stays blocked", "rules": {
                 "contact": "blocked from the fire arrival time in its own 375 m cell (RLF rule)",
                 "neighbour": "stated alternative: blocked from the earliest arrival in its cell or any of 8 "
                              "neighbouring road cells with a time"}, "features": blk},
            {"type": "FeatureCollection", "layer": "road reports (NIST workbook events in RLF inputs)",
             "label": "observed reports; shown only, not used to score anything", "features": reports})


def community_layers(fire, name, t0, L, Lalt, t_det):
    from wfgrl.common import read_csv
    inp = {r["comm_id"]: r for r in read_csv(RLF / "fires" / name / "inputs/communities.csv")}
    ent = {r["comm_id"]: r for r in read_csv(RLF / "fires" / name / "out/communities_entry.csv")}
    ra_dir = core.SMX / "R-a"
    ra = {}
    ra_used = (ra_dir / "RESULTS.md").exists() and (ra_dir / "out" / name / "communities.csv").exists()
    if ra_used:   # PROTOCOL 3: descriptive extra column only; the budget and pass mark use untightened E/U
        for r in _read(ra_dir / "out" / name / "communities.csv"):
            ra[r["origin"].replace("comm_", "")] = r.get("L_Ep40")
    feats = []
    for c in fire.comms:
        i = inp[c["comm_id"]]
        o = c["node"]
        e = ent.get(c["comm_id"], {})
        p = {"comm_id": c["comm_id"], "pop": int(i["pop"]), "place": i["place"],
             "entry_arrival_E_utc": e.get("E_utc"), "entry_arrival_U_utc": e.get("U_utc"),
             "L_E_s": L["E"][o], "L_U_s": L["U"][o], "L_E_utc": _utc(t0, L["E"][o]), "L_U_utc": _utc(t0, L["U"][o]),
             "lost_at_start_E": L["E"][o] is None, "lost_at_start_U": L["U"][o] is None,
             "L_E_neighbour_s": Lalt["E"][o], "L_U_neighbour_s": Lalt["U"][o]}
        if ra_used:
            p["L_Eprime_Ra_s"] = ra.get(c["comm_id"])
        for side in ("E", "U"):
            p["margin_%s_min" % side] = round(core.margin(L[side][o], t_det) / 60.0, 1)
        feats.append({"type": "Feature", "geometry": {"type": "Point",
                      "coordinates": [float(i["lon"]), float(i["lat"])]}, "properties": p})
    return {"type": "FeatureCollection", "layer": "leave-by per community",
            "label": "model output on observed timing (vendored engine, 40 km/h, no congestion); time interval "
                     "[L_E, L_U]; margin = L - %d min departure delay - (GOES first detection + %d min alert)"
                     % (core.D0_MIN, core.ALERT_S // 60),
            "r_a_tightened_earliest_bound": ("R-a tightened L_E' added as L_Eprime_Ra_s (R-a output, read only)"
                                             if ra_used else "R-a RESULTS.md absent: untightened E/U windows only"),
            "features": feats}


def orderby_layer(name, t0, L, fire):
    """Order-by per community from E-a's output if present, else computed here as L - d over the stated sweep."""
    out = {"layer": "order-by per community", "label": "model output; order-by = leave-by minus an assumed "
           "departure delay (assumption sweep, not observed)", "fire": name}
    rows = [r for r in _read(core.EA_ORDERBY) if r["fire"] == name] if core.EA_ORDERBY.exists() else []
    if rows:
        sweep = core.ea_sweep_from_header() or core.EA_SWEEP_MIN
        out["source"] = "E-a RUN/work/E-a/orderby_per_community.csv (read only)"
        out["sweep_min"] = sweep
        out["communities"] = [{"comm_id": r["comm_id"], **{"d%d" % d: [r["orderby_lo_s_d%d" % d],
                                                                        r["orderby_hi_s_d%d" % d]] for d in sweep}}
                              for r in rows]
        mine = {c["comm_id"]: (L["E"][c["node"]], L["U"][c["node"]]) for c in fire.comms}
        diff = 0
        for r in rows:
            if r["comm_id"] in mine:
                le, lu = mine[r["comm_id"]]
                for v, mv in ((r.get("L_E_s"), le), (r.get("L_U_s"), lu)):
                    if v not in (None, "") and mv is not None and int(float(v)) != int(mv):
                        diff += 1
        out["check_L_U_vs_mine_mismatches"] = diff
    else:
        out["source"] = "computed here (E-a output absent)"
        out["sweep_min"] = core.EA_SWEEP_MIN
        out["communities"] = [{"comm_id": c["comm_id"], **{"d%d" % d: [
            None if L["E"][c["node"]] is None else L["E"][c["node"]] - 60 * d,
            None if L["U"][c["node"]] is None else L["U"][c["node"]] - 60 * d] for d in core.EA_SWEEP_MIN}}
            for c in fire.comms]
    return out


def orders_layer(name):
    fire_label = {"camp_2018": "Camp 2018"}.get(name, name)
    a4 = [r for r in _read(A4_ORDERS) if r["fire"] == fire_label]
    out = {"layer": "documented order times vs order-by", "label": "documented times from A4 (sources listed); "
           "comparison is model output from E-a's matching; it judges no one and says nothing about outcomes",
           "documented_orders": a4}
    if EA_ZONES.exists():
        out["ea_comparison"] = [r for r in _read(EA_ZONES) if r["fire"] == fire_label]
        out["ea_source"] = "E-a zones.csv (read only)"
    else:
        out["ea_comparison"] = None
    return out


def forecast_layer(name, t0, nodes, work):
    """F-a's buffer and 10% wind forecasts re-issued on this fire (model output), per issue time: forecast blocking
    second per road cell (large, to work/) and forecast leave-by per community (to work/); a small index for replay."""
    fa = solver.fa
    fire = fa.load_fire(name, with_wind=True)
    issues = [r for r in _read(core.RUN / "work/F-a/test/issues.csv") if r["fire"] == name and r["status"] == "ok"]
    idx, big, lrows = [], {}, []
    for r in issues:
        tau = float(r["tau_s"])
        snap = fire.archive.before(tau)
        for fname in ("buffer", "wind10"):
            close = fa.FORECASTS[fname](snap, fire.road_cells, fire.road_xy, fire.lat)
            Lf = fa.leave_by(fire.road, close, fire.H, nodes)
            big["%s_%d" % (fname, int(tau))] = {str(c): int(t) for c, t in close.items()}
            for c in fire.comms:
                lrows.append({"forecast": fname, "tau_s": int(tau), "comm_id": c["comm_id"], "L_f": Lf[c["node"]]})
            idx.append({"forecast": fname, "tau_s": int(tau), "tau_utc": _utc(t0, tau), "n_blocked_cells": len(close),
                        "n_lost_at_issue": sum(1 for o in nodes if Lf[o] is None or Lf[o] < tau)})
    s1 = _dump(big, work / ("forecast_blocking_%s.json" % name))
    with open(work / ("forecast_leaveby_%s.csv" % name), "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=["forecast", "tau_s", "comm_id", "L_f"])
        w.writeheader()
        w.writerows(lrows)
    return {"layer": "forecast fire arrival per road cell", "label": "model output (F-a buffer 3.8/5.0 km and 10% "
            "wind rule, re-issued at F-a's issue times; F-a verdict FAIL)",
            "large_files": {"blocking_per_issue": str(work / ("forecast_blocking_%s.json" % name)),
                            "blocking_bytes": s1,
                            "leaveby_per_issue": str(work / ("forecast_leaveby_%s.csv" % name))},
            "issues": idx}


def write_chain(name, replay, work, Lres, budget_out):
    replay, work = Path(replay), Path(work)
    fire, L, Lalt, t_det = Lres["fire"], Lres["L"], Lres["Lalt"], Lres["t_det"]
    t0 = fire.t0
    nodes = solver.nodes_of(fire)
    sizes = {}
    sizes["detection.json"] = _dump(detection_layer(name, t0), replay / "detection.json")
    nb = {s: solver.neighbour_rule_close(fire, s) for s in ("E", "U")}
    arr, blk, rep = road_layers(fire, name, t0, nb)
    sizes["arrival_road_cells.geojson"] = _dump(arr, replay / "arrival_road_cells.geojson")
    sizes["blocked_roads.geojson"] = _dump(blk, replay / "blocked_roads.geojson")
    sizes["road_reports.geojson"] = _dump(rep, replay / "road_reports.geojson")
    sizes["forecast_index.json"] = _dump(forecast_layer(name, t0, nodes, work), replay / "forecast_index.json")
    sizes["leaveby.geojson"] = _dump(community_layers(fire, name, t0, L, Lalt, t_det), replay / "leaveby.geojson")
    sizes["orderby.json"] = _dump(orderby_layer(name, t0, L, fire), replay / "orderby.json")
    sizes["orders_comparison.json"] = _dump(orders_layer(name), replay / "orders_comparison.json")
    sizes["error_budget.json"] = _dump(budget_out, replay / "error_budget.json")
    return sizes
