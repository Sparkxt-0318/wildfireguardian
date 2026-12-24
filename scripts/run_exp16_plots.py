#!/usr/bin/env python3
"""Experiment 16: Publication-Grade 300-DPI Figure Generator.

Reads verified JSON/CSV outputs from `results_exp16/` and generates 4 clean 300-DPI PNG figures
in `results_exp16/figures/`:
  1. fig1_step1_reachability_speed_memory.png
  2. fig2_step2_contraction_pareto.png
  3. fig3_step3_clock_time_shifts.png
  4. fig4_step3_ctm_closed_loop_replay.png

All outputs are model outputs on reconstructed fire timing in simulated scenarios.
"""
from __future__ import annotations

import csv
import json
import math
from pathlib import Path
from typing import Any

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

ROOT = Path(__file__).resolve().parent.parent
RES_DIR = ROOT / "results_exp16"
FIG_DIR = RES_DIR / "figures"

FIRE_SHORT: dict[str, str] = {
    "camp_fire_2018": "Camp '18",
    "palisades_2025": "Palisades '25",
    "eaton_2025": "Eaton '25",
    "lahaina_2023": "Lahaina '23",
    "uiseong_yeongdeok_2025": "Uiseong '25",
    "uljin_samcheok_2022": "Uljin '22",
    "gangneung_2023": "Gangneung '23",
}

FIRE_ORDER: tuple[str, ...] = (
    "camp_fire_2018",
    "uiseong_yeongdeok_2025",
    "eaton_2025",
    "palisades_2025",
    "lahaina_2023",
    "uljin_samcheok_2022",
    "gangneung_2023",
)

# Clean ASCII romanization table for Korean village/road names on PNG axes (zero missing-glyph boxes)
KR_ROMAN: dict[str, str] = {
    "마지경로당": "Maji Senior Ctr",
    "용상3구경로당": "Yongsang-3 Senior Ctr",
    "의성장애인복지센터": "Uiseong Welfare Ctr",
    "서변리": "Seobyeon-ri",
    "사촌리": "Sachon-ri",
    "기도리": "Gido-ri",
    "하령리": "Haryeong-ri",
    "장림리": "Jangnim-ri",
    "송내리": "Songnae-ri",
    "관덕리": "Gwandeok-ri",
    "광음리": "Gwangeum-ri",
    "무릉리": "Mureung-ri",
    "운산리": "Unsan-ri",
    "망호리": "Mangho-ri",
    "검암리": "Geomam-ri",
    "하아리": "Haa-ri",
    "단호리": "Danho-ri",
    "조탑리": "Jotap-ri",
    "명진리": "Myeongjin-ri",
    "국곡리": "Gukgok-ri",
    "마지1길": "Maji-1-gil",
    "남순환로": "Namsunhwan-ro",
    "남일로": "Namil-ro",
    "무주무5길": "Mujumu-5-gil",
    "왜가리길": "Waegari-gil",
    "일직점곡로": "Iljik-Jeomgok-ro",
    "안동시": "Andong",
    "의성군": "Uiseong",
    "건지기길": "Geonjigi-gil",
}

_CHO = ["g","kk","n","d","tt","r","m","b","pp","s","ss","","j","jj","ch","k","t","p","h"]
_JUNG = ["a","ae","ya","yae","eo","e","yeo","ye","o","wa","wae","oe","yo","u","wo","we","wi","yu","eu","ui","i"]
_JONG = ["","k","k","k","n","n","n","t","l","l","l","l","l","l","l","l","m","p","p","t","t","ng","t","t","k","t","p","t"]


def _romanize_safe(text: str) -> str:
    if not text:
        return ""
    if text in KR_ROMAN:
        return KR_ROMAN[text]
    if text.startswith("Unnamed_"):
        parts = text.split("_")
        cls = parts[1] if len(parts) > 1 else "road"
        return f"Local {cls} rd"
    out: list[str] = []
    for ch in text:
        code = ord(ch)
        if 0xAC00 <= code <= 0xD7A3:
            s_idx = code - 0xAC00
            c = s_idx // 588
            v = (s_idx % 588) // 28
            f = s_idx % 28
            out.append(_CHO[c] + _JUNG[v] + _JONG[f])
        else:
            out.append(ch)
    res = "".join(out)
    if any(0xAC00 <= ord(ch) <= 0xD7A3 for ch in text) and res:
        res = res[0].upper() + res[1:]
    return res


def _setup_style() -> None:
    plt.rcParams.update({
        "font.family": "DejaVu Sans",
        "font.size": 9.5,
        "axes.titlesize": 10.5,
        "axes.titleweight": "bold",
        "axes.labelsize": 9.5,
        "axes.spines.top": False,
        "axes.spines.right": False,
        "axes.grid": True,
        "grid.alpha": 0.28,
        "grid.linestyle": "--",
        "legend.frameon": True,
        "legend.framealpha": 0.94,
        "legend.edgecolor": "#cccccc",
        "figure.dpi": 300,
    })


def plot_fig1_step1_speed_memory(step1: dict[str, Any]) -> Path:
    fires = [f for f in FIRE_ORDER if f in step1["fires"]]
    labels = [FIRE_SHORT[f] for f in fires]

    fig, axes = plt.subplots(1, 3, figsize=(16.0, 5.2), constrained_layout=True)

    # Panel A: Cold-start solve wall time at H=28,800s, dt=1s (log scale)
    ax = axes[0]
    imp_ms, bit_ms, csr_ms, spd_csr = [], [], [], []
    for f in fires:
        rows = step1["fires"][f]["cold_start_grid"]
        r = next(x for x in rows if x["H_s"] == 28800 and x["dt_s"] == 1)
        imp_ms.append(r["implicit_solve_ms"]["median_ms"])
        bit_ms.append(r["bitpacked_solve_ms"]["median_ms"])
        csr_ms.append(r["csr_array_solve_ms"]["median_ms"])
        spd_csr.append(r["speedup_csr_over_implicit_solve"])

    x = np.arange(len(fires))
    w = 0.26
    ax.bar(x - w, imp_ms, width=w, color="#1b9e77", label="Implicit backward (exact 1 s)")
    ax.bar(x, bit_ms, width=w, color="#d95f02", label="Explicit TEN (bit-packed, 1 s)")
    ax.bar(x + w, csr_ms, width=w, color="#7570b3", label="Explicit TEN (CSR array, 1 s)")
    ax.set_yscale("log")
    ax.set_ylim(0.3, 450000)
    ax.set_xticks(x)
    ax.set_xticklabels(labels, rotation=24, ha="right")
    ax.set_ylabel("Median solve time (ms, 1 CPU core, log)")
    ax.set_title("A. Cold-Start Solve Time (H = 8 h, dt = 1 s)")
    for i, (cm, sp) in enumerate(zip(csr_ms, spd_csr)):
        ax.text(i + w, cm * 1.22, f"{int(round(sp)):,}x", ha="center", va="bottom", fontsize=7.6, fontweight="bold", color="#4a4585")
    ax.legend(loc="upper right", fontsize=7.7)

    # Panel B: Horizon/dt scaling on Camp Fire + Uiseong
    ax = axes[1]
    pts = [(3600, 60), (10800, 60), (28800, 60), (3600, 10), (10800, 10), (28800, 10), (3600, 1), (10800, 1), (28800, 1)]
    for fid, col, mk, lbl_p in (
        ("camp_fire_2018", "#1f78b4", "o", "Camp '18"),
        ("uiseong_yeongdeok_2025", "#e31a1c", "s", "Uiseong '25"),
    ):
        rows = {(r["H_s"], r["dt_s"]): r for r in step1["fires"][fid]["cold_start_grid"]}
        xs = [rows[p]["t_steps"] for p in pts]
        y_imp = [rows[p]["implicit_solve_ms"]["median_ms"] for p in pts]
        y_bit = [rows[p]["bitpacked_solve_ms"]["median_ms"] for p in pts]
        y_csr = [rows[p]["csr_array_solve_ms"]["median_ms"] for p in pts]
        order = np.argsort(xs)
        xs_s = [xs[i] for i in order]
        ax.plot(xs_s, [y_imp[i] for i in order], color=col, marker=mk, linestyle="-", linewidth=2.1, label=f"{lbl_p}: Implicit")
        ax.plot(xs_s, [y_bit[i] for i in order], color=col, marker=mk, linestyle="--", linewidth=1.3, alpha=0.85, label=f"{lbl_p}: Bit-packed TEN")
        ax.plot(xs_s, [y_csr[i] for i in order], color=col, marker=mk, linestyle=":", linewidth=1.6, alpha=0.9, label=f"{lbl_p}: CSR TEN")
    ax.set_xscale("log")
    ax.set_yscale("log")
    ax.set_xlabel("Explicit time steps T = H / dt + 1 (log)")
    ax.set_ylabel("Median solve time (ms, log)")
    ax.set_title("B. Scaling in Horizon / Resolution (T = 61 to 28,801)")
    ax.legend(loc="upper left", fontsize=7.5, ncol=1)

    # Panel C: Live 5-min incremental update latency & isolated peak traced memory ratio
    ax = axes[2]
    inc_ms, full_ms, bit1_ms = [], [], []
    mem_imp, mem_csr = [], []
    for f in fires:
        lv = step1["fires"][f]["live_5min_update_benchmark"]
        inc_ms.append(lv["implicit_incremental_dt1_ms"]["median_ms"])
        full_ms.append(lv["implicit_full_resolve_dt1_ms"]["median_ms"])
        bit1_ms.append(lv["explicit_bitpacked_dt1_ms"]["median_ms"])
        mems = step1["fires"][f]["isolated_memory_measurements"]
        m_i = next(m for m in mems if m["H_s"] == 28800 and m["dt_s"] == 1 and m["solver"] == "implicit")
        m_c = next(m for m in mems if m["H_s"] == 28800 and m["dt_s"] == 1 and m["solver"] == "csr_array")
        mem_imp.append(m_i["traced_peak_mib"])
        mem_csr.append(m_c["traced_peak_mib"])

    w2 = 0.26
    ax.bar(x - w2, inc_ms, width=w2, color="#1b9e77", label="Implicit incremental (5-min tick)")
    ax.bar(x, full_ms, width=w2, color="#66a61e", label="Implicit full re-solve (1 s)")
    ax.bar(x + w2, bit1_ms, width=w2, color="#d95f02", label="Explicit bit-packed re-solve (1 s)")
    ax.set_yscale("log")
    ax.set_ylim(0.03, 18000)
    ax.set_xticks(x)
    ax.set_xticklabels(labels, rotation=24, ha="right")
    ax.set_ylabel("Median 5-min update latency (ms, log)")
    ax.set_title("C. Live 5-Min Replanning Latency (0 Mismatches)")
    for i, (im_v, mc_v, mi_v) in enumerate(zip(inc_ms, mem_csr, mem_imp)):
        ax.text(i - w2, im_v * 1.22, f"{im_v:.2f}", ha="center", va="bottom", fontsize=6.9, color="#0d5e46", fontweight="bold")
        ax.text(i, 1250, f"{mc_v/max(0.1,mi_v):.0f}x\nRAM", ha="center", va="center", fontsize=6.8, color="#444444")
    ax.legend(loc="upper right", fontsize=7.4)

    fig.suptitle(
        "Step 1: Implicit Backward Reachability vs. Explicit Time-Expanded Networks (All 7 Fires, 1 Core, Gate G1 = 0 Mismatches)",
        fontsize=11.5,
        fontweight="bold",
    )
    fig.text(
        0.5, -0.02,
        "Note: Model outputs on reconstructed fire timing in simulated scenarios. Panel C annotations show CSR TEN / Implicit peak traced memory ratio at H = 8 h, dt = 1 s.",
        ha="center", fontsize=8.0, style="italic", color="#444444",
    )
    out = FIG_DIR / "fig1_step1_reachability_speed_memory.png"
    fig.savefig(out, dpi=300, bbox_inches="tight")
    plt.close(fig)
    return out


def plot_fig2_step2_contraction(step2: dict[str, Any]) -> Path:
    fires = [f for f in FIRE_ORDER if f in step2["fires"]]
    labels = [FIRE_SHORT[f] for f in fires]

    fig, axes = plt.subplots(1, 2, figsize=(14.0, 5.2), constrained_layout=True)

    # Panel A: Lossless Stage 2A edge reduction (%) and joint flow speedup (x)
    ax = axes[0]
    x = np.arange(len(fires))
    red_deg2 = [100.0 * step2["fires"][f]["stage2a_lossless"]["G_deg2"]["edge_reduction_frac"] for f in fires]
    red_prun = [100.0 * step2["fires"][f]["stage2a_lossless"]["G_deg2_pruned"]["edge_reduction_frac"] for f in fires]
    spd_prun = [step2["fires"][f]["stage2a_lossless"]["G_deg2_pruned"]["flow_t0_speedup"] for f in fires]

    w = 0.34
    ax.bar(x - w / 2, red_deg2, width=w, color="#4c78a8", label="G_deg2 edge reduction (%)")
    ax.bar(x + w / 2, red_prun, width=w, color="#1b9e77", label="G_deg2_pruned edge reduction (%)")
    ax.set_ylim(0, 118)
    ax.set_xticks(x)
    ax.set_xticklabels(labels, rotation=22, ha="right")
    ax.set_ylabel("Directed road edge reduction (%, 0 s exact error)")
    ax.set_title("A. Stage 2A Lossless Contraction (0 s Error on 100% of Nodes)")

    ax2 = ax.twinx()
    ax2.spines["top"].set_visible(False)
    ax2.grid(False)
    ax2.plot(x + w / 2, spd_prun, color="#d95f02", marker="D", linewidth=2.0, markersize=6.5, label="Flow speedup (G_deg2_pruned, right)")
    ax2.set_yscale("log")
    ax2.set_ylim(1.0, 1600.0)
    ax2.set_ylabel("Joint max-flow solve speedup (x, log)", color="#b34d00")
    ax2.tick_params(axis="y", labelcolor="#b34d00")
    for i, sp in enumerate(spd_prun):
        ax2.text(i + w / 2, sp * 1.32, f"{sp:.1f}x", ha="center", va="bottom", fontsize=7.8, fontweight="bold", color="#b34d00")

    h1, l1 = ax.get_legend_handles_labels()
    h2, l2 = ax2.get_legend_handles_labels()
    ax.legend(h1 + h2, l1 + l2, loc="upper right", fontsize=7.9)

    # Panel B: Stage 2B Conservative Inner-Community Coarsening Pareto
    ax = axes[1]
    palette = {
        "camp_fire_2018": "#1f78b4",
        "palisades_2025": "#e31a1c",
        "eaton_2025": "#ff7f00",
        "uiseong_yeongdeok_2025": "#33a02c",
        "lahaina_2023": "#6a3d9a",
        "gangneung_2023": "#b15928",
    }
    for fid, col in palette.items():
        if fid not in step2["fires"]:
            continue
        rows = step2["fires"][fid]["stage2b_deg2_plus_town"]
        xs = [100.0 * r["edge_reduction_vs_full_frac"] for r in rows]
        ys = [max(0.01, r["warning_loss_p95_min"]) for r in rows]
        ax.plot(xs, ys, marker="o", linewidth=1.8, markersize=5.5, color=col, label=FIRE_SHORT[fid])
        for r, xv, yv in zip(rows, xs, ys):
            if r["radius_m"] == 500.0 and fid in ("camp_fire_2018", "eaton_2025", "uiseong_yeongdeok_2025"):
                dx, dy = (5, 5) if fid != "uiseong_yeongdeok_2025" else (-48, 8)
                ax.annotate(
                    f"500m ({r['warning_loss_p95_min']:.2f}m)",
                    (xv, yv),
                    textcoords="offset points",
                    xytext=(dx, dy),
                    fontsize=7.3,
                    color=col,
                )
            if r["radius_m"] == 1000.0 and fid == "lahaina_2023":
                ax.annotate(
                    "Lahaina 1000m\n(351m: spans fire front)",
                    (xv, yv),
                    textcoords="offset points",
                    xytext=(8, -14),
                    fontsize=7.4,
                    color=col,
                    fontweight="bold",
                )

    ax.axhline(2.0, color="#666666", linestyle=":", linewidth=1.2)
    ax.text(41.0, 2.35, "2-min p95 warning loss threshold", fontsize=7.6, color="#555555")
    ax.set_yscale("log")
    ax.set_ylim(0.007, 750)
    ax.set_xlim(39, 96)
    ax.set_xlabel("Total directed edge reduction vs. full OSM (%) [G_deg2_pruned + G_town(r)]")
    ax.set_ylabel("95th-percentile warning minutes lost (min, log; 0.01 = 0.00)")
    ax.set_title("B. Stage 2B Conservative Coarsening Pareto (0 Unsafe Overestimates)")
    ax.legend(loc="center right", fontsize=8.0)

    fig.suptitle(
        "Step 2: Two-Stage Spatial Contraction: Lossless Backbone Compression + Conservative Inner-Community Coarsening",
        fontsize=11.3,
        fontweight="bold",
    )
    fig.text(
        0.5, -0.02,
        "Note: Model outputs on reconstructed fire timing in simulated scenarios. Gate G1 verified: 0 s error on Stage 2A; 0 unsafe late-departure overestimates across all 7 fires x all radii.",
        ha="center", fontsize=8.0, style="italic", color="#444444",
    )
    out = FIG_DIR / "fig2_step2_contraction_pareto.png"
    fig.savefig(out, dpi=300, bbox_inches="tight")
    plt.close(fig)
    return out


def _select_camp_fire_threatened(rows: list[dict[str, Any]], cap_scale: float, top_n: int = 10) -> list[dict[str, Any]]:
    """Select real fire-threatened Paradise neighborhoods showing BOTH CTM queue shift & flow min-cut shift."""
    cand = [
        r for r in rows
        if r["fire_id"] == "camp_fire_2018"
        and abs(float(r["cap_scale"]) - cap_scale) < 1e-6
        and 0 < int(r["leave_by_alone_s"]) < 24000
        and int(r["leave_by_S1_ctm_s"]) >= 0
        and int(r["leave_by_flow_lex_s"]) >= 0
        and not str(r["village_or_neighborhood"]).startswith("ov:")
        and (float(r["minutes_earlier_S1_vs_alone"] or 0.0) >= 4.0)
    ]
    cand.sort(
        key=lambda r: (
            -float(r["minutes_earlier_S1_vs_alone"] or 0.0),
            -float(r["minutes_earlier_flow_vs_alone"] or 0.0),
            -float(r["population"]),
        )
    )
    picked: list[dict[str, Any]] = []
    seen: set[str] = set()
    for r in cand:
        nm = str(r["village_or_neighborhood"])
        if nm in seen:
            continue
        seen.add(nm)
        picked.append(r)
        if len(picked) >= top_n:
            break
    picked.sort(key=lambda r: int(r["leave_by_alone_s"]))
    return picked


def _select_uiseong_villages(rows: list[dict[str, Any]], top_n: int = 10) -> list[dict[str, Any]]:
    """Mix of fire-threatened Uiseong front-line villages (14:40-19:45 KST) and top Andong bottleneck hubs."""
    base = [
        r for r in rows
        if r["fire_id"] == "uiseong_yeongdeok_2025"
        and abs(float(r["cap_scale"]) - 1.0) < 1e-6
        and int(r["leave_by_alone_s"]) > 0
        and int(r["leave_by_S1_ctm_s"]) >= 0
        and int(r["leave_by_flow_lex_s"]) >= 0
        and not str(r["village_or_neighborhood"]).startswith(("nursing_home", "social_facility"))
    ]
    threatened = [r for r in base if int(r["leave_by_alone_s"]) < 25000]
    threatened.sort(key=lambda r: int(r["leave_by_alone_s"]))
    hubs = [r for r in base if int(r["leave_by_alone_s"]) >= 25000]
    hubs.sort(key=lambda r: (-float(r["minutes_earlier_flow_vs_alone"] or 0.0), -float(r["population"])))

    picked: list[dict[str, Any]] = []
    seen: set[str] = set()
    for grp, lim in ((threatened, 5), (hubs, top_n - 5)):
        cnt = 0
        for r in grp:
            nm = str(r["village_or_neighborhood"])
            if nm in seen:
                continue
            seen.add(nm)
            picked.append(r)
            cnt += 1
            if cnt >= lim:
                break
    picked.sort(key=lambda r: int(r["leave_by_alone_s"]))
    return picked


def plot_fig3_clock_time_shifts(csv_rows: list[dict[str, Any]]) -> Path:
    fig, axes = plt.subplots(1, 2, figsize=(16.5, 6.7))
    fig.subplots_adjust(left=0.14, right=0.98, top=0.83, bottom=0.11, wspace=0.36)

    panels = [
        (
            axes[0],
            _select_camp_fire_threatened(csv_rows, 1.0, top_n=10),
            8.0,
            "PST",
            "A. Camp Fire 2018 Fire-Threatened Paradise Zones (08:00 PST, cap = 1.0)",
        ),
        (
            axes[1],
            _select_uiseong_villages(csv_rows, top_n=10),
            14.0,
            "KST",
            "B. Uiseong-Andong 2025 Front-Line Villages & High-Demand Hubs (14:00 KST)",
        ),
    ]

    legend_handles = None
    legend_labels = None
    for ax, picked, h0, tz, title in panels:
        y = np.arange(len(picked))[::-1]
        ylabels: list[str] = []
        xmax_data = h0
        for idx, r in enumerate(picked):
            yi = y[idx]
            lf_h = h0 + int(r["leave_by_alone_s"]) / 3600.0
            l1_h = h0 + int(r["leave_by_S1_ctm_s"]) / 3600.0
            l3_h = h0 + int(r["leave_by_S3_ctm_s"]) / 3600.0
            lfl_h = h0 + int(r["leave_by_flow_lex_s"]) / 3600.0
            xmax_data = max(xmax_data, lf_h)

            lo_h = min(lf_h, l1_h, l3_h, lfl_h)
            ax.plot([lo_h, lf_h], [yi, yi], color="#c0c0c0", linewidth=2.4, zorder=1)
            if l3_h > l1_h + 0.015:
                ax.plot([l1_h, l3_h], [yi, yi], color="#1b9e77", linewidth=3.8, alpha=0.9, zorder=2)

            ax.scatter([lf_h], [yi], color="#2b8cbe", s=74, zorder=4, label="Leave-by alone (free-flow)" if idx == 0 else None)
            ax.scatter([l3_h], [yi], color="#1b9e77", marker="s", s=58, zorder=5, label="Leave-by S3 dispersed (CTM)" if idx == 0 else None)
            ax.scatter([l1_h], [yi], color="#e31a1c", marker="v", s=66, zorder=6, label="Leave-by S1 uncoordinated (CTM)" if idx == 0 else None)
            ax.scatter([lfl_h], [yi], color="#7570b3", marker="D", s=54, zorder=5, label="Joint flow min-cut bound (L_flow_lex)" if idx == 0 else None)

            bneck = _romanize_safe(str(r["controlling_bottleneck_road"]))
            if len(bneck) > 16:
                bneck = bneck[:14] + ".."
            sh_s1 = float(r["minutes_earlier_S1_vs_alone"] or 0.0)
            sh_fl = float(r["minutes_earlier_flow_vs_alone"] or 0.0)
            ax.text(
                lf_h + 0.14,
                yi,
                f"-{int(round(sh_s1))}m S1 | -{int(round(sh_fl))}m cut ({bneck})",
                va="center",
                ha="left",
                fontsize=7.5,
                color="#222222",
            )

            raw_nm = _romanize_safe(str(r["village_or_neighborhood"]))
            if len(raw_nm) > 28:
                raw_nm = raw_nm[:26] + ".."
            pop_i = int(round(float(r["population"])))
            ylabels.append(f"{raw_nm}\n(pop {pop_i:,})")

        if legend_handles is None:
            legend_handles, legend_labels = ax.get_legend_handles_labels()

        ax.set_yticks(y)
        ax.set_yticklabels(ylabels, fontsize=8.0)
        pad_r = 2.6 if tz == "PST" else 3.2
        ax.set_xlim(h0 - 0.25, xmax_data + pad_r)
        xticks = np.arange(math.floor(h0), math.ceil(xmax_data + 1.5), 1.0)
        ax.set_xticks(xticks)
        ax.set_xticklabels([f"{int(t)%24:02d}:00" for t in xticks], fontsize=8.3)
        ax.set_xlabel(f"Local clock time ({tz})")
        ax.set_title(title)

    if legend_handles and legend_labels:
        fig.legend(
            legend_handles,
            legend_labels,
            loc="upper center",
            bbox_to_anchor=(0.54, 0.935),
            ncol=4,
            fontsize=8.8,
            frameon=True,
        )

    fig.suptitle(
        "Step 3: Alone vs. Shared-Traffic Leave-By Clock Times (Camp Fire 2018 & Uiseong-Andong 2025)",
        y=0.985,
        fontsize=11.8,
        fontweight="bold",
    )
    fig.text(
        0.54, 0.015,
        "Note: Model outputs on reconstructed fire timing in simulated scenarios. Annotations show CTM S1 shift | joint capacity min-cut shift (controlling bottleneck road).",
        ha="center", fontsize=8.1, style="italic", color="#444444",
    )
    out = FIG_DIR / "fig3_step3_clock_time_shifts.png"
    fig.savefig(out, dpi=300, bbox_inches="tight")
    plt.close(fig)
    return out


def plot_fig4_ctm_replay_and_nist(step3: dict[str, Any]) -> Path:
    arms = step3["arms"]
    fig, axes = plt.subplots(1, 2, figsize=(15.4, 5.4), constrained_layout=True)

    # Panel A: Closed-loop CTM physical replay arrival rate (%) across schedules (including S3_L_flow!)
    ax = axes[0]
    arm_keys = [
        ("camp_fire_2018_cap1p0", "Camp '18\n(cap 1.0)"),
        ("camp_fire_2018_cap0p76", "Camp '18\n(cap 0.76)"),
        ("uiseong_yeongdeok_2025_cap1p0", "Uiseong '25"),
        ("palisades_2025_cap1p0", "Palisades '25"),
        ("eaton_2025_cap1p0", "Eaton '25"),
        ("lahaina_2023_cap1p0", "Lahaina '23"),
        ("uljin_samcheok_2022_cap1p0", "Uljin '22"),
        ("gangneung_2023_cap1p0", "Gangneung '23"),
    ]
    present = [(k, lbl) for k, lbl in arm_keys if k in arms]
    x = np.arange(len(present))
    w = 0.145

    series = [
        ("S1_L_free", "S1 by L_free (naive)", "#d73027"),
        ("S1_L_CTM", "S1 by L_CTM", "#fdae61"),
        ("S1_L_flow", "S1 by L_flow (cut)", "#7570b3"),
        ("S3_L_CTM", "S3 dispersed by L_CTM", "#66c2a5"),
        ("S4_L_CTM", "S4 gated prio by L_CTM", "#2b8cbe"),
        ("S3_L_flow", "S3 dispersed by L_flow (best)", "#006837"),
    ]
    for idx, (rkey, lbl, col) in enumerate(series):
        vals = [100.0 * float(arms[k]["ctm_closed_loop_replays"][rkey]["arrival_rate"]) for k, _ in present]
        ax.bar(x + (idx - 2.5) * w, vals, width=w, color=col, edgecolor="#222222", linewidth=0.35, label=lbl)

    ax.set_ylim(0, 122)
    ax.set_xticks(x)
    ax.set_xticklabels([lbl for _, lbl in present], fontsize=8.0)
    ax.set_ylabel("Vehicles arriving at shelters within H (%)")
    ax.set_title("A. Closed-Loop CTM Physical Replay Across Departure Schedules")
    ax.legend(loc="upper center", ncol=3, fontsize=7.3)

    # Panel B: Camp Fire NIST TN 2252 recorded travel-time anchors vs CTM S1/S3
    ax = axes[1]
    c10 = arms.get("camp_fire_2018_cap1p0", {}).get("camp_nist_tn2252_comparison")
    c76 = arms.get("camp_fire_2018_cap0p76", {}).get("camp_nist_tn2252_comparison")
    if c10 and c76:
        r10 = c10["nist_travel_time_comparison"]
        r76 = {r["corridor"]: r for r in c76["nist_travel_time_comparison"]}
        short_c = {
            "Clark_Wagstaff_to_Skyway_Neal_TD058": "Clark/Wagstaff\n-> Skyway/Neal\n(TD-058)",
            "Bille_Skyway_to_PPD_TD078": "Bille/Skyway\n-> PPD\n(TD-078)",
            "Bille_Pentz_to_Clark_TD042": "Bille Rd\nPentz -> Clark\n(TD-042)",
            "Neal_Rd_Wayland_to_99": "Neal Rd\nWayland -> 99\n(Table 25)",
            "Skyway_lower_Neal_to_Chico": "Lower Skyway\n-> Chico\n(Contraflow)",
        }
        xc = np.arange(len(r10))
        wc = 0.20
        obs = [float(r["observed_travel_min"] or 0.0) for r in r10]
        s1_10 = [float(r["S1_peak_min"] or 0.0) for r in r10]
        s1_76 = [float(r76[r["corridor"]]["S1_peak_min"] or 0.0) for r in r10]
        s3_76 = [float(r76[r["corridor"]]["S3_peak_min"] or 0.0) for r in r10]

        ax.bar(xc - 1.5 * wc, obs, width=wc, color="#222222", label="NIST TN 2252 recorded")
        ax.bar(xc - 0.5 * wc, s1_10, width=wc, color="#e31a1c", alpha=0.84, label="CTM S1 peak (cap = 1.0)")
        ax.bar(xc + 0.5 * wc, s1_76, width=wc, color="#ff7f00", label="CTM S1 peak (cap = 0.76 LOFO)")
        ax.bar(xc + 1.5 * wc, s3_76, width=wc, color="#1b9e77", label="CTM S3 dispersed (cap = 0.76)")
        ax.set_ylim(0, 142)
        ax.set_xticks(xc)
        ax.set_xticklabels([short_c.get(r["corridor"], r["corridor"]) for r in r10], fontsize=7.8)
        ax.set_ylabel("Corridor travel time (minutes)")
        ax.set_title("B. Camp Fire 2018 NIST TN 2252 Travel-Time Anchor Comparison")
        ax.legend(loc="upper right", fontsize=7.8)
    else:
        ax.text(0.5, 0.5, "Camp Fire NIST comparison unavailable", ha="center", va="center")

    fig.suptitle(
        "Step 3: Hydrodynamic CTM Closed-Loop Physical Replay & Camp Fire NIST TN 2252 Anchor Comparison",
        fontsize=11.3,
        fontweight="bold",
    )
    fig.text(
        0.5, -0.02,
        "Note: Model outputs on reconstructed fire timing in simulated scenarios. All CTM replays verified mass_err < 1e-12 and 0 FIFO violations (Gate G2).",
        ha="center", fontsize=8.0, style="italic", color="#444444",
    )
    out = FIG_DIR / "fig4_step3_ctm_closed_loop_replay.png"
    fig.savefig(out, dpi=300, bbox_inches="tight")
    plt.close(fig)
    return out


def main() -> None:
    _setup_style()
    FIG_DIR.mkdir(parents=True, exist_ok=True)

    step1 = json.loads((RES_DIR / "summary_step1_speed.json").read_text(encoding="utf-8"))
    step2 = json.loads((RES_DIR / "summary_step2_contraction.json").read_text(encoding="utf-8"))
    step3 = json.loads((RES_DIR / "summary_step3_traffic_leave_by.json").read_text(encoding="utf-8"))
    with open(RES_DIR / "village_clock_time_examples.csv", encoding="utf-8") as fh:
        csv_rows = list(csv.DictReader(fh))

    p1 = plot_fig1_step1_speed_memory(step1)
    p2 = plot_fig2_step2_contraction(step2)
    p3 = plot_fig3_clock_time_shifts(csv_rows)
    p4 = plot_fig4_ctm_replay_and_nist(step3)
    print("Generated 300-DPI figures:")
    for p in (p1, p2, p3, p4):
        print(f"  {p} ({p.stat().st_size / 1024:.1f} KiB)")


if __name__ == "__main__":
    main()
