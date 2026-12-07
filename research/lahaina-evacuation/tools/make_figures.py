"""Figures for RESULTS.md, drawn from data/ and runs/ only. Style: framed axes, no titles inside the plot (the
captions are in RESULTS.md).

    python3 tools/make_figures.py
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

os.environ.setdefault("MPLCONFIGDIR", os.path.join(os.environ.get("TMPDIR", "/tmp"), "mpl"))
import matplotlib  # noqa: E402
matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from lahaina.instance import H, Net, timeline_clock, s_to_clock  # noqa: E402

TS = ROOT / "third_party" / "Traffic-Simulation" / "Lahaina_network_info"
OUT = ROOT / "figures"
plt.rcParams.update({
    "font.family": "serif", "font.size": 9, "axes.linewidth": 0.8, "axes.spines.top": True,
    "axes.spines.right": True, "xtick.direction": "in", "ytick.direction": "in", "xtick.top": True,
    "ytick.right": True, "legend.frameon": True, "legend.edgecolor": "0.3", "legend.fancybox": False,
    "savefig.dpi": 220, "savefig.bbox": "tight"})


def clock_ticks(ax, axis="x", lo=0, hi=H, step=3600):
    ticks = list(range(lo, hi + 1, step))
    labs = [s_to_clock(t)[:5] for t in ticks]
    if axis == "x":
        ax.set_xticks(ticks)
        ax.set_xticklabels(labs)
    else:
        ax.set_yticks(ticks)
        ax.set_yticklabels(labs)


def fig1_network():
    """Road pixels of their label map, coloured by the earliest blocking time of the segment (early timeline)."""
    net = Net()
    lab = np.load(TS / "label_map.npy")
    names = (TS / "labels_to_road_names.txt").read_text().splitlines()
    clock = timeline_clock(net, "early")
    seg_of = {}
    for j, e in enumerate(net.edges):
        key = tuple(sorted((net.tail[j], net.head[j])))
        seg_of.setdefault(key, []).append(e["name"])
    first_block = {}
    for key, ens in seg_of.items():
        bs = [b for en in ens for b, r, _ in clock.get(en, [])]
        for en in ens:
            first_block[en] = min(bs) if bs else None
    img = np.full(lab.shape + (4,), 0.0)
    cmap = plt.get_cmap("plasma_r")
    drawn = set()
    for l, nm in enumerate(names, start=1):
        if nm not in net.eid:
            continue
        mask = lab == l
        b = first_block.get(nm)
        if b is None:
            img[mask] = (0.55, 0.55, 0.55, 1.0)
        else:
            img[mask] = cmap(b / H)
        drawn.add(nm)
    fig, ax = plt.subplots(figsize=(5.6, 5.2))
    ax.imshow(img, interpolation="nearest")
    ax.set_xticks([])
    ax.set_yticks([])
    sm = plt.cm.ScalarMappable(cmap=cmap, norm=plt.Normalize(0, H))
    cb = fig.colorbar(sm, ax=ax, fraction=0.04, pad=0.02)
    ticks = list(range(0, H + 1, 7200))
    cb.set_ticks(ticks)
    cb.set_ticklabels([s_to_clock(t)[:5] for t in ticks])
    cb.set_label("earliest blocking (HST, 8 Aug 2023; early timeline)")
    from matplotlib.lines import Line2D
    exits = {"hwy30 7: front -> exit": "north exit (Hwy-30)", "hwy30 0: source -> prison": "south exits",
             "front 0: source -> prison": None, "wainee 0: source -> prison": None,
             "bypass 0: source -> lahainaluna": "Bypass south"}
    for nm, txt in exits.items():
        if nm not in names:
            continue
        yy, xx = np.nonzero(lab == names.index(nm) + 1)
        ax.plot(xx.mean(), yy.mean(), marker="^", color="k", ms=6, mec="white", mew=0.6)
        if txt:
            left = nm.startswith("bypass")
            ax.annotate(txt, (xx.mean(), yy.mean()), xytext=(-6 if left else 6, -2), textcoords="offset points",
                        fontsize=7, ha="right" if left else "left")
    ax.legend(handles=[Line2D([], [], color=(0.55, 0.55, 0.55), lw=3, label="no blocking in the timeline"),
                       Line2D([], [], color="k", marker="^", lw=0, label="exit of their model")],
              loc="lower left", fontsize=7)
    OUT.mkdir(exist_ok=True)
    fig.savefig(OUT / "fig1_network_blocking.png")
    plt.close(fig)
    return {"labels": len(names), "drawn": len(drawn)}


def fig3_ranking():
    r = json.loads((ROOT / "runs" / "step4.json").read_text())
    ev = r["early"]["events"]
    evl = r["late"]["events"]
    ids = [e for e in ev if ev[e]["start_s"] > 0]
    ids.sort(key=lambda e: (ev[e]["open_longer"]["1800"]["total_s"], ev[e]["open_longer"]["3600"]["total_s"]))
    y = np.arange(len(ids))
    fig, ax = plt.subplots(figsize=(6.4, 0.26 * len(ids) + 0.9))
    hgt = 0.26
    cols = {"600": "#9ecae1", "1800": "#3182bd", "3600": "#08306b"}
    for k, (d, lab) in enumerate([("600", "+10 min"), ("1800", "+30 min"), ("3600", "+60 min")]):
        ax.barh(y + (k - 1) * hgt, [ev[e]["open_longer"][d]["total_s"] / 60 for e in ids], height=hgt,
                color=cols[d], label="kept open %s (early timeline)" % lab[1:], edgecolor="none")
    lt = [evl[e]["open_longer"]["1800"]["total_s"] / 60 if e in evl else np.nan for e in ids]
    ax.plot(lt, y, "o", mfc="white", mec="k", ms=3.5, label="kept open 30 min (late timeline)")
    labels = ["%s  %s (%s)" % (e, ev[e]["road"].split(" (")[0][:46], ev[e]["start_clock"][:5]) for e in ids]
    ax.set_yticks(y)
    ax.set_yticklabels(labels, fontsize=7)
    ax.set_xlabel("total feasible departure time gained, summed over 22 origins (min)")
    ax.set_ylim(-0.7, len(ids) - 0.3)
    ax.legend(loc="lower right", fontsize=7)
    fig.savefig(OUT / "fig3_road_ranking.png")
    plt.close(fig)


def fig2_latest():
    p = ROOT / "runs" / "step5a.json"
    if not p.exists():
        return
    r = json.loads(p.read_text())
    rows = r["per_origin"]
    names = [n for n in rows if rows[n]["free"] is not None or rows[n]["lwr"] is not None]
    names.sort(key=lambda n: (rows[n]["free"] if rows[n]["free"] is not None else -1))
    y = np.arange(len(names))
    fig, ax = plt.subplots(figsize=(6.0, 0.24 * len(names) + 0.9))
    f = [rows[n]["free"] if rows[n]["free"] is not None else np.nan for n in names]
    l = [rows[n]["lwr"] if rows[n]["lwr"] is not None else np.nan for n in names]
    for yy, a, b in zip(y, f, l):
        if not (np.isnan(a) or np.isnan(b)):
            ax.plot([a, b], [yy, yy], "-", color="0.6", lw=0.8)
    ax.plot(f, y, "o", mfc="white", mec="k", ms=4, label="free-speed travel times")
    ax.plot(l, y, "s", color="#c0392b", ms=3.2, label="travel times of their model (LWR, $\\gamma_2$ = %s)" % r["gamma2"])
    ax.set_yticks(y)
    ax.set_yticklabels([n.replace(": source -> prison", " (south)").replace("lahainaluna right 10: bypass <- source",
                                                                             "lahainaluna (above bypass)")
                        .replace("bypass 0: source -> lahainaluna", "bypass (south)") for n in names], fontsize=7)
    lo = int(np.nanmin(f + l)) // 3600 * 3600
    ax.set_xlim(lo - 600, H + 300)
    clock_ticks(ax, "x", lo, H, 3600)
    ax.set_xlabel("leave-by time, i.e. latest feasible departure (HST, 8 Aug 2023; %s timeline)" % r["timeline"])
    ax.legend(loc="lower right", fontsize=7)
    fig.savefig(OUT / "fig2_latest_departure.png")
    plt.close(fig)


if __name__ == "__main__":
    print(fig1_network())
    fig3_ranking()
    fig2_latest()
