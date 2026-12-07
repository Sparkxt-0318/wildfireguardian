"""Three figures (PROTOCOL 7): map of leave-by per community, one community's timeline, error-budget bars.
Framed axes, no title inside the plot; captions live in RESULTS.md."""
from __future__ import annotations

import json
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402

from . import core  # noqa: E402

plt.rcParams.update({"font.size": 10, "axes.linewidth": 0.9, "savefig.dpi": 150})
COL = {"detection": "#4C72B0", "forecast": "#DD8452", "blocking": "#55A868", "departure": "#8172B3"}


def _frame(ax):
    for s in ax.spines.values():
        s.set_visible(True)


def timeline_community(leaveby_fc):
    """PROTOCOL 7: the most populous community whose Census place name contains 'Paradise' and that is not lost at
    start under bound U; ties by lowest comm_id. Falls back to the most populous community overall."""
    feats = [f["properties"] for f in leaveby_fc["features"]]
    pool = [p for p in feats if "Paradise" in (p.get("place") or "") and not p["lost_at_start_U"]]
    if not pool:
        pool = [p for p in feats if not p["lost_at_start_U"]] or feats
    pool.sort(key=lambda p: (-p["pop"], p["comm_id"]))
    return pool[0]


def fig_map(replay, out_png, perim_path=None):
    lb = json.loads((Path(replay) / "leaveby.geojson").read_text())
    rc = json.loads((Path(replay) / "arrival_road_cells.geojson").read_text())
    fig, ax = plt.subplots(figsize=(6.4, 5.6))
    if perim_path and Path(perim_path).exists():
        g = json.loads(Path(perim_path).read_text())
        for f in g["features"]:
            geom = f["geometry"]
            polys = geom["coordinates"] if geom["type"] == "MultiPolygon" else [geom["coordinates"]]
            for poly in polys:
                xy = np.array(poly[0])
                ax.plot(xy[:, 0], xy[:, 1], color="0.35", lw=0.8)
    xy = np.array([f["geometry"]["coordinates"] for f in rc["features"]])
    ax.scatter(xy[:, 0], xy[:, 1], s=1.5, color="0.75", lw=0, label="road cells with fire timing")
    pts = [(f["geometry"]["coordinates"], f["properties"]) for f in lb["features"]]
    ok = [(c, p) for c, p in pts if not p["lost_at_start_U"]]
    lost = [(c, p) for c, p in pts if p["lost_at_start_U"]]
    if ok:
        c = np.array([q[0] for q in ok])
        v = np.array([q[1]["L_U_s"] / 3600.0 for q in ok])
        sc = ax.scatter(c[:, 0], c[:, 1], c=v, s=12, cmap="viridis", vmin=0, vmax=np.percentile(v, 95))
        cb = fig.colorbar(sc, ax=ax, shrink=0.8)
        cb.set_label("leave-by time, bound U (h after t0)")
    if lost:
        c = np.array([q[0] for q in lost])
        ax.scatter(c[:, 0], c[:, 1], marker="x", s=12, color="#C44E52", lw=0.8, label="no departure from t0 (U)")
    ax.set_xlabel("longitude")
    ax.set_ylabel("latitude")
    ax.legend(loc="lower left", fontsize=8, frameon=True)
    _frame(ax)
    fig.tight_layout()
    fig.savefig(out_png)
    plt.close(fig)


def fig_timeline(replay, out_png):
    rp = Path(replay)
    lb = json.loads((rp / "leaveby.geojson").read_text())
    det = json.loads((rp / "detection.json").read_text())
    ob = json.loads((rp / "orderby.json").read_text())
    orders = json.loads((rp / "orders_comparison.json").read_text())
    p = timeline_community(lb)
    from datetime import datetime, timezone
    t0 = datetime.strptime(det["t0_utc"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)

    def h(utc):
        return (datetime.strptime(utc, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc) - t0).total_seconds() / 3600

    rows = []
    o = det["observed"]
    rows.append(("GOES first detection (observed)", o["goes_fdc_first_s"] / 3600, None, "#4C72B0"))
    if o.get("firms_first_in_rlf_detections_s") is not None:
        rows.append(("first FIRMS point in RLF (observed)", o["firms_first_in_rlf_detections_s"] / 3600, None, "#4C72B0"))
    g = det["simulated"]["setups_detection_interval_s"].get("GOES_10min")
    if g:
        rows.append(("GOES simulated (unchecked)", g["E_s"] / 3600, g["U_s"] / 3600, "#9DB4D8"))
    if p.get("entry_arrival_E_utc") and p.get("entry_arrival_U_utc"):
        rows.append(("fire at entry cell (observed timing)", h(p["entry_arrival_E_utc"]), h(p["entry_arrival_U_utc"]),
                     "#DD8452"))
    if p["L_U_s"] is not None:
        rows.append(("leave-by (model output)", (p["L_E_s"] or 0) / 3600, p["L_U_s"] / 3600, "#55A868"))
    cm = [c for c in ob["communities"] if c["comm_id"] == p["comm_id"]]
    if cm and "d%d" % core.D0_MIN in cm[0]:
        lo, hi = cm[0]["d%d" % core.D0_MIN]
        if lo not in (None, "") and hi not in (None, ""):
            rows.append(("order-by, %d min delay (model output)" % core.D0_MIN, float(lo) / 3600, float(hi) / 3600,
                         "#8172B3"))
    fig, ax = plt.subplots(figsize=(7.2, 3.6))
    for i, (lab, a, b, col) in enumerate(rows):
        y = len(rows) - i
        if b is None:
            ax.plot([a], [y], "o", color=col, ms=6)
        else:
            ax.plot([a, b], [y, y], color=col, lw=6, solid_capstyle="butt")
    for r in orders.get("documented_orders", []):
        if "Paradise" in r["zone_or_place"] and "not opened" not in r.get("source", "") \
                and r.get("status") != "source not opened, not used":
            t = r["utc"].replace(" ", "T").replace("Z", ":00Z")
            ax.axvline(h(t), color="0.3", ls=":", lw=0.9)
    ax.set_yticks(range(len(rows), 0, -1))
    ax.set_yticklabels([r[0] for r in rows], fontsize=8)
    ax.set_xlabel("hours after t0 (dotted: documented orders naming Paradise, A4)")
    ax.set_xlim(left=-0.2)
    _frame(ax)
    fig.tight_layout()
    fig.savefig(out_png)
    plt.close(fig)
    return p


def fig_budget(budgets, out_png, bound="U", forecast="wind10"):
    fires = [f for f in budgets if budgets[f] is not None]
    fig, axes = plt.subplots(1, 2, figsize=(7.6, 3.4), sharey=True)
    for ax, key, lab in ((axes[0], "share_ms", "share of mean squared margin change"),
                         (axes[1], "share_abs", "share of mean absolute margin change")):
        left = np.zeros(len(fires))
        for layer in core.LAYERS:
            v = np.array([budgets[f]["by_bound"][bound]["by_forecast"][forecast]["budget"][layer][key] for f in fires])
            ax.barh(range(len(fires)), v, left=left, color=COL[layer], label=layer, height=0.6)
            left += v
        ax.set_xlim(0, 1)
        ax.set_xlabel(lab)
        _frame(ax)
    axes[0].set_yticks(range(len(fires)))
    axes[0].set_yticklabels(fires)
    axes[1].legend(loc="lower right", fontsize=7, frameon=True)
    fig.tight_layout()
    fig.savefig(out_png)
    plt.close(fig)
