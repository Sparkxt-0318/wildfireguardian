"""Every departure second 0..H, every origin: exhaustive BFS (wfg/checker_td.py, no pruning) against the
time-dependent solver, with the travel times of their model (main configuration lwr_L2_g0.0375), early and late
timelines. Writes runs/exhaustive_full_td.json."""
from __future__ import annotations

import json
import sys
import time
from multiprocessing import Pool
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "wfg"))
sys.path.insert(0, str(ROOT / "tools"))
import checker_td  # noqa: E402
from wfg import td_core  # noqa: E402
from wfg.deadline_field import intervals as iv  # noqa: E402
from lahaina.instance import H, Net, timeline_clock  # noqa: E402
from run_step5a import arrival_tables, td_instance, checker_dict_td  # noqa: E402

CFG = "lwr_L2_g0.0375"
_M = None


def _init(tl):
    global _M
    net = Net()
    arr, _ = arrival_tables(net, json.loads((ROOT / "runs" / CFG / "travel_times.json").read_text()))
    _M = checker_td.Model(checker_dict_td(td_instance(net, timeline_clock(net, tl), arr)))


def _one(args):
    o, t = args
    return t if checker_td.find_route(_M, o, t, limit=50_000_000) is not None else None


def main():
    net = Net()
    arr, _ = arrival_tables(net, json.loads((ROOT / "runs" / CFG / "travel_times.json").read_text()))
    out = {"config": CFG}
    for tl in ["early", "late"]:
        fld = td_core.backward_td(td_instance(net, timeline_clock(net, tl), arr))
        t0 = time.time()
        eq = {}
        with Pool(8, initializer=_init, initargs=(tl,)) as pool:
            for name, o in net.origins.items():
                feas = [t for t in pool.map(_one, [(o, t) for t in range(H + 1)], chunksize=500) if t is not None]
                eq[name] = iv.from_set(set(feas)) == td_core.issue_set_td(fld, o)
        out[tl] = {"seconds_checked": (H + 1) * len(net.origins), "all_equal": all(eq.values()),
                   "wall_s": time.time() - t0}
        print(tl, out[tl], flush=True)
    (ROOT / "runs" / "exhaustive_full_td.json").write_text(json.dumps(out, indent=1))


if __name__ == "__main__":
    main()
