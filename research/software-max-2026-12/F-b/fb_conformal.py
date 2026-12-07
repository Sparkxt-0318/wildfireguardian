"""F-b core: direction-aware reach score, fire-level conformal risk control, arrival lower bound (PROTOCOL.md).

Pure numpy/scipy. No I/O here.

Geometry. On a 375 m grid, `known` is the burned area at issue time t and `new` the cells first burned in (t, t+h].
For each new cell, d = Euclidean distance (km) from its centre to the nearest known cell centre and phi = compass
bearing (deg, 0 = north, clockwise) of the displacement from that nearest known cell to the new cell.

Shape. Wind-relative bearing theta = phi - downwind bearing. The forecast reach shape is
    g(theta) = 1 + beta * cos(theta),   beta = BMAX * U / (U + UHALF)   (U = 10 m wind speed, m/s)
beta = 0 is the radial buffer (the kcf-margin baseline). The zone at horizon h is {d <= q_h * g(theta)}.

Score. s(t, h) = max over counted new cells of d / g(theta)  (0 if none): the smallest scale q that covers every new
cell. Counted cells exclude components (8-connected) whose nearest cell is more than SEP_KM from `known`
(kcf-margin separate-fire rule). With beta = 0 the score is the kcf-margin reach.

Calibration. Conformal risk control with the FIRE as the exchangeable unit (S-D9 5.4 form, B = 1):
    L_f(q) = share of fire f's issue hours with s > q          (in [0, 1], non-increasing in q)
    q_hat  = min{q : n/(n+1) * mean_f L_f(q) + 1/(n+1) <= alpha}
Guarantee (Angelopoulos et al. CRC; fires exchangeable): E[L_new(q_hat)] <= alpha, i.e. the expected per-fire share
of issue hours in which the fire reaches some cell outside the zone is at most alpha.
"""
import math

import numpy as np
from scipy import ndimage

CELL_KM = 0.375
SEP_KM = 5.0
NB = 72                                    # 5-degree bearing bins
BIN_DEG = 360.0 / NB
CENTRES = (np.arange(NB) + 0.5) * BIN_DEG
EIGHT = np.ones((3, 3), bool)


# ---------------------------------------------------------------- geometry
def dist_and_bearing(known):
    """Distance (km) to nearest known cell centre and compass bearing (deg) from it, for every cell."""
    dist, (ri, ci) = ndimage.distance_transform_edt(~known, return_indices=True)
    rows, cols = np.indices(known.shape)
    dx_east = (cols - ci).astype(float)
    dy_north = (ri - rows).astype(float)          # row index grows southward
    bear = np.degrees(np.arctan2(dx_east, dy_north)) % 360.0
    return dist * CELL_KM, bear


def bin_of(bearing_deg):
    return (np.floor(np.asarray(bearing_deg) / BIN_DEG).astype(int)) % NB


def envelope(known, new, sep_km=SEP_KM, db=None):
    """Max counted reach (km) per 5-degree bearing bin (length NB, 0 where empty), and number of counted cells."""
    env = np.zeros(NB)
    if not new.any() or not known.any():
        return env, 0
    dist, bear = db if db is not None else dist_and_bearing(known)
    lab, n = ndimage.label(new, structure=EIGHT)
    cmin = np.asarray(ndimage.minimum(dist, lab, np.arange(1, n + 1)))
    keep = np.concatenate([[False], cmin <= sep_km])[lab]
    if not keep.any():
        return env, 0
    np.maximum.at(env, bin_of(bear[keep]), dist[keep])
    return env, int(keep.sum())


def envelope_points(d_km, bearing_deg):
    """Same envelope from explicit points (used for road cells on test fires)."""
    env = np.zeros(NB)
    if len(d_km):
        np.maximum.at(env, bin_of(bearing_deg), np.asarray(d_km, float))
    return env


# ---------------------------------------------------------------- shape and score
def beta_of_wind(U, bmax, uhalf):
    U = np.maximum(np.asarray(U, float), 0.0)
    return bmax * U / (U + uhalf) if bmax > 0 else np.zeros_like(U)


def shape_g(theta_deg, beta):
    return 1.0 + np.asarray(beta)[..., None] * np.cos(np.radians(theta_deg))


def scores(env, downwind_deg, beta):
    """env: (..., NB); downwind_deg, beta: (...). Returns s = max_bins env / g."""
    env = np.asarray(env, float)
    rel = CENTRES[None, :] - np.atleast_1d(downwind_deg)[:, None]
    g = shape_g(rel, np.atleast_1d(beta))
    s = (env.reshape(-1, NB) / g).max(1)
    return s.reshape(np.shape(downwind_deg)) if np.ndim(downwind_deg) else float(s[0])


def equiv_radius(q, beta):
    """Radius of the circle with the same area as the polar curve q*(1+beta cos theta)."""
    return q * np.sqrt(1.0 + np.asarray(beta) ** 2 / 2.0)


# ---------------------------------------------------------------- calibration
def fire_losses(scores_by_fire, q):
    return np.array([np.mean(np.asarray(s) > q) for s in scores_by_fire])


def crc_scale(scores_by_fire, alpha, correction=True):
    """Fire-level conformal risk control (B = 1). Returns (q_hat, n). q_hat = inf if infeasible.

    correction=False is the WRONG variant (no n/(n+1), +1/(n+1) terms) kept only for the unit tests."""
    S = [np.asarray(s, float) for s in scores_by_fire if len(s)]
    n = len(S)
    if n == 0:
        return math.inf, 0
    cand = np.unique(np.concatenate([[0.0]] + S))
    # mean loss at each candidate (non-increasing); vectorised per fire with searchsorted
    meanL = np.zeros(len(cand))
    for s in S:
        ss = np.sort(s)
        meanL += (len(ss) - np.searchsorted(ss, cand, side="right")) / len(ss)
    meanL /= n
    risk = n / (n + 1) * meanL + 1 / (n + 1) if correction else meanL
    ok = np.nonzero(risk <= alpha + 1e-12)[0]
    if len(ok) == 0:
        return math.inf, n
    return float(cand[ok[0]]), n


def crc_feasible_mean_loss(n, alpha):
    """Largest mean calibration loss that still allows a finite q (S-D9 5.4 arithmetic)."""
    return (alpha * (n + 1) - 1) / n


def split_conformal_one_hour(scores_by_fire, alpha, draws=2000, seed=20261208, plus_one=True):
    """kcf-margin method: one random hour per fire, order statistic k = ceil((n+1)(1-alpha)), median over draws.
    plus_one=False is the WRONG variant k = ceil(n(1-alpha)) kept for the unit tests."""
    S = [np.asarray(s, float) for s in scores_by_fire if len(s)]
    n = len(S)
    k = math.ceil(((n + 1) if plus_one else n) * (1 - alpha))
    if n == 0 or k > n:
        return math.inf, n
    rng = np.random.default_rng(seed)
    picks = np.sort(np.stack([s[rng.integers(0, len(s), draws)] for s in S], 1), 1)
    return float(np.median(picks[:, k - 1])), n


def pooled_cell_quantile(cell_d_by_fire, alpha):
    """WRONG method kept for the unit tests: (1-alpha) quantile of all new-burn cell distances pooled
    (pixel-level exchangeability). Covers cells, not the hour-level event 'every new cell inside'."""
    d = np.concatenate([np.asarray(x, float) for x in cell_d_by_fire])
    return float(np.quantile(d, 1 - alpha))


# ---------------------------------------------------------------- arrival lower bound
def zone_radius(theta_rel_deg, q_by_h, beta_by_h):
    """R(h, theta) for each horizon (rows), made non-decreasing in h by a cumulative max."""
    R = np.stack([q * (1.0 + b * np.cos(np.radians(theta_rel_deg))) for q, b in zip(q_by_h, beta_by_h)])
    return np.maximum.accumulate(R, axis=0)


def arrival_lower_bound(d_km, theta_rel_deg, q_by_h, beta_by_h, hgrid):
    """Lower bound (hours after issue) on fire arrival at points at distance d_km and wind-relative bearing theta:
    the largest grid horizon h whose zone does not contain the point (0 if the first zone already contains it).
    Points outside the largest zone get hgrid[-1] (no claim beyond the last horizon)."""
    d = np.atleast_1d(np.asarray(d_km, float))
    th = np.atleast_1d(np.asarray(theta_rel_deg, float))
    R = zone_radius(th, q_by_h, beta_by_h)                    # (H, m)
    outside = d[None, :] > R
    lb = np.zeros(len(d))
    for j, h in enumerate(hgrid):
        lb = np.where(outside[j], float(h), lb)
    return lb
