"""R-a runner (PROTOCOL.md). Reads RLF inputs read only; writes only to this folder's out/ and RUN/work/R-a/.

    PYTHONDONTWRITEBYTECODE=1 python3 run.py smoke   # Lahaina 2023 only (not a test fire): bounds + field runs, no events
    PYTHONDONTWRITEBYTECODE=1 python3 run.py test    # the 4 test fires: everything in PROTOCOL.md section 5

Per fire: tightened bounds E' for the primary v and the sweep; contradictions; field runs at 40 km/h on E (baseline,
recomputed here) and on E' (primary v, certificates checked by the vendored verifier); sweep field runs without
certificates; per-community leave-by and positive lead (RLF definition); coverage of documented ROAD_BLOCKED events.
"""
from __future__ import annotations

import csv
import json
import math
import random
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
RLF = Path("/Users/jp/Desktop/wfg-road-lost-first")
WORK = Path("/Users/jp/Desktop/wfg-software-max/work/R-a")
sys.path.insert(0, str(RLF))
sys.path.insert(0, str(RLF / "vendor"))
sys.path.insert(0, str(HERE))

import numpy as np  # noqa: E402
from shapely.geometry import Point  # noqa: E402

from wfgrl.common import Lattice, fire_dir, load_json, parse_utc, read_csv, secs_after  # noqa: E402
from wfgrl.pipeline import _ctx, _verify, POS_S  # noqa: E402  (_verify writes only into the cert_dir it is given)
from wfgrl.solve import Road, binding, out_nodes_of, run_one  # noqa: E402
from wfgrl.timing import _geom  # noqa: E402

import tighten as T  # noqa: E402

V_PRIMARY_KMH = 10.0
V_SWEEP_KMH = [2.0, 4.0, 6.0, 10.0, 20.0, 40.0]
TEST_FIRES = ["camp_2018", "creek_2020", "palisades_2025", "eaton_2025"]
SMOKE_FIRES = ["lahaina_2023"]
SEED = 20261208
DRAWS = 10000
MISS_PASS = 0.05
MIN_INDEP = 20


def wcsv(path, rows, cols):
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=cols)
        w.writeheader()
        for r in rows:
            w.writerow({k: r.get(k, "") for k in cols})


def load_fire(fire):
    fj, perim, fwd, g = _ctx(fire)
    t0 = parse_utc(fj["t0_utc"])
    lat = Lattice(g["grid"]["x0"], g["grid"]["y0"], g["grid"]["width"], g["grid"]["height"], g["grid"]["resolution"])
    cb = read_csv(fire_dir(fire) / "out/cell_bounds.csv")
    cells = [int(r["cell"]) for r in cb]
    E = np.array([float(r["E_s"]) for r in cb])
    U = np.array([float(r["U_s"]) for r in cb])
    boxes = [T.cell_box(lat, c) for c in cells]
    xy = [(float(r["cx"]), float(r["cy"])) for r in cb]
    inp = fire_dir(fire) / "inputs"
    perims = []
    if (inp / "perimeters.csv").exists():
        for r in read_csv(inp / "perimeters.csv"):
            tl = r.get("t_lower_utc")
            if not tl:
                continue
            perims.append({"id": r["perim_id"], "t_s": float(secs_after(t0, parse_utc(tl))),
                           "geom": _geom(inp / "perimeters" / (r["perim_id"] + ".geojson"), fwd)})
    ign = None
    if fj.get("ignition_lon") is not None:
        ign = fwd.transform(float(fj["ignition_lon"]), float(fj["ignition_lat"]))
    H = int(load_json(fire_dir(fire) / "out/timing.json")["H_s"])
    return dict(fj=fj, perim=perim, fwd=fwd, g=g, t0=t0, lat=lat, cells=cells, E=E, U=U, boxes=boxes, xy=xy,
                perims=perims, ign=ign, H=H)


def field(F, close_list, run_name, fire, certs):
    out = out_nodes_of(F["g"], F["perim"])
    road = Road(F["g"], 40, out)
    close_s = {c: int(b) for c, b in zip(F["cells"], close_list)}
    ce = read_csv(fire_dir(fire) / "out/communities_entry.csv")
    origins = [("comm_%s" % r["comm_id"], int(r["node"])) for r in ce if r["node"] != ""]
    cert_dir = WORK / "certificates" / fire / run_name
    if certs:
        cert_dir.mkdir(parents=True, exist_ok=True)
    res, inst, fld, stats = run_one(fire, road, close_s, F["H"], origins, run_name, cert_dir, write_certs=certs)
    rows = {}
    reached_ok = {"comm_%s" % r["comm_id"] for r in ce if r["status"] == "reached" and r["number"] == "ok"}
    for name, o in origins:
        r = res[name]
        cls, bcell, slack = binding(road, close_s, r)
        A, L = r["A"], r["L"]
        lead = (A - (L if L is not None else 0)) if A is not None else None
        pos = None
        if A is not None:
            pos = int((L is not None and lead >= POS_S and cls == "ROAD_CELL") or (L is None and A >= POS_S))
        rows[name] = {"origin": name, "reached_ok": int(name in reached_ok), "A_s": A, "L_s": L, "lead_s": lead,
                      "binding": cls, "positive": pos, "lost_at_start": int(L is None)}
    ver = _verify(cert_dir) if certs else None
    return rows, ver, road


def event_rows(fire, F, road):
    ev = {r["event_id"]: r for r in read_csv(fire_dir(fire) / "inputs/events.csv")}
    placed = {r["event_id"]: r for r in read_csv(fire_dir(fire) / "out/events_placed.csv")}
    pts_src = {r["source_id"] for r in read_csv(fire_dir(fire) / "inputs/points.csv")} \
        if (fire_dir(fire) / "inputs/points.csv").exists() else set()
    idx = {c: i for i, c in enumerate(F["cells"])}
    out = []
    for eid, r in ev.items():
        if r.get("type") != "ROAD_BLOCKED":
            continue
        row = {"event_id": eid, "source_id": r.get("source_id", ""), "shares_source": int(r.get("source_id", "") in pts_src)}
        if (r.get("cause_fire") or "").strip().lower() != "yes":
            row["status"] = "cause_not_fire"
        elif not (r.get("t_utc") or "").strip():
            row["status"] = "no_time"
        elif eid not in placed or placed[eid]["node"] == "":
            row["status"] = "not_placed"
        else:
            node = int(placed[eid]["node"])
            c = road.node_cell[node]
            if c not in idx:
                row["status"] = "cell_without_bound"
                row["cell"] = c
            else:
                row["status"] = "scored"
                row["cell"] = c
                row["i"] = idx[c]
                row["T_s"] = secs_after(F["t0"], parse_utc(r["t_utc"]))
        out.append(row)
    return out


def boot_share(per_fire, seed=SEED, draws=DRAWS):
    """Cluster bootstrap by fire: resample fires with replacement, share = sum(k) / sum(n)."""
    fires = [f for f in per_fire if per_fire[f][1] > 0]
    if not fires:
        return None, None
    rng = random.Random(seed)
    vals = []
    for _ in range(draws):
        pick = [fires[rng.randrange(len(fires))] for _ in fires]
        n = sum(per_fire[f][1] for f in pick)
        vals.append(sum(per_fire[f][0] for f in pick) / n if n else 0.0)
    vals.sort()
    return vals[int(0.025 * draws)], vals[int(0.975 * draws) - 1]


def do_fire(fire, mode):
    t = time.time()
    F = load_fire(fire)
    vp = T.kmh_to_mps(V_PRIMARY_KMH)
    Ep, src = T.perimeter_bound(F["boxes"], F["E"], F["U"], F["perims"], F["ign"], vp)
    Epw = T.pairwise_form(F["xy"], F["E"], vp)
    con = set(T.contradictions(Ep, F["U"]).tolist())
    con_pw = T.contradictions(Epw, F["U"])
    sweep = {}
    for v in V_SWEEP_KMH:
        e, _ = T.perimeter_bound(F["boxes"], F["E"], F["U"], F["perims"], F["ign"], T.kmh_to_mps(v))
        sweep[v] = e
    od = HERE / "out" / fire
    wcsv(od / "tightened_bounds.csv",
         [{"cell": c, "E_s": int(F["E"][i]), "Eprime_s": round(float(Ep[i]), 1), "Eprime_src": src[i],
           "U_s": int(F["U"][i]), "gain_min": round((Ep[i] - F["E"][i]) / 60, 2), "contradiction": int(i in con),
           "Epairwise_s": round(float(Epw[i]), 1)} for i, c in enumerate(F["cells"])],
         ["cell", "E_s", "Eprime_s", "Eprime_src", "U_s", "gain_min", "contradiction", "Epairwise_s"])
    gains = (Ep - F["E"]) / 60.0
    summ = {"fire": fire, "mode": mode, "v_primary_kmh": V_PRIMARY_KMH, "cells": len(F["cells"]),
            "perimeters_used": len(F["perims"]), "ignition_point": F["ign"] is not None,
            "cells_tightened": int(np.sum(gains > 0)), "gain_min_median_all": float(np.median(gains)),
            "gain_min_median_tightened": float(np.median(gains[gains > 0])) if np.any(gains > 0) else 0.0,
            "cells_E_eq_t0_before": int(np.sum(F["E"] == 0)), "cells_E_eq_t0_after": int(np.sum(Ep == 0)),
            "contradictions": len(con), "contradictions_pairwise_form": int(len(con_pw)),
            "never_earlier_check": bool(np.all(Ep >= F["E"])),
            "sweep": {str(v): {"cells_tightened": int(np.sum(sweep[v] > F["E"])),
                               "contradictions": int(len(T.contradictions(sweep[v], F["U"])))} for v in V_SWEEP_KMH}}
    # field runs
    base, ver_b, road = field(F, [int(x) for x in F["E"]], "E40", fire, certs=True)
    tight, ver_t, _ = field(F, T.blocking_seconds(Ep, F["U"]), "Ep40", fire, certs=True)
    summ["verify_E40"] = ver_b
    summ["verify_Ep40"] = ver_t
    later = sum(1 for k in base if (tight[k]["L_s"] if tight[k]["L_s"] is not None else -1)
                < (base[k]["L_s"] if base[k]["L_s"] is not None else -1))
    summ["leave_by_earlier_violations"] = later
    reach = [k for k in base if base[k]["reached_ok"]]
    summ["reached_ok"] = len(reach)
    summ["positive_E40"] = sum(1 for k in reach if base[k]["positive"] == 1)
    summ["positive_Ep40"] = sum(1 for k in reach if tight[k]["positive"] == 1)
    summ["lost_at_start_E40"] = sum(base[k]["lost_at_start"] for k in reach)
    summ["lost_at_start_Ep40"] = sum(tight[k]["lost_at_start"] for k in reach)
    dL = [((tight[k]["L_s"] or 0) - (base[k]["L_s"] or 0)) / 60.0 for k in reach]
    summ["leave_by_gain_min_median"] = float(np.median(dL)) if dL else None
    summ["leave_by_moved_later_count"] = int(sum(1 for x in dL if x > 0))
    wcsv(od / "communities.csv",
         [{"origin": k, "reached_ok": base[k]["reached_ok"], "L_E40": base[k]["L_s"], "L_Ep40": tight[k]["L_s"],
           "A_E40": base[k]["A_s"], "A_Ep40": tight[k]["A_s"], "lead_E40": base[k]["lead_s"],
           "lead_Ep40": tight[k]["lead_s"], "binding_E40": base[k]["binding"], "binding_Ep40": tight[k]["binding"],
           "positive_E40": base[k]["positive"], "positive_Ep40": tight[k]["positive"]} for k in base],
         ["origin", "reached_ok", "L_E40", "L_Ep40", "A_E40", "A_Ep40", "lead_E40", "lead_Ep40", "binding_E40",
          "binding_Ep40", "positive_E40", "positive_Ep40"])
    sw_pos = {}
    for v in V_SWEEP_KMH:
        r, _, _ = field(F, T.blocking_seconds(sweep[v], F["U"]), "Ep40_v%g" % v, fire, certs=False)
        sw_pos[str(v)] = sum(1 for k in reach if r[k]["positive"] == 1)
    summ["sweep_positive"] = sw_pos
    if mode == "test":
        evs = event_rows(fire, F, road)
        for e in evs:
            if e["status"] == "scored":
                i = e["i"]
                e["E_s"], e["Eprime_s"], e["U_s"] = int(F["E"][i]), round(float(Ep[i]), 1), int(F["U"][i])
                e["miss_E"] = int(e["T_s"] < F["E"][i])
                e["miss_Ep"] = int(e["T_s"] < Ep[i])
                e["miss_pairwise"] = int(e["T_s"] < Epw[i])
                for v in V_SWEEP_KMH:
                    e["miss_v%g" % v] = int(e["T_s"] < sweep[v][i])
        wcsv(od / "events_coverage.csv", evs,
             ["event_id", "source_id", "shares_source", "status", "cell", "T_s", "E_s", "Eprime_s", "U_s", "miss_E",
              "miss_Ep", "miss_pairwise"] + ["miss_v%g" % v for v in V_SWEEP_KMH])
        cov = {}
        for grp, sel in (("independent", 0), ("shared_source", 1)):
            s = [e for e in evs if e["status"] == "scored" and e["shares_source"] == sel]
            cov[grp] = {"n": len(s), "miss_E": sum(e["miss_E"] for e in s), "miss_Ep": sum(e["miss_Ep"] for e in s),
                        "miss_pairwise": sum(e["miss_pairwise"] for e in s),
                        "sweep": {str(v): sum(e["miss_v%g" % v] for e in s) for v in V_SWEEP_KMH}}
        summ["coverage"] = cov
        summ["events_status"] = {k: sum(1 for e in evs if e["status"] == k) for k in sorted({e["status"] for e in evs})}
    summ["wall_s"] = round(time.time() - t, 1)
    (od / "summary.json").write_text(json.dumps(summ, indent=1, default=str) + "\n")
    print(fire, json.dumps({k: summ[k] for k in summ if k not in ("sweep",)}, default=str), flush=True)
    return summ


def pooled(per):
    P = {"fires": list(per)}
    P["reached_ok"] = sum(s["reached_ok"] for s in per.values())
    P["positive_E40"] = sum(s["positive_E40"] for s in per.values())
    P["positive_Ep40"] = sum(s["positive_Ep40"] for s in per.values())
    P["contradictions"] = {f: s["contradictions"] for f, s in per.items()}
    P["certificate_rejections_Ep40"] = sum((s["verify_Ep40"] or {}).get("fails", 0) for s in per.values())
    P["certificate_runs_ok"] = all(s["verify_Ep40"] and s["verify_Ep40"]["exit"] == 0 for s in per.values())
    P["leave_by_earlier_violations"] = sum(s["leave_by_earlier_violations"] for s in per.values())
    pf = {f: (s["positive_Ep40"], s["reached_ok"]) for f, s in per.items()}
    pf0 = {f: (s["positive_E40"], s["reached_ok"]) for f, s in per.items()}
    P["share_E40"] = P["positive_E40"] / P["reached_ok"]
    P["share_Ep40"] = P["positive_Ep40"] / P["reached_ok"]
    P["share_E40_ci_fire_boot"] = boot_share(pf0)
    P["share_Ep40_ci_fire_boot"] = boot_share(pf)
    if all("coverage" in s for s in per.values()):
        for grp in ("independent", "shared_source"):
            n = sum(s["coverage"][grp]["n"] for s in per.values())
            for key in ("miss_E", "miss_Ep", "miss_pairwise"):
                k = sum(s["coverage"][grp][key] for s in per.values())
                P["%s_%s" % (grp, key)] = {"k": k, "n": n, "share": (k / n) if n else None,
                                           "ci_fire_boot": boot_share({f: (s["coverage"][grp][key], s["coverage"][grp]["n"])
                                                                       for f, s in per.items()})}
        ind = P["independent_miss_Ep"]
        if ind["n"] < MIN_INDEP:
            P["verdict_coverage"] = "INCONCLUSIVE (fewer than %d independent events)" % MIN_INDEP
        else:
            P["verdict_coverage"] = "PASS" if ind["share"] <= MISS_PASS else "FAIL"
        P["verdict_checker"] = "PASS" if (P["certificate_rejections_Ep40"] == 0 and P["certificate_runs_ok"]) else "FAIL"
        P["verdict_monotone"] = "PASS" if P["leave_by_earlier_violations"] == 0 else "FAIL"
        P["verdict"] = "PASS" if (P["verdict_coverage"] == "PASS" and P["verdict_checker"] == "PASS"
                                  and P["verdict_monotone"] == "PASS") else (
            "INCONCLUSIVE" if P["verdict_coverage"].startswith("INCONCLUSIVE") and P["verdict_checker"] == "PASS"
            else "FAIL")
    return P


def main(mode):
    fires = SMOKE_FIRES if mode == "smoke" else TEST_FIRES
    per = {f: do_fire(f, mode) for f in fires}
    P = pooled(per) if mode == "test" else {"smoke": True}
    (HERE / "out").mkdir(exist_ok=True)
    (HERE / "out" / ("pooled_%s.json" % mode)).write_text(json.dumps({"pooled": P, "per_fire": per}, indent=1,
                                                                         default=str) + "\n")
    print(json.dumps(P, indent=1, default=str))


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "smoke")
