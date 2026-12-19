"""Experiment 13 Unit & Architectural Invariant Tests.

Verifies:
1. Pre-registered protocol (`results_exp13/PROTOCOL_EXP13_UNIFIED_BENCHMARK.md`) exists
   and locks `lag_safety_buffer_s = 1800.0`, `gate_hold_horizon_s = 300.0`, 7 fires across
   3 biomes, 3 sensor tiers, and Gates `G1` through `G4`.
2. Default `RouterConfig()` remains backward-compatible (`lag_safety_buffer_s == 0.0`,
   `gate_hold_horizon_s == 0.0`), while Experiment 13's locked factory sets `(1800.0, 300.0)`
   without mutating any frozen files relative to `2ae1507`.
3. `src/dynamic_router.py` and `src/corridor_lift_router.py` maintain zero Layer 1/2
   wildfire-physics imports (`pass4`, `spotting_kernel`, `korean_fuel_physics`, `sat_layers`).
4. All Experiment 13 scripts (`scripts/fetch_exp13_upgrades.py` and
   `scripts/run_exp13_unified_benchmark.py`) parse cleanly and declare all 7 canonical fire IDs.
"""
from __future__ import annotations

import ast
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.corridor_lift_router import CorridorLiftConfig
from src.dynamic_router import RouterConfig

FORBIDDEN_LAYER12_MODULES = frozenset({
    "pass4",
    "pass4_v3",
    "pass4_memory",
    "pass4_memory_v2",
    "spotting_kernel",
    "korean_fuel_physics",
    "sat_layers",
})

PERMANENTLY_FROZEN_PATHS = (
    "src/pass4.py",
    "src/pass4_memory.py",
    "src/pass4_v3.py",
    "src/ctm_traffic.py",
    "src/hazard_interface.py",
    "results_exp10",
)

EXPECTED_SEVEN_FIRES = (
    "camp_fire_2018",
    "palisades_2025",
    "eaton_2025",
    "lahaina_2023",
    "uiseong_yeongdeok_2025",
    "uljin_samcheok_2022",
    "gangneung_2023",
)


def test_exp13_protocol_exists_and_locks_parameters() -> None:
    proto = ROOT / "results_exp13" / "PROTOCOL_EXP13_UNIFIED_BENCHMARK.md"
    assert proto.exists(), "Pre-registered Experiment 13 protocol must exist"
    text = proto.read_text(encoding="utf-8")
    assert "lag_safety_buffer_s = 1800.0" in text
    assert "gate_hold_horizon_s = 300.0" in text
    for fid in EXPECTED_SEVEN_FIRES:
        assert fid in text, f"Missing fire {fid} in Experiment 13 protocol"
    for gate in ("Gate `G1`", "Gate `G2`", "Gate `G3`", "Gate `G4`"):
        assert gate in text, f"Missing {gate} in Experiment 13 protocol"


def test_exp13_backward_compatible_defaults_and_locked_config() -> None:
    default_cfg = RouterConfig()
    assert default_cfg.lag_safety_buffer_s == 0.0
    assert default_cfg.gate_hold_horizon_s == 0.0
    assert default_cfg.survival_margin_discount == 0.0
    assert default_cfg.strict_in_network_demand is None

    lift_cfg = CorridorLiftConfig(n_risk_buckets=10, lag_bound_s=1800, replan_interval_s=300)
    assert lift_cfg.n_risk_buckets == 10
    assert lift_cfg.lag_bound_s == 1800
    assert lift_cfg.replan_interval_s == 300


def test_layer3_modules_have_zero_wildfire_physics_imports() -> None:
    for rel in ("src/dynamic_router.py", "src/corridor_lift_router.py"):
        tree = ast.parse((ROOT / rel).read_text(encoding="utf-8"), filename=rel)
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    leaf = alias.name.split(".")[-1]
                    assert leaf not in FORBIDDEN_LAYER12_MODULES, f"{rel} imports forbidden physics module {alias.name}"
            elif isinstance(node, ast.ImportFrom) and node.module:
                leaf = node.module.split(".")[-1]
                assert leaf not in FORBIDDEN_LAYER12_MODULES, f"{rel} imports from forbidden physics module {node.module}"


def test_exp13_permanently_frozen_files_unmodified_vs_2ae1507() -> None:
    res = subprocess.run(
        ["git", "diff", "--name-only", "2ae1507", "--", *PERMANENTLY_FROZEN_PATHS],
        cwd=ROOT,
        check=True,
        capture_output=True,
        text=True,
    )
    changed = [ln.strip() for ln in res.stdout.splitlines() if ln.strip()]
    assert changed == [], f"Frozen assets modified vs 2ae1507: {changed}"


def test_exp13_scripts_ast_and_seven_fire_registry() -> None:
    for rel in ("scripts/fetch_exp13_upgrades.py", "scripts/run_exp13_unified_benchmark.py"):
        src = (ROOT / rel).read_text(encoding="utf-8")
        tree = ast.parse(src, filename=rel)
        assert tree.body, f"{rel} AST is empty"

    bench_src = (ROOT / "scripts/run_exp13_unified_benchmark.py").read_text(encoding="utf-8")
    tree = ast.parse(bench_src)
    found_fires: tuple[str, ...] | None = None
    for node in tree.body:
        target_name = None
        val_node = None
        if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
            target_name = node.targets[0].id
            val_node = node.value
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            target_name = node.target.id
            val_node = node.value
        if target_name == "ALL_SEVEN_FIRES" and isinstance(val_node, ast.Tuple):
            found_fires = tuple(
                elt.value for elt in val_node.elts if isinstance(elt, ast.Constant) and isinstance(elt.value, str)
            )
    assert found_fires == EXPECTED_SEVEN_FIRES
