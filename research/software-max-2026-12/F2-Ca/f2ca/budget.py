"""One fire's error budget (PROTOCOL 5). Returns plain dicts; the caller writes files."""
from __future__ import annotations

import time

import numpy as np

from . import core
from . import solver


def fire_budget(name, forecasts=("wind10", "buffer"), bounds=("U", "E"), boot=True, log=print):
    t1 = time.time()
    fire = solver.load(name)
    nodes = solver.nodes_of(fire)
    L, Lalt = {}, {}
    for side in bounds:
        L[side] = solver.leave_by(fire, solver.reference_close(fire, side), nodes)
        Lalt[side] = solver.leave_by(fire, solver.neighbour_rule_close(fire, side), nodes)
    recheck = {}
    for side in bounds:
        key = "rlf_L_%s40" % side
        cmp = [(L[side][c["node"]], c[key]) for c in fire.comms if c.get(key) not in (None, "")]
        mism = sum(1 for a, b in cmp if (a is None) != (b in ("", "None")) or (a is not None and str(a) != str(b)))
        recheck[side] = {"n": len(cmp), "mismatches": mism}
    viol = sum(1 for side in bounds for o in nodes
               if Lalt[side][o] is not None and (L[side][o] is None or Lalt[side][o] > L[side][o]))
    t_det = core.observed_goes_s(name)
    det_err = core.detection_errors(name)
    dep_err = core.departure_errors()
    fc_err = {f: core.forecast_errors(name, forecast=f, ref="U") for f in forecasts}
    out = {"fire": name, "n_communities": len(fire.comms), "t_det_goes_obs_s": t_det,
           "leave_by_recheck_vs_rlf": recheck, "alt_rule_later_than_contact_rule": viol,
           "detection_error_source": det_err, "departure_errors_min": (dep_err / 60).tolist(),
           "forecast_error_source": {f: {"n": int(len(e)), "fires": fs,
                                         "median_min": float(np.median(e) / 60) if len(e) else None,
                                         "p10_min": float(np.percentile(e, 10) / 60) if len(e) else None,
                                         "p90_min": float(np.percentile(e, 90) / 60) if len(e) else None}
                                     for f, (e, fs) in fc_err.items()},
           "by_bound": {}}
    rows = []
    for side in bounds:
        comms = [c for c in fire.comms if L[side][c["node"]] is not None]
        n_lost = len(fire.comms) - len(comms)
        Lv = np.array([core.lval(L[side][c["node"]]) for c in comms])
        La = np.array([core.lval(Lalt[side][c["node"]]) for c in comms])
        Mv = np.array([core.margin(L[side][c["node"]], t_det) for c in comms])
        res = {"n_used": len(comms), "n_lost_at_start_excluded": n_lost,
               "margin_median_min": float(np.median(Mv) / 60) if len(Mv) else None,
               "share_margin_positive": float(np.mean(Mv > 0)) if len(Mv) else None,
               "blocking_alt_lost_at_start": int(sum(1 for c in comms if Lalt[side][c["node"]] is None)),
               "by_forecast": {}}
        if len(comms) == 0:
            out["by_bound"][side] = res
            continue
        for f in forecasts:
            e, _ = fc_err[f]
            dms = {"detection": core.dm_detection(len(comms), t_det, list(det_err.values())),
                   "forecast": core.dm_forecast(Lv, e),
                   "blocking": core.dm_blocking(Lv, La),
                   "departure": core.dm_departure(len(comms), dep_err)}
            b = core.budget(dms)
            r = {"budget": b, "top_layer": core.top_layer(b)}
            if boot:
                ci, topshare = core.boot_shares(dms)
                r["share_ms_ci95_community_boot"] = ci
                r["top_layer_boot_frequency"] = topshare
            res["by_forecast"][f] = r
        # descriptive only, not ranked: the observed-timing window (E vs U), Camp's own data
        if side == "U" and "E" in L:
            wE = np.array([core.lval(L["E"][c["node"]]) for c in comms])
            d = wE - Lv
            res["window_E_minus_U"] = {"rms_min": float(np.sqrt(np.mean(d ** 2)) / 60),
                                       "mean_abs_min": float(np.mean(np.abs(d)) / 60)}
        out["by_bound"][side] = res
        for c, lv, la, m in zip(comms, Lv, La, Mv):
            rows.append({"fire": name, "bound": side, "comm_id": c["comm_id"], "node": c["node"],
                         "L_s": int(lv), "L_alt_neighbour_s": int(la), "margin_s": int(round(m))})
    out["secs"] = round(time.time() - t1, 1)
    log("%s budget done in %.1f s" % (name, out["secs"]))
    return out, rows, {"L": L, "Lalt": Lalt, "fire": fire, "t_det": t_det}
