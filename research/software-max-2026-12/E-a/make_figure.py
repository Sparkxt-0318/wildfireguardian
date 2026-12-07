"""Figure for E-a RESULTS.md: (a) share of communities whose E/U leave-by width is smaller than the delay, vs delay,
pooled and per fire, with the pass line at 60 min / 25%; (b) per matched order, the share of matched communities
whose documented order (or its lower bound) falls after the whole order-by interval, vs delay.

    python3 make_figure.py <out dir>     # reads passmark_curve.csv and zones.csv, writes fig_orderby.png
"""
import csv
import os
import sys

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

out = sys.argv[1]
curve = list(csv.DictReader(open(os.path.join(out, "passmark_curve.csv"))))
zones = [z for z in csv.DictReader(open(os.path.join(out, "zones.csv"))) if z["delay_min"].isdigit()]
plt.rcParams.update({"font.size": 10})
fig, ax = plt.subplots(1, 2, figsize=(10, 4))
d = [float(r["delay_min"]) for r in curve]
ax[0].plot(d, [float(r["share"]) for r in curve], "k-o", label="pooled")
lo = [float(r["boot_lo95"]) for r in curve]
hi = [float(r["boot_hi95"]) for r in curve]
ax[0].fill_between(d, lo, hi, color="0.85", label="fire bootstrap 95%")
for k in curve[0]:
    if k.startswith("share_"):
        ax[0].plot(d, [float(r[k]) for r in curve], "--", lw=1, label=k[6:])
ax[0].axhline(0.25, color="r", lw=0.8)
ax[0].axvline(60, color="r", lw=0.8)
ax[0].set_xlabel("departure delay (min, assumed)")
ax[0].set_ylabel("share with delay > leave-by width")
ax[0].set_ylim(-0.02, 1.02)
ax[0].legend(fontsize=7, frameon=False)
keys = []
for z in zones:
    k = (z["fire"], z["zone_or_place"])
    if k not in keys:
        keys.append(k)
for k in keys:
    rows = [z for z in zones if (z["fire"], z["zone_or_place"]) == k]
    x = [float(z["delay_min"]) for z in rows]
    y = [int(z["n_after"]) / int(z["n_matched"]) for z in rows]
    lab = "%s: %s (n=%s)%s" % (k[0], k[1][:28], rows[0]["n_matched"], ", bound" if rows[0]["bound"] == "1" else "")
    ax[1].plot(x, y, "-o", ms=3, label=lab)
ax[1].set_xlabel("departure delay (min, assumed)")
ax[1].set_ylabel("share: documented order after order-by")
ax[1].set_ylim(-0.02, 1.02)
ax[1].legend(fontsize=6, frameon=False)
for a in ax:
    for s in a.spines.values():
        s.set_visible(True)
fig.tight_layout()
fig.savefig(os.path.join(out, "fig_orderby.png"), dpi=130)
print("wrote", os.path.join(out, "fig_orderby.png"))
