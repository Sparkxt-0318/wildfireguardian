"""F2-Ca runner.

Test run (Phase 2, once, frozen code):
    PYTHONDONTWRITEBYTECODE=1 python3 -m f2ca.run_all --commit <hash>
Smoke run (Phase 1, not test data):
    PYTHONDONTWRITEBYTECODE=1 python3 -m f2ca.run_all --smoke creek_2020

Writes only: the build folder (RESULTS.json, figures), RUN/work/F2-Ca/, and the replay folder (test run only).
"""
from __future__ import annotations

import argparse
import csv
import json
import time
import traceback
from pathlib import Path

from . import budget as bud
from . import core

BUILD = core.SMX / "F2-Ca"
WORK = core.RUN / "work/F2-Ca"
RLF = Path("/Users/jp/Desktop/wfg-road-lost-first")
TEST_FIRES = ["camp_2018", "palisades_2025", "eaton_2025"]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--commit", default=None)
    ap.add_argument("--smoke", default=None)
    a = ap.parse_args()
    smoke = a.smoke is not None
    out = WORK / ("smoke" if smoke else "test")
    out.mkdir(parents=True, exist_ok=True)
    logf = open(out / "run.log", "a")

    def log(m):
        line = "%s %s" % (time.strftime("%H:%M:%S"), m)
        print(line, flush=True)
        logf.write(line + "\n")
        logf.flush()

    fires = [a.smoke] if smoke else TEST_FIRES
    log("start commit=%s fires=%s smoke=%s" % (a.commit, fires, smoke))
    budgets, rows_all, keep = {}, [], {}
    for f in fires:
        try:
            b, rows, lres = bud.fire_budget(f, log=log)
            budgets[f] = b
            rows_all += rows
            keep[f] = lres
        except Exception:  # a fire that cannot be computed is NOT RUN, not a silent drop
            log("%s FAILED:\n%s" % (f, traceback.format_exc()))
            budgets[f] = None
    with open(out / "margins_per_community.csv", "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=["fire", "bound", "comm_id", "node", "L_s", "L_alt_neighbour_s", "margin_s"])
        w.writeheader()
        w.writerows(rows_all)
    tops = {f: (b["by_bound"]["U"]["by_forecast"]["wind10"]["top_layer"] if b and b["by_bound"]["U"].get("by_forecast")
                else None) for f, b in budgets.items()}
    res = {"build": "F2-Ca", "commit": a.commit, "smoke": smoke, "fires": fires,
           "primary": {"bound": "U", "forecast": "wind10", "statistic": "share_ms", "d0_min": core.D0_MIN,
                       "alert_min": core.ALERT_S // 60},
           "top_layer_primary": tops,
           "pass_mark": None if smoke else core.pass_mark(tops),
           "secondary_tops": {f: {"%s_%s_%s" % (bd, fc, st): core.top_layer(
               b["by_bound"][bd]["by_forecast"][fc]["budget"], st)
               for bd in ("U", "E") for fc in ("wind10", "buffer") for st in ("share_ms", "share_abs")
               if b["by_bound"][bd].get("by_forecast", {}).get(fc)} for f, b in budgets.items() if b},
           "budgets": budgets}
    (out / "budget_all.json").write_text(json.dumps(res, indent=1, default=float))
    log("pass mark: %s tops=%s" % (res["pass_mark"], tops))

    from . import figures
    if not smoke:
        from . import chain
        replay = core.SMX / "replay/camp_2018"
        if keep.get("camp_2018"):
            sizes = chain.write_chain("camp_2018", replay, WORK, keep["camp_2018"], budgets["camp_2018"])
            res["replay_files_bytes"] = sizes
            log("replay written: %s" % sizes)
            figures.fig_map(replay, BUILD / "fig_map_leaveby.png", RLF / "fires/camp_2018/inputs/final_perimeter.geojson")
            p = figures.fig_timeline(replay, BUILD / "fig_timeline_community.png")
            res["timeline_community"] = {k: p[k] for k in ("comm_id", "pop", "place", "L_E_s", "L_U_s")}
        figures.fig_budget({f: budgets[f] for f in fires}, BUILD / "fig_error_budget.png")
        (BUILD / "RESULTS.json").write_text(json.dumps(res, indent=1, default=float))
    else:
        figures.fig_budget({f: budgets[f] for f in fires}, out / "fig_error_budget_smoke.png")
        (out / "RESULTS_smoke.json").write_text(json.dumps(res, indent=1, default=float))
    log("done")


if __name__ == "__main__":
    main()
