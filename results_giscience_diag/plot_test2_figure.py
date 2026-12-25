#!/usr/bin/env python3
"""Generate 300-DPI PNG + Vector PDF figure for Diagnostic Test 2:
Cross-Biome Landscape-Covariate Attribution (`fig_diag2_biome_covariate_attribution`).
"""
from __future__ import annotations

import json
from pathlib import Path

import matplotlib as mpl
import matplotlib.pyplot as plt
from matplotlib.patches import Patch
import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
DIAG_DIR = ROOT / "results_giscience_diag"
T2_JSON = DIAG_DIR / "test2_landscape_covariates.json"
T2_CSV = DIAG_DIR / "test2_origins_1712_covariates.csv"

mpl.rcParams.update({
    "font.family": "DejaVu Sans",
    "font.size": 9.0,
    "axes.titlesize": 10.5,
    "axes.titleweight": "bold",
    "axes.labelsize": 9.2,
    "xtick.labelsize": 8.2,
    "ytick.labelsize": 8.2,
    "legend.fontsize": 7.8,
    "axes.spines.top": False,
    "axes.spines.right": False,
    "pdf.fonttype": 42,
    "ps.fonttype": 42,
})

FIRE_SHORT = {
    "lahaina_2023": "Lahaina\n(Maui)",
    "gangneung_2023": "Gangneung\n(KR)",
    "uljin_samcheok_2022": "Uljin\n(KR)",
    "uiseong_yeongdeok_2025": "Uiseong\n(KR)",
    "camp_fire_2018": "Camp\n(CA)",
    "palisades_2025": "Palisades\n(CA)",
    "eaton_2025": "Eaton\n(CA)",
}

BIOME_COLOR = {
    "Tropical Coastal Dry Grassland (Maui)": "#D95F02",
    "Temperate Mountain Pine (KR)": "#1B9E77",
    "Chaparral/Timber Foothill Canyons (CA)": "#2B6CB0",
}

COV_LABELS = {
    "shortest_exit_dist_km": "Shortest exit dist (km)",
    "era5_peak_wind_mps": "ERA5 peak wind (m/s)",
    "elev_m": "Elevation (m)",
    "log1p_origin_vehicles": "log(1+vehicles) [demog.]",
    "dist_to_ignition_km": "Dist to ignition (km)*",
    "dist_to_front_t0_km": "Dist to t=0 front (km)*",
    "modis_ndii": "MODIS NDII (fuel moist.)*",
    "exit_min_cut_cap_vps": "Min-cut road cap (veh/s)",
    "era5_rh_min_pct": "ERA5 min RH (%)*",
    "slope_gt20_pct_500m": "DEM slope > 20° (%)",
    "exit_edge_connectivity": "Exit min-cut degree",
    "elev_relief_500m": "DEM relief 500 m (m)",
}


def main() -> None:
    t2 = json.loads(T2_JSON.read_text(encoding="utf-8"))
    df = pd.read_csv(T2_CSV)

    fig, axes = plt.subplots(2, 2, figsize=(14.0, 10.0), dpi=300)
    fig.patch.set_facecolor("white")

    # ------------------------------------------------------------------
    # Panel A: Spatial-CV Trap (Random 5-Fold CV vs. Strict 7-Fold LOFO)
    # ------------------------------------------------------------------
    ax = axes[0, 0]
    cls_f1 = t2["lofo_classification_regime_I_vs_II"]["F1_primary_landscape_and_topology"]
    reg_f1 = t2["lofo_regression_escape_margin_shrinkage"]["F1_primary_landscape_and_topology"]
    trap = t2["spatial_cv_trap_random_5fold_classification"]

    models = ["LogReg / Ridge", "Random Forest\n(depth 4)", "GBDT\n(depth 2)"]
    rand_auc = [
        trap["logistic_l2_balanced"]["random_5fold_roc_auc"],
        trap["random_forest_d4"]["random_5fold_roc_auc"],
        trap["gbdt_d2"]["random_5fold_roc_auc"],
    ]
    lofo_pool_auc = [
        cls_f1["logistic_l2_balanced"]["pooled_lofo_roc_auc"],
        cls_f1["random_forest_d4"]["pooled_lofo_roc_auc"],
        cls_f1["gbdt_d2"]["pooled_lofo_roc_auc"],
    ]
    lofo_mac6_auc = [
        cls_f1["logistic_l2_balanced"]["macro_per_fire_lofo_auc_6fires"],
        cls_f1["random_forest_d4"]["macro_per_fire_lofo_auc_6fires"],
        cls_f1["gbdt_d2"]["macro_per_fire_lofo_auc_6fires"],
    ]
    rand_r2 = [
        reg_f1["ridge_alpha10"]["within_dist_5fold_cv_r2"],
        reg_f1["random_forest_d4"]["within_dist_5fold_cv_r2"],
        reg_f1["gbdt_d2"]["within_dist_5fold_cv_r2"],
    ]
    lofo_r2 = [
        reg_f1["ridge_alpha10"]["pooled_lofo_r2"],
        reg_f1["random_forest_d4"]["pooled_lofo_r2"],
        reg_f1["gbdt_d2"]["pooled_lofo_r2"],
    ]

    x = np.arange(len(models))
    w = 0.25
    b1 = ax.bar(x - w, rand_auc, width=w, color="#4A90D9", edgecolor="#1E3A5F", linewidth=0.7, label="Random 5-fold CV AUC (leaky)")
    b2 = ax.bar(x, lofo_mac6_auc, width=w, color="#F5A623", edgecolor="#7A4F00", linewidth=0.7, label="Strict LOFO macro-6 fire AUC")
    b3 = ax.bar(x + w, lofo_pool_auc, width=w, color="#C0392B", edgecolor="#641E16", linewidth=0.7, label="Strict LOFO pooled AUC")

    ax.axhline(0.80, color="#C0392B", linestyle="--", linewidth=1.3, label="KEEP gate (LOFO AUC ≥ 0.80)")
    ax.axhline(0.50, color="#7F8C8D", linestyle=":", linewidth=1.0, label="Chance (AUC = 0.50)")

    for bars in (b1, b2, b3):
        for bar in bars:
            h = bar.get_height()
            ax.text(bar.get_x() + bar.get_width() / 2.0, h + 0.018, f"{h:.2f}", ha="center", va="bottom", fontsize=7.8, fontweight="bold")

    # Clean dedicated space above bars for legend & R² summary box (zero bar overlap)
    r2_txt = (
        f"Shrinkage R² (n=1,712): 5-fold CV +{rand_r2[0]:.2f}/+{rand_r2[1]:.2f}/+{rand_r2[2]:.2f} "
        f"vs. LOFO {lofo_r2[0]:.2f}/{lofo_r2[1]:.2f}/{lofo_r2[2]:.2f} (gate ≥0.50 FAILS)"
    )
    ax.text(
        0.50, 0.97, r2_txt, transform=ax.transAxes, fontsize=6.7, ha="center", va="top",
        bbox=dict(boxstyle="round,pad=0.26", facecolor="#FDF2F2", edgecolor="#C0392B", linewidth=0.8),
    )

    ax.set_xticks(x)
    ax.set_xticklabels(models)
    ax.set_ylim(0.0, 1.40)
    ax.set_yticks([0.0, 0.2, 0.4, 0.6, 0.8, 1.0])
    ax.set_ylabel("ROC AUC (Regime I vs. Regime II)")
    ax.set_title("A. Spatial-CV Trap: Random 5-Fold vs. Strict Cross-Fire LOFO")
    ax.legend(loc="upper center", bbox_to_anchor=(0.5, 0.895), frameon=True, facecolor="white", framealpha=0.95, ncol=2, fontsize=7.3)
    ax.grid(axis="y", alpha=0.25)

    # ------------------------------------------------------------------
    # Panel B: Per-Fire Cross-Domain Calibration Collapse (LOFO Logistic)
    # ------------------------------------------------------------------
    ax = axes[0, 1]
    order_b = [
        "lahaina_2023", "camp_fire_2018", "uiseong_yeongdeok_2025",
        "gangneung_2023", "palisades_2025", "uljin_samcheok_2022", "eaton_2025"
    ]
    pf_log = cls_f1["logistic_l2_balanced"]["per_fire"]
    actual_pct = [pf_log[f]["n_regime_I"] / pf_log[f]["n_total"] * 100.0 for f in order_b]
    pred_pct = [pf_log[f]["mean_pred_prob_regime_I"] * 100.0 for f in order_b]
    aucs_f = [pf_log[f]["roc_auc"] for f in order_b]

    xb = np.arange(len(order_b))
    wb = 0.36
    ax.bar(xb - wb / 2, actual_pct, width=wb, color="#2E86AB", edgecolor="#144552", linewidth=0.7, label="Observed Regime I share (%)")
    ax.bar(xb + wb / 2, pred_pct, width=wb, color="#E67E22", edgecolor="#7E4108", linewidth=0.7, label="LOFO predicted mean P(Regime I) (%)")

    for i, (a_v, p_v, auc_v) in enumerate(zip(actual_pct, pred_pct, aucs_f)):
        ax.text(xb[i] - wb / 2 - 0.02, a_v + 1.5, f"{a_v:.1f}%", ha="center", va="bottom", fontsize=6.9, color="#144552", fontweight="bold")
        ax.text(xb[i] + wb / 2 + 0.04, p_v + 1.5, f"{p_v:.1f}%", ha="center", va="bottom", fontsize=6.9, color="#7E4108", fontweight="bold")
        auc_lbl = f"AUC={auc_v:.2f}" if auc_v is not None else "0 R-I\n(N/A)"
        top_y = max(a_v, p_v) + 10.5
        ax.text(
            xb[i], top_y, auc_lbl, ha="center", va="bottom", fontsize=6.9, color="#333333",
            bbox=dict(boxstyle="round,pad=0.16", facecolor="#F4F6F7", edgecolor="#BDC3C7", linewidth=0.5),
        )

    ax.set_xticks(xb)
    ax.set_xticklabels([FIRE_SHORT[f] for f in order_b], fontsize=7.8)
    ax.set_ylim(0, 134)
    ax.set_yticks([0, 20, 40, 60, 80, 100])
    ax.set_ylabel("Regime I Prevalence / Predicted Probability (%)")
    ax.set_title("B. Cross-Fire Domain Inversion in Held-Out LOFO Predictions")
    ax.legend(loc="upper center", bbox_to_anchor=(0.5, 0.99), frameon=True, facecolor="white", framealpha=0.95, ncol=2, fontsize=7.6)
    ax.grid(axis="y", alpha=0.25)

    # ------------------------------------------------------------------
    # Panel C: Partial Correlations (Pooled vs. Within-Fire Fixed Effects)
    # ------------------------------------------------------------------
    ax = axes[1, 0]
    pp = t2["escape_margin_shrinkage_partial_corr_pooled"]
    pw = t2["escape_margin_shrinkage_partial_corr_within_fire_fe"]
    cols_c = [c for c in COV_LABELS.keys() if pw[c]["partial_r"] is not None]
    cols_c.sort(key=lambda c: abs(pw[c]["partial_r"]))

    yc = np.arange(len(cols_c))
    r_pool = [pp[c]["partial_r"] for c in cols_c]
    r_fe = [pw[c]["partial_r"] for c in cols_c]

    ax.axvline(0.0, color="#2C3E50", linewidth=0.9)
    for i, (rp, rw) in enumerate(zip(r_pool, r_fe)):
        ax.plot([rp, rw], [i, i], color="#95A5A6", linewidth=1.3, zorder=1)
    ax.scatter(r_pool, yc, color="#2B6CB0", s=54, zorder=3, label="Pooled partial r (confounded by fire)")
    ax.scatter(r_fe, yc, color="#C0392B", marker="D", s=48, zorder=4, label="Within-fire FE partial r (true local effect)")

    for i, (c, rp, rw) in enumerate(zip(cols_c, r_pool, r_fe)):
        sign_flip = (rp * rw < 0) and (abs(rp) > 0.08) and (abs(rw) > 0.05)
        lbl = f"{rw:+.2f}" + (" (flip)" if sign_flip else "")
        if i == 0:
            # Bottom row: place slightly above diamond to keep generous clearance from lower-right legend
            ax.text(rw, i + 0.28, lbl, va="bottom", ha="center", fontsize=7.3, color="#C0392B", fontweight="bold")
        elif rw <= rp:
            ax.text(rw - 0.025, i, lbl, va="center", ha="right", fontsize=7.3, color="#C0392B", fontweight="bold")
        else:
            ax.text(rw + 0.025, i, lbl, va="center", ha="left", fontsize=7.3, color="#C0392B", fontweight="bold")

    ax.set_yticks(yc)
    ax.set_yticklabels([COV_LABELS[c] for c in cols_c], fontsize=8.0)
    ax.set_xlim(-0.56, 0.56)
    ax.set_xlabel("Partial Pearson r with Escape-Margin Shrinkage (min, n = 1,712)")
    ax.set_title("C. Simpson's Paradox: Pooled vs. Within-Fire Partial Correlations")
    ax.legend(loc="lower right", frameon=True, facecolor="white", framealpha=0.94, fontsize=7.4)
    ax.grid(axis="x", alpha=0.25)

    # ------------------------------------------------------------------
    # Panel D: Escape-Margin Shrinkage Distributions by Fire & Biome
    # ------------------------------------------------------------------
    ax = axes[1, 1]
    order_d = [
        "lahaina_2023", "gangneung_2023", "uljin_samcheok_2022",
        "uiseong_yeongdeok_2025", "camp_fire_2018", "palisades_2025", "eaton_2025"
    ]
    data_d = [df[df["fire_id"] == f]["delta_total_min"].values for f in order_d]
    colors_d = [BIOME_COLOR[df[df["fire_id"] == f]["biome"].iloc[0]] for f in order_d]

    bp_d = ax.boxplot(
        data_d,
        positions=np.arange(len(order_d)),
        widths=0.52,
        patch_artist=True,
        showfliers=False,
        medianprops=dict(color="black", linewidth=1.5),
        whiskerprops=dict(color="#444444", linewidth=1.0),
        capprops=dict(color="#444444", linewidth=1.0),
    )
    rng = np.random.default_rng(42)
    xtick_lbls = []
    for i, (fid, patch, vals, col) in enumerate(zip(order_d, bp_d["boxes"], data_d, colors_d)):
        patch.set_facecolor(col)
        patch.set_alpha(0.55)
        patch.set_edgecolor("#222222")
        sub_v = vals if len(vals) <= 90 else rng.choice(vals, size=90, replace=False)
        jx = i + rng.uniform(-0.18, 0.18, size=len(sub_v))
        ax.scatter(jx, sub_v, s=8, color=col, alpha=0.45, edgecolors="none", zorder=2)
        med = float(np.median(vals))
        base_lbl = FIRE_SHORT[fid].replace("\n", " ")
        xtick_lbls.append(f"{base_lbl.split()[0]}\nmed {med:.0f}m")

    ax.axhline(15.0, color="#C0392B", linestyle="--", linewidth=1.2)
    handles = [
        Patch(facecolor=BIOME_COLOR["Tropical Coastal Dry Grassland (Maui)"], alpha=0.65, edgecolor="#222", label="Maui Tropical Grass"),
        Patch(facecolor=BIOME_COLOR["Temperate Mountain Pine (KR)"], alpha=0.65, edgecolor="#222", label="KR Mountain Pine"),
        Patch(facecolor=BIOME_COLOR["Chaparral/Timber Foothill Canyons (CA)"], alpha=0.65, edgecolor="#222", label="CA Foothill Canyons"),
        plt.Line2D([0], [0], color="#C0392B", linestyle="--", linewidth=1.2, label="Regime I/II boundary (15 min)"),
    ]
    ax.set_xticks(np.arange(len(order_d)))
    ax.set_xticklabels(xtick_lbls, fontsize=7.6)
    ax.set_ylim(-8, 295)
    ax.set_yticks([0, 50, 100, 150, 200, 250])
    ax.set_ylabel("Escape-Margin Shrinkage Δ_total (min)")
    ax.set_title("D. Fire-Level Margin Shrinkage Dominates Local Pixel Covariates")
    ax.legend(handles=handles, loc="upper center", bbox_to_anchor=(0.5, 0.99), frameon=True, facecolor="white", framealpha=0.95, ncol=2, fontsize=7.3)
    ax.grid(axis="y", alpha=0.25)

    fig.suptitle(
        "Diagnostic Test 2: Cross-Biome Landscape-Covariate Attribution (1,712 Pillar 3 Origins) — VERDICT: KILL\n"
        "Static local terrain/climate/topology covariates fail cross-fire LOFO (AUC 0.24–0.45 < 0.80; R² ≤ -0.50 < 0.50) despite leaky 5-fold CV (AUC 0.92, R² 0.84)",
        fontsize=10.8, fontweight="bold", y=0.99,
    )
    fig.text(
        0.5, 0.005,
        "Model outputs on reconstructed fire timing in simulated scenarios (Exp 18 commit 84a796e). *Covariates in Panel C flip sign between pooled and within-fire fixed-effects partial r.",
        ha="center", fontsize=7.6, color="#555555", style="italic",
    )
    plt.tight_layout(rect=[0.0, 0.02, 1.0, 0.942])

    png_path = DIAG_DIR / "fig_diag2_biome_covariate_attribution.png"
    pdf_path = DIAG_DIR / "fig_diag2_biome_covariate_attribution.pdf"
    fig.savefig(png_path, dpi=300)
    fig.savefig(pdf_path)
    plt.close(fig)
    print(f"Saved {png_path} and {pdf_path}")


if __name__ == "__main__":
    main()
