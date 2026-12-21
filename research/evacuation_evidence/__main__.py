"""Recount archived transport, verify synthetic timing proofs and optionally replay flows."""

import argparse
import csv
import gzip
import hashlib
import json
from pathlib import Path
from statistics import median
from . import checker, explicit, exhaustive, model

HERE = Path(__file__).resolve().parent
DATA = HERE / "records"
SNAPSHOT = "dc728dddee216b120490e3b30947d2e2be95586bd713feb34818bd52d8e1d346"


def rows(name):
    with (DATA / name).open() as stream:
        return list(csv.DictReader(stream))


def archive():
    totals = []
    for file in sorted((HERE.parents[1] / "results_exp13").glob("*/summary.json")):
        raw = json.loads(file.read_bytes())
        assert raw["fire_id"] == file.parent.name
        assert set(raw["sensor_tiers"]) == {
            "pass4_geo_m03",
            "pass4_viirs_polar",
            "historical_oracle",
        }
        for tier in raw["sensor_tiers"].values():
            pair = (
                tier["milp_fleet_sweep"]["F4"]["S4"],
                tier["greedy_F4_comparator"]["S4"],
            )
            assert (
                pair[0]["total_demand_residents"] == pair[1]["total_demand_residents"]
            )
            for plan in pair:
                assert not set(plan).intersection(
                    {"certified_trips", "trips", "outbound_edges", "inbound_edges"}
                )
            totals.append(tuple(x["residents_transported"] for x in pair))
    h, g = map(sum, zip(*totals))
    assert (len(totals), h, g) == (21, 10224, 7461)
    print(
        f"21 archived pairs: {h} vs {g} credited (+{(h / g - 1):.1%}). Clearance difference bounded by [{-g}, {h}]."
    )
    diag = rows("diagnostic_pairs.csv")
    assert len(diag) == 6 and len({(r["run"], r["arm"]) for r in diag}) == 6
    for r in diag:
        camp = r["run"].startswith("camp_")
        assert camp or r["run"].startswith("uiseong_")
        assert r["arm"] in ("exact", "tick", "coverage")
        h, g = (632, 439) if camp else (417, 370)
        assert (int(r["H"]), int(r["G"])) == (h, g)
        assert (int(r["H_U"]), int(r["G_U"])) == (h, g)
        lower = (0, 0) if r["arm"] == "coverage" else (h, 352 if camp else g)
        assert (int(r["H_L"]), int(r["G_L"])) == lower
    changes = rows("deadline_changes.csv")
    assert (
        len(changes)
        == len(
            {(r["fire"], r["edge"]) for r in changes if r["stored"] != r["geometric"]}
        )
        == 61
    )


def synthetic():
    source = (DATA / "fine_proofs.json").read_bytes()
    assert (
        hashlib.sha256(source).hexdigest()
        == "6ffcf13710cc9341d47e6a6571b2cf2bbed51f7b3a9fbd6d157cf1f84119816e"
    )
    records = json.loads(source)
    total = full = 0
    for name, row in records.items():
        s, r, c = row["input"], row["reference"], row["certificate"]
        assert name == s["run"] and s["field"] == "synthetic-v1"
        checker.verify(s, c, checker.digest(s), r)
        cumulative = [0]
        for (x, y), (u, v) in zip(s["path"], s["path"][1:]):
            dist = abs(x - u) + abs(y - v)
            assert dist % s["speed"] == 0
            cumulative.append(cumulative[-1] + dist // s["speed"])
        picks, _ = model.encode(r, cumulative, s["fire"], dict(s["anchors"]))
        assert [[i, r[i]] for i in picks] == c["records"]
        total += len(picks)
        full += len(r) - len(s["anchors"])
    assert (len(records), total, full) == (96, 164, 1056)
    counts = exhaustive.run()
    assert [v["count"] for v in counts.values()] == [29809, 50040, 1511]
    print(
        "96 synthetic label vectors verified using 164 / 1,056 timestamps. 81,360 exhaustive cases matched."
    )


def traffic(snapshot):
    tables = {}
    for mode in ("expanded", "sparse"):
        table = [{k: int(v) for k, v in r.items()} for r in rows(mode + "_all.csv")]
        tables[mode] = {(r["dest"], r["b"]): (r["demand"], r["flow"]) for r in table}
        assert len(table) == len(tables[mode]) == 219
        digest = hashlib.sha256(json.dumps(table, sort_keys=True).encode()).hexdigest()
        log = json.loads((DATA / "HOST_TIMES.json").read_bytes())
        reps = [r for r in log["observations"] if r["mode"] == mode]
        assert len(reps) == 4 and all(r["table_sha256"] == digest for r in reps)
        for metric in ["wall_s", "cpu_s", "peak_mib"]:
            values = [r[metric] for r in reps]
            assert [min(values), median(values), max(values)] == log[
                "minimum_median_maximum"
            ][mode][metric]
    answers = tables["expanded"]
    assert answers == tables["sparse"]
    extra = rows("relaxed.csv")
    relax = {(int(r["dest"]), int(r["b"]), r["arm"]): int(r["optimum"]) for r in extra}
    assert len(extra) == 657 and set(relax) == {
        (d, b, a) for d, b in answers for a in explicit.ARMS
    }
    dests = {d for d, b in answers}
    limits = []
    unchanged = 0
    for d in sorted(dests):
        n = answers[d, 0][0]
        bs = sorted(b for x, b in answers if x == d)
        assert bs == list(range(len(bs)))
        assert all(
            answers[d, b][0] == n and (answers[d, b][1] == n) == (b == bs[-1])
            for b in bs
        )
        assert all(
            answers[d, b][1] <= relax[d, b, a] <= n for b in bs for a in explicit.ARMS
        )
        assert all(relax[d, b, "unlimited"] == n for b in bs)
        limits.append(bs[-1])
        if bs[-1] and all(
            relax[d, bs[-1] - 1, a] < n for a in ["terminal", "upstream"]
        ):
            unchanged += 1
    assert (
        len(dests),
        sum(b > 0 for b in limits),
        median(limits),
        max(limits),
        unchanged,
    ) == (31, 27, 5, 23, 23)
    assert [sum(answers[d, 0][i] for d in dests) for i in (0, 1)] == [252, 48]
    print(
        "Recorded values agree for 219 paired problems. 657 capacity controls checked for consistency."
    )
    if snapshot is None:
        print(
            "Real network replay skipped. Supply --snapshot with the pinned private input."
        )
        return
    payload = gzip.decompress(snapshot.read_bytes())
    if hashlib.sha256(payload).hexdigest() != SNAPSHOT:
        raise ValueError("Wrong network snapshot")
    g = explicit.Model(json.loads(payload))
    assert set(g.origins) == dests
    for d in sorted(dests):
        labels = g.latest(d)
        deadlines = g.deadlines(d, labels)
        n = len(deadlines)
        for x, b in sorted(answers):
            if d != x:
                continue
            assert (n, explicit.solve(g, d, labels, deadlines, b)["flow"]) == answers[
                d, b
            ]
            for a in explicit.ARMS:
                caps = explicit.rates(g.head, d, n, a)
                assert (
                    explicit.solve(g, d, labels, deadlines, b, caps)["flow"]
                    == relax[d, b, a]
                )
    print("Recomputed 876 flows and matching residual cuts.")


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Verification requires assertions")
    p = argparse.ArgumentParser()
    p.add_argument("--snapshot", type=Path)
    args = p.parse_args()
    archive()
    synthetic()
    traffic(args.snapshot)
