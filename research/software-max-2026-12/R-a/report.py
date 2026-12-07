"""R-a reporting (added after the freeze; reads only out/ files written by the frozen run.py). Writes RESULTS.json."""
import csv
import json
import statistics as st
from pathlib import Path

HERE = Path(__file__).resolve().parent
FREEZE = "430345ab"
FIRES = ["camp_2018", "creek_2020", "palisades_2025", "eaton_2025"]


def rd(p):
    with open(p) as f:
        return list(csv.DictReader(f))


def main():
    P = json.loads((HERE / "out/pooled_test.json").read_text())
    pooled, per = P["pooled"], P["per_fire"]
    dL, lost0, lost1 = [], 0, 0
    misses = []
    extra = {}
    for f in FIRES:
        cm = [c for c in rd(HERE / "out" / f / "communities.csv") if c["reached_ok"] == "1"]
        dL += [((float(c["L_Ep40"]) if c["L_Ep40"] else 0) - (float(c["L_E40"]) if c["L_E40"] else 0)) / 60 for c in cm]
        lost0 += sum(1 for c in cm if not c["L_E40"])
        lost1 += sum(1 for c in cm if not c["L_Ep40"])
        ev = [e for e in rd(HERE / "out" / f / "events_coverage.csv") if e["status"] == "scored"]
        for e in ev:
            if e["miss_Ep"] == "1":
                misses.append({"fire": f, "event_id": e["event_id"], "source_id": e["source_id"],
                               "shares_source": int(e["shares_source"]), "also_miss_under_E": int(e["miss_E"]),
                               "T_minus_E_min": round((float(e["T_s"]) - float(e["E_s"])) / 60, 1)})
        extra[f] = {"positive_lost": sum(1 for c in cm if c["positive_E40"] == "1" and c["positive_Ep40"] != "1"),
                    "positive_gained": sum(1 for c in cm if c["positive_E40"] != "1" and c["positive_Ep40"] == "1"),
                    "median_margin_T_minus_Eprime_min": round(st.median([(float(e["T_s"]) - float(e["Eprime_s"])) / 60
                                                                           for e in ev]), 1) if ev else None}
    sweep_miss = {}
    sweep_con = {}
    for v in ["2.0", "4.0", "6.0", "10.0", "20.0", "40.0"]:
        sweep_miss[v] = {g: [sum(per[f]["coverage"][g]["sweep"][v] for f in FIRES),
                             sum(per[f]["coverage"][g]["n"] for f in FIRES)] for g in ("independent", "shared_source")}
        sweep_con[v] = sum(per[f]["sweep"][v]["contradictions"] for f in FIRES)
    R = {"build": "R-a", "freeze_commit": FREEZE, "v_primary_kmh": 10.0,
         "verdict": pooled["verdict"], "verdict_parts": {k: pooled[k] for k in ("verdict_coverage", "verdict_checker",
                                                                                 "verdict_monotone")},
         "coverage_independent_Ep": pooled["independent_miss_Ep"], "coverage_independent_E": pooled["independent_miss_E"],
         "coverage_shared_Ep": pooled["shared_source_miss_Ep"], "coverage_independent_card_form": pooled["independent_miss_pairwise"],
         "coverage_shared_card_form": pooled["shared_source_miss_pairwise"],
         "misses_under_Ep": misses, "misses_new_from_tightening": sum(1 for m in misses if not m["also_miss_under_E"]),
         "contradictions_Ep": pooled["contradictions"], "contradictions_card_form": {f: per[f]["contradictions_pairwise_form"] for f in FIRES},
         "cells": {f: per[f]["cells"] for f in FIRES}, "cells_tightened": {f: per[f]["cells_tightened"] for f in FIRES},
         "gain_min_median": {f: round(per[f]["gain_min_median_all"], 1) for f in FIRES},
         "cells_E_eq_t0": {f: [per[f]["cells_E_eq_t0_before"], per[f]["cells_E_eq_t0_after"]] for f in FIRES},
         "positive": {"E40": [pooled["positive_E40"], pooled["reached_ok"]], "Ep40": [pooled["positive_Ep40"], pooled["reached_ok"]],
                      "E40_ci_fire_boot": pooled["share_E40_ci_fire_boot"], "Ep40_ci_fire_boot": pooled["share_Ep40_ci_fire_boot"],
                      "per_fire": {f: [per[f]["positive_E40"], per[f]["positive_Ep40"], per[f]["reached_ok"]] for f in FIRES},
                      "changes": extra},
         "leave_by_change_min_median_pooled": round(st.median(dL), 1),
         "leave_by_change_min_median_per_fire": {f: round(per[f]["leave_by_gain_min_median"], 1) for f in FIRES},
         "leave_by_earlier_violations": pooled["leave_by_earlier_violations"],
         "lost_at_start": [lost0, lost1],
         "certificates": {f: [per[f]["verify_E40"]["summary"], per[f]["verify_Ep40"]["summary"]] for f in FIRES},
         "certificate_rejections_Ep40": pooled["certificate_rejections_Ep40"],
         "sweep_positive": {v: sum(per[f]["sweep_positive"][v] for f in FIRES) for v in sweep_con},
         "sweep_coverage_miss": sweep_miss, "sweep_contradictions": sweep_con,
         "bootstrap": "by fire, 10,000 draws, seed 20261208; fires with no events in a group are left out of that group's draws"}
    (HERE / "RESULTS.json").write_text(json.dumps(R, indent=1) + "\n")
    print(json.dumps(R, indent=1))


if __name__ == "__main__":
    main()
