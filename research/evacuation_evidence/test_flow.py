import unittest
from .explicit import Model, Residual, solve


def fixture():
    return {
        "n": 4,
        "head": [2, 2, 3],
        "tail": [0, 1, 2],
        "D": [1, 1, 1],
        "forbidden": [],
        "waitable": [],
        "H": 5,
        "stay": 2,
        "masks": {
            "router": {
                "B": {},
                "IB": {"0": [], "1": []},
                "W": {},
                "AN": {"3": [[0, 3]]},
            }
        },
        "inputs": [[0, 3], [1, 3]],
    }


def run(data, b=0, cap=None):
    model = Model(data)
    labels = model.latest(3)
    return solve(model, 3, labels, model.deadlines(3, labels), b, cap)


class Tests(unittest.TestCase):
    def test_shared_entry_gate(self):
        d = fixture()
        self.assertEqual(run(d)["flow"], 1)
        self.assertEqual(run(d, 1)["flow"], 2)
        self.assertEqual(run(d, cap=[1, 1, 2])["flow"], 2)

    def test_capacity_interventions(self):
        from .explicit import ARMS, rates

        def by_arm(data):
            return [run(data, cap=rates(data["head"], 3, 2, a))["flow"] for a in ARMS]

        d = fixture()
        self.assertEqual(by_arm(d), [1, 2, 2])
        # Introduce another junction before two parallel terminal entrances.
        # The previous shared entrance is now a shared upstream road.
        d.update(n=5, head=[2, 2, 4, 3, 3], tail=[0, 1, 2, 4, 4], D=[1, 1, 1, 1, 1])
        self.assertEqual(by_arm(d), [2, 1, 2])

    def test_last_issue_forced(self):
        d = fixture()
        d["masks"]["router"]["IB"] = {"0": [[1, 5]], "1": [[1, 5]]}
        self.assertEqual(run(d)["flow"], 1)
        d["waitable"] = [2]
        self.assertEqual(run(d)["flow"], 2)
        d["masks"]["router"]["W"] = {"2": [[1, 1]]}
        self.assertEqual(run(d)["flow"], 1)

    def test_wait_retains_incoming(self):
        d = fixture()
        d["waitable"] = [2]
        d["forbidden"] = [[0, 2]]
        self.assertEqual(run(d, 1)["flow"], 1)
        d["forbidden"].append([1, 2])
        self.assertEqual(run(d, 1)["flow"], 0)

    def test_latest_exit(self):
        d = fixture()
        d["masks"]["router"]["B"] = {"2": [[2, 3]]}
        self.assertEqual(run(d, 1)["flow"], 1)
        d["masks"]["router"]["B"] = {"2": [[1, 3]]}
        self.assertEqual(run(d, 1)["flow"], 0)

    def test_unsupported_temporal_gap(self):
        d = fixture()
        d["masks"]["router"]["B"] = {"2": [[1, 1]]}
        with self.assertRaises(ValueError):
            run(d)

    def test_unsupported_admission(self):
        d = fixture()
        d["masks"]["router"]["AN"] = {"3": [[1, 3]]}
        with self.assertRaises(ValueError):
            run(d)

    def test_need_reverse_arc(self):
        g = Residual()
        s, a, b, x, y, t = [g.node() for _ in range(6)]
        for u, v in [(s, a), (s, b), (a, x), (a, y), (b, x), (x, t), (y, t)]:
            g.arc(u, v, 1)
        self.assertEqual(g.maximum(s, t), (2, 2))

    def test_against_exhaustive_packing(self):
        """200 small clock graphs. Exhaust all road walks and issue seconds first."""
        from random import Random

        rng = Random(20261221)
        for i in range(200):
            finish = 4
            last = rng.randrange(3, 7)
            n = 5
            roads = [(rng.randrange(4), rng.randrange(5)) for _ in range(7)]
            T = [
                (e, f)
                for e, (_, v) in enumerate(roads)
                for f, (w, _) in enumerate(roads)
                if v == w and rng.random() < 0.16
            ]
            masks = {
                "B": {
                    str(e): [[rng.randrange(last + 1), last + 1]]
                    for e in range(len(roads))
                    if rng.random() < 0.22
                },
                "IB": {
                    str(o): [[rng.randrange(last + 1), last + 1]]
                    if rng.random() < 0.3
                    else []
                    for o in range(3)
                },
                "W": {
                    str(v): [[t, t] for t in range(last) if rng.random() < 0.22]
                    for v in range(n)
                },
                "AN": {"4": [[0, last]]},
            }
            data = dict(
                n=n,
                H=last + 1,
                stay=1,
                head=[v for _, v in roads],
                tail=[u for u, _ in roads],
                D=[rng.randrange(1, 4) for _ in roads],
                forbidden=T,
                masks={"router": masks},
                inputs=[[o, finish] for o in range(3)],
                waitable=[v for v in range(n) if rng.random() < 0.7],
            )

            def allowed(which, key, tick):
                return not any(
                    a <= tick <= z for a, z in masks[which].get(str(key), [])
                )

            def journeys(node, previous, t, used):
                if t > last:
                    return
                if node == finish:
                    yield frozenset(used)
                    return
                if node in data["waitable"] and allowed("W", node, t):
                    yield from journeys(node, previous, t + 1, used)
                for edge, (u, v) in enumerate(roads):
                    if (
                        node == u
                        and (previous, edge) not in T
                        and allowed("B", edge, t)
                    ):
                        yield from journeys(
                            v, edge, t + data["D"][edge], used + [(edge, t)]
                        )

            def pack(options, used=frozenset()):
                if not options:
                    return 0
                best = pack(options[1:], used)
                for path in options[0]:
                    if path.isdisjoint(used):
                        best = max(best, 1 + pack(options[1:], used | path))
                    if best == len(options):
                        break
                return best

            choices, actual = {}, {}
            for origin in range(3):
                available = {
                    t: set(journeys(origin, -1, t, []))
                    for t in range(last + 1)
                    if allowed("IB", origin, t)
                }
                reachable = [t for t, x in available.items() if x]
                if reachable:
                    actual[origin] = max(reachable)
                    choices[origin] = available
            model = Model(data)
            latest = model.latest(finish)
            calculated = model.deadlines(finish, latest)
            self.assertEqual(calculated, actual, i)
            for b in (0, 2):
                options = [
                    set().union(*(v[t] for t in v if actual[o] - b <= t <= actual[o]))
                    for o, v in choices.items()
                ]
                result = solve(model, finish, latest, calculated, b)
                self.assertEqual(result["flow"], pack(options), (i, b))


if __name__ == "__main__":
    unittest.main()
