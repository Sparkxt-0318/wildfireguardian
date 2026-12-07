"""Figure: pooled share of communities with positive warning margin over revisit R (x) and delivery delay D (y),
smallest detectable area fixed, bound U, alert delay 15 min. Real sensors drawn as markers.

    python3 -m f1da.figure      (after run_all)
"""
from __future__ import annotations

import csv
import json
import os
from pathlib import Path

os.environ.setdefault("MPLCONFIGDIR", os.environ.get("TMPDIR", "/tmp"))
import matplotlib  # noqa: E402
matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402

BUILD = Path(__file__).resolve().parents[1]
WORK = Path("/Users/jp/Desktop/wfg-software-max/work/F1-Da")
A_FIG = 0.001


def main():
    rows = [r for r in csv.DictReader(open(WORK / "grid_sharepos_all.csv")) if float(r["A_km2"]) == A_FIG]
    Rs = sorted({float(r["R_min"]) for r in rows})
    Ds = sorted({float(r["D_min"]) for r in rows})
    Z = np.full((len(Ds), len(Rs)), np.nan)
    for r in rows:
        Z[Ds.index(float(r["D_min"])), Rs.index(float(r["R_min"]))] = 100 * float(r["share_pos"])
    res = json.load(open(BUILD / "RESULTS.json"))
    prim = {r["setup"]: r for r in res["setups_primary"]}
    fig, ax = plt.subplots(figsize=(6.4, 4.4), dpi=150)
    im = ax.imshow(Z, origin="lower", aspect="auto", cmap="viridis", vmin=0, vmax=100)
    ax.set_xticks(range(len(Rs)))
    ax.set_xticklabels(["%g" % v for v in Rs], fontsize=8)
    ax.set_yticks(range(len(Ds)))
    ax.set_yticklabels(["%g" % v for v in Ds], fontsize=8)
    ax.set_xlabel("revisit R (min)")
    ax.set_ylabel("delivery delay D (min)")
    for i in range(len(Ds)):
        for j in range(len(Rs)):
            ax.text(j, i, "%.0f" % Z[i, j], ha="center", va="center", fontsize=6,
                    color="white" if Z[i, j] < 60 else "black")
    if "GOES_10min" in prim:
        ax.plot(Rs.index(10.0), Ds.index(5.0), marker="o", mfc="none", mec="red", ms=14, mew=1.5)
        ax.annotate("GOES as specified: %.0f%%" % (100 * prim["GOES_10min"]["share_pos"]), (Rs.index(10.0), Ds.index(5.0)),
                    xytext=(10, 18), textcoords="offset points", color="red", fontsize=8)
    if "POLAR_D180" in prim:
        ax.text(0.99, 1.02, "polar, real passes, D 180 min: %.0f%%" % (100 * prim["POLAR_D180"]["share_pos"]),
                transform=ax.transAxes, ha="right", va="bottom", fontsize=8)
    cb = fig.colorbar(im, ax=ax)
    cb.set_label("communities with positive margin (%)")
    for s in ax.spines.values():
        s.set_visible(True)
    fig.tight_layout()
    fig.savefig(BUILD / "fig_margin_heatmap.png")
    print("wrote", BUILD / "fig_margin_heatmap.png")


if __name__ == "__main__":
    main()
