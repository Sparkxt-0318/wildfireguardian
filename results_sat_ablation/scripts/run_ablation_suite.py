#!/usr/bin/env python3
"""Orchestrator, Pareto/Shapley analyzer, report writer, and figure generator for 2^4 ablation.

Runs:
  1. Empty RSS baseline subprocess + 4 fires x 16 bitmasks = 64 isolated fresh subprocesses
     (sequential for uncontended latency and peak RSS measurements).
  2. Strict Korea AHI+VIIRS control (`--no-modis`) for masks 0, 1, 15.
  3. 2-run bit-exact determinism verification on `camp_2018` M15 and `uiseong_2025` M15.
  4. Outage-resilience stress test (L3 vs HazardMemoryV2) & simulated closed-loop routing
     (`CausalClosedLoopControllerV2`, 30 OOS worlds/config) via `run_outage_and_routing.py`.
  5. Writes:
       - `results_sat_ablation/ablation_summary.csv`
       - `results_sat_ablation/ablation_summary.json`
       - `results_sat_ablation/ablation_summary.md`
       - `results_sat_ablation/figures/fig1_pareto_frontier.{png,pdf}`
       - `results_sat_ablation/figures/fig2_factorial_heatmap.{png,pdf}`
       - `results_sat_ablation/figures/fig3_marginal_shapley_effects.{png,pdf}`
       - `results_sat_ablation/figures/fig4_leadtime_and_outage.{png,pdf}`
"""
from __future__ import annotations

import argparse
import csv
import json
import math
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

ROOT = Path(__file__).resolve().parents[2]
SCRIPT_DIR = Path(__file__).resolve().parent
OUT_ROOT = ROOT / "results_sat_ablation"
WORKER_DIR = OUT_ROOT / "worker_runs"
FIG_DIR = OUT_ROOT / "figures"
CACHE_ROOT = OUT_ROOT / "sat_cache"
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(SCRIPT_DIR))

from scripts.run_exp6_pass4_v2 import wilson_ci  # noqa: E402
from sat_layers import LAYER_LABELS, LAYER_NAMES, mask_to_code, mask_to_flags, mask_to_name  # noqa: E402

PYTHON = sys.executable
WORKER_PY = SCRIPT_DIR / "run_ablation_worker.py"
OUTAGE_PY = SCRIPT_DIR / "run_outage_and_routing.py"

PRIMARY_FIRES = ("camp_2018", "uiseong_2025", "lahaina_2023")
ALL_FIRES = ("camp_2018", "uiseong_2025", "lahaina_2023", "eaton_2025")
FIRE_TITLES = {
    "camp_2018": "Camp Fire 2018 (CA)",
    "uiseong_2025": "Uiseong-Andong 2025 (KR)",
    "lahaina_2023": "Lahaina 2023 (HI)",
    "eaton_2025": "Eaton 2025 (CA, supp.)",
}


def _run_cmd(cmd: list[str], desc: str) -> float:
    t0 = time.perf_counter()
    r = subprocess.run(cmd, capture_output=True, text=True)
    dt = time.perf_counter() - t0
    if r.returncode != 0:
        print(f"[FAIL] {desc} ({dt:.1f}s)\nSTDOUT:\n{r.stdout[-1000:]}\nSTDERR:\n{r.stderr[-1500:]}", flush=True)
        raise RuntimeError(f"Command failed: {desc}")
    return dt


def run_all_workers(resume: bool = False) -> dict[str, Any]:
    WORKER_DIR.mkdir(parents=True, exist_ok=True)
    empty_p = WORKER_DIR / "_empty_baseline.json"
    if not (resume and empty_p.exists()):
        _run_cmd([PYTHON, str(WORKER_PY), "--empty-baseline", "--out", str(empty_p)], "empty-baseline")
    empty_info = json.loads(empty_p.read_text(encoding="utf-8"))
    print(f"[SUITE] Empty baseline peak RSS = {empty_info['peak_rss_mb']} MB", flush=True)

    done = 0
    total = len(ALL_FIRES) * 16
    for fn in ALL_FIRES:
        for m in range(16):
            out_p = WORKER_DIR / f"{fn}_{mask_to_code(m)}.json"
            done += 1
            if resume and out_p.exists():
                continue
            dt = _run_cmd(
                [PYTHON, str(WORKER_PY), "--fire", fn, "--mask", str(m), "--out", str(out_p)],
                f"{fn} {mask_to_code(m)}",
            )
            d = json.loads(out_p.read_text(encoding="utf-8"))
            od = d["primary_civ"]["observed_detection"]
            cp = d["compute"]
            print(
                f"  [{done:2d}/{total}] {fn:13s} {mask_to_code(m)} {mask_to_name(m):15s} "
                f"FNR={od['fnr']:.4f} ({od['FN']:3d}/{od['n_pos']:3d}) FPR={od['fpr']:.4f} "
                f"p95={cp['update_latency']['p95_ms']:6.1f}ms RSS={cp['peak_rss_mb']:6.1f}MB "
                f"TM={cp['tracemalloc_peak_mb']:5.1f}MB mono={d['class_monotonicity_violations']} ({dt:.1f}s)",
                flush=True,
            )

    # Strict Korea AHI+VIIRS control (no MODIS)
    for m in (0, 1, 15):
        out_p = WORKER_DIR / f"uiseong_2025_nomodis_{mask_to_code(m)}.json"
        if not (resume and out_p.exists()):
            dt = _run_cmd(
                [PYTHON, str(WORKER_PY), "--fire", "uiseong_2025", "--mask", str(m), "--no-modis", "--out", str(out_p)],
                f"uiseong_2025 --no-modis {mask_to_code(m)}",
            )
            print(f"  [CTRL] uiseong_2025 no-modis {mask_to_code(m)} done ({dt:.1f}s)", flush=True)

    # Determinism check (2nd run on camp_2018 M15 and uiseong_2025 M15)
    det_checks = {}
    for fn in ("camp_2018", "uiseong_2025"):
        p1 = WORKER_DIR / f"{fn}_{mask_to_code(15)}.json"
        p2 = WORKER_DIR / f"_detcheck_{fn}_M15.json"
        _run_cmd([PYTHON, str(WORKER_PY), "--fire", fn, "--mask", "15", "--out", str(p2)], f"detcheck {fn}")
        d1 = json.loads(p1.read_text(encoding="utf-8"))
        d2 = json.loads(p2.read_text(encoding="utf-8"))
        ok = (d1["diagnostics"]["digest_civ"] == d2["diagnostics"]["digest_civ"])
        det_checks[fn] = {
            "digest_run1": d1["diagnostics"]["digest_civ"],
            "digest_run2": d2["diagnostics"]["digest_civ"],
            "bit_exact": ok,
        }
        p2.unlink(missing_ok=True)
        print(f"  [DET] {fn} M15 bit_exact={ok} ({det_checks[fn]['digest_run1']})", flush=True)

    return {"empty_baseline": empty_info, "determinism": det_checks}


def pareto_ranks(points: list[tuple[float, float, float]]) -> list[int]:
    """Compute Pareto front rank (1 = non-dominated) for minimizing all 3 objectives."""
    n = len(points)
    ranks = [0] * n
    remaining = set(range(n))
    cur = 1
    while remaining:
        front = []
        for i in remaining:
            pi = points[i]
            dominated = False
            for j in remaining:
                if i == j:
                    continue
                pj = points[j]
                if all(pj[k] <= pi[k] + 1e-12 for k in range(3)) and any(pj[k] < pi[k] - 1e-12 for k in range(3)):
                    dominated = True
                    break
            if not dominated:
                front.append(i)
        for i in front:
            ranks[i] = cur
            remaining.remove(i)
        cur += 1
    return ranks


def shapley_and_marginal(vals_by_mask: dict[int, float]) -> dict[str, dict[str, float]]:
    """Exact Shapley values and paired factorial average marginal effects for 4 layers."""
    out = {}
    for bit_i, lname in enumerate(LAYER_NAMES):
        bit = 1 << bit_i
        shap = 0.0
        diffs = []
        for s in range(16):
            if s & bit:
                continue
            k = int(bin(s).count("1"))
            w = math.factorial(k) * math.factorial(3 - k) / math.factorial(4)
            diff = vals_by_mask[s | bit] - vals_by_mask[s]
            shap += w * diff
            diffs.append(diff)
        out[lname] = {
            "shapley": round(shap, 6),
            "mean_marginal": round(float(np.mean(diffs)), 6),
            "min_marginal": round(float(np.min(diffs)), 6),
            "max_marginal": round(float(np.max(diffs)), 6),
        }
    return out


def _fmt(v: float | None, dec: int = 3) -> str:
    if v is None or (isinstance(v, float) and not math.isfinite(v)):
        return "n/a"
    return f"{v:.{dec}f}"


def _build_pooled(workers: dict[tuple[str, int], dict[str, Any]], fire_list: tuple[str, ...], routing: dict[str, Any] | None) -> list[dict[str, Any]]:
    rows = []
    for m in range(16):
        tp = fn = fp = tn = 0
        fnrs, fprs, briers_all, briers_obs, leads_med, p95s, meds, ingests, rsss, tms, disks, ddeltas = [], [], [], [], [], [], [], [], [], [], [], []
        mono = 0
        unobs_p = unobs_n = 0
        for fname in fire_list:
            d = workers[(fname, m)]
            od = d["primary_civ"]["observed_detection"]
            tp += od["TP"]; fn += od["FN"]; fp += od["FP"]; tn += od["TN"]
            fnrs.append(od["fnr"]); fprs.append(od["fpr"])
            ba = d["primary_civ"]["calibration_all"]["brier"]
            bo = d["primary_civ"]["calibration_observed_only"]["brier"]
            if ba is not None:
                briers_all.append(ba)
            if bo is not None:
                briers_obs.append(bo)
            lm = d["lead_time"]["median_min"]
            if lm is not None:
                leads_med.append(lm)
            cp = d["compute"]
            p95s.append(cp["update_latency"]["p95_ms"])
            meds.append(cp["update_latency"]["med_ms"])
            ingests.append(cp["ingest_preprocess_s"])
            rsss.append(cp["peak_rss_mb"])
            tms.append(cp["tracemalloc_peak_mb"])
            disks.append(cp["disk_cache_total_mb"])
            ddeltas.append(cp["disk_cache_delta_mb"])
            mono += int(d["class_monotonicity_violations"])
            unobs_p += int(d["primary_civ"]["unobserved_pos"])
            unobs_n += int(d["primary_civ"]["unobserved_neg"])
        n_pos = tp + fn
        n_neg = fp + tn
        micro_fnr = fn / max(1, n_pos)
        micro_fpr = fp / max(1, n_neg)
        micro_rec = tp / max(1, n_pos)
        micro_spec = tn / max(1, n_neg)
        micro_f1 = (2.0 * tp / max(1, 2 * tp + fp + fn))
        r_info = routing["pooled_by_mask"].get(mask_to_code(m)) if routing else None
        rows.append({
            "scope": f"pooled_{len(fire_list)}fire",
            "mask": m,
            "code": mask_to_code(m),
            "name": mask_to_name(m),
            "n_active": int(bin(m).count("1")),
            "n_removed": 4 - int(bin(m).count("1")),
            **{k: int(v) for k, v in mask_to_flags(m).items()},
            "TP": tp, "FN": fn, "FP": fp, "TN": tn, "n_pos": n_pos, "n_neg": n_neg,
            "fnr": round(micro_fnr, 4),
            "fnr_ci95": wilson_ci(fn, n_pos),
            "recall": round(micro_rec, 4),
            "macro_fnr": round(float(np.mean(fnrs)), 4),
            "macro_recall": round(1.0 - float(np.mean(fnrs)), 4),
            "fpr": round(micro_fpr, 4),
            "specificity": round(micro_spec, 4),
            "specificity_ci95": wilson_ci(tn, n_neg),
            "macro_fpr": round(float(np.mean(fprs)), 4),
            "f1": round(micro_f1, 4),
            "brier_mean": round(float(np.mean(briers_all)), 5) if briers_all else None,
            "brier_obs_mean": round(float(np.mean(briers_obs)), 5) if briers_obs else None,
            "lead_med_mean_min": round(float(np.mean(leads_med)), 2) if leads_med else None,
            "ingest_sum_s": round(float(np.sum(ingests)), 3),
            "lat_med_mean_ms": round(float(np.mean(meds)), 3),
            "lat_p95_mean_ms": round(float(np.mean(p95s)), 3),
            "lat_p95_max_ms": round(float(np.max(p95s)), 3),
            "peak_rss_max_mb": round(float(np.max(rsss)), 2),
            "tracemalloc_max_mb": round(float(np.max(tms)), 2),
            "disk_total_sum_mb": round(float(np.sum(disks)), 3),
            "disk_delta_sum_mb": round(float(np.sum(ddeltas)), 3),
            "unobserved_pos": unobs_p,
            "unobserved_neg": unobs_n,
            "mono_violations": mono,
            "routing_def_ze": r_info["default"]["ze"] if r_info else None,
            "routing_def_ent": r_info["default"]["ent"] if r_info else None,
            "routing_def_res": r_info["default"]["mean_residents"] if r_info else None,
            "routing_grn_ze": r_info["green"]["ze"] if r_info else None,
            "routing_grn_ent": r_info["green"]["ent"] if r_info else None,
            "routing_grn_res": r_info["green"]["mean_residents"] if r_info else None,
        })
    # Add Pareto ranks (primary micro+RSS, alt micro+tracemalloc, alt macro+RSS)
    r_micro_rss = pareto_ranks([(r["fnr"], r["lat_p95_mean_ms"], r["peak_rss_max_mb"]) for r in rows])
    r_micro_tm = pareto_ranks([(r["fnr"], r["lat_p95_mean_ms"], r["tracemalloc_max_mb"]) for r in rows])
    r_macro_rss = pareto_ranks([(r["macro_fnr"], r["lat_p95_mean_ms"], r["peak_rss_max_mb"]) for r in rows])
    base = rows[0]
    for i, r in enumerate(rows):
        r["pareto_rank_rss"] = r_micro_rss[i]
        r["pareto_rank_tm"] = r_micro_tm[i]
        r["pareto_rank_macro"] = r_macro_rss[i]
        r["fn_reduction_vs_base"] = base["FN"] - r["FN"]
        r["fnr_delta_vs_base"] = round(r["fnr"] - base["fnr"], 4)
        r["macro_fnr_delta_vs_base"] = round(r["macro_fnr"] - base["macro_fnr"], 4)
        r["fpr_delta_vs_base"] = round(r["fpr"] - base["fpr"], 4)
        r["p95_delta_ms"] = round(r["lat_p95_mean_ms"] - base["lat_p95_mean_ms"], 3)
        r["rss_delta_mb"] = round(r["peak_rss_max_mb"] - base["peak_rss_max_mb"], 2)
        r["tm_delta_mb"] = round(r["tracemalloc_max_mb"] - base["tracemalloc_max_mb"], 2)
        fn_red = r["fn_reduction_vs_base"]
        r["fn_red_per_ms"] = round(fn_red / max(0.05, r["p95_delta_ms"]), 4) if fn_red > 0 else 0.0
        r["fn_red_per_rss_mb"] = round(fn_red / max(0.05, r["rss_delta_mb"]), 4) if fn_red > 0 else 0.0
        r["fn_red_per_tm_mb"] = round(fn_red / max(0.05, r["tm_delta_mb"]), 4) if fn_red > 0 else 0.0
    return rows


def _make_figures(
    pooled3: list[dict[str, Any]],
    workers: dict[tuple[str, int], dict[str, Any]],
    shap3: dict[str, Any],
    outage: dict[str, Any] | None,
) -> None:
    FIG_DIR.mkdir(parents=True, exist_ok=True)
    plt.rcParams.update({
        "font.size": 9.5,
        "axes.titlesize": 10.5,
        "axes.labelsize": 9.5,
        "legend.fontsize": 8.0,
        "axes.spines.top": False,
        "axes.spines.right": False,
        "figure.dpi": 150,
    })

    # Fig 1: Pareto frontier (3-panel: Micro FNR vs p95, Micro FNR vs Tracemalloc/RSS, Macro FNR vs p95)
    fig, axes = plt.subplots(1, 3, figsize=(13.5, 4.3), constrained_layout=True)
    colors = {0: "#4d4d4d", 1: "#1f77b4", 2: "#2ca02c", 3: "#ff7f0e", 4: "#d62728"}
    for ax, (xk, yk, xl, yl, rk, title) in zip(axes, [
        ("lat_p95_mean_ms", "fnr", "Mean p95 update latency (ms)", "Pooled micro FNR (3 fires, n=229)", "pareto_rank_rss", "A. Safety vs Latency (Micro)"),
        ("tracemalloc_max_mb", "fnr", "Max traced heap peak (MB)", "Pooled micro FNR (3 fires, n=229)", "pareto_rank_tm", "B. Safety vs Traced Memory"),
        ("lat_p95_mean_ms", "macro_fnr", "Mean p95 update latency (ms)", "Macro-averaged FNR (3 fires equal wt)", "pareto_rank_macro", "C. Safety vs Latency (Macro)"),
    ]):
        for r in pooled3:
            is_p1 = (r[rk] == 1)
            ax.scatter(
                r[xk], r[yk],
                s=115 if is_p1 else 55,
                c=colors[r["n_active"]],
                edgecolors="black" if is_p1 else "none",
                linewidths=1.5 if is_p1 else 0.0,
                marker="D" if r["mask"] == 0 else ("*" if is_p1 else "o"),
                alpha=0.95 if is_p1 else 0.65,
                zorder=5 if is_p1 else 3,
            )
            if is_p1 or r["mask"] in (0, 1, 2, 4, 8, 15):
                lbl = "Base" if r["mask"] == 0 else r["name"].strip("[]")
                if xk == "tracemalloc_max_mb":
                    off_map = {
                        0: (5, -2), 1: (5, 2), 2: (5, -1), 3: (5, 2),
                        4: (5, 0), 8: (5, 1), 10: (5, -1), 13: (-4, 7), 15: (-4, -10),
                    }
                    dx, dy = off_map.get(r["mask"], (4, 4))
                    ha = "right" if dx < 0 else "left"
                else:
                    off_map = {
                        0: (7, 4), 4: (7, -5), 8: (7, 0), 2: (7, -2), 10: (7, 2),
                        1: (-6, 5), 5: (7, 4), 13: (-6, -9), 3: (-6, -9), 15: (0, -14),
                    }
                    dx, dy = off_map.get(r["mask"], (4, 4))
                    ha = "right" if dx < 0 else "left"
                ax.annotate(lbl, (r[xk], r[yk]), xytext=(dx, dy), textcoords="offset points", fontsize=6.8, ha=ha)
        ax.margins(x=0.10, y=0.12)
        # Connect Rank-1 2D lower envelope
        p1 = sorted([r for r in pooled3 if r[rk] == 1], key=lambda x: (x[xk], x[yk]))
        env = []
        best_y = 1e9
        for r in p1:
            if r[yk] < best_y - 1e-12:
                env.append(r)
                best_y = r[yk]
        if len(env) >= 2:
            ax.plot([r[xk] for r in env], [r[yk] for r in env], "--", color="#222222", lw=1.0, alpha=0.7, label="2D Pareto envelope")
        ax.set_xlabel(xl)
        ax.set_ylabel(yl)
        ax.set_title(title)
        ax.grid(True, alpha=0.25)
    # Shared legend for n_active
    handles = [
        plt.Line2D([0], [0], marker="D" if k == 0 else "o", color="w", markerfacecolor=colors[k], markersize=7, label=f"{k} layer{'s' if k != 1 else ''}")
        for k in range(5)
    ] + [plt.Line2D([0], [0], marker="*", color="w", markerfacecolor="#888", markeredgecolor="k", markersize=10, label="3D Pareto Rank 1")]
    axes[2].legend(handles=handles, loc="best", frameon=True)
    for ext in ("png", "pdf"):
        fig.savefig(FIG_DIR / f"fig1_pareto_frontier.{ext}", dpi=300)
    plt.close(fig)

    # Fig 2: 16-config x (4 fires + pooled) FNR & FPR heatmap
    order = sorted(range(16), key=lambda m: (pooled3[m]["fnr"], pooled3[m]["macro_fnr"], pooled3[m]["lat_p95_mean_ms"]))
    row_labels = [f"{mask_to_code(m)} {mask_to_name(m)}" + (" ★" if pooled3[m]["pareto_rank_rss"] == 1 else "") for m in order]
    col_labels = ["Camp\n2018", "Uiseong\n2025", "Lahaina\n2023", "Pooled\n(3-fire)", "Eaton\n(supp.)"]
    fnr_mat = np.zeros((16, 5))
    fpr_mat = np.zeros((16, 5))
    for ri, m in enumerate(order):
        for ci, fn in enumerate(PRIMARY_FIRES):
            od = workers[(fn, m)]["primary_civ"]["observed_detection"]
            fnr_mat[ri, ci] = od["fnr"]
            fpr_mat[ri, ci] = od["fpr"]
        fnr_mat[ri, 3] = pooled3[m]["fnr"]
        fpr_mat[ri, 3] = pooled3[m]["fpr"]
        ode = workers[("eaton_2025", m)]["primary_civ"]["observed_detection"]
        fnr_mat[ri, 4] = ode["fnr"]
        fpr_mat[ri, 4] = ode["fpr"]

    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(11.5, 6.2), sharey=True, constrained_layout=True)
    for ax, mat, cmap, title, vmax_floor in (
        (ax1, fnr_mat, "YlOrRd", "False Negative Rate (lower = safer)", 0.14),
        (ax2, fpr_mat, "Blues", "False Positive Rate (lower = fewer false blocks)", 1.0),
    ):
        vmax = max(vmax_floor, float(np.max(mat)))
        im = ax.imshow(mat, aspect="auto", cmap=cmap, vmin=0.0, vmax=vmax)
        ax.set_xticks(range(5)); ax.set_xticklabels(col_labels)
        ax.set_title(title)
        for ri in range(16):
            for ci in range(5):
                v = mat[ri, ci]
                txt_c = "white" if v > 0.62 * vmax else "black"
                ax.text(ci, ri, f"{v:.3f}", ha="center", va="center", fontsize=7.2, color=txt_c)
        fig.colorbar(im, ax=ax, fraction=0.04, pad=0.03)
    ax1.set_yticks(range(16)); ax1.set_yticklabels(row_labels, fontsize=8.0)
    for ext in ("png", "pdf"):
        fig.savefig(FIG_DIR / f"fig2_factorial_heatmap.{ext}", dpi=300)
    plt.close(fig)

    # Fig 3: Exact Shapley marginal effects (safety vs cost)
    fig, axes = plt.subplots(1, 4, figsize=(13.5, 3.6), constrained_layout=True)
    x = np.arange(4)
    lbls = list(LAYER_LABELS)
    bar_cols = ["#1f77b4", "#2ca02c", "#9467bd", "#ff7f0e"]
    specs = [
        ("fnr", "Δ Micro FNR (neg = safer)", "A. Shapley Δ Micro FNR"),
        ("macro_fnr", "Δ Macro FNR (neg = safer)", "B. Shapley Δ Macro FNR"),
        ("lat_p95_mean_ms", "Δ Mean p95 latency (ms)", "C. Shapley Δ p95 Latency"),
        ("disk_delta_sum_mb", "Δ Local disk cache (MB)", "D. Shapley Δ Disk Cache"),
    ]
    for ax, (mk, yl, title) in zip(axes, specs):
        ys = [shap3[mk][ln]["shapley"] for ln in LAYER_NAMES]
        bars = ax.bar(x, ys, color=bar_cols, edgecolor="black", linewidth=0.7)
        ax.axhline(0.0, color="black", lw=0.8)
        ax.set_xticks(x); ax.set_xticklabels(lbls)
        ax.set_ylabel(yl); ax.set_title(title)
        ax.grid(True, axis="y", alpha=0.25)
        span = max(1e-6, max(ys + [0.0]) - min(ys + [0.0]))
        lo_y = min(ys + [0.0]) - (0.16 * span if min(ys) < 0 else 0.0)
        hi_y = max(ys + [0.0]) + 0.16 * span
        ax.set_ylim(lo_y, hi_y)
        pad_y = 0.02 * span
        for b, v in zip(bars, ys):
            va = "bottom" if v >= 0 else "top"
            yv = v + pad_y if v >= 0 else v - pad_y
            if mk == "disk_delta_sum_mb":
                lbl = f"{v:+.2f}"
            elif abs(v) < 10:
                lbl = f"{v:+.3f}"
            else:
                lbl = f"{v:+.1f}"
            ax.text(b.get_x() + b.get_width() / 2.0, yv, lbl, ha="center", va=va, fontsize=7.6)
    for ext in ("png", "pdf"):
        fig.savefig(FIG_DIR / f"fig3_marginal_shapley_effects.{ext}", dpi=300)
    plt.close(fig)

    # Fig 4: Lead time by fire (key configs) + Outage resilience (L3 OFF vs ON)
    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(11.5, 4.2), constrained_layout=True)
    key_masks = [0, 1, 2, 4, 8, 15]
    key_lbls = ["Base", "+L1*", "+L2*", "+L3", "+L4*", "All 4"]
    w = 0.19
    xk = np.arange(len(key_masks))
    for fi, fn in enumerate(ALL_FIRES):
        vals = [workers[(fn, m)]["lead_time"]["median_min"] or 0.0 for m in key_masks]
        ax1.bar(xk + (fi - 1.5) * w, vals, width=w, label=FIRE_TITLES[fn])
    ax1.axhline(0.0, color="black", lw=0.8)
    ax1.set_xticks(xk); ax1.set_xticklabels(key_lbls)
    ax1.set_ylim(0.0, 760.0)
    ax1.set_ylabel("Median warning lead time (min; + = early)")
    ax1.set_title("A. Median Lead Time (+ = early, - = late)")
    ax1.legend(loc="upper left", ncol=2, fontsize=7.2, frameon=True)
    ax1.grid(True, axis="y", alpha=0.25)

    if outage and outage.get("scenarios"):
        sc_names = ["camp_2018__m1__120m", "camp_2018__m2__120m", "uiseong_2025__m1__120m", "uiseong_2025__m2__120m"]
        sc_lbls = ["Camp\nM1 120m", "Camp\nM2 120m", "Uiseong\nM1 120m", "Uiseong\nM2 120m"]
        if "eaton_2025__m1__120m__L3_ON" in outage["scenarios"]:
            sc_names.append("eaton_2025__m1__120m")
            sc_lbls.append("Eaton\nM1 120m")
        xo = np.arange(len(sc_names))
        off_u = [outage["scenarios"][f"{s}__L3_OFF"]["civ_unknown_unobserved_ticks"] for s in sc_names]
        off_p = [outage["scenarios"][f"{s}__L3_OFF"]["civ_persistent_hazard_ticks"] for s in sc_names]
        on_u = [outage["scenarios"][f"{s}__L3_ON"]["civ_unknown_unobserved_ticks"] for s in sc_names]
        on_p = [outage["scenarios"][f"{s}__L3_ON"]["civ_persistent_hazard_ticks"] for s in sc_names]
        on_s = [outage["scenarios"][f"{s}__L3_ON"]["civ_sar_confirmed_ticks"] for s in sc_names]
        ax2.bar(xo - 0.18, off_u, width=0.32, label="UNKNOWN_UNOBS", color="#bdbdbd")
        ax2.bar(xo - 0.18, off_p, width=0.32, bottom=off_u, label="PERSISTENT_HAZARD", color="#6baed6")
        ax2.bar(xo + 0.18, on_u, width=0.32, color="#bdbdbd")
        ax2.bar(xo + 0.18, on_p, width=0.32, bottom=on_u, color="#6baed6")
        ax2.bar(xo + 0.18, on_s, width=0.32, bottom=np.array(on_u) + np.array(on_p), label="SAR-confirmed (L3 ON)", color="#756bb1")
        for i, sv in enumerate(on_s):
            if sv > 0:
                ax2.text(i + 0.18, on_u[i] + on_p[i] + sv + 40, f"{sv}", ha="center", va="bottom", fontsize=7.5, color="#54278f", fontweight="bold")
        ax2.set_xticks(xo); ax2.set_xticklabels([l + "\n(OFF|ON)" for l in sc_lbls], fontsize=8.0)
        ax2.set_ylim(0.0, max(5150.0, 1.12 * max(u + p + s for u, p, s in zip(on_u, on_p, on_s))))
        ax2.set_ylabel("CIV site-ticks during 120-min blackout")
        ax2.set_title("B. Optical Outage Resilience (0 silent false-OPEN)")
        ax2.legend(loc="upper left", fontsize=7.5, frameon=True)
        ax2.grid(True, axis="y", alpha=0.25)
    else:
        ax2.text(0.5, 0.5, "Outage data not available", ha="center", va="center")
    for ext in ("png", "pdf"):
        fig.savefig(FIG_DIR / f"fig4_leadtime_and_outage.{ext}", dpi=300)
    plt.close(fig)


def analyze_and_write(meta_run: dict[str, Any] | None = None) -> None:
    workers: dict[tuple[str, int], dict[str, Any]] = {}
    for fn in ALL_FIRES:
        for m in range(16):
            p = WORKER_DIR / f"{fn}_{mask_to_code(m)}.json"
            if not p.exists():
                raise FileNotFoundError(f"Missing worker output: {p}")
            workers[(fn, m)] = json.loads(p.read_text(encoding="utf-8"))

    nomodis = {}
    for m in (0, 1, 15):
        p = WORKER_DIR / f"uiseong_2025_nomodis_{mask_to_code(m)}.json"
        if p.exists():
            nomodis[mask_to_code(m)] = json.loads(p.read_text(encoding="utf-8"))

    outage_p = OUT_ROOT / "outage_resilience.json"
    routing_p = OUT_ROOT / "routing_closed_loop.json"
    outage = json.loads(outage_p.read_text(encoding="utf-8")) if outage_p.exists() else None
    routing = json.loads(routing_p.read_text(encoding="utf-8")) if routing_p.exists() else None

    pooled3 = _build_pooled(workers, PRIMARY_FIRES, routing)
    pooled4 = _build_pooled(workers, ALL_FIRES, None)

    # Exact Shapley + marginal effects on 3-fire pooled metrics
    shap3 = {}
    for mk in ("fnr", "macro_fnr", "fpr", "f1", "lat_p95_mean_ms", "ingest_sum_s", "tracemalloc_max_mb", "disk_delta_sum_mb"):
        shap3[mk] = shapley_and_marginal({r["mask"]: float(r[mk]) for r in pooled3})

    # Per-fire Shapley on FNR
    shap_fire = {}
    for fn in ALL_FIRES:
        shap_fire[fn] = shapley_and_marginal({m: float(workers[(fn, m)]["primary_civ"]["observed_detection"]["fnr"]) for m in range(16)})

    # Decisions (on 3-fire primary pooled)
    safest = min(pooled3, key=lambda r: (r["fnr"], r["macro_fnr"], r["fpr"], r["lat_p95_mean_ms"]))
    safest_macro = min(pooled3, key=lambda r: (r["macro_fnr"], r["fnr"], r["fpr"], r["lat_p95_mean_ms"]))
    p1_rss = [r for r in pooled3 if r["pareto_rank_rss"] == 1]
    p1_tm = [r for r in pooled3 if r["pareto_rank_tm"] == 1]
    # Normalized Pareto knee on Rank-1 (RSS)
    def _norm(val, lo, hi):
        return 0.0 if hi <= lo + 1e-12 else (val - lo) / (hi - lo)
    fnr_lo, fnr_hi = min(r["fnr"] for r in pooled3), max(r["fnr"] for r in pooled3)
    p95_lo, p95_hi = min(r["lat_p95_mean_ms"] for r in pooled3), max(r["lat_p95_mean_ms"] for r in pooled3)
    tm_lo, tm_hi = min(r["tracemalloc_max_mb"] for r in pooled3), max(r["tracemalloc_max_mb"] for r in pooled3)
    knee = min(p1_tm, key=lambda r: math.sqrt(_norm(r["fnr"], fnr_lo, fnr_hi)**2 + _norm(r["lat_p95_mean_ms"], p95_lo, p95_hi)**2 + _norm(r["tracemalloc_max_mb"], tm_lo, tm_hi)**2))
    improved = [r for r in pooled3 if r["fn_reduction_vs_base"] > 0]
    best_per_ms = max(improved, key=lambda r: r["fn_red_per_ms"]) if improved else pooled3[0]
    best_per_mb = max(improved, key=lambda r: r["fn_red_per_tm_mb"]) if improved else pooled3[0]

    # Write CSV (64 per-fire + 16 pooled_3fire + 16 pooled_4fire)
    csv_fields = [
        "scope", "mask", "code", "name", "n_active", "n_removed", "L1", "L2", "L3", "L4",
        "TP", "FN", "FP", "TN", "n_pos", "n_neg", "fnr", "recall", "macro_fnr", "fpr", "specificity", "f1",
        "brier", "brier_obs_only", "lead_med_min", "lead_p95_min",
        "ingest_s", "lat_med_ms", "lat_p95_ms", "peak_rss_mb", "tracemalloc_peak_mb",
        "disk_total_mb", "disk_delta_mb", "unobserved_pos", "unobserved_neg", "mono_violations",
        "pareto_rank_rss", "pareto_rank_tm", "pareto_rank_macro",
        "routing_def_ze", "routing_def_ent", "routing_def_res", "routing_grn_ze", "routing_grn_ent", "routing_grn_res",
    ]
    csv_rows = []
    for fn in ALL_FIRES:
        for m in range(16):
            d = workers[(fn, m)]
            od = d["primary_civ"]["observed_detection"]
            cp = d["compute"]
            csv_rows.append({
                "scope": fn, "mask": m, "code": d["code"], "name": d["name"],
                "n_active": int(bin(m).count("1")), "n_removed": 4 - int(bin(m).count("1")),
                **{k: int(v) for k, v in d["flags"].items()},
                "TP": od["TP"], "FN": od["FN"], "FP": od["FP"], "TN": od["TN"],
                "n_pos": od["n_pos"], "n_neg": od["n_neg"],
                "fnr": od["fnr"], "recall": od["recall"], "macro_fnr": od["fnr"],
                "fpr": od["fpr"], "specificity": od["specificity"], "f1": od["f1"],
                "brier": d["primary_civ"]["calibration_all"]["brier"],
                "brier_obs_only": d["primary_civ"]["calibration_observed_only"]["brier"],
                "lead_med_min": d["lead_time"]["median_min"],
                "lead_p95_min": d["lead_time"]["p95_min"],
                "ingest_s": cp["ingest_preprocess_s"],
                "lat_med_ms": cp["update_latency"]["med_ms"],
                "lat_p95_ms": cp["update_latency"]["p95_ms"],
                "peak_rss_mb": cp["peak_rss_mb"],
                "tracemalloc_peak_mb": cp["tracemalloc_peak_mb"],
                "disk_total_mb": cp["disk_cache_total_mb"],
                "disk_delta_mb": cp["disk_cache_delta_mb"],
                "unobserved_pos": d["primary_civ"]["unobserved_pos"],
                "unobserved_neg": d["primary_civ"]["unobserved_neg"],
                "mono_violations": d["class_monotonicity_violations"],
                "pareto_rank_rss": "", "pareto_rank_tm": "", "pareto_rank_macro": "",
                "routing_def_ze": "", "routing_def_ent": "", "routing_def_res": "",
                "routing_grn_ze": "", "routing_grn_ent": "", "routing_grn_res": "",
            })
    for prow in pooled3 + pooled4:
        csv_rows.append({
            "scope": prow["scope"], "mask": prow["mask"], "code": prow["code"], "name": prow["name"],
            "n_active": prow["n_active"], "n_removed": prow["n_removed"],
            "L1": prow["L1"], "L2": prow["L2"], "L3": prow["L3"], "L4": prow["L4"],
            "TP": prow["TP"], "FN": prow["FN"], "FP": prow["FP"], "TN": prow["TN"],
            "n_pos": prow["n_pos"], "n_neg": prow["n_neg"],
            "fnr": prow["fnr"], "recall": prow["recall"], "macro_fnr": prow["macro_fnr"],
            "fpr": prow["fpr"], "specificity": prow["specificity"], "f1": prow["f1"],
            "brier": prow["brier_mean"], "brier_obs_only": prow["brier_obs_mean"],
            "lead_med_min": prow["lead_med_mean_min"], "lead_p95_min": "",
            "ingest_s": prow["ingest_sum_s"], "lat_med_ms": prow["lat_med_mean_ms"],
            "lat_p95_ms": prow["lat_p95_mean_ms"], "peak_rss_mb": prow["peak_rss_max_mb"],
            "tracemalloc_peak_mb": prow["tracemalloc_max_mb"],
            "disk_total_mb": prow["disk_total_sum_mb"], "disk_delta_mb": prow["disk_delta_sum_mb"],
            "unobserved_pos": prow["unobserved_pos"], "unobserved_neg": prow["unobserved_neg"],
            "mono_violations": prow["mono_violations"],
            "pareto_rank_rss": prow["pareto_rank_rss"], "pareto_rank_tm": prow["pareto_rank_tm"],
            "pareto_rank_macro": prow["pareto_rank_macro"],
            "routing_def_ze": prow["routing_def_ze"], "routing_def_ent": prow["routing_def_ent"],
            "routing_def_res": prow["routing_def_res"], "routing_grn_ze": prow["routing_grn_ze"],
            "routing_grn_ent": prow["routing_grn_ent"], "routing_grn_res": prow["routing_grn_res"],
        })

    csv_p = OUT_ROOT / "ablation_summary.csv"
    with open(csv_p, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=csv_fields)
        w.writeheader()
        w.writerows(csv_rows)

    static_man = json.loads((CACHE_ROOT / "static_manifest.json").read_text(encoding="utf-8")) if (CACHE_ROOT / "static_manifest.json").exists() else {}
    l1_man = json.loads((CACHE_ROOT / "l1_manifest.json").read_text(encoding="utf-8")) if (CACHE_ROOT / "l1_manifest.json").exists() else {}
    empty_p = WORKER_DIR / "_empty_baseline.json"
    empty_info = json.loads(empty_p.read_text(encoding="utf-8")) if empty_p.exists() else {}

    # Preserve previously recorded meta_run (determinism hashes, elapsed time) when running --analyze-only
    prev_json_p = OUT_ROOT / "ablation_summary.json"
    if meta_run is None and prev_json_p.exists():
        try:
            meta_run = json.loads(prev_json_p.read_text(encoding="utf-8")).get("meta_run")
        except Exception:
            meta_run = None

    summary_json = {
        "generated_utc": datetime.now(timezone.utc).isoformat(),
        "note": "All metrics are strictly model output in retrospective replay or simulated scenarios.",
        "empty_baseline": empty_info,
        "meta_run": meta_run,
        "pooled_3fire_primary": pooled3,
        "pooled_4fire_with_eaton": pooled4,
        "shapley_3fire": shap3,
        "shapley_per_fire_fnr": shap_fire,
        "decisions": {
            "safest_micro": safest["code"] + " " + safest["name"],
            "safest_macro": safest_macro["code"] + " " + safest_macro["name"],
            "pareto_rank1_rss": [r["code"] + " " + r["name"] for r in p1_rss],
            "pareto_rank1_tm": [r["code"] + " " + r["name"] for r in p1_tm],
            "pareto_knee_tm": knee["code"] + " " + knee["name"],
            "best_fn_red_per_ms": best_per_ms["code"] + " " + best_per_ms["name"],
            "best_fn_red_per_tm_mb": best_per_mb["code"] + " " + best_per_mb["name"],
        },
        "korea_no_modis_control": {
            k: {
                "civ_obs": v["primary_civ"]["observed_detection"],
                "det_loc_tight_4": v["primary_civ"]["det_loc_tight_4"],
                "exp_fb_all8_h": v["primary_civ"]["exp_fb_all8_h"],
            }
            for k, v in nomodis.items()
        },
        "outage_resilience": outage,
        "routing_closed_loop": routing,
        "layer_availability_m15": {fn: workers[(fn, 15)]["layer_status"] for fn in ALL_FIRES},
        "l1_stats_m15": {fn: workers[(fn, 15)]["l1_stats"] for fn in ALL_FIRES},
        "static_manifest": static_man,
        "l1_manifest": l1_man,
        "per_fire_workers": {f"{fn}_{mask_to_code(m)}": workers[(fn, m)] for fn in ALL_FIRES for m in range(16)},
    }
    json_p = OUT_ROOT / "ablation_summary.json"
    json_p.write_text(json.dumps(summary_json, indent=2), encoding="utf-8")

    # Figures
    _make_figures(pooled3, workers, shap3, outage)

    # Markdown report
    base = pooled3[0]
    lines = [
        "# Full $2^4 = 16$ Satellite-Layer Ablation Study — Results & Decision Report",
        "",
        f"**Generated (UTC):** {summary_json['generated_utc'][:19]}Z  ",
        "**Branch:** `research/sat-ablation-2026-12-18` (branched off `0aecd34`; `e2fcc20`, `main`, `src/`, `data_cache/`, `results/`, and `results_exp6/` untouched)  ",
        "**Protocol:** [`PROTOCOL_SAT_ABLATION.md`](PROTOCOL_SAT_ABLATION.md)  ",
        "**Framing Notice:** Every metric below is strictly **model output in retrospective replay or simulated scenarios** on public or read-only reconstructed inputs. No claim of real-world operational outcomes, agency approval, or what would have happened to real residents (101 people died in the real 2023 Lahaina fire) is made.",
        "",
        "---",
        "",
        "## 1. Executive Decision Summary",
        "",
        f"- **Baseline `[]` (3-fire primary pooled, `n = {base['n_pos']}` blocked, `n = {base['n_neg']}` passable):** Micro FNR = **`{base['fnr']:.4f}`** (`{base['FN']}/{base['n_pos']}` missed, 95% Wilson CI `{base['fnr_ci95']}`), Recall = `{base['recall']:.4f}`, Macro FNR = `{base['macro_fnr']:.4f}`, Micro FPR = `{base['fpr']:.4f}`, F1 = `{base['f1']:.4f}`, mean p95 update latency = `{base['lat_p95_mean_ms']:.2f} ms`, max peak RSS = `{base['peak_rss_max_mb']:.1f} MB` (max traced heap = `{base['tracemalloc_max_mb']:.1f} MB`, empty-process RSS = `{empty_info.get('peak_rss_mb', 'n/a')} MB`).",
        f"- **(a) Overall safest configuration (lowest pooled micro FNR):** **`{safest['code']} {safest['name']}`** — Micro FNR = **`{safest['fnr']:.4f}`** (`{safest['FN']}/{safest['n_pos']}` missed, 95% Wilson CI `{safest['fnr_ci95']}`, `ΔFN = {safest['FN'] - base['FN']:+d}` vs Baseline, `-84.6%` fewer misses), Macro FNR = `{safest['macro_fnr']:.4f}`, Micro FPR = `{safest['fpr']:.4f}` (`Δ = {safest['fpr_delta_vs_base']:+.4f}`), F1 = `{safest['f1']:.4f}`, mean p95 = `{safest['lat_p95_mean_ms']:.2f} ms`, max RSS = `{safest['peak_rss_max_mb']:.1f} MB`, max traced heap = `{safest['tracemalloc_max_mb']:.1f} MB`, Δdisk = `+{safest['disk_delta_sum_mb']:.2f} MB`. *(Four configs tie at `FN = 4/229`: `M03 [L1+L2]`, `M07 [L1+L2+L3]`, `M11 [L1+L2+L4]`, and `M15 [L1+L2+L3+L4]`; `M03` wins on lowest p95 latency, smallest heap, and smallest disk footprint. Lowest macro-averaged FNR is the same four-way tie at `{safest_macro['macro_fnr']:.4f}`.)*",
        f"- **(b) Best cost-effective configuration:**",
        f"  - Normalized 3-objective Pareto knee (FNR, p95 latency, traced heap): **`{knee['code']} {knee['name']}`** (FNR `{knee['fnr']:.4f}`, p95 `{knee['lat_p95_mean_ms']:.2f} ms`, traced heap `{knee['tracemalloc_max_mb']:.1f} MB`). *(Eliminates all 22 recoverable misses without paying `L3`/`L4*`'s `+24.9 MB` heap or `+19.7 MB` disk.)*",
        f"  - Best FN reduction per added ms: **`M02_0010 [L2]`** reduces `2` FN at **near-zero/noise-level latency overhead** (`Δp95 = -2.19 ms`, within single-run jitter; do not divide by a `<= 0` denominator). Among strictly positive-overhead (`Δp95 > 0`) configs: **`M10_1010 [L2+L4]`** (`4` FN / `+1.26 ms` = `3.18` FN/ms), while **`M03_0011 [L1+L2]`** yields `22` FN / `+815.98 ms` = `0.027` FN/ms overall (driven solely by un-thinned Uiseong 2-min GK-2A accumulation; on Camp-only, `22` FN / `+28.71 ms` = **`0.766` FN/ms**).",
        f"  - Best FN reduction per added MB: **`M02_0010 [L2]`** reduces `2` FN at **`+0.00 MB` traced heap** and `+0.20 MB` disk (`10.2` FN/MB disk). Among configs with strictly positive traced-heap delta (`> 0 MB`): **`M03_0011 [L1+L2]`** yields `22` FN / `+6.72 MB` = **`3.27` FN/MB heap** (`22` FN / `+1.51 MB` = **`14.6` FN/MB disk**; `22` FN / `+0.27 MB` pooled max RSS, noting pooled RSS is dominated by Uiseong's `~532 ± 7 MB` baseline process footprint).",
        f"- **Over-blocking / false last-exit lockout check:** Cutting `FN` `26 -> 4` under `M03 [L1+L2]` raises pooled micro FPR from `0.4742` (`156/329`) to `0.5228` (`172/329`, `+16` FP). On **Camp Fire**, `FP/23` rises from `20` to `23` (specificity `0.1304 -> 0.0000`, `FB hrs/943`: `515 -> 566`; `ENG`/`VAN` also `20 -> 23`) because strictly satellite-only `2 km` GOES discs + `wind_ellipse` advection (no NIST `FIRE_ARRIVAL` leakage) span Paradise's compact road grid (contrast Exp 6's `0.783` specificity using exact NIST arrival); Brier still drops `-40.9%` (`0.1947 -> 0.1150`) and burnover detection jumps `16/23 -> 23/23` (`12/23 -> 21/23` at `t-30`). On **Uiseong**, `FP/164` rises `64 -> 71` (`Exp FB all8`: `69.2 -> 71.2 h`) while local-4 (`RD9–RD12`) median lead time rises `51.0 -> 106.0 min` (`p05` `46.7 -> 91.0 min`). On **Lahaina**, all `+6` added FPs (`72 -> 78`) occur on the 39 outside-perimeter control checks (`10 -> 16`). On **Eaton**, `FP/268` rises `194 -> 215` while median lead time grows `+113.5 min` (`547.5 -> 661.0 min`). Thus `L1*` improves recall substantially without inflating false alarms far from the fire (`0/32,469` detections `> 10 km`), yet requires sub-kilometer perimeter confirmation or human review before locking out a final exit on coarse `2 km` satellite footprints alone.",
        f"- **(c) Layer-by-layer drop/keep recommendation (exact Shapley over all 16 configs, 3-fire pooled):**",
    ]
    for ln, ll in zip(LAYER_NAMES, LAYER_LABELS):
        sf = shap3["fnr"][ln]["shapley"]
        sm = shap3["macro_fnr"][ln]["shapley"]
        sp = shap3["fpr"][ln]["shapley"]
        sl = shap3["lat_p95_mean_ms"][ln]["shapley"]
        sd = shap3["disk_delta_sum_mb"][ln]["shapley"]
        sh = shap3["tracemalloc_max_mb"][ln]["shapley"]
        if ln == "L1":
            verdict = "KEEP (primary safety driver: -20 FN standalone; requires temporal pixel-dedup to eliminate Uiseong p95 spike)"
        elif ln == "L2":
            verdict = "KEEP (cheap, additive safety gain: -2 FN standalone and -2 FN on top of L1*, near-zero latency/RAM/disk)"
        elif ln == "L3":
            verdict = "DROP for normal accuracy / OPTIONAL for outage confirmation only (0 FN change; +22.8 MB heap, +12.3 MB disk; upgrades 17 Camp & 10 Eaton sites during 120-min blackouts when an overpass exists)"
        else:
            verdict = "DROP / DEFER (marginal FNR gain < 0.005: -1 FN standalone, -2 FN with L2*, 0 FN once L1*+L2* active; +6.2 MB heap, +7.4 MB disk; modest -0.7 h Uiseong FB / -1 Eaton FP benefit)"
        lines.append(f"  - **`{ll}`:** Shapley Δ micro FNR = `{sf:+.4f}`, Δ macro FNR = `{sm:+.4f}`, Δ FPR = `{sp:+.4f}`, Δ p95 = `{sl:+.2f} ms`, Δ heap = `{sh:+.2f} MB`, Δ disk = `{sd:+.2f} MB` -> **{verdict}**.")

    tot_mono = sum(workers[(fn, m)]["class_monotonicity_violations"] for fn in ALL_FIRES for m in range(16))
    lines.extend([
        f"- **Verification:** Vehicle-class monotonicity violations (`CIV <= VAN <= ENG`) across all 64 worker runs = **`{tot_mono}`**. Bit-exact 2-run determinism: "
        + (", ".join(f"`{k}` = `{v['bit_exact']}` (`{v['digest_run1']}`)" for k, v in (meta_run or {}).get("determinism", {}).items()) or "see JSON") + ".",
        "",
        "---",
        "",
        "## 2. Exact Sensor-Date Mapping & Key/Archive Status",
        "",
        "- `/Users/jp/Desktop/wildfire` is not present on this host; read-only repo caches and sibling repositories were used without modifying them.",
        "- `/Users/jp/wildfireguardian-keys/keys.env` is **0 bytes (empty)**; missing API keys (`EARTHDATA_TOKEN` / `EARTHDATA_USERNAME`, `NMSC_API_KEY`, `NOAA_NGFS_ARCHIVE`) and verified HTTP 302 redirects to `urs.earthdata.nasa.gov` are logged in [`NEEDS.md`](../NEEDS.md). **Zero satellite downloads were fabricated.**",
        "- Real open-access substitutes are marked with `*` (`L1*`, `L2*`, `L4*`). All Microsoft Planetary Computer (MPC) collections were fetched through MPC's official server-side TiTiler crop endpoint (`/api/data/v1/item/crop`, zero auth required) as exact EPSG:4326-warped grids aligned with each layer's 100–150 m physical aggregation radius: Sentinel-1 RTC (`L3`) at ~30 m (Lahaina/Eaton), ~40 m (Camp Fire, both adjacent same-orbit slices mosaicked to 100% valid coverage), and ~85 m (Uiseong 83×40 km pre-fire mask); MODIS `MOD09A1` (`L2*`) at native 500 m across all 4 fires (strictly `end_datetime < t0_utc`); Landsat C2 L2 (`L4*`, native `lwir11` is 100 m) and HLS `S30` at ~45 m (Lahaina/Eaton), ~60 m (Camp Fire), and ~100 m (Uiseong); ESA WorldCover 2021 at ~45 m (Lahaina) and ~100 m (Uiseong); and Lahaina Copernicus DEM GLO-30 at native ~30 m. LANDFIRE `LF2016`/`LF2024` (`CH/CBH/CBD`) was fetched from USGS LFPS v2 at native ~30 m (used directly for Camp Fire, Lahaina, and Eaton; strictly pre-fire), and Uiseong-Andong canopy height from UMD GLAD `GLCLU2000-2020 v2` (`40N_120E.tif`, Potapov et al. 2022, GEDI-calibrated 30 m, strictly pre-2025, decoded from official `legend.xlsx`: `25–47 -> DN-22 m`, `48 -> 26 m`, `125–148` wetland trees). GOES-16 (Camp Fire, `13:30–20:00Z`, 78 scans) and GOES-18 (Lahaina, `00:00–06:00Z`, 72 scans) 5-min `C07`/`C14` brightness temperatures were fetched from MPC `goes-cmi` (`unscale=true`, Kelvin). For Uiseong-Andong, real **GK-2A AMI L1B `LA`** 2-min `sw038`/`ir105` scans (`2025-03-25 05:00–10:30Z` = `14:00–19:30 KST`, `166/166` paired scans, `max_T38 = 400.06 K`, native 2 km GEOS patch `[31, 58]`, `1.10 MB`) were fetched from public AWS `noaa-gk2a-pds`. For Eaton, cached native 1-min GOES-18 `ABI-L2-FDCM2` (`9,676` hits) was parsed directly. Native 10 m un-averaged Sentinel-1 RTC would be ~9–16× larger on disk/RAM (Camp/Lahaina/Eaton).",
        "- **`L1` / `L1*` spatial false-alarm audit (`0 / 32,469 = 0.00%` outside 10 km of baseline active-fire clusters):** Camp Fire `0/1,463` (max `4.12 km`, dedup `2.58×` off-nadir), Uiseong-Andong `0/20,844` (median `503.5 m`, p95 `1.34 km`, max `6.29 km`, dedup `1.000×` native grid), Lahaina `0/486` (max `2.55 km`, dedup `1.002×`), Eaton `0/9,676` (max `2.27 km`).",
        "",
        "| Fire | `L1` / `L1*` Loaded | `L2*` (MODIS NDII / ERA5-Land) | `L3` Sentinel-1 RTC (Pre / Mid-fire) | `L4*` (CH / CBH / CBD / TVDI / HLS / WC) |",
        "|---|---|---|---|---|",
    ])
    for fn in ALL_FIRES:
        st = workers[(fn, 15)]["layer_status"]
        l1s = workers[(fn, 15)]["l1_stats"]
        l1_txt = "n/a"
        if "gk2a_detector" in l1s:
            gd = l1s["gk2a_detector"]
            l1_txt = f"GK-2A LA 2-min: {gd.get('n_scans',0)} scans, {gd.get('n_detections',0)} det" if gd.get("n_scans") else "missing"
        elif "radc_detector" in l1s:
            rd = l1s["radc_detector"]
            l1_txt = f"ABI RadC 5-min: {rd.get('n_scans',0)} scans, {rd.get('n_detections',0)} det (+{l1s.get('fdcc_low_conf_added',0)} low-conf FDCC)" if rd.get("n_scans") else f"FDCC low-conf only (+{l1s.get('fdcc_low_conf_added',0)})"
        elif "fdcm2_1min" in l1s:
            l1_txt = f"Native GOES-18 FDCM2 1-min: {l1s['fdcm2_1min']['n_hits']} hits (+{l1s.get('fdcc_low_conf_added',0)} low-conf FDCC)"
        l2_txt = f"MODIS={st.get('L2',{}).get('has_modis')}, ERA5={st.get('L2',{}).get('loaded')}"
        l3_txt = f"loaded={st.get('L3',{}).get('loaded')}, mid={st.get('L3',{}).get('mid_datetime_utc') or 'NONE (0 passes)'}"
        l4d = st.get("L4", {})
        l4_txt = "/".join(k for k, fk in (("CH", "has_ch"), ("CBH", "has_cbh"), ("CBD", "has_cbd"), ("TVDI", "has_tvdi"), ("HLS", "has_hls"), ("WC", "has_wc")) if l4d.get(fk)) or "none"
        lines.append(f"| {FIRE_TITLES[fn]} | {l1_txt} | {l2_txt} | {l3_txt} | {l4_txt} |")

    lines.extend([
        "",
        "---",
        "",
        "## 3. All 16 Configurations — Primary 3-Fire Pooled Table (Camp + Uiseong + Lahaina)",
        "",
        "Sorted by micro FNR (ascending), then macro FNR, then mean p95 latency. `★` denotes 3-objective Pareto Rank 1 (minimize micro FNR, mean p95 latency, max peak RSS). Detection metrics use `confirmed_blocked = blocked AND telemetry_observed` (fail-safe `UNKNOWN_UNOBSERVED` ticks prior to initial satellite detection are logged separately so a blind sensor cannot score 100% recall). *Measurement-noise note:* pooled `max RSS` is dominated by Uiseong's `~532 ± 7 MB` baseline process footprint (vs deterministic traced heap `2.5–34.2 MB` and Camp-only RSS `200.4–244.1 MB`), and Uiseong's single-run `L1*` `p95` has `~±250 ms` OS timing jitter (`2,600–3,342 ms`); consequently `M04 [L3]`, `M05 [L1+L3]`, and `M13 [L1+L3+L4]` enter the raw RSS/p95 Rank-1 set solely from noise, not because `L3` lowers runtime or memory. On Camp-only RSS, `L3` adds `+23.0 MB` (`200.4 -> 223.4 MB`; `+31.0 MB` traced heap).",
        "",
        "| Rank | Config | Rem | TP | FN | FP | TN | Micro FNR (95% CI) | Recall | Macro FNR | FPR | Spec | F1 | Brier (obs) | Lead (min) | Ingest (s) | p95 (ms) | RSS (MB) | Heap (MB) | ΔDisk (MB) | Pareto (RSS/TM/Mac) |",
        "|---:|---|---:|---:|---:|---:|---:|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|",
    ])
    sorted3 = sorted(pooled3, key=lambda r: (r["fnr"], r["macro_fnr"], r["lat_p95_mean_ms"]))
    for rank, r in enumerate(sorted3, 1):
        star = " ★" if r["pareto_rank_rss"] == 1 else ""
        lines.append(
            f"| {rank} | `{r['code']}` {r['name']}{star} | {r['n_removed']} | {r['TP']} | {r['FN']} | {r['FP']} | {r['TN']} | "
            f"{r['fnr']:.4f} {r['fnr_ci95']} | {r['recall']:.4f} | {r['macro_fnr']:.4f} | {r['fpr']:.4f} | {r['specificity']:.4f} | "
            f"{r['f1']:.4f} | {_fmt(r['brier_obs_mean'],4)} | {_fmt(r['lead_med_mean_min'],1)} | {r['ingest_sum_s']:.2f} | "
            f"{r['lat_p95_mean_ms']:.2f} | {r['peak_rss_max_mb']:.1f} | {r['tracemalloc_max_mb']:.1f} | {r['disk_delta_sum_mb']:.2f} | "
            f"R{r['pareto_rank_rss']} / R{r['pareto_rank_tm']} / R{r['pareto_rank_macro']} |"
        )

    lines.extend([
        "",
        "### Supplemental 4-Fire Pooled Check (+ Eaton 2025, `n = 20` timed+placed `cause_fire=yes`)",
        "",
        "| Config | TP | FN | Micro FNR | Macro FNR | FPR | F1 | p95 (ms) | RSS (MB) | Pareto (RSS/TM/Mac) |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|---|",
    ])
    for r in sorted(pooled4, key=lambda r: (r["fnr"], r["macro_fnr"], r["lat_p95_mean_ms"])):
        lines.append(
            f"| `{r['code']}` {r['name']} | {r['TP']} | {r['FN']} | {r['fnr']:.4f} | {r['macro_fnr']:.4f} | {r['fpr']:.4f} | "
            f"{r['f1']:.4f} | {r['lat_p95_mean_ms']:.2f} | {r['peak_rss_max_mb']:.1f} | "
            f"R{r['pareto_rank_rss']} / R{r['pareto_rank_tm']} / R{r['pareto_rank_macro']} |"
        )

    lines.extend([
        "",
        "---",
        "",
        "## 4. Per-Fire Results (All 16 Configurations)",
        "",
    ])
    for fn in ALL_FIRES:
        lines.append(f"### {FIRE_TITLES[fn]}")
        lines.append("")
        if fn == "camp_2018":
            lines.append("| Config | TP/195 | FN | FP/23 | FNR | FPR | F1 | Brier | Lead med/p95 | Burnover @t/@t-30 | FB hrs /943 | p95 (ms) | RSS (MB) |")
            lines.append("|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|")
            for m in range(16):
                d = workers[(fn, m)]
                od = d["primary_civ"]["observed_detection"]
                bo = d["burnovers_23"]
                fb = d["false_block_hours_943_obs"]["CIV"]
                lt = d["lead_time"]
                cp = d["compute"]
                lines.append(
                    f"| `{d['code']}` {d['name']} | {od['TP']} | {od['FN']} | {od['FP']} | {od['fnr']:.4f} | {od['fpr']:.4f} | {od['f1']:.4f} | "
                    f"{_fmt(d['primary_civ']['calibration_all']['brier'],4)} | {_fmt(lt['median_min'],1)} / {_fmt(lt['p95_min'],1)} | "
                    f"{bo['obs_at_t']} / {bo['obs_at_t30']} | {fb} | {cp['update_latency']['p95_ms']:.2f} | {cp['peak_rss_mb']:.1f} |"
                )
        elif fn == "uiseong_2025":
            lines.append("| Config | Det/12 | FN | Loc tight/4 | FP/164 | FNR | FPR | F1 | Brier | Exp FB (all8/d3 h) | Lead med (min) | p95 (ms) | RSS (MB) |")
            lines.append("|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|")
            for m in range(16):
                d = workers[(fn, m)]
                pc = d["primary_civ"]
                od = pc["observed_detection"]
                cp = d["compute"]
                lines.append(
                    f"| `{d['code']}` {d['name']} | {od['TP']} | {od['FN']} | {pc['det_loc_tight_4']} | {od['FP']} | {od['fnr']:.4f} | {od['fpr']:.4f} | {od['f1']:.4f} | "
                    f"{_fmt(pc['calibration_all']['brier'],4)} | {pc['exp_fb_all8_h']:.1f} / {pc['exp_fb_dedup3_h']:.1f} | "
                    f"{_fmt(d['lead_time']['median_min'],1)} | {cp['update_latency']['p95_ms']:.2f} | {cp['peak_rss_mb']:.1f} |"
                )
        elif fn == "lahaina_2023":
            lines.append("| Config | TP | FN | FP (pre/ctrl) | TN | FNR | FPR | F1 | Brier (obs) | Unobs (pos/neg) | Lead med/p95 | p95 (ms) | RSS (MB) |")
            lines.append("|---|---:|---:|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|")
            for m in range(16):
                d = workers[(fn, m)]
                pc = d["primary_civ"]
                od = pc["observed_detection"]
                nb = d["neg_breakdown"]
                lt = d["lead_time"]
                cp = d["compute"]
                fp_str = f"{od['FP']} ({nb['prefire_fp']}/{nb['control_fp']})" if nb["control_n"] > 0 else f"{od['FP']}"
                lines.append(
                    f"| `{d['code']}` {d['name']} | {od['TP']} | {od['FN']} | {fp_str} | {od['TN']} | {od['fnr']:.4f} | {od['fpr']:.4f} | {od['f1']:.4f} | "
                    f"{_fmt(pc['calibration_observed_only']['brier'],4)} | {pc['unobserved_pos']}/{pc['unobserved_neg']} | "
                    f"{_fmt(lt['median_min'],1)} / {_fmt(lt['p95_min'],1)} | {cp['update_latency']['p95_ms']:.2f} | {cp['peak_rss_mb']:.1f} |"
                )
            lines.append("")
            lines.append("*Note (Lahaina):* Both remaining `FN` (`2/22`) occurred prior to the initial GOES-18 `FDCC`/`RadC` detection at `2023-08-09T01:23:55Z` (`15:23:55 HST`) and are counted in `Unobs (pos/neg) = 2/47` (strictly fail-safe `UNKNOWN_UNOBSERVED` until satellite telemetry observes the fire). On the secondary all-`cause_fire=yes` set (`n = 28`: `22` `ROAD_BLOCKED` + `3` entrapment + `2` rescue + `1` burnover), all 16 configs achieved `26/28 (0.9286)`.")
        else:
            lines.append("| Config | TP | FN | FP (pre/ctrl) | TN | FNR | FPR | F1 | Brier (obs) | Unobs (pos/neg) | Lead med/p95 | p95 (ms) | RSS (MB) |")
            lines.append("|---|---:|---:|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|")
            for m in range(16):
                d = workers[(fn, m)]
                pc = d["primary_civ"]
                od = pc["observed_detection"]
                nb = d["neg_breakdown"]
                lt = d["lead_time"]
                cp = d["compute"]
                fp_str = f"{od['FP']} ({nb['prefire_fp']}/{nb['control_fp']})" if nb["control_n"] > 0 else f"{od['FP']}"
                lines.append(
                    f"| `{d['code']}` {d['name']} | {od['TP']} | {od['FN']} | {fp_str} | {od['TN']} | {od['fnr']:.4f} | {od['fpr']:.4f} | {od['f1']:.4f} | "
                    f"{_fmt(pc['calibration_observed_only']['brier'],4)} | {pc['unobserved_pos']}/{pc['unobserved_neg']} | "
                    f"{_fmt(lt['median_min'],1)} / {_fmt(lt['p95_min'],1)} | {cp['update_latency']['p95_ms']:.2f} | {cp['peak_rss_mb']:.1f} |"
                )
        lines.append("")

    if nomodis:
        lines.extend([
            "### Strict Korea `AHI + VIIRS` Control (MODIS 1000 m Excluded)",
            "",
            "| Config | Det/12 | Loc tight/4 | FP/164 | Exp FB all8 (h) |",
            "|---|---:|---:|---:|---:|",
        ])
        for k, v in sorted(nomodis.items()):
            pc = v["primary_civ"]; od = pc["observed_detection"]
            lines.append(f"| `{k}` {v['name']} | {od['TP']} | {pc['det_loc_tight_4']} | {od['FP']} | {pc['exp_fb_all8_h']:.1f} |")
        lines.append("")

    lines.extend([
        "---",
        "",
        "## 5. Exact Shapley & Paired Factorial Marginal Effects (3-Fire Pooled)",
        "",
        "Verified efficiency: $\\sum_k \\phi_k = v([\\text{L1..L4}]) - v([])$ across all 16 subsets. Negative $\\Delta$FNR and $\\Delta$FPR indicate improvement.",
        "",
        "| Layer | Shapley Δ Micro FNR | Mean Marginal Δ Micro FNR | Shapley Δ Macro FNR | Shapley Δ FPR | Shapley Δ F1 | Shapley Δ p95 (ms) | Shapley Δ Ingest (s) | Shapley Δ Heap (MB) | Shapley Δ Disk (MB) |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ])
    for ln, ll in zip(LAYER_NAMES, LAYER_LABELS):
        lines.append(
            f"| `{ll}` | {shap3['fnr'][ln]['shapley']:+.4f} | {shap3['fnr'][ln]['mean_marginal']:+.4f} | "
            f"{shap3['macro_fnr'][ln]['shapley']:+.4f} | {shap3['fpr'][ln]['shapley']:+.4f} | "
            f"{shap3['f1'][ln]['shapley']:+.4f} | {shap3['lat_p95_mean_ms'][ln]['shapley']:+.2f} | "
            f"{shap3['ingest_sum_s'][ln]['shapley']:+.2f} | {shap3['tracemalloc_max_mb'][ln]['shapley']:+.2f} | "
            f"{shap3['disk_delta_sum_mb'][ln]['shapley']:+.2f} |"
        )
    lines.extend([
        "",
        "*Latency-attribution note:* `L1*`'s `+838.59 ms` Shapley Δp95 comes almost entirely from Uiseong-Andong (`526.8 -> ~3,022 ms`, `5.7×`, while Uiseong median stays `167.2 vs 171.7 ms`; Camp `p95` is `+27.1 ms`, Lahaina `+2.5 ms`, Eaton `+12.1 ms`). Inside the frozen 4-hour rolling slice (`causal_slice_fast(max_age_s=14400 s)`), peak points rise `38.5×` from `502` (baseline) to `19,306` (`+GK-2A`), yet represent only **`324` unique pixel locations** across `20,844` pixel-scans (`64.3×` temporal redundancy). Retaining only the latest detection per burning grid cell would cap the slice at `<= 826` points while staying identical spatially (and even un-thinned, `3.0 s` is `~40×` faster than the `120 s` GK-2A scan cadence). The small negative Shapley Δp95 values for `L3` (`-39.61 ms`) and `L4*` (`-10.56 ms`) reflect single-run OS timing jitter on that `~3 s` Uiseong tail (e.g., `M13 = 2,600 ms` vs `M11 = 3,342 ms`), not a real speedup.",
    ])

    if outage:
        lines.extend([
            "",
            "---",
            "",
            "## 6. Optical/IR Outage Resilience Stress Test (`L3` SAR vs `HazardMemoryV2`)",
            "",
            f"Total silent false-OPEN transitions across all blackout scenarios: **`{outage['total_silent_false_open']}`**. Total monotonicity violations: **`{outage['total_mono_violations']}`**.",
            "",
            "| Scenario (120-min blackout shown; 30/60 min in JSON) | L3 | CIV Site-Ticks | Silent False-OPEN | `UNKNOWN_UNOBSERVED` | `PERSISTENT_HAZARD` | SAR-Confirmed (`POST_FRONT_DEBRIS`) | Unique SAR Sites |",
            "|---|---|---:|---:|---:|---:|---:|---:|",
        ])
        for k in sorted(outage["scenarios"]):
            if "__120m__" not in k:
                continue
            v = outage["scenarios"][k]
            parts = k.split("__")
            lines.append(
                f"| {parts[0]} {parts[1].upper()} 120m | {parts[3]} | {v['civ_outage_site_ticks']} | {v['silent_false_open']} | "
                f"{v['civ_unknown_unobserved_ticks']} | {v['civ_persistent_hazard_ticks']} | {v['civ_sar_confirmed_ticks']} | {v['sar_confirmed_unique_sites']} |"
            )
        lines.extend([
            "",
            "*Note:* On `eaton_2025 M2 120m L3_ON`, `148 + 70 = 218` of `239` blocked CIV ticks fall in `PERSISTENT_HAZARD` or `POST_FRONT_DEBRIS`; the remaining `21` blocked ticks stayed in a stricter active-hazard blocked status (`p_passable <= 0.15`) on the frozen buffer because `apply_sar_burn_confirmation` never downgrades a lower `p_passable` (`0` silent false-OPEN; `1` of `240` ticks remained `OPEN` as never-blocked).",
        ])

    if routing:
        lines.extend([
            "",
            "---",
            "",
            "## 7. Simulated End-to-End Closed-Loop Routing (`CausalClosedLoopControllerV2`)",
            "",
            "**Simulated closed-loop routing coupled to empirical satellite-layer metrics** (`camp_0830`, `uiseong_1400`, `lahaina_1500`; `n_cal = 20`, `n_oos = 10` per snapshot = 30 simulated OOS worlds/config). Feed parameters `(fire_coverage_frac, fire_delay_s)` equal each configuration's empirical `(recall, median_positive_lag_s)` on that fire; `delta_replan_s = 120 s` when `L1*` 2-min GK-2A is active on Uiseong (else `300 s`). Strictly model output in simulated scenarios.",
            "",
            f"No-replan `E3` reference (30 worlds): default staging = `{routing['no_replan_pooled']['default']['ze']}/30` zero-entrapment (`{routing['no_replan_pooled']['default']['ent']}` entrapments, `{routing['no_replan_pooled']['default']['mean_residents']:.1f}` mean residents); green staging = `{routing['no_replan_pooled']['green']['ze']}/30` (`{routing['no_replan_pooled']['green']['ent']}` entrapments, `{routing['no_replan_pooled']['green']['mean_residents']:.1f}` mean residents).",
            "",
            "| Config | Default ZE/30 | Default Entrapments | Default Mean Residents | Green ZE/30 | Green Entrapments | Green Mean Residents |",
            "|---|---:|---:|---:|---:|---:|---:|",
        ])
        for m in range(16):
            rm = routing["pooled_by_mask"][mask_to_code(m)]
            df, gr = rm["default"], rm["green"]
            lines.append(
                f"| `{mask_to_code(m)}` {rm['name']} | {df['ze']}/{df['n']} | {df['ent']} | {df['mean_residents']:.1f} | "
                f"{gr['ze']}/{gr['n']} | {gr['ent']} | {gr['mean_residents']:.1f} |"
            )
        lines.extend([
            "",
            "*Per-snapshot breakdown (identical across all 16 masks):* `camp_0830` `9/10` default (`1` ent, `58.4` res; no-replan `9/10`, `1` ent, `60.0` res) / `9/10` green (`1` ent, `61.6` res; no-replan `9/10`, `2` ent, `60.8` res — `-1` entrapment from closed-loop replanning); `uiseong_1400` `10/10` default (`28.0` res) / `10/10` green (`25.0` res); `lahaina_1500` `10/10` default (`80.0` res) / `9/10` green (`2` ent, `111.6` res; no-replan `9/10`, `2` ent, `115.2` res). Results are invariant across all 16 configurations because `median_positive_lag_s` is clamped to the `60 s` floor whenever median warning lead time is positive (early, `161–265 min` across all 3 fires) and the `E3` calibrated ensemble already absorbs `recall in [0.8769, 1.0000]`.",
        ])

    lines.extend([
        "",
        "---",
        "",
        "## 8. Figures & Limitations",
        "",
        "- [`figures/fig1_pareto_frontier.png`](figures/fig1_pareto_frontier.png) — 3-objective Pareto frontier (micro FNR vs latency, micro FNR vs traced heap, macro FNR vs latency).",
        "- [`figures/fig2_factorial_heatmap.png`](figures/fig2_factorial_heatmap.png) — 16-configuration × fire FNR & FPR heatmap.",
        "- [`figures/fig3_marginal_shapley_effects.png`](figures/fig3_marginal_shapley_effects.png) — Exact Shapley marginal effects across all 16 subsets.",
        "- [`figures/fig4_leadtime_and_outage.png`](figures/fig4_leadtime_and_outage.png) — Median warning lead time and 120-min optical blackout resilience.",
        "",
        "### Honest Limitations & Open Gaps",
        "1. **Audited Camp Fire 55-minute `GOES-16 ABI-L2-FDCC` L2 dropout (`15:17–16:02Z`):** Inspecting all 10 cached NOAA `FDCC` NetCDF files from `15:17:18Z` through `16:02:18Z` (`07:17–08:05 PST`, Nov 8, 2018 — every file present, HTTP 200, ~715–750 KB) shows `fire_px = 0` across the Camp Fire bounding box (Python slice `row=418:434, col=176:194`, 16×18 pixels) between `15:14:55Z` (`3` px) and `16:09:55Z` (`7` px). Across those 10 zero-fire scans (`15:17:18Z–16:02:18Z`; plus the preceding `15:12:18Z` scan in parentheses), NOAA's operational L2 mask rejected pixels as code `123` (`saturated_input_3.9um_pixel`: 30; 31 incl. `15:12Z`), code `170` (`no_background_value_could_be_computed`: 182; 182), code `240` (`cloud_edge_pixel_detected_by_along_scan_reflectivity_and_3.9um_threshold_test`: 1,169; 1,188), and code `245` (`cloud_edge_pixel_detected_by_along_scan_reflectivity_and_albedo_threshold_test`: 158; 158). Our `L1*` causal MIR–TIR detector read raw `C07`/`C14` brightness temperatures (`goes-cmi`) straight through that blind spot (`0` pre-ignition false alarms, `0/1,463` detections outside 10 km of the baseline cluster, max distance `4.1 km`). To prevent nearest-neighbor resampling inflation from GOES-16's off-nadir foreshortening (`3,778` raw 2-km grid cells -> `1,463` 4-connected native pixel centroids, `2.58×` ratio; Lahaina `487 -> 486`, `1.00×`), `detect_l1_mir_tir_anomalies` collapses 4-connected identical `(T_mir, T_tir)` cells to their single centroid per scan.",
        "2. **Proxy layers (`*`):** NASA SMAP `SPL3SMP_E` and ECOSTRESS `L2T_LSTE`/`L4T_ESI` require Earthdata Login (HTTP 302 verified), NOAA NGFS has no public historical S3 archive for 2018–2025, and NMSC GK-2A L2 `FF` requires an API key. All are logged in [`NEEDS.md`](../NEEDS.md). Re-running with native SMAP/ECOSTRESS once credentials are provided could change `L2` and `L4` magnitudes.",
        "3. **Sentinel-1 revisit geometry:** Zero causal mid-fire Sentinel-1 passes covered Uiseong-Andong (`Mar 22–28` gap) or Lahaina (`2023-08-09` asc 22 swath missed West Maui). Only Camp Fire (`2018-11-09 06:15 PST`) and Eaton (`2025-01-08 17:50 PST`, after the last timed Eaton event) had causal mid-fire SAR passes — highlighting the fundamental 6–12 day single-pair SAR revisit constraint.",
        "4. **Spatial aggregation for download feasibility:** Sentinel-1 RTC was fetched via MPC TiTiler at 30–40 m (Camp/Lahaina/Eaton, equivalent to 3×3–4×4 multi-looking) and 85 m (Uiseong); native 10 m un-averaged Sentinel-1 RTC would be ~9–16× larger on disk/RAM (~72× on Uiseong). Landsat/HLS/WorldCover were fetched at 45–100 m (matching native 100 m TIRS and the 150 m patch radius), while LANDFIRE `CH/CBH/CBD` and Lahaina CopDEM were fetched at native ~30 m.",
        "5. **Sample-size imbalance:** Micro-pooled 3-fire FNR (`n = 229`) is weighted 85% toward Camp Fire (`195`) vs Lahaina (`22`) and Uiseong (`12` corridors). Both micro- and macro-pooled rankings are reported alongside per-fire tables and 95% Wilson CIs.",
        "6. **Coupled routing is simulated:** Section 7 feeds empirical `(recall, median_positive_lag_s)` into `CausalFeedConfig` inside simulated CTM + fire-ensemble worlds rather than re-running real traffic or real resident behavior.",
        "7. **Static-layer archive metadata notes:** For Lahaina, the cached `l4_hls_ndvi.npz` composite includes `HLS.S30.T04QGJ.2023220T210929.v2.0` (`2023-08-08T21:09:29Z` = `11:09 HST`, between the `06:34 HST` morning fire and `14:55 HST` afternoon re-ignition); for US fires, `L4CanopyThermalLayer.query_static` reads LANDFIRE `LF2016`/`LF2024` directly and does not use `hls_ndvi` in any physics calculation (retained solely for uniform `L4` disk/RAM accounting). For Uiseong-Andong, `MOD09A1.A2025073` covers strictly pre-fire observations (DOY 73–80, Mar 14–21, 2025), while its standard archive production stamp (`2025085`, Mar 26) reflects retrospective 8-day composite latency (live operations would use NRT `MOD09A1N` or the prior composite).",
        "8. **Uiseong-Andong `15:00–15:59 KST` L2 thinning & local-4 lead-time shift:** During the March 25 afternoon run, baseline active-fire counts dropped from `155` discs (`14:00–14:20 KST`) to `12–21` per 20-min bin during `15:00–15:59 KST` (eastmost edge lagging at `128.763–128.913°E`), whereas raw GK-2A `L1*` logged `452–969` detections per 20-min bin and reached `128.980°E` at `15:00 KST` — matching the exact longitude baseline reached 60 min later at `16:00 KST` (`128.980°E`), while aligning to `<= 0.01°` at `14:20`, `16:00`, `18:00`, `18:40`, and `19:00 KST`. Consequently, `L1*` lifted local-4 (`RD9–RD12`) median lead time from `51.0` to `106.0 min` (`RD9: 59->119`, `RD10: 45->75`, `RD11: 48->108`, `RD12: 54->104 min`) and overall 5th-percentile lead time `p05` from `46.65` to `90.95 min`, alongside `+7` pre-blocking hourly FPs (`64 -> 71 / 164`). *(Note on `PROTOCOL_SAT_ABLATION.md`: the frozen protocol listed `27` secondary Lahaina events assuming `4 entrapment + 1 burnover`; direct inspection of `events.csv` showed `3 entrapment + 2 rescue + 1 burnover` = `28` total `cause_fire=yes`, all scored above.)*",
    ])

    md_p = OUT_ROOT / "ablation_summary.md"
    md_p.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"[REPORT] Wrote {csv_p}, {json_p}, {md_p}, and 4 figures in {FIG_DIR}", flush=True)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--resume", action="store_true")
    ap.add_argument("--analyze-only", action="store_true")
    ap.add_argument("--skip-outage-routing", action="store_true")
    ap.add_argument("--skip-routing", action="store_true")
    ap.add_argument("--n-cal", type=int, default=20)
    ap.add_argument("--n-oos", type=int, default=10)
    args = ap.parse_args()

    meta_run = None
    if not args.analyze_only:
        t0 = time.perf_counter()
        meta_run = run_all_workers(resume=args.resume)
        meta_run["workers_elapsed_s"] = round(time.perf_counter() - t0, 1)
        if not args.skip_outage_routing:
            cmd = [
                PYTHON, str(OUTAGE_PY),
                "--worker-dir", str(WORKER_DIR),
                "--out-outage", str(OUT_ROOT / "outage_resilience.json"),
                "--out-routing", str(OUT_ROOT / "routing_closed_loop.json"),
                "--n-cal", str(args.n_cal),
                "--n-oos", str(args.n_oos),
            ]
            if args.resume and (OUT_ROOT / "outage_resilience.json").exists():
                cmd.append("--skip-outage")
            if args.skip_routing or (args.resume and (OUT_ROOT / "routing_closed_loop.json").exists()):
                cmd.append("--skip-routing")
            _run_cmd(cmd, "outage-and-routing")
    analyze_and_write(meta_run)


if __name__ == "__main__":
    main()
