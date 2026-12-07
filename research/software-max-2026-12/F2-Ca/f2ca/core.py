"""F2-Ca core: the warning margin and its one-at-a-time error budget (PROTOCOL.md sections 4 to 6).

Pure functions only (no file writes). Times are seconds after the fire's t0 (RLF frame).

Warning margin of community c:
    M(c) = Lc - d0 - (t_det + a)
where Lc is the leave-by time (None, lost at start, counts as 0), d0 the nominal departure delay, t_det the
detection time and a the alert delay.

Layers perturbed one at a time (PROTOCOL 5):
    detection  t_det' = max(t_det + e, 0)          e from F1-Da GOES check on fires other than the scored one
    forecast   L'     = max(L + e, 0)              e = forecast leave-by minus reference leave-by, F-a pairs on
                                                   fires other than the scored one
    blocking   L'     = leave-by under the stated alternative rule (neighbour rule), from the solver
    departure  d'     = d0 + e                     e over the E-a delay sweep
Budget statistic: mean over (community, error sample) of the squared margin change; share = layer / sum.
"""
from __future__ import annotations

import csv
import json
import math
from pathlib import Path

import numpy as np

RUN = Path("/Users/jp/Desktop/wfg-software-max")
SMX = RUN / "wildfireguardian/research/software-max-2026-12"
F1DA_RESULTS = SMX / "F1-Da/RESULTS.json"
FA_PAIRS = RUN / "work/F-a/test/pairs.csv"
EA_ORDERBY = RUN / "work/E-a/orderby_per_community.csv"

LAYERS = ["detection", "forecast", "blocking", "departure"]
D0_MIN = 60            # nominal departure delay (PROTOCOL 4), a point inside the E-a sweep
ALERT_S = 15 * 60      # alert delay, the value F1-Da used
EA_SWEEP_MIN = [0, 30, 60, 90, 120, 180]   # E-a delay sweep (columns orderby_*_d<k> of its output)
BOOT_N, BOOT_SEED = 10000, 20261208


class LeakageError(RuntimeError):
    pass


# ------------------------------------------------------------------------------------------- margins
def lval(L):
    """Leave-by used in margin arithmetic: None (lost at start) counts as 0."""
    return 0.0 if L is None else float(L)


def margin(L, t_det, d0_s=D0_MIN * 60, alert_s=ALERT_S):
    return lval(L) - d0_s - (t_det + alert_s)


def dm_detection(n_comm, t_det, errs):
    """(n_comm, n_err) margin change when detection moves by each error (clipped at t0)."""
    errs = np.asarray(errs, float)
    shift = np.maximum(t_det + errs, 0.0) - t_det
    return np.tile(-shift, (n_comm, 1))


def dm_forecast(L, errs):
    """L: array of nominal leave-by (None already mapped to 0). Leave-by moved by each error, clipped at 0."""
    L = np.asarray(L, float)[:, None]
    errs = np.asarray(errs, float)[None, :]
    return np.maximum(L + errs, 0.0) - L


def dm_blocking(L, L_alt):
    L = np.asarray(L, float)
    L_alt = np.asarray(L_alt, float)
    return (L_alt - L)[:, None]


def dm_departure(n_comm, errs):
    errs = np.asarray(errs, float)
    return np.tile(-errs, (n_comm, 1))


def budget(dms):
    """dms: {layer: (n_comm, n_err) array}. Returns per-layer mean squared change, RMS (min), mean |change| (min),
    share of the summed mean squared change, and share of the summed mean |change|."""
    ms = {k: float(np.mean(v ** 2)) for k, v in dms.items()}
    ma = {k: float(np.mean(np.abs(v))) for k, v in dms.items()}
    tot, tota = sum(ms.values()), sum(ma.values())
    out = {}
    for k in dms:
        out[k] = {"ms_s2": ms[k], "rms_min": math.sqrt(ms[k]) / 60.0, "mean_abs_min": ma[k] / 60.0,
                  "share_ms": ms[k] / tot if tot > 0 else float("nan"),
                  "share_abs": ma[k] / tota if tota > 0 else float("nan")}
    return out


def top_layer(b, key="share_ms"):
    return max(b, key=lambda k: b[k][key])


def boot_shares(dms, n=BOOT_N, seed=BOOT_SEED):
    """Community bootstrap of the mean-squared shares (error sample sets held fixed). Returns {layer: (lo, hi)} 95%
    intervals and the share of draws in which each layer is the top layer."""
    rows = {k: np.mean(v ** 2, axis=1) for k, v in dms.items()}
    nc = len(next(iter(rows.values())))
    rng = np.random.default_rng(seed)
    keys = list(rows)
    M = np.stack([rows[k] for k in keys], 1)            # (nc, layers)
    draws = np.empty((n, len(keys)))
    for i in range(n):
        idx = rng.integers(0, nc, nc)
        draws[i] = M[idx].mean(0)
    sh = draws / draws.sum(1, keepdims=True)
    top = np.argmax(sh, 1)
    ci = {k: (float(np.percentile(sh[:, j], 2.5)), float(np.percentile(sh[:, j], 97.5))) for j, k in enumerate(keys)}
    topshare = {k: float(np.mean(top == j)) for j, k in enumerate(keys)}
    return ci, topshare


def pass_mark(tops):
    """tops: {fire: top layer or None}. PASS if Camp, Palisades and Eaton share the top layer; NOT RUN if any of the
    three is missing; FAIL otherwise (PROTOCOL 6)."""
    need = ["camp_2018", "palisades_2025", "eaton_2025"]
    if any(tops.get(f) is None for f in need):
        return "NOT RUN"
    return "PASS" if len({tops[f] for f in need}) == 1 else "FAIL"


# ------------------------------------------------------------------------------------------- blocking rule
def neighbour_close(close, width, cells=None):
    """Stated alternative blocking rule: a cell is blocked from the earliest arrival time in its own 375 m cell or
    any of its 8 neighbours (only cells that carry a time count as sources). `cells` restricts the output keys
    (default: every source cell and its neighbours)."""
    out = {}
    for c, t in close.items():
        r, q = divmod(int(c), width)
        for dr in (-1, 0, 1):
            for dq in (-1, 0, 1):
                qq = q + dq
                if qq < 0 or qq >= width or r + dr < 0:
                    continue
                n = (r + dr) * width + qq
                if n not in out or t < out[n]:
                    out[n] = t
    if cells is not None:
        cs = set(int(x) for x in cells)
        out = {c: t for c, t in out.items() if c in cs}
    return out


# ------------------------------------------------------------------------------------------- error sources
def detection_errors(scored_fire, path=F1DA_RESULTS):
    """F1-Da GOES check (C2): simulated (10 min scan) minus observed GOES first detection, seconds, on the fires
    F1-Da counted, excluding the scored fire."""
    j = json.loads(Path(path).read_text())
    out = {}
    for f, r in j["C2"]["per_fire"].items():
        if r.get("counted") and f != scored_fire:
            out[f] = float(r["diff10_s"])
    if scored_fire in out:
        raise LeakageError("scored fire in detection error source")
    return out


def observed_goes_s(fire, path=F1DA_RESULTS):
    j = json.loads(Path(path).read_text())
    return float(j["C2"]["per_fire"][fire]["obs_s"])


def forecast_errors(scored_fire, forecast="wind10", ref="U", path=FA_PAIRS):
    """F-a pairs: signed leave-by error (forecast acted-on leave-by minus reference), seconds, on fires other than
    the scored fire. Uses F-a's own capped definitions: over_min - lost_min."""
    out, fires = [], set()
    with open(path) as fh:
        for r in csv.DictReader(fh):
            if r["forecast"] != forecast or r["ref"] != ref:
                continue
            if r["fire"] == scored_fire:
                continue
            out.append((float(r["over_min"]) - float(r["lost_min"])) * 60.0)
            fires.add(r["fire"])
    if scored_fire in fires:
        raise LeakageError("scored fire in forecast error source")
    return np.array(out), sorted(fires)


def departure_errors(d0_min=D0_MIN, sweep=EA_SWEEP_MIN):
    return np.array([(d - d0_min) * 60.0 for d in sweep])


def ea_sweep_from_header(path=EA_ORDERBY):
    """Delay values present in E-a's output header (orderby_lo_s_d<k>); falls back to the stated sweep."""
    p = Path(path)
    if not p.exists():
        return None
    with open(p) as fh:
        hdr = next(csv.reader(fh))
    ds = sorted({int(h.split("_d")[-1]) for h in hdr if h.startswith("orderby_lo_s_d")})
    return ds or None
