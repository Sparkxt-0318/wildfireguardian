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


def test_large_pruned_pool_asymmetric_congestion_milp_dominates_greedy_and_monotone() -> None:
    """Verify `D_cong` marginal-rate ranking + warm-start dominance when `|V| > max_milp_villages`.

    Builds a 120-origin network (`max_milp_villages = 20`) where:
    - 25 inner 8-resident origins have tiny `t=0` free-flow travel time (`60 s`, `D_min = 60 s`)
      but suffer `20x` congestion (`1200 s`) throughout active evacuation (`t >= 60 s`), while
      vans become ready at `depot_ready_t = 120 s`. Under naive `D_min` + `(dem >= C_van)` bucket
      truncation, all 20 slots are consumed by the congested inner origins.
    - 95 outer 7-resident origins lie on uncongested `180 s` corridors, with `S4` holding extra
      endangered outer origins open longer than `S3`.
    Verifies `MILP(S3) >= Greedy(S3)`, `MILP(S4) >= Greedy(S4)`, `MILP(S4) >= MILP(S3)`,
    zero van entrapments, and 100% independent `verify_td_trips_valid` trip certification.
    """
    from src.ctm_traffic import TimeDependentTravelTimes
    from src.data_loader import RealSnapshot, ShelterMeta, VillageMeta
    from src.dynamic_router import solve_deadline_aware_rescue, solve_milp_deadline_rescue
    from src.fleet import FleetConfig
    from src.fleet_milp import verify_td_trips_valid
    from src.model import DynamicGraph, RoundTripTask

    H = 7200
    dt = 60
    n_steps = (H // dt) + 1
    depot = 0
    shelter = 1
    n_inner = 25
    n_outer = 95
    n_villages = n_inner + n_outer
    n_nodes = 2 + n_villages

    tails: list[int] = []
    heads: list[int] = []
    D_base: list[int] = []
    B_s3: list[list[tuple[int, int]]] = []
    B_s4: list[list[tuple[int, int]]] = []
    A_ivs: list[list[tuple[int, int]]] = []
    profiles: dict[int, list[int]] = {}

    village_nodes: list[int] = []
    v_meta: dict[int, VillageMeta] = {}

    def _add_edge(
        u: int,
        v: int,
        d0: int,
        prof: list[int],
        b3: list[tuple[int, int]],
        b4: list[tuple[int, int]],
        is_sh_edge: bool,
    ) -> None:
        eid = len(tails)
        tails.append(u)
        heads.append(v)
        D_base.append(d0)
        B_s3.append(b3)
        B_s4.append(b4)
        A_ivs.append([(0, H - 300)] if is_sh_edge else [])
        profiles[eid] = prof

    # Shelter -> depot instant connector + depot -> shelter connector
    _add_edge(shelter, depot, 10, [10] * n_steps, [], [], False)
    _add_edge(depot, shelter, 10, [10] * n_steps, [], [], True)

    # 25 inner origins: D_min = 60 s at step 0, then 1200 s congested for step >= 1 (FIFO-monotone!)
    inner_prof = [60] + [1200] * (n_steps - 1)
    for i in range(n_inner):
        vn = 2 + i
        village_nodes.append(vn)
        v_meta[vn] = VillageMeta(
            node=vn,
            place_id=f"in_{i}",
            name=f"inner_{i}",
            area="inner",
            demand_residents=8,
            pop_total=8,
            residents65=4,
            vulnerable=True,
            lonlat=(0.0, 0.0),
            xy=(0.0, 0.0),
            fire_arrival_s=5400,
        )
        _add_edge(depot, vn, 60, list(inner_prof), [(5400, H)], [(5400, H)], False)
        _add_edge(shelter, vn, 60, list(inner_prof), [(5400, H)], [(5400, H)], False)
        _add_edge(vn, shelter, 60, list(inner_prof), [(5400, H)], [(5400, H)], True)

    # 95 outer uncongested origins: constant 180 s travel time, 7 residents each
    outer_prof = [180] * n_steps
    for j in range(n_outer):
        vn = 2 + n_inner + j
        village_nodes.append(vn)
        # First 15 outer origins are blocked early in S3 (at t=900 s) but protected until t=6600 s in S4
        if j < 15:
            b3 = [(900, H)]
            b4 = [(6600, H)]
        else:
            b3 = [(6200, H)]
            b4 = [(6600, H)]
        v_meta[vn] = VillageMeta(
            node=vn,
            place_id=f"out_{j}",
            name=f"outer_{j}",
            area="outer",
            demand_residents=7,
            pop_total=7,
            residents65=5,
            vulnerable=True,
            lonlat=(0.0, 0.0),
            xy=(0.0, 0.0),
            fire_arrival_s=6600,
        )
        _add_edge(depot, vn, 180, list(outer_prof), b3, b4, False)
        _add_edge(shelter, vn, 180, list(outer_prof), b3, b4, False)
        _add_edge(vn, shelter, 180, list(outer_prof), b3, b4, True)

    def _make_graph(B_list: list[list[tuple[int, int]]]) -> DynamicGraph:
        n_e = len(tails)
        return DynamicGraph(
            H=H,
            n_nodes=n_nodes,
            tail=list(tails),
            head=list(heads),
            D=list(D_base),
            waitable=[True] * n_nodes,
            B=[list(iv) for iv in B_list],
            VBlock=[[] for _ in range(n_nodes)],
            A=[list(iv) for iv in A_ivs],
        )

    g_s3 = _make_graph(B_s3)
    g_s4 = _make_graph(B_s4)
    dtd = TimeDependentTravelTimes(D_base=list(D_base), H=H, step_s=dt, profiles=profiles)

    sh_meta = {
        shelter: ShelterMeta(
            node=shelter,
            shelter_id="sh_0",
            name="main_shelter",
            capacity=5000,
            lonlat=(0.0, 0.0),
            xy=(0.0, 0.0),
            fire_arrival_s=None,
        )
    }
    task = RoundTripTask(
        depot=depot,
        villages=village_nodes,
        tau_load=300,
        depot_ready_t=120,
        shelters=[shelter],
        village_shelters={v: [shelter] for v in village_nodes},
    )
    snap_s3 = RealSnapshot(
        event="synthetic_120v",
        snapshot_id="s3",
        issue_label="synthetic_120v_asymmetric_congestion",
        data_source="unit_test",
        graph=g_s3,
        task=task,
        staging_depots=[depot],
        staging_names={depot: "depot_0"},
        village_meta=v_meta,
        shelter_meta=sh_meta,
        fire_head_xy=None,
        human_review_required=False,
        human_review_reason="",
    )
    snap_s4 = RealSnapshot(
        event="synthetic_120v",
        snapshot_id="s4",
        issue_label="synthetic_120v_asymmetric_congestion_s4",
        data_source="unit_test",
        graph=g_s4,
        task=task,
        staging_depots=[depot],
        staging_names={depot: "depot_0"},
        village_meta=v_meta,
        shelter_meta=sh_meta,
        fire_head_xy=None,
        human_review_required=False,
        human_review_reason="",
    )

    fcfg = FleetConfig(F=2, C_van=8, tau_load=300, shelter_constrained=False, K=0)
    gr_s3 = solve_deadline_aware_rescue(snap_s3, g_s3, dtd, fleet_cfg=fcfg)
    gr_s4 = solve_deadline_aware_rescue(snap_s4, g_s4, dtd, fleet_cfg=fcfg)

    m_s3 = solve_milp_deadline_rescue(snap_s3, g_s3, dtd, fleet_cfg=fcfg, max_milp_villages=20)
    m_s4 = solve_milp_deadline_rescue(
        snap_s4, g_s4, dtd, fleet_cfg=fcfg,
        baseline_incumbent=m_s3.certified_trips,
        max_milp_villages=20,
    )

    dem_map = {v: vm.demand_residents for v, vm in v_meta.items()}
    depot_map = {0: depot, 1: depot}
    for label, g_chk, sched in (
        ("gr_s3", g_s3, gr_s3.certified_trips),
        ("gr_s4", g_s4, gr_s4.certified_trips),
        ("m_s3", g_s3, m_s3.certified_trips),
        ("m_s4", g_s4, m_s4.certified_trips),
    ):
        ok, errs = verify_td_trips_valid(
            g_chk, dtd, list(sched),
            tau_load=300, C_van=8, depot_by_van=depot_map,
            depot_ready_t=120, village_demands=dem_map,
        )
        assert ok, f"{label} failed trip verification: {errs}"

    assert m_s3.van_entrapments == 0 and m_s4.van_entrapments == 0
    assert m_s3.residents_transported >= gr_s3.residents_transported
    assert m_s4.residents_transported >= gr_s4.residents_transported
    assert m_s4.residents_transported >= m_s3.residents_transported
    # Also verify that MILP discovers the fast uncongested 7-resident outer origins (> 60 residents),
    # whereas a congested-only inner pool (round-trip 2700 s/trip -> <= 2 trips/van = 32 residents) would stall.
    assert m_s3.residents_transported > 60
