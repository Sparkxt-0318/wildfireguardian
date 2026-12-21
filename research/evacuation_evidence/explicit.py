"""Maximum shared flow on the verified prefix domain. See README.md."""

from collections import deque
import heapq


def ensure(ok, message):
    if not ok:
        raise ValueError(message)


def last_before_block(parts, limit):
    """Check a prefix of allowed starts on the entire relevant time interval."""
    first = limit + 1
    end = limit
    for a, b in reversed(sorted(parts)):
        ensure(0 <= a <= b, "invalid blocked time interval")
        if a > limit:
            continue
        ensure(b >= end, "recovered start within admission horizon")
        first = min(first, a)
        end = first - 1
    return first - 1


class Model:
    def __init__(self, snapshot):
        self.tail, self.head, self.duration = (
            snapshot[k] for k in ("tail", "head", "D")
        )
        self.m = len(self.tail)
        ensure(self.m == len(self.head) == len(self.duration), "bad road arrays")
        ensure(
            all(type(x) is int and x > 0 for x in self.duration), "nonpositive travel"
        )
        self.n = snapshot["n"]
        self.out, self.inc = [[[] for _ in range(self.n)] for _ in range(2)]
        for e, (a, b) in enumerate(zip(self.tail, self.head)):
            ensure(0 <= a < self.n and 0 <= b < self.n, "bad endpoint")
            self.out[a].append(e)
            self.inc[b].append(e)
        self.banned = set(map(tuple, snapshot["forbidden"]))
        self.waitable = set(snapshot["waitable"])
        ensure(
            all(
                type(i) is int and 0 <= i < self.m for turn in self.banned for i in turn
            )
            and all(len(t) == 2 for t in self.banned),
            "invalid turn",
        )
        ensure(
            all(type(i) is int and 0 <= i < self.n for i in self.waitable),
            "invalid wait node",
        )
        ensure(
            all(type(snapshot[k]) is int and snapshot[k] >= 0 for k in ("H", "stay")),
            "invalid horizon or stay",
        )
        self.limit = snapshot["H"] - snapshot["stay"]
        ensure(self.limit >= 0, "no admission time")
        masks = snapshot["masks"]["router"]
        for table in ("B", "W", "IB", "AN"):
            for key, spans in masks[table].items():
                ensure(
                    str(int(key)) == key
                    and 0 <= int(key) < (self.m if table == "B" else self.n),
                    "invalid mask index",
                )
                ensure(
                    all(
                        type(a) is int and type(b) is int and 0 <= a <= b
                        for a, b in spans
                    ),
                    "invalid interval",
                )
        self.latest_start = [self.limit] * self.m
        for key, parts in masks["B"].items():
            self.latest_start[int(key)] = last_before_block(parts, self.limit)
        self.latest_issue = {
            int(o): last_before_block(times, self.limit)
            for o, times in masks["IB"].items()
        }
        self.wait_mask = {int(v): x for v, x in masks["W"].items()}
        self.origins = {}
        for origin, dest, *_ in snapshot["inputs"]:
            ensure(
                all(type(i) is int and 0 <= i < self.n for i in (origin, dest)),
                "invalid assignment",
            )
            ensure(origin != dest, "zero-length journey outside scope")
            ensure(
                masks["AN"][str(dest)] == [[0, self.limit]], "admission outside scope"
            )
            ensure(origin in self.latest_issue, "missing issue mask")
            self.origins.setdefault(dest, set()).add(origin)

    def latest(self, destination):
        """Last feasible entry on every directed road, or -1 if absent."""
        todo, last = [], [-1] * self.m

        def relax(e, time):
            if self.tail[e] == destination:
                return
            candidate = min(self.latest_start[e], time - self.duration[e])
            if candidate > last[e]:
                last[e] = candidate
                heapq.heappush(todo, (-candidate, e))

        for e in self.inc[destination]:
            relax(e, self.limit)
        while todo:
            neg, e = heapq.heappop(todo)
            if last[e] != -neg:
                continue
            for f in self.inc[self.tail[e]]:
                if (f, e) not in self.banned:
                    relax(f, -neg)
        return last

    def deadlines(self, destination, latest):
        result = {}
        for o in sorted(self.origins[destination]):
            end = min(
                self.latest_issue[o], max((latest[e] for e in self.out[o]), default=-1)
            )
            if end >= 0:
                result[o] = end
        return result


def shift(bits, dt):
    return bits << dt if dt >= 0 else bits >> -dt


def wait_closure(times, mask):
    """Transitive reachability on a chain of wait arcs using binary lifting."""
    step = 1
    while mask:
        times |= (times & mask) << step
        mask &= mask >> step
        step *= 2
    return times


class Group:
    """Parallel temporal arcs indexed by their start time. Reverse groups pair by index."""

    __slots__ = ("u", "v", "dt", "mask", "capacity", "available", "used")

    def __init__(self, u, v, dt, mask, cap):
        self.u, self.v, self.dt = u, v, dt
        self.mask, self.capacity = mask, cap
        self.available = mask
        self.used = None


class Residual:
    """Unit augmentations on an explicit graph with per-second arcs stored as bit vectors."""

    def __init__(self):
        self.adj = []
        self.edges = []
        self.nodes = 0
        self.arcs = 0

    def node(self, count=1):
        self.adj.append([])
        self.nodes += count
        return len(self.adj) - 1

    def arc(self, a, b, capacity, times=1, dt=0):
        if not times:
            return
        k = len(self.edges)
        self.adj[a].append(k)
        self.adj[b].append(k + 1)
        self.edges.append(Group(a, b, dt, times, capacity))
        self.edges.append(Group(b, a, -dt, 0, 0))
        self.arcs += times.bit_count()

    def reach(self, source, sink):
        seen = [0] * len(self.adj)
        processed = [0] * len(self.adj)
        predecessor = {}
        seen[source] = 1
        queue = deque([source])
        while queue:
            u = queue.popleft()
            delta = seen[u] ^ processed[u]
            processed[u] = seen[u]
            if not delta:
                continue
            for i in self.adj[u]:
                a = self.edges[i]
                starts = a.available & delta
                if not starts:
                    continue
                v = a.v
                if u == v and a.dt == 1:
                    arrived = wait_closure(starts, a.available)
                else:
                    arrived = shift(starts, a.dt)
                fresh = arrived & ~seen[v]
                if fresh:
                    predecessor[i] = predecessor.get(i, 0) | fresh
                    seen[v] |= fresh
                    if v == sink:
                        return seen, predecessor
                    queue.append(v)
        return seen, predecessor

    def maximum(self, source, sink):
        value = 0
        touched = set()
        while True:
            seen, predecessor = self.reach(source, sink)
            if not seen[sink]:
                break
            u, t = sink, seen[sink].bit_length() - 1
            while u != source:
                i = next(
                    k ^ 1 for k in self.adj[u] if predecessor.get(k ^ 1, 0) & (1 << t)
                )
                step = self.edges[i]
                a, reverse = self.edges[i & ~1], self.edges[i | 1]
                if a.used is None:
                    a.used = {}
                    touched.add(i & ~1)
                start = t if i % 2 else t - step.dt
                count = a.used.get(start, 0) + (-1 if i % 2 else 1)
                ensure(
                    0 <= count <= a.capacity and (a.mask >> start) & 1, "invalid flow"
                )
                a.used[start] = count
                if count == a.capacity:
                    a.available &= ~(1 << start)
                else:
                    a.available |= 1 << start
                if count:
                    reverse.available |= 1 << (start + a.dt)
                else:
                    reverse.available &= ~(1 << (start + a.dt))
                u, t = step.u, t - step.dt
            ensure(t == 0, "source time")
            value += 1
        cut = 0
        for i in range(0, len(self.edges), 2):
            a = self.edges[i]
            crossing = (a.mask & seen[a.u]) & ~(seen[a.v] >> a.dt)
            cut += crossing.bit_count() * a.capacity
        balance = {}
        for i in touched:
            a = self.edges[i]
            for t, count in a.used.items():
                key = a.u, t
                balance[key] = balance.get(key, 0) - count
                key = a.v, t + a.dt
                balance[key] = balance.get(key, 0) + count
        ensure(value == cut == -balance.pop((source, 0), 0), "primal/dual mismatch")
        ensure(
            sum(v for (u, t), v in balance.items() if u == sink) == value,
            "sink balance",
        )
        ensure(
            all(u == sink or v == 0 for (u, t), v in balance.items()),
            "flow conservation",
        )
        return value, cut


def solve(model, destination, latest, deadlines, b, capacities=None):
    """One unit per origin. Optional capacities indexed by directed road, constant over time."""
    ensure(type(b) is int and b >= 0, "invalid b")
    if capacities is None:
        capacities = [1] * model.m
    ensure(
        len(capacities) == model.m
        and all(type(c) is int and 1 <= c < 2**31 for c in capacities),
        "positive integer capacities required",
    )
    demand = len(deadlines)
    big = demand + 1
    states, gates, waits, turns, issue = {}, {}, {}, {}, {}
    processed = {}
    todo = deque()
    for o, last in deadlines.items():
        ensure(last <= model.latest_issue[o], "invalid issue deadline")
        incoming = -1 - o
        issue[incoming] = (1 << (last + 1)) - (1 << max(0, last - b))
        states[incoming] = issue[incoming]
        todo.append(incoming)

    while todo:
        incoming = todo.popleft()
        node = model.head[incoming] if incoming >= 0 else -1 - incoming
        if node == destination:
            continue
        if incoming not in turns:
            choices = [
                e
                for e in model.out[node]
                if latest[e] >= 0 and (incoming, e) not in model.banned
            ]
            turns[incoming] = choices
            if node in model.waitable and choices:
                permitted = (1 << max(latest[e] for e in choices)) - 1
                for lo, hi in model.wait_mask.get(node, ()):
                    permitted &= ~((1 << (hi + 1)) - (1 << lo))
                waits[incoming] = permitted
        if incoming in waits:
            states[incoming] = wait_closure(states[incoming], waits[incoming])
        active = states[incoming] ^ processed.get(incoming, 0)
        if not active:
            continue
        processed[incoming] = states[incoming]
        for e in turns[incoming]:
            times = active & ((1 << (latest[e] + 1)) - 1)
            fresh = times & ~gates.get(e, 0)
            if fresh:
                gates[e] = gates.get(e, 0) | fresh
                states[e] = states.get(e, 0) | (fresh << model.duration[e])
                todo.append(e)

    g = Residual()
    source, sink = g.node(), g.node()
    state_id = {e: g.node(times.bit_count()) for e, times in states.items()}
    gate_id = {e: g.node(times.bit_count()) for e, times in gates.items()}
    issue_count = wait_count = 0
    for incoming, times in issue.items():
        supply = g.node()
        g.arc(source, supply, 1)
        while times:
            low = times & -times
            g.arc(supply, state_id[incoming], 1, 1, low.bit_length() - 1)
            issue_count += 1
            times ^= low
    for e, times in gates.items():
        g.arc(gate_id[e], state_id[e], capacities[e], times, model.duration[e])
    for incoming, times in states.items():
        u = state_id[incoming]
        if incoming >= 0 and model.head[incoming] == destination:
            ensure(times.bit_length() - 1 <= model.limit, "invalid destination time")
            g.arc(u, sink, big, times)
            continue
        intervals = waits.get(incoming, 0) & times
        if intervals:
            g.arc(u, u, big, intervals, 1)
            wait_count += intervals.bit_count()
        for e in turns[incoming]:
            active = times & ((1 << (latest[e] + 1)) - 1)
            if active:
                g.arc(u, gate_id[e], big, active)
    flow, cut = g.maximum(source, sink)
    return dict(
        flow=flow,
        cut=cut,
        road_gates=sum(x.bit_count() for x in gates.values()),
        states=sum(x.bit_count() for x in states.values()),
        nodes=g.nodes,
        arcs=g.arcs,
        wait_arcs=wait_count,
        issue_arcs=issue_count,
    )


ARMS = ("terminal", "upstream", "unlimited")


def rates(head, destination, demand, arm):
    ensure(arm in ARMS, "unknown capacity experiment")
    if arm == "terminal":
        return [1 if h == destination else demand for h in head]
    if arm == "upstream":
        return [demand if h == destination else 1 for h in head]
    return [demand] * len(head)
