"""R-a figure (reporting only, added after the freeze; reads out/ files written by the frozen run.py).
Left: Camp 2018 road cells coloured by minutes gained (E' - E), documented ROAD_BLOCKED events as dots (red = miss
under E'). Right: share of reached communities with a positive lead, run E40 vs Ep40, per fire and pooled."""
import csv
import json
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

HERE = Path(__file__).resolve().parent
RLF = Path("/Users/jp/Desktop/wfg-road-lost-first")


def rd(p):
    with open(p) as f:
        return list(csv.DictReader(f))


def main():
    fire = "camp_2018"
    tb = {r["cell"]: r for r in rd(HERE / "out" / fire / "tightened_bounds.csv")}
    cb = {r["cell"]: r for r in rd(RLF / "fires" / fire / "out" / "cell_bounds.csv")}
    ev = rd(HERE / "out" / fire / "events_coverage.csv")
    P = json.loads((HERE / "out" / "pooled_test.json").read_text())
    fig, (ax, bx) = plt.subplots(1, 2, figsize=(11, 5), gridspec_kw={"width_ratios": [1.3, 1]})
    xs = [float(cb[c]["cx"]) / 1000 for c in tb]
    ys = [float(cb[c]["cy"]) / 1000 for c in tb]
    gs = [float(tb[c]["gain_min"]) for c in tb]
    sc = ax.scatter(xs, ys, c=gs, s=6, marker="s", cmap="viridis", vmin=0, vmax=max(60.0, min(max(gs), 240)))
    fig.colorbar(sc, ax=ax, label="earliest bound moved later, E' - E (min)")
    for miss, col, lab in (("0", "white", "documented blocking at or after E'"), ("1", "red", "documented blocking before E' (miss)")):
        pts = [(float(cb[e["cell"]]["cx"]) / 1000, float(cb[e["cell"]]["cy"]) / 1000) for e in ev
               if e["status"] == "scored" and e["miss_Ep"] == miss and e["cell"] in cb]
        if pts:
            ax.scatter([p[0] for p in pts], [p[1] for p in pts], s=10, facecolor=col, edgecolor="black", linewidth=0.4,
                       label="%s (n=%d)" % (lab, len(pts)))
    ax.set_xlabel("UTM 10N easting (km)")
    ax.set_ylabel("northing (km)")
    ax.set_aspect("equal")
    ax.legend(loc="lower left", fontsize=8, framealpha=0.9)
    names = {"camp_2018": "Camp", "creek_2020": "Creek", "palisades_2025": "Palisades", "eaton_2025": "Eaton"}
    pf = P["per_fire"]
    labels = [names[f] for f in pf] + ["pooled"]
    e0 = [pf[f]["positive_E40"] / pf[f]["reached_ok"] * 100 for f in pf] + [P["pooled"]["share_E40"] * 100]
    e1 = [pf[f]["positive_Ep40"] / pf[f]["reached_ok"] * 100 for f in pf] + [P["pooled"]["share_Ep40"] * 100]
    x = range(len(labels))
    bx.bar([i - 0.2 for i in x], e0, 0.4, color="#9aa5b1", label="run E40 (earliest bounds)")
    bx.bar([i + 0.2 for i in x], e1, 0.4, color="#2b6cb0", label="run Ep40 (tightened, v = 10 km/h)")
    bx.set_xticks(list(x))
    bx.set_xticklabels(labels)
    bx.set_ylabel("reached communities with positive lead (%)")
    bx.legend(fontsize=8)
    for a in (ax, bx):
        for s in a.spines.values():
            s.set_visible(True)
    fig.tight_layout()
    fig.savefig(HERE / "figure_ra.png", dpi=110)


if __name__ == "__main__":
    main()
