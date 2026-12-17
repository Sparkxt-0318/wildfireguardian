"""Deterministic HiGHS MILP wrapper eliminating wall-clock nondeterminism (Exp 6 Part 1C).

Wraps `scipy.optimize.milp` (HiGHS backend) via a scoped context manager so frozen
`src/fleet_milp.py` remains untouched while guaranteeing:
  - ZERO wall-clock `time_limit` caps (eliminating machine-load B&B drift such as E1 152 -> 146).
  - Fixed `random_seed` (default 42), fixed single-threaded `threads=1`, and deterministic
    `node_limit` + `mip_rel_gap`.
  - Complete per-solve execution log (`mip_node_count`, `status`, `fun`, `n_vars`) for
    reproducibility verification.
"""
from __future__ import annotations

import contextlib
import hashlib
import json
import warnings
from dataclasses import dataclass, field
from typing import Iterator

from scipy.optimize import milp as _orig_scipy_milp

from . import fleet as _fleet
from . import fleet_milp as _fm


@dataclass
class DeterministicMILPLog:
    calls: list[dict] = field(default_factory=list)

    def digest(self) -> str:
        payload = json.dumps(self.calls, sort_keys=True, separators=(",", ":")).encode("utf-8")
        return hashlib.sha256(payload).hexdigest()

    @property
    def mip_node_counts(self) -> list[int]:
        return [int(c["mip_node_count"]) for c in self.calls]


@contextlib.contextmanager
def deterministic_highs_context(
    *,
    node_limit: int = 2000,
    random_seed: int = 42,
    threads: int = 1,
    presolve: bool = True,
) -> Iterator[DeterministicMILPLog]:
    """Context manager patching `src.fleet_milp.milp` and `src.fleet.milp` with deterministic HiGHS options.

    Strips any wall-clock `time_limit` passed by callers and enforces fixed `node_limit`,
    `random_seed`, and `threads=1`. Restores the original `milp` references cleanly on exit.
    """
    log = DeterministicMILPLog()
    prev_fm_milp = _fm.milp
    prev_fl_milp = _fleet.milp

    def _det_milp(c, *, integrality=None, bounds=None, constraints=None, options=None):
        opts = dict(options or {})
        had_time_limit = "time_limit" in opts
        opts.pop("time_limit", None)
        opts["node_limit"] = int(node_limit)
        opts["random_seed"] = int(random_seed)
        opts["threads"] = int(threads)
        opts["presolve"] = bool(presolve)
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", RuntimeWarning)
            res = _orig_scipy_milp(
                c=c,
                integrality=integrality,
                bounds=bounds,
                constraints=constraints,
                options=opts,
            )
        log.calls.append({
            "n_vars": int(len(c)),
            "status": int(res.status),
            "mip_node_count": int(res.mip_node_count) if res.mip_node_count is not None else -1,
            "fun": round(float(res.fun), 9) if res.fun is not None else None,
            "stripped_time_limit": bool(had_time_limit),
        })
        return res

    _fm.milp = _det_milp
    _fleet.milp = _det_milp
    try:
        yield log
    finally:
        _fm.milp = prev_fm_milp
        _fleet.milp = prev_fl_milp


def serialize_trips_digest(trips) -> tuple[str, list[dict]]:
    """Canonical SHA-256 digest of a CertifiedTrip list for bit-exact reproducibility checks."""
    rows = []
    for tr in sorted(trips, key=lambda x: (x.van_id, x.trip_index, x.depart_t, x.village)):
        rows.append({
            "van_id": int(tr.van_id),
            "trip_index": int(tr.trip_index),
            "start_node": int(tr.start_node),
            "village": int(tr.village),
            "shelter": int(tr.shelter),
            "depart_t": int(tr.depart_t),
            "arrive_village_t": int(tr.arrive_village_t),
            "load_end_t": int(tr.load_end_t),
            "depart_village_t": int(tr.depart_village_t),
            "arrive_shelter_t": int(tr.arrive_shelter_t),
            "residents": int(tr.residents_transported),
            "outbound_edges": [[int(e), int(t)] for e, t in tr.outbound_edges],
            "inbound_edges": [[int(e), int(t)] for e, t in tr.inbound_edges],
        })
    raw = json.dumps(rows, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(raw).hexdigest(), rows
