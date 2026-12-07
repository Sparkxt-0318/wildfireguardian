"""F-a figure: per fire, unsafe share (x) against mean minutes lost (y), one marker per forecast, persistence marked;
left panel reference E (earliest bounds), right panel reference U (latest bounds).

    python3 make_figure.py <summary.json> <out.png>
"""
import json
import sys

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

MARK = {"persistence": ("s", "#444444"), "buffer": ("o", "#1f77b4"), "wind10": ("^", "#d62728"),
        "leave_now": ("D", "#2ca02c")}
LABEL = {"persistence": "persistence (no new burn)", "buffer": "fixed buffer 3.8/5.0 km", "wind10": "10% wind rule",
         "leave_now": "leave at issue"}
FIRE_FACE = {"camp_2018": "full", "creek_2020": "none", "palisades_2025": "left", "eaton_2025": "bottom"}


def main(src, dst):
    S = json.load(open(src))
    fig, axes = plt.subplots(1, 2, figsize=(9, 4), sharey=True)
    for ax, side in zip(axes, ("E", "U")):
        pf = S["by_ref"][side]["per_fire"]
        for fire, d in pf.items():
            for f, (m, col) in MARK.items():
                p = d.get(f)
                if not p or not p["n"]:
                    continue
                ax.plot(p["unsafe"], p["lost"], marker=m, color=col, markersize=8 if f == "persistence" else 6,
                        fillstyle=FIRE_FACE.get(fire, "full"), linestyle="none")
        ax.set_xlabel("unsafe share (forecast leave-by later than observed)")
        ax.set_title("reference %s" % side, fontsize=10, loc="left")
        ax.set_xlim(-0.03, 1.03)
        for s in ax.spines.values():
            s.set_visible(True)
    axes[0].set_ylabel("mean minutes lost")
    from matplotlib.lines import Line2D
    h = [Line2D([], [], marker=m, color=c, linestyle="none", label=LABEL[f]) for f, (m, c) in MARK.items()]
    h += [Line2D([], [], marker="o", color="k", fillstyle=fs, linestyle="none", label=fi) for fi, fs in FIRE_FACE.items()]
    fig.legend(handles=h, loc="lower center", ncol=4, fontsize=8, frameon=False)
    fig.tight_layout(rect=(0, 0.14, 1, 1))
    fig.savefig(dst, dpi=130)


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
