"""Warning margins, shares, fire bootstrap, requirement curves and the transfer test (PROTOCOL sections 4 to 6).

margin (s) = L - (det + alert), with L the community's leave-by time and det the fire's detection time, both in
seconds after the fire's t0.
"""
from __future__ import annotations

import numpy as np

SEED = 20261208
N_BOOT = 10000


def margins(L_s: np.ndarray, det_s: float, alert_s: float) -> np.ndarray:
    return np.asarray(L_s, dtype=float) - (det_s + alert_s)


def share_at_least(m: np.ndarray, thr_s: float) -> float:
    return float(np.mean(m >= thr_s)) if len(m) else float("nan")


def share_positive(m: np.ndarray) -> float:
    return float(np.mean(m > 0)) if len(m) else float("nan")


def fire_bootstrap(per_fire: dict, stat, n_boot: int = N_BOOT, seed: int = SEED):
    """per_fire: {fire: array of community values}. Resample fires with replacement, pool their communities, apply
    stat. Returns (point estimate on all fires, 2.5th, 97.5th percentile)."""
    fires = sorted(per_fire)
    point = stat(np.concatenate([per_fire[f] for f in fires]))
    rng = np.random.default_rng(seed)
    vals = np.empty(n_boot)
    for b in range(n_boot):
        pick = rng.integers(0, len(fires), len(fires))
        vals[b] = stat(np.concatenate([per_fire[fires[i]] for i in pick]))
    return float(point), float(np.nanpercentile(vals, 2.5)), float(np.nanpercentile(vals, 97.5))


def required_curve(grid_share: dict, Rs, Ds, As, target: float):
    """grid_share[(R, D, A)] = pooled share. For each (D, A): the largest R on the grid whose share >= target
    (None if none). Shares are monotone non-increasing in R, D, A under the sensor model (checked in tests)."""
    out = {}
    for D in Ds:
        for A in As:
            ok = [R for R in Rs if grid_share[(R, D, A)] >= target]
            out[(D, A)] = max(ok) if ok else None
    return out


def transfer(train_share: dict, test_share: dict, tol: float = 0.10):
    """Prediction of the test-pair share by the train-pair share at each grid point. Returns abs errors and the
    share of grid points within tol."""
    keys = sorted(train_share)
    err = np.array([abs(test_share[k] - train_share[k]) for k in keys])
    return {"n_points": len(keys), "share_within": float(np.mean(err <= tol + 1e-12)), "mae": float(err.mean()),
            "max": float(err.max()), "p90": float(np.percentile(err, 90))}
