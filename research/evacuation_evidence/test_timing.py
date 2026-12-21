import json
import unittest
from copy import deepcopy
from . import classify_journey, shared_flow, checker
from .__main__ import DATA
from .test_flow import fixture


class TimingTests(unittest.TestCase):
    def test_absent_support(self):
        for c in (None, [], [True], [1, True], [True, False]):
            self.assertEqual(
                classify_journey([1, 1], {0: 0, 2: 2}, [], coverage=c),
                ("unknown", None, None),
            )

    def test_active_bounds(self):
        def label(start, end):
            return classify_journey(
                [1], {0: 0, 1: 1}, [(0, start, end)], coverage=[True]
            )[0]

        self.assertEqual(label(1, 2), "forced")
        self.assertEqual(label(-1, 0), "clear")
        self.assertEqual(label(3, 2), "unknown")

    def test_ambiguous(self):
        state, ok, bad = classify_journey(
            [1, 1], {0: 0, 2: 4}, [(0, 2, None)], coverage=[True, True]
        )
        self.assertEqual(state, "mixed")
        self.assertLess(ok[1], 2)
        self.assertGreaterEqual(bad[1], 2)

    def test_bad_anchor(self):
        self.assertEqual(
            classify_journey([2], {0: 0, 1: 1}, [], coverage=[True])[0], "unknown"
        )

    def test_tampered_certificate(self):
        row = json.loads((DATA / "fine_proofs.json").read_bytes())["grid-000"]
        src = row["input"]
        for k, val in [
            ("labels", []),
            ("binding", "other"),
            ("records", []),
            ("packing", [[-1, "start"], [-1, "end"]]),
        ]:
            with self.subTest(field=k), self.assertRaises(AssertionError):
                checker.verify(
                    src,
                    dict(deepcopy(row["certificate"]), **{k: val}),
                    checker.digest(src),
                    row["reference"],
                )

    def test_eligibility(self):
        data = fixture()
        data["masks"]["router"]["IB"]["1"] = [[0, 5]]
        r = shared_flow(data, 3, 1)
        self.assertEqual((r["flow"], r["eligible"], r["excluded"]), (1, 1, 1))

    def test_bad_domain(self):
        for kind in ("origin", "road", "stay"):
            s = fixture()
            if kind == "origin":
                s["inputs"][0][0] = -1
            if kind == "road":
                s["masks"]["router"]["B"]["-1"] = [[1, 5]]
            if kind == "stay":
                s["stay"] = -1
            with self.assertRaises(ValueError):
                shared_flow(s, 3, 1)
