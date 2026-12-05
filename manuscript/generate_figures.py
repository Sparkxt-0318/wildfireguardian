#!/usr/bin/env python3
"""Generate 4 publication-ready matplotlib figures directly from audited Experiment I & II JSONs."""
from __future__ import annotations

import json
from pathlib import Path
import numpy as np
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

ROOT = Path("/Users/jp/Desktop/wfg-exp-coupled-defense")
RESULTS = ROOT / "results"
OUT = ROOT / "manuscript" / "figures"
OUT.mkdir(parents=True, exist_ok=True)

plt.rcParams.update({
    "font.family": "DejaVu Sans",
    "font.size": 9.5,
    "axes.titlesize": 10.5,
    "axes.titleweight": "bold",
    "axes.labelsize": 9.5,
    "xtick.labelsize": 8.5,
    "ytick.labelsize": 8.5,
    "legend.fontsize": 8.2,
    "axes.spines.top": False,
    "axes.spines.right": False,
    "figure.dpi": 300,
    "savefig.dpi": 300,
    "savefig.bbox": "tight",
})

NAVY = "#1F4E79"
BLUE = "#2E75B6"
TEAL = "#1B7A6E"
AMBER = "#D97706"
CRIMSON = "#B91C1C"
SLATE = "#475569"


def save_fig(fig: plt.Figure, stem: str) -> None:
    fig.savefig(OUT / f"{stem}.png", dpi=300)
    fig.savefig(OUT / f"{stem}.pdf")
    plt.close(fig)


def make_fig1_scaling() -> None:
    d = json.loads((RESULTS / "exp1_scaling_laws.json").read_text())
    syn = d["synthetic_benchmarks"]
    real = d["real_event_benchmarks"]
    fits = d["scaling_fits_synthetic"]

    edges = np.array([r["n_edges"] for r in syn], dtype=float)

    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(10.5, 4.1))

    colors_k = {"1": TEAL, "2": BLUE, "3": CRIMSON}
    markers_k = {"1": "o", "2": "s", "3": "^"}

    for k in ["1", "2", "3"]:
        p3_t = np.array([r["by_k"][k]["p3_warm_median_s"] for r in syn])
        p2_t = np.array([r["by_k"][k]["p2_full_s"] for r in syn])
        exp_p3 = fits[k]["p3_warm_time_vs_E"]["exponent"]
        exp_p2 = fits[k]["p2_full_time_vs_E"]["exponent"]

        ax1.loglog(edges, p3_t, marker=markers_k[k], color=colors_k[k], lw=2.0, ms=5.5,
                   label=f"P3 (k={k}): $E^{{{exp_p3:.2f}}}$")
        if k in ("2", "3"):
            ax1.loglog(edges, p2_t, marker=markers_k[k], color=colors_k[k], lw=1.4, ms=4.5,
                       ls="--", alpha=0.7, label=f"P2-Exact (k={k}): $E^{{{exp_p2:.2f}}}$")

    # Real-event anchors placed cleanly in whitespace
    for r, lbl, tx, ty, use_p2 in [
        (real[0], "Camp Fire 08:30\n(k=3: 32,288×)", 5800, 0.0018, False),
        (real[1], "Uiseong 12:00\n(k=3: 3,379×)", 14000, 115.0, True),
    ]:
        e_r = r["n_edges"]
        p3_r = r["by_k"]["3"]["p3_warm_median_s"]
        p2_r = r["by_k"]["3"]["p2_full_s"]
        ax1.scatter([e_r], [p3_r], marker="*", s=130, color="#111827", zorder=6)
        ax1.scatter([e_r], [p2_r], marker="D", s=42, color="#111827", facecolors="none", lw=1.3, zorder=6)
        ax1.plot([e_r, e_r], [p3_r, p2_r], color="#111827", ls=":", lw=1.0, alpha=0.65)
        ax1.annotate(
            lbl, xy=(e_r, p2_r if use_p2 else p3_r), xytext=(tx, ty),
            fontsize=7.5, color="#111827", fontweight="bold",
            bbox=dict(boxstyle="round,pad=0.22", facecolor="white", edgecolor="#CBD5E1", alpha=0.95),
            arrowprops=dict(arrowstyle="->", color="#334155", lw=0.9),
        )

    ax1.set_title("(a) Runtime Scaling: P3 vs. Incremental P2-Exact")
    ax1.set_xlabel("Directed Road Edges ($|E|$)")
    ax1.set_ylabel("Single-Core Wall Time (seconds)")
    ax1.grid(True, which="both", ls=":", alpha=0.35)
    ax1.legend(loc="upper left", frameon=True, facecolor="white", framealpha=0.92, ncol=1)

    for k in ["1", "2", "3"]:
        mem = np.array([r["by_k"][k]["p3_peak_mem_mb"] for r in syn])
        exp_m = fits[k]["p3_peak_mem_vs_E"]["exponent"]
        ax2.loglog(edges, mem, marker=markers_k[k], color=colors_k[k], lw=2.0, ms=5.5,
                   label=f"P3 Peak Heap (k={k}): $E^{{{exp_m:.2f}}}$")

    for r in real:
        ax2.scatter([r["n_edges"]], [r["by_k"]["3"]["p3_peak_mem_mb"]],
                    marker="*", s=125, color="#111827", zorder=6)
    ax2.annotate("Real events (k=3)\n44–84 MB", xy=(38000, 62), xytext=(11000, 190),
                 fontsize=7.8, color="#111827", fontweight="bold",
                 bbox=dict(boxstyle="round,pad=0.22", facecolor="white", edgecolor="#CBD5E1", alpha=0.95),
                 arrowprops=dict(arrowstyle="->", color="#475569", lw=0.8))

    ax2.set_title("(b) P3 Peak Python Heap Scaling (tracemalloc)")
    ax2.set_xlabel("Directed Road Edges ($|E|$)")
    ax2.set_ylabel("Peak Memory (MB)")
    ax2.grid(True, which="both", ls=":", alpha=0.35)
    ax2.legend(loc="upper left", frameon=True, facecolor="white", framealpha=0.92)

    fig.tight_layout(w_pad=2.2)
    save_fig(fig, "fig1_scaling_laws")


def make_fig2_ctm() -> None:
    d = json.loads((RESULTS / "exp2_ctm_vs_bpr.json").read_text())
    agg = d["aggregate"]

    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(10.5, 4.1))

    labels_a = [
        "Early Pessimism:\nLeave-By Underest.\n(>60s, n=997)",
        "Peak-Surge Optimism:\n1.5× Shock PNR Overest.\n(>60s, n=762)",
        "False Zero-Exposure\nSafe Trips\n(n=762)",
    ]
    vals_a = [
        agg["bpr_4x_vs_ctm_leave_by"]["underestimates_pct"],
        100.0 * agg["pnr_entrapment_discrepancy_4x_vs_ctm_1_5x_shock"]["bpr_overestimates_pnr_gt60s"]
        / agg["pnr_entrapment_discrepancy_4x_vs_ctm_1_5x_shock"]["checked"],
        100.0 * agg["pnr_entrapment_discrepancy_4x_vs_ctm_1_5x_shock"]["bpr_4x_safe_but_ctm_exposed"]
        / agg["pnr_entrapment_discrepancy_4x_vs_ctm_1_5x_shock"]["checked"],
    ]
    cols_a = [BLUE, CRIMSON, AMBER]
    bars = ax1.bar(np.arange(len(vals_a)), vals_a, width=0.55, color=cols_a, edgecolor="#1E293B", lw=0.7)
    for b, v in zip(bars, vals_a):
        ax1.text(b.get_x() + b.get_width() / 2, v + 2.0, f"{v:.1f}%", ha="center", va="bottom",
                 fontweight="bold", fontsize=9.0)
    ax1.set_xticks(np.arange(len(labels_a)))
    ax1.set_xticklabels(labels_a, fontsize=8.0)
    ax1.set_ylim(0, 112)
    ax1.set_ylabel("Share of Villages / Trips (%)")
    ax1.set_title("(a) Dual Bias of Static BPR (4×) vs. Dynamic CTM")
    ax1.grid(axis="y", ls=":", alpha=0.4)
    ax1.text(0.5, 0.97,
             "Replaying BPR-4× fleet plans on nominal CTM:\n4 physical entrapments, -104 resident pickups",
             transform=ax1.transAxes, ha="center", va="top", fontsize=7.9,
             bbox=dict(boxstyle="round,pad=0.30", facecolor="#FEF2F2", edgecolor=CRIMSON, lw=0.8))

    delays = ["0 min\n(Instant)", "10 min\n(600 s)", "20 min\n(1,200 s)"]
    x = np.arange(len(delays))
    q_red = [
        agg["mean_peak_queue_reduction_pct"]["0"],
        agg["mean_peak_queue_reduction_pct"]["600"],
        agg["mean_peak_queue_reduction_pct"]["1200"],
    ]
    base_res = agg["total_pickups_across_12_snapshots"]["ctm_base"]
    pol_gain = [
        agg["total_pickups_across_12_snapshots"]["ctm_police_setup_0s"] - base_res,
        agg["total_pickups_across_12_snapshots"]["ctm_police_setup_600s"] - base_res,
        agg["total_pickups_across_12_snapshots"]["ctm_police_setup_1200s"] - base_res,
    ]

    w = 0.34
    ax2_r = ax2.twinx()
    ax2_r.spines["top"].set_visible(False)

    b1 = ax2.bar(x - w / 2, pol_gain, width=w, color=NAVY, label="Dynamic Police Gain (+Residents)")
    b2 = ax2_r.bar(x + w / 2, q_red, width=w, color=TEAL, alpha=0.88, label="Mean Peak Queue Relief (%)")

    for b, v in zip(b1, pol_gain):
        ax2.text(b.get_x() + b.get_width() / 2, v + 3, f"+{v}", ha="center", va="bottom",
                 fontweight="bold", fontsize=8.5, color=NAVY)
    for b, v in zip(b2, q_red):
        ax2_r.text(b.get_x() + b.get_width() / 2, v + 0.35, f"{v:.1f}%", ha="center", va="bottom",
                   fontweight="bold", fontsize=8.5, color=TEAL)

    ax2.set_xticks(x)
    ax2.set_xticklabels(delays)
    ax2.set_xlabel("Police Contraflow Setup Delay ($\\tau_{\\mathrm{setup}}$)")
    ax2.set_ylabel("Additional Certified Residents Picked Up", color=NAVY)
    ax2_r.set_ylabel("Mean Peak Arterial Queue Reduction (%)", color=TEAL)
    ax2.set_ylim(0, 158)
    ax2_r.set_ylim(0, 15.8)
    ax2.set_title("(b) Erosion of Police Contraflow Under Setup Lag")
    ax2.grid(axis="y", ls=":", alpha=0.35)

    lines1, labels1 = ax2.get_legend_handles_labels()
    lines2, labels2 = ax2_r.get_legend_handles_labels()
    ax2.legend(lines1 + lines2, labels1 + labels2, loc="upper right", frameon=True, facecolor="white")

    fig.tight_layout(w_pad=2.4)
    save_fig(fig, "fig2_ctm_vs_bpr")


def make_fig3_ensemble() -> None:
    d = json.loads((RESULTS / "exp2_ensemble_300worlds.json").read_text())
    cal = d["aggregate_300_worlds"]
    oos = d["aggregate_120_oos_worlds"]

    order = [
        ("E4_siloed_human", "E4\nSiloed\nHuman"),
        ("E1_det_nominal", "E1\nNominal\n(1.0× BPR)"),
        ("E2_sprint6_3speed", "E2\nStatic 3-Spd\nPNR"),
        ("E3_cc95_ctm_smoke", "E3 (95%)\nCTM+Smoke"),
        ("E3_cc100_ctm_smoke", "E3 (100%)\nQuantile+Gr"),
    ]
    x = np.arange(len(order))
    w = 0.35

    cal_rates = [100.0 * cal[k]["zero_entrapment_rate"] for k, _ in order]
    cal_lo = [100.0 * (cal[k]["zero_entrapment_rate"] - cal[k]["zero_entrapment_ci95"][0]) for k, _ in order]
    cal_hi = [100.0 * (cal[k]["zero_entrapment_ci95"][1] - cal[k]["zero_entrapment_rate"]) for k, _ in order]

    oos_rates = [100.0 * oos[k]["zero_entrapment_rate"] for k, _ in order]
    oos_lo = [100.0 * (oos[k]["zero_entrapment_rate"] - oos[k]["zero_entrapment_ci95"][0]) for k, _ in order]
    oos_hi = [100.0 * (oos[k]["zero_entrapment_ci95"][1] - oos[k]["zero_entrapment_rate"]) for k, _ in order]

    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(10.8, 4.2))

    ax1.bar(x - w / 2, cal_rates, width=w, color=BLUE, yerr=[cal_lo, cal_hi],
            capsize=3, error_kw={"lw": 1.0}, label="Calibration (300 worlds)")
    ax1.bar(x + w / 2, oos_rates, width=w, color=TEAL, yerr=[oos_lo, oos_hi],
            capsize=3, error_kw={"lw": 1.0}, label="Held-Out OOS (120 worlds)")

    for idx, (cv, ov) in enumerate(zip(cal_rates, oos_rates)):
        ax1.text(idx + w / 2, ov + oos_hi[idx] + 1.8, f"{ov:.1f}%", ha="center", va="bottom",
                 fontsize=7.8, fontweight="bold", color="#0F172A")

    ax1.set_xticks(x)
    ax1.set_xticklabels([lbl for _, lbl in order], fontsize=8.0)
    ax1.set_ylim(0, 114)
    ax1.set_ylabel("Zero-Entrapment Survival Rate (%)")
    ax1.set_title("(a) Zero-Entrapment Rate (95% Wilson CIs)")
    ax1.grid(axis="y", ls=":", alpha=0.35)
    ax1.legend(loc="upper left", frameon=True, facecolor="white")

    oos_res = [oos[k]["realized_residents_mean_sum_12snaps"] for k, _ in order]
    oos_gap = [oos[k]["optimism_gap_pct"] for k, _ in order]

    ax2_r = ax2.twinx()
    ax2_r.spines["top"].set_visible(False)

    bars2 = ax2.bar(x, oos_res, width=0.52, color=[SLATE, AMBER, BLUE, "#2B8A78", NAVY], alpha=0.92,
                    label="OOS Realized Residents (12-snap sum)")
    ax2_r.plot(x, oos_gap, color=CRIMSON, marker="o", lw=2.0, ms=6.0,
               label="OOS Optimism Gap (%)")

    for b, v in zip(bars2, oos_res):
        ax2.text(b.get_x() + b.get_width() / 2, v + 18, f"{v:.0f}", ha="center", va="bottom",
                 fontsize=8.0, fontweight="bold", color="#0F172A")
    for xi, g in zip(x, oos_gap):
        ax2_r.text(xi, g + 4.0, f"{g:.1f}%", ha="center", va="bottom", fontsize=7.6,
                   fontweight="bold", color=CRIMSON,
                   bbox=dict(boxstyle="round,pad=0.14", facecolor="white", edgecolor="none", alpha=0.86))

    ax2.set_xticks(x)
    ax2.set_xticklabels([lbl for _, lbl in order], fontsize=8.0)
    ax2.set_ylim(0, 990)
    ax2_r.set_ylim(0, 90)
    ax2.set_ylabel("Mean OOS Realized Residents Picked Up")
    ax2_r.set_ylabel("Planning Optimism Gap (%)", color=CRIMSON)
    ax2.set_title("(b) Held-Out OOS Throughput vs. Optimism Gap")
    ax2.grid(axis="y", ls=":", alpha=0.35)

    h1, l1 = ax2.get_legend_handles_labels()
    h2, l2 = ax2_r.get_legend_handles_labels()
    ax2.legend(h1 + h2, l1 + l2, loc="upper right", frameon=True, facecolor="white", fontsize=7.8)

    fig.tight_layout(w_pad=2.3)
    save_fig(fig, "fig3_ensemble_survival")


def make_fig4_breakdown() -> None:
    d = json.loads((RESULTS / "exp2_breakdown_sweep.json").read_text())
    spots = d["spotting_distances_m"]
    smokes = [0, 25, 50, 70]

    def build_matrix(policy_key: str) -> np.ndarray:
        mat = np.zeros((len(spots), len(smokes)))
        for cell in d["grid"]:
            i = spots.index(cell["spot_dist_m"])
            j = smokes.index(cell["smoke_reduction_pct"])
            mat[i, j] = 100.0 * cell["oos_100w"][policy_key]["entrapment_prob"]
        return mat

    m_e2 = build_matrix("E2_sprint6_static_pnr")
    m_nogr = build_matrix("E3_ens_pnr_no_green")
    m_gr = build_matrix("E3_green_plus_ens_pnr")

    fig, axes = plt.subplots(1, 3, figsize=(11.2, 3.6), sharey=True)
    panels = [
        (axes[0], m_e2, "(a) E2: Static 2.0× PNR\n(Pooled OOS: 17.00%)"),
        (axes[1], m_nogr, "(b) E3: Ensemble PNR Only\n(Pooled OOS: 1.50%)"),
        (axes[2], m_gr, "(c) E3: Green Pre-Stage + Ens. PNR\n(Pooled OOS: 0.44%)"),
    ]

    im = None
    for ax, mat, title in panels:
        im = ax.imshow(mat, cmap="YlOrRd", vmin=0.0, vmax=25.0, aspect="auto")
        ax.set_xticks(np.arange(len(smokes)))
        ax.set_xticklabels(["0%" if s == 0 else f"-{s}%" for s in smokes])
        ax.set_yticks(np.arange(len(spots)))
        ax.set_yticklabels([f"{s} m" for s in spots])
        ax.set_xlabel("Smoke Speed Reduction")
        ax.set_title(title, fontsize=9.5)
        for i in range(len(spots)):
            for j in range(len(smokes)):
                val = mat[i, j]
                txt_col = "white" if val >= 14.0 else "#111827"
                ax.text(j, i, f"{val:.0f}%", ha="center", va="center",
                        color=txt_col, fontweight="bold", fontsize=9.0)

    axes[0].set_ylabel("Max Ember Spotting Distance")
    cbar = fig.colorbar(im, ax=axes, fraction=0.024, pad=0.02)
    cbar.set_label("OOS Entrapment Probability (%)")

    save_fig(fig, "fig4_breakdown_heatmaps")


def make_fig5_exp3() -> None:
    d_conv = json.loads((RESULTS / "exp3_ensemble_convergence.json").read_text())["pooled_800_oos"]
    d_cl = json.loads((RESULTS / "exp3_closed_loop_replanning.json").read_text())["aggregate_120_oos"]
    d_topo = json.loads((RESULTS / "exp3_topology_generalization.json").read_text())["pooled_30_oos_worlds"]

    fig, (ax1, ax2, ax3) = plt.subplots(1, 3, figsize=(12.2, 3.9))

    # Panel A: Scenario-Optimization Convergence (800 OOS worlds)
    m_keys = [
        ("E2_static_M0", "E2\n(M=0)"),
        ("E3_cc100_M10", "M=10"),
        ("E3_cc100_M25", "M=25"),
        ("E3_cc100_M50", "M=50"),
        ("E3_cc100_M100", "M=100"),
    ]
    x1 = np.arange(len(m_keys))
    ent_pct = [100.0 * d_conv[k]["oos_entrapment_rate"] for k, _ in m_keys]
    res_sum = [d_conv[k]["oos_realized_residents_sum_4snaps"] for k, _ in m_keys]

    ax1_r = ax1.twinx()
    ax1_r.spines["top"].set_visible(False)
    bars1 = ax1.bar(x1, ent_pct, width=0.52, color=[CRIMSON, AMBER, AMBER, TEAL, TEAL], alpha=0.9,
                    label="OOS Entrapment (%)")
    ax1_r.plot(x1, res_sum, color=NAVY, marker="o", lw=2.0, ms=5.5, label="OOS Realized Res.")
    for b, v in zip(bars1, ent_pct):
        ax1.text(b.get_x() + b.get_width() / 2, v + 0.55, f"{v:.2f}%" if v < 5 else f"{v:.1f}%",
                 ha="center", va="bottom", fontsize=7.5, fontweight="bold", color="#111827")
    for xi, r in zip(x1, res_sum):
        ax1_r.text(xi, r + 9, f"{r:.0f}", ha="center", va="bottom", fontsize=7.4,
                   fontweight="bold", color=NAVY)
    ax1.set_xticks(x1)
    ax1.set_xticklabels([lbl for _, lbl in m_keys], fontsize=7.8)
    ax1.set_ylim(0, 22.5)
    ax1_r.set_ylim(140, 265)
    ax1.set_ylabel("OOS Entrapment Rate (%, 800w)")
    ax1_r.set_ylabel("OOS Realized Residents", color=NAVY)
    ax1.set_title("(a) Sample Complexity (800 OOS)")
    ax1.grid(axis="y", ls=":", alpha=0.35)

    # Panel B: Closed-Loop Replanning (120 OOS worlds)
    cl_keys = [
        ("OpenLoop_E2", "OL\nE2"),
        ("ClosedLoop_E2_300s", "CL-5m\nE2"),
        ("OpenLoop_E3_cc100", "OL\nE3"),
        ("ClosedLoop_E3_600s", "CL-10m\nE3"),
        ("ClosedLoop_E3_300s", "CL-5m\nE3"),
    ]
    x2 = np.arange(len(cl_keys))
    ze_cl = [100.0 * d_cl[k]["oos_zero_entrapment_rate"] for k, _ in cl_keys]
    ent_cnt = [d_cl[k]["oos_total_entrapments"] for k, _ in cl_keys]
    bars2 = ax2.bar(x2, ze_cl, width=0.55, color=[CRIMSON, AMBER, BLUE, TEAL, NAVY], alpha=0.92)
    for b, v, ec in zip(bars2, ze_cl, ent_cnt):
        ax2.text(b.get_x() + b.get_width() / 2, v + 1.4, f"{v:.1f}%\n({ec} ent.)",
                 ha="center", va="bottom", fontsize=7.3, fontweight="bold", color="#111827")
    ax2.set_xticks(x2)
    ax2.set_xticklabels([lbl for _, lbl in cl_keys], fontsize=7.8)
    ax2.set_ylim(80, 108.5)
    ax2.set_ylabel("OOS Zero-Entrapment (%, 120w)")
    ax2.set_title("(b) Closed-Loop Replanning (179ms med)")
    ax2.grid(axis="y", ls=":", alpha=0.35)

    # Panel C: Cross-Topology Generalization (3x20k archetypes, 30 OOS worlds)
    tp_keys = [
        ("E4_siloed_human", "E4\nHuman"),
        ("E1_det_nominal", "E1\nNom."),
        ("E2_sprint6_3speed", "E2\nStatic"),
        ("E3_cc100_ctm_smoke", "E3\n(100%)"),
    ]
    x3 = np.arange(len(tp_keys))
    ze_tp = [100.0 * d_topo[k]["zero_entrapment_rate"] for k, _ in tp_keys]
    res_tp = [d_topo[k]["realized_residents_sum"] for k, _ in tp_keys]
    bars3 = ax3.bar(x3, ze_tp, width=0.52, color=[SLATE, AMBER, BLUE, TEAL], alpha=0.92)
    for b, v, r in zip(bars3, ze_tp, res_tp):
        ax3.text(b.get_x() + b.get_width() / 2, v + 2.2, f"{v:.0f}%\n({r:.0f} res)",
                 ha="center", va="bottom", fontsize=7.4, fontweight="bold", color="#111827")
    ax3.set_xticks(x3)
    ax3.set_xticklabels([lbl for _, lbl in tp_keys], fontsize=8.0)
    ax3.set_ylim(0, 120)
    ax3.set_ylabel("OOS Zero-Entrapment (%, 30w)")
    ax3.set_title("(c) 3×20k-Edge Cross-Topology OOS")
    ax3.grid(axis="y", ls=":", alpha=0.35)

    fig.tight_layout(w_pad=2.0)
    save_fig(fig, "fig5_exp3_reviewer_proof")


if __name__ == "__main__":
    make_fig1_scaling()
    make_fig2_ctm()
    make_fig3_ensemble()
    make_fig4_breakdown()
    make_fig5_exp3()
    print("GENERATED 5 CLEAN FIGURES")
