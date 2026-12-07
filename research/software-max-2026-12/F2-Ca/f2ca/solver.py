"""Leave-by from the vendored engine, through F-a's read-only wrapper (fa_core.leave_by: one backward pass of
wfg_roadlayer's deadline field, no certificate, no file written). F-a's folder and RLF are imported read only.
Run Python with PYTHONDONTWRITEBYTECODE=1 so no __pycache__ lands in their folders."""
from __future__ import annotations

import sys
from pathlib import Path

FA_DIR = Path("/Users/jp/Desktop/wfg-software-max/wildfireguardian/research/software-max-2026-12/F-a")
if str(FA_DIR) not in sys.path:
    sys.path.insert(0, str(FA_DIR))

import fa_core as fa  # noqa: E402

from . import core  # noqa: E402


def load(name, with_wind=False):
    return fa.load_fire(name, with_wind=with_wind)


def nodes_of(fire):
    return sorted({c["node"] for c in fire.comms})


def leave_by(fire, close, nodes=None):
    return fa.leave_by(fire.road, close, fire.H, nodes or nodes_of(fire))


def reference_close(fire, side):
    return fa.reference_close(fire, side)


def neighbour_rule_close(fire, side):
    """Stated alternative rule on the RLF cell bounds, restricted to the fire's road cells."""
    return core.neighbour_close(reference_close(fire, side), fire.lat.W, cells=fire.road_cells)
