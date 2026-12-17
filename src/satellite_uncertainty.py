"""Satellite Arrival-Time Uncertainty & Split-Conformal Safety Buffer (Phase B).

Additive module for Experiment 6 Phase B (frozen protocol:
`results_exp6/PROTOCOL_EXP6_REVIEW_SOLVER.md`). Computes:
  1. Paired early-arrival residuals r_i = T_hat_sat(e_i) - T_ground(e_i)
     (r_i > 0 means satellite arrival was optimistically late).
  2. Decomposition against the theoretical interval-censoring bound:
       B_censor = Delta_t_lag + r_pix / R_eff
     with r_pix = 375 / sqrt(2) m for VIIRS (and matched pixel half-diagonal
     for MODIS 1000 m and geostationary GOES/AHI 2000 m).
  3. Exact finite-sample split-conformal one-sided safety buffer q_{1-alpha}
     with zero leakage (using exact rational arithmetic for rank ceil((n+1)*(1-alpha))).
  4. Theorem 1 (1-Lipschitz leave-by propagation) verification on DynamicGraph
     for both exact static-duration one-way backward leave-by and P3 round-trip
     leave-by (`src/solvers.py`).
"""
from __future__ import annotations

import heapq
import math
import random
from dataclasses import dataclass
from fractions import Fraction
from typing import Any, Sequence

import numpy as np

from .data_loader import DWELL_SHELTER_S
from .fire_ensemble import wilson_ci95
from .model import INF_TIME, DynamicGraph, RoundTripTask
from .solvers import eval_round_trip_all_villages

VIIRS_PIXEL_M: float = 375.0
MODIS_PIXEL_M: float = 1000.0
GEO_PIXEL_M: float = 2000.0

VIIRS_R_PIX_M: float = VIIRS_PIXEL_M / math.sqrt(2.0)
MODIS_R_PIX_M: float = MODIS_PIXEL_M / math.sqrt(2.0)
GEO_R_PIX_M: float = GEO_PIXEL_M / math.sqrt(2.0)


def pixel_half_diagonal_m(pixel_size_m: float) -> float:
    """Circumradius (center-to-corner distance) of a square satellite pixel: s / sqrt(2)."""
    s = float(pixel_size_m)
    if s < 0.0 or not math.isfinite(s):
        raise ValueError(f"pixel_size_m must be finite and >= 0, got {pixel_size_m!r}")
    return float(s / math.sqrt(2.0))


@dataclass(frozen=True)
class PairedArrivalResidual:
    event_id: str
    fire_id: str
    event_kind: str
    t_ground_s: float
    t_sat_s: float | None
    residual_s: float | None
    matched_sensor: str | None
    matched_radius_m: float | None
    r_pix_m: float | None
    wind_mps: float
    r_eff_ms: float
    delta_t_lag_s: float | None
    pixel_term_s: float | None
    viirs_pixel_term_s: float
    censoring_bound_s: float | None
    excess_over_bound_s: float | None
    is_right_censored: bool


def compute_overpass_clusters(
    det_times_s: np.ndarray,
    *,
    cluster_tol_s: float = 900.0,
    ignition_t_s: float | None = None,
) -> tuple[np.ndarray, np.ndarray]:
    """Group detection timestamps into chronological overpass clusters separated by > `cluster_tol_s`.

    Returns `(cluster_t_s, preceding_gap_s)` where `cluster_t_s[j]` is the earliest timestamp
    in cluster `j`, `preceding_gap_s[0] = cluster_t_s[0] - ignition_t_s` (or `nan` if
    `ignition_t_s is None` or negative), and `preceding_gap_s[j] = cluster_t_s[j] - cluster_t_s[j-1]`.
    """
    arr = np.asarray(det_times_s, dtype=float)
    if arr.size == 0:
        return np.zeros((0,), dtype=float), np.zeros((0,), dtype=float)
    st = np.sort(np.unique(arr))
    reps: list[float] = [float(st[0])]
    last = float(st[0])
    for tv in st[1:]:
        tf = float(tv)
        if tf - last > cluster_tol_s:
            reps.append(tf)
        last = tf
    rep_arr = np.array(reps, dtype=float)
    gaps = np.full(rep_arr.shape, math.nan, dtype=float)
    if ignition_t_s is not None:
        gaps[0] = max(0.0, float(rep_arr[0] - ignition_t_s))
    if rep_arr.size > 1:
        gaps[1:] = np.diff(rep_arr)
    return rep_arr, gaps


def lookup_preceding_gap_s(
    t_sat_s: float,
    cluster_t_s: np.ndarray,
    preceding_gap_s: np.ndarray,
) -> float | None:
    """Return the preceding overpass interval `Delta_t_lag` (s) for detection timestamp `t_sat_s`."""
    if cluster_t_s.size == 0:
        return None
    idx = int(np.searchsorted(cluster_t_s, float(t_sat_s), side="right")) - 1
    idx = max(0, min(int(cluster_t_s.size) - 1, idx))
    val = float(preceding_gap_s[idx])
    return val if math.isfinite(val) else None


def split_conformal_quantile(
    cal_scores: Sequence[float],
    alpha: float,
) -> tuple[float, int, int, bool]:
    """Exact finite-sample split-conformal upper quantile at miscoverage level `alpha`.

    Given n calibration nonconformity scores sorted ascending r_(1) <= ... <= r_(n):
      k = ceil((n + 1) * (1 - alpha))   (computed via exact rational arithmetic)
      q = r_(k) if k <= n else +inf     (+inf triggers mandatory human review).

    Returns `(q_raw, rank_k, n_cal, needs_human_review)`.
    Does NOT mutate `cal_scores`.
    """
    if not (0.0 < float(alpha) < 1.0):
        raise ValueError(f"alpha must lie strictly in (0, 1), got {alpha!r}")
    scores = [float(x) for x in cal_scores]
    if any(math.isnan(x) for x in scores):
        raise ValueError("cal_scores must not contain NaN")
    n = len(scores)
    one_minus_a = Fraction(1) - Fraction(str(float(alpha)))
    k_frac = (n + 1) * one_minus_a
    # Exact ceiling of a positive rational p/q: (p + q - 1) // q
    k = (k_frac.numerator + k_frac.denominator - 1) // k_frac.denominator
    if k < 1:
        k = 1
    if n == 0 or k > n:
        return math.inf, int(k), int(n), True
    ordered = sorted(scores)
    q = float(ordered[k - 1])
    return q, int(k), int(n), (not math.isfinite(q))


def nonnegative_safety_buffer(q_raw: float) -> float:
    """Clamp split-conformal quantile below at 0 so blocking times never shift later."""
    if math.isnan(q_raw):
        raise ValueError("q_raw cannot be NaN")
    if math.isinf(q_raw) and q_raw > 0.0:
        return math.inf
    return max(0.0, float(q_raw))


def chronological_split(
    records: Sequence[PairedArrivalResidual],
    frac_cal: float = 0.5,
) -> tuple[list[PairedArrivalResidual], list[PairedArrivalResidual]]:
    """Strictly chronological split ordered solely by `(t_ground_s, event_id)`.

    Never inspects `t_sat_s`, `residual_s`, or any test-set outcome.
    """
    if not (0.0 < frac_cal < 1.0):
        raise ValueError(f"frac_cal must lie in (0, 1), got {frac_cal!r}")
    ordered = sorted(records, key=lambda r: (r.t_ground_s, r.event_id))
    n_cal = int(math.floor(len(ordered) * frac_cal))
    return ordered[:n_cal], ordered[n_cal:]


def evaluate_split_conformal(
    cal_records: Sequence[PairedArrivalResidual],
    test_records: Sequence[PairedArrivalResidual],
    *,
    alphas: tuple[float, ...] = (0.10, 0.05),
    label: str = "",
    include_right_censored_as_inf: bool = False,
) -> dict[str, Any]:
    """Calibrate split-conformal buffers strictly on `cal_records` and evaluate on `test_records`."""
    cal_matched = [r for r in cal_records if not r.is_right_censored and r.residual_s is not None]
    test_matched = [r for r in test_records if not r.is_right_censored and r.residual_s is not None]
    n_cal_cens = len(cal_records) - len(cal_matched)
    n_test_cens = len(test_records) - len(test_matched)

    if include_right_censored_as_inf:
        cal_scores = [r.residual_s if (not r.is_right_censored and r.residual_s is not None) else math.inf for r in cal_records]
        test_eval = [(r.event_id, r.residual_s if (not r.is_right_censored and r.residual_s is not None) else math.inf) for r in test_records]
    else:
        cal_scores = [float(r.residual_s) for r in cal_matched]  # type: ignore[arg-type]
        test_eval = [(r.event_id, float(r.residual_s)) for r in test_matched]  # type: ignore[arg-type]

    n_test = len(test_eval)
    n_raw_fs = sum(1 for _, rv in test_eval if rv > 0.0)
    by_alpha: dict[str, Any] = {}

    for a in alphas:
        q_raw, rank_k, n_cal, hr_flag = split_conformal_quantile(cal_scores, a)
        q_buf = nonnegative_safety_buffer(q_raw)
        covered = sum(1 for _, rv in test_eval if rv <= q_buf)
        exceed_ids = [eid for eid, rv in test_eval if rv > q_buf]
        n_buf_fs = len(exceed_ids)
        cov_rate, ci_lo, ci_hi = wilson_ci95(covered, n_test)
        fs_elim = (1.0 - (n_buf_fs / float(n_raw_fs))) if n_raw_fs > 0 else None
        by_alpha[f"{a:.2f}"] = {
            "alpha": float(a),
            "nominal_coverage": round(1.0 - float(a), 4),
            "n_cal": n_cal,
            "rank_k": rank_k,
            "q_raw_s": round(q_raw, 2) if math.isfinite(q_raw) else None,
            "q_raw_min": round(q_raw / 60.0, 2) if math.isfinite(q_raw) else None,
            "q_raw_is_inf": bool(math.isinf(q_raw) and q_raw > 0.0),
            "q_buf_s": round(q_buf, 2) if math.isfinite(q_buf) else None,
            "q_buf_min": round(q_buf / 60.0, 2) if math.isfinite(q_buf) else None,
            "n_test": n_test,
            "n_covered": covered,
            "empirical_coverage": round(cov_rate, 4) if n_test > 0 else None,
            "wilson_ci95": [round(ci_lo, 4), round(ci_hi, 4)] if n_test > 0 else None,
            "n_raw_false_safe": n_raw_fs,
            "raw_false_safe_rate": round(n_raw_fs / n_test, 4) if n_test > 0 else None,
            "n_buf_false_safe": n_buf_fs,
            "buf_false_safe_rate": round(n_buf_fs / n_test, 4) if n_test > 0 else None,
            "false_safe_eliminated_frac": round(fs_elim, 4) if fs_elim is not None else None,
            "human_review_from_quantile_inf": hr_flag,
            "n_exceedances": len(exceed_ids),
            "exceedance_event_ids": exceed_ids[:25],
        }

    return {
        "label": label,
        "include_right_censored_as_inf": include_right_censored_as_inf,
        "n_cal_total": len(cal_records),
        "n_cal_matched": len(cal_matched),
        "n_cal_right_censored": n_cal_cens,
        "n_test_total": len(test_records),
        "n_test_matched": len(test_matched),
        "n_test_right_censored": n_test_cens,
        "by_alpha": by_alpha,
    }


def _clone_graph_permanent_blocks(
    template: DynamicGraph,
    b_arr: list[int],
    v_arr: list[int],
) -> DynamicGraph:
    """Build a new DynamicGraph with permanent edge/node blocking arrays and consistent W/A/AN."""
    horizon = template.H
    n_edges = template.n_edges
    n_nodes = template.n_nodes
    new_b = [[(tb, horizon)] if tb <= horizon else [] for tb in b_arr]
    new_v = [[(tv, horizon)] if tv <= horizon else [] for tv in v_arr]
    new_w = [[(max(0, tv - 1), horizon)] if tv <= horizon else [] for tv in v_arr]
    new_a: list[list[tuple[int, int]]] = [[] for _ in range(n_edges)]
    for e in range(n_edges):
        if not template.A[e]:
            continue
        hd = template.head[e]
        hi = min(horizon - DWELL_SHELTER_S, template.A[e][-1][1])
        vh = v_arr[hd]
        if vh <= horizon:
            hi = min(hi, max(vh - DWELL_SHELTER_S, 0) - 1)
        if hi >= 0:
            new_a[e] = [(0, hi)]
    new_an: dict[int, list[tuple[int, int]]] = {}
    for u, ivs in template.AN.items():
        if not ivs:
            continue
        hi = min(horizon - DWELL_SHELTER_S, ivs[-1][1])
        vu = v_arr[u]
        if vu <= horizon:
            hi = min(hi, max(vu - DWELL_SHELTER_S, 0) - 1)
        if hi >= 0:
            new_an[u] = [(0, hi)]

    g = DynamicGraph.__new__(DynamicGraph)
    g.H = horizon
    g.n_nodes = n_nodes
    g.tail = template.tail
    g.head = template.head
    g.D = list(template.D)
    g.waitable = template.waitable
    g.forbidden = template.forbidden
    g.B = new_b
    g.W = new_w
    g.VBlock = new_v
    g.A = new_a
    g.AN = new_an
    g.length_m = template.length_m
    g.reverse_edge = template.reverse_edge
    g.corridor_of_edge = template.corridor_of_edge
    g.corridors = template.corridors
    g.node_xy = template.node_xy
    g.edge_names = template.edge_names
    g.edge_classes = template.edge_classes
    g.source_ways = template.source_ways
    g.out = template.out
    g.inc = template.inc
    g.pred_edges = template.pred_edges
    g.succ_edges = template.succ_edges
    return g


def shift_graph_blocks_earlier(g: DynamicGraph, shift_s: float) -> DynamicGraph:
    """Shift all finite permanent edge and node blocking times earlier by `shift_s >= 0` (clamped at 0)."""
    if math.isnan(shift_s) or shift_s < 0.0:
        raise ValueError(f"shift_s must be >= 0, got {shift_s!r}")
    horizon = g.H
    if math.isinf(shift_s):
        q_int = horizon + 1
    else:
        q_int = int(math.ceil(shift_s))
    b_arr = [
        max(0, int(g.B[e][0][0]) - q_int) if g.B[e] else INF_TIME
        for e in range(g.n_edges)
    ]
    v_arr = [
        max(0, int(g.VBlock[u][0][0]) - q_int) if g.VBlock[u] else INF_TIME
        for u in range(g.n_nodes)
    ]
    return _clone_graph_permanent_blocks(g, b_arr, v_arr)


def compute_oneway_latest_departure(g: DynamicGraph) -> dict[int, int | None]:
    """Exact latest feasible one-way evacuation departure time t*(u) for every node u
    on a static-duration, permanent-blocking DynamicGraph (respecting forbidden turns,
    entry-time edge blocking B, endpoint node blocking VBlock, and shelter acceptance A/AN).

    Because every constraint is prefix-closed [0, hi] and D is static, if a path departing
    at L is valid, departing at any 0 <= t <= L is also valid without waiting. Hence backward
    max-heap Dijkstra computes exact t*(u) in O((E + |turns|) log E).
    """
    horizon = g.H
    n_edges = g.n_edges
    n_nodes = g.n_nodes
    b_on = [int(g.B[e][0][0]) if g.B[e] else INF_TIME for e in range(n_edges)]
    v_on = [int(g.VBlock[u][0][0]) if g.VBlock[u] else INF_TIME for u in range(n_nodes)]

    # Per-edge intrinsic upper bound on entry time
    edge_cap = [0] * n_edges
    for e in range(n_edges):
        d = int(g.D[e])
        u = g.tail[e]
        v = g.head[e]
        cap = horizon - d
        if b_on[e] <= horizon:
            cap = min(cap, b_on[e] - 1)
        if v_on[u] <= horizon:
            cap = min(cap, v_on[u] - 1)
        if v_on[v] <= horizon:
            cap = min(cap, v_on[v] - 1 - d)
        edge_cap[e] = cap

    best_e = [-1] * n_edges
    pq: list[tuple[int, int]] = []
    for e in range(n_edges):
        if g.A[e]:
            hi_a = int(g.A[e][-1][1])
            cand = min(edge_cap[e], hi_a - int(g.D[e]))
            if cand >= 0:
                best_e[e] = cand
                heapq.heappush(pq, (-cand, e))

    while pq:
        neg_t, j = heapq.heappop(pq)
        tj = -neg_t
        if tj != best_e[j]:
            continue
        for i in g.pred_edges[j]:
            cand = min(edge_cap[i], tj - int(g.D[i]))
            if cand > best_e[i]:
                best_e[i] = cand
                heapq.heappush(pq, (-cand, i))

    res: dict[int, int | None] = {}
    for u in range(n_nodes):
        val = -1
        an_ivs = g.AN.get(u)
        if an_ivs:
            val = max(val, int(an_ivs[-1][1]))
        for e in g.out[u]:
            if best_e[e] > val:
                val = best_e[e]
        res[u] = val if val >= 0 else None
    return res


def verify_theorem1_lipschitz(
    g_hat: DynamicGraph,
    task: RoundTripTask,
    q_s: float,
    *,
    n_random_trials: int = 3,
    rng_seed: int = 20261217,
) -> dict[str, Any]:
    """Verify Theorem 1 (1-Lipschitz leave-by propagation) on `g_hat` for buffer `q_s >= 0`.

    Checks on all villages in `task.villages`:
      1. One-way 1-Lipschitz: t*_buf(v) >= t*_hat(v) - ceil(q_s) whenever t*_hat(v) >= ceil(q_s).
      2. Bounded perturbation trials (r_e, r_u <= q_s, including tight worst-case r = q_s):
         - One-way: t*_true(v) >= t*_buf(v) and (if t*_hat(v) >= ceil(q_s)) t*_true(v) >= t*_hat(v) - ceil(q_s).
         - Round-trip (`eval_round_trip_all_villages`): t*_rt_true(v) >= t*_rt_buf(v) whenever buffered round-trip exists.
    Also reports median round-trip and one-way leave-by shifts (minutes) under `q_s`.
    """
    villages = list(task.villages)
    if math.isinf(q_s) and q_s > 0.0:
        return {
            "q_s": None,
            "q_min": None,
            "q_is_inf": True,
            "n_villages": len(villages),
            "oneway_lipschitz_violations": 0,
            "oneway_dominance_violations": 0,
            "roundtrip_dominance_violations": 0,
            "total_violations": 0,
            "note": "Infinite safety buffer triggers mandatory human review (vacuously conservative).",
        }

    q_int = int(math.ceil(max(0.0, float(q_s))))
    g_buf = shift_graph_blocks_earlier(g_hat, float(q_int))

    ow_hat = compute_oneway_latest_departure(g_hat)
    ow_buf = compute_oneway_latest_departure(g_buf)
    rt_hat = eval_round_trip_all_villages(g_hat, task)
    rt_buf = eval_round_trip_all_villages(g_buf, task)

    def _latest(ivs: list[tuple[int, int]] | None) -> int | None:
        return int(ivs[-1][1]) if ivs else None

    ow_lip_viol = 0
    ow_lip_checked = 0
    ow_shifts_s: list[int] = []
    ow_hat_feas = 0
    ow_buf_feas = 0
    for v in villages:
        th = ow_hat.get(v)
        tb = ow_buf.get(v)
        if th is not None:
            ow_hat_feas += 1
        if tb is not None:
            ow_buf_feas += 1
        if th is not None and tb is not None:
            ow_shifts_s.append(th - tb)
        if th is not None and th >= q_int:
            ow_lip_checked += 1
            if tb is None or tb < th - q_int:
                ow_lip_viol += 1

    rt_shifts_s: list[int] = []
    rt_hat_feas = 0
    rt_buf_feas = 0
    for v in villages:
        th = _latest(rt_hat.get(v))
        tb = _latest(rt_buf.get(v))
        if th is not None:
            rt_hat_feas += 1
        if tb is not None:
            rt_buf_feas += 1
        if th is not None and tb is not None:
            rt_shifts_s.append(th - tb)

    # Random + worst-case bounded perturbations satisfying B_true >= B_hat - q_int
    rng = random.Random(rng_seed)
    b_hat = [int(g_hat.B[e][0][0]) if g_hat.B[e] else INF_TIME for e in range(g_hat.n_edges)]
    v_hat = [int(g_hat.VBlock[u][0][0]) if g_hat.VBlock[u] else INF_TIME for u in range(g_hat.n_nodes)]
    ow_dom_viol = 0
    rt_dom_viol = 0
    trial_graphs = [g_buf]
    for _ in range(n_random_trials):
        bt = [
            max(0, bh - rng.randint(-q_int // 2, q_int)) if bh <= g_hat.H else INF_TIME
            for bh in b_hat
        ]
        vt = [
            max(0, vh - rng.randint(-q_int // 2, q_int)) if vh <= g_hat.H else INF_TIME
            for vh in v_hat
        ]
        bt = [x if x <= g_hat.H else INF_TIME for x in bt]
        vt = [x if x <= g_hat.H else INF_TIME for x in vt]
        trial_graphs.append(_clone_graph_permanent_blocks(g_hat, bt, vt))

    for g_tr in trial_graphs:
        ow_tr = compute_oneway_latest_departure(g_tr)
        rt_tr = eval_round_trip_all_villages(g_tr, task)
        for v in villages:
            tb = ow_buf.get(v)
            tt = ow_tr.get(v)
            if tb is not None and (tt is None or tt < tb):
                ow_dom_viol += 1
            th = ow_hat.get(v)
            if th is not None and th >= q_int and (tt is None or tt < th - q_int):
                ow_lip_viol += 1
            rtb = _latest(rt_buf.get(v))
            rtt = _latest(rt_tr.get(v))
            if rtb is not None and (rtt is None or rtt < rtb):
                rt_dom_viol += 1

    ow_pos_shifts = [s for s in ow_shifts_s if s > 0]
    rt_pos_shifts = [s for s in rt_shifts_s if s > 0]
    return {
        "q_s": q_int,
        "q_min": round(q_int / 60.0, 2),
        "q_is_inf": False,
        "n_villages": len(villages),
        "n_trials_incl_worst_case": len(trial_graphs),
        "oneway_hat_feasible": ow_hat_feas,
        "oneway_buf_feasible": ow_buf_feas,
        "oneway_newly_infeasible": ow_hat_feas - ow_buf_feas,
        "oneway_lipschitz_checked": ow_lip_checked,
        "oneway_lipschitz_violations": ow_lip_viol,
        "oneway_dominance_violations": ow_dom_viol,
        "oneway_median_shift_min": round(float(np.median(ow_shifts_s)) / 60.0, 2) if ow_shifts_s else None,
        "oneway_n_shifted_pos": len(ow_pos_shifts),
        "oneway_shifted_median_min": round(float(np.median(ow_pos_shifts)) / 60.0, 2) if ow_pos_shifts else None,
        "roundtrip_hat_feasible": rt_hat_feas,
        "roundtrip_buf_feasible": rt_buf_feas,
        "roundtrip_newly_infeasible": rt_hat_feas - rt_buf_feas,
        "roundtrip_dominance_violations": rt_dom_viol,
        "roundtrip_median_shift_min": round(float(np.median(rt_shifts_s)) / 60.0, 2) if rt_shifts_s else None,
        "roundtrip_n_shifted_pos": len(rt_pos_shifts),
        "roundtrip_shifted_median_min": round(float(np.median(rt_pos_shifts)) / 60.0, 2) if rt_pos_shifts else None,
        "total_violations": ow_lip_viol + ow_dom_viol + rt_dom_viol,
    }


__all__ = [
    "GEO_PIXEL_M",
    "GEO_R_PIX_M",
    "MODIS_PIXEL_M",
    "MODIS_R_PIX_M",
    "VIIRS_PIXEL_M",
    "VIIRS_R_PIX_M",
    "PairedArrivalResidual",
    "chronological_split",
    "compute_oneway_latest_departure",
    "compute_overpass_clusters",
    "evaluate_split_conformal",
    "lookup_preceding_gap_s",
    "nonnegative_safety_buffer",
    "pixel_half_diagonal_m",
    "shift_graph_blocks_earlier",
    "split_conformal_quantile",
    "verify_theorem1_lipschitz",
]
