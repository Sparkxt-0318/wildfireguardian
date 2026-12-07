"""F-b held-out test on RLF fires (PROTOCOL.md section 6). Phase 2 only for the four test fires.

    python run_test.py --calib calib.json --fires camp_2018 creek_2020 palisades_2025 eaton_2025 \
        --wind RUN/cache/F-b/wind --out RUN/work/F-b/test --results RESULTS.json

Known burned area at issue time t: 375 m cells holding a FIRMS VIIRS detection acquired at or before t, plus road
cells whose latest bound U <= t.  Candidate road cells: E > t.  A road cell is reached in (t, t+h] if its arrival label
a (primary: midpoint (E+U)/2; sensitivities: E and U) lies in (t, t+h].  Reached cells farther than SEP_KM from the
known area are separate fires (kcf-margin rule), excluded and counted.  An issue hour MISSES at horizon h if any counted
reached road cell lies outside the zone {d <= R(h, theta)}.
"""
import argparse
import csv
import json
import subprocess
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).parent))
import fb_conformal as fc  # noqa: E402
import wind as W  # noqa: E402

RLF = Path("/Users/jp/Desktop/wfg-road-lost-first/fires")
CELL_M = 375.0
PAD_M = 15000.0
LABELS = ("mid", "E", "U")
R_USER_5H_KM = 3.8      # kcf-margin RESULTS.md headline (28 GOFER fires incl. sealed ones): descriptive row only
SEED, NBOOT = 20261208, 10000


def iso_s(s, t0):
    return (np.datetime64(s[:19], "s") - t0).astype(float)


def load_fire(fire):
    from pyproj import Transformer
    j = json.loads((RLF / fire / "inputs" / "fire.json").read_text())
    t0 = np.datetime64(j["t0_utc"][:19], "s")
    tr = Transformer.from_crs(4326, int(j["metric_epsg"]), always_xy=True)
    det = []
    with open(RLF / fire / "inputs" / "detections.csv") as f:
        for r in csv.DictReader(f):
            x, y = tr.transform(float(r["lon"]), float(r["lat"]))
            det.append((x, y, iso_s(r["acq_utc"], t0)))
    det = np.array(det).reshape(-1, 3)
    cells = []
    with open(RLF / fire / "out" / "cell_bounds.csv") as f:
        for r in csv.DictReader(f):
            E = float(r["E_s"]) if r["E_s"] not in ("", "inf", "nan") else np.inf
            U = float(r["U_s"]) if r["U_s"] not in ("", "inf", "nan") else np.inf
            cells.append((int(r["cell"]), float(r["cx"]), float(r["cy"]), E, U))
    cells = np.array(cells)
    return j, t0, det, cells


def grid_for(det, cells):
    xy = np.vstack([cells[:, 1:3], det[:, :2]]) if len(det) else cells[:, 1:3]
    x0 = np.floor((xy[:, 0].min() - PAD_M) / CELL_M) * CELL_M
    y1 = np.ceil((xy[:, 1].max() + PAD_M) / CELL_M) * CELL_M
    w = int(np.ceil((xy[:, 0].max() + PAD_M - x0) / CELL_M))
    h = int(np.ceil((y1 - (xy[:, 1].min() - PAD_M)) / CELL_M))
    return x0, y1, h, w


def to_rc(x, y, x0, y1):
    return (np.floor((y1 - y) / CELL_M).astype(int), np.floor((x - x0) / CELL_M).astype(int))


def evaluate_fire(fire, calib, wind_dir, alpha_key):
    j, t0, det, cells = load_fire(fire)
    hgrid = calib["hgrid"]
    shp = calib["shape_choice"]
    qd = [calib["directional"][alpha_key][str(h)]["q_km"] for h in hgrid]
    qr = [calib["radial"][alpha_key][str(h)]["q_km"] for h in hgrid]
    ts, u, v = W.series(json.loads((Path(wind_dir) / f"rlf_{fire}.json").read_text()))
    x0, y1, H, Wd = grid_for(det, cells)
    drc = to_rc(det[:, 0], det[:, 1], x0, y1) if len(det) else (np.zeros(0, int), np.zeros(0, int))
    crc_ = to_rc(cells[:, 1], cells[:, 2], x0, y1)
    E, U = cells[:, 3], cells[:, 4]
    lab = dict(mid=np.where(np.isfinite(U), (E + U) / 2, E), E=E, U=U)
    t_end = np.nanmax(E[np.isfinite(E)])
    issue = np.arange(3600.0, t_end + 1, 3600.0)
    hp = hgrid.index(calib["h_primary"])
    rec = []
    for t in issue:
        known = np.zeros((H, Wd), bool)
        m = det[:, 2] <= t if len(det) else np.zeros(0, bool)
        known[drc[0][m], drc[1][m]] = True
        mu = U <= t
        known[crc_[0][mu], crc_[1][mu]] = True
        if not known.any():
            rec.append(dict(t=t, no_info=True))
            continue
        dist, bear = fc.dist_and_bearing(known)
        d = dist[crc_]
        b = bear[crc_]
        row = dict(t=t, no_info=False)
        wh = [W.mean_wind(ts, u, v, t0 + np.timedelta64(int(t), "s"), hh) for hh in hgrid]
        betas = [float(fc.beta_of_wind(s_, shp["bmax"], shp["uhalf"])) for s_, _ in wh]
        for jh, h in enumerate(hgrid):
            beta, down = betas[jh], wh[jh][1]
            # zone at horizon h; each horizon's shape uses its own mean wind; the cumulative max over horizons uses
            # the bearing relative to each horizon's own downwind direction
            Rd = np.max([qd[k] * (1.0 + betas[k] * np.cos(np.radians(fc.CENTRES[fc.bin_of(b)] - wh[k][1])))
                         for k in range(jh + 1)], axis=0)
            Rr = np.maximum.accumulate(np.array(qr))[jh]
            for L in LABELS:
                a = lab[L]
                reached = (E > t) & (a > t) & (a <= t + h * 3600)
                cnt = reached & (d <= fc.SEP_KM)
                row[f"{L}|{h}|n_reached"] = int(cnt.sum())
                row[f"{L}|{h}|n_far"] = int((reached & ~cnt).sum())
                row[f"{L}|{h}|dir_out"] = int((cnt & (d > Rd)).sum())
                row[f"{L}|{h}|rad_out"] = int((cnt & (d > Rr)).sum())
                if h == calib["h_primary"]:
                    row[f"{L}|{h}|user_out"] = int((cnt & (d > R_USER_5H_KM)).sum())
            row[f"{h}|beta"] = beta
            row[f"{h}|req_dir"] = float(fc.equiv_radius(qd[jh], beta))
            row[f"{h}|req_rad"] = float(Rr)
        rec.append(row)
    return dict(fire=fire, issue_hours=len(issue), records=rec, hp=hp)


def summarise(ev, hgrid, h_primary):
    rows = [r for r in ev["records"] if not r["no_info"]]
    out = dict(fire=ev["fire"], issue_hours=ev["issue_hours"], informative_hours=len(rows))
    for L in LABELS:
        for h in hgrid:
            k = f"{L}|{h}"
            nre = np.array([r[f"{k}|n_reached"] for r in rows])
            for m in ("dir", "rad") + (("user",) if h == h_primary else ()):
                o = np.array([r[f"{k}|{m}_out"] for r in rows])
                out[f"{k}|{m}|miss_hour"] = float(np.mean(o > 0)) if len(o) else None
                act = nre > 0
                out[f"{k}|{m}|miss_active_hour"] = float(np.mean(o[act] > 0)) if act.any() else None
                out[f"{k}|{m}|cell_miss_share"] = float(o.sum() / nre.sum()) if nre.sum() else None
            out[f"{k}|active_hours"] = int((nre > 0).sum())
            out[f"{k}|far_cells_excluded"] = int(sum(r[f"{k}|n_far"] for r in rows))
    for h in hgrid:
        out[f"{h}|req_dir_median_km"] = float(np.median([r[f"{h}|req_dir"] for r in rows])) if rows else None
        out[f"{h}|req_rad_km"] = rows[0][f"{h}|req_rad"] if rows else None
    return out


def boot_mean(vals, seed=SEED, n=NBOOT):
    v = np.asarray(vals, float)
    rng = np.random.default_rng(seed)
    bs = v[rng.integers(0, len(v), (n, len(v)))].mean(1)
    return [float(np.quantile(bs, 0.025)), float(np.quantile(bs, 0.975))]


def verdict(summ, alpha, h, label="mid"):
    summ = [s for s in summ if s[f"{label}|{h}|dir|miss_hour"] is not None]   # fires with no informative hour
    if not summ:
        return dict(label=label, h=h, alpha=alpha, n_fires=0, PASS=None)
    md = [s[f"{label}|{h}|dir|miss_hour"] for s in summ]
    mr = [s[f"{label}|{h}|rad|miss_hour"] for s in summ]
    rd = [s[f"{h}|req_dir_median_km"] for s in summ]
    rr = summ[0][f"{h}|req_rad_km"]
    p1 = float(np.mean(md)) <= alpha + 0.05
    p2 = (float(np.median(rd)) < rr) and (float(np.mean(md)) <= float(np.mean(mr)))
    return dict(label=label, h=h, alpha=alpha, n_fires=len(summ), mean_miss_dir=float(np.mean(md)), ci95_dir=boot_mean(md),
                mean_miss_rad=float(np.mean(mr)), ci95_rad=boot_mean(mr),
                diff_dir_minus_rad=float(np.mean(md) - np.mean(mr)),
                ci95_diff=boot_mean(np.array(md) - np.array(mr)),
                median_req_dir_km=float(np.median(rd)), req_rad_km=rr,
                P1_miss=p1, P2_buffer=p2, PASS=bool(p1 and p2))


def main():
    global RLF
    ap = argparse.ArgumentParser()
    ap.add_argument("--calib", required=True)
    ap.add_argument("--fires", nargs="+", required=True)
    ap.add_argument("--wind", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--results", required=True)
    ap.add_argument("--rlf-fires", default=str(RLF), help="fires root (default: RLF); smoke runs use a synthetic root")
    a = ap.parse_args()
    RLF = Path(a.rlf_fires)
    calib = json.loads(Path(a.calib).read_text())
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    try:
        sha = subprocess.run(["git", "-C", str(Path(__file__).parent), "rev-parse", "HEAD"], capture_output=True,
                             text=True).stdout.strip()
    except Exception:
        sha = None
    res = dict(code_commit=sha, fires=a.fires, calib=a.calib, per_fire={}, verdicts={})
    for al in ("0.1", "0.2"):
        summ = []
        for f in a.fires:
            ev = evaluate_fire(f, calib, a.wind, al)
            (out / f"{f}_alpha{al}_hours.json").write_text(json.dumps(ev["records"], default=float))
            s = summarise(ev, calib["hgrid"], calib["h_primary"])
            summ.append(s)
            print(al, f, s["informative_hours"], s[f"mid|{calib['h_primary']}|dir|miss_hour"],
                  s[f"mid|{calib['h_primary']}|rad|miss_hour"], flush=True)
        res["per_fire"][al] = summ
        res["verdicts"][al] = {L: verdict(summ, float(al), calib["h_primary"], L) for L in LABELS}
        res["verdicts"][al]["by_h_mid"] = {str(h): verdict(summ, float(al), h, "mid") for h in calib["hgrid"]}
    res["primary"] = res["verdicts"][str(calib["alpha_primary"])]["mid"]
    Path(a.results).write_text(json.dumps(res, indent=1, default=float))
    print(json.dumps(res["primary"], default=float))


if __name__ == "__main__":
    main()
