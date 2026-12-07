"""Write NUMBERS.md: every number quoted in the deliverables, with the line of runs/numbers.tsv that holds it, the
run output it comes from, and what the number does not show. Run after tools/collect_numbers.py.
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
from collect_numbers import line_of  # noqa: E402

NET = "a count of their model's roads as converted here; says nothing about the real street network"
TL = "model output on a rebuilt timeline; a road no source reports blocked counts as open; not what any person could do"
CHK = "agreement between independent computations of the same model; not agreement with reality"

ENTRIES = [
    ("Network (NETWORK.md)", [
        ("network.nodes", NET), ("network.edges", NET), ("network.edges.road", NET),
        ("network.edges.source", NET), ("network.edges.exit", NET), ("network.origins", NET),
        ("network.D.min_s", "free-speed travel time only; no traffic"),
        ("network.D.max_s", "free-speed travel time only; no traffic")]),
    ("Step 3 (RESULTS.md)", [
        ("step3.early/no_wait.solve_ms_mean", "Python on this Mac, 119 edges; not a scaling law"),
        ("step3.late/no_wait.solve_ms_mean", "as above"), ("step3.paper/no_wait.solve_ms_mean", "as above"),
        ("step3.early/no_wait.peak_tracemalloc_kB", "Python heap allocations during one search only"),
        ("step3.early/no_wait.witness_valid_of", CHK), ("step3.early/no_wait.exhaustive_agree_of", CHK),
        ("step3.late/no_wait.exhaustive_agree_of", CHK), ("step3.paper/no_wait.exhaustive_agree_of", CHK),
        ("exhaustive_full.early.seconds_checked", CHK), ("exhaustive_full.early.all_equal", CHK),
        ("exhaustive_full.late.all_equal", CHK), ("exhaustive_full.paper.all_equal", CHK),
        ("step3.max_rss_MB_incl_exhaustive", "dominated by the exhaustive search's visited set, not the solver"),
        ("step3.early/no_wait.origins_with_empty_set", TL),
        ("step3.early/no_wait.latest.kale", TL), ("step3.early/no_wait.latest.kalena", TL),
        ("step3.early/no_wait.latest.paunau", TL), ("step3.early/no_wait.latest.pauoa", TL),
        ("step3.early/no_wait.latest.kuhua", TL), ("step3.late/no_wait.latest.kuhua", TL),
        ("step3.early/no_wait.latest.luakini up", TL),
        ("step3.early/no_wait.latest.bypass 0: source -> lahainaluna", TL),
        ("step3.late/no_wait.latest.bypass 0: source -> lahainaluna", TL),
        ("step3.late/no_wait.latest.panaewa", TL), ("step3.early/no_wait.latest.hale", TL)]),
    ("Step 4 (RESULTS.md, Figure 3)", [
        ("step4.n_solves", "count of searches"), ("step4.wall_s", "Python on this Mac"),
        ("step4.early.E17.open+1800.min", TL + "; capped by the 19:30 horizon"),
        ("step4.early.E17.open+1800.origins", TL), ("step4.late.E17.open+1800.min", TL),
        ("step4.early.E08.open+600.min", TL), ("step4.early.E08.open+1800.min", TL),
        ("step4.early.E11.open+3600.min", TL), ("step4.early.E20.open+3600.min", TL),
        ("step4.early.E01.open+3600.min", TL + "; depends on Papalaua St being open"),
        ("step4.early.E17.block-1800.min", TL), ("step4.late.E17.block-1800.min", TL),
        ("step4.early.E08.block-1800.min", TL), ("step4.early.E09.block-1800.min", TL),
        ("step4.early.E11.block-1800.min", TL),
        ("step4.early.E24.reopen-1800.min", TL), ("step4.early.E24.reopen-3600.min", TL),
        ("step4.early.E14.reopen-3600.min", TL + "; the search has no capacity")]),
    ("Time-dependent extension (RESULTS.md Step 5a)", [
        ("td_test.networks", "random small networks; exactness of the algorithm, not of the travel times"),
        ("td_test.origins", CHK), ("td_test.seconds_compared", CHK), ("td_test.mismatches", CHK),
        ("td_test.witness_checked", CHK), ("td_test.witness_invalid", CHK),
        ("td_test.multi_interval_sets", "how many test sets had gaps (reopenings); exercise of the interval logic"),
        ("td_test.constant_vs_core_networks", CHK), ("td_test.constant_vs_core_mismatch", CHK)]),
    ("Step 5b (RESULTS.md)", [
        ("step5b.F1_one_event_shifted.scenarios", "scenario count"),
        ("step5b.F1_one_event_shifted.unchanged", "free-speed answer only; the slow model may still differ"),
        ("step5b.F2_one_extra_road_blocked.scenarios", "scenario count"),
        ("step5b.F2_one_extra_road_blocked.unchanged", "free-speed answer only; the slow model may still differ"),
        ("step5b.F3_all_events_jittered.changed", "free-speed answer only"),
        ("step5b.F1_one_event_shifted.per_minute", "Python on this Mac while four traffic runs shared the CPU"),
        ("step5b.F2_one_extra_road_blocked.per_minute", "as above"),
        ("step5b.F3_all_events_jittered.per_minute", "as above")]),
]

EXTRA = [
    ("Step 5a, their model's travel times (RESULTS.md, Figure 2, SUMMARY_FOR_UCLA.md)", [
        ("step5a.lwr_L2_g0.0375.lwr_wall_s", "wall time of their model with probes on this Mac, four runs in parallel"),
        ("step5a.lwr_L2_g0.0375.probe_raw_fifo.probes", "count of probe vehicles"),
        ("step5a.lwr_L2_g0.0375.probe_raw_fifo.violations", "discretisation of their speed field; not a model output"),
        ("step5a.lwr_L2_g0.0375.probe_raw_fifo.max_s", "as above"),
        ("step5a.lwr_L2_g0.0375.probe_raw_fifo.edges", "as above"),
        ("step5a.lwr_L2_g0.0375.fifo.edges_adjusted", "size of the FIFO correction, mostly at network switches"),
        ("step5a.lwr_L2_g0.0375.fifo.max_adjust_s", "as above"),
        ("step5a.lwr_L2_g0.0375.max_travel_s.kalena", "their model, default preferences, gamma 0.0375; time on a "
                                                       "source road is queueing for the network; not measured"),
        ("step5a.lwr_L2_g0.0375.max_travel_s.paunau", "as above"),
        ("step5a.lwr_L2_g0.0375.max_travel_s.kale", "as above"),
        ("step5a.lwr_L2_g0.0375.max_travel_s.front 3: dickenson -> lahainaluna", "as above"),
        ("step5a.lwr_L2_g0.0375.early.origins_compared", TL),
        ("step5a.lwr_L2_g0.0375.early.origins_latest_changed", TL + "; depends on their demand and preference settings"),
        ("step5a.lwr_L2_g0.0375.early.latest_change_min_s", "as above"),
        ("step5a.lwr_L2_g0.0375.early.latest.kalena", "as above"),
        ("step5a.lwr_L2_g0.0375.early.latest.paunau", "as above"),
        ("step5a.lwr_L2_g0.0375.early.change_s.kuhua", "as above"),
        ("step5a.lwr_L2_g0.1.early.change_s.kuhua", "as above"),
        ("step5a.lwr_L2_g0.0375.early.change_s.pauoa", "as above"),
        ("step5a.lwr_L2_g0.1.early.change_s.pauoa", "as above"),
        ("step5a.lwr_L2_g0.0375.early.exhaustive_agree_of", CHK),
        ("step5a.lwr_L2_g0.0375.early.free_td_equals_core", CHK),
        ("exhaustive_full_td.early.seconds_checked", CHK), ("exhaustive_full_td.early.all_equal", CHK),
        ("exhaustive_full_td.late.all_equal", CHK)]),
    ("Step 5c, lane reversal (RESULTS.md, SUMMARY_FOR_UCLA.md)", [
        ("step5c.free_speed_identical_by_construction", "a property of the free-speed input, not a finding about lanes"),
        ("step5c.g0.0375_cars_exited_PM2_4_2lanes", "their counter, default preferences; not their paper's optimised run"),
        ("step5c.g0.0375_cars_exited_PM2_4_3lanes", "as above"), ("step5c.g0.0375_cars_exited_PM2_4_diff", "as above"),
        ("step5c.g0.1_cars_exited_PM2_4_diff", "as above"),
        ("step5c.g0.0375_hwy30_7_max_travel_s_2lanes", "probe time on the 16 m exit segment only"),
        ("step5c.g0.0375_early_origins_changed", TL), ("step5c.g0.0375_early_total_measure_change_s", TL),
        ("step5c.g0.0375_late_origins_changed", TL), ("step5c.g0.0375_late_total_measure_change_s", TL),
        ("step5c.g0.1_early_origins_changed", TL), ("step5c.g0.1_early_total_measure_change_s", TL)]),
]


def main():
    out = ["# NUMBERS", "",
           "Every number quoted in RESULTS.md, SUMMARY_FOR_UCLA.md, REPORT.md, NETWORK.md and BLOCKING.md comes from a "
           "file or a run. The values are collected by `tools/collect_numbers.py` into `runs/numbers.tsv` (one number "
           "per line); the line given here is that line, and the source column names the run output it was read from. "
           "Clock times quoted in BLOCKING.md come from the cited report pages (BLOCKING.md, REFERENCES_CHECK.md).", ""]
    for title, items in ENTRIES + EXTRA:
        out += ["## " + title, "", "| key | value | runs/numbers.tsv line | from | what it does not show |",
                "|---|---|---|---|---|"]
        for key, note in items:
            ln, val = line_of(key)
            src = (ROOT / "runs/numbers.tsv").read_text().splitlines()[ln - 1].split("\t")[2]
            out.append("| `%s` | %s | %d | %s | %s |" % (key, val, ln, src, note))
        out.append("")
    (ROOT / "NUMBERS.md").write_text("\n".join(out))
    print("NUMBERS.md:", sum(len(i) for _, i in ENTRIES + EXTRA), "entries")


if __name__ == "__main__":
    main()
