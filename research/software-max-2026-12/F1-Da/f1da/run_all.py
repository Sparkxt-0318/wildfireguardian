"""Phase 2 driver: run once on the four fires with the frozen code (PROTOCOL.md).

    PYTHONDONTWRITEBYTECODE=1 python3 -m f1da.run_all <commit_hash>      (from the F1-Da folder)

Writes RESULTS.json and small CSVs in the build folder, large tables in RUN/work/F1-Da/.
"""
from __future__ import annotations

import csv
import json
import math
import sys
import time
from pathlib import Path

import numpy as np

from . import area as AR
from . import camera as CA
from . import margins as MG
from . import overpass as OP
from . import sensors as SN

BUILD = Path(__file__).resolve().parents[1]
RUN = Path("/Users/jp/Desktop/wfg-software-max")
WORK = RUN / "work" / "F1-Da"
DEM_DIR = RUN / "cache" / "F1-Da" / "dem"
RLF = AR.RLF
FIRES = ["camp_2018", "creek_2020", "palisades_2025", "eaton_2025"]
TRAIN, TEST = ["camp_2018", "creek_2020"], ["palisades_2025", "eaton_2025"]
GOES_FIRES = ["camp_2018", "palisades_2025", "eaton_2025"]
MIN = 60.0

ALERT_PRIMARY = 15 * MIN
ALERTS = [0.0, 15 * MIN, 30 * MIN, 60 * MIN]
MARGIN_TARGET = 30 * MIN
SHARE_TARGET = 0.90
A_POLAR, D_POLAR, D_POLAR_FAST = 0.001, 180 * MIN, 30 * MIN
A_GOES, R_GOES, R_GOES_FAST, D_GOES = 0.004, 10 * MIN, 5 * MIN, 266.0
CAM_D, CAM_S, CAM_RANGE = 5 * MIN, 10.0, 20.0
CAM_S_SENS, CAM_RANGE_SENS = [5.0, 20.0], [10.0, 40.0]
GRID_R = [1, 5, 10, 15, 20, 30, 45, 60, 90, 120, 180, 240, 360, 720]
GRID_D = [0, 1, 5, 10, 15, 20, 30, 45, 60, 90, 120]
GRID_A = [0.001, 0.1, 0.25, 0.5, 1, 2, 5, 10, 25, 50, 100]
FA_RATES, FA_ZONE_KM2, FA_SEASON_D = [0.1, 1.0, 10.0], math.pi * 20.0 ** 2, 120.0


def log(msg):
    WORK.mkdir(parents=True, exist_ok=True)
    line = "%s %s" % (time.strftime("%H:%M:%S"), msg)
    print(line, flush=True)
    with open(WORK / "run_all.log", "a") as fh:
        fh.write(line + "\n")


def _L(r, run):
    """Leave-by (s after t0); RLF PROTOCOL section 1: a community lost at the start has L set to t0 (0)."""
    v = r["L_s_" + run]
    if v == "":
        assert r["lost_at_start_" + run] == "1", r["comm_id"]
        return 0.0
    return float(v)


def communities():
    rows = list(csv.DictReader(open(RLF / "results" / "communities.csv")))
    out = {}
    for f in FIRES:
        rr = [r for r in rows if r["fire"] == f]
        out[f] = {"comm_id": [r["comm_id"] for r in rr], "entry_node": [int(r["entry_node"]) for r in rr],
                  "L_U": np.array([_L(r, "U40") for r in rr]), "L_E": np.array([_L(r, "E40") for r in rr])}
    return out


def leave_by_check(fire, comm):
    """Recompute run U 40 km/h leave-by times with the vendored solver, no writes."""
    from wfgrl import pipeline as PL
    from wfgrl.solve import Road, out_nodes_of, run_one
    from wfgrl.common import fire_dir, load_json
    fj, perim, fwd, g = PL._ctx(fire)
    H = int(load_json(fire_dir(fire) / "out/timing.json")["H_s"])
    cb = PL.bounds(fire)
    close_s = {c: int(r["U_s"]) for c, r in cb.items()}
    road = Road(g, 40, out_nodes_of(g, perim))
    origins = [("c%d" % i, n) for i, n in enumerate(comm["entry_node"])]
    res, _, _, stats = run_one(fire, road, close_s, H, origins, "U40_check", None, write_certs=False)
    L = np.array([res["c%d" % i]["L"] if res["c%d" % i]["L"] is not None else -1 for i in range(len(origins))], float)
    eq = float(np.mean(L == comm["L_U"]))
    return {"fire": fire, "n": len(L), "share_equal": eq, "pass": eq >= 0.99, "backward_s": stats["backward_s"]}


def goes_observed(fire, t0_epoch, perim_m, fwd):
    import shapely
    from shapely.geometry import Point
    zone = perim_m.buffer(2000.0)
    shapely.prepare(zone)
    best = None
    for r in csv.DictReader(open(RLF / "fires" / fire / "inputs" / "comparison.csv")):
        t = OP.epoch(r["t_utc"]) - t0_epoch
        if t < 0:
            continue
        x, y = fwd.transform(float(r["lon"]), float(r["lat"]))
        if zone.contains(Point(x, y)) and (best is None or t < best):
            best = t
    return best


def main(commit):
    t_start = time.time()
    log("run_all start, frozen commit %s" % commit)
    from wfgrl.common import transformer
    from wfgrl.tiger import final_perimeter
    from shapely.ops import transform as shp_transform
    comm = communities()
    R = {"commit": commit, "protocol": "PROTOCOL.md", "fires": FIRES, "n_communities": {f: len(comm[f]["L_U"]) for f in FIRES}}

    # 0. leave-by input check (eaton)
    try:
        R["leave_by_check"] = leave_by_check("eaton_2025", comm["eaton_2025"])
    except Exception as ex:  # reported, not fatal
        R["leave_by_check"] = {"fire": "eaton_2025", "error": repr(ex), "pass": False}
    log("leave-by check %s" % R["leave_by_check"])

    # 1. areas and bounds
    F = {}
    for f in FIRES:
        fj, perim_ll = final_perimeter(f)
        fwd = transformer(4326, int(fj["metric_epsg"]))
        perim_m = shp_transform(fwd.transform, perim_ll)
        t0e = OP.epoch(fj["t0_utc"])
        full = AR.build_cells(f, use_firms_detections=True)
        nofirms = AR.build_cells(f, use_firms_detections=False)
        F[f] = {"fj": fj, "fwd": fwd, "perim_m": perim_m, "perim_ll": perim_ll, "t0e": t0e, "full": full, "nofirms": nofirms,
                "curve_U": AR.area_curve(full["U_s"], full["w_km2"]), "curve_E": AR.area_curve(full["E_s"], full["w_km2"]),
                "curve_U_nofirms": AR.area_curve(nofirms["U_s"], nofirms["w_km2"])}
        log("%s cells %s / nofirms %s" % (f, full["meta"], nofirms["meta"]))
    R["area_meta"] = {f: {"full": F[f]["full"]["meta"], "nofirms": F[f]["nofirms"]["meta"]} for f in FIRES}

    def T_A(f, a, bound="U"):
        c = F[f]["curve_" + bound]
        return AR.time_area_reaches(c[0], c[1], a)

    # 2. polar passes and C1
    C1 = {}
    for f in FIRES:
        files = sorted((RLF / "raw" / f / "firms").glob("*.csv"))
        w, s, e, n = F[f]["perim_ll"].bounds
        df = OP.load_firms(files, (w - OP.BOX_DEG, s - OP.BOX_DEG, e + OP.BOX_DEG, n + OP.BOX_DEG), F[f]["t0e"])
        passes = OP.passes_from_rows(df, F[f]["fj"]["ignition_lon"], F[f]["fj"]["ignition_lat"])
        ps = np.array([p["t_s"] for p in passes])
        t_obs, sat_obs, i_obs = OP.observed_first(df, F[f]["perim_m"], F[f]["fwd"], passes)
        ta = T_A(f, A_POLAR, "U_nofirms")
        t_sim, i_sim = SN.detect_passes(ta, ps, 0.0)
        ok = SN.within_one_overpass(i_sim, i_obs)
        C1[f] = {"n_passes": len(passes), "n_passes_after_t0": int((ps >= 0).sum()), "t_obs_s": t_obs, "sat_obs": sat_obs,
                 "i_obs": i_obs, "T_A_s": ta if np.isfinite(ta) else None, "t_sim_s": t_sim if np.isfinite(t_sim) else None,
                 "i_sim": i_sim, "within_one": bool(ok),
                 "sat_sim": passes[i_sim]["sat"] if i_sim is not None else None,
                 "U_kind_first": str(F[f]["nofirms"]["U_kind"][int(np.argmin(F[f]["nofirms"]["U_s"]))])}
        F[f]["passes"] = ps
        with open(WORK / ("passes_%s.csv" % f), "w") as fh:
            wcsv = csv.DictWriter(fh, fieldnames=list(passes[0].keys()))
            wcsv.writeheader()
            wcsv.writerows(passes)
        log("C1 %s %s" % (f, C1[f]))
    n_ok = sum(C1[f]["within_one"] for f in FIRES)
    R["C1"] = {"per_fire": C1, "n_within": n_ok, "n": len(FIRES), "share": n_ok / len(FIRES),
               "pass": n_ok / len(FIRES) >= 0.80}

    # 3. GOES and C2
    C2 = {}
    for f in FIRES:
        obs = goes_observed(f, F[f]["t0e"], F[f]["perim_m"], F[f]["fwd"])
        ta = T_A(f, A_GOES)
        sim10 = SN.detect_periodic(ta, R_GOES, 0.0, 0.0, F[f]["t0e"])
        sim5 = SN.detect_periodic(ta, R_GOES_FAST, 0.0, 0.0, F[f]["t0e"])
        d = (sim10 - obs) if obs is not None and np.isfinite(sim10) else None
        C2[f] = {"obs_s": obs, "T_A_s": ta, "sim10_s": sim10, "sim5_s": sim5, "diff10_s": d,
                 "within_30min": (d is not None and abs(d) <= 30 * MIN), "counted": f in GOES_FIRES}
        log("C2 %s %s" % (f, C2[f]))
    n2 = sum(C2[f]["within_30min"] for f in GOES_FIRES)
    R["C2"] = {"per_fire": C2, "n_within": n2, "n": len(GOES_FIRES), "pass": n2 >= 2}
    R["checked"] = bool(R["C1"]["pass"] and R["C2"]["pass"])

    # 4. detection times per setup, per fire, per bound
    def det_setups(f, bound):
        out = {"PERFECT": 0.0}
        ta_p = T_A(f, A_POLAR, bound)
        out["POLAR_D180"] = SN.detect_passes(ta_p, F[f]["passes"], D_POLAR)[0]
        out["POLAR_D30"] = SN.detect_passes(ta_p, F[f]["passes"], D_POLAR_FAST)[0]
        ta_g = T_A(f, A_GOES, bound)
        out["GOES_10min"] = SN.detect_periodic(ta_g, R_GOES, D_GOES, 0.0, F[f]["t0e"])
        out["GOES_5min"] = SN.detect_periodic(ta_g, R_GOES_FAST, D_GOES, 0.0, F[f]["t0e"])
        return out

    CAM = {}
    for f in FIRES:
        demp = DEM_DIR / ("%s_dem.npz" % f)
        if not demp.exists():
            CAM[f] = None
            continue
        dem = CA.Dem.load(demp)
        inv = transformer(int(F[f]["fj"]["metric_epsg"]), 4326)
        lon, lat = inv.transform(F[f]["full"]["cx"], F[f]["full"]["cy"])
        cx, cy = dem.xy_of(lon, lat)
        CAM[f] = {}
        for S in [CAM_S] + CAM_S_SENS:
            tw = CA.place_towers(dem, S)
            for rg in ([CAM_RANGE] + (CAM_RANGE_SENS if S == CAM_S else [])):
                vis = CA.visible_cells(dem, tw, cx, cy, rg)
                CAM[f][(S, rg)] = {"vis": vis, "n_towers": len(tw[0]), "share_cells_visible": float(vis.mean())}
        log("camera %s %s" % (f, {str(k): (v["n_towers"], round(v["share_cells_visible"], 3)) for k, v in CAM[f].items()}))
    R["camera_run"] = all(CAM[f] is not None for f in FIRES)

    def det_all(f, bound):
        d = det_setups(f, bound)
        if CAM[f] is not None:
            b = F[f]["full"]["U_s"] if bound == "U" else F[f]["full"]["E_s"]
            for (S, rg), v in CAM[f].items():
                d["CAMERA_S%g_R%g" % (S, rg)] = CA.detect_camera(b, v["vis"], CAM_D)
        return d

    DET = {b: {f: det_all(f, b) for f in FIRES} for b in ("U", "E")}
    R["detection_s"] = DET
    setups = list(DET["U"][FIRES[0]].keys())

    # 5. margins per setup with fire bootstrap
    def per_fire_margins(setup, bound, alert, Lkey=None, det_bound=None):
        Lk = Lkey or ("L_U" if bound == "U" else "L_E")
        db = det_bound or bound
        return {f: MG.margins(comm[f][Lk], DET[db][f][setup], alert) for f in FIRES}

    TAB = []
    for scen, (bound, Lk, db) in {"U": ("U", "L_U", "U"), "E": ("E", "L_E", "E"), "cross_LE_detU": ("U", "L_E", "U")}.items():
        for alert in ALERTS:
            for st in setups:
                pm = per_fire_margins(st, bound, alert, Lk, db)
                if scen != "U" and alert != ALERT_PRIMARY:
                    continue
                pos = MG.fire_bootstrap(pm, MG.share_positive)
                s30 = MG.fire_bootstrap(pm, lambda m: MG.share_at_least(m, MARGIN_TARGET))
                med = MG.fire_bootstrap(pm, lambda m: float(np.median(m)) / MIN)
                row = {"scenario": scen, "alert_min": alert / MIN, "setup": st,
                       "share_pos": pos[0], "share_pos_lo": pos[1], "share_pos_hi": pos[2],
                       "share_30": s30[0], "share_30_lo": s30[1], "share_30_hi": s30[2],
                       "median_margin_min": med[0], "median_lo": med[1], "median_hi": med[2]}
                for f in FIRES:
                    row["share_pos_" + f] = MG.share_positive(pm[f])
                    row["median_min_" + f] = float(np.median(pm[f])) / MIN
                TAB.append(row)
    with open(BUILD / "setups.csv", "w") as fh:
        wcsv = csv.DictWriter(fh, fieldnames=list(TAB[0].keys()))
        wcsv.writeheader()
        for r in TAB:
            wcsv.writerow({k: (round(v, 4) if isinstance(v, float) else v) for k, v in r.items()})
    R["setups_primary"] = [r for r in TAB if r["scenario"] == "U" and r["alert_min"] == ALERT_PRIMARY / MIN]
    log("setups done (%d rows)" % len(TAB))

    # 6. generic grid
    def grid_shares(fires, bound="U", alert=ALERT_PRIMARY, thr=None):
        Lk = "L_U" if bound == "U" else "L_E"
        out = {}
        tas = {(f, A): T_A(f, A, bound) for f in fires for A in GRID_A}
        Ls = np.concatenate([comm[f][Lk] for f in fires])
        idx = np.concatenate([np.full(len(comm[f][Lk]), i) for i, f in enumerate(fires)])
        for Rm in GRID_R:
            for Dm in GRID_D:
                for A in GRID_A:
                    det = np.array([SN.detect_periodic_mean(tas[(f, A)], Rm * MIN, Dm * MIN) for f in fires])
                    m = Ls - (det[idx] + alert)
                    out[(Rm, Dm, A)] = float(np.mean(m > 0)) if thr is None else float(np.mean(m >= thr))
        return out

    g30_all = grid_shares(FIRES, thr=MARGIN_TARGET)
    perfect = np.concatenate([MG.margins(comm[f]["L_U"], 0.0, ALERT_PRIMARY) for f in FIRES])
    ceiling = MG.share_at_least(perfect, MARGIN_TARGET)
    target = SHARE_TARGET
    target_kind = "90% of all communities"
    if ceiling < SHARE_TARGET:
        target = SHARE_TARGET * ceiling
        target_kind = "90% of the communities a perfect sensor gives >= 30 min (secondary target)"
    curve = MG.required_curve(g30_all, GRID_R, GRID_D, GRID_A, target)
    R["requirement"] = {"ceiling_share_30": ceiling, "target_share": target, "target_kind": target_kind,
                        "max_R_min": {"D%g_A%g" % k: v for k, v in curve.items()}}
    with open(BUILD / "requirement_curve.csv", "w") as fh:
        fh.write("D_min,A_km2,max_R_min\n")
        for (Dm, A), v in curve.items():
            fh.write("%g,%g,%s\n" % (Dm, A, "" if v is None else v))
    with open(WORK / "grid_share30_all.csv", "w") as fh:
        fh.write("R_min,D_min,A_km2,share30\n")
        for k, v in g30_all.items():
            fh.write("%g,%g,%g,%.4f\n" % (k + (v,)))

    # 7. transfer test
    gtr = grid_shares(TRAIN)
    gte = grid_shares(TEST)
    R["T"] = MG.transfer(gtr, gte, 0.10)
    R["T"]["pass"] = R["T"]["share_within"] >= 0.80
    with open(WORK / "grid_transfer.csv", "w") as fh:
        fh.write("R_min,D_min,A_km2,share_pos_train,share_pos_test\n")
        for k in sorted(gtr):
            fh.write("%g,%g,%g,%.4f,%.4f\n" % (k + (gtr[k], gte[k])))
    log("T %s" % R["T"])
    g_pos_all = grid_shares(FIRES)
    with open(WORK / "grid_sharepos_all.csv", "w") as fh:
        fh.write("R_min,D_min,A_km2,share_pos\n")
        for k, v in g_pos_all.items():
            fh.write("%g,%g,%g,%.4f\n" % (k + (v,)))

    # 8. false alerts arithmetic
    R["false_alerts_per_community_season"] = {str(r): SN.false_alerts_per_season(r, FA_ZONE_KM2, FA_SEASON_D)
                                              for r in FA_RATES}
    R["verdict"] = "PASS" if (R["C1"]["pass"] and R["T"]["pass"]) else "FAIL"
    R["labels"] = "checked" if R["checked"] else "unchecked (C1 or C2 failed)"
    R["runtime_s"] = round(time.time() - t_start, 1)

    def clean(o):
        if isinstance(o, dict):
            return {str(k): clean(v) for k, v in o.items()}
        if isinstance(o, (list, tuple)):
            return [clean(v) for v in o]
        if isinstance(o, (np.floating, float)):
            return None if not np.isfinite(o) else float(o)
        if isinstance(o, (np.integer,)):
            return int(o)
        if isinstance(o, np.bool_):
            return bool(o)
        return o
    json.dump(clean(R), open(BUILD / "RESULTS.json", "w"), indent=1)
    log("done verdict %s labels %s runtime %ss" % (R["verdict"], R["labels"], R["runtime_s"]))


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "UNSET")
