"""Step 5a/5c: run the LWR network model of Lu et al. (third_party/Traffic-Simulation, imported unchanged) over their
eight-network sequence and measure, for every road, the travel time as a function of the clock time of entry.

Their sequence and step counts are those of their phase scripts (`nts`, dt = 0.1 s, t = 0 at 11:00). PM 5 is run on
past their end (17:10) to the horizon 19:30: labelled extrapolation (their network and inflow kept fixed).
Parameters: gamma = 0.0375, gamma2 = 0.0375, default (equal-split) junction preferences; their phase 2-4 runs use
optimised preferences produced by their optimiser (not in the repository), see REPORT.md.

Probe vehicles: on every road of the active network a probe enters at x = 0 every 10 s of clock time and moves at
the LWR speed v = f(rho)/rho of the cell it is in (v = free speed in an empty cell), updated every 1 s (10 solver
steps). Its exit time is interpolated inside the last second. A probe on a road that leaves the network is dropped.

--lanes 3 replicates their Phase-4 lane change (pm_networks_setup.py, `if phase4:` block: set_lanes, coefficients,
set_up, grid, initial density) on the northern exit Hwy30[7] of PM 2..PM 5 (the networks their block reaches),
with 3 lanes. Run from research/lahaina-evacuation:

    python3 tools/run_lwr.py --lanes 2 --out runs/lwr_2lanes
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
TS = ROOT / "third_party" / "Traffic-Simulation"
sys.path.insert(0, str(TS))
os.environ.setdefault("MPLCONFIGDIR", os.path.join(os.environ.get("TMPDIR", "/tmp"), "mpl"))

NAMES = ["AM Base", "AM 2", "AM 3", "PM Base", "PM 2", "PM 3", "PM 4", "PM 5"]
NTS = [87000, 33600, 20400, 18600, 37800, 4200, 6600, 13800]
DT = 0.1
H = 30600
PROBE_EVERY_S = 10
SUB = 10  # solver steps per probe update (1 s)


def build(gamma, gamma2, lanes):
    cwd = os.getcwd()
    os.chdir(TS)
    try:
        from am_networks_setup import setup_am_networks
        from pm_networks_setup import setup_pm_networks
        from road import Road
        am = setup_am_networks(gamma)
        pm = setup_pm_networks(gamma, gamma2, phase4=False)
    finally:
        os.chdir(cwd)
    nets = list(am) + list(pm)
    if lanes != 2:
        for net in nets[4:]:
            for r in net.roads:
                if r.name == "hwy30 7: front -> exit":
                    # same calls as their phase-4 block, with the lane count changed
                    r.set_lanes(lanes)
                    r.set_coefficients(None, None, None)
                    r.set_up()
                    r.set_grid(Road.dt)
                    if r.init_density_func is not None:
                        r.set_initial_density(r.init_density_func(r.cells))
    return nets


def speeds(road):
    """LWR speed (mi/s) per cell of the road's current density."""
    rho = np.asarray(road.current_density, dtype=float)
    f = road.flux(rho)
    v = np.where(rho > 1e-9, f / np.maximum(rho, 1e-12), road.free_flow_speed)
    return np.clip(v, 0.0, road.free_flow_speed)


def run(args):
    from network import Network
    nets = build(args.gamma, args.gamma2, args.lanes)
    nts = list(NTS)
    nts[-1] = int(round((H - sum(NTS[:-1]) * DT) / DT))  # extend PM 5 to the horizon
    probes = {}      # road name -> list of [launch_s, x_mi] for probes in flight
    done = {}        # road name -> list of (launch_s, travel_s)
    density_log = {}  # road name -> list of (t_s, mean density veh/mi) every 60 s
    exited = []
    t_s = 0.0
    step = 0
    prev = None
    t0 = time.time()
    seg_info = []
    for k, (name, net) in enumerate(zip(NAMES, nets)):
        Network.prepare_network(prev, net, None)
        roads = {r.name: r for r in net.roads}
        # drop probes on roads that left the network
        for rn in list(probes):
            if rn not in roads:
                probes.pop(rn)
        seg_start = t_s
        for i in range(nts[k]):
            if step % (PROBE_EVERY_S * SUB) == 0:
                for rn in roads:
                    probes.setdefault(rn, []).append([t_s, 0.0])
            if step % SUB == 0:
                for rn, pl in probes.items():
                    if not pl:
                        continue
                    r = roads[rn]
                    v = speeds(r)
                    nx = len(r.cells) - 2
                    keep = []
                    for p in pl:
                        idx = min(nx, int(p[1] / r.dx) + 1)
                        vv = v[idx]
                        nxt = p[1] + vv * 1.0
                        if nxt >= r.length:
                            frac = (r.length - p[1]) / vv if vv > 0 else 1.0
                            done.setdefault(rn, []).append((p[0], t_s + frac - p[0]))
                        else:
                            p[1] = nxt
                            keep.append(p)
                    probes[rn] = keep
            if step % 600 == 0:
                for rn, r in roads.items():
                    density_log.setdefault(rn, []).append(
                        (t_s, float(np.mean(r.current_density[1:-1])) * 200.0))
            net.evolve_resolve()
            step += 1
            t_s = step * DT
        exited.append({"network": name, "start_s": seg_start, "end_s": t_s,
                       "cars_exited_cum": float(net.get_time_integrated_cars_exited()),
                       "cars_entered_cum": float(net.get_time_integrated_cars_entered())})
        seg_info.append((name, seg_start, t_s, time.time() - t0))
        print("%-8s %7.0f-%7.0f s  wall %.0fs  exited %.1f" % (name, seg_start, t_s, time.time() - t0,
                                                              exited[-1]["cars_exited_cum"]), flush=True)
        prev = net
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    tt = {rn: [[a, b] for a, b in v] for rn, v in done.items()}
    (out / "travel_times.json").write_text(json.dumps(tt))
    (out / "density_60s.json").write_text(json.dumps(density_log))
    (out / "run.json").write_text(json.dumps({
        "gamma": args.gamma, "gamma2": args.gamma2, "lanes_hwy30_7_PM2_to_PM5": args.lanes,
        "preferences": "default (equal split, their Network.get_default_preferences)",
        "networks": NAMES, "steps": nts, "dt_s": DT, "horizon_s": H,
        "pm5_extrapolated_from_s": sum(NTS) * DT,
        "probe_every_s": PROBE_EVERY_S, "probe_update_s": SUB * DT,
        "segments": seg_info, "exited": exited, "wall_s": time.time() - t0}, indent=1))


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--gamma", type=float, default=0.0375)
    ap.add_argument("--gamma2", type=float, default=0.0375)
    ap.add_argument("--lanes", type=int, default=2)
    ap.add_argument("--out", required=True)
    run(ap.parse_args())
