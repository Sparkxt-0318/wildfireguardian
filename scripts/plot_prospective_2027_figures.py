#!/usr/bin/env python3
"""Generate 300 DPI publication-grade figures for the Prospective 2027 US & South Korea Suite.

Outputs:
  - results_prospective_2027/figures/fig1_us_kr_2027_risk_rankings.png
  - results_prospective_2027/figures/fig2_us_kr_2027_escape_regimes_and_bottlenecks.png
"""
from __future__ import annotations

import json
import math
import sys
from pathlib import Path
from typing import Any

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

PILLAR_ORDER = ["dryness", "wind", "history", "terrain_fuel", "evac_exposure"]
PILLAR_LABELS = {
    "dryness": "2026 Antecedent Dryness (25%)",
    "wind": "Extreme Wind Climatology (25%)",
    "history": "50 km Burn Recurrence (15%)",
    "terrain_fuel": "30 m DEM Slope & Fuel (15%)",
    "evac_exposure": "Elderly & Exit-Throat Exposure (20%)",
}
PILLAR_COLORS = {
    "dryness": "#d95f02",
    "wind": "#e7298a",
    "history": "#7570b3",
    "terrain_fuel": "#1b9e77",
    "evac_exposure": "#386cb0",
}

SHORT_NAME_MAP = {
    "us_ca_butte_paradise": "Butte / Paradise (CA)",
    "us_ca_la_palisades": "LA / Palisades (CA)",
    "us_ca_la_eaton": "LA / Eaton-Altadena (CA)",
    "us_ca_sonoma_kincade": "Sonoma / Kincade (CA)",
    "us_ca_napa_glass": "Napa-Sonoma / Glass (CA)",
    "us_ca_orange_silverado": "Orange Co / Silverado (CA)",
    "us_hi_maui_lahaina": "West Maui / Lahaina (HI)",
    "kr_gb_uiseong_andong": "Uiseong-Andong (Gyeongbuk)",
    "kr_gb_gw_uljin_samcheok": "Uljin-Samcheok (GB/GW)",
    "kr_gw_gangneung": "Gangneung (Gangwon)",
    "kr_gn_miryang": "Miryang (Gyeongnam)",
    "kr_gw_goseong_sokcho": "Goseong-Sokcho (Gangwon)",
    "kr_gn_sancheong_hadong": "Sancheong-Hadong (Gyeongnam)",
}

KR_ROAD_ROMAN = {
    "떡밭재로": "떡밭재로 (Tteokbatjae-ro)",
    "울진북로 (917)": "울진북로 917 (Uljinbuk-ro)",
    "금산5길": "금산5길 (Geumsan 5-gil)",
    "마지1길": "마지1길 (Maji 1-gil)",
    "밀양대로 (24;25)": "밀양대로 (Miryang-daero)",
}

CLIM_LABEL_OFFSETS = {
    "kr_gw_gangneung": (7, -2),
    "kr_gw_goseong_sokcho": (-8, 8),
    "us_ca_butte_paradise": (-6, 8),
    "us_ca_napa_glass": (7, -8),
    "us_ca_sonoma_kincade": (6, 6),
    "kr_gb_gw_uljin_samcheok": (7, 4),
    "kr_gn_sancheong_hadong": (7, 6),
    "kr_gb_uiseong_andong": (8, -11),
    "kr_gn_miryang": (7, 5),
    "us_ca_orange_silverado": (-6, 10),
    "us_hi_maui_lahaina": (8, -3),
    "us_ca_la_eaton": (7, -11),
    "us_ca_la_palisades": (7, -7),
}


def _configure_fonts(font_size: float = 9.5) -> None:
    plt.rcParams.update({
        "font.family": "sans-serif",
        "font.sans-serif": ["Apple SD Gothic Neo", "AppleGothic", "NanumGothic", "DejaVu Sans"],
        "axes.unicode_minus": False,
        "font.size": font_size,
        "axes.spines.top": False,
        "axes.spines.right": False,
    })


def _short_label(bid: str, fallback: str) -> str:
    return SHORT_NAME_MAP.get(bid, fallback[:28])


def _format_bottleneck_road(top: dict[str, Any]) -> str:
    rnm = str(top.get("road_name", "None"))
    if rnm in KR_ROAD_ROMAN:
        return KR_ROAD_ROMAN[rnm]
    if rnm.startswith("Unnamed_"):
        ways = top.get("osm_way_ids") or []
        rcls = str(top.get("road_class") or "road")
        if ways:
            return f"OSM way {ways[0]} ({rcls})"
        return f"Unnamed {rcls}"
    if len(rnm) > 28:
        return rnm[:27] + "."
    return rnm


def generate_fig1_risk_rankings(results_dir: Path) -> str:
    """Create Fig 1: Side-by-side US & South Korea 2027 Risk Rankings + ERA5 Climatology Scatter."""
    us_data = json.loads((results_dir / "us_2027_risk_rankings.json").read_text(encoding="utf-8"))["rankings"]
    kr_data = json.loads((results_dir / "kr_2027_risk_rankings.json").read_text(encoding="utf-8"))["rankings"]

    _configure_fonts(9.5)

    fig = plt.figure(figsize=(16.0, 9.2), dpi=300)
    gs = fig.add_gridspec(2, 2, height_ratios=[1.12, 1.05], width_ratios=[1.08, 1.02], hspace=0.40, wspace=0.34)

    # Panel A: United States stacked horizontal bars
    ax_us = fig.add_subplot(gs[0, 0])
    _plot_stacked_country(ax_us, us_data, "A. United States (CA & Western US) 2027 Risk Score")

    # Panel B: South Korea stacked horizontal bars
    ax_kr = fig.add_subplot(gs[0, 1])
    _plot_stacked_country(ax_kr, kr_data, "B. South Korea (Gangwon / Gyeongbuk / Gyeongnam) 2027 Risk Score")

    # Panel C: ERA5 2016-2026 Extreme Wind vs 2026 Dryness/VPD Climate Plane
    ax_clim = fig.add_subplot(gs[1, 0])
    all_b = us_data + kr_data
    for b in all_b:
        c = "#1f78b4" if b["country"] == "US" else "#e31a1c"
        mk = "o" if b["country"] == "US" else "s"
        x_val = float(b["era5"]["gust_p99_ms"])
        y_val = float(b["era5"]["soil_deficit_z"])
        sz = 45.0 + 180.0 * float(b["terrain_fuel"]["frac_slope_gt_20deg"])
        ax_clim.scatter(x_val, y_val, s=sz, color=c, marker=mk, alpha=0.85, edgecolor="black", linewidth=0.7, zorder=4)
        lbl = _short_label(b["basin_id"], b["display_name"]).split(" (")[0]
        dx, dy = CLIM_LABEL_OFFSETS.get(b["basin_id"], (6, 4))
        ha = "right" if dx < 0 else "left"
        ax_clim.annotate(
            lbl,
            (x_val, y_val),
            xytext=(dx, dy),
            textcoords="offset points",
            fontsize=7.8,
            ha=ha,
            color="#222222",
            arrowprops={"arrowstyle": "-", "color": "#aaaaaa", "lw": 0.6} if abs(dx) > 15 or abs(dy) > 9 else None,
        )
    ax_clim.axhline(0.0, color="#666666", linestyle="--", linewidth=0.9, label="2016-2025 baseline soil moisture")
    ax_clim.axvline(20.0, color="#b2182b", linestyle=":", linewidth=1.0, label="20 m/s extreme-gust human-review threshold")
    ax_clim.scatter([], [], s=75, color="#1f78b4", marker="o", edgecolor="black", label="US basins (size = slope > 20 deg share)")
    ax_clim.scatter([], [], s=75, color="#e31a1c", marker="s", edgecolor="black", label="South Korea basins")
    ax_clim.set_xlim(15.2, 27.2)
    ax_clim.set_ylim(-0.85, 3.65)
    ax_clim.set_xlabel("ERA5 Fire-Season 99th-Percentile 10 m Wind Gust (m/s)")
    ax_clim.set_ylabel("Late-2026 Soil Moisture Deficit Anomaly (z-score, + = drier)")
    ax_clim.set_title("C. Real ERA5 (2016-2026) Wind-Dryness Climate Space", fontweight="bold", loc="left")
    ax_clim.grid(alpha=0.25, linestyle="-", linewidth=0.5)
    ax_clim.legend(fontsize=7.6, loc="upper center", bbox_to_anchor=(0.5, -0.18), ncol=2, framealpha=0.94)

    # Panel D: Critical Fire-Danger Directional Wind Rose (Top US & Top KR Basin Polar Comparison)
    ax_rose = fig.add_subplot(gs[1, 1], projection="polar")
    top_us = us_data[0]
    top_kr = kr_data[0]
    sectors = ["N", "NE", "E", "SE", "S", "SW", "W", "NW"]
    angles = np.deg2rad(np.arange(0, 360, 45))
    width = np.deg2rad(34.0)
    us_freq = [float(top_us["era5"]["wind_rose_8sector"][s]["freq"]) * 100.0 for s in sectors]
    kr_freq = [float(top_kr["era5"]["wind_rose_8sector"][s]["freq"]) * 100.0 for s in sectors]
    ax_rose.set_theta_zero_location("N")
    ax_rose.set_theta_direction(-1)
    ax_rose.bar(angles - width * 0.25, us_freq, width=width * 0.48, color="#1f78b4", alpha=0.78, edgecolor="black", linewidth=0.5, label=f"US #1: {_short_label(top_us['basin_id'], '')}")
    ax_rose.bar(angles + width * 0.25, kr_freq, width=width * 0.48, color="#e31a1c", alpha=0.78, edgecolor="black", linewidth=0.5, label=f"KR #1: {_short_label(top_kr['basin_id'], '')}")
    ax_rose.set_xticks(angles)
    ax_rose.set_xticklabels(sectors, fontsize=8.5, fontweight="bold")
    ax_rose.set_ylabel("Critical-Day Share (%)", labelpad=26, fontsize=8.2)
    ax_rose.set_title("D. ERA5 Critical Fire-Danger Wind Rose (Blowing-FROM)", fontweight="bold", pad=16)
    ax_rose.legend(loc="upper center", bbox_to_anchor=(0.5, -0.14), ncol=1, fontsize=8.0, framealpha=0.94)

    # Shared legend for Panels A & B at top
    handles = [
        plt.Rectangle((0, 0), 1, 1, facecolor=PILLAR_COLORS[k], edgecolor="black", linewidth=0.4)
        for k in PILLAR_ORDER
    ]
    labels = [PILLAR_LABELS[k] for k in PILLAR_ORDER]
    fig.legend(handles, labels, loc="upper center", ncol=3, frameon=True, fontsize=8.3, bbox_to_anchor=(0.5, 0.965))
    fig.suptitle(
        "Pre-Registered Prospective 2027 US & South Korea Wildfire-Evacuation Risk Rankings (Real 2016-2026 Data)",
        fontsize=12.5,
        fontweight="bold",
        y=0.992,
    )

    out_p = results_dir / "figures" / "fig1_us_kr_2027_risk_rankings.png"
    out_p.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out_p, dpi=300, bbox_inches="tight")
    plt.close(fig)
    return "figures/fig1_us_kr_2027_risk_rankings.png"


def _plot_stacked_country(ax: Any, rows: list[dict[str, Any]], title: str) -> None:
    y = np.arange(len(rows))[::-1]
    left = np.zeros(len(rows), dtype=float)
    for k in PILLAR_ORDER:
        w = float(rows[0]["pillar_weights"][k]) * 100.0 if rows else 0.0
        vals = np.array([float(r["pillar_scores"][k]) * w for r in rows], dtype=float)
        ax.barh(y, vals, left=left, height=0.62, color=PILLAR_COLORS[k], edgecolor="black", linewidth=0.4)
        left += vals
    ax.set_yticks(y)
    ax.set_yticklabels(
        [f"#{r['rank_within_country']} {_short_label(r['basin_id'], r['display_name'])}" for r in rows],
        fontsize=8.6,
    )
    for yi, r, tot in zip(y, rows, left):
        tag = "" if r["demographic_exposure"]["is_real_data"] else "*"
        ax.text(tot + 0.9, yi, f"{r['risk_score_0_100']:.1f}{tag}", va="center", ha="left", fontsize=8.5, fontweight="bold")
    ax.set_xlim(0, 102)
    ax.set_xlabel("2027 Seasonal Fire-Evacuation Risk Score (0-100; * = KOSIS pending)")
    ax.set_title(title, fontweight="bold", loc="left", fontsize=10.2)
    ax.grid(axis="x", alpha=0.25, linewidth=0.5)


def generate_fig2_regimes_and_bottlenecks(results_dir: Path) -> str:
    """Create Fig 2: Escape-Margin Regimes, Leave-By Shrinkage, Min-Cut Bottlenecks & MILP Rescue."""
    suite = json.loads((results_dir / "prospective_2027_suite_summary.json").read_text(encoding="utf-8"))
    basins = suite["basins"]

    _configure_fonts(9.2)

    fig = plt.figure(figsize=(16.8, 10.6), dpi=300)
    gs = fig.add_gridspec(2, 2, height_ratios=[1.02, 1.05], width_ratios=[1.12, 1.0], hspace=0.50, wspace=0.26)

    labels = [
        f"[{b['country']}] {_short_label(b['basin_id'], b['display_name']).split(' (')[0]}"
        for b in basins
    ]
    y = np.arange(len(basins))[::-1]

    # Panel A: Escape-Margin Regime I / II / III Shares per Basin
    ax_reg = fig.add_subplot(gs[0, 0])
    r1 = np.array([float(b["escape_margin_regimes"]["regime_shares_pct"]["Regime_I"]) for b in basins])
    r2 = np.array([float(b["escape_margin_regimes"]["regime_shares_pct"]["Regime_II"]) for b in basins])
    r3 = np.array([float(b["escape_margin_regimes"]["regime_shares_pct"]["Regime_III"]) for b in basins])
    ax_reg.barh(y, r1, height=0.64, color="#2b83ba", edgecolor="black", linewidth=0.4, label="Regime I: Fire-Front / Standoff Limited")
    ax_reg.barh(y, r2, left=r1, height=0.64, color="#fdae61", edgecolor="black", linewidth=0.4, label="Regime II: Corridor-Throat Capacity Limited")
    ax_reg.barh(y, r3, left=r1 + r2, height=0.64, color="#d7191c", edgecolor="black", linewidth=0.4, label="Regime III: Queue-Spillback Inversion (0% under S3)")
    ax_reg.set_yticks(y)
    ax_reg.set_yticklabels(labels, fontsize=8.3)
    ax_reg.set_xlim(0, 111)
    ax_reg.set_xlabel("Share of Feasible Basin Origins (%)")
    ax_reg.set_title("A. Pre-Registered 2027 Escape-Margin Regimes (ERA5 p95 Scenario)", fontweight="bold", loc="left")
    for yi, b in zip(y, basins):
        nf = b["escape_margin_regimes"]["n_feasible_origins"]
        ax_reg.text(101.2, yi, f"n={nf}", va="center", ha="left", fontsize=7.6, color="#333333")
    ax_reg.legend(loc="upper center", bbox_to_anchor=(0.5, -0.17), ncol=1, fontsize=7.8, frameon=True)
    ax_reg.grid(axis="x", alpha=0.25, linewidth=0.5)

    # Panel B: Median Leave-By Shrinkage (L_free -> L_flow -> L_CTM -> Buffered Leave-By)
    ax_lb = fig.add_subplot(gs[0, 1])
    lf = np.array([float(b["escape_margin_regimes"]["median_L_free_min"] or 0.0) for b in basins])
    lfl = np.array([float(b["escape_margin_regimes"]["median_L_flow_min"] or 0.0) for b in basins])
    lctm = np.array([float(b["escape_margin_regimes"]["median_L_CTM_min"] or 0.0) for b in basins])
    lbuf = np.array([float(b["escape_margin_regimes"]["median_t_latest_buffered_min"] or 0.0) for b in basins])
    for yi, a, b_val, c_val, d_val in zip(y, lf, lfl, lctm, lbuf):
        ax_lb.plot([d_val, a], [yi, yi], color="#888888", linewidth=1.4, zorder=2)
    ax_lb.scatter(lf, y, facecolors="none", edgecolors="#1a9641", linewidths=1.5, s=66, marker="o", zorder=6, label="L_free (1-s free-flow)")
    ax_lb.scatter(lctm, y, color="#f46d43", s=34, marker="s", zorder=5, label="L_CTM (C4_AMR dual-map, S3)")
    ax_lb.scatter(lfl, y, color="#2b83ba", s=46, marker="D", zorder=5, label="L_flow (Exp 16 certified min-cut)")
    ax_lb.scatter(lbuf, y, color="#a50026", s=54, marker="^", zorder=7, label="Locked t_latest (-30 min safety buffer)")
    ax_lb.set_yticks(y)
    ax_lb.set_yticklabels([""] * len(basins))
    ax_lb.set_xlim(-15, 625)
    ax_lb.set_xlabel("Median Origin Leave-By Time After Upwind WUI Detection (min)")
    ax_lb.set_title("B. Escape-Margin Shrinkage & Buffered Leave-By Schedule", fontweight="bold", loc="left")
    ax_lb.grid(axis="x", alpha=0.25, linewidth=0.5)
    ax_lb.legend(loc="upper center", bbox_to_anchor=(0.5, -0.17), ncol=2, fontsize=7.6, frameon=True)

    # Panel C: Top Stdlib-Verified Dynamic Min-Cut Bottleneck Road per Basin
    ax_bn = fig.add_subplot(gs[1, 0])
    bn_caps = []
    bn_labels = []
    bn_colors = []
    for b in basins:
        bns = b.get("dynamic_mincut_bottlenecks", [])
        if bns:
            top = bns[0]
            bn_caps.append(float(top.get("edge_capacity_vph", 0.0)))
            rnm = _format_bottleneck_road(top)
            bn_labels.append(f"{_short_label(b['basin_id'], '').split(' (')[0]}: {rnm}")
        else:
            bn_caps.append(0.0)
            bn_labels.append(f"{_short_label(b['basin_id'], '').split(' (')[0]}: None")
        bn_colors.append("#1f78b4" if b["country"] == "US" else "#e31a1c")
    ax_bn.barh(y, bn_caps, height=0.62, color=bn_colors, alpha=0.84, edgecolor="black", linewidth=0.45)
    ax_bn.set_yticks(y)
    ax_bn.set_yticklabels(bn_labels, fontsize=7.6)
    for yi, cap, b in zip(y, bn_caps, basins):
        nc = b["coupled_pipeline_verification"]["exp16_mincut_certs_verified_stdlib"]
        ax_bn.text(cap + 80.0, yi, f"{cap:.0f} vph ({nc} certs)", va="center", ha="left", fontsize=7.5)
    ax_bn.set_xlim(0, max(bn_caps, default=3000.0) * 1.32)
    ax_bn.set_xlabel("Primary Controlling Min-Cut Road Capacity (veh/h) [100% Stdlib Certified]")
    ax_bn.set_title("C. Certified Separating Min-Cut Road Bottlenecks (US Blue / KR Red)", fontweight="bold", loc="left")
    ax_bn.grid(axis="x", alpha=0.25, linewidth=0.5)

    # Panel D: Exact HiGHS MILP Assisted-Rescue Pickup Capacity across F in {2, 4, 8} Vans + PNR Green Share
    ax_fl = fig.add_subplot(gs[1, 1])
    f2 = np.array([int(b["assisted_rescue_staging_plan"]["fleet_sensitivity"]["F_2"]["residents_transported"]) for b in basins])
    f4 = np.array([int(b["assisted_rescue_staging_plan"]["fleet_sensitivity"]["F_4"]["residents_transported"]) for b in basins])
    f8 = np.array([int(b["assisted_rescue_staging_plan"]["fleet_sensitivity"]["F_8"]["residents_transported"]) for b in basins])
    h = 0.25
    ax_fl.barh(y + h, f2, height=h, color="#a6cee3", edgecolor="black", linewidth=0.35, label="F = 2 vans (C=8)")
    ax_fl.barh(y, f4, height=h, color="#1f78b4", edgecolor="black", linewidth=0.35, label="F = 4 vans (primary locked)")
    ax_fl.barh(y - h, f8, height=h, color="#08306b", edgecolor="black", linewidth=0.35, label="F = 8 vans (surge)")
    ax_fl.set_yticks(y)
    ax_fl.set_yticklabels([""] * len(basins))
    max_f8 = max(f8.max() if len(f8) else 100, 100)
    for yi, v8, b in zip(y, f8, basins):
        gpct = b["assisted_rescue_staging_plan"]["pnr_abort_safety_F4"]["green_auto_prep_pct"]
        ax_fl.text(v8 + max_f8 * 0.015, yi, f"PNR 0-exp: {gpct:.0f}%", va="center", ha="left", fontsize=7.4, color="#222222")
    ax_fl.set_xlim(0, max_f8 * 1.34)
    ax_fl.set_xlabel("Certified Assisted-Rescue Pickups (Model Output, 0 Van Entrapments)")
    ax_fl.set_title("D. Exact HiGHS MILP Rescue Staging Capacity & PNR Safety (F=2, 4, 8)", fontweight="bold", loc="left")
    ax_fl.grid(axis="x", alpha=0.25, linewidth=0.5)
    ax_fl.legend(loc="upper center", bbox_to_anchor=(0.5, -0.15), ncol=3, fontsize=7.6, frameon=True)

    fig.suptitle(
        "Prospective 2027 Escape-Margin Regimes, Certified Dynamic Min-Cut Bottlenecks & MILP Assisted-Rescue Staging",
        fontsize=12.2,
        fontweight="bold",
        y=0.985,
    )

    out_p = results_dir / "figures" / "fig2_us_kr_2027_escape_regimes_and_bottlenecks.png"
    out_p.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out_p, dpi=300, bbox_inches="tight")
    plt.close(fig)
    return "figures/fig2_us_kr_2027_escape_regimes_and_bottlenecks.png"


def generate_all_figures(results_dir: Path) -> list[str]:
    return [
        generate_fig1_risk_rankings(results_dir),
        generate_fig2_regimes_and_bottlenecks(results_dir),
    ]


if __name__ == "__main__":
    rdir = Path(sys.argv[1]) if len(sys.argv) > 1 else (ROOT / "results_prospective_2027")
    figs = generate_all_figures(rdir)
    print("Generated figures:", figs)
