"""Gap map: layers (rows) by gaps (columns), coloured by score.

Usage: python3 gap_map.py GAPS_CSV OUT_PNG
No network. Needs matplotlib.

Expected csv columns (as in gaps_draft.csv / gaps.csv):
  id, layers (semicolon-separated: detection, forecast, routing, evacuation, cross),
  total (number), system_has (none | partial | yes), title (optional),
  kill_search (optional; CLOSED gaps are drawn hatched and greyed).
"""
import csv
import os
import sys

os.environ.setdefault("MPLCONFIGDIR", os.path.join(os.environ.get("TMPDIR", "/tmp"), "mpl-gapmap"))
import matplotlib  # noqa: E402
matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib.colors import Normalize  # noqa: E402
from matplotlib.lines import Line2D  # noqa: E402
from matplotlib.patches import Patch  # noqa: E402

LAYERS = ["detection", "forecast", "routing", "evacuation", "cross"]
MAX_SCORE = 80.0


def read(path):
    rows = []
    with open(path, newline="") as f:
        for r in csv.DictReader(f):
            try:
                tot = float(r.get("total", "") or "nan")
            except ValueError:
                tot = float("nan")
            layers = [x.strip().lower() for x in (r.get("layers") or "").replace(",", ";").split(";") if x.strip()]
            rows.append(dict(id=r.get("id", "?"), layers=layers, total=tot,
                             has=(r.get("system_has") or "none").strip().lower(),
                             kill=(r.get("kill_search") or "").strip().upper(),
                             title=r.get("title", "")))
    rows.sort(key=lambda r: -(r["total"] if r["total"] == r["total"] else -1))
    return rows


def main():
    if len(sys.argv) != 3:
        sys.exit("usage: python3 gap_map.py GAPS_CSV OUT_PNG")
    rows = read(sys.argv[1])
    n = len(rows)
    fig, ax = plt.subplots(figsize=(max(8, 0.62 * n + 3), 4.6))
    cmap = plt.get_cmap("viridis")
    norm = Normalize(vmin=30, vmax=MAX_SCORE)
    for j, r in enumerate(rows):
        closed = r["kill"].startswith("CLOSED")
        for i, layer in enumerate(LAYERS):
            if layer not in r["layers"]:
                ax.add_patch(plt.Rectangle((j, i), 1, 1, facecolor="#f2f2f2", edgecolor="white", lw=1.5))
                continue
            color = "#bbbbbb" if closed or r["total"] != r["total"] else cmap(norm(r["total"]))
            ax.add_patch(plt.Rectangle((j, i), 1, 1, facecolor=color, edgecolor="white", lw=1.5,
                                       hatch="///" if closed else None))
            if r["has"] in ("partial", "yes") and r["layers"] and layer == r["layers"][0]:
                ax.plot(j + 0.5, i + 0.5, marker="o" if r["has"] == "yes" else "^",
                        ms=8, mfc="white", mec="black", mew=1.2)
        lbl = r["id"] if r["total"] != r["total"] else f"{r['id']}\n{int(round(r['total']))}"
        ax.text(j + 0.5, len(LAYERS) + 0.1, lbl, ha="center", va="top", fontsize=8)
    ax.set_xlim(0, n)
    ax.set_ylim(len(LAYERS) + 0.75, 0)
    ax.set_yticks([i + 0.5 for i in range(len(LAYERS))])
    ax.set_yticklabels(LAYERS)
    ax.set_xticks([])
    for s in ax.spines.values():
        s.set_visible(False)
    ax.set_title("Gaps by layer, ranked by score (left = highest)", fontsize=11, loc="left")
    sm = plt.cm.ScalarMappable(cmap=cmap, norm=norm)
    cb = fig.colorbar(sm, ax=ax, fraction=0.025, pad=0.01)
    cb.set_label(f"score (of {int(MAX_SCORE)})")
    handles = [Line2D([], [], marker="^", ls="", mfc="white", mec="black", label="my system has part of it (marked on main layer)"),
               Line2D([], [], marker="o", ls="", mfc="white", mec="black", label="my system has it"),
               Patch(facecolor="#bbbbbb", hatch="///", label="closed by kill search")]
    ax.legend(handles=handles, loc="upper left", bbox_to_anchor=(0, -0.02), ncol=3, frameon=False, fontsize=8)
    fig.tight_layout()
    fig.savefig(sys.argv[2], dpi=150)
    print("wrote", sys.argv[2], "gaps:", n)


if __name__ == "__main__":
    main()
