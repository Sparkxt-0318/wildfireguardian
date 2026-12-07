"""Collect every number quoted in RESULTS.md / SUMMARY_FOR_UCLA.md / REPORT.md from the run outputs into one flat
file, runs/numbers.tsv (key, value, source file), one number per line, so NUMBERS.md can cite file and line.

    python3 tools/collect_numbers.py
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from lahaina.instance import Net, s_to_clock  # noqa: E402

rows = []


def put(key, value, src):
    rows.append((key, value, src))


def main():
    net = Net()
    put("network.nodes", len(net.node_names), "data/network.json")
    put("network.edges", len(net.edges), "data/network.json")
    for k in ("road", "source", "exit"):
        put("network.edges.%s" % k, sum(1 for e in net.edges if e["kind"] == k), "data/network.json")
    put("network.origins", len(net.origins), "data/network.json")
    put("network.D.min_s", min(net.D), "data/network.json")
    put("network.D.max_s", max(net.D), "data/network.json")

    s3 = json.loads((ROOT / "runs/step3.json").read_text())
    src = "runs/step3.json"
    for name, v in s3["variants"].items():
        k = "step3.%s" % name
        put(k + ".solve_ms_mean", round(v["solve_s_mean_of_200"] * 1e3, 3), src)
        put(k + ".peak_tracemalloc_kB", round(v["peak_tracemalloc_bytes"] / 1024, 1), src)
        put(k + ".fixed_point_states", v["fixed_point_states_checked"], src)
        put(k + ".independent_equal", v["independent_recompute_equal"], src)
        put(k + ".witness_valid_of", "%d/%d" % (v["witness_valid"], v["witness_checked"]), src)
        put(k + ".exhaustive_agree_of", "%d/%d" % (v["exhaustive_agree"], v["exhaustive_probes"]), src)
        if v["variant"] == "no_wait":
            for o, r in v["origins"].items():
                put("%s.latest.%s" % (k, o), r["latest_clock"] or "none", src)
                put("%s.feasible_min.%s" % (k, o), round(r["feasible_s"] / 60, 1), src)
                put("%s.exit.%s" % (k, o), r["exit"] or "none", src)
            put(k + ".origins_with_empty_set", sum(1 for r in v["origins"].values() if not r["intervals_s"]), src)
    put("step3.max_rss_MB_incl_exhaustive", round(s3["max_rss_bytes"] / 2 ** 20, 1), src)

    ex = json.loads((ROOT / "runs/exhaustive_full.json").read_text())
    for tl, v in ex.items():
        put("exhaustive_full.%s.seconds_checked" % tl, v["seconds_checked"], "runs/exhaustive_full.json")
        put("exhaustive_full.%s.all_equal" % tl, v["all_equal"], "runs/exhaustive_full.json")

    s4 = json.loads((ROOT / "runs/step4.json").read_text())
    put("step4.n_solves", s4["n_solves"], "runs/step4.json")
    put("step4.wall_s", round(s4["wall_s"], 3), "runs/step4.json")
    for tl in ("early", "late"):
        put("step4.%s.base_total_h" % tl, round(s4[tl]["base_total_s"] / 3600, 2), "runs/step4.json")
        for eid, e in s4[tl]["events"].items():
            for d in ("600", "1800", "3600"):
                put("step4.%s.%s.open+%s.min" % (tl, eid, d), round(e["open_longer"][d]["total_s"] / 60, 1),
                    "runs/step4.json")
                put("step4.%s.%s.open+%s.origins" % (tl, eid, d), e["open_longer"][d]["origins_gain"],
                    "runs/step4.json")
                if d in e["reopen_earlier"]:
                    put("step4.%s.%s.reopen-%s.min" % (tl, eid, d),
                        round(e["reopen_earlier"][d]["total_s"] / 60, 1), "runs/step4.json")
            put("step4.%s.%s.block-1800.min" % (tl, eid), round(e["block_earlier_30"]["total_s"] / 60, 1),
                "runs/step4.json")
            put("step4.%s.%s.block-1800.origins" % (tl, eid), e["block_earlier_30"]["origins_lose"],
                "runs/step4.json")

    td = json.loads((ROOT / "runs/td_random_test.json").read_text())
    for k in ("networks", "origins", "seconds_compared", "mismatches", "witness_checked", "witness_invalid",
              "multi_interval_sets", "constant_vs_core_networks", "constant_vs_core_mismatch"):
        put("td_test.%s" % k, td[k], "runs/td_random_test.json")
    put("td_test.wall_s", round(td["wall_s"], 1), "runs/td_random_test.json")

    s5b = json.loads((ROOT / "runs/step5b.json").read_text())
    for fam, v in s5b.items():
        if isinstance(v, dict):
            for k in ("scenarios", "changed", "latest_moved_ge_60s", "unchanged"):
                put("step5b.%s.%s" % (fam, k), v[k], "runs/step5b.json")
            put("step5b.%s.per_minute" % fam, int(v["per_minute"]), "runs/step5b.json")
    put("step5b.n_segments", s5b["n_segments"], "runs/step5b.json")

    p = ROOT / "runs/step5a_all.json"
    if p.exists():
        a = json.loads(p.read_text())
        for cfg, v in a.items():
            src = "runs/step5a_all.json"
            put("step5a.%s.lwr_wall_s" % cfg, round(v["lwr_run"]["wall_s"]), src)
            for e in v["lwr_run"]["exited"]:
                put("step5a.%s.cars_exited_cum.%s" % (cfg, e["network"]), round(e["cars_exited_cum"], 1), src)
            for k, x in v["probe_raw_fifo"].items():
                put("step5a.%s.probe_raw_fifo.%s" % (cfg, k), x, src)
            for k, x in v["fifo"].items():
                put("step5a.%s.fifo.%s" % (cfg, k), x, src)
            put("step5a.%s.edges_ever_slower_than_free" % cfg,
                sum(1 for e in v["edges"].values() if e["seconds_slower_than_free"]), src)
            mx = max(((k2, e2) for k2, e2 in v["edges"].items() if e2["max_travel_s"] is not None),
                     key=lambda kv: kv[1]["max_travel_s"] - kv[1]["free_s"])
            put("step5a.%s.max_extra_travel_edge" % cfg, mx[0], src)
            put("step5a.%s.max_extra_travel_s" % cfg, mx[1]["max_travel_s"] - mx[1]["free_s"], src)
            put("step5a.%s.edges_with_entries_not_arriving_by_1930" % cfg,
                v["fifo"]["edges_with_entries_not_arriving_by_1930"], src)
            for nm in ("kalena", "paunau", "kale", "front 3: dickenson -> lahainaluna", "hwy30 7: front -> exit"):
                put("step5a.%s.max_travel_s.%s" % (cfg, nm), v["edges"][nm]["max_travel_s"], src)
                put("step5a.%s.free_s.%s" % (cfg, nm), v["edges"][nm]["free_s"], src)
            for tl, t in v["timelines"].items():
                k = "step5a.%s.%s" % (cfg, tl)
                put(k + ".solve_ms", round(t["solve_s"] * 1e3, 2), src)
                put(k + ".free_td_equals_core", t["free_td_equals_core"], src)
                put(k + ".witness_valid_of", "%d/%d" % (t["verify"]["witness_valid"], t["verify"]["witness_checked"]),
                    src)
                put(k + ".exhaustive_agree_of",
                    "%d/%d" % (t["verify"]["exhaustive_agree"], t["verify"]["exhaustive_probes"]), src)
                ch = [x["change_s"] for x in t["per_origin"].values() if x["change_s"] is not None]
                put(k + ".origins_compared", len(ch), src)
                put(k + ".origins_latest_changed", sum(1 for c in ch if c), src)
                put(k + ".latest_change_min_s", min(ch) if ch else "none", src)
                put(k + ".latest_change_max_s", max(ch) if ch else "none", src)
                for o, x in t["per_origin"].items():
                    put("%s.latest.%s" % (k, o), x["lwr_clock"] or "none", src)
                    put("%s.change_s.%s" % (k, o), "none" if x["change_s"] is None else x["change_s"], src)
    p = ROOT / "runs/exhaustive_full_td.json"
    if p.exists():
        x = json.loads(p.read_text())
        for tl in ("early", "late"):
            put("exhaustive_full_td.%s.seconds_checked" % tl, x[tl]["seconds_checked"], "runs/exhaustive_full_td.json")
            put("exhaustive_full_td.%s.all_equal" % tl, x[tl]["all_equal"], "runs/exhaustive_full_td.json")
    p = ROOT / "runs/step5c.json"
    if p.exists():
        c = json.loads(p.read_text())
        for k, v in c.items():
            if not isinstance(v, (dict, list)):
                put("step5c.%s" % k, v, "runs/step5c.json")
    with open(ROOT / "runs/numbers.tsv", "w") as f:
        f.write("key\tvalue\tsource\n")
        for k, v, s in rows:
            f.write("%s\t%s\t%s\n" % (k, v, s))
    print(len(rows), "numbers")


def line_of(key):
    for i, line in enumerate((ROOT / "runs/numbers.tsv").read_text().splitlines(), start=1):
        if line.split("\t")[0] == key:
            return i, line.split("\t")[1]
    raise KeyError(key)


if __name__ == "__main__":
    main()
