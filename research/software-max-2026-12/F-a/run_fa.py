"""F-a runner (PROTOCOL.md). One run over the test fires; or a smoke run on a non-test fire.

    PYTHONDONTWRITEBYTECODE=1 python3 run_fa.py --fires camp_2018,creek_2020,palisades_2025,eaton_2025 \
        --out /Users/jp/Desktop/wfg-software-max/work/F-a/test
    PYTHONDONTWRITEBYTECODE=1 python3 run_fa.py --fires lahaina_2023 --out .../work/F-a/smoke   (smoke, not test data)

Writes into --out only: pairs.csv (one row per fire x issue time x forecast x reference x community scored),
issues.csv (per issue time: counts, seconds), reference.csv (recomputed L_E, L_U per community and the RLF values),
summary.json (pooled numbers, per-fire C-b score, bootstrap, pass marks), run.log.
"""
from __future__ import annotations

import argparse
import csv
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import fa_core as fa  # noqa: E402

TEST_FIRES = ["camp_2018", "creek_2020", "palisades_2025", "eaton_2025"]
FORECAST_NAMES = ["persistence", "buffer", "wind10", "leave_now"]


def log(fh, msg):
    line = "%s %s" % (time.strftime("%H:%M:%S"), msg)
    print(line, flush=True)
    fh.write(line + "\n")
    fh.flush()


def run_fire(name, out_rows, issue_rows, ref_rows, fh, budget_s, smoke_obs=False):
    t_start = time.time()
    fire = fa.load_fire(name)
    if smoke_obs:  # SMOKE ONLY (non-test fire without detections): observations = the fire's own U bounds
        fire.archive = fa.ObsArchive([fa.Record(float(u), "smoke_U", "c%d" % c, fa.np.array([c]))
                                      for c, (e, u) in fire.bounds.items()], fire.archive.wind)
    nodes = sorted({c["node"] for c in fire.comms})
    ref = {}
    for side in ("E", "U"):
        ref[side] = fa.leave_by(fire.road, fa.reference_close(fire, side), fire.H, nodes)
    for c in fire.comms:
        ref_rows.append({"fire": name, "comm_id": c["comm_id"], "node": c["node"],
                         "L_E": ref["E"][c["node"]], "L_U": ref["U"][c["node"]],
                         "rlf_L_E40": c["rlf_L_E40"], "rlf_L_U40": c["rlf_L_U40"]})
    first = fire.archive.first_time()
    Ls = [v for s in ("E", "U") for v in ref[s].values() if v is not None]
    last = max(Ls) if Ls else first
    taus = fa.issue_times(first, last)
    log(fh, "%s: %d communities, %d nodes, H=%d, first detection %.0f s, %d issue times on the grid, %d obs records"
        % (name, len(fire.comms), len(nodes), fire.H, first, len(taus), len(fire.archive.records)))
    for k, tau in enumerate(taus):
        scored = {s: [c for c in fire.comms if fa.score_pair(None, ref[s][c["node"]], tau) is not None]
                  for s in ("E", "U")}
        if not scored["E"] and not scored["U"]:
            continue
        if time.time() - t_start > budget_s:
            log(fh, "%s: budget reached at issue %d; remaining issue times NOT RUN" % (name, k))
            issue_rows.append({"fire": name, "k": k, "tau_s": tau, "status": "NOT RUN (budget)"})
            break
        t1 = time.time()
        snap = fire.archive.before(tau)
        Lf = {}
        nblk = {}
        for fname in ("persistence", "buffer", "wind10"):
            close = fa.FORECASTS[fname](snap, fire.road_cells, fire.road_xy, fire.lat)
            nblk[fname] = len(close)
            Lf[fname] = fa.leave_by(fire.road, close, fire.H, nodes)
        Lf["leave_now"] = {o: int(tau) for o in nodes}
        w = fa.wind_at(snap)
        for side in ("E", "U"):
            for c in scored[side]:
                Lr = ref[side][c["node"]]
                for fname in FORECAST_NAMES:
                    s = fa.score_pair(Lf[fname][c["node"]], Lr, tau)
                    out_rows.append({"fire": name, "k": k, "tau_s": int(tau), "forecast": fname, "ref": side,
                                     "comm_id": c["comm_id"], "L_ref": Lr, "L_f": Lf[fname][c["node"]], **s})
        issue_rows.append({"fire": name, "k": k, "tau_s": int(tau), "status": "ok", "records": len(snap.records),
                           "n_E": len(scored["E"]), "n_U": len(scored["U"]),
                           "blk_persistence": nblk["persistence"], "blk_buffer": nblk["buffer"],
                           "blk_wind10": nblk["wind10"], "wind_kmh": round(w[0], 1) if w else "",
                           "wind_from_deg": round(w[1]) if w else "", "secs": round(time.time() - t1, 1)})
        log(fh, "%s k=%d tau=%.0f nE=%d nU=%d blk p/b/w=%d/%d/%d wind=%s %.1fs"
            % (name, k, tau, len(scored["E"]), len(scored["U"]), nblk["persistence"], nblk["buffer"],
               nblk["wind10"], w, time.time() - t1))


def summarise(rows, fires):
    S = {"fires": fires, "by_ref": {}}
    for side in ("E", "U"):
        R = {f: [r for r in rows if r["ref"] == side and r["forecast"] == f] for f in FORECAST_NAMES}
        d = {"pooled": {f: fa.pooled(R[f]) for f in FORECAST_NAMES},
             "per_fire": {fire: {f: fa.pooled(R[f], [fire]) for f in FORECAST_NAMES} for fire in fires}}
        for fire in fires:  # C-b per-fire score: share of scored pairs whose forecast leave-by held
            for f in FORECAST_NAMES:
                p = d["per_fire"][fire][f]
                p["cb_held"] = (1 - p["unsafe"]) if p["n"] else float("nan")
        lnow = d["pooled"]["leave_now"]["lost"]
        pers = d["pooled"]["persistence"]["lost"]
        d["tests"] = {}
        for f in ("buffer", "wind10"):
            if not R[f]:
                continue
            b = fa.cluster_boot_diff(R[f], R["persistence"], fires)
            d["tests"][f] = {"boot": b, "mark": fa.pass_mark(b, lnow, pers)}
        S["by_ref"][side] = d
    S["verdict"] = {}
    for f in ("buffer", "wind10"):
        ok = {s: S["by_ref"][s]["tests"].get(f, {}).get("mark", {}).get("primary_pass") for s in ("E", "U")}
        tested = [v for v in ok.values() if v is not None]
        if not tested:
            S["verdict"][f] = "NOT TESTABLE (no scored pairs)"
        elif all(tested) and len(tested) == 2:
            S["verdict"][f] = "PASS"
        elif all(tested):
            S["verdict"][f] = "PASS on %s only (other reference has no scored pairs)" % [k for k, v in ok.items() if v is not None]
        else:
            S["verdict"][f] = "FAIL"
    return S


def reproduction(refs):
    """Recomputed reference L against the RLF table (rows with an RLF value; '' = lost at start = None)."""
    n = bad = 0
    for r in refs:
        for s in ("E", "U"):
            rv = r["rlf_L_%s40" % s]
            if r["fire"] not in TEST_FIRES:
                continue
            n += 1
            bad += (r["L_" + s] != (int(float(rv)) if rv != "" else None))
    return {"compared": n, "mismatch": bad}


def write_csv(p, rows):
    if not rows:
        Path(p).write_text("")
        return
    keys = []
    for r in rows:
        for k in r:
            if k not in keys:
                keys.append(k)
    with open(p, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=keys, lineterminator="\n")
        w.writeheader()
        w.writerows(rows)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--fires", default=",".join(TEST_FIRES))
    ap.add_argument("--out", required=True)
    ap.add_argument("--budget-min-per-fire", type=float, default=40.0)
    ap.add_argument("--smoke-obs-from-bounds", action="store_true",
                    help="smoke run only: use the fire's own U bounds as observations (never for test fires)")
    a = ap.parse_args()
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    fires = a.fires.split(",")
    rows, issues, refs = [], [], []
    with open(out / "run.log", "a") as fh:
        log(fh, "start fires=%s" % fires)
        for f in fires:
            if a.smoke_obs_from_bounds and f in TEST_FIRES:
                raise SystemExit("smoke observations are not allowed on test fires")
            run_fire(f, rows, issues, refs, fh, a.budget_min_per_fire * 60, a.smoke_obs_from_bounds)
        write_csv(out / "pairs.csv", rows)
        write_csv(out / "issues.csv", issues)
        write_csv(out / "reference.csv", refs)
        S = summarise(rows, [f for f in fires if any(r["fire"] == f for r in rows)])
        S["reference_reproduction"] = reproduction(refs)
        S["issue_grid"] = {"offset_s": fa.ISSUE_OFFSET_S, "step_s": fa.ISSUE_STEP_S, "window_s": fa.LEAD_S}
        (out / "summary.json").write_text(json.dumps(S, indent=1, default=float) + "\n")
        log(fh, "done; verdict %s" % S["verdict"])


if __name__ == "__main__":
    main()
