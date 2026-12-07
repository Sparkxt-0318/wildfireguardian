"""Unit tests for F-b (PROTOCOL.md section 7). Run: python -m pytest -q tests/"""
import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import fb_conformal as fc  # noqa: E402

TRIALS = 3000


def synth_fires(rng, n, sd_fire=0.8, sd_hour=0.5):
    """Exchangeable fires: fire-level scale (shared by all its hours) times hour noise."""
    out = []
    for _ in range(n):
        m = rng.integers(20, 120)
        out.append(np.exp(rng.normal(0, sd_fire) + rng.normal(0, sd_hour, m)))
    return out


def held_out_loss(method, n, alpha, seed=1, **kw):
    rng = np.random.default_rng(seed)
    L = []
    for _ in range(TRIALS):
        fires = synth_fires(rng, n + 1)
        q = method(fires[:n], alpha, **kw)[0]
        L.append(np.mean(fires[n] > q))
    return float(np.mean(L))


# ------------------------------------------------------------- conformal: right method covers, wrong ones fail
@pytest.mark.parametrize("n,alpha", [(10, 0.1), (10, 0.2), (19, 0.1)])
def test_crc_covers_at_nominal_rate(n, alpha):
    m = held_out_loss(fc.crc_scale, n, alpha)
    assert m <= alpha + 0.015, m                      # guarantee (Monte Carlo slack 0.015)
    assert m >= alpha - 2 / (n + 1) - 0.02, m         # and not trivially conservative


def test_crc_without_n_plus_one_correction_fails_known_case():
    # n = 10, alpha = 0.1: dropping the n/(n+1), 1/(n+1) terms under-covers
    m = held_out_loss(fc.crc_scale, 10, 0.1, correction=False)
    assert m > 0.1 + 0.02, m


def test_split_one_hour_plus_one_covers_and_minus_one_fails():
    n, alpha = 10, 0.1
    rng = np.random.default_rng(7)
    ok, bad = [], []
    for _ in range(TRIALS):
        fires = synth_fires(rng, n + 1)
        h = fires[n][rng.integers(len(fires[n]))]           # one random hour of a new fire
        ok.append(h > fc.split_conformal_one_hour(fires[:n], alpha, draws=1, seed=int(rng.integers(1e9)))[0])
        bad.append(h > fc.split_conformal_one_hour(fires[:n], alpha, draws=1, seed=int(rng.integers(1e9)),
                                                   plus_one=False)[0])
    assert np.mean(ok) <= alpha + 0.015, np.mean(ok)
    assert np.mean(bad) > alpha + 0.05, np.mean(bad)        # k = ceil(n(1-alpha)) = 9 of 10: miss about 2/11


def test_pixel_level_pooling_fails_hour_level_event():
    """Calibrating on pooled new-burn cell distances (pixel exchangeability) under-covers the hour-level event
    'every new cell inside the zone'; fire-level CRC on the hour maxima does not."""
    rng = np.random.default_rng(3)
    alpha, n = 0.1, 10
    miss_pix, miss_crc = [], []
    for _ in range(600):
        fires_cells = []
        for _f in range(n + 1):
            s = np.exp(rng.normal(0, 0.5))
            fires_cells.append([s * rng.exponential(1.0, rng.integers(5, 60)) for _h in range(rng.integers(20, 60))])
        cal = fires_cells[:n]
        q_pix = fc.pooled_cell_quantile([np.concatenate(f) for f in cal], alpha)
        q_crc = fc.crc_scale([np.array([c.max() for c in f]) for f in cal], alpha)[0]
        test_max = np.array([c.max() for c in fires_cells[n]])
        miss_pix.append(np.mean(test_max > q_pix))
        miss_crc.append(np.mean(test_max > q_crc))
    assert np.mean(miss_pix) > alpha + 0.05, np.mean(miss_pix)
    assert np.mean(miss_crc) <= alpha + 0.02, np.mean(miss_crc)


def test_crc_infeasible_when_n_too_small():
    q, n = fc.crc_scale([np.ones(5)] * 8, 0.1)       # 1/(n+1) = 0.111 > 0.1
    assert q == np.inf and n == 8
    assert fc.crc_feasible_mean_loss(10, 0.1) == pytest.approx(0.01)
    assert fc.crc_feasible_mean_loss(5, 0.2) == pytest.approx(0.04)   # S-D9 5.4 arithmetic


# ------------------------------------------------------------- geometry and shape
def test_bearing_and_distance_east():
    known = np.zeros((41, 41), bool)
    known[20, 20] = True
    new = np.zeros_like(known)
    new[20, 28] = True                                   # 8 cells east
    env, k = fc.envelope(known, new)
    assert k == 1
    b = int(np.argmax(env))
    assert fc.CENTRES[b] == pytest.approx(92.5)          # bin 90-95 deg
    assert env[b] == pytest.approx(8 * fc.CELL_KM)
    new2 = np.zeros_like(known)
    new2[12, 20] = True                                  # 8 cells north
    env2, _ = fc.envelope(known, new2)
    assert fc.CENTRES[int(np.argmax(env2))] == pytest.approx(2.5)


def test_separation_rule_drops_far_component():
    known = np.zeros((80, 80), bool)
    known[40, 40] = True
    new = np.zeros_like(known)
    new[40, 43] = True                                   # 1.1 km
    new[40, 70] = True                                   # 11 km: separate fire
    env, k = fc.envelope(known, new)
    assert k == 1 and env.max() == pytest.approx(3 * fc.CELL_KM)


def test_directional_score_downwind_vs_upwind():
    env = np.zeros(fc.NB)
    env[fc.bin_of(90.0)] = 3.0                           # reach 3 km toward east
    assert fc.scores(env, 0.0, 0.0) == pytest.approx(3.0)              # radial
    s_down = fc.scores(env, 92.5, 0.5)                                  # wind blowing toward east
    s_up = fc.scores(env, 272.5, 0.5)                                   # wind blowing toward west
    assert s_down == pytest.approx(3.0 / 1.5) and s_up == pytest.approx(3.0 / 0.5)


def test_arrival_lower_bound_known_case():
    hgrid, q, beta = (1, 2, 5), (1.0, 2.0, 4.0), (0.0, 0.0, 0.0)
    lb = fc.arrival_lower_bound([0.5, 1.5, 3.0, 9.0], [0, 0, 0, 0], q, beta, hgrid)
    assert list(lb) == [0.0, 1.0, 2.0, 5.0]
    # cumulative max: a smaller q at a later horizon never shrinks the zone
    lb2 = fc.arrival_lower_bound([1.5], [0], (2.0, 1.0), (0.0, 0.0), (1, 2))
    assert list(lb2) == [0.0]


def test_directional_beats_radial_on_wind_elongated_synthetic_fires():
    """Known answer: if reach truly scales with 1 + 0.6 cos(theta), the directional zone covers at the nominal rate
    with a smaller area-equivalent radius than the radial zone at the same alpha."""
    rng = np.random.default_rng(11)
    alpha, n, beta = 0.2, 10, 0.6

    def fire():
        m = rng.integers(20, 60)
        s = np.exp(rng.normal(0, 0.3))
        down = rng.uniform(0, 360, m)
        env = np.zeros((m, fc.NB))
        for i in range(m):
            rel = fc.CENTRES - down[i]
            env[i] = s * rng.uniform(0.3, 1.0, fc.NB) * (1 + beta * np.cos(np.radians(rel)))
        return env, down

    Ld, Lr, ratio = [], [], []
    for _ in range(150):
        fs = [fire() for _ in range(n + 1)]
        sd = [fc.scores(e, d, np.full(len(d), beta)) for e, d in fs]
        sr = [e.max(1) for e, d in fs]
        qd, qr = fc.crc_scale(sd[:n], alpha)[0], fc.crc_scale(sr[:n], alpha)[0]
        Ld.append(np.mean(sd[n] > qd))
        Lr.append(np.mean(sr[n] > qr))
        ratio.append(fc.equiv_radius(qd, beta) / qr)
    assert np.mean(Ld) <= alpha + 0.03 and np.mean(Lr) <= alpha + 0.03
    assert np.median(ratio) < 0.95, np.median(ratio)
