"""Opt-in research interfaces. No production router imports or global configuration."""

from fractions import Fraction
from .model import solve as _solve
from .explicit import Model, solve as _flow


def shared_flow(snapshot, destination, advance_s, capacities=None):
    """Compute one fixed-destination maximum on a complete, validated prefix-domain snapshot."""
    network = Model(snapshot)
    if destination not in network.origins:
        raise ValueError("destination absent from the assignments")
    latest = network.latest(destination)
    eligible = network.deadlines(destination, latest)
    result = _flow(network, destination, latest, eligible, advance_s, capacities)
    return dict(
        result,
        eligible=len(eligible),
        excluded=len(network.origins[destination]) - len(eligible),
    )


def classify_journey(minimum_times, anchors, fire_intervals, *, coverage=None):
    """Require explicit support on every piece, including any waiting and stay pieces.

    A true flag attests complete input support for that piece over all feasible times.
    The caller supplies these attestations. This function cannot infer sensor coverage.
    """
    n = len(minimum_times)
    if coverage is None or len(coverage) != n or any(v is not True for v in coverage):
        return "unknown", None, None
    intervals = list(fire_intervals)
    for x in [
        *minimum_times,
        *anchors.values(),
        *(x for _, f, r in intervals for x in (f, r) if x is not None),
    ]:
        if type(x) not in (int, Fraction):
            raise ValueError("use integer or rational seconds")
    if any(type(i) is not int for i in anchors) or any(
        type(i) is not int or f is None for i, f, r in intervals
    ):
        raise ValueError("invalid crossing index or missing start")
    return _solve(minimum_times, anchors, intervals)
