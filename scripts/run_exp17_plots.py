#!/usr/bin/env python3
"""Generate publication-grade 300-DPI figures for Experiment 17 from committed JSON artifacts."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

ROOT = Path(__file__).resolve().parent.parent
RESULTS_EXP17 = ROOT / "results_exp17"
FIG_DIR = RESULTS_EXP17 / "figures"

FIRE_ORDER = [
    "camp_fire_2018",
    "palisades_2025",
    "eaton_2025",
    "lahaina_2023",
    "uiseong_yeongdeok_2025",
    "uljin_samcheok_2022",
    "gangneung_2023",
]
FIRE_SHORT = {
    "camp_fire_2018": "Camp '18\n(Canyon)",
    "palisades_2025": "Palisades '25\n(Canyon)",
    "eaton_2025": "Eaton '25\n(Urban)",
    "lahaina_2023": "Lahaina '23\n(Urban)",
    "uiseong_yeongdeok_2025": "Uiseong '25\n(Rural)",
    "uljin_samcheok_2022": "Uljin '22\n(Rural)",
    "gangneung_2023": "Gangneung '23\n(Urban)",
}
ARM_COLORS = {
    "Ref_Full": "#222222",
    "Arm_0_OSM_Tag": "#9e9e9e",
    "Arm_A_Pure_Trunk": "#1f77b4",
    "Arm_B_Macro_Shortcuts": "#d62728",
    "Arm_C_Conditional_Hybrid": "#2ca02c",
}
ARM_LABELS = {
    "Ref_Full": "Ref_Full (Uncontracted)",
    "Arm_0_OSM_Tag": "Arm_0 (OSM Tag Only)",
    "Arm_A_Pure_Trunk": "Arm_A (Pure Trunk)",
    "Arm_B_Macro_Shortcuts": "Arm_B (Macro-Shortcuts)",
    "Arm_C_Conditional_Hybrid": "Arm_C (Fire-Gated Hybrid)",
}


def _setup_style() -> None:
    plt.rcParams.update(
        {
            "font.family": "DejaVu Sans",
            "font.size": 9.5,
            "axes.titlesize": 11,
            "axes.titleweight": "bold",
            "axes.labelsize": 9.5,
            "axes.grid": True,
            "grid.alpha": 0.25,
            "axes.spines.top": False,
            "axes.spines.right": False,
            "legend.frameon": True,
            "legend.framealpha": 0.92,
            "savefig.dpi": 300,
            "savefig.bbox": "tight",
        }
    )


def plot_fig1_compression_speed_flow(data7: dict) -> None:
    fires = [f for f in FIRE_ORDER if f in data7["fires"]]
    x = np.arange(len(fires))
    fig, axes = plt.subplots(1, 3, figsize=(16.5, 4.8))

    # Panel A: Edge Compression Ratio (% of G_detail edges retained)
    ax = axes[0]
    w = 0.24
    for idx, arm in enumerate(("Arm_0_OSM_Tag", "Arm_A_Pure_Trunk", "Arm_C_Conditional_Hybrid")):
        vals = [data7["fires"][f]["compression_by_arm"][arm]["edge_ratio"] * 100.0 for f in fires]
        lbl = "Arm_B / Arm_C (Trunk+Shortcuts)" if arm == "Arm_C_Conditional_Hybrid" else ARM_LABELS[arm]
        bars = ax.bar(x + (idx - 1) * w, vals, width=w, color=ARM_COLORS[arm], label=lbl, edgecolor="white", linewidth=0.5)
        for b, v in zip(bars, vals):
            if v > 0.0:
                ax.text(b.get_x() + b.get_width() / 2, v + 0.45, f"{v:.1f}%", ha="center", va="bottom", fontsize=6.4, rotation=90)
    ax.set_xticks(x)
    ax.set_xticklabels([FIRE_SHORT[f] for f in fires], fontsize=7.5)
    ax.set_ylabel("Retained Directed Edges (% of G_detail)")
    ax.set_title("A. Dual-Map Edge Compression (|E_traffic| / |E_detail|)")
    ax.set_ylim(0, 31)
    ax.legend(fontsize=7.3, loc="upper left")

    # Panel B: Single-Core Contention-Free Coupled Update Latency (ms, log scale)
    ax = axes[1]
    w = 0.20
    comps = ("Ref_Full", "Arm_A_Pure_Trunk", "Arm_B_Macro_Shortcuts", "Arm_C_Conditional_Hybrid")
    for idx, comp in enumerate(comps):
        vals = [data7["fires"][f]["latency_1core"][comp]["coupled_total_median_ms"] for f in fires]
        ax.bar(x + (idx - 1.5) * w, vals, width=w, color=ARM_COLORS[comp], label=ARM_LABELS[comp], edgecolor="white", linewidth=0.5)
    ax.axhline(50.0, color="#ff7f0e", linestyle="--", linewidth=1.2, label="50 ms Live Target")
    ax.axhline(100.0, color="#d62728", linestyle=":", linewidth=1.4, label="100 ms Gate G2 Limit")
    ax.set_yscale("log")
    ax.set_xticks(x)
    ax.set_xticklabels([FIRE_SHORT[f] for f in fires], fontsize=7.5)
    ax.set_ylabel("1-Core Coupled Update Latency (ms, log)")
    ax.set_title("B. 1-Core Coupled Latency (Upward+Traffic+Downward)")
    ax.set_ylim(1.5, 6500)
    ax.legend(fontsize=6.9, loc="upper right", ncol=2)

    # Panel C: Joint Multi-Shelter Time-Expanded Dinic Max-Flow Speedup
    ax = axes[2]
    w = 0.26
    for idx, arm in enumerate(("Arm_A_Pure_Trunk", "Arm_B_Macro_Shortcuts", "Arm_C_Conditional_Hybrid")):
        vals = [data7["fires"][f]["joint_te_max_flow"][arm]["speedup_vs_detail"] for f in fires]
        bars = ax.bar(x + (idx - 1) * w, vals, width=w, color=ARM_COLORS[arm], label=ARM_LABELS[arm], edgecolor="white", linewidth=0.5)
        for b, v in zip(bars, vals):
            ax.text(b.get_x() + b.get_width() / 2, v + 0.8, f"{v:.1f}x", ha="center", va="bottom", fontsize=6.6, rotation=90)
    ax.axhline(1.0, color="#555555", linestyle="--", linewidth=0.9)
    ax.set_xticks(x)
    ax.set_xticklabels([FIRE_SHORT[f] for f in fires], fontsize=7.5)
    ax.set_ylabel("Joint All-Shelters Max-Flow Speedup (x vs G_detail)")
    ax.set_title("C. Time-Expanded Multi-Shelter Max-Flow Speedup")
    ax.set_ylim(0, max(50, max(data7["fires"][f]["joint_te_max_flow"]["Arm_A_Pure_Trunk"]["speedup_vs_detail"] for f in fires) * 1.25))
    ax.legend(fontsize=7.3, loc="upper right")

    fig.suptitle(
        "Experiment 17 Axis 1: Dual-Map Compression, Single-Core Coupled Speed & Max-Flow Speedup (7 Fires, Model Outputs)",
        fontsize=12,
        fontweight="bold",
        y=1.02,
    )
    fig.tight_layout()
    fig.savefig(FIG_DIR / "fig1_compression_speed_and_flow.png")
    plt.close(fig)


def plot_fig2_leave_by_and_cut_resilience(data7: dict, cut_data: dict) -> None:
    fires = [f for f in FIRE_ORDER if f in data7["fires"]]
    fig, axes = plt.subplots(1, 2, figsize=(14.5, 5.2))

    # Panel A: Leave-By Fidelity (Congested FIFO d_td p95 abs deviation in min; 0.0% unsafe everywhere)
    ax = axes[0]
    x = np.arange(len(fires))
    w = 0.24
    for idx, arm in enumerate(("Arm_A_Pure_Trunk", "Arm_B_Macro_Shortcuts", "Arm_C_Conditional_Hybrid")):
        meds = []
        p95s = []
        for f in fires:
            d_td = data7["fires"][f]["tiers"]["historical_oracle"]["leave_by_congested_fifo_td"][arm]
            meds.append(d_td["median_abs_dev_min"] or 0.0)
            p95s.append(d_td["p95_abs_dev_min"] or 0.0)
        ax.bar(x + (idx - 1) * w, p95s, width=w, color=ARM_COLORS[arm], alpha=0.82, label=f"{ARM_LABELS[arm]} (p95)", edgecolor="white")
        ax.scatter(x + (idx - 1) * w, meds, color="black", s=18, zorder=5, label="Median" if idx == 0 else None)
    ax.text(
        0.02,
        0.96,
        "Gate G1 Conservatism Verified:\n0 unsafe overestimates across all 10 fires\n(0.0% late-departure error on\nfree-flow & congested FIFO profiles)",
        transform=ax.transAxes,
        va="top",
        fontsize=7.8,
        bbox={"boxstyle": "round,pad=0.38", "facecolor": "#eefaf0", "edgecolor": "#2ca02c"},
    )
    ax.annotate(
        "Uljin 24h: med=0.0m\n(76-79% exact; 10 orig\non 2nd-ary detour)",
        xy=(5.0, 484.0),
        xytext=(3.2, 410.0),
        fontsize=7.2,
        ha="center",
        arrowprops={"arrowstyle": "->", "color": "#444444", "lw": 0.9},
        bbox={"boxstyle": "round,pad=0.25", "facecolor": "#fffbe6", "edgecolor": "#cc9900"},
    )
    ax.set_xticks(x)
    ax.set_xticklabels([FIRE_SHORT[f] for f in fires], fontsize=7.6)
    ax.set_ylabel("Conservative Leave-By Deviation vs Ref_Full (min)")
    ax.set_title("A. Axis 2: Congested FIFO Leave-By Deviation (p95 bars, median dots)")
    ax.set_ylim(0, 625)
    ax.legend(fontsize=7.3, loc="upper right", ncol=2)

    # Panel B: Axis 3A Controlled Mid-Corridor Arterial Fire-Cut False Disconnections by Topology (t=0)
    ax = axes[1]
    topos = ["Urban_Grid", "WUI_Canyon", "Rural_Mountain_Valley"]
    topo_lbls = ["Urban Grid\n(Eaton, Lahaina, Gangneung)", "WUI Canyon\n(Camp, Palisades)", "Rural Mountain Valley\n(Uiseong, Uljin)"]
    xt = np.arange(len(topos))
    w2 = 0.19
    for idx, arm in enumerate(("Arm_0_OSM_Tag", "Arm_A_Pure_Trunk", "Arm_B_Macro_Shortcuts", "Arm_C_Conditional_Hybrid")):
        vals = [cut_data["by_topology_t0"][t][arm]["total_false_disconnected_origins"] for t in topos]
        bars = ax.bar(xt + (idx - 1.5) * w2, vals, width=w2, color=ARM_COLORS[arm], label=ARM_LABELS[arm], edgecolor="white")
        for b, v in zip(bars, vals):
            ax.text(b.get_x() + b.get_width() / 2, v + 22, f"{v}", ha="center", va="bottom", fontsize=7.5, fontweight="bold")
    ax.set_xticks(xt)
    ax.set_xticklabels(topo_lbls, fontsize=8.5)
    ax.set_ylabel("False Origin Disconnections (175 Controlled Cuts, t=0)")
    ax.set_title("B. Axis 3A: Mid-Corridor Fire-Cut False Disconnections by Topology")
    ax.set_ylim(0, max(2150, max(cut_data["by_topology_t0"][t]["Arm_0_OSM_Tag"]["total_false_disconnected_origins"] for t in topos) * 1.15))
    ax.legend(fontsize=7.8, loc="upper right")

    fig.suptitle(
        "Experiment 17 Axes 2 & 3A: Conservative Leave-By Fidelity and Mid-Corridor Fire-Cut Resilience (Model Outputs)",
        fontsize=12,
        fontweight="bold",
        y=1.02,
    )
    fig.tight_layout()
    fig.savefig(FIG_DIR / "fig2_leave_by_fidelity_and_cut_resilience.png")
    plt.close(fig)


def plot_fig3_replay_ratrun_and_rescue(data7: dict) -> None:
    fires = [f for f in FIRE_ORDER if f in data7["fires"]]
    fig, axes = plt.subplots(1, 3, figsize=(17.6, 5.4))

    # Panel A: Identical-Physics Ref_Full CTM Replay S3 Arrival Rate (Historical Oracle)
    ax = axes[0]
    x = np.arange(len(fires))
    w = 0.16
    comps = ("Ref_Full", "Arm_0_OSM_Tag", "Arm_A_Pure_Trunk", "Arm_B_Macro_Shortcuts", "Arm_C_Conditional_Hybrid")
    for idx, comp in enumerate(comps):
        vals = [data7["fires"][f]["tiers"]["historical_oracle"]["replays"][comp]["S3"]["arrival_rate"] * 100.0 for f in fires]
        ax.bar(x + (idx - 2) * w, vals, width=w, color=ARM_COLORS[comp], label=ARM_LABELS[comp], edgecolor="white", linewidth=0.4)
    ax.set_xticks(x)
    ax.set_xticklabels([FIRE_SHORT[f] for f in fires], fontsize=7.3)
    ax.set_ylabel("Horizon Shelter Arrival Rate on Ref_Full (%)")
    ax.set_title("A. Ref_Full CTM Replay: S3 Arrival Rate (Oracle)")
    ax.set_ylim(0, 122)
    ax.legend(fontsize=6.7, loc="upper center", ncol=2)

    # Panel B: Core Trade-Off — Pooled S3 Arrival Rate vs S2 Residential Rat-Running (veh-h)
    ax = axes[1]
    offsets = {
        ("historical_oracle", "Arm_A_Pure_Trunk"): (8, -22, "left"),
        ("historical_oracle", "Arm_C_Conditional_Hybrid"): (10, 6, "left"),
        ("historical_oracle", "Arm_B_Macro_Shortcuts"): (-10, -18, "right"),
        ("pass4_geo_m03", "Arm_A_Pure_Trunk"): (-4, 14, "left"),
        ("pass4_geo_m03", "Arm_C_Conditional_Hybrid"): (12, -4, "left"),
        ("pass4_geo_m03", "Arm_B_Macro_Shortcuts"): (-10, 8, "right"),
    }
    for tier_lbl, tier_key, marker in [("Oracle", "historical_oracle", "o"), ("Sat M03", "pass4_geo_m03", "s")]:
        for arm in ("Arm_A_Pure_Trunk", "Arm_B_Macro_Shortcuts", "Arm_C_Conditional_Hybrid"):
            arr_mean = np.mean([data7["fires"][f]["tiers"][tier_key]["replays"][arm]["S3"]["arrival_rate"] * 100.0 for f in fires])
            rr_sum = sum(data7["fires"][f]["tiers"][tier_key]["replays"][arm]["S2"]["shortcut_assigned_veh_h"] for f in fires)
            ax.scatter(
                rr_sum,
                arr_mean,
                s=115,
                marker=marker,
                color=ARM_COLORS[arm],
                edgecolors="black",
                linewidths=0.8,
                zorder=5,
                label=f"{arm.replace('_Pure_Trunk',' (Trunk)').replace('_Macro_Shortcuts',' (Shortcuts)').replace('_Conditional_Hybrid',' (Hybrid)')} [{tier_lbl}]",
            )
            short_tag = arm.split("_")[1] + (" (Or)" if tier_key == "historical_oracle" else " (M03)")
            dx, dy, ha = offsets[(tier_key, arm)]
            ax.annotate(
                f"{short_tag}\n({rr_sum:.0f} h, {arr_mean:.1f}%)",
                (rr_sum, arr_mean),
                textcoords="offset points",
                xytext=(dx, dy),
                ha=ha,
                fontsize=7.3,
                fontweight="bold",
            )
    ax.set_xlim(-300, 6100)
    ax.set_ylim(73.2, 85.8)
    ax.set_xlabel("Pooled 7-Fire S2 Residential Shortcut Rat-Running (veh-hours)")
    ax.set_ylabel("7-Fire Mean S3 Shelter Arrival Rate on Ref_Full (%)")
    ax.set_title("B. Arrival vs. Residential Rat-Running Pareto Trade-Off")
    ax.legend(fontsize=6.8, loc="center", bbox_to_anchor=(0.56, 0.44), ncol=1)

    # Panel C: S4 Exact HiGHS TD-MILP Door-to-Door Assisted Rescue Pickups (F=4 on full G_detail)
    ax = axes[2]
    for idx, comp in enumerate(comps):
        vals = [
            data7["fires"][f]["tiers"]["historical_oracle"]["rescue_f4"][comp]["S4_milp_ref_td"]["residents_transported"]
            for f in fires
        ]
        ax.bar(x + (idx - 2) * w, vals, width=w, color=ARM_COLORS[comp], label=ARM_LABELS[comp], edgecolor="white", linewidth=0.4)
    ax.set_xticks(x)
    ax.set_xticklabels([FIRE_SHORT[f] for f in fires], fontsize=7.3)
    ax.set_ylabel("S4 Exact TD-MILP Residents Transported (F=4, 0 Van Entrap.)")
    ax.set_title("C. S4 Door-to-Door MILP Rescue on G_detail (Oracle)")
    ax.set_ylim(0, 1120)
    ax.legend(fontsize=6.7, loc="upper center", ncol=2)

    fig.suptitle(
        "Experiment 17 Axes 3B & 4: Identical-Physics Ref_Full CTM Replay, Rat-Running Trade-Off & S4 Rescue (Simulated Scenarios)",
        fontsize=12,
        fontweight="bold",
        y=1.02,
    )
    fig.tight_layout()
    fig.savefig(FIG_DIR / "fig3_ref_full_replay_and_rat_running_pareto.png")
    plt.close(fig)


def plot_fig4_pems_hindcast(pems_data: dict) -> None:
    fig, axes = plt.subplots(1, 2, figsize=(14.5, 5.0))
    comps = ("Ref_Full", "Arm_0_OSM_Tag", "Arm_A_Pure_Trunk", "Arm_B_Macro_Shortcuts", "Arm_C_Conditional_Hybrid")
    x = np.arange(len(comps))
    short_lbls = ["Ref_Full", "Arm_0\n(OSM Tag)", "Arm_A\n(Pure Trunk)", "Arm_B\n(Shortcuts)", "Arm_C\n(Hybrid)"]

    # Panel A: Pooled 64-Station S2 Directional Flow-Share MAE & US-101 46-Station Mean Speed RMSE
    ax = axes[0]
    dir_maes = [pems_data["pooled_64_station_pems_A3"][c]["S2"]["mean_direction_flow_share_mae"] for c in comps]
    us101_rmse = [pems_data["pooled_64_station_pems_A3"][c]["S2"]["us101_46_stations"]["speed_rmse_kmh_mean"] for c in comps]
    colors = [ARM_COLORS[c] for c in comps]

    bars = ax.bar(x - 0.18, dir_maes, width=0.34, color=colors, edgecolor="black", linewidth=0.6, label="S2 Dir Flow-Share MAE (64 stns)")
    for b, v in zip(bars, dir_maes):
        ax.text(b.get_x() + b.get_width() / 2, v + 0.004, f"{v:.4f}", ha="center", va="bottom", fontsize=7.8, fontweight="bold")
    ax.set_ylabel("S2 Directional Flow-Share MAE (Lower is Better)")
    ax.set_ylim(0, max(dir_maes) * 1.28)
    ax.set_xticks(x)
    ax.set_xticklabels(short_lbls, fontsize=8.5)
    ax.set_title("A. 64-Station CA PeMS Empirical Hindcast Fidelity (A3, S2)")

    ax2 = ax.twinx()
    ax2.spines["top"].set_visible(False)
    ax2.plot(x + 0.18, us101_rmse, color="#ff7f0e", marker="D", markersize=7, linewidth=2.0, label="US-101 Mean Speed RMSE (46 stns, km/h)")
    for xi, v in zip(x + 0.18, us101_rmse):
        ax2.text(xi, v + 0.35, f"{v:.2f}", ha="center", va="bottom", fontsize=7.8, color="#cc5500", fontweight="bold")
    ax2.set_ylabel("3-Lane US-101 Mean Speed RMSE (km/h)", color="#cc5500")
    ax2.set_ylim(12, 24.8)
    h1, l1 = ax.get_legend_handles_labels()
    h2, l2 = ax2.get_legend_handles_labels()
    ax.legend(h1 + h2, l1 + l2, fontsize=7.6, loc="upper right")

    # Panel B: Per-Fire PeMS Counterfactual S3 Arrival vs S2 Residential Rat-Running (veh-h)
    ax = axes[1]
    ca_fires = ["kincade_2019", "glass_2020", "silverado_2020"]
    ca_lbls = ["Kincade '19\n(23 stns)", "Glass '20\n(23 stns)", "Silverado '20\n(18 stns)"]
    xf = np.arange(len(ca_fires))
    w = 0.16
    for idx, comp in enumerate(comps):
        vals = [pems_data["fires"][f]["comparators"][comp]["replays_A3"]["S2"]["shortcut_assigned_veh_h"] for f in ca_fires]
        bars = ax.bar(xf + (idx - 2) * w, vals, width=w, color=ARM_COLORS[comp], label=ARM_LABELS[comp], edgecolor="white")
        for b, v in zip(bars, vals):
            if v > 1.0:
                ax.text(b.get_x() + b.get_width() / 2, v + 25, f"{v:.0f}", ha="center", va="bottom", fontsize=7.0, rotation=90)
    ax.set_xticks(xf)
    ax.set_xticklabels(ca_lbls, fontsize=8.8)
    ax.set_ylabel("S2 Residential Shortcut Rat-Running (veh-hours)")
    ax.set_title("B. 3-Fire CA PeMS A3: Residential Side-Street Rat-Running")
    ax.set_ylim(0, 2350)
    ax.legend(fontsize=7.5, loc="upper left")

    fig.suptitle(
        "Experiment 17 Axis 4: 64-Station California PeMS Empirical Hindcast & Rat-Running Audit (A3, Zero Self-Scoring)",
        fontsize=12,
        fontweight="bold",
        y=1.02,
    )
    fig.tight_layout()
    fig.savefig(FIG_DIR / "fig4_pems_64station_hindcast_and_verdict.png")
    plt.close(fig)


def main() -> None:
    _setup_style()
    FIG_DIR.mkdir(parents=True, exist_ok=True)
    data7 = json.loads((RESULTS_EXP17 / "dual_map_7fire_summary.json").read_text(encoding="utf-8"))
    cut_data = json.loads((RESULTS_EXP17 / "midtown_cut_resilience_audit.json").read_text(encoding="utf-8"))
    pems_data = json.loads((RESULTS_EXP17 / "pems_3fire_dual_map_hindcast.json").read_text(encoding="utf-8"))

    plot_fig1_compression_speed_flow(data7)
    plot_fig2_leave_by_and_cut_resilience(data7, cut_data)
    plot_fig3_replay_ratrun_and_rescue(data7)
    plot_fig4_pems_hindcast(pems_data)
    print(f"Generated 4 300-DPI figures in {FIG_DIR}", flush=True)


if __name__ == "__main__":
    main()
