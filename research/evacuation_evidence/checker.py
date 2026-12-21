"""Standalone certificate verification. Run without -O. Trust the separately pinned input digest."""

import json, hashlib
from fractions import Fraction as Q


def digest(x):
    return hashlib.sha256(
        json.dumps(x, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    ).hexdigest()


def verify(src, cert, expected, reference=None):
    if not __debug__:
        raise ValueError("assertions required")
    assert digest(src) == expected == cert["binding"]
    assert (
        src["units"] == "m,s"
        and src["run"] == cert["run"]
        and src["occupancy"] == cert["occupancy"]
    )
    occ = cert["occupancy"]
    assert len(set(occ)) == len(occ) <= min(8, src["demand"]) and len(occ) > 0
    coords = src["path"]
    # Axis aligned oriented polylines. Recompute arc lengths including turns.
    m = [Q(0)]
    for (x, y), (u, v) in zip(coords, coords[1:]):
        assert (x == u) != (y == v)
        m.append(m[-1] + Q(abs(u - x) + abs(v - y), src["speed"]))
    n = len(m)
    known = {}
    for i, t in src["anchors"] + cert["records"]:
        assert type(i) == int and 0 <= i < n and i not in known
        known[i] = Q(t) - m[i]
    assert 0 in known and n - 1 in known
    idx = sorted(known)
    assert all(known[i] <= known[j] for i, j in zip(idx, idx[1:]))
    lo = [max(known[j] for j in idx if j <= i) for i in range(n)]
    hi = [min(known[j] for j in idx if j >= i) for i in range(n)]
    truth = []
    for i, f, r in src["fire"]:
        assert 0 <= i < n - 1 and (r is None or Q(f) < Q(r))
        if hi[i + 1] + m[i + 1] < Q(f):
            label = "B"
        elif r is not None and lo[i] + m[i] >= Q(r):
            label = "A"
        else:
            assert lo[i + 1] + m[i + 1] >= Q(f) and (r is None or hi[i] + m[i] < Q(r))
            label = "C"
        truth.append(label)
    assert truth == cert["labels"]
    if reference is None:
        return True
    assert digest(reference) == src["reference"]
    full = [Q(t) - a for t, a in zip(reference, m)]
    assert len(full) == len(reference) == n and full == sorted(full)
    assert all(full[i] == known[i] for i in idx)
    # Reconstruct the claimed packing by numeric tests on every reference position.
    used = set()
    for k, side in cert["packing"]:
        assert type(k) is int and 0 <= k < len(src["fire"])
        i, f, r = src["fire"][k]
        if side == "end":
            assert truth[k] != "A"
            a, c = i + 1, Q(f) - m[i + 1]
        else:
            assert side == "start" and truth[k] != "B" and r is not None
            a, c = i, Q(r) - m[i]
        group = {
            j
            for j, v in enumerate(full)
            if (j >= a and v < c if full[a] < c else j <= a and v >= c)
        }
        assert (
            group
            and used.isdisjoint(group)
            and not any(j in group for j, _ in src["anchors"])
        )
        used.update(group)
    assert len(cert["packing"]) == len(cert["records"])
    return True
