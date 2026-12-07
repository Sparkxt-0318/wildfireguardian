"""Every departure second 0..H, every origin: exhaustive BFS (wfg/checker.py find_route, no pruning) against the
solver's feasible sets, for the main (no waiting) variant of each timeline. Writes runs/exhaustive_full.json."""
from __future__ import annotations

import json
import sys
import time
from multiprocessing import Pool
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "wfg"))
import checker  # noqa: E402
from wfg.deadline_field import core, intervals as iv  # noqa: E402
from lahaina.instance import H, Net, make_instance, timeline_clock, checker_dict  # noqa: E402

_M = None


def _init(tl):
    global _M, _NET
    _NET = Net()
    _M = checker.Model(checker_dict(make_instance(_NET, timeline_clock(_NET, tl))))


def _one(args):
    o, t = args
    return t if checker.find_route(_M, o, t, limit=50_000_000) is not None else None


def main():
    net = Net()
    out = {}
    for tl in ["early", "late", "paper"]:
        inst = make_instance(net, timeline_clock(net, tl))
        fld = core.backward(inst)
        t0 = time.time()
        res = {}
        with Pool(8, initializer=_init, initargs=(tl,)) as pool:
            for name, o in net.origins.items():
                feas = [t for t in pool.map(_one, [(o, t) for t in range(H + 1)], chunksize=500) if t is not None]
                ex = iv.from_set(set(feas))
                res[name] = {"equal": ex == core.issue_set(fld, o), "exhaustive": ex}
        out[tl] = {"seconds_checked": (H + 1) * len(net.origins), "all_equal": all(v["equal"] for v in res.values()),
                   "wall_s": time.time() - t0, "origins": res}
        print(tl, out[tl]["all_equal"], "%.0fs" % out[tl]["wall_s"], flush=True)
    (ROOT / "runs" / "exhaustive_full.json").write_text(json.dumps(out, indent=1))


if __name__ == "__main__":
    main()
