"""F-b figure: (a) 5 h zone vs wind-relative bearing, directional (median test-hour beta) vs radial, alpha 0.1;
(b) per-fire held-out hour miss at 5 h (alpha 0.1 and 0.2, midpoint label). Reads calib.json and RESULTS.json."""
import json
from pathlib import Path
import numpy as np
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

d = Path(__file__).parent
c = json.loads((d / "calib.json").read_text())
r = json.loads((d / "RESULTS.json").read_text())
q = c["directional"]["0.1"]["5"]["q_km"]
qr = c["radial"]["0.1"]["5"]["q_km"]
betas = []
for f in r["fires"]:
    recs = json.loads((Path("/Users/jp/Desktop/wfg-software-max/work/F-b/test") / f"{f}_alpha0.1_hours.json").read_text())
    betas += [x["5|beta"] for x in recs if not x["no_info"]]
b = float(np.median(betas)); bmx = float(np.max(betas))
th = np.radians(np.linspace(0, 360, 361))
fig = plt.figure(figsize=(9, 4))
ax = fig.add_subplot(1, 2, 1, projection="polar")
ax.set_theta_zero_location("N"); ax.set_theta_direction(-1)
ax.plot(th, np.full_like(th, qr), "k--", lw=1.2, label=f"radial, {qr:.2f} km")
ax.plot(th, q * (1 + b * np.cos(th)), "C0", lw=1.6, label=f"directional, median beta {b:.3f}")
ax.plot(th, q * (1 + bmx * np.cos(th)), "C1", lw=1.0, label=f"directional, max beta {bmx:.3f}")
ax.set_title("wind-relative bearing, 0 = downwind (km)", fontsize=9, pad=14)
ax.legend(loc="lower left", bbox_to_anchor=(-0.1, -0.38), fontsize=8, frameon=False)
ax2 = fig.add_subplot(1, 2, 2)
fires = r["fires"]; x = np.arange(len(fires)); w = 0.2
for k, (al, m, col) in enumerate([("0.1", "dir", "C0"), ("0.1", "rad", "0.3"), ("0.2", "dir", "C2"), ("0.2", "rad", "0.6")]):
    v = [s["mid|5|%s|miss_hour" % m] for s in r["per_fire"][al]]
    ax2.bar(x + (k - 1.5) * w, v, w, color=col, label=f"alpha {al}, {'directional' if m == 'dir' else 'radial'}")
ax2.axhline(0.15, color="k", ls=":", lw=1); ax2.text(-0.4, 0.153, "pass mark 0.15 (alpha 0.1)", ha="left", fontsize=8)
ax2.set_xticks(x); ax2.set_xticklabels([f.split("_")[0] for f in fires], fontsize=9)
ax2.set_ylabel("held-out share of issue hours missed (5 h)", fontsize=9); ax2.set_ylim(0, 0.2)
ax2.legend(fontsize=7, frameon=False, loc="center right")
for s in ax2.spines.values(): s.set_visible(True)
fig.tight_layout()
fig.savefig(d / "fig_fb.png", dpi=130)
print(b, bmx)
