"""F-b calibration on GOFER allowlisted fires (PROTOCOL.md sections 3 to 5).

    python calibrate.py --arrival RUN/work/F-b/gofer_arrival --wind RUN/cache/F-b/wind --work RUN/work/F-b \
        --out research/software-max-2026-12/F-b/calib.json

Stage A (envelopes): per fire, issue hour t and horizon h, the max counted reach per 5-degree bearing bin and the mean
ERA5 wind over [t, t+h].  Stage B (shape choice): on the 9 FIT GOFER fires only, pick (BMAX, UHALF) from the fixed grid
minimising the training objective.  Stage C (calibration): fire-level CRC of q_h on the 10 H-dev fires, for the chosen
shape and for the radial baseline (beta = 0), alpha in {0.1, 0.2}; plus leave-one-H-dev-fire-out diagnostics.
"""
import argparse
import json
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).parent))
import fb_conformal as fc  # noqa: E402
import wind as W  # noqa: E402
from gofer_allowlist import FIT_GOFER, H_DEV, NEVER  # noqa: E402

HGRID = (1, 2, 3, 5, 8, 12)
H_PRIMARY = 5
ALPHAS = (0.1, 0.2)
ALPHA_PRIMARY = 0.1
BMAX_GRID = (0.0, 0.2, 0.4, 0.6, 0.8, 0.9)
UHALF_GRID = (2.0, 5.0, 10.0)


def build_envelopes(npz, wind_cache):
    z = np.load(npz)
    A, T, t0 = z["A"], int(z["hours"]), np.datetime64(str(z["t0"]), "s")
    lon, lat = z["lonlat"]
    name = Path(npz).stem
    start = str(t0.astype("datetime64[D]"))
    end = str((t0 + np.timedelta64(T + 14, "h")).astype("datetime64[D]"))
    ts, u, v = W.series(W.fetch(name, lon, lat, start, end, wind_cache))
    first = int(A[A != NEVER].min())
    tt = np.arange(first, T - 1)
    env = np.full((len(tt), len(HGRID), fc.NB), np.nan)
    U = np.zeros((len(tt), len(HGRID)))
    D = np.zeros((len(tt), len(HGRID)))
    for i, t in enumerate(tt):
        known = A <= t
        db = fc.dist_and_bearing(known)
        for j, h in enumerate(HGRID):
            U[i, j], D[i, j] = W.mean_wind(ts, u, v, t0 + np.timedelta64(int(t) * 3600, "s"), h)
            if t + h > T - 1:
                continue
            env[i, j], _ = fc.envelope(known, (A > t) & (A <= t + h), db=db)
    return dict(t=tt, env=env, U=U, down=D)


def fire_scores(E, j, bmax, uhalf):
    ok = ~np.isnan(E["env"][:, j, 0])
    beta = fc.beta_of_wind(E["U"][ok, j], bmax, uhalf)
    return fc.scores(E["env"][ok, j], E["down"][ok, j], beta), beta


def weighted_quantile(vals_by_fire, q):
    v = np.concatenate(vals_by_fire)
    w = np.concatenate([np.full(len(x), 1.0 / len(x)) for x in vals_by_fire])
    o = np.argsort(v)
    cw = np.cumsum(w[o]) / w.sum()
    return float(v[o][np.searchsorted(cw, q)])


def select_shape(envs, fires, alpha=ALPHA_PRIMARY, h=H_PRIMARY):
    """Training objective on FIT fires only: fire-weighted (1-alpha) quantile of scores times sqrt(1+mean beta^2/2)
    (area-equivalent radius). Ties go to the smaller BMAX (closer to radial)."""
    j = HGRID.index(h)
    rows = []
    for bmax in BMAX_GRID:
        for uhalf in (UHALF_GRID if bmax > 0 else (UHALF_GRID[0],)):
            S, B = zip(*[fire_scores(envs[f], j, bmax, uhalf) for f in fires])
            q = weighted_quantile(list(S), 1 - alpha)
            b2 = np.mean([np.mean(b ** 2) for b in B])
            rows.append(dict(bmax=bmax, uhalf=uhalf, q=q, objective=q * np.sqrt(1 + b2 / 2)))
    best = min(rows, key=lambda r: (round(r["objective"], 9), r["bmax"]))
    return best, rows


def calibrate(envs, fires, bmax, uhalf, alpha):
    out = {}
    for j, h in enumerate(HGRID):
        S = [fire_scores(envs[f], j, bmax, uhalf)[0] for f in fires]
        q, n = fc.crc_scale(S, alpha)
        out[h] = dict(q_km=q, n=n, mean_cal_loss=float(fc.fire_losses(S, q).mean()) if np.isfinite(q) else None)
    return out


def lofo(envs, fires, bmax, uhalf, alpha, h=H_PRIMARY):
    j = HGRID.index(h)
    res = {}
    for f in fires:
        others = [g for g in fires if g != f]
        q, n = fc.crc_scale([fire_scores(envs[g], j, bmax, uhalf)[0] for g in others], alpha)
        s, b = fire_scores(envs[f], j, bmax, uhalf)
        res[f] = dict(q_km=q, miss=float(np.mean(s > q)), equiv_radius_median_km=float(np.median(fc.equiv_radius(q, b))))
    return res


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--arrival", required=True)
    ap.add_argument("--wind", required=True)
    ap.add_argument("--work", required=True)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    work = Path(a.work)
    envs = {}
    cache = work / "calib_envelopes.npz"
    if cache.exists():
        z = np.load(cache, allow_pickle=True)
        envs = z["envs"].item()
    else:
        for p in sorted(Path(a.arrival).glob("*.npz")):
            envs[p.stem] = build_envelopes(p, a.wind)
            print(p.stem, len(envs[p.stem]["t"]), flush=True)
        np.savez_compressed(cache, envs=np.array(envs, dtype=object))
    fit = [f.replace(" ", "_") for f in FIT_GOFER]
    dev = [f.replace(" ", "_") for f in H_DEV]
    assert set(fit) | set(dev) == set(envs), "fires on disk differ from the allowlist"
    best, grid = select_shape(envs, fit)
    res = dict(hgrid=list(HGRID), h_primary=H_PRIMARY, alpha_primary=ALPHA_PRIMARY, shape_fires=fit,
               calibration_fires=dev, shape_choice=best, shape_grid=grid,
               crc_feasible_mean_loss={str(al): fc.crc_feasible_mean_loss(len(dev), al) for al in ALPHAS},
               directional={}, radial={}, lofo_hdev={})
    for al in ALPHAS:
        res["directional"][str(al)] = calibrate(envs, dev, best["bmax"], best["uhalf"], al)
        res["radial"][str(al)] = calibrate(envs, dev, 0.0, 1.0, al)
        res["lofo_hdev"][str(al)] = dict(directional=lofo(envs, dev, best["bmax"], best["uhalf"], al),
                                         radial=lofo(envs, dev, 0.0, 1.0, al))
    res["issue_hours"] = {f: int(len(envs[f]["t"])) for f in envs}
    Path(a.out).write_text(json.dumps(res, indent=1, default=float))
    print(json.dumps(dict(shape=best, dir=res["directional"][str(ALPHA_PRIMARY)][H_PRIMARY],
                          rad=res["radial"][str(ALPHA_PRIMARY)][H_PRIMARY]), default=float))


if __name__ == "__main__":
    main()
