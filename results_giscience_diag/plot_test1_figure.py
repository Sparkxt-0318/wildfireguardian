#!/usr/bin/env python3
"""Generate 300-DPI PNG + Vector PDF figure for Diagnostic Test 1:
Spatial-Scale & MAUP Footprint Sensitivity (`fig_diag1_scale_maup_tradeoff`).
"""
from __future__ import annotations

import json
from pathlib import Path

import matplotlib as mpl
import matplotlib.pyplot as plt
import numpy as np
from scipy import stats

ROOT = Path(__file__).resolve().parent.parent
DIAG_DIR = ROOT / "results_giscience_diag"
T1_JSON = DIAG_DIR / "test1_spatial_scale_maup.json"

mpl.rcParams.update({
    "font.family": "DejaVu Sans",
    "font.size": 9.0,
    "axes.titlesize": 10.4,
    "axes.titleweight": "bold",
    "axes.labelsize": 9.2,
    "xtick.labelsize": 8.2,
    "ytick.labelsize": 8.2,
    "legend.fontsize": 7.6,
    "axes.spines.top": False,
    "axes.spines.right": False,
    "pdf.fonttype": 42,
    "ps.fonttype": 42,
})

SHORT_CLEAN = {
    "gangneung_2023": "Gangneung",
    "lahaina_2023": "Lahaina",
    "eaton_2025": "Eaton",
    "palisades_2025": "Palisades",
    "camp_fire_2018": "Camp",
    "uiseong_yeongdeok_2025": "Uiseong",
    "uljin_samcheok_2022": "Uljin",
}

BIOME_COLOR = {
    "gangneung_2023": "#1B9E77",
    "uiseong_yeongdeok_2025": "#1B9E77",
    "uljin_samcheok_2022": "#1B9E77",
    "lahaina_2023": "#D95F02",
    "camp_fire_2018": "#2B6CB0",
    "palisades_2025": "#2B6CB0",
    "eaton_2025": "#2B6CB0",
}


def main() -> None:
    t1 = json.loads(T1_JSON.read_text(encoding="utf-8"))
    fires_sorted = sorted(
        t1["fires"].values(),
        key=lambda r: r["scale_ratios"]["primary_origin_span"]["geo_2000m_over_span"],
        reverse=True,
    )

    fig, axes = plt.subplots(2, 2, figsize=(14.0, 10.0), dpi=300)
    fig.patch.set_facecolor("white")

    # ------------------------------------------------------------------
    # Panel A: Multi-Sensor Scale Ratio (2000 m vs 375 m vs 30 m / span)
    # ------------------------------------------------------------------
    ax = axes[0, 0]
    y_pos = np.arange(len(fires_sorted))
    geo_r = [r["scale_ratios"]["primary_origin_span"]["geo_2000m_over_span"] for r in fires_sorted]
    vii_r = [r["scale_ratios"]["primary_origin_span"]["viirs_375m_over_span"] for r in fires_sorted]
    dem_r = [r["scale_ratios"]["primary_origin_span"]["copdem_30m_over_span"] for r in fires_sorted]
    spans = [r["network_and_geometry"]["origin_basin"]["diameter_km"] for r in fires_sorted]
    labels_a = [f"{SHORT_CLEAN[r['fire_id']]}\n({sp:.1f} km)" for r, sp in zip(fires_sorted, spans)]

    ax.axvspan(0.20, 0.70, color="#FADBD8", alpha=0.50, zorder=0, label="Compact-grid MAUP zone (>0.20; span <10 km)")
    ax.axvline(0.20, color="#C0392B", linestyle="--", linewidth=1.2, zorder=1)

    for i in range(len(fires_sorted)):
        ax.plot([dem_r[i], geo_r[i]], [i, i], color="#BDC3C7", linewidth=1.6, zorder=1)
    ax.scatter(dem_r, y_pos, s=56, color="#1B9E77", marker="s", edgecolor="#0B4F3B", linewidth=0.7, zorder=3, label="CopDEM (30 m / span)")
    ax.scatter(vii_r, y_pos, s=64, color="#E67E22", marker="^", edgecolor="#7E4108", linewidth=0.7, zorder=4, label="Polar VIIRS (375 m / span)")
    ax.scatter(geo_r, y_pos, s=74, color="#C0392B", marker="o", edgecolor="#641E16", linewidth=0.7, zorder=5, label="GEO M03 (2,000 m / span)")

    for i, gr in enumerate(geo_r):
        if gr > 0.105 and gr < 0.15:
            ax.text(gr * 1.10, i, f"{gr:.3f}", va="center", ha="left", fontsize=7.3, color="#641E16", fontweight="bold")
        else:
            ax.text(gr * 1.15, i, f"{gr:.3f}", va="center", ha="left", fontsize=7.6, color="#641E16", fontweight="bold")

    ax.set_xscale("log")
    ax.set_xlim(2.5e-4, 0.68)
    ax.set_yticks(y_pos)
    ax.set_yticklabels(labels_a, fontsize=8.0)
    # Add clean breathing space at bottom for 2-column legend so zero data markers are obscured
    ax.set_ylim(8.2, -0.6)
    ax.set_xlabel("Sensor Footprint / Evacuation-Basin Span Ratio (log scale)")
    ax.set_title("A. Sensor-to-Basin Scale Ratios Across 7 Unified Fires")
    ax.legend(loc="lower center", frameon=True, facecolor="white", framealpha=0.96, ncol=2, fontsize=7.1)
    ax.grid(axis="x", which="both", alpha=0.22)

    # ------------------------------------------------------------------
    # Panel B: Sub-Test 1B (PASS) — Exp 12 ±1.5 km Geolocation Drift
    # ------------------------------------------------------------------
    ax = axes[0, 1]
    f12 = [r for r in fires_sorted if r["exp12_geolocation_drift_1500m"] is not None]
    xb = np.array([r["scale_ratios"]["primary_origin_span"]["geo_2000m_over_span"] for r in f12])
    yb_tau = np.array([r["exp12_geolocation_drift_1500m"]["satellite"]["mean_tau_loss"] for r in f12])
    yb_inv = np.array([r["exp12_geolocation_drift_1500m"]["satellite"]["mean_inv_rate"] for r in f12])

    ax.axvspan(0.20, 0.36, color="#FADBD8", alpha=0.45, zorder=0)
    ax.axvline(0.20, color="#C0392B", linestyle="--", linewidth=1.1, zorder=1)
    ax.text(0.206, 0.14, "span < 10 km:\nS4 regression\n(+2.64% dem)", fontsize=7.2, color="#922B21", va="bottom", ha="left")

    lr_log = stats.linregress(np.log10(xb), yb_tau)
    x_grid = np.linspace(0.022, 0.33, 120)
    y_fit = lr_log.slope * np.log10(x_grid) + lr_log.intercept
    ax.plot(x_grid, np.clip(y_fit, -0.02, 0.65), color="#2C3E50", linestyle="-", linewidth=1.4, alpha=0.72, label="Log-linear OLS fit (R²=0.76, p=0.023)")

    offsets_b = {
        "gangneung_2023": (0.000, -0.068, "center"),
        "eaton_2025": (0.005, 0.058, "left"),
        "palisades_2025": (0.011, -0.042, "left"),
        "camp_fire_2018": (-0.005, 0.062, "center"),
        "uiseong_yeongdeok_2025": (0.010, 0.018, "left"),
        "uljin_samcheok_2022": (-0.015, 0.088, "left"),
    }
    for r, x_i, yt_i, yi_i in zip(f12, xb, yb_tau, yb_inv):
        col = BIOME_COLOR[r["fire_id"]]
        ax.scatter([x_i], [yt_i], s=84, color=col, edgecolor="#111111", linewidth=0.9, zorder=4)
        dx, dy, ha = offsets_b[r["fire_id"]]
        lbl = f"{SHORT_CLEAN[r['fire_id']]}\n(inv={yi_i:.2f})"
        ax.text(x_i + dx, yt_i + dy, lbl, fontsize=7.4, ha=ha, va="center", color="#1A1A1A", fontweight="bold")

    c_tau = t1["correlations"]["geo_ratio_origin_span"]["exp12_sat_mean_tau_loss"]
    c_inv = t1["correlations"]["geo_ratio_origin_span"]["exp12_sat_mean_inv_rate"]
    stat_box_b = (
        f"PASS (p < 0.05, n = 6 Exp 12 fires; Lahaina 1-corr N/A):\n"
        f"• τ-loss: Spearman ρ = {c_tau['spearman_rho']:+.3f} (p = {c_tau['spearman_p']:.4f}), "
        f"Kendall τ = {c_tau['kendall_tau']:+.3f} (p = {c_tau['kendall_p']:.4f})\n"
        f"• Inv. rate: Spearman ρ = {c_inv['spearman_rho']:+.3f} (p = {c_inv['spearman_p']:.4f}), "
        f"Pearson r = {c_inv['pearson_r']:+.3f} (p = {c_inv['pearson_p']:.4f})"
    )
    ax.text(
        0.02, 0.97, stat_box_b, transform=ax.transAxes, fontsize=7.0, va="top", ha="left",
        bbox=dict(boxstyle="round,pad=0.30", facecolor="#EAFAF1", edgecolor="#1E8449", linewidth=0.9),
    )

    ax.set_xlim(0.0, 0.355)
    ax.set_ylim(-0.06, 0.68)
    ax.set_xlabel("GEO Scale Ratio (2,000 m / Origin-Basin Span)")
    ax.set_ylabel("Exp 12 ±1.5 km Corridor Order Loss (1 − mean Kendall τ)")
    ax.set_title("B. Sub-Test 1B (PASS): ±1.5 km Geolocation Drift vs. Scale Ratio")
    ax.legend(loc="lower right", frameon=True, facecolor="white", framealpha=0.95, fontsize=7.4)
    ax.grid(alpha=0.25)

    # ------------------------------------------------------------------
    # Panel C: Sub-Test 1A (FAIL/NULL) — M03 False-Block Rate vs Scale Ratio
    # ------------------------------------------------------------------
    ax = axes[1, 0]
    xc = np.array([r["scale_ratios"]["primary_origin_span"]["geo_2000m_over_span"] for r in fires_sorted])
    yc_ori = np.array([r["stream_false_block_and_lead"]["ori_basin_m03_edge_tick_fpr_obs"] for r in fires_sorted])
    yc_all = np.array([r["stream_false_block_and_lead"]["m03_edge_tick_fpr_obs"] for r in fires_sorted])

    offsets_c = {
        "gangneung_2023": (-0.011, 0.00, "right"),
        "lahaina_2023": (0.009, 0.02, "left"),
        "eaton_2025": (0.009, 0.00, "left"),
        "palisades_2025": (0.010, 0.01, "left"),
        "camp_fire_2018": (0.009, -0.02, "left"),
        "uiseong_yeongdeok_2025": (0.010, 0.01, "left"),
        "uljin_samcheok_2022": (0.009, 0.025, "left"),
    }
    for r, x_i, yo_i, ya_i in zip(fires_sorted, xc, yc_ori, yc_all):
        col = BIOME_COLOR[r["fire_id"]]
        ax.plot([x_i, x_i], [ya_i, yo_i], color="#BDC3C7", linewidth=1.2, linestyle=":", zorder=1)
        ax.scatter([x_i], [yo_i], s=82, color=col, edgecolor="#111111", linewidth=0.9, zorder=4)
        ax.scatter([x_i], [ya_i], s=52, facecolor="white", edgecolor=col, marker="s", linewidth=1.3, zorder=3)
        dx, dy, ha = offsets_c[r["fire_id"]]
        ax.text(x_i + dx, yo_i + dy, SHORT_CLEAN[r["fire_id"]], fontsize=7.5, ha=ha, va="center", color="#1A1A1A", fontweight="bold")

    ax.scatter([], [], s=68, color="#555555", edgecolor="#111", label="Origin-basin M03 FPR (filled)")
    ax.scatter([], [], s=50, facecolor="white", edgecolor="#555555", marker="s", linewidth=1.3, label="Full-eval-network M03 FPR (square)")

    c_ori = t1["correlations"]["geo_ratio_origin_span"]["ori_basin_m03_edge_tick_fpr_obs"]
    c_all = t1["correlations"]["geo_ratio_origin_span"]["m03_edge_tick_fpr_obs"]
    c_dif = t1["correlations"]["geo_ratio_origin_span"]["ori_basin_m03_minus_viirs_fpr_obs"]
    stat_box_c = (
        f"FAIL / NULL (n = 7 unified fires; p >> 0.05):\n"
        f"• Origin-basin FPR: ρ = {c_ori['spearman_rho']:+.3f} (p = {c_ori['spearman_p']:.3f}), r = {c_ori['pearson_r']:+.3f}\n"
        f"• Full-network FPR: ρ = {c_all['spearman_rho']:+.3f} (p = {c_all['spearman_p']:.3f}), M03−VIIRS ΔFPR p = {c_dif['spearman_p']:.3f}\n"
        "Driver: burned-edge frac & scan count (Uiseong 0.82 vs. Palisades 0.13)"
    )
    ax.text(
        0.98, 0.975, stat_box_c, transform=ax.transAxes, fontsize=6.8, va="top", ha="right",
        bbox=dict(boxstyle="round,pad=0.28", facecolor="#FDF2F2", edgecolor="#C0392B", linewidth=0.9),
    )

    ax.set_xlim(0.0, 0.355)
    ax.set_ylim(-0.04, 1.24)
    ax.set_yticks([0.0, 0.2, 0.4, 0.6, 0.8, 1.0])
    ax.set_xlabel("GEO Scale Ratio (2,000 m / Origin-Basin Span)")
    ax.set_ylabel("M03 Edge-Tick False-Block Rate (vs. Historical Oracle)")
    ax.set_title("C. Sub-Test 1A (FAIL): M03 False-Block Rate Is Not Scale-Monotonic")
    ax.legend(loc="upper left", bbox_to_anchor=(0.01, 0.985), frameon=True, facecolor="white", framealpha=0.95, fontsize=7.0)
    ax.grid(alpha=0.25)

    # ------------------------------------------------------------------
    # Panel D: Sub-Test 1C (FAIL on n=7 / Confounded) — Lead Gain & MILP Gain
    # ------------------------------------------------------------------
    ax = axes[1, 1]
    xd = np.array([r["scale_ratios"]["primary_origin_span"]["geo_2000m_over_span"] for r in fires_sorted])
    yd_lead = np.array([r["stream_false_block_and_lead"]["m03_vs_viirs_lead_gain_censored_mean_min"] for r in fires_sorted])
    yd_milp = np.array([r["exp13_routing_ops"]["m03_vs_viirs_milp_s4_gain_pct"] for r in fires_sorted])

    offsets_d = {
        "gangneung_2023": (0.000, 44.0, "center"),
        "lahaina_2023": (-0.002, 44.0, "center"),
        "eaton_2025": (0.009, 6.0, "left"),
        "palisades_2025": (0.010, 8.0, "left"),
        "camp_fire_2018": (0.009, 8.0, "left"),
        "uiseong_yeongdeok_2025": (0.010, -4.0, "left"),
        "uljin_samcheok_2022": (0.009, -6.0, "left"),
    }
    for r, x_i, yl_i, ym_i in zip(fires_sorted, xd, yd_lead, yd_milp):
        col = BIOME_COLOR[r["fire_id"]]
        is_special = r["fire_id"] in ("uljin_samcheok_2022", "lahaina_2023")
        mk = "^" if r["fire_id"] == "uljin_samcheok_2022" else ("D" if r["fire_id"] == "lahaina_2023" else "o")
        ax.scatter(
            [x_i], [yl_i], s=84, color="white" if is_special else col,
            edgecolor=col if is_special else "#111111", marker=mk, linewidth=1.5 if is_special else 0.9, zorder=4,
        )
        dx, dy, ha = offsets_d[r["fire_id"]]
        tag = "†" if r["fire_id"] == "uljin_samcheok_2022" else ("‡" if r["fire_id"] == "lahaina_2023" else "")
        lbl = f"{SHORT_CLEAN[r['fire_id']]}{tag}\n(MILP {ym_i:+.1f}%)"
        ax.text(x_i + dx, yl_i + dy, lbl, fontsize=7.2, ha=ha, va="center", color="#1A1A1A", fontweight="bold")

    c_l7 = t1["correlations"]["geo_ratio_origin_span"]["m03_vs_viirs_lead_gain_censored_mean_min"]
    c_l6 = t1["subset_correlations"]["geo_active_6fires_excl_uljin"]["m03_vs_viirs_lead_gain_censored_mean_min"]
    c_m7 = t1["correlations"]["geo_ratio_origin_span"]["exp13_m03_vs_viirs_milp_s4_gain_pct"]
    stat_box_d = (
        f"FAIL on all 7 fires (n = 7: ρ = {c_l7['spearman_rho']:+.3f}, p = {c_l7['spearman_p']:.3f}):\n"
        f"• GEO-active 6 fires (excl. Uljin†): ρ = {c_l6['spearman_rho']:+.3f} (p = {c_l6['spearman_p']:.4f})\n"
        f"• Opposite sign on MILP S4 gain (n=7: ρ = {c_m7['spearman_rho']:+.3f}, p = {c_m7['spearman_p']:.3f})\n"
        "Confound: polar overpass gaps (Gangneung 4.5 h, Uiseong 10.7 h)\n"
        "†Uljin: 0 GK-2A pre-2023 archive; ‡Lahaina: FSRI-anchor baseline"
    )
    ax.text(
        0.98, 0.975, stat_box_d, transform=ax.transAxes, fontsize=6.8, va="top", ha="right",
        bbox=dict(boxstyle="round,pad=0.30", facecolor="#FEF9E7", edgecolor="#B7950B", linewidth=0.9),
    )

    ax.set_xlim(0.0, 0.355)
    ax.set_ylim(-25, 405)
    ax.set_xlabel("GEO Scale Ratio (2,000 m / Origin-Basin Span)")
    ax.set_ylabel("M03 vs. Polar VIIRS Edge Lead-Time Gain (mean min)")
    ax.set_title("D. Sub-Test 1C (FAIL/Confounded): Lead Gain Driven by Overpass Gaps")
    ax.grid(alpha=0.25)

    fig.suptitle(
        "Diagnostic Test 1: Spatial-Scale & MAUP Footprint Sensitivity (7 Unified Fires) — VERDICT: KILL (Keep 1B Drift Rule Only)\n"
        "GEO scale ratio predicts ±1.5 km corridor-order drift (ρ = +0.93, p = 0.0077) but fails on M03 false-block rate (p = 0.383) and all-7 lead gain (p = 0.148)",
        fontsize=10.5, fontweight="bold", y=0.988,
    )
    fig.text(
        0.5, 0.006,
        "Color key: Blue = CA Foothill Canyons (Camp, Palisades, Eaton), Green = KR Mountain Pine (Gangneung, Uiseong, Uljin), Orange = Maui Tropical Grass (Lahaina).\n"
        "All metrics are strictly model outputs on reconstructed fire timing and archival telemetry in simulated scenarios (Exp 12/13/18 commit 84a796e).",
        ha="center", fontsize=7.3, color="#555555", style="italic",
    )
    plt.tight_layout(rect=[0.0, 0.032, 1.0, 0.94])

    png_path = DIAG_DIR / "fig_diag1_scale_maup_tradeoff.png"
    pdf_path = DIAG_DIR / "fig_diag1_scale_maup_tradeoff.pdf"
    fig.savefig(png_path, dpi=300)
    fig.savefig(pdf_path)
    plt.close(fig)
    print(f"Saved {png_path} and {pdf_path}")


if __name__ == "__main__":
    main()
