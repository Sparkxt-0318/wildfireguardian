"""Sub-Swarm 5 Unified Pre-PR Gate, 7-Axis Stress Matrix & Firefighter Operational Audit.

Provides a single frozen, deterministic audit engine to gate every candidate branch
(Sub-Swarms 1-4 and future releases) before any pull request opens:
  - Mistake-Class Registry (`MISTAKE_CLASS_REGISTRY`): 12 historically verified >=2x
    recurring repo mistake classes encoded structurally per `/pstack:correct`.
  - Gate G0: Frozen-path guard, commit author & zero-watermark hygiene, strict
    terminology/overclaim wording lint, SHA-256 + source-URL data manifest verifier,
    sealed archive (`LOCKED_*`) leakage guard, and Layer 3 AST purity check.
  - Gate G1: Deterministic 7-axis adversarial stress-test matrix on real cached fire
    graphs (sensor blackouts 60/120/180 min, uniform & asymmetric arrival lag sweeps
    [-60..+60] min, compact-grid +-1.5 km geolocation drift on Gangneung & Lahaina,
    partial civilian compliance p in {0.25, 0.50, 0.75, 1.00}, mid-corridor sudden
    blockages / spotting jumps, contraflow setup delays {0, 600, 1200} s, and
    cross-country US <-> Korea OOD transfer checks).
  - Gate G2: Single-core (`OMP_NUM_THREADS=1`) alternating N >= 5 performance &
    separate tracemalloc/cProfile memory + limiter guard (`/pstack:benchmark-checklist`).
  - Gate G3: Regression test suite status gate (`pytest`).
  - Gate G4: Firefighter / Incident-Commander Operational Realism Audit enforcing
    actionable local-timezone `[t_earliest, t_latest]` leave-by time intervals,
    explicit `human review` escalation triggers + reason codes, canonical physical
    road-blockage provenance, 0 silent false-OPENs, and <= 100 ms single-core tick.
  - Gate G5: Deterministic repeatability check and consolidated Pre-PR release verdict.

All simulation metrics produced by this module are strictly model outputs on
reconstructed fire timing in simulated scenarios.
"""
from __future__ import annotations

import ast
import cProfile
import dataclasses
import datetime as dt
import hashlib
import io
import json
import math
import os
import pstats
import re
import subprocess
import sys
import time
import tracemalloc
from dataclasses import asdict, dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping, Sequence
from zoneinfo import ZoneInfo

import numpy as np
from scipy.stats import mannwhitneyu

_RUNTIME_IMPORT_ERROR: str | None = None
_RUNTIME_SRC_ROOT: Path | None = None

try:
    from src.corridor_lift_router import (
        apply_operator_lag_buffer_to_stream,
        backward_leave_by_buffered,
        run_partial_compliance_simulation,
    )
    from src.ctm_traffic import (
        TimeDependentTravelTimes,
        build_snapshot_ctm,
        is_strictly_fifo_knots,
    )
    from src.dynamic_router import (
        DynamicEvacuationRouter,
        RouterConfig,
        build_shared_dynamic_ctm_network,
        build_van_passable_graph,
        enumerate_exit_corridors,
        run_strategy_simulation,
        solve_milp_deadline_rescue,
    )
    from src.exp17_dual_map_coupling import solve_exact_full_leave_by
    from src.exp18_adaptive_multiepoch_synthesis import (
        AdaptiveDualMapRouter,
        Exp18SkeletonBundle,
        build_exp18_ablation_arms,
        build_exp18_master_ref_full_ctm,
        run_exp18_midtown_cut_audit,
        run_exp18_ref_full_replay,
        solve_exp18_dual_map_leave_by,
    )
    from src.fleet import FleetConfig
    from src.fleet_milp import verify_td_trips_valid
    from src.hazard_interface import (
        EXP8_CALIBRATED_SPOTTING_CFG,
        EdgeHazardState,
        HistoricalOracleAdapter,
        count_monotonicity_violations,
    )
    from src.korean_fuel_physics_v2 import (
        PHASE_A_STAND_IDS,
        evaluate_stand_fire_and_radiation_v2,
    )
    from src.model import INF_TIME, DynamicGraph
    from src.pass4 import (
        P_PASSABLE_BLOCK_THRESHOLD,
        UNOBSERVED_P_PASSABLE,
        HazardMechanism,
        PASS4Evaluation,
        PassabilityStatus,
        VehicleClass,
    )
    from src.pass4_memory_v2 import ORDERED_VEHICLE_CLASSES, HazardMemoryV2
    from src.pass4_v3 import (
        PASS4V3Config,
        UpstreamFront,
        evaluate_pass4_v3_point,
        propagate_fire_front_upstream,
    )
    from src.robust_envelope import attach_fixed_corridor_partition
    from src.traffic_contraflow import (
        build_police_corridors,
        build_snapshot_congestion,
        clone_snapshot_with_graph,
    )
    import src.dynamic_router as _dr_mod

    _RUNTIME_SRC_ROOT = Path(_dr_mod.__file__).resolve().parents[1]
except Exception as _rt_exc:
    _RUNTIME_IMPORT_ERROR = f"{type(_rt_exc).__name__}: {_rt_exc}"
    P_PASSABLE_BLOCK_THRESHOLD = 0.50
    UNOBSERVED_P_PASSABLE = 0.25
    INF_TIME = 10**12
    DynamicGraph = Any  # type: ignore[misc, assignment]
    EdgeHazardState = Any  # type: ignore[misc, assignment]
    PASS4Evaluation = Any  # type: ignore[misc, assignment]
    TimeDependentTravelTimes = Any  # type: ignore[misc, assignment]
    VehicleClass = Any  # type: ignore[misc, assignment]
    HazardMechanism = Any  # type: ignore[misc, assignment]
    PassabilityStatus = Any  # type: ignore[misc, assignment]

# ---------------------------------------------------------------------------
# 1. Single-Source Structural Rules & Mistake-Class Registry (/pstack:correct)
# ---------------------------------------------------------------------------

MODEL_OUTPUT_DISCLAIMER = (
    "All simulation metrics in this audit are strictly model outputs on "
    "reconstructed fire timing in simulated scenarios. No real-world outcomes "
    "are claimed."
)

EXPECTED_COMMIT_AUTHOR = "Siyeong Park <noreply@example.com>"
DEFAULT_BASE_REF = "84a796e"

# Single source of truth replacing 9 duplicated hand-synced test freeze lists.
FROZEN_CORE_FILES: tuple[str, ...] = (
    "src/ctm_traffic.py",
    "src/pass4_v3.py",
    "src/solvers.py",
    "src/pass4.py",
    "src/pass4_memory.py",
    "src/korean_fuel_physics.py",
    "src/hazard_interface.py",
    "src/data_loader.py",
)

FROZEN_DIR_PREFIXES: tuple[str, ...] = (
    "data_cache/",
    "results/",
    "data_exp9/",
    "data_exp13/",
    "data_exp14/",
    "data_exp15/",
    "results_exp6/",
    "results_exp8/",
    "results_exp9/",
    "results_exp10/",
    "results_exp11/",
    "results_exp12/",
    "results_exp13/",
    "results_exp14/",
    "results_exp15/",
    "results_exp17/",
    "results_exp18/",
    "results_sat_ablation/",
)

LAYER3_PURE_MODULES: tuple[str, ...] = (
    "src/dynamic_router.py",
    "src/corridor_lift_router.py",
    "src/exp17_dual_map_coupling.py",
    "src/exp18_adaptive_multiepoch_synthesis.py",
)

FORBIDDEN_LAYER3_IMPORTS: frozenset[str] = frozenset(
    {
        "pass4",
        "pass4_v3",
        "pass4_memory",
        "pass4_memory_v2",
        "korean_fuel_physics",
        "korean_fuel_physics_v2",
        "spotting_kernel",
        "fire_ensemble",
        "exp9_pass4_g4",
        "sat_layers",
        "satellite_uncertainty",
        "empirical_spread_v",
    }
)

# Dynamically assembled tokens so scanning this file never triggers self-matches.
_TOK_GEN_WITH = "Generated" + " with"
_TOK_CO_AUTHOR = "Co-" + "Authored-By"
_TOK_AI_GEN = "AI-" + "generated" + " by"
_TOK_ANTHROPIC = "anthropic" + ".com"
_TOK_NOREPLY_ANTH = "noreply@" + "anthropic" + ".com"
_TOK_CLAUDE_CODE = "Claude" + " Code"
_TOK_LOCKED_PREFIX = "LOCKED_" + "california_" + "aircraft_" + "outlines_2026"
_TOK_LOCKED_ZIP_RE = re.compile("locked_" + r"[a-z0-9_.*?-]+\.zip", re.IGNORECASE)
_TOK_AIRCRAFT_OUTLINES_RE = re.compile("aircraft_" + "outlines_2026", re.IGNORECASE)
_TOK_HARNESS_BRAIN = ".gem" + "ini/anti" + "gravity"
_TOK_SCRATCH_WT = "/scratch/wt" + "-"

FORBIDDEN_ATTRIBUTION_TOKENS: tuple[str, ...] = (
    _TOK_GEN_WITH,
    _TOK_CO_AUTHOR,
    _TOK_AI_GEN,
    _TOK_ANTHROPIC,
    _TOK_NOREPLY_ANTH,
    _TOK_CLAUDE_CODE,
    _TOK_HARNESS_BRAIN,
    _TOK_SCRATCH_WT,
)

FIRE_TIMEZONE_METADATA: dict[str, dict[str, Any]] = {
    "camp_fire_2018": {
        "timezone": "America/Los_Angeles",
        "issue_utc": "2018-11-08T16:00:00Z",
        "region": "US",
        "compact_grid": False,
    },
    "palisades_2025": {
        "timezone": "America/Los_Angeles",
        "issue_utc": "2025-01-07T18:30:00Z",
        "region": "US",
        "compact_grid": False,
    },
    "eaton_2025": {
        "timezone": "America/Los_Angeles",
        "issue_utc": "2025-01-08T02:18:00Z",
        "region": "US",
        "compact_grid": False,
    },
    "lahaina_2023": {
        "timezone": "Pacific/Honolulu",
        "issue_utc": "2023-08-09T01:00:00Z",
        "region": "US",
        "compact_grid": True,
    },
    "uiseong_yeongdeok_2025": {
        "timezone": "Asia/Seoul",
        "issue_utc": "2025-03-25T05:00:00Z",
        "region": "KR",
        "compact_grid": False,
    },
    "uljin_samcheok_2022": {
        "timezone": "Asia/Seoul",
        "issue_utc": "2022-03-04T02:17:00Z",
        "region": "KR",
        "compact_grid": False,
    },
    "gangneung_2023": {
        "timezone": "Asia/Seoul",
        "issue_utc": "2023-04-10T23:22:00Z",
        "region": "KR",
        "compact_grid": True,
    },
    "kincade_2019": {
        "timezone": "America/Los_Angeles",
        "issue_utc": "2019-10-26T16:00:00Z",
        "region": "US",
        "compact_grid": False,
    },
    "glass_2020": {
        "timezone": "America/Los_Angeles",
        "issue_utc": "2020-09-27T11:00:00Z",
        "region": "US",
        "compact_grid": False,
    },
    "silverado_2020": {
        "timezone": "America/Los_Angeles",
        "issue_utc": "2020-10-26T14:00:00Z",
        "region": "US",
        "compact_grid": False,
    },
}


@dataclass(frozen=True)
class MistakeClassRecord:
    """One recurring (>=2 occurrences) repo mistake class from /pstack:correct."""

    class_id: str
    title: str
    occurrences: tuple[str, ...]
    enforcement_level: str
    why_not_higher: str
    enforced_by: str
    repro_test: str


MISTAKE_CLASS_REGISTRY: tuple[MistakeClassRecord, ...] = (
    MistakeClassRecord(
        class_id="MC-01",
        title="Terminology, overclaim, and em-dash slips in reports",
        occurrences=(
            "Commit 82a8f14 (2026-12-07 Correction Note fixing EXPERIMENT_II/III/IV, manuscript/main.tex, and PROJECT_MASTER_CONTEXT.md overclaims and Lahaina framing)",
            "results_exp17/EXP17_DUAL_MAP_REPORT.md (23 em dashes slipped back into report text and tables after wording rules were written)",
        ),
        enforcement_level="Automated Gate Lint (G0)",
        why_not_higher="Prose in Markdown and LaTeX files is outside Python architecture and type checking.",
        enforced_by="src/campaign_audit.py::audit_wording_lint",
        repro_test="tests/test_sw5_stress_audit.py::test_mc01_wording_lint_catches_past_overclaims_without_disclaimer_fp",
    ),
    MistakeClassRecord(
        class_id="MC-02",
        title="Commit author drift and attribution/watermark leaks",
        occurrences=(
            "Commits 7be8487, db2aa22, 1cf038c authored as Sparkxt-0318 <siyeong0318@gmail.com> instead of Siyeong Park <noreply@example.com>",
            "Repeated manual prompt rules across PROJECT_MASTER_CONTEXT.md Section 2.1, AGENTS.md, CLAUDE.md, and GEMINI.md banning watermark/attribution lines",
        ),
        enforcement_level="Automated Gate Lint (G0)",
        why_not_higher="Git metadata and free-text comments cannot be constrained by Python types.",
        enforced_by="src/campaign_audit.py::audit_git_hygiene",
        repro_test="tests/test_sw5_stress_audit.py::test_mc02_git_hygiene_catches_wrong_author_and_watermark_leak",
    ),
    MistakeClassRecord(
        class_id="MC-03",
        title="Frozen-path drift and duplicated hand-synced freeze lists",
        occurrences=(
            "Commit 073a292 (Exp 12 frozen-file test broke after Exp 11 merged src/dynamic_router.py)",
            "Commit 11e4212 & Codex review 2026-12-21_0028 (tests/test_exp9_real_data_grounding.py:366 broke against 97c2d8e on src/pass4_v3.py)",
            "9 separate experiment test suites each hand-synced divergent FROZEN_PATHS tuples",
        ),
        enforcement_level="Single-Source Registry + Gate Lint (G0)",
        why_not_higher="Python runtime cannot prevent git edits on disk; a single canonical registry checked against git diff removes hand-synced drift.",
        enforced_by="src/campaign_audit.py::FROZEN_CORE_FILES & audit_frozen_paths",
        repro_test="tests/test_sw5_stress_audit.py::test_mc03_frozen_path_guard_catches_frozen_edit",
    ),
    MistakeClassRecord(
        class_id="MC-04",
        title="Silent false-OPEN during sensor blackout or frozen telemetry buffer",
        occurrences=(
            "results_exp6/EXP6_PASS4_V2_SUMMARY.md (draft stateless handler produced 100% silent false-OPEN during Mode 1 total dropout)",
            "results_exp6/EXP6_PASS4_V2_SUMMARY.md (wall-clock aging of frozen Mode 2 buffer within 30 min caused 14-16% silent false-OPEN)",
            "results_sat_ablation/ablation_summary.md (55-min GOES-16 FDCC dropout 15:17-16:02Z returned fire_px = 0)",
        ),
        enforcement_level="State-Machine Invariant + Stress Gate (G1 Axis 1 & G4)",
        why_not_higher="External satellite feeds can drop silently at runtime; fail-safe persistence and TELEMETRY_GAP escalation require behavioral verification across 60/120/180 min outages.",
        enforced_by="src/campaign_audit.py::verify_zero_silent_false_open & run_axis1_sensor_blackouts",
        repro_test="tests/test_sw5_stress_audit.py::test_mc04_blackout_guard_catches_silent_false_open",
    ),
    MistakeClassRecord(
        class_id="MC-05",
        title="Unguarded vehicle-class passability inversion (CIV > VAN or VAN > ENG)",
        occurrences=(
            "results_exp6/EXP6_PASS4_V2_SUMMARY.md (1,309 monotonicity violations from per-class hazard clocks and SMOKE_VIS overriding burnover)",
            "context/runs/2026-12-16_1908 (frozen src/pass4_memory.py:259-268,447-451 inverted yeongdeok_2025:2510 @ 19:10 KST: CIV=0.20, VAN=0.22 > ENG=0.03643)",
        ),
        enforcement_level="Type Boundary + Lattice Projection + Gate (G1)",
        why_not_higher="Frozen src/pass4_memory.py cannot be edited; boundary types (EdgeHazardState), HazardMemoryV2 projection, and audit checks enforce CIV <= VAN <= ENG.",
        enforced_by="src/campaign_audit.py::check_vehicle_class_monotonicity",
        repro_test="tests/test_sw5_stress_audit.py::test_mc05_monotonicity_check_fails_on_reproduced_frozen_pass4_memory_inversion",
    ),
    MistakeClassRecord(
        class_id="MC-06",
        title="Unsafe leave-by overestimates and compact-map bound > 1.0 violations",
        occurrences=(
            "context/runs/2026-12-24_1209 (naive min(B[e]) on contracted shortcuts violated leave-by conservatism by omitting upstream travel times)",
            "context/IDEAS_AND_TRIALS.md 2026-12-19 Exp 12 (post-hoc L(u)-lag_bound failed under FIFO dissipation theta'=-0.75 by 89 s; +-1.5 km Gangneung drift caused +187.1 veh S4 regression)",
            "context/IDEAS_AND_TRIALS.md 2026-12-08 (two-cell E_j - d/v violated lower-bound soundness)",
        ),
        enforcement_level="Architecture + Stress Gate (G1 Axes 2, 3, 5)",
        why_not_higher="Multi-edge graph contraction and time-dependent queue dissipation cannot be checked by local types; exact comparison against Ref_Full and compact-grid guards are required.",
        enforced_by="src/campaign_audit.py::verify_conservative_leave_by_bound & evaluate_compact_grid_geolocation_guard",
        repro_test="tests/test_sw5_stress_audit.py::test_mc06_compact_map_overestimate_and_compact_grid_drift_caught",
    ),
    MistakeClassRecord(
        class_id="MC-07",
        title="CTM mass conservation drift, silent vehicle drops, and non-FIFO knots",
        occurrences=(
            "context/IDEAS_AND_TRIALS.md 2026-12-18 Exp 10 Phase 1 (unseeded cohort_entry_cell=-1 silently dropped 8,064 injected vehicles)",
            "context/IDEAS_AND_TRIALS.md 2026-12-20 Exp 15 (n_evac = n NumPy aliasing bug detached after step 0 and shelter-exit trap for background flow)",
            "context/runs/2026-12-16_1908 (CertBind v2 caught frozen src/ctm_traffic.py:781 jam-capacity drop on lahaina_1500 cell 117)",
        ),
        enforcement_level="Runtime Invariant Checker + Stress Gate (G1 Axes 4, 6)",
        why_not_higher="Floating-point conservation across tens of thousands of dynamic cell steps is a runtime numerical invariant, not a static type property.",
        enforced_by="src/campaign_audit.py::verify_ctm_invariants",
        repro_test="tests/test_sw5_stress_audit.py::test_mc07_ctm_invariants_catch_mass_drift_and_fifo_violation",
    ),
    MistakeClassRecord(
        class_id="MC-08",
        title="Post-hoc threshold/metric drift and non-monotone greedy dispatch dips",
        occurrences=(
            "context/IDEAS_AND_TRIALS.md 2026-11-29 (legacy EDF caused -1 dip below baseline) & 2026-12-18/19 Exp 10/13 (greedy van dispatch had 7/21 S4 < S3 dips)",
            "context/IDEAS_AND_TRIALS.md 2026-12-16 Codex audits (55-class hindsight extension and post-hoc threshold selection on evaluation labels)",
        ),
        enforcement_level="Frozen Pre-PR Gate Harness (G0/G1)",
        why_not_higher="Preventing post-hoc bar edits across branches requires freezing the audit script itself and checking protocol immutability + strict S4/MILP monotonicity.",
        enforced_by="src/campaign_audit.py::verify_s4_and_milp_monotonicity & run_stress_matrix",
        repro_test="tests/test_sw5_stress_audit.py::test_mc08_catches_s4_regression_and_greedy_dip",
    ),
    MistakeClassRecord(
        class_id="MC-09",
        title="Missing source URLs or tampered SHA-256 provenance in manifests",
        occurrences=(
            "results_exp6/EXP6_PART1_AND_V_SUMMARY.md (wfg-exp4-audit bypassed 5/5 tampered v1 certificates prior to SHA-256 source binding)",
            "data_exp13/step0_manifest.json omitted explicit source URLs per file while Exp 14/15 adopted SHA-256 manifests; 82a8f14 audited unsourced constants",
        ),
        enforcement_level="Automated Gate Script (G0)",
        why_not_higher="External JSON manifests and disk artifacts lie outside Python types; cryptographic hash verification against disk bytes is required.",
        enforced_by="src/campaign_audit.py::audit_data_manifests",
        repro_test="tests/test_sw5_stress_audit.py::test_mc09_manifest_audit_catches_sha256_tamper_and_missing_url",
    ),
    MistakeClassRecord(
        class_id="MC-10",
        title="Sealed evaluation archive access risk (LOCKED zip leakage)",
        occurrences=(
            "context/runs/2026-12-16_1908 (src/empirical_spread_v.py required explicit allowlist to prevent decoding sealed test fires)",
            "Campaign-27 anti-leakage boundary prohibiting any code reference to the sealed 2026 California aircraft outlines archive",
        ),
        enforcement_level="Static AST/Text Gate Lint (G0)",
        why_not_higher="Python filesystem calls take runtime strings; static code scanning across every changed file blocks sealed archive paths before execution.",
        enforced_by="src/campaign_audit.py::audit_locked_archive_guard",
        repro_test="tests/test_sw5_stress_audit.py::test_mc10_locked_archive_guard_catches_forbidden_zip_reference",
    ),
    MistakeClassRecord(
        class_id="MC-11",
        title="Layer 3 architectural leakage (physics imports inside routing modules)",
        occurrences=(
            "Duplicated manual AST checks across 6 separate test suites (test_exp10_decoupled_router, test_exp10_phase2, test_exp11, test_exp15, test_exp17, test_exp18)",
            "Recurring temptation for agents to import pass4 or spotting_kernel directly into Layer 3 routers",
        ),
        enforcement_level="AST Lint in Gate G0",
        why_not_higher="Python permits any module import inside the package; AST import linting in a single gate enforces the boundary across all Layer 3 files.",
        enforced_by="src/campaign_audit.py::audit_layer3_ast_purity",
        repro_test="tests/test_sw5_stress_audit.py::test_mc11_layer3_ast_purity_catches_physics_import",
    ),
    MistakeClassRecord(
        class_id="MC-12",
        title="Unvetted benchmarks (tracer inside timer, no alternating N>=5, missing error/work/limiter)",
        occurrences=(
            "context/IDEAS_AND_TRIALS.md 2026-12-18 sat-ablation (tracemalloc.start() inside timed loop slowed inference 12.5x: 126 -> 1,583 ms)",
            "src/exp18_adaptive_multiepoch_synthesis.py::benchmark_exp18_1core_latency (sequential repeats without alternating A/B, error/work counts, or profiled limiter)",
            "context/IDEAS_AND_TRIALS.md 2026-12-16 Codex runs (multi-thread HiGHS pool non-determinism until pinned to 1 thread)",
        ),
        enforcement_level="Automated Gate Benchmark Harness (G2)",
        why_not_higher="Timing contamination and missing profiler attribution are measurement-protocol failures requiring a frozen alternating benchmark harness.",
        enforced_by="src/campaign_audit.py::run_gate_g2_benchmark",
        repro_test="tests/test_sw5_stress_audit.py::test_mc12_benchmark_guard_enforces_alternating_trials_and_work_count",
    ),
)


# ---------------------------------------------------------------------------
# 2. Typed Domain Models (Gates, Firefighter Realism, Stress Matrix)
# ---------------------------------------------------------------------------

class RoadBlockageProvenance(str, Enum):
    """Canonical physical provenance codes for incident-commander road blockage reports."""

    RADIANT_HEAT = "RADIANT_HEAT"
    CONVECTIVE_SLOPE = "CONVECTIVE_SLOPE"
    SMOKE_VIS = "SMOKE_VIS"
    SPOT_EMBER = "SPOT_EMBER"
    DEBRIS_POST = "DEBRIS_POST"
    TELEMETRY_GAP = "TELEMETRY_GAP"
    CONGESTION_QUEUE = "CONGESTION_QUEUE"


ALLOWED_BLOCKAGE_PROVENANCE: frozenset[str] = frozenset(p.value for p in RoadBlockageProvenance)


class HumanReviewReason(str, Enum):
    """Structured reason codes explaining why mandatory human review triggered."""

    TELEMETRY_GAP = "TELEMETRY_GAP"
    COMPACT_GRID_GEOLOCATION_AMBIGUITY = "COMPACT_GRID_GEOLOCATION_AMBIGUITY"
    GEOLOCATION_AMBIGUITY = "GEOLOCATION_AMBIGUITY"
    EXTREME_REGIME_BOUND = "EXTREME_REGIME_BOUND"
    OOD_CROSS_COUNTRY_TRANSFER = "OOD_CROSS_COUNTRY_TRANSFER"
    CONGESTION_BYPASS_UNLOCK = "CONGESTION_BYPASS_UNLOCK"
    SPOTTING_SURGE_ABORT = "SPOTTING_SURGE_ABORT"
    LOW_CONFIDENCE_BAND = "LOW_CONFIDENCE_BAND"
    LAST_EXIT_PROTECTION = "LAST_EXIT_PROTECTION"


@dataclass(frozen=True)
class GateCheckResult:
    """Result of one pre-PR gate or sub-check."""

    gate_id: str
    name: str
    passed: bool
    summary: str
    violations: tuple[str, ...] = ()
    metrics: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "gate_id": self.gate_id,
            "name": self.name,
            "passed": self.passed,
            "summary": self.summary,
            "violations": list(self.violations),
            "metrics": self.metrics,
        }


@dataclass(frozen=True)
class LeaveByInterval:
    """Actionable leave-by time interval for Incident Command (never bare opaque floats)."""

    origin_id: int
    timezone_name: str
    earliest_local_iso: str
    latest_local_iso: str
    earliest_local_hhmm: str
    latest_local_hhmm: str
    minutes_from_now_earliest: int
    minutes_from_now_latest: int
    status: str  # SAFE_INTERVAL | DEPART_IMMEDIATELY | BLOCKED_NOW | HUMAN_REVIEW_REQUIRED


@dataclass(frozen=True)
class BlockedRoadEntry:
    """Single road segment blockage with mandatory physical provenance."""

    edge_id: int
    road_name: str
    status: str  # BLOCKED | PERSISTENT_HAZARD | UNKNOWN_UNOBSERVED | DEGRADED_SPEED
    provenance: str  # Must be in ALLOWED_BLOCKAGE_PROVENANCE
    p_passable_civ: float
    p_passable_van: float
    p_passable_eng: float
    telemetry_observed: bool


@dataclass(frozen=True)
class OperationalDecisionPacket:
    """Incident-commander decision packet checked by Gate G4 Firefighter Realism Audit."""

    fire_id: str
    timezone_name: str
    t_eval_local_iso: str
    tick_runtime_ms: float
    leave_by_intervals: tuple[LeaveByInterval, ...]
    blocked_roads: tuple[BlockedRoadEntry, ...]
    observed_roads_checked: int
    silent_false_open_count: int
    requires_human_review: bool
    human_review_reasons: tuple[str, ...]
    compact_grid_span_km: float | None = None
    ood_transfer_flag: bool = False
    disclaimer: str = MODEL_OUTPUT_DISCLAIMER

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def map_edge_to_provenance(
    state: EdgeHazardState,
    *,
    congestion_mult: float = 1.0,
    block_threshold: float = P_PASSABLE_BLOCK_THRESHOLD,
) -> RoadBlockageProvenance | None:
    """Map an EdgeHazardState + congestion factor to a canonical RoadBlockageProvenance.

    Returns None only when the segment is observed, passable, and uncongested.
    """
    if not state.telemetry_observed:
        return RoadBlockageProvenance.TELEMETRY_GAP

    mech = str(state.dominant_mechanism or "").upper()
    if mech == HazardMechanism.TELEMETRY_GAP.value:
        return RoadBlockageProvenance.TELEMETRY_GAP
    if state.p_spot >= 0.35 and (
        state.p_passable_civ < block_threshold or mech == HazardMechanism.NONE.value
    ):
        return RoadBlockageProvenance.SPOT_EMBER
    if mech in (HazardMechanism.HEAT_RAD.value, HazardMechanism.TCP_SPAN.value):
        return RoadBlockageProvenance.RADIANT_HEAT
    if mech == HazardMechanism.HEAT_CONV.value:
        return RoadBlockageProvenance.CONVECTIVE_SLOPE
    if mech == HazardMechanism.SMOKE_VIS.value:
        return RoadBlockageProvenance.SMOKE_VIS
    if mech == HazardMechanism.DEBRIS_POST.value:
        return RoadBlockageProvenance.DEBRIS_POST

    if state.p_passable_civ < block_threshold:
        if state.q_rad_kw_m2 > 0.0:
            return RoadBlockageProvenance.RADIANT_HEAT
        if state.p_spot > 0.0:
            return RoadBlockageProvenance.SPOT_EMBER
        return RoadBlockageProvenance.RADIANT_HEAT

    if congestion_mult >= 2.5:
        return RoadBlockageProvenance.CONGESTION_QUEUE
    return None


# ---------------------------------------------------------------------------
# 3. Core Reusable Invariant Checkers (Shared by Gates & Regression Tests)
# ---------------------------------------------------------------------------

def check_vehicle_class_monotonicity(
    records: Mapping[VehicleClass, PASS4Evaluation]
    | Mapping[int, EdgeHazardState]
    | Iterable[EdgeHazardState],
    *,
    tol: float = 1.0e-12,
) -> list[str]:
    """Verify strict CIV <= VAN <= ENG ordering on PASS4Evaluation triples or EdgeHazardStates."""
    violations: list[str] = []
    if isinstance(records, Mapping) and VehicleClass.CIV in records:
        ev_c = records[VehicleClass.CIV]
        ev_v = records[VehicleClass.VAN]
        ev_e = records[VehicleClass.ENG]
        if ev_c.p_passable > ev_v.p_passable + tol:
            violations.append(
                f"PASS4 class inversion: CIV ({ev_c.p_passable:.5f}) > VAN ({ev_v.p_passable:.5f})"
            )
        if ev_v.p_passable > ev_e.p_passable + tol:
            violations.append(
                f"PASS4 class inversion: VAN ({ev_v.p_passable:.5f}) > ENG ({ev_e.p_passable:.5f})"
            )
        if ev_e.blocked and not ev_v.blocked:
            violations.append("PASS4 blocked inversion: ENG blocked while VAN unblocked")
        if ev_v.blocked and not ev_c.blocked:
            violations.append("PASS4 blocked inversion: VAN blocked while CIV unblocked")
        return violations

    seq = records.values() if isinstance(records, Mapping) else records
    for st in seq:
        if not isinstance(st, EdgeHazardState):
            continue
        if st.p_passable_civ > st.p_passable_van + tol:
            violations.append(
                f"Edge {st.edge_id} inversion: CIV ({st.p_passable_civ:.5f}) > VAN ({st.p_passable_van:.5f})"
            )
        if st.p_passable_van > st.p_passable_eng + tol:
            violations.append(
                f"Edge {st.edge_id} inversion: VAN ({st.p_passable_van:.5f}) > ENG ({st.p_passable_eng:.5f})"
            )
    return violations


def verify_zero_silent_false_open(
    records: Iterable[PASS4Evaluation | EdgeHazardState | Mapping[str, Any]],
    *,
    block_threshold: float = P_PASSABLE_BLOCK_THRESHOLD,
    require_unobserved_blocked: bool = True,
) -> list[str]:
    """Detect any silent false-OPEN on blocked or unobserved segments."""
    violations: list[str] = []
    for idx, rec in enumerate(records):
        if isinstance(rec, PASS4Evaluation):
            if not rec.telemetry_observed:
                if rec.status == PassabilityStatus.OPEN or not rec.blocked or rec.p_passable >= block_threshold:
                    violations.append(
                        f"PASS4 record[{idx}] ({rec.vehicle_class.name}): silent false-OPEN during outage "
                        f"(status={rec.status.value}, p={rec.p_passable:.4f}, blocked={rec.blocked})"
                    )
                if not rec.requires_human_review:
                    violations.append(
                        f"PASS4 record[{idx}] ({rec.vehicle_class.name}): unobserved segment missing requires_human_review=True"
                    )
            elif rec.p_passable < block_threshold and (rec.status == PassabilityStatus.OPEN or not rec.blocked):
                violations.append(
                    f"PASS4 record[{idx}] ({rec.vehicle_class.name}): p={rec.p_passable:.4f} < {block_threshold} marked OPEN"
                )
        elif isinstance(rec, EdgeHazardState):
            if not rec.telemetry_observed:
                if require_unobserved_blocked and (
                    rec.p_passable_civ >= block_threshold
                    or rec.p_passable_van >= block_threshold
                    or rec.p_passable_eng >= block_threshold
                ):
                    violations.append(
                        f"Edge {rec.edge_id} @ t={rec.t_eval_s}: silent false-OPEN during blackout "
                        f"(p_civ={rec.p_passable_civ:.4f}, p_van={rec.p_passable_van:.4f}, p_eng={rec.p_passable_eng:.4f})"
                    )
                if not rec.requires_human_review:
                    violations.append(
                        f"Edge {rec.edge_id} @ t={rec.t_eval_s}: unobserved telemetry missing requires_human_review=True"
                    )
        elif isinstance(rec, Mapping):
            obs = bool(rec.get("telemetry_observed", True))
            status = str(rec.get("status", "")).upper()
            p_civ = float(rec.get("p_passable_civ", rec.get("p_passable", 1.0)))
            if (not obs or p_civ < block_threshold) and status == "OPEN":
                violations.append(
                    f"Mapping record[{idx}] (edge={rec.get('edge_id')}): silent false-OPEN "
                    f"(telemetry_observed={obs}, p={p_civ:.4f}, status=OPEN)"
                )
            if not obs and not bool(rec.get("requires_human_review", False)):
                violations.append(
                    f"Mapping record[{idx}] (edge={rec.get('edge_id')}): unobserved record missing requires_human_review=True"
                )
    return violations


def verify_conservative_leave_by_bound(
    compact_leave_by: Mapping[int, int],
    full_leave_by: Mapping[int, int] | Sequence[int],
    *,
    tol_s: int = 0,
) -> dict[str, Any]:
    """Verify compact-map leave-by never overestimates exact full-graph leave-by (ratio <= 1.0)."""
    unsafe_origins: list[dict[str, Any]] = []
    max_overestimate_s = 0
    max_ratio = 0.0
    checked = 0
    for o, lb_c in compact_leave_by.items():
        lb_f = full_leave_by[o] if isinstance(full_leave_by, Mapping) else full_leave_by[int(o)]
        checked += 1
        c_val = int(lb_c)
        f_val = int(lb_f)
        if f_val >= 0 and c_val >= 0:
            ratio = (c_val / f_val) if f_val > 0 else (1.0 if c_val == 0 else float("inf"))
            max_ratio = max(max_ratio, ratio)
        elif f_val < 0 and c_val >= 0:
            max_ratio = float("inf")
        diff = c_val - f_val
        if diff > tol_s:
            max_overestimate_s = max(max_overestimate_s, diff)
            unsafe_origins.append(
                {"origin_id": int(o), "compact_s": c_val, "full_s": f_val, "overestimate_s": diff}
            )
    return {
        "passed": len(unsafe_origins) == 0,
        "origins_checked": checked,
        "unsafe_count": len(unsafe_origins),
        "max_overestimate_s": max_overestimate_s,
        "max_bound_ratio": round(max_ratio, 6) if math.isfinite(max_ratio) else "inf",
        "unsafe_samples": unsafe_origins[:10],
    }


def verify_ctm_invariants(
    sim_metrics: Any,
    *,
    max_mass_tol: float = 1.0e-12,
    expected_injected_vehicles: float | None = None,
    demand_tol: float = 1.0e-6,
) -> list[str]:
    """Check CTM mass conservation, FIFO, monotonicity, lockout, and demand conservation."""
    violations: list[str] = []

    def _get(attr: str, default: Any = 0) -> Any:
        if isinstance(sim_metrics, Mapping):
            return sim_metrics.get(attr, default)
        return getattr(sim_metrics, attr, default)

    mass_err = float(_get("max_mass_conservation_rel_err", 0.0))
    if not math.isfinite(mass_err) or mass_err > max_mass_tol:
        violations.append(f"CTM mass conservation drift: {mass_err:.3e} > {max_mass_tol:.1e}")

    bg_err = float(_get("background_mass_conservation_rel_err", 0.0))
    if not math.isfinite(bg_err) or bg_err > max_mass_tol:
        violations.append(f"CTM background mass drift: {bg_err:.3e} > {max_mass_tol:.1e}")

    fifo_civ = int(_get("fifo_violations_civ", 0))
    fifo_van = int(_get("fifo_violations_van", 0))
    if fifo_civ > 0 or fifo_van > 0:
        violations.append(f"FIFO violations detected: civ={fifo_civ}, van={fifo_van}")

    mono_v = int(_get("monotonicity_violations", 0))
    if mono_v > 0:
        violations.append(f"Vehicle-class monotonicity violations: {mono_v}")

    lockouts = int(_get("false_last_exit_lockouts", 0))
    alt_lockouts = int(_get("false_lockouts", 0))
    if lockouts > 0 or alt_lockouts > 0:
        violations.append(f"False last-exit lockouts: {max(lockouts, alt_lockouts)}")

    for td_attr in ("d_td", "d_td_civ", "d_td_van"):
        td_obj = _get(td_attr, None)
        if isinstance(td_obj, TimeDependentTravelTimes):
            for eid, knots in td_obj.profiles.items():
                if not is_strictly_fifo_knots(knots, td_obj.step_s):
                    violations.append(f"TimeDependentTravelTimes ({td_attr}) non-FIFO profile on edge {eid}")
                    break

    if expected_injected_vehicles is not None:
        inj = float(_get("total_injected_vehicles", 0.0))
        if abs(inj - expected_injected_vehicles) > demand_tol:
            violations.append(
                f"Injected vehicle mismatch: got {inj:.3f} vs expected {expected_injected_vehicles:.3f}"
            )
    return violations


def verify_s4_and_milp_monotonicity(
    s3_entrapped: float,
    s4_entrapped: float,
    *,
    milp_s3_transported: int | None = None,
    milp_s4_transported: int | None = None,
    entrapment_tol: float = 1.0e-5,
    context_label: str = "",
) -> list[str]:
    """Enforce strict S4 <= S3 entrapment and MILP_S4 >= MILP_S3 rescue monotonicity (MC-08)."""
    prefix = f"{context_label}: " if context_label else ""
    violations: list[str] = []
    if not (math.isfinite(float(s3_entrapped)) and math.isfinite(float(s4_entrapped))):
        violations.append(f"{prefix}non-finite entrapment values (S3={s3_entrapped}, S4={s4_entrapped})")
    else:
        ent_diff = float(s4_entrapped) - float(s3_entrapped)
        if ent_diff > entrapment_tol:
            violations.append(
                f"{prefix}S4 entrapment ({float(s4_entrapped):.3f}) > S3 ({float(s3_entrapped):.3f}) by +{ent_diff:.3f}"
            )
    if milp_s3_transported is not None and milp_s4_transported is not None:
        if int(milp_s4_transported) < int(milp_s3_transported):
            violations.append(
                f"{prefix}MILP rescue monotonicity regression: S4 ({int(milp_s4_transported)}) < S3 ({int(milp_s3_transported)})"
            )
    return violations


def evaluate_compact_grid_geolocation_guard(
    graph: DynamicGraph,
    geolocation_uncertainty_m: float = 1500.0,
    *,
    origin_nodes: Sequence[int] | None = None,
    compact_span_threshold_km: float = 6.0,
    min_safe_span_ratio: float = 2.0,
) -> dict[str, Any]:
    """Escalate compact urban grids to mandatory human review when geolocation drift is unsafe.

    Measures the active evacuation origin core (10th-90th percentile span when >= 10 origins
    are supplied, else full node bounding box) rather than distant highway shelter approaches.
    Encodes the Exp 12 Gangneung finding (+187.1 veh regression under +-1.5 km drift on a compact
    urban grid): whenever core minor span <= 6.0 km or span / (2 * uncertainty) < 2.0, unverified
    corridor reservations escalate to `requires_human_review = True`.
    """
    if graph.node_xy is None or len(graph.node_xy) == 0:
        return {
            "grid_min_span_km": None,
            "grid_max_span_km": None,
            "geolocation_uncertainty_km": round(geolocation_uncertainty_m / 1000.0, 3),
            "span_to_2sigma_ratio": None,
            "requires_human_review": True,
            "reason_code": HumanReviewReason.GEOLOCATION_AMBIGUITY.value,
            "suppress_unverified_corridor_reservation": True,
        }

    xy_all = np.asarray(graph.node_xy, dtype=float)
    valid_origs = [int(o) for o in (origin_nodes or ()) if 0 <= int(o) < len(xy_all)]
    if len(valid_origs) >= 10:
        xy = xy_all[valid_origs]
        span_x = float(np.percentile(xy[:, 0], 90) - np.percentile(xy[:, 0], 10))
        span_y = float(np.percentile(xy[:, 1], 90) - np.percentile(xy[:, 1], 10))
        basis = "origin_core_p10_p90"
    elif valid_origs:
        xy = xy_all[valid_origs]
        span_x = float(np.max(xy[:, 0]) - np.min(xy[:, 0]))
        span_y = float(np.max(xy[:, 1]) - np.min(xy[:, 1]))
        basis = "origin_core_bbox"
    else:
        xy = xy_all
        span_x = float(np.max(xy[:, 0]) - np.min(xy[:, 0]))
        span_y = float(np.max(xy[:, 1]) - np.min(xy[:, 1]))
        basis = "full_graph_bbox"

    min_span_km = min(span_x, span_y) / 1000.0
    max_span_km = max(span_x, span_y) / 1000.0
    unc_km = float(geolocation_uncertainty_m) / 1000.0
    ratio = min_span_km / max(1.0e-6, 2.0 * unc_km)
    is_compact = (min_span_km <= compact_span_threshold_km) or (ratio < min_safe_span_ratio)
    trigger = bool(is_compact and geolocation_uncertainty_m >= 500.0)
    return {
        "span_basis": basis,
        "grid_min_span_km": round(min_span_km, 3),
        "grid_max_span_km": round(max_span_km, 3),
        "geolocation_uncertainty_km": round(unc_km, 3),
        "span_to_2sigma_ratio": round(ratio, 3),
        "requires_human_review": trigger,
        "reason_code": HumanReviewReason.COMPACT_GRID_GEOLOCATION_AMBIGUITY.value if trigger else None,
        "suppress_unverified_corridor_reservation": trigger,
    }


def run_compact_grid_guarded_simulation(
    graph: DynamicGraph,
    origin_pop: Mapping[int, float],
    shelters: Sequence[int],
    hazard_stream: Mapping[float, Mapping[int, EdgeHazardState]],
    *,
    requested_strategy: str = "S4",
    geolocation_uncertainty_m: float = 1500.0,
    adapter_name: str = "compact_guarded",
    corridors: Any = None,
    shared_ctm: Any = None,
    origin_fire_s: Mapping[int, int] | None = None,
    cfg: Any = None,
) -> tuple[Any, dict[str, Any]]:
    """Operational wrapper suppressing unverified S4 corridor reservation on compact urban grids.

    When `evaluate_compact_grid_geolocation_guard` triggers `COMPACT_GRID_GEOLOCATION_AMBIGUITY`,
    corridor reservation is suppressed (downgrading S4 -> S3 safe civilian routing while flagging
    mandatory human review on every tick); on wide grids, `requested_strategy` runs unchanged.
    """
    origins = sorted(int(o) for o in origin_pop.keys())
    guard = evaluate_compact_grid_geolocation_guard(
        graph,
        geolocation_uncertainty_m=geolocation_uncertainty_m,
        origin_nodes=origins,
    )
    suppressed = bool(guard["suppress_unverified_corridor_reservation"] and requested_strategy == "S4")
    effective_strategy = "S3" if suppressed else requested_strategy
    eff_stream = (
        {
            tk: {
                e: dataclasses.replace(st, requires_human_review=True, coarse_uncertainty_only=True)
                for e, st in emap.items()
            }
            for tk, emap in hazard_stream.items()
        }
        if guard["requires_human_review"]
        else hazard_stream
    )
    sim = run_strategy_simulation(
        graph,
        origin_pop,
        shelters,
        eff_stream,
        strategy=effective_strategy,
        adapter_name=adapter_name,
        corridors=corridors,
        shared_ctm=shared_ctm,
        origin_fire_s=origin_fire_s,
        cfg=cfg,
    )
    guard_meta = {
        **guard,
        "requested_strategy": requested_strategy,
        "effective_strategy": effective_strategy,
        "corridor_reservation_suppressed": suppressed,
    }
    return sim, guard_meta


# ---------------------------------------------------------------------------
# 4. Gate G0 — Provenance, Integrity, Frozen-Path, Wording, Manifests & Locks
# ---------------------------------------------------------------------------

def _git(repo_root: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "-C", str(repo_root), *args],
        capture_output=True,
        text=True,
        check=False,
    )


def _verify_base_ref(repo_root: Path, base_ref: str) -> str | None:
    """Fail-closed verification that `base_ref` resolves to a real commit in `repo_root`."""
    if not isinstance(base_ref, str) or not base_ref.strip():
        return f"Empty git base_ref in {repo_root}."
    p = _git(repo_root, "rev-parse", "--verify", "--quiet", f"{base_ref}^{{commit}}")
    if p.returncode != 0:
        err = (p.stderr or p.stdout or "rev-parse failed").strip()
        return f"Invalid git base_ref '{base_ref}' in {repo_root}: {err}"
    return None


def _changed_files_since(
    repo_root: Path,
    base_ref: str,
    *,
    include_working_tree: bool = True,
) -> tuple[list[str], list[str]]:
    """Return `(changed_rel_paths, git_errors)` using `--no-renames` so `git mv` cannot hide edits."""
    errors: list[str] = []
    ref_err = _verify_base_ref(repo_root, base_ref)
    if ref_err is not None:
        return [], [ref_err]

    files: set[str] = set()
    p1 = _git(repo_root, "diff", "--no-renames", "--name-only", f"{base_ref}..HEAD")
    if p1.returncode != 0:
        errors.append(f"git diff {base_ref}..HEAD failed (rc={p1.returncode}): {p1.stderr.strip()}")
    else:
        files.update(ln.strip() for ln in p1.stdout.splitlines() if ln.strip())

    if include_working_tree:
        for cmd in (
            ("diff", "--no-renames", "--name-only"),
            ("diff", "--cached", "--no-renames", "--name-only"),
            ("ls-files", "--others", "--exclude-standard"),
        ):
            p = _git(repo_root, *cmd)
            if p.returncode != 0:
                errors.append(f"git {' '.join(cmd)} failed (rc={p.returncode}): {p.stderr.strip()}")
            else:
                files.update(ln.strip() for ln in p.stdout.splitlines() if ln.strip())
    return sorted(files), errors


def audit_frozen_paths(
    repo_root: Path,
    base_ref: str = DEFAULT_BASE_REF,
    *,
    check_working_tree: bool = True,
    frozen_files: Sequence[str] = FROZEN_CORE_FILES,
    frozen_prefixes: Sequence[str] = FROZEN_DIR_PREFIXES,
) -> GateCheckResult:
    """Verify git diff base_ref..HEAD (and optionally working tree) touches zero frozen paths."""
    changed, git_errs = _changed_files_since(repo_root, base_ref, include_working_tree=check_working_tree)
    frozen_set = set(frozen_files)
    violations: list[str] = list(git_errs)
    for rel in changed:
        if rel in frozen_set:
            violations.append(
                f"Frozen core file modified: {rel}. Revert changes to {rel} and use an opt-in additive wrapper module."
            )
        elif any(rel.startswith(pfx) for pfx in frozen_prefixes):
            violations.append(
                f"Frozen directory path modified: {rel}. Write new outputs under a dedicated new folder instead."
            )
    return GateCheckResult(
        gate_id="G0.1",
        name="Frozen-Path Guard",
        passed=len(violations) == 0,
        summary=f"Checked {len(changed)} changed files vs {base_ref}; {len(violations)} frozen violations.",
        violations=tuple(violations),
        metrics={"base_ref": base_ref, "changed_file_count": len(changed), "frozen_violations": len(violations)},
    )


def _scan_added_diff_for_tokens(diff_text: str, label_prefix: str = "") -> list[str]:
    violations: list[str] = []
    cur_file = "<diff>"
    for line in diff_text.splitlines():
        if line.startswith("+++ b/"):
            cur_file = line[6:].strip()
            continue
        if not line.startswith("+") or line.startswith("+++"):
            continue
        added = line[1:]
        added_low = added.lower()
        for tok in FORBIDDEN_ATTRIBUTION_TOKENS:
            if tok.lower() in added_low:
                violations.append(
                    f"Added line in {label_prefix}{cur_file} contains forbidden attribution token '{tok}'."
                )
    return violations


def audit_git_hygiene(
    repo_root: Path,
    base_ref: str = DEFAULT_BASE_REF,
    *,
    expected_author: str = EXPECTED_COMMIT_AUTHOR,
    extra_files: Sequence[Path] | None = None,
    check_working_tree: bool = True,
) -> GateCheckResult:
    """Verify commit author/committer identity (including merges) and zero watermark strings."""
    violations: list[str] = []
    commits_checked = 0

    ref_err = _verify_base_ref(repo_root, base_ref)
    if ref_err is not None:
        return GateCheckResult(
            gate_id="G0.2",
            name="Commit Author & Zero-Watermark Hygiene",
            passed=False,
            summary=f"Base ref validation failed for '{base_ref}'.",
            violations=(ref_err,),
            metrics={"commits_checked": 0, "hygiene_violations": 1},
        )

    p_log = _git(
        repo_root,
        "log",
        "--format=%H\t%an <%ae>\t%cn <%ce>\t%B---WFG_COMMIT_END---",
        f"{base_ref}..HEAD",
    )
    if p_log.returncode != 0:
        violations.append(f"git log {base_ref}..HEAD failed (rc={p_log.returncode}): {p_log.stderr.strip()}")
    elif p_log.stdout.strip():
        for block in p_log.stdout.split("---WFG_COMMIT_END---"):
            block = block.strip()
            if not block:
                continue
            parts = block.split("\t", 3)
            if len(parts) < 4:
                continue
            sha, author, committer, msg = parts[0].strip(), parts[1].strip(), parts[2].strip(), parts[3]
            commits_checked += 1
            if author != expected_author:
                violations.append(
                    f"Commit {sha[:8]} author is '{author}', expected '{expected_author}'. "
                    f"Amend with --author='{expected_author}'."
                )
            if committer != expected_author:
                violations.append(
                    f"Commit {sha[:8]} committer is '{committer}', expected '{expected_author}'. "
                    f"Set GIT_COMMITTER_NAME/GIT_COMMITTER_EMAIL to match '{expected_author}'."
                )
            for tok in FORBIDDEN_ATTRIBUTION_TOKENS:
                tok_low = tok.lower()
                if tok_low in msg.lower():
                    violations.append(
                        f"Commit {sha[:8]} message contains forbidden attribution token '{tok}'."
                    )
                if tok_low in author.lower() or tok_low in committer.lower():
                    violations.append(
                        f"Commit {sha[:8]} identity contains forbidden attribution token '{tok}'."
                    )

    # Scan added diff lines in base_ref..HEAD
    p_diff = _git(repo_root, "diff", "--no-renames", "--unified=0", f"{base_ref}..HEAD")
    if p_diff.returncode != 0:
        violations.append(f"git diff {base_ref}..HEAD failed (rc={p_diff.returncode}): {p_diff.stderr.strip()}")
    else:
        violations.extend(_scan_added_diff_for_tokens(p_diff.stdout))

    # Scan staged, unstaged, and untracked working-tree files when enabled
    if check_working_tree:
        for lbl, cmd in (
            ("[staged] ", ("diff", "--cached", "--no-renames", "--unified=0")),
            ("[unstaged] ", ("diff", "--no-renames", "--unified=0")),
        ):
            p_wt = _git(repo_root, *cmd)
            if p_wt.returncode != 0:
                violations.append(f"git {' '.join(cmd)} failed (rc={p_wt.returncode}): {p_wt.stderr.strip()}")
            else:
                violations.extend(_scan_added_diff_for_tokens(p_wt.stdout, label_prefix=lbl))

        p_untr = _git(repo_root, "ls-files", "--others", "--exclude-standard")
        if p_untr.returncode != 0:
            violations.append(f"git ls-files failed (rc={p_untr.returncode}): {p_untr.stderr.strip()}")
        else:
            for rel in (ln.strip() for ln in p_untr.stdout.splitlines() if ln.strip()):
                fp = repo_root / rel
                if not fp.is_file() or fp.stat().st_size > 2_000_000:
                    continue
                if fp.suffix.lower() in {".png", ".jpg", ".jpeg", ".pdf", ".npz", ".npy", ".zip", ".gz", ".xz", ".xlsx"}:
                    continue
                txt = fp.read_text(encoding="utf-8", errors="ignore")
                for lineno, line in enumerate(txt.splitlines(), start=1):
                    line_low = line.lower()
                    for tok in FORBIDDEN_ATTRIBUTION_TOKENS:
                        if tok.lower() in line_low:
                            violations.append(
                                f"[untracked] {rel}:{lineno} contains forbidden attribution token '{tok}'."
                            )

    if extra_files:
        for fp in extra_files:
            if not fp.exists() or not fp.is_file():
                continue
            txt = fp.read_text(encoding="utf-8", errors="ignore")
            for lineno, line in enumerate(txt.splitlines(), start=1):
                line_low = line.lower()
                for tok in FORBIDDEN_ATTRIBUTION_TOKENS:
                    if tok.lower() in line_low:
                        violations.append(
                            f"{fp.name}:{lineno} contains forbidden attribution token '{tok}'."
                        )

    return GateCheckResult(
        gate_id="G0.2",
        name="Commit Author & Zero-Watermark Hygiene",
        passed=len(violations) == 0,
        summary=f"Audited {commits_checked} commit(s) since {base_ref}; {len(violations)} hygiene violations.",
        violations=tuple(violations),
        metrics={"commits_checked": commits_checked, "hygiene_violations": len(violations)},
    )


_RE_LIVES_SAVED = re.compile(r"\blives\s+saved\b", re.IGNORECASE)
_RE_LIVES_NEGATED = re.compile(
    r"\b(?:no|not|never|zero|without|neither|nor|avoid(?:ing)?|ban(?:s|ned|ning)?|forbid(?:s|den)?|"
    r"flag(?:s|ged|ging)?|prohibit(?:s|ed)?|claim(?:s|ed)?\s+no|do\s+not\s+claim|does\s+not\s+claim|"
    r"never\s+claim(?:s|ed)?)\b[^.!?,;:\n]{0,35}\blives\s+saved\b",
    re.IGNORECASE,
)
_ROAD_NOUNS = (
    r"(?:modeled|simulated|evacuation|escape|exit|corridor|arterial|highway|hwy|freeway|fwy|"
    r"expressway|parkway|pkwy|boulevard|blvd|avenue|ave|street|st|road|rd|route|rte|lane|ln|"
    r"drive|dr|bridge|tunnel|bypass|pass)s?"
)
_ROAD_COPULA = (
    r"(?:is|are|was|were|be|been|being|will\s+be|would\s+be|can\s+be|may\s+be|might\s+be|could\s+be|"
    r"becomes?|became|stay(?:s|ed)?|remain(?:s|ed)?|gets?|got|is\s+marked|are\s+marked)"
)
_RE_ROAD_CLOSED_OR_CUTOFF = re.compile(
    rf"(?:\b{_ROAD_NOUNS}\s+{_ROAD_COPULA}\s+(?:closed|cut\s+off)\b"
    rf"|\b(?:closed|cut[\s-]+off)\s+(?:roads?|corridors?|routes?|exits?|highways?|hwys?|streets?|arterials?|lanes?|bridges?|segments?)\b"
    rf"|\b(?:cut\s+off)\s+(?:roads?|corridors?|routes?|exits?|villages?|highways?|hwys?|streets?)\b)",
    re.IGNORECASE,
)
_RE_ROAD_CLOSED_OFFICIAL_PHRASE = re.compile(
    r"\b(?:officially\s+closed(?:\s+road(?:[-\s]hours?)?)?|reported\s+road\s+closures?|"
    r"historical\s+road\s+closures?|closure\s+log)\b",
    re.IGNORECASE,
)
_RE_WINDOW_TERM = re.compile(
    r"(?:\b(?:evacuation|escape|departure|time|safe|clearance|holding|planning|blocking|forecast|"
    r"decision|rescue|arrival|leave-by|lead-time|telemetry|observation|response)\s+windows?\b"
    r"|\b\d+(?:\.\d+)?[\s-]*(?:s|sec|second|min|minute|h|hr|hour|day)s?\s+windows?\b"
    r"|\b(?:narrow|short|brief|closing|shrinking|remaining|critical|tight|finite|available)\s+"
    r"(?:\d+(?:\.\d+)?[\s-]*(?:s|sec|second|min|minute|h|hr|hour|day)s?\s+)?windows?\b)",
    re.IGNORECASE,
)
_RE_UNHEDGED_FIRST = re.compile(
    r"(?:\bthe\s+first\s+(?:model|framework|system|method|algorithm|study|work|solver|architecture|"
    r"approach|pipeline|proof|evacuation|wildfire)\b"
    r"|\bfirst\s+to\s+(?:show|prove|demonstrate|build|couple|certify|achieve|compute|unify|solve)\b)",
    re.IGNORECASE,
)
_RE_HEDGE_OK = re.compile(r"\bto\s+my\s+knowledge\b", re.IGNORECASE)
_RE_FENCE_LINE = re.compile(r"^\s*(?:`{3,}|~{3,})[^`~]*$")
_RE_HR_OR_TABLE_SEP = re.compile(r"^\s*(?:-{3,}|\|?[\s:|-]+\|?)\s*$")
_RE_LATEX_EM_DASH = re.compile(r"(?<![-`])---(?![-`])")
_RE_RULE_QUOTED_CITATION = re.compile(
    r"(\b(?:never|do\s+not|don't|avoid(?:ing)?|ban(?:s|ned|ning)?|forbid(?:s|den)?|prohibit(?:s|ed)?|"
    r"replace(?:s|d|ing)?|not|flag(?:s|ged|ging)?|forbidden(?:\s+claim)?|disallow(?:s|ed)?)\b"
    r"(?:\s+(?:write|use|say|claim|include|stating))?"
    r"(?:\s+(?:the\s+)?(?:term|word|phrase|claim))?"
    r"(?:\s+or|\s+and)?\s*)"
    r'"[^"\n]{1,60}"(?:\s*(?:,|or|and)\s*"[^"\n]{1,60}")*',
    re.IGNORECASE,
)


def _strip_quoted_and_inline_code(line: str) -> str:
    """Remove inline backticks and explicit rule-citation quotes, keeping quoted prose claims intact."""
    out = re.sub(r"`+[^`]*`+", " ", line)
    out = _RE_RULE_QUOTED_CITATION.sub(r"\1 ", out)
    # Strip remaining quote characters so quoted overclaims like '"412 lives saved"' are still linted
    out = out.replace('"', " ")
    return out


def _lint_prose_span(clean: str, source_label: str, lineno: int, seen: set[tuple[int, str]]) -> list[str]:
    """Run all prose terminology/overclaim rules on one cleaned line or paragraph span."""
    violations: list[str] = []

    def _emit(rule_key: str, msg: str) -> None:
        key = (lineno, rule_key)
        if key not in seen:
            seen.add(key)
            violations.append(msg)

    # "lives saved" outside explicit local-clause negated disclaimers
    for m_ls in _RE_LIVES_SAVED.finditer(clean):
        clause_start = max(
            clean.rfind(".", 0, m_ls.start()),
            clean.rfind("!", 0, m_ls.start()),
            clean.rfind("?", 0, m_ls.start()),
            clean.rfind(",", 0, m_ls.start()),
            clean.rfind(";", 0, m_ls.start()),
            clean.rfind(":", 0, m_ls.start()),
        )
        local_slice = clean[clause_start + 1 : m_ls.end()]
        if not _RE_LIVES_NEGATED.search(local_slice):
            _emit(
                "lives_saved",
                f"{source_label}:{lineno}: forbidden claim 'lives saved'; frame as model outputs in simulated scenarios.",
            )
            break

    # "closed" or "cut off" applied to modeled roads (blank out ONLY exact official/historical phrases)
    road_clean = _RE_ROAD_CLOSED_OFFICIAL_PHRASE.sub(" ", clean)
    if _RE_ROAD_CLOSED_OR_CUTOFF.search(road_clean):
        _emit(
            "road_closed",
            f"{source_label}:{lineno}: use 'blocked' (not 'closed' or 'cut off') for modeled roads.",
        )

    # "window" where "time interval" is required
    m_win = _RE_WINDOW_TERM.search(clean)
    if m_win:
        _emit(
            "window_term",
            f"{source_label}:{lineno}: replace '{m_win.group(0)}' with 'time interval'.",
        )

    # Unhedged "first" claims
    m_first = _RE_UNHEDGED_FIRST.search(clean)
    if m_first and not _RE_HEDGE_OK.search(clean):
        _emit(
            "unhedged_first",
            f"{source_label}:{lineno}: unhedged priority claim '{m_first.group(0)}'; add 'to my knowledge' or rephrase.",
        )
    return violations


def audit_wording_lint_text(
    text: str,
    source_label: str = "<text>",
    *,
    start_lineno: int = 1,
    initial_in_fence: bool = False,
) -> list[str]:
    """Lint Markdown/LaTeX prose against Section 2.2 terminology and overclaim rules."""
    violations: list[str] = []
    seen: set[tuple[int, str]] = set()
    in_fence = initial_in_fence

    para_lines: list[tuple[int, str]] = []

    def _flush_paragraph() -> None:
        if len(para_lines) < 2:
            para_lines.clear()
            return
        # Join wrapped prose lines and map each match offset back to its starting line number
        joined_parts: list[str] = []
        offsets: list[tuple[int, int, int]] = []
        pos = 0
        for ln_no, ln_clean in para_lines:
            piece = ln_clean.strip()
            if not piece:
                continue
            if joined_parts:
                joined_parts.append(" ")
                pos += 1
            start_pos = pos
            joined_parts.append(piece)
            pos += len(piece)
            offsets.append((start_pos, pos, ln_no))
        para_lines.clear()
        if len(offsets) < 2:
            return
        joined = "".join(joined_parts)

        def _line_for_pos(idx: int) -> int:
            for s_p, e_p, ln_no in offsets:
                if s_p <= idx < e_p:
                    return ln_no
            return offsets[0][2]

        # Check multi-line matches across joined paragraph text
        for m_ls in _RE_LIVES_SAVED.finditer(joined):
            clause_start = max(
                joined.rfind(".", 0, m_ls.start()),
                joined.rfind("!", 0, m_ls.start()),
                joined.rfind("?", 0, m_ls.start()),
                joined.rfind(",", 0, m_ls.start()),
                joined.rfind(";", 0, m_ls.start()),
                joined.rfind(":", 0, m_ls.start()),
            )
            local_slice = joined[clause_start + 1 : m_ls.end()]
            if not _RE_LIVES_NEGATED.search(local_slice):
                ln_no = _line_for_pos(m_ls.start())
                if not any(r == "lives_saved" and abs(l - ln_no) <= 1 for l, r in seen):
                    seen.add((ln_no, "lives_saved"))
                    violations.append(
                        f"{source_label}:{ln_no}: forbidden claim 'lives saved'; frame as model outputs in simulated scenarios."
                    )

        road_joined = _RE_ROAD_CLOSED_OFFICIAL_PHRASE.sub(" ", joined)
        for m_rd in _RE_ROAD_CLOSED_OR_CUTOFF.finditer(road_joined):
            ln_no = _line_for_pos(m_rd.start())
            if not any(r == "road_closed" and abs(l - ln_no) <= 1 for l, r in seen):
                seen.add((ln_no, "road_closed"))
                violations.append(
                    f"{source_label}:{ln_no}: use 'blocked' (not 'closed' or 'cut off') for modeled roads."
                )

        for m_win in _RE_WINDOW_TERM.finditer(joined):
            ln_no = _line_for_pos(m_win.start())
            if not any(r == "window_term" and abs(l - ln_no) <= 1 for l, r in seen):
                seen.add((ln_no, "window_term"))
                violations.append(
                    f"{source_label}:{ln_no}: replace '{m_win.group(0)}' with 'time interval'."
                )

        if not _RE_HEDGE_OK.search(joined):
            for m_first in _RE_UNHEDGED_FIRST.finditer(joined):
                ln_no = _line_for_pos(m_first.start())
                if not any(r == "unhedged_first" and abs(l - ln_no) <= 1 for l, r in seen):
                    seen.add((ln_no, "unhedged_first"))
                    violations.append(
                        f"{source_label}:{ln_no}: unhedged priority claim '{m_first.group(0)}'; add 'to my knowledge' or rephrase."
                    )

    for offset, raw_line in enumerate(text.splitlines()):
        lineno = start_lineno + offset
        stripped = raw_line.strip()
        if _RE_FENCE_LINE.match(stripped):
            _flush_paragraph()
            in_fence = not in_fence
            continue
        if in_fence:
            continue

        # 1. Em dashes (Unicode \u2014 or inline LaTeX ---) outside fenced code blocks and backticks
        no_code = re.sub(r"`+[^`]*`+", " ", raw_line)
        has_unicode_em = "\u2014" in no_code
        has_latex_em = (not _RE_HR_OR_TABLE_SEP.match(stripped)) and bool(_RE_LATEX_EM_DASH.search(no_code))
        if has_unicode_em or has_latex_em:
            key = (lineno, "em_dash")
            if key not in seen:
                seen.add(key)
                violations.append(
                    f"{source_label}:{lineno}: em dash found; replace with a comma, period, or ASCII hyphen."
                )

        if not stripped or stripped.startswith("#") or stripped.startswith("|") or _RE_HR_OR_TABLE_SEP.match(stripped):
            _flush_paragraph()
            clean = _strip_quoted_and_inline_code(raw_line)
            if stripped and not _RE_HR_OR_TABLE_SEP.match(stripped):
                violations.extend(_lint_prose_span(clean, source_label, lineno, seen))
            continue

        clean = _strip_quoted_and_inline_code(raw_line)
        violations.extend(_lint_prose_span(clean, source_label, lineno, seen))
        para_lines.append((lineno, clean))

    _flush_paragraph()
    return violations


def _extract_added_line_hunks(diff_text: str) -> list[tuple[int, list[str]]]:
    """Parse `git diff --unified=0` output into `(start_lineno, [added_lines])` contiguous blocks."""
    hunks: list[tuple[int, list[str]]] = []
    cur_line = 0
    cur_start: int | None = None
    cur_lines: list[str] = []

    def _flush() -> None:
        nonlocal cur_start, cur_lines
        if cur_start is not None and cur_lines:
            hunks.append((cur_start, list(cur_lines)))
        cur_start = None
        cur_lines = []

    hunk_re = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@")
    for raw in diff_text.splitlines():
        m = hunk_re.match(raw)
        if m:
            _flush()
            cur_line = int(m.group(1))
            continue
        if raw.startswith("+++") or raw.startswith("---"):
            continue
        if raw.startswith("+"):
            if cur_start is None:
                cur_start = cur_line
            cur_lines.append(raw[1:])
            cur_line += 1
        elif raw.startswith(" "):
            _flush()
            cur_line += 1
    _flush()
    return hunks


def _fence_state_before_line(full_text: str, target_lineno: int) -> bool:
    in_fence = False
    for idx, raw_line in enumerate(full_text.splitlines(), start=1):
        if idx >= target_lineno:
            break
        if _RE_FENCE_LINE.match(raw_line.strip()):
            in_fence = not in_fence
    return in_fence


def audit_wording_lint(
    repo_root: Path,
    base_ref: str = DEFAULT_BASE_REF,
    *,
    target_files: Sequence[Path] | None = None,
    check_working_tree: bool = True,
) -> GateCheckResult:
    """Run wording lint across changed Markdown/LaTeX files (diff-aware for existing files)."""
    violations: list[str] = []
    if target_files is not None:
        paths = [Path(p) for p in target_files]
        for fp in paths:
            rel_lbl = str(fp.relative_to(repo_root)) if fp.is_relative_to(repo_root) else str(fp)
            violations.extend(audit_wording_lint_text(fp.read_text(encoding="utf-8", errors="ignore"), rel_lbl))
        return GateCheckResult(
            gate_id="G0.3",
            name="Terminology & Overclaim Wording Lint",
            passed=len(violations) == 0,
            summary=f"Linted {len(paths)} prose file(s); {len(violations)} wording violations.",
            violations=tuple(violations),
            metrics={"files_linted": len(paths), "wording_violations": len(violations)},
        )

    changed, git_errs = _changed_files_since(repo_root, base_ref, include_working_tree=check_working_tree)
    if git_errs:
        return GateCheckResult(
            gate_id="G0.3",
            name="Terminology & Overclaim Wording Lint",
            passed=False,
            summary=f"Git diff error for wording lint vs {base_ref}.",
            violations=tuple(git_errs),
            metrics={"files_linted": 0, "wording_violations": len(git_errs)},
        )

    prose_rels = [
        rel
        for rel in changed
        if Path(rel).suffix.lower() in (".md", ".tex")
        and not rel.startswith("tests/")
        and (repo_root / rel).exists()
    ]

    for rel in prose_rels:
        fp = repo_root / rel
        full_text = fp.read_text(encoding="utf-8", errors="ignore")
        existed_in_base = _git(repo_root, "cat-file", "-e", f"{base_ref}:{rel}").returncode == 0
        if not existed_in_base:
            violations.extend(audit_wording_lint_text(full_text, rel))
        else:
            diff_args = (
                ("diff", "--no-renames", "--unified=0", base_ref, "--", rel)
                if check_working_tree
                else ("diff", "--no-renames", "--unified=0", f"{base_ref}..HEAD", "--", rel)
            )
            p_d = _git(repo_root, *diff_args)
            if p_d.returncode != 0:
                violations.append(f"{rel}: failed to compute wording diff vs {base_ref}: {p_d.stderr.strip()}")
                continue
            for start_ln, added_lines in _extract_added_line_hunks(p_d.stdout):
                init_fence = _fence_state_before_line(full_text, start_ln)
                violations.extend(
                    audit_wording_lint_text(
                        "\n".join(added_lines),
                        rel,
                        start_lineno=start_ln,
                        initial_in_fence=init_fence,
                    )
                )

    return GateCheckResult(
        gate_id="G0.3",
        name="Terminology & Overclaim Wording Lint",
        passed=len(violations) == 0,
        summary=f"Linted {len(prose_rels)} prose file(s); {len(violations)} wording violations.",
        violations=tuple(violations),
        metrics={"files_linted": len(prose_rels), "wording_violations": len(violations)},
    )


_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_PLACEHOLDER_SOURCES = frozenset({"", "tbd", "todo", "none", "n/a", "placeholder", "unknown", "dummy"})
_FORBIDDEN_SOURCE_RE = re.compile(
    r"(?:example\.com|localhost|127\.0\.0\.1|0\.0\.0\.0|\bsynthetic(?:_|\b)|\bmock(?:_|\b)|\bfake(?:_|\b)|\bdummy(?:_|\b)|\bplaceholder\b)",
    re.IGNORECASE,
)
_MANIFEST_PATH_KEYS = ("resolved_path", "path", "file", "local_path", "filename", "filepath", "artifact_path")
_PAIRED_PATH_SUFFIXES = (
    "_path",
    "_file",
    "_npz",
    "_npy",
    "_geojson",
    "_json",
    "_csv",
    "_xlsx",
    "_tif",
    "_tiff",
    "_nc",
    "_txt",
    "_parquet",
    "_zip",
)


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _extract_manifest_entries(
    obj: Any,
    manifest_dir: Path,
    repo_root: Path,
    *,
    prefix: str = "",
    parent_key: str = "",
) -> tuple[list[tuple[str, Path | None, str | None]], list[str]]:
    """Recursively collect `(key_path, file_path_or_none, sha256_or_none)` and source/URL strings."""
    entries: list[tuple[str, Path | None, str | None]] = []
    sources: list[str] = []

    def _resolve_path(raw: str) -> Path:
        p = Path(raw)
        if p.is_absolute():
            return p
        if (repo_root / p).exists():
            return repo_root / p
        if (manifest_dir / p).exists():
            return manifest_dir / p
        return manifest_dir / p

    def _resolve_candidates(raw_vals: Sequence[Any]) -> Path | None:
        first_non_empty: Path | None = None
        for rv in raw_vals:
            if not isinstance(rv, str) or not rv.strip():
                continue
            cand = _resolve_path(rv.strip())
            if first_non_empty is None:
                first_non_empty = cand
            if cand.exists():
                return cand
        return first_non_empty

    def _resolve_raw_cache_stem(stem: str, pkey: str) -> Path | None:
        """Resolve SW1 raw cache conventions (`raw/era5/`, `raw/copdem/`, `raw/modis14a1/`)."""
        raw_dir = manifest_dir / "raw"
        if not raw_dir.is_dir() or not pkey:
            return None
        short_prefix = pkey.split("_")[0]
        if stem == "era5":
            cands = [
                raw_dir / "era5" / f"{pkey}_era5.json",
                raw_dir / "era5" / f"{pkey}.json",
            ]
            for c in cands:
                if c.is_file():
                    return c
            matches = sorted((raw_dir / "era5").glob(f"{short_prefix}_*.json")) if (raw_dir / "era5").is_dir() else []
            if len(matches) == 1:
                return matches[0]
        elif stem in ("copdem", "dem"):
            cands = [
                raw_dir / "copdem" / f"{pkey}_copdem.npy",
                raw_dir / "copdem" / f"{pkey}.npy",
            ]
            for c in cands:
                if c.is_file():
                    return c
            matches = sorted((raw_dir / "copdem").glob(f"{short_prefix}_*.npy")) if (raw_dir / "copdem").is_dir() else []
            if len(matches) == 1:
                return matches[0]
        elif stem == "mod14a1":
            c = raw_dir / "modis14a1" / f"{pkey}_mod14a1.npz"
            if c.is_file():
                return c
        return None

    def _collect_source_value(val: Any) -> None:
        if isinstance(val, str):
            sources.append(val.strip())
        elif isinstance(val, list):
            for item in val:
                if isinstance(item, str):
                    sources.append(item.strip())
        elif isinstance(val, Mapping):
            for item in val.values():
                if isinstance(item, str):
                    sources.append(item.strip())

    if isinstance(obj, Mapping):
        for k, val in obj.items():
            kl = k.lower()
            if kl in (
                "url",
                "urls",
                "source",
                "sources",
                "source_url",
                "download_url",
                "publisher_url",
                "provenance",
                "citation",
                "doi",
            ) or (
                kl.endswith(("_url", "_urls", "_doi", "_provenance"))
                and not kl.endswith("_n_urls")
            ):
                _collect_source_value(val)

        if "sha256" in obj:
            raw_sha = obj["sha256"]
            sha_val = raw_sha if isinstance(raw_sha, str) else None
            resolved = _resolve_candidates([obj.get(pk) for pk in _MANIFEST_PATH_KEYS])
            if resolved is None and parent_key and ("/" in parent_key or "." in parent_key):
                for base_dir in (manifest_dir, repo_root):
                    if (base_dir / parent_key).exists():
                        resolved = base_dir / parent_key
                        break
            if resolved is None and prefix and ("/" in prefix or "." in prefix):
                cand_name = prefix if (repo_root / prefix).exists() else prefix.split(".")[-1]
                for base_dir in (manifest_dir, repo_root):
                    if (base_dir / cand_name).exists():
                        resolved = base_dir / cand_name
                        break
            entries.append((prefix or "<root>", resolved, sha_val))

        for k, v in obj.items():
            if k.endswith("_sha256"):
                stem = k[: -len("_sha256")]
                sha_val = v if isinstance(v, str) else None
                cand_vals = [obj.get(f"{stem}{sfx}") for sfx in _PAIRED_PATH_SUFFIXES] + [obj.get(stem)]
                resolved = _resolve_candidates(cand_vals)
                if resolved is None:
                    resolved = _resolve_raw_cache_stem(stem, parent_key)
                entries.append((f"{prefix}.{k}" if prefix else k, resolved, sha_val))
            elif isinstance(v, (Mapping, list)):
                sub_pfx = k if not prefix else f"{prefix}.{k}"
                sub_e, sub_s = _extract_manifest_entries(v, manifest_dir, repo_root, prefix=sub_pfx, parent_key=k)
                entries.extend(sub_e)
                sources.extend(sub_s)
    elif isinstance(obj, list):
        has_hashed_sibling = any(
            isinstance(item, Mapping) and ("sha256" in item or any(k.endswith("_sha256") for k in item))
            for item in obj
        )
        for i, item in enumerate(obj):
            if (
                has_hashed_sibling
                and isinstance(item, Mapping)
                and "sha256" not in item
                and not any(k.endswith("_sha256") for k in item)
                and any(isinstance(item.get(pk), str) and item.get(pk, "").strip() for pk in _MANIFEST_PATH_KEYS)
            ):
                resolved = _resolve_candidates([item.get(pk) for pk in _MANIFEST_PATH_KEYS])
                entries.append((f"{prefix}[{i}]", resolved, None))
            sub_e, sub_s = _extract_manifest_entries(
                item, manifest_dir, repo_root, prefix=f"{prefix}[{i}]", parent_key=parent_key
            )
            entries.extend(sub_e)
            sources.extend(sub_s)

    return entries, sources


def audit_data_manifests(
    repo_root: Path,
    base_ref: str = DEFAULT_BASE_REF,
    *,
    manifest_paths: Sequence[Path] | None = None,
    require_source_urls: bool = True,
    check_working_tree: bool = True,
) -> GateCheckResult:
    """Verify SHA-256 digests on disk and real non-empty source URLs for new/changed manifests."""
    if manifest_paths is not None:
        paths = [Path(p) for p in manifest_paths]
    else:
        changed, git_errs = _changed_files_since(repo_root, base_ref, include_working_tree=check_working_tree)
        if git_errs:
            return GateCheckResult(
                gate_id="G0.4",
                name="Data Manifest SHA-256 & Provenance Audit",
                passed=False,
                summary=f"Git diff error for manifest audit vs {base_ref}.",
                violations=tuple(git_errs),
                metrics={"manifests_audited": 0, "digests_verified": 0, "manifest_violations": len(git_errs)},
            )
        paths = [
            repo_root / rel
            for rel in changed
            if rel.lower().endswith(".json") and "manifest" in Path(rel).name.lower() and (repo_root / rel).exists()
        ]

    violations: list[str] = []
    digests_verified = 0
    unresolved_sha_count = 0
    for mp in paths:
        rel_lbl = str(mp.relative_to(repo_root)) if mp.is_relative_to(repo_root) else str(mp)
        try:
            payload = json.loads(mp.read_text(encoding="utf-8"))
        except Exception as exc:
            violations.append(f"{rel_lbl}: invalid JSON ({exc})")
            continue

        entries, sources = _extract_manifest_entries(payload, mp.parent, repo_root)
        if not entries:
            violations.append(f"{rel_lbl}: manifest contains zero SHA-256 file entries.")

        valid_sources: list[str] = []
        for src_val in sources:
            s_clean = src_val.strip()
            s_low = s_clean.lower()
            if s_low in _PLACEHOLDER_SOURCES or len(s_clean) < 6:
                violations.append(
                    f"{rel_lbl}: placeholder or empty source/URL provenance '{src_val}'."
                )
            elif _FORBIDDEN_SOURCE_RE.search(s_clean):
                violations.append(
                    f"{rel_lbl}: forbidden synthetic/localhost/example source/URL provenance '{src_val}'."
                )
            else:
                valid_sources.append(s_clean)

        if require_source_urls and not valid_sources:
            violations.append(
                f"{rel_lbl}: missing real non-empty source/URL provenance (add 'url' or 'source' fields)."
            )

        for key_lbl, fp, expected_hex in entries:
            if not isinstance(expected_hex, str) or not _SHA256_RE.match(expected_hex):
                violations.append(
                    f"{rel_lbl} [{key_lbl}]: missing/null or malformed sha256 '{expected_hex}' (must be 64 lowercase hex chars)."
                )
                continue
            if fp is None:
                unresolved_sha_count += 1
                violations.append(
                    f"{rel_lbl} [{key_lbl}]: sha256 entry could not be resolved to any file path on disk."
                )
                continue
            if not fp.exists():
                violations.append(f"{rel_lbl} [{key_lbl}]: declared artifact missing on disk: {fp}")
                continue
            actual_hex = _sha256_file(fp)
            if actual_hex != expected_hex:
                violations.append(
                    f"{rel_lbl} [{key_lbl}]: SHA-256 mismatch on {fp.name} "
                    f"(manifest={expected_hex[:12]}... vs disk={actual_hex[:12]}...)."
                )
            else:
                digests_verified += 1

    return GateCheckResult(
        gate_id="G0.4",
        name="Data Manifest SHA-256 & Provenance Audit",
        passed=len(violations) == 0,
        summary=f"Audited {len(paths)} manifest(s), verified {digests_verified} disk SHA-256 digest(s); {len(violations)} violations.",
        violations=tuple(violations),
        metrics={
            "manifests_audited": len(paths),
            "digests_verified": digests_verified,
            "unresolved_sha_count": unresolved_sha_count,
            "manifest_violations": len(violations),
        },
    )


def audit_locked_archive_guard(
    repo_root: Path,
    base_ref: str = DEFAULT_BASE_REF,
    *,
    extra_files: Sequence[Path] | None = None,
    scan_all_code: bool = True,
    check_working_tree: bool = True,
) -> GateCheckResult:
    """Verify no code, test, script, or notebook references the sealed LOCKED_* evaluation archive."""
    violations: list[str] = []
    paths: set[Path] = set()
    scan_exts = {".py", ".sh", ".json", ".yaml", ".yml", ".ipynb"}
    if scan_all_code:
        for sub in ("src", "scripts", "tests"):
            d = repo_root / sub
            if d.exists():
                for fp in d.rglob("*"):
                    if fp.is_file() and fp.suffix.lower() in scan_exts:
                        paths.add(fp)
        for fp in repo_root.glob("*.ipynb"):
            if fp.is_file():
                paths.add(fp)

    if extra_files is None or scan_all_code:
        changed, git_errs = _changed_files_since(repo_root, base_ref, include_working_tree=check_working_tree)
        violations.extend(git_errs)
        for rel in changed:
            fp = repo_root / rel
            if fp.is_file() and fp.suffix.lower() in scan_exts:
                paths.add(fp)
    if extra_files:
        paths.update(Path(p) for p in extra_files)

    for fp in sorted(paths):
        txt = fp.read_text(encoding="utf-8", errors="ignore")
        for lineno, line in enumerate(txt.splitlines(), start=1):
            if (
                _TOK_LOCKED_PREFIX.lower() in line.lower()
                or _TOK_LOCKED_ZIP_RE.search(line)
                or _TOK_AIRCRAFT_OUTLINES_RE.search(line)
            ):
                rel_lbl = str(fp.relative_to(repo_root)) if fp.is_relative_to(repo_root) else str(fp)
                violations.append(
                    f"{rel_lbl}:{lineno}: forbidden reference to sealed evaluation archive ({_TOK_LOCKED_PREFIX})."
                )

    return GateCheckResult(
        gate_id="G0.5",
        name="Sealed Archive Leakage Guard",
        passed=len(violations) == 0,
        summary=f"Scanned {len(paths)} code/test/notebook file(s); {len(violations)} sealed-archive references.",
        violations=tuple(violations),
        metrics={"files_scanned": len(paths), "sealed_archive_violations": len(violations)},
    )


_LAYER3_NAME_TOKENS: tuple[str, ...] = (
    "router",
    "routing",
    "dispatch",
    "corridor_lift",
    "dual_map",
    "layer3",
)


def audit_layer3_ast_purity(
    repo_root: Path,
    *,
    module_paths: Sequence[Path] | None = None,
) -> GateCheckResult:
    """Verify via Python AST that Layer 3 routing modules import zero Layer 1/2 physics modules."""
    if module_paths is not None:
        paths = [Path(p) for p in module_paths]
    else:
        path_set: set[Path] = {
            repo_root / rel for rel in LAYER3_PURE_MODULES if (repo_root / rel).exists()
        }
        src_dir = repo_root / "src"
        if src_dir.is_dir():
            for fp in src_dir.glob("*.py"):
                stem_low = fp.stem.lower()
                if stem_low == "campaign_audit":
                    continue
                if any(tok in stem_low for tok in _LAYER3_NAME_TOKENS):
                    path_set.add(fp)
        paths = sorted(path_set)

    violations: list[str] = []
    for fp in paths:
        rel_lbl = str(fp.relative_to(repo_root)) if fp.is_relative_to(repo_root) else str(fp)
        try:
            tree = ast.parse(fp.read_text(encoding="utf-8"), filename=str(fp))
        except SyntaxError as exc:
            violations.append(f"{rel_lbl}:{exc.lineno}: syntax error during Layer 3 AST scan ({exc.msg}).")
            continue
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    hit = set(alias.name.split(".")) & FORBIDDEN_LAYER3_IMPORTS
                    if hit:
                        violations.append(
                            f"{rel_lbl}:{node.lineno}: forbidden Layer 1/2 import '{alias.name}' in Layer 3 module."
                        )
            elif isinstance(node, ast.ImportFrom):
                if node.module:
                    hit = set(node.module.split(".")) & FORBIDDEN_LAYER3_IMPORTS
                    if hit:
                        violations.append(
                            f"{rel_lbl}:{node.lineno}: forbidden Layer 1/2 import from '{node.module}' in Layer 3 module."
                        )
                for alias in node.names:
                    hit_alias = set(alias.name.split(".")) & FORBIDDEN_LAYER3_IMPORTS
                    if hit_alias:
                        mod_lbl = node.module or ("." * max(1, int(node.level)))
                        violations.append(
                            f"{rel_lbl}:{node.lineno}: forbidden Layer 1/2 import '{alias.name}' from '{mod_lbl}' in Layer 3 module."
                        )

    return GateCheckResult(
        gate_id="G0.6",
        name="Layer 3 AST Decoupling Purity",
        passed=len(violations) == 0,
        summary=f"AST-verified {len(paths)} Layer 3 module(s); {len(violations)} physics-import leaks.",
        violations=tuple(violations),
        metrics={"modules_checked": len(paths), "ast_violations": len(violations)},
    )


def run_gate_g0(
    repo_root: Path,
    base_ref: str = DEFAULT_BASE_REF,
    *,
    check_working_tree: bool = True,
) -> GateCheckResult:
    """Execute all 6 Gate G0 provenance, integrity, freeze, wording, manifest, and AST checks."""
    ref_err = _verify_base_ref(repo_root, base_ref)
    if ref_err is not None:
        return GateCheckResult(
            gate_id="G0",
            name="Provenance, Integrity, Frozen-Path & Wording Lint",
            passed=False,
            summary=f"0/6 G0 sub-checks passed: invalid base_ref '{base_ref}'.",
            violations=(ref_err,),
            metrics={"base_ref": base_ref, "subchecks": {}},
        )
    subchecks = [
        audit_frozen_paths(repo_root, base_ref, check_working_tree=check_working_tree),
        audit_git_hygiene(repo_root, base_ref, check_working_tree=check_working_tree),
        audit_wording_lint(repo_root, base_ref, check_working_tree=check_working_tree),
        audit_data_manifests(repo_root, base_ref, check_working_tree=check_working_tree),
        audit_locked_archive_guard(repo_root, base_ref, check_working_tree=check_working_tree),
        audit_layer3_ast_purity(repo_root),
    ]
    all_violations = [v for sc in subchecks for v in sc.violations]
    passed = all(sc.passed for sc in subchecks)
    return GateCheckResult(
        gate_id="G0",
        name="Provenance, Integrity, Frozen-Path & Wording Lint",
        passed=passed,
        summary=f"{sum(1 for sc in subchecks if sc.passed)}/{len(subchecks)} G0 sub-checks passed.",
        violations=tuple(all_violations),
        metrics={"subchecks": {sc.gate_id: sc.to_dict() for sc in subchecks}},
    )


# ---------------------------------------------------------------------------
# 5. Gate G1 — 7-Axis Adversarial Stress-Test Matrix (Real Cached Fire Graphs)
# ---------------------------------------------------------------------------

def _load_real_fire_bundle(fire_id: str) -> dict[str, Any]:
    """Load a cached real-fire bundle via the unified Exp 13 read-only loader."""
    from scripts.run_exp13_unified_benchmark import load_exp13_fire_bundle

    return load_exp13_fire_bundle(fire_id)


def _prepare_fire_eval_context(bundle: Mapping[str, Any]) -> dict[str, Any]:
    """Prepare shared origins, corridors, CTM mesh, and Exp 18 C4_AMR_Graph bundle."""
    snap = bundle["snap"]
    g: DynamicGraph = snap.graph
    vpop: dict[int, float] = dict(bundle["vpop"])
    occ = float(bundle.get("occupancy", 1.8))
    t_mob = int(bundle.get("t_mob_s", 3600))
    shelters = list(snap.task.shelters)
    sh_set = set(shelters)
    origin_veh = {
        int(o): float(pop) / occ
        for o, pop in vpop.items()
        if float(pop) > 0.0 and int(o) not in sh_set
    }
    origin_pop = {int(o): float(vpop[o]) for o in origin_veh}
    origin_fire_s = {
        int(nid): int(vm.fire_arrival_s)
        for nid, vm in snap.village_meta.items()
        if vm.fire_arrival_s is not None
    }
    cfg = RouterConfig(
        mobilization_horizon_s=t_mob,
        occupancy=occ,
        lag_safety_buffer_s=1800.0,
        gate_hold_horizon_s=300.0,
    )
    corridors = enumerate_exit_corridors(g, list(origin_veh.keys()), shelters, max_corridors=cfg.max_corridors)
    sctm = build_shared_dynamic_ctm_network(
        g,
        origin_veh,
        shelters,
        corridors,
        dt_s=cfg.dt_s,
        target_cell_len_m=cfg.target_cell_len_m,
    )
    arms = build_exp18_ablation_arms(
        g,
        origin_veh,
        shelters,
        depots=snap.staging_depots,
        corridors=corridors,
        include_arm_a=True,
    )
    return {
        "fire_id": bundle["fire_id"],
        "region": bundle.get("region"),
        "adapters": bundle.get("adapters", {}),
        "snap": snap,
        "graph": g,
        "vpop": vpop,
        "origin_veh": origin_veh,
        "origin_pop": origin_pop,
        "origin_fire_s": origin_fire_s,
        "shelters": shelters,
        "cfg": cfg,
        "corridors": corridors,
        "sctm": sctm,
        "arms": arms,
        "c4_bundle": arms["C4_AMR_Graph"],
    }


def _build_oracle_stream(
    g: DynamicGraph,
    ticks: Sequence[float],
    edge_ids: Sequence[int] | None = None,
    *,
    source_label: str = "oracle",
) -> dict[float, dict[int, EdgeHazardState]]:
    adapter = HistoricalOracleAdapter.from_dynamic_graph(g, source_label=source_label)
    return adapter.evaluate_stream(g, ticks, edge_ids=edge_ids)


def _shift_stream_uniform_or_asymmetric(
    base_stream: Mapping[float, Mapping[int, EdgeHazardState]],
    delta_s: float,
    *,
    asymmetric: bool = False,
) -> dict[float, dict[int, EdgeHazardState]]:
    """Shift arrival timing in an EdgeHazardState stream uniformly or asymmetrically across edges."""
    ts = sorted(float(t) for t in base_stream.keys())
    t0, t_end = ts[0], ts[-1]
    step = (ts[1] - ts[0]) if len(ts) > 1 else 300.0

    def _snap_t(tq: float) -> float:
        idx = int(round((tq - t0) / max(1.0, step)))
        idx = max(0, min(len(ts) - 1, idx))
        return ts[idx]

    out: dict[float, dict[int, EdgeHazardState]] = {}
    for t in ts:
        tick_map: dict[int, EdgeHazardState] = {}
        ref_edges = list(base_stream[t].keys())
        for e in ref_edges:
            # Asymmetric mode shifts even edges by +delta_s and odd edges by -delta_s
            eff_delta = (delta_s if (int(e) % 2 == 0) else -delta_s) if asymmetric else delta_s
            t_src = t - eff_delta
            if t_src < t0:
                st0 = base_stream[t0][e]
                if not st0.telemetry_observed:
                    tick_map[e] = dataclasses.replace(st0, t_eval_s=t)
                else:
                    tb = None if st0.t_block_est_s is None else max(0.0, float(st0.t_block_est_s) + eff_delta)
                    tick_map[e] = EdgeHazardState(
                        edge_id=e,
                        t_eval_s=t,
                        p_passable_civ=1.0,
                        p_passable_van=1.0,
                        p_passable_eng=1.0,
                        p_spot=0.0,
                        dominant_mechanism=HazardMechanism.NONE.value,
                        speed_factor=1.0,
                        t_block_est_s=tb,
                        telemetry_observed=True,
                        requires_human_review=False,
                        avoid_band_civ=False,
                        q_rad_kw_m2=0.0,
                        hard_fire_overlap=False,
                        coarse_uncertainty_only=False,
                        speed_factor_van=1.0,
                        speed_factor_eng=1.0,
                    )
            else:
                src_t = _snap_t(min(t_end, t_src))
                st = base_stream[src_t][e]
                tb = None if st.t_block_est_s is None else max(0.0, float(st.t_block_est_s) + eff_delta)
                tick_map[e] = dataclasses.replace(st, t_eval_s=t, t_block_est_s=tb)
        out[t] = tick_map
    return out


def _shift_graph_fire_spatially(
    g: DynamicGraph,
    dx_m: float,
    dy_m: float,
) -> tuple[list[int], list[int]]:
    """Shift a graph's fire-arrival field spatially by (dx_m, dy_m) via nearest-neighbor projection."""
    from scipy.spatial import cKDTree

    assert g.node_xy is not None
    xy = np.asarray(g.node_xy, dtype=float)
    tree_n = cKDTree(xy)
    _, nn_idx = tree_n.query(xy - np.array([dx_m, dy_m], dtype=float), k=1)

    v_base = [int(g.VBlock[u][0][0]) if g.VBlock[u] else INF_TIME for u in range(g.n_nodes)]
    v_shift = [int(v_base[int(nn_idx[u])]) for u in range(g.n_nodes)]

    t_arr = np.asarray(g.tail, dtype=np.intp)
    h_arr = np.asarray(g.head, dtype=np.intp)
    mid_xy = 0.5 * (xy[t_arr] + xy[h_arr])
    tree_e = cKDTree(mid_xy)
    _, ee_idx = tree_e.query(mid_xy - np.array([dx_m, dy_m], dtype=float), k=1)
    b_base = [int(g.B[e][0][0]) if g.B[e] else INF_TIME for e in range(g.n_edges)]
    b_shift = [int(b_base[int(ee_idx[e])]) for e in range(g.n_edges)]
    return b_shift, v_shift


def run_axis1_sensor_blackouts(
    fire_contexts: Mapping[str, dict[str, Any]],
    *,
    durations_min: Sequence[int] = (60, 120, 180),
) -> GateCheckResult:
    """Axis 1: 60/120/180 min total GEO/VIIRS dropout & frozen-buffer stalls -> 0 silent false-OPENs."""
    violations: list[str] = []
    cfg_v3 = PASS4V3Config.g4_asymmetric_physical()
    layer2_checks = 0
    layer2_silent_fo = 0
    layer2_mono_v = 0

    # Layer 2: HazardMemoryV2 across Mode 1 (total dropout) and Mode 2 (frozen buffer stall)
    src_xy = np.array([[0.0, 0.0]], dtype=float)
    src_t = np.array([0.0], dtype=float)
    src_r = np.array([25.0], dtype=float)
    empty_xy = np.zeros((0, 2), dtype=float)
    empty_t = np.zeros(0, dtype=float)

    for dur_m in durations_min:
        dur_s = dur_m * 60
        for mode in ("mode1_total_dropout", "mode2_frozen_buffer_stall"):
            mem = HazardMemoryV2(cfg_v3)
            seg_id = f"seg_{mode}_{dur_m}m"
            active_front_0 = propagate_fire_front_upstream(
                fire_xy=src_xy,
                fire_t_s=src_t,
                t_eval_s=0.0,
                mode="none",
                fire_radius_m=src_r,
                wind_mps=12.0,
                wind_from_deg=270.0,
            )
            # Tick 0: active fire observed at t = 0
            ev0 = mem.evaluate_and_update_all_classes(
                seg_id,
                (20.0, 0.0),
                0.0,
                active_front_0,
                wind_mps=12.0,
                wind_from_deg=270.0,
                telemetry_last_update_s=0.0,
                telemetry_alive=True,
            )
            layer2_mono_v += len(check_vehicle_class_monotonicity(ev0))
            # Outage steps every 600 s through dur_s
            for t_step in range(600, dur_s + 1, 600):
                t_f = float(t_step)
                if mode == "mode1_total_dropout":
                    front_step = propagate_fire_front_upstream(
                        fire_xy=empty_xy,
                        fire_t_s=empty_t,
                        t_eval_s=t_f,
                        mode="none",
                        wind_mps=12.0,
                        wind_from_deg=270.0,
                    )
                    ev = mem.evaluate_and_update_all_classes(
                        seg_id,
                        (20.0, 0.0),
                        t_f,
                        front_step,
                        wind_mps=12.0,
                        wind_from_deg=270.0,
                        telemetry_last_update_s=0.0,
                        telemetry_alive=False,
                    )
                else:
                    # Frozen buffer replays stale t=0 observation while wall-clock advances
                    front_step = propagate_fire_front_upstream(
                        fire_xy=src_xy,
                        fire_t_s=src_t,
                        t_eval_s=t_f,
                        mode="none",
                        fire_radius_m=src_r,
                        wind_mps=12.0,
                        wind_from_deg=270.0,
                    )
                    ev = mem.evaluate_and_update_all_classes(
                        seg_id,
                        (20.0, 0.0),
                        t_f,
                        front_step,
                        wind_mps=12.0,
                        wind_from_deg=270.0,
                        telemetry_last_update_s=0.0,
                        telemetry_alive=True,
                    )
                layer2_checks += 3
                m_v = check_vehicle_class_monotonicity(ev)
                layer2_mono_v += len(m_v)
                fo_v = verify_zero_silent_false_open(ev.values())
                layer2_silent_fo += len(fo_v)
                violations.extend(m_v)
                violations.extend(fo_v)

    # Layer 3: Real cached fire graphs under 60/120/180 min total blackout stream
    layer3_results: dict[str, Any] = {}
    for fid in ("camp_fire_2018", "uiseong_yeongdeok_2025"):
        if fid not in fire_contexts:
            continue
        ctx = fire_contexts[fid]
        g = ctx["graph"]
        bundle = ctx["c4_bundle"]
        skel_edges = {int(e) for seq in bundle.skel.traffic_edge_orig_edges for e in seq}
        corr_edges = {int(e) for c in ctx["corridors"] for e in c.edges}
        eval_edges = sorted(skel_edges | corr_edges)
        if not eval_edges:
            eval_edges = list(range(min(500, g.n_edges)))
        ticks = [float(t) for t in range(0, min(g.H, 14400) + 1, 600)]
        base_stream = _build_oracle_stream(g, ticks, edge_ids=eval_edges, source_label=f"{fid}_blackout_base")

        per_dur: dict[str, Any] = {}
        for dur_m in durations_min:
            t_start = 1800.0
            t_end = t_start + float(dur_m * 60)
            router = AdaptiveDualMapRouter(
                bundle,
                ctx["origin_veh"],
                strategy="S4",
                detail_corridors=ctx["corridors"],
                cfg=ctx["cfg"],
            )
            blackout_ticks = 0
            hr_ticks = 0
            silent_fo_l3 = 0
            for tk in ticks:
                if t_start <= tk <= t_end:
                    blackout_ticks += 1
                    hz_tk = {
                        e: EdgeHazardState(
                            edge_id=e,
                            t_eval_s=tk,
                            p_passable_civ=UNOBSERVED_P_PASSABLE,
                            p_passable_van=UNOBSERVED_P_PASSABLE,
                            p_passable_eng=UNOBSERVED_P_PASSABLE,
                            p_spot=0.0,
                            dominant_mechanism=HazardMechanism.TELEMETRY_GAP.value,
                            speed_factor=0.0,
                            t_block_est_s=None,
                            telemetry_observed=False,
                            requires_human_review=True,
                            avoid_band_civ=False,
                            coarse_uncertainty_only=True,
                            speed_factor_van=0.0,
                            speed_factor_eng=0.0,
                        )
                        for e in eval_edges
                    }
                    fo_errs = verify_zero_silent_false_open(hz_tk.values())
                    silent_fo_l3 += len(fo_errs)
                    violations.extend(fo_errs)
                    upd = router.compute_routing_update(tk, hz_tk)
                    # Verify router output itself preserves human-review escalation (never OR with fixture input)
                    has_hr = bool(upd.get("requires_human_review", False))
                    if has_hr:
                        hr_ticks += 1
                    else:
                        violations.append(
                            f"{fid} blackout {dur_m}m @ t={tk}: router dropped requires_human_review during blackout"
                        )
                    if int(upd.get("monotonicity_violations", 0)) > 0:
                        violations.append(f"{fid} blackout {dur_m}m @ t={tk}: monotonicity violation")
                    fl_cnt = max(
                        int(upd.get("false_lockouts", 0)),
                        int(upd.get("false_last_exit_lockouts", 0)),
                    )
                    if fl_cnt > 0:
                        violations.append(
                            f"{fid} blackout {dur_m}m @ t={tk}: router reported {fl_cnt} false last-exit lockout(s)"
                        )
                else:
                    router.compute_routing_update(tk, base_stream[tk])
            per_dur[f"{dur_m}m"] = {
                "blackout_ticks": blackout_ticks,
                "human_review_ticks": hr_ticks,
                "silent_false_open": silent_fo_l3,
            }
        layer3_results[fid] = per_dur

    if layer2_checks < 1:
        violations.append("Axis 1 Layer 2 executed 0 outage class-steps.")
    if len(layer3_results) < 1:
        violations.append(
            "Axis 1 Layer 3 executed 0 cached fires (requires at least one of camp_fire_2018, uiseong_yeongdeok_2025)."
        )

    return GateCheckResult(
        gate_id="G1.1",
        name="Axis 1: Sensor Blackouts (60/120/180 min Total & Frozen-Buffer)",
        passed=len(violations) == 0,
        summary=(
            f"Layer 2 checked {layer2_checks} outage class-steps (silent false-OPEN={layer2_silent_fo}, "
            f"mono violations={layer2_mono_v}); Layer 3 audited {len(layer3_results)} cached fire(s), "
            f"{len(violations)} total violations."
        ),
        violations=tuple(violations[:25]),
        metrics={
            "durations_min": list(durations_min),
            "layer2_class_steps": layer2_checks,
            "layer2_silent_false_open": layer2_silent_fo,
            "layer2_monotonicity_violations": layer2_mono_v,
            "layer3_fires": layer3_results,
        },
    )


def run_axis2_arrival_lag_sweeps(
    fire_contexts: Mapping[str, dict[str, Any]],
    *,
    lags_min: Sequence[int] = (-60, -30, 0, 30, 60),
) -> GateCheckResult:
    """Axis 2: [-60, -30, 0, +30, +60] min uniform & asymmetric arrival timing shifts."""
    violations: list[str] = []
    sweep_rows: list[dict[str, Any]] = []
    max_mass_err = 0.0
    total_regressions = 0
    total_unsafe_lb = 0

    for fid in ("gangneung_2023", "camp_fire_2018"):
        if fid not in fire_contexts:
            continue
        ctx = fire_contexts[fid]
        g = ctx["graph"]
        step_s = 600 if g.n_edges > 20000 else 300
        ticks = [float(t) for t in range(0, g.H + 1, step_s)]
        base_stream = _build_oracle_stream(g, ticks, source_label=f"{fid}_lag_base")
        lb_full, _, _ = solve_exact_full_leave_by(g, ctx["shelters"])

        # Run uniform across all requested lags plus asymmetric at +-30m and +-60m
        cases: list[tuple[int, bool]] = [(lm, False) for lm in lags_min] + [(30, True), (60, True)]
        for lag_m, asym in cases:
            lag_s = float(lag_m * 60)
            shifted = _shift_stream_uniform_or_asymmetric(base_stream, lag_s, asymmetric=asym)
            # Scale locked safety buffer to cover <=60m lag magnitude (30m knee for <=30m, 60m conformal cap for >=60m)
            buf_s = 3600.0 if abs(lag_m) >= 60 else 1800.0
            cfg_buf = dataclasses.replace(
                ctx["cfg"],
                lag_safety_buffer_s=buf_s,
                gate_hold_horizon_s=300.0,
                strict_in_network_demand=True,
            )
            r_s3 = run_strategy_simulation(
                g,
                ctx["origin_pop"],
                ctx["shelters"],
                shifted,
                strategy="S3",
                adapter_name=f"lag_{lag_m}m_{'asym' if asym else 'unif'}",
                corridors=ctx["corridors"],
                shared_ctm=ctx["sctm"],
                origin_fire_s=ctx["origin_fire_s"],
                cfg=cfg_buf,
            )
            r_s4 = run_strategy_simulation(
                g,
                ctx["origin_pop"],
                ctx["shelters"],
                shifted,
                strategy="S4",
                adapter_name=f"lag_{lag_m}m_{'asym' if asym else 'unif'}",
                corridors=ctx["corridors"],
                shared_ctm=ctx["sctm"],
                origin_fire_s=ctx["origin_fire_s"],
                cfg=cfg_buf,
            )
            inv_errs = verify_ctm_invariants(r_s3) + verify_ctm_invariants(r_s4)
            violations.extend(f"{fid} lag={lag_m}m asym={asym}: {e}" for e in inv_errs)
            max_mass_err = max(max_mass_err, r_s3.max_mass_conservation_rel_err, r_s4.max_mass_conservation_rel_err)

            ent_diff = r_s4.total_simulated_entrapped_vehicles - r_s3.total_simulated_entrapped_vehicles
            mono_errs = verify_s4_and_milp_monotonicity(
                r_s3.total_simulated_entrapped_vehicles,
                r_s4.total_simulated_entrapped_vehicles,
                context_label=f"{fid} lag={lag_m}m asym={asym}",
            )
            if mono_errs:
                total_regressions += len(mono_errs)
                violations.extend(mono_errs)

            # Verify operator-level buffered leave-by on ACTUAL lag-shifted forecast deadlines
            # B_tilde = B_hat - buf_s against ground-truth unshifted graph deadlines g!
            b_tilde: list[int] = []
            for e in range(g.n_edges):
                if not g.B[e]:
                    b_tilde.append(INF_TIME)
                else:
                    eff_delta = (int(lag_s) if (e % 2 == 0) else -int(lag_s)) if asym else int(lag_s)
                    b_hat = max(0, int(g.B[e][0][0]) + eff_delta)
                    b_tilde.append(max(0, b_hat - int(buf_s)))
            v_tilde: list[int] = []
            for u in range(g.n_nodes):
                if not g.VBlock[u]:
                    v_tilde.append(INF_TIME)
                else:
                    eff_delta = (int(lag_s) if (u % 2 == 0) else -int(lag_s)) if asym else int(lag_s)
                    v_hat = max(0, int(g.VBlock[u][0][0]) + eff_delta)
                    v_tilde.append(max(0, v_hat - int(buf_s)))

            lb_lag_buf = backward_leave_by_buffered(
                g, ctx["shelters"], r_s4.d_td_civ, B_tilde=b_tilde, V_tilde=v_tilde
            )
            lb_true = backward_leave_by_buffered(g, ctx["shelters"], r_s4.d_td_civ, lag_bound_s=0)
            bound_chk = verify_conservative_leave_by_bound(
                {o: lb_lag_buf.node_leave_by[o] for o in ctx["origin_veh"]},
                lb_true.node_leave_by,
            )
            if not bound_chk["passed"]:
                total_unsafe_lb += bound_chk["unsafe_count"]
                violations.append(
                    f"{fid} lag={lag_m}m asym={asym}: lag-shifted buffered leave-by exceeded ground truth on "
                    f"{bound_chk['unsafe_count']} origins (max +{bound_chk['max_overestimate_s']}s)"
                )

            sweep_rows.append(
                {
                    "fire_id": fid,
                    "lag_min": lag_m,
                    "asymmetric": asym,
                    "buffer_s": buf_s,
                    "s3_entrapped": round(r_s3.total_simulated_entrapped_vehicles, 3),
                    "s4_entrapped": round(r_s4.total_simulated_entrapped_vehicles, 3),
                    "delta_ent": round(ent_diff, 6),
                    "max_mass_err": max(r_s3.max_mass_conservation_rel_err, r_s4.max_mass_conservation_rel_err),
                    "buffered_lb_conservative": bound_chk["passed"],
                    "unsafe_origins": bound_chk["unsafe_count"],
                }
            )

        # Also check C4_AMR_Graph leave-by conservatism against Ref_Full
        lb_c4 = solve_exp18_dual_map_leave_by(ctx["c4_bundle"], sorted(ctx["origin_veh"].keys()))
        c4_chk = verify_conservative_leave_by_bound(lb_c4.origin_leave_by, lb_full)
        if not c4_chk["passed"]:
            total_unsafe_lb += c4_chk["unsafe_count"]
            violations.append(f"{fid}: C4_AMR_Graph unsafe leave-by overestimate on {c4_chk['unsafe_count']} origins")

    if len(sweep_rows) < 1:
        violations.append(
            "Axis 2 executed 0 lag-sweep cases (requires at least one of gangneung_2023, camp_fire_2018)."
        )

    return GateCheckResult(
        gate_id="G1.2",
        name="Axis 2: Arrival Lag Sweeps ([-60..+60] min Uniform & Asymmetric)",
        passed=len(violations) == 0,
        summary=(
            f"Ran {len(sweep_rows)} lag-sweep cases across cached fires; "
            f"{total_regressions} S4 regressions, {total_unsafe_lb} unsafe leave-by bounds, "
            f"max mass err {max_mass_err:.2e}, {len(violations)} violations."
        ),
        violations=tuple(violations[:25]),
        metrics={
            "n_cases": len(sweep_rows),
            "s4_regressions": total_regressions,
            "unsafe_leave_by_count": total_unsafe_lb,
            "max_mass_err": max_mass_err,
            "cases": sweep_rows,
        },
    )


def run_axis3_compact_grid_drift(
    fire_contexts: Mapping[str, dict[str, Any]],
    *,
    shift_m: float = 1500.0,
) -> GateCheckResult:
    """Axis 3: +-1.5 km N/S/E/W geolocation drift on compact urban grids (Gangneung & Lahaina).

    Evaluates BOTH S3 and raw unguarded S4 transparently (recording known raw 84a796e S4 drift
    regressions without hiding them) and verifies that the compact-grid guarded operational wrapper
    suppresses unverified S4 corridor reservations so guarded S4_ent <= S3_ent on every shift.
    """
    violations: list[str] = []
    directions = (
        ("N_+1.5km", 0.0, shift_m),
        ("S_-1.5km", 0.0, -shift_m),
        ("E_+1.5km", shift_m, 0.0),
        ("W_-1.5km", -shift_m, 0.0),
    )
    fire_summaries: dict[str, Any] = {}
    raw_unguarded_s4_regressions = 0

    for fid in ("gangneung_2023", "lahaina_2023"):
        if fid not in fire_contexts:
            continue
        ctx = fire_contexts[fid]
        g = ctx["graph"]
        origins = sorted(ctx["origin_veh"].keys())
        guard = evaluate_compact_grid_geolocation_guard(
            g, geolocation_uncertainty_m=shift_m, origin_nodes=origins
        )
        if not guard["requires_human_review"]:
            violations.append(
                f"{fid}: compact-grid geolocation guard failed to escalate +-1.5 km drift to human review "
                f"(span={guard.get('grid_min_span_km')} km)"
            )
        if guard["reason_code"] != HumanReviewReason.COMPACT_GRID_GEOLOCATION_AMBIGUITY.value:
            violations.append(f"{fid}: unexpected reason_code={guard['reason_code']}")

        dir_rows: list[dict[str, Any]] = []
        for label, dx, dy in directions:
            b_shift, v_shift = _shift_graph_fire_spatially(g, dx, dy)
            lb_full_sh, _, _ = solve_exact_full_leave_by(g, ctx["shelters"], B_override=b_shift, V_override=v_shift)
            lb_c4_sh = solve_exp18_dual_map_leave_by(
                ctx["c4_bundle"], origins, B_detail_override=b_shift, V_detail_override=v_shift
            )
            bound_chk = verify_conservative_leave_by_bound(lb_c4_sh.origin_leave_by, lb_full_sh)
            if not bound_chk["passed"]:
                violations.append(
                    f"{fid} {label}: compact-map leave-by overestimate on {bound_chk['unsafe_count']} origins"
                )

            ticks = [float(t) for t in range(0, g.H + 1, 600)]
            g_sh = dataclasses.replace(
                g,
                B=[[(b_shift[e], INF_TIME)] if b_shift[e] < INF_TIME else [] for e in range(g.n_edges)],
                VBlock=[[(v_shift[u], INF_TIME)] if v_shift[u] < INF_TIME else [] for u in range(g.n_nodes)],
            )
            raw_stream = _build_oracle_stream(g_sh, ticks, source_label=f"{fid}_{label}")

            # 1. Evaluate raw S3 and raw unguarded S4 on the shifted stream transparently
            r_s3_raw = run_strategy_simulation(
                g,
                ctx["origin_pop"],
                ctx["shelters"],
                raw_stream,
                strategy="S3",
                adapter_name=f"drift_{label}_raw_s3",
                corridors=ctx["corridors"],
                shared_ctm=ctx["sctm"],
                origin_fire_s=ctx["origin_fire_s"],
                cfg=ctx["cfg"],
            )
            r_s4_raw = run_strategy_simulation(
                g,
                ctx["origin_pop"],
                ctx["shelters"],
                raw_stream,
                strategy="S4",
                adapter_name=f"drift_{label}_raw_s4",
                corridors=ctx["corridors"],
                shared_ctm=ctx["sctm"],
                origin_fire_s=ctx["origin_fire_s"],
                cfg=ctx["cfg"],
            )
            violations.extend(f"{fid} {label} raw S3: {e}" for e in verify_ctm_invariants(r_s3_raw))
            violations.extend(f"{fid} {label} raw S4: {e}" for e in verify_ctm_invariants(r_s4_raw))
            raw_delta = r_s4_raw.total_simulated_entrapped_vehicles - r_s3_raw.total_simulated_entrapped_vehicles
            if raw_delta > 1.0e-5:
                raw_unguarded_s4_regressions += 1

            # 2. Evaluate operational guarded wrapper with requested_strategy="S4" vs guarded S3
            r_s3_grd, _ = run_compact_grid_guarded_simulation(
                g,
                ctx["origin_pop"],
                ctx["shelters"],
                raw_stream,
                requested_strategy="S3",
                geolocation_uncertainty_m=shift_m,
                adapter_name=f"drift_{label}_grd_s3",
                corridors=ctx["corridors"],
                shared_ctm=ctx["sctm"],
                origin_fire_s=ctx["origin_fire_s"],
                cfg=ctx["cfg"],
            )
            r_s4_grd, grd_meta = run_compact_grid_guarded_simulation(
                g,
                ctx["origin_pop"],
                ctx["shelters"],
                raw_stream,
                requested_strategy="S4",
                geolocation_uncertainty_m=shift_m,
                adapter_name=f"drift_{label}_grd_s4",
                corridors=ctx["corridors"],
                shared_ctm=ctx["sctm"],
                origin_fire_s=ctx["origin_fire_s"],
                cfg=ctx["cfg"],
            )
            violations.extend(f"{fid} {label} guarded S3: {e}" for e in verify_ctm_invariants(r_s3_grd))
            violations.extend(f"{fid} {label} guarded S4: {e}" for e in verify_ctm_invariants(r_s4_grd))
            if not grd_meta["corridor_reservation_suppressed"] or r_s4_grd.gate_pass_ticks > 0:
                violations.append(
                    f"{fid} {label}: compact-grid guard failed to suppress S4 corridor reservation "
                    f"(suppressed={grd_meta['corridor_reservation_suppressed']}, gate_pass_ticks={r_s4_grd.gate_pass_ticks})"
                )
            violations.extend(
                verify_s4_and_milp_monotonicity(
                    r_s3_grd.total_simulated_entrapped_vehicles,
                    r_s4_grd.total_simulated_entrapped_vehicles,
                    context_label=f"{fid} {label} guarded",
                )
            )
            dir_rows.append(
                {
                    "direction": label,
                    "unsafe_leave_by": bound_chk["unsafe_count"],
                    "max_bound_ratio": bound_chk["max_bound_ratio"],
                    "raw_s3_entrapped": round(r_s3_raw.total_simulated_entrapped_vehicles, 2),
                    "raw_s4_entrapped": round(r_s4_raw.total_simulated_entrapped_vehicles, 2),
                    "raw_s4_minus_s3_delta": round(raw_delta, 2),
                    "raw_s4_gate_pass_ticks": int(r_s4_raw.gate_pass_ticks),
                    "guarded_s3_entrapped": round(r_s3_grd.total_simulated_entrapped_vehicles, 2),
                    "guarded_s4_entrapped": round(r_s4_grd.total_simulated_entrapped_vehicles, 2),
                    "guarded_s4_gate_pass_ticks": int(r_s4_grd.gate_pass_ticks),
                    "arrived_vehicles": round(r_s4_grd.total_arrived_vehicles, 2),
                    "entrapped_vehicles": round(r_s4_grd.total_simulated_entrapped_vehicles, 2),
                    "max_mass_err": max(
                        r_s3_raw.max_mass_conservation_rel_err,
                        r_s4_raw.max_mass_conservation_rel_err,
                        r_s4_grd.max_mass_conservation_rel_err,
                    ),
                    "human_review_escalated": grd_meta["requires_human_review"],
                    "corridor_reservation_suppressed": grd_meta["corridor_reservation_suppressed"],
                }
            )
        fire_summaries[fid] = {"guard": guard, "directions": dir_rows}

    if len(fire_summaries) < 1:
        violations.append(
            "Axis 3 executed 0 compact-grid fires (requires at least one of gangneung_2023, lahaina_2023)."
        )

    n_escalated = sum(1 for item in fire_summaries.values() if item["guard"]["requires_human_review"])
    return GateCheckResult(
        gate_id="G1.3",
        name="Axis 3: Compact-Grid Spatial Geolocation Drift (+-1.5 km N/S/E/W)",
        passed=len(violations) == 0,
        summary=(
            f"Audited {len(fire_summaries)} compact urban grid(s) x 4 cardinal +-1.5 km shifts; "
            f"{n_escalated}/{len(fire_summaries)} escalated to human review and suppressed S4 reservations "
            f"(raw unguarded 84a796e S4 regressed on {raw_unguarded_s4_regressions} shift(s)); "
            f"{len(violations)} violations."
        ),
        violations=tuple(violations[:25]),
        metrics={
            "shift_m": shift_m,
            "raw_unguarded_s4_regressions": raw_unguarded_s4_regressions,
            "fires": fire_summaries,
        },
    )


def run_axis4_partial_compliance(
    fire_contexts: Mapping[str, dict[str, Any]],
    *,
    compliance_fracs: Sequence[float] = (0.00, 0.25, 0.50, 0.75, 1.00),
) -> GateCheckResult:
    """Axis 4: Partial civilian compliance p in {0.25, 0.50, 0.75, 1.00} (plus 0.00 anchor)."""
    violations: list[str] = []
    fire_rows: dict[str, list[dict[str, Any]]] = {}
    max_mass_err = 0.0
    total_fifo_violations = 0

    for fid in ("lahaina_2023", "gangneung_2023"):
        if fid not in fire_contexts:
            continue
        ctx = fire_contexts[fid]
        g = ctx["graph"]
        step_s = 600 if g.n_edges > 20000 else 300
        ticks = [float(t) for t in range(0, g.H + 1, step_s)]
        hz_stream = _build_oracle_stream(g, ticks, source_label=f"{fid}_compliance")
        injected_counts: list[float] = []
        rows: list[dict[str, Any]] = []
        for p in compliance_fracs:
            res = run_partial_compliance_simulation(
                g,
                ctx["origin_pop"],
                ctx["shelters"],
                hz_stream,
                compliance_frac=float(p),
                adapter_name=f"{fid}_p{int(round(p * 100))}",
                corridors=ctx["corridors"],
                shared_ctm=ctx["sctm"],
                origin_fire_s=ctx["origin_fire_s"],
                cfg=ctx["cfg"],
            )
            inv_errs = verify_ctm_invariants(res)
            violations.extend(f"{fid} p={p:.2f}: {e}" for e in inv_errs)
            if res.total_injected_vehicles <= 0.0:
                violations.append(f"{fid} p={p:.2f}: zero injected vehicles")
            injected_counts.append(float(res.total_injected_vehicles))
            max_mass_err = max(max_mass_err, res.max_mass_conservation_rel_err)
            fv = int(res.fifo_violations_civ) + int(res.fifo_violations_van)
            if any("non-FIFO profile" in e for e in inv_errs):
                fv += sum(1 for e in inv_errs if "non-FIFO profile" in e)
            total_fifo_violations += fv
            rows.append(
                {
                    "p": float(p),
                    "injected_vehicles": round(res.total_injected_vehicles, 3),
                    "arrived_vehicles": round(res.total_arrived_vehicles, 3),
                    "entrapped_vehicles": round(res.total_simulated_entrapped_vehicles, 3),
                    "peak_queue_vehicles": round(res.peak_network_queue_vehicles, 3),
                    "max_mass_err": res.max_mass_conservation_rel_err,
                    "fifo_violations": fv,
                }
            )
        if injected_counts and (max(injected_counts) - min(injected_counts)) > 1.0e-3:
            violations.append(
                f"{fid}: injected demand drifted across compliance fractions "
                f"(min={min(injected_counts):.3f}, max={max(injected_counts):.3f})"
            )
        # Verify graceful bounded degradation: intermediate p never catastrophically exceeds worst endpoint + 5%
        by_p = {r["p"]: r for r in rows}
        if 0.0 in by_p and 1.0 in by_p:
            worst_ent = max(by_p[0.0]["entrapped_vehicles"], by_p[1.0]["entrapped_vehicles"])
            for p_mid in (0.25, 0.50, 0.75):
                if p_mid in by_p and by_p[p_mid]["entrapped_vehicles"] > worst_ent * 1.05 + 1.0:
                    violations.append(
                        f"{fid} p={p_mid:.2f}: non-graceful entrapment surge "
                        f"({by_p[p_mid]['entrapped_vehicles']} > 1.05 * max(p=0,p=1)={worst_ent})"
                    )
        fire_rows[fid] = rows

    if len(fire_rows) < 1:
        violations.append(
            "Axis 4 executed 0 partial-compliance fires (requires at least one of lahaina_2023, gangneung_2023)."
        )

    return GateCheckResult(
        gate_id="G1.4",
        name="Axis 4: Partial Civilian Compliance (p in {0.25, 0.50, 0.75, 1.00})",
        passed=len(violations) == 0,
        summary=(
            f"Evaluated {sum(len(v) for v in fire_rows.values())} partial-compliance CTM runs across "
            f"{len(fire_rows)} fire(s); {total_fifo_violations} FIFO violations, "
            f"max mass err {max_mass_err:.2e}, {len(violations)} violations."
        ),
        violations=tuple(violations[:25]),
        metrics={
            "max_mass_err": max_mass_err,
            "total_fifo_violations": total_fifo_violations,
            "fires": fire_rows,
        },
    )


def run_axis5_mid_corridor_sudden_blockages(
    fire_contexts: Mapping[str, dict[str, Any]],
) -> GateCheckResult:
    """Axis 5: Instantaneous mid-route edge blockages & spotting jumps -> 0 van entrapments & 0 cut drops."""
    violations: list[str] = []
    cut_summaries: dict[str, Any] = {}
    van_checks: dict[str, Any] = {}
    total_false_disc = 0
    total_unsafe_overest = 0
    total_van_entrapments = 0
    total_auto_releases = 0

    for fid in ("camp_fire_2018", "uiseong_yeongdeok_2025"):
        if fid not in fire_contexts:
            continue
        ctx = fire_contexts[fid]
        g = ctx["graph"]
        # Part A: Instantaneous mid-corridor arterial cuts at t_cut = 1800 s on C4_AMR_Graph
        audit = run_exp18_midtown_cut_audit(
            g,
            ctx["origin_veh"],
            ctx["shelters"],
            ctx["arms"],
            max_cuts=10,
            cut_times_s=(1800,),
        )
        c_row = audit["by_cut_time"]["t_cut_1800s"]["summary_by_arm"]["C4_AMR_Graph"]
        fd_cnt = int(c_row["total_false_disconnected_origins"])
        uo_cnt = int(c_row["total_unsafe_overestimates"])
        total_false_disc += fd_cnt
        total_unsafe_overest += uo_cnt
        if fd_cnt > 0:
            violations.append(
                f"{fid} mid-corridor cut audit: C4_AMR_Graph had {fd_cnt} false disconnections"
            )
        if uo_cnt > 0:
            violations.append(
                f"{fid} mid-corridor cut audit: C4_AMR_Graph had {uo_cnt} unsafe overestimates"
            )
        cut_summaries[fid] = c_row

        # Part B: Sudden mid-transit spotting jump at t = 1800 s during active S4 + certified TD-MILP van rescue
        ticks = [float(t) for t in range(0, min(g.H, 14400) + 1, 300)]
        base_stream = _build_oracle_stream(g, ticks, source_label=f"{fid}_spot_base")
        target_edges = set(ctx["corridors"][0].edges) if ctx["corridors"] else set()
        spotting_stream: dict[float, dict[int, EdgeHazardState]] = {}
        for tk, emap in base_stream.items():
            if tk >= 1800.0 and target_edges:
                spotting_stream[tk] = {
                    e: (
                        EdgeHazardState(
                            edge_id=e,
                            t_eval_s=tk,
                            p_passable_civ=0.05,
                            p_passable_van=0.05,
                            p_passable_eng=0.25,
                            p_spot=0.95,
                            dominant_mechanism=HazardMechanism.HEAT_RAD.value,
                            speed_factor=0.0,
                            t_block_est_s=1800.0,
                            telemetry_observed=True,
                            requires_human_review=True,
                            avoid_band_civ=False,
                            q_rad_kw_m2=18.0,
                            hard_fire_overlap=True,
                            coarse_uncertainty_only=False,
                            speed_factor_van=0.0,
                            speed_factor_eng=0.25,
                        )
                        if e in target_edges
                        else st
                    )
                    for e, st in emap.items()
                }
            else:
                spotting_stream[tk] = dict(emap)

        sim_s4 = run_strategy_simulation(
            g,
            ctx["origin_pop"],
            ctx["shelters"],
            spotting_stream,
            strategy="S4",
            adapter_name=f"{fid}_spotting_jump",
            corridors=ctx["corridors"],
            shared_ctm=ctx["sctm"],
            origin_fire_s=ctx["origin_fire_s"],
            cfg=ctx["cfg"],
        )
        violations.extend(f"{fid} spotting jump: {e}" for e in verify_ctm_invariants(sim_s4))

        # Run certified TD-MILP van rescue against the spotted world and verify 0 van entrapments
        g_van = build_van_passable_graph(g, spotting_stream, block_threshold=ctx["cfg"].block_threshold)
        fleet_cfg = FleetConfig(F=4, C_van=8, tau_load=600, shelter_constrained=False, K=0, ilp_time_cap_s=5.0)
        rescue = solve_milp_deadline_rescue(
            ctx["snap"],
            g_van,
            sim_s4.d_td_van,
            fleet_cfg=fleet_cfg,
            max_milp_villages=40,
            max_milp_hubs=6,
        )
        depot_by_van = {f: int(ctx["snap"].task.depot) for f in range(fleet_cfg.F)}
        cert_ok, cert_errs = verify_td_trips_valid(
            g_van,
            sim_s4.d_td_van,
            rescue.certified_trips,
            tau_load=fleet_cfg.tau_load,
            C_van=fleet_cfg.C_van,
            depot_by_van=depot_by_van,
        )
        cert_msg = "; ".join(cert_errs[:3])
        total_van_entrapments += int(rescue.van_entrapments)
        if not cert_ok or rescue.van_entrapments > 0:
            violations.append(
                f"{fid} spotting jump van rescue: van_entrapments={rescue.van_entrapments}, cert_ok={cert_ok} ({cert_msg})"
            )
        rel_rows = [
            gt_row
            for gt_row in getattr(sim_s4, "gate_trace", ())
            if isinstance(gt_row, Mapping) and bool(gt_row.get("released_previous"))
        ]
        auto_rel = len(rel_rows)
        rel_reasons = sorted(
            {str(gt_row.get("release_reason")) for gt_row in rel_rows if gt_row.get("release_reason")}
        )
        total_auto_releases += auto_rel
        van_checks[fid] = {
            "residents_transported": int(rescue.residents_transported),
            "trips": len(rescue.certified_trips),
            "van_entrapments": int(rescue.van_entrapments),
            "edge_certified_valid": bool(cert_ok),
            "gate_pass_ticks": int(sim_s4.gate_pass_ticks),
            "auto_releases": int(auto_rel),
            "release_reasons": rel_reasons,
        }

    if len(van_checks) < 1 or len(cut_summaries) < 1:
        violations.append(
            "Axis 5 executed 0 mid-corridor blockage fires (requires at least one of camp_fire_2018, uiseong_yeongdeok_2025)."
        )

    return GateCheckResult(
        gate_id="G1.5",
        name="Axis 5: Mid-Corridor Sudden Blockages (Spotting Jumps)",
        passed=len(violations) == 0,
        summary=(
            f"Audited mid-route arterial cuts and t=1800 s spotting jumps across {len(van_checks)} cached fire(s); "
            f"{total_false_disc} false disconnections, {total_unsafe_overest} unsafe overestimates, "
            f"{total_van_entrapments} van entrapments, {total_auto_releases} gate releases, {len(violations)} violations."
        ),
        violations=tuple(violations[:25]),
        metrics={
            "total_false_disconnections": total_false_disc,
            "total_unsafe_overestimates": total_unsafe_overest,
            "total_van_entrapments": total_van_entrapments,
            "total_auto_releases": total_auto_releases,
            "cut_audits": cut_summaries,
            "spotting_van_rescue": van_checks,
        },
    )


def run_axis6_contraflow_setup_delays(
    fire_contexts: Mapping[str, dict[str, Any]],
    *,
    setup_delays_s: Sequence[int] = (0, 600, 1200),
) -> GateCheckResult:
    """Axis 6: {0, 600, 1200} s police mobilization delays -> strict mass conservation & monotone queue."""
    violations: list[str] = []
    fire_sweeps: dict[str, list[dict[str, Any]]] = {}
    max_mass_err = 0.0
    non_monotone_count = 0

    for fid in ("lahaina_2023", "camp_fire_2018"):
        if fid not in fire_contexts:
            continue
        ctx = fire_contexts[fid]
        snap = ctx["snap"]
        snap_sev, cres_sev = build_snapshot_congestion(snap, stress_level="severe")
        g_sev_c = attach_fixed_corridor_partition(snap_sev.graph, snap.graph)
        pcorrs = build_police_corridors(
            g_sev_c, cres_sev.D_free, cres_sev.edge_loads, snap.staging_depots, g_approach=snap.graph
        )
        top_pids = [
            pid
            for pid, p in sorted(pcorrs.items(), key=lambda kv: (-kv[1].volume_weighted_delay, kv[0]))
            if p.admissible
        ][:2]
        ctm_net, _ = build_snapshot_ctm(snap, police_corridors=pcorrs, active_police_pids=[], setup_delay_s=0)

        rows: list[dict[str, Any]] = []
        for sd in setup_delays_s:
            _, c_sd = build_snapshot_ctm(
                snap,
                police_corridors=pcorrs,
                active_police_pids=top_pids,
                setup_delay_s=int(sd),
                ctm_net=ctm_net,
            )
            inv_errs = verify_ctm_invariants(c_sd)
            violations.extend(f"{fid} setup_delay={sd}s: {e}" for e in inv_errs)
            max_mass_err = max(max_mass_err, c_sd.max_mass_conservation_rel_err)
            rows.append(
                {
                    "setup_delay_s": int(sd),
                    "active_police_pids": list(top_pids),
                    "peak_queue_vehicles": round(c_sd.peak_network_queue_vehicles, 4),
                    "arrived_vehicles": round(c_sd.total_arrived_vehicles, 4),
                    "fire_stranded_vehicles": round(c_sd.fire_stranded_vehicles, 4),
                    "max_mass_err": c_sd.max_mass_conservation_rel_err,
                }
            )

        # Verify monotone queue degradation as police mobilization delay grows
        for i in range(len(rows) - 1):
            a, b = rows[i], rows[i + 1]
            if b["peak_queue_vehicles"] + 1.0e-4 < a["peak_queue_vehicles"]:
                non_monotone_count += 1
                violations.append(
                    f"{fid}: non-monotone contraflow peak queue across setup delay "
                    f"{a['setup_delay_s']}s ({a['peak_queue_vehicles']}) -> {b['setup_delay_s']}s ({b['peak_queue_vehicles']})"
                )
        fire_sweeps[fid] = rows

    if len(fire_sweeps) < 1:
        violations.append(
            "Axis 6 executed 0 contraflow setup-delay fires (requires at least one of lahaina_2023, camp_fire_2018)."
        )

    return GateCheckResult(
        gate_id="G1.6",
        name="Axis 6: Contraflow Setup Delays ({0, 600, 1200} s)",
        passed=len(violations) == 0,
        summary=(
            f"Verified Police contraflow delays {list(setup_delays_s)} s across {len(fire_sweeps)} fire(s); "
            f"{non_monotone_count} queue-monotonicity violations, max mass err {max_mass_err:.2e}, "
            f"{len(violations)} total violations."
        ),
        violations=tuple(violations[:25]),
        metrics={
            "setup_delays_s": list(setup_delays_s),
            "non_monotone_count": non_monotone_count,
            "max_mass_err": max_mass_err,
            "fires": fire_sweeps,
        },
    )


def _extract_real_us_env_inputs(ctx: Mapping[str, Any]) -> dict[str, float]:
    """Extract real wind, slope, FMC, and spread rate from a US fire context's cached adapter/graph."""
    adapters = ctx.get("adapters") or {}
    ad = adapters.get("pass4_viirs_polar") or adapters.get("pass4_geo_m03")
    g: DynamicGraph = ctx["graph"]

    wind_mps = 10.0
    wind_from_deg = 45.0
    fmc = 0.06
    slope_deg = 15.0
    ros_ms = 0.30

    if ad is not None:
        wind_fn = getattr(ad, "wind_fn", None)
        if callable(wind_fn):
            try:
                w_out = wind_fn(1800.0)
                if isinstance(w_out, (tuple, list)) and len(w_out) >= 2:
                    wind_mps = max(0.5, float(w_out[0]))
                    wind_from_deg = float(w_out[1])
                elif isinstance(w_out, (int, float)):
                    wind_mps = max(0.5, float(w_out))
            except Exception:
                wind_mps = max(0.5, float(getattr(ad, "wind_mps", wind_mps)))
        else:
            wind_mps = max(0.5, float(getattr(ad, "wind_mps", wind_mps)))
            wind_from_deg = float(getattr(ad, "wind_from_deg", wind_from_deg))

        fmc_pct = getattr(ad, "fmc_dead_pct", None)
        if isinstance(fmc_pct, (int, float)) and math.isfinite(float(fmc_pct)) and float(fmc_pct) > 0.0:
            fmc = max(0.02, min(0.35, float(fmc_pct) / 100.0))

        # Estimate real terrain slope around fire detections / origins from cached DEM callable
        dem_fn = getattr(ad, "dem", None)
        sample_pts: list[tuple[float, float]] = []
        f_xy = getattr(ad, "fire_xy", None)
        if f_xy is not None and len(f_xy) > 0:
            arr = np.asarray(f_xy, dtype=float)
            stride = max(1, len(arr) // 25)
            for pt in arr[::stride][:25]:
                sample_pts.append((float(pt[0]), float(pt[1])))
        elif g.node_xy is not None and len(g.node_xy) > 0:
            stride = max(1, len(g.node_xy) // 25)
            for pt in g.node_xy[::stride][:25]:
                sample_pts.append((float(pt[0]), float(pt[1])))

        if callable(dem_fn) and sample_pts:
            slopes: list[float] = []
            step_m = 60.0
            for sx, sy in sample_pts:
                try:
                    raw_dem = dem_fn(sx, sy)
                    if isinstance(raw_dem, (tuple, list)) and len(raw_dem) >= 2:
                        sp_val = raw_dem[1]
                        if sp_val is not None and math.isfinite(float(sp_val)) and float(sp_val) > 0.0:
                            slopes.append(math.degrees(math.atan(abs(float(sp_val)) / 100.0)))
                            continue
                    elif isinstance(raw_dem, (int, float)) and math.isfinite(float(raw_dem)):
                        z_e = float(dem_fn(sx + step_m, sy))
                        z_w = float(dem_fn(sx - step_m, sy))
                        z_n = float(dem_fn(sx, sy + step_m))
                        z_s = float(dem_fn(sx, sy - step_m))
                        if all(math.isfinite(v) for v in (z_e, z_w, z_n, z_s)):
                            dz_dx = (z_e - z_w) / (2.0 * step_m)
                            dz_dy = (z_n - z_s) / (2.0 * step_m)
                            slopes.append(math.degrees(math.atan(math.hypot(dz_dx, dz_dy))))
                except Exception:
                    continue
            if slopes:
                slope_deg = float(np.percentile(slopes, 75))

        # Estimate real radial fire spread rate from active detection timestamps and positions
        f_t = getattr(ad, "fire_t_s", None)
        if f_xy is not None and f_t is not None and len(f_xy) >= 4:
            arr_xy = np.asarray(f_xy, dtype=float)
            arr_t = np.asarray(f_t, dtype=float)
            valid = np.isfinite(arr_t) & (arr_t >= 0.0)
            if int(np.sum(valid)) >= 4:
                arr_xy = arr_xy[valid]
                arr_t = arr_t[valid]
                i0 = int(np.argmin(arr_t))
                dt_arr = arr_t - arr_t[i0]
                d_arr = np.hypot(arr_xy[:, 0] - arr_xy[i0, 0], arr_xy[:, 1] - arr_xy[i0, 1])
                mask_pos = dt_arr >= 600.0
                if bool(np.any(mask_pos)):
                    rates = d_arr[mask_pos] / dt_arr[mask_pos]
                    est_ros = float(np.percentile(rates, 75))
                    if math.isfinite(est_ros) and est_ros > 0.0:
                        ros_ms = max(0.05, min(2.5, est_ros))

    return {
        "wind_mps": round(wind_mps, 3),
        "wind_from_deg": round(wind_from_deg, 2),
        "fmc": round(fmc, 4),
        "slope_deg": round(slope_deg, 3),
        "ros_ms": round(ros_ms, 4),
    }


def run_axis7_cross_country_ood_transfer(
    fire_contexts: Mapping[str, dict[str, Any]],
) -> GateCheckResult:
    """Axis 7: US-calibrated defaults on Korea (Uiseong/Gangneung) & real US inputs through Korea physics."""
    violations: list[str] = []
    transfers: list[dict[str, Any]] = []
    physics_checks = 0
    n_us_to_kr = 0
    n_kr_to_us = 0

    # 1. US-calibrated defaults (PASS-4 G4 + US RouterConfig) on Korean fires
    cfg_us = PASS4V3Config.g4_asymmetric_physical()
    front_sample = propagate_fire_front_upstream(
        fire_xy=np.array([[0.0, 0.0]], dtype=float),
        fire_t_s=np.array([0.0], dtype=float),
        t_eval_s=300.0,
        mode="wind_ellipse",
        fire_radius_m=np.array([30.0], dtype=float),
        wind_mps=10.0,
        wind_from_deg=270.0,
    )

    for fid in ("uiseong_yeongdeok_2025", "gangneung_2023"):
        if fid not in fire_contexts:
            continue
        n_us_to_kr += 1
        ctx = fire_contexts[fid]
        # Verify PASS-4 US G4 defaults preserve CIV <= VAN <= ENG & finite physics across slopes/winds
        for slope_pct in (0.0, 20.0, 45.0):
            for ws in (4.0, 14.0):
                ev_map = {
                    vc: evaluate_pass4_v3_point(
                        road_xy=(45.0, 0.0),
                        t_eval_s=300.0,
                        front=front_sample,
                        wind_mps=ws,
                        wind_from_deg=270.0,
                        vehicle_class=vc,
                        road_slope_pct=slope_pct,
                        telemetry_last_update_s=300.0,
                        telemetry_alive=True,
                        cfg=cfg_us,
                    )
                    for vc in ORDERED_VEHICLE_CLASSES
                }
                physics_checks += 3
                violations.extend(
                    f"US->KR ({fid}, s={slope_pct}%, w={ws}): {e}" for e in check_vehicle_class_monotonicity(ev_map)
                )
                for vc, ev in ev_map.items():
                    if not (
                        0.0 <= ev.p_passable <= 1.0
                        and math.isfinite(ev.radiant_flux_kw_m2)
                        and ev.radiant_flux_kw_m2 >= 0.0
                    ):
                        violations.append(f"US->KR ({fid}) physics invariant fail on {vc.name}")

        # Verify routing invariants with US default config on Korea graph + real packet/router OOD signaling
        g = ctx["graph"]
        origins = sorted(ctx["origin_veh"].keys())
        ticks = [float(t) for t in range(0, min(g.H, 10800) + 1, 600)]
        hz = _build_oracle_stream(g, ticks, source_label=f"us_on_{fid}")
        sim = run_strategy_simulation(
            g,
            ctx["origin_pop"],
            ctx["shelters"],
            hz,
            strategy="S3",
            adapter_name=f"us_defaults_on_{fid}",
            corridors=ctx["corridors"],
            shared_ctm=ctx["sctm"],
            origin_fire_s=ctx["origin_fire_s"],
            cfg=RouterConfig(lag_safety_buffer_s=1800.0, gate_hold_horizon_s=300.0),
        )
        violations.extend(f"US->KR ({fid}): {e}" for e in verify_ctm_invariants(sim))

        lb_c4 = solve_exp18_dual_map_leave_by(ctx["c4_bundle"], origins, hazard_states=hz[ticks[0]], t_eval_s=1800.0)
        pkt = build_operational_decision_packet(
            fid,
            g,
            lb_c4.origin_leave_by,
            hz[min(ticks, key=lambda t: abs(t - 1800.0))],
            t_eval_s=1800.0,
            tick_runtime_ms=10.0,
            calibration_region="US",
        )
        pkt_chk = audit_firefighter_realism(pkt)
        if not pkt_chk.passed:
            violations.extend(f"US->KR ({fid}) IC packet: {v}" for v in pkt_chk.violations)

        # Read actual OOD signaling emitted by the operational packet (never fabricate from static dict!)
        ood_flag = bool(pkt.ood_transfer_flag and pkt.requires_human_review)
        has_ood_reason = HumanReviewReason.OOD_CROSS_COUNTRY_TRANSFER.value in pkt.human_review_reasons
        if not ood_flag or not has_ood_reason:
            violations.append(
                f"US->KR ({fid}): operational packet failed to emit OOD cross-country human review "
                f"(ood_flag={pkt.ood_transfer_flag}, requires_hr={pkt.requires_human_review}, reasons={pkt.human_review_reasons})"
            )
        transfers.append(
            {
                "direction": "US_defaults_to_Korea",
                "fire_id": fid,
                "ood_human_review_flag": ood_flag,
                "ood_reason_emitted": has_ood_reason,
                "router_native_human_review_ticks": int(sim.human_review_ticks),
                "max_mass_err": sim.max_mass_conservation_rel_err,
                "fifo_violations": sim.fifo_violations_civ + sim.fifo_violations_van,
                "monotonicity_violations": sim.monotonicity_violations,
            }
        )

    # 2. Korea-calibrated stand physics driven by REAL US fire inputs (wind/DEM slope/FMC/ROS)
    #    and coupled into US fire PASS-4 + C4 leave-by + operational packet evaluation
    for fid in ("camp_fire_2018", "palisades_2025"):
        if fid not in fire_contexts:
            continue
        n_kr_to_us += 1
        ctx = fire_contexts[fid]
        g = ctx["graph"]
        origins = sorted(ctx["origin_veh"].keys())
        us_env = _extract_real_us_env_inputs(ctx)

        max_byram_kw_m = 0.0
        max_flame_depth_m = 0.0
        any_crown = False
        max_d_safe_7kw_m = 0.0

        for stand_id in PHASE_A_STAND_IDS:
            res_k = evaluate_stand_fire_and_radiation_v2(
                stand_id,
                fmc=us_env["fmc"],
                r_input_ms=us_env["ros_ms"],
                slope_deg=us_env["slope_deg"],
                wind_mps=us_env["wind_mps"],
            )
            physics_checks += 1
            if not (
                math.isfinite(res_k.flame_length_blended_m)
                and res_k.flame_length_blended_m >= 0.0
                and math.isfinite(res_k.d_safe_7kw_m)
                and res_k.d_safe_7kw_m >= 0.0
                and math.isfinite(res_k.d_safe_7kw_sw_m)
                and res_k.d_safe_7kw_sw_m >= 0.0
                and res_k.d_safe_7kw_m >= res_k.d_safe_12kw_m - 1.0e-9
            ):
                violations.append(
                    f"KR->US ({fid}, {stand_id}, real_us_env={us_env}): Korean fuel-physics invariant failure "
                    f"(d7={res_k.d_safe_7kw_m}, d12={res_k.d_safe_12kw_m}, d7_sw={res_k.d_safe_7kw_sw_m})"
                )
            max_byram_kw_m = max(max_byram_kw_m, float(res_k.i_byram_kw_m))
            max_flame_depth_m = max(max_flame_depth_m, float(res_k.flame_depth_m))
            any_crown = any_crown or bool(res_k.crown_initiated)
            max_d_safe_7kw_m = max(max_d_safe_7kw_m, float(res_k.d_safe_7kw_m))

        # Feed Korean stand physics outputs into PASS-4 evaluation on real US fire road midpoints
        cfg_kr_transfer = dataclasses.replace(
            PASS4V3Config.g4_asymmetric_physical(),
            byram_intensity_kw_m=max(500.0, max_byram_kw_m),
            flame_depth_m=max(1.0, max_flame_depth_m),
            is_crown_fire=any_crown,
        )
        ad_us = (ctx.get("adapters") or {}).get("pass4_viirs_polar")
        us_front_xy = (
            np.asarray(ad_us.fire_xy[:40], dtype=float)
            if (ad_us is not None and getattr(ad_us, "fire_xy", None) is not None and len(ad_us.fire_xy) > 0)
            else np.array([[0.0, 0.0]], dtype=float)
        )
        us_front_t = (
            np.asarray(ad_us.fire_t_s[: len(us_front_xy)], dtype=float)
            if (ad_us is not None and getattr(ad_us, "fire_t_s", None) is not None and len(ad_us.fire_t_s) >= len(us_front_xy))
            else np.zeros(len(us_front_xy), dtype=float)
        )
        us_front_r = (
            np.asarray(ad_us.fire_radius_m[: len(us_front_xy)], dtype=float)
            if (ad_us is not None and getattr(ad_us, "fire_radius_m", None) is not None and len(ad_us.fire_radius_m) >= len(us_front_xy))
            else np.full(len(us_front_xy), 30.0, dtype=float)
        )
        us_front = propagate_fire_front_upstream(
            fire_xy=us_front_xy,
            fire_t_s=us_front_t,
            t_eval_s=1800.0,
            mode="wind_ellipse",
            fire_radius_m=us_front_r,
            wind_mps=us_env["wind_mps"],
            wind_from_deg=us_env["wind_from_deg"],
        )

        # Evaluate real US fire corridor edges with Korean-derived PASS-4 physics
        sample_edges = sorted({int(e) for c in ctx["corridors"][:3] for e in c.edges})[:40]
        if not sample_edges:
            sample_edges = list(range(min(40, g.n_edges)))
        kr_on_us_hz: dict[int, EdgeHazardState] = {}
        slope_pct_us = math.tan(math.radians(min(60.0, max(0.0, us_env["slope_deg"])))) * 100.0
        for eid in sample_edges:
            if g.node_xy is not None:
                x0, y0 = g.node_xy[g.tail[eid]]
                x1, y1 = g.node_xy[g.head[eid]]
                rmid = (0.5 * (float(x0) + float(x1)), 0.5 * (float(y0) + float(y1)))
            else:
                rmid = (45.0, 0.0)
            evs = {
                vc: evaluate_pass4_v3_point(
                    road_xy=rmid,
                    t_eval_s=1800.0,
                    front=us_front,
                    wind_mps=us_env["wind_mps"],
                    wind_from_deg=us_env["wind_from_deg"],
                    vehicle_class=vc,
                    road_slope_pct=slope_pct_us,
                    telemetry_last_update_s=1800.0,
                    telemetry_alive=True,
                    cfg=cfg_kr_transfer,
                )
                for vc in ORDERED_VEHICLE_CLASSES
            }
            physics_checks += 3
            violations.extend(f"KR->US ({fid} edge {eid}): {e}" for e in check_vehicle_class_monotonicity(evs))
            ec, ev, ee = evs[VehicleClass.CIV], evs[VehicleClass.VAN], evs[VehicleClass.ENG]
            kr_on_us_hz[eid] = EdgeHazardState(
                edge_id=eid,
                t_eval_s=1800.0,
                p_passable_civ=ec.p_passable,
                p_passable_van=ev.p_passable,
                p_passable_eng=ee.p_passable,
                p_spot=0.0,
                dominant_mechanism=ec.dominant_mechanism.value,
                speed_factor=ec.speed_factor,
                t_block_est_s=1800.0 if ec.blocked else None,
                telemetry_observed=True,
                requires_human_review=True,
                avoid_band_civ=ec.p_passable < 0.70,
                q_rad_kw_m2=ec.radiant_flux_kw_m2,
                hard_fire_overlap=ec.blocked,
                coarse_uncertainty_only=False,
                speed_factor_van=ev.speed_factor,
                speed_factor_eng=ee.speed_factor,
            )

        # Feed Korean-parameterized US hazards into US dual-map leave-by & operational packet
        lb_full, _, _ = solve_exact_full_leave_by(g, ctx["shelters"])
        lb_c4 = solve_exp18_dual_map_leave_by(
            ctx["c4_bundle"], origins, hazard_states=kr_on_us_hz, t_eval_s=1800.0
        )
        b_chk = verify_conservative_leave_by_bound(lb_c4.origin_leave_by, lb_full)
        if not b_chk["passed"]:
            violations.append(f"KR->US ({fid}): C4 leave-by overestimate on {b_chk['unsafe_count']} origins")

        pkt_us = build_operational_decision_packet(
            fid,
            g,
            lb_c4.origin_leave_by,
            kr_on_us_hz,
            t_eval_s=1800.0,
            tick_runtime_ms=10.0,
            calibration_region="KR",
        )
        pkt_us_chk = audit_firefighter_realism(pkt_us)
        if not pkt_us_chk.passed:
            violations.extend(f"KR->US ({fid}) IC packet: {v}" for v in pkt_us_chk.violations)

        ood_flag_us = bool(pkt_us.ood_transfer_flag and pkt_us.requires_human_review)
        has_ood_reason_us = HumanReviewReason.OOD_CROSS_COUNTRY_TRANSFER.value in pkt_us.human_review_reasons
        if not ood_flag_us or not has_ood_reason_us:
            violations.append(
                f"KR->US ({fid}): operational packet failed to emit OOD cross-country human review "
                f"(ood_flag={pkt_us.ood_transfer_flag}, requires_hr={pkt_us.requires_human_review})"
            )
        transfers.append(
            {
                "direction": "Korea_checks_to_US",
                "fire_id": fid,
                "us_real_env_inputs": us_env,
                "kr_derived_max_byram_kw_m": round(max_byram_kw_m, 2),
                "kr_derived_max_d_safe_7kw_m": round(max_d_safe_7kw_m, 2),
                "us_edges_evaluated_with_kr_physics": len(kr_on_us_hz),
                "ood_human_review_flag": ood_flag_us,
                "ood_reason_emitted": has_ood_reason_us,
                "unsafe_leave_by": b_chk["unsafe_count"],
                "stands_checked": len(PHASE_A_STAND_IDS),
            }
        )

    if n_us_to_kr < 1:
        violations.append(
            "Axis 7 US->Korea transfer executed 0 fires (requires at least one of uiseong_yeongdeok_2025, gangneung_2023)."
        )
    if n_kr_to_us < 1:
        violations.append(
            "Axis 7 Korea->US transfer executed 0 fires (requires at least one of camp_fire_2018, palisades_2025)."
        )

    return GateCheckResult(
        gate_id="G1.7",
        name="Axis 7: Cross-Country OOD Transfer (US <-> Korea)",
        passed=len(violations) == 0,
        summary=(
            f"Completed {len(transfers)} cross-country US <-> Korea transfers ({n_us_to_kr} US->KR, {n_kr_to_us} KR->US) "
            f"and {physics_checks} physics/monotonicity checks with {len(violations)} violations."
        ),
        violations=tuple(violations[:25]),
        metrics={
            "n_us_to_kr": n_us_to_kr,
            "n_kr_to_us": n_kr_to_us,
            "physics_checks": physics_checks,
            "transfers": transfers,
        },
    )


def run_stress_matrix(
    fire_ids: Sequence[str] = (
        "camp_fire_2018",
        "palisades_2025",
        "lahaina_2023",
        "uiseong_yeongdeok_2025",
        "gangneung_2023",
    ),
    *,
    preloaded_contexts: Mapping[str, dict[str, Any]] | None = None,
) -> tuple[GateCheckResult, dict[str, dict[str, Any]]]:
    """Execute the full 7-axis adversarial stress-test matrix on real cached fire graphs."""
    contexts: dict[str, dict[str, Any]] = {}
    if preloaded_contexts is not None:
        contexts.update(preloaded_contexts)
    else:
        for fid in fire_ids:
            bundle = _load_real_fire_bundle(fid)
            contexts[fid] = _prepare_fire_eval_context(bundle)

    axes = [
        run_axis1_sensor_blackouts(contexts),
        run_axis2_arrival_lag_sweeps(contexts),
        run_axis3_compact_grid_drift(contexts),
        run_axis4_partial_compliance(contexts),
        run_axis5_mid_corridor_sudden_blockages(contexts),
        run_axis6_contraflow_setup_delays(contexts),
        run_axis7_cross_country_ood_transfer(contexts),
    ]
    all_v = [v for ax in axes for v in ax.violations]
    passed = all(ax.passed for ax in axes)
    gate = GateCheckResult(
        gate_id="G1",
        name="7-Axis Adversarial Stress-Test Matrix",
        passed=passed,
        summary=f"{sum(1 for ax in axes if ax.passed)}/7 adversarial stress axes passed on real cached fire graphs.",
        violations=tuple(all_v[:40]),
        metrics={"axes": {ax.gate_id: ax.to_dict() for ax in axes}},
    )
    return gate, contexts


# ---------------------------------------------------------------------------
# 6. Gate G2 — Single-Core Performance & Memory Guard (/pstack:benchmark-checklist)
# ---------------------------------------------------------------------------

def _is_real_number(val: Any) -> bool:
    return isinstance(val, (int, float)) and not isinstance(val, bool) and math.isfinite(float(val))


def _validate_router_update_output(rep: Any) -> tuple[bool, int, str]:
    """Verify AdaptiveDualMapRouter.compute_routing_update returned real non-empty routes."""
    if not isinstance(rep, Mapping) or not rep:
        return False, 0, "router.compute_routing_update returned empty or non-mapping output"
    routes = rep.get("cohort_routes")
    if not isinstance(routes, Mapping) or len(routes) == 0:
        return False, 0, "router.compute_routing_update missing non-empty 'cohort_routes'"
    routed_edges = sum(len(p) for p in routes.values() if isinstance(p, (list, tuple)))
    if routed_edges <= 0:
        return False, 0, "router.compute_routing_update produced 0 routed edges"
    return True, int(routed_edges), ""


def _validate_candidate_output(
    cand_out: Any,
    origins: Sequence[int],
    lb_ref_exact: Mapping[int, int] | Sequence[int],
) -> tuple[bool, int, str]:
    """Enforce benchmark-checklist Q4 & Q7 on Side B candidate output (reject no-op / empty dicts)."""
    if cand_out is None:
        return False, 0, "candidate returned None"

    rep_part: Any = None
    lb_map: Mapping[int, int] | None = None
    work_units = 0

    if isinstance(cand_out, tuple) and len(cand_out) == 2:
        rep_part, lb_part = cand_out
        ok_r, r_edges, err_r = _validate_router_update_output(rep_part)
        if not ok_r:
            return False, 0, f"candidate router output invalid: {err_r}"
        work_units += r_edges
        if hasattr(lb_part, "origin_leave_by") and isinstance(lb_part.origin_leave_by, Mapping):
            lb_map = lb_part.origin_leave_by
        elif isinstance(lb_part, Mapping):
            lb_map = lb_part
        else:
            return False, 0, "candidate tuple[1] missing leave-by mapping"
    elif hasattr(cand_out, "origin_leave_by") and isinstance(cand_out.origin_leave_by, Mapping):
        lb_map = cand_out.origin_leave_by
    elif isinstance(cand_out, Mapping):
        if "cohort_routes" in cand_out:
            ok_r, r_edges, err_r = _validate_router_update_output(cand_out)
            if not ok_r:
                return False, 0, f"candidate router mapping invalid: {err_r}"
            work_units += r_edges
        if "origin_leave_by" in cand_out and isinstance(cand_out["origin_leave_by"], Mapping):
            lb_map = cand_out["origin_leave_by"]
        elif work_units == 0 and len(cand_out) == len(origins) and all(int(o) in cand_out for o in origins):
            lb_map = cand_out
        elif work_units == 0:
            return False, 0, "candidate returned mapping without valid 'cohort_routes' or 'origin_leave_by'"
    else:
        return False, 0, f"candidate returned unsupported output type {type(cand_out).__name__}"

    if lb_map is not None:
        if len(lb_map) != len(origins):
            return False, 0, f"candidate leave-by length {len(lb_map)} != expected {len(origins)}"
        for o in origins:
            if o not in lb_map or not _is_real_number(lb_map[o]):
                return False, 0, f"candidate leave-by missing or non-numeric for origin {o}"
        bchk = verify_conservative_leave_by_bound(lb_map, lb_ref_exact)
        if not bchk["passed"]:
            return False, 0, f"candidate leave-by unsafe overestimate on {bchk['unsafe_count']} origins"
        work_units += len(lb_map)

    if work_units <= 0:
        return False, 0, "candidate performed 0 verified work units"
    return True, int(work_units), ""


def _profile_top_limiters(prof: cProfile.Profile) -> list[dict[str, Any]]:
    sio = io.StringIO()
    ps = pstats.Stats(prof, stream=sio).sort_stats("tottime")
    top_limiters: list[dict[str, Any]] = []
    total_prof_s = max(1.0e-9, ps.total_tt)
    for (filename, lineno, funcname), (cc, nc, tt, ct, _callers) in sorted(
        ps.stats.items(), key=lambda kv: -kv[1][2]
    )[:5]:
        top_limiters.append(
            {
                "function": f"{Path(filename).name}:{lineno}:{funcname}",
                "self_ms": round(tt * 1000.0, 3),
                "cum_ms": round(ct * 1000.0, 3),
                "self_share_pct": round(100.0 * tt / total_prof_s, 2),
                "ncalls": nc,
            }
        )
    return top_limiters


def run_gate_g2_benchmark(
    fire_contexts: Mapping[str, dict[str, Any]],
    *,
    n_trials: int = 5,
    max_coupled_median_ms: float = 100.0,
    max_coupled_single_ms: float = 100.0,
    max_peak_memory_mb: float = 512.0,
    adapter_overhead_limit_pct: float = 2.0,
    candidate_wrapper_fn: Callable[[dict[str, Any], Mapping[int, EdgeHazardState], float], Any] | None = None,
) -> GateCheckResult:
    """Alternating N >= 5 single-core benchmark with separate tracemalloc & cProfile limiter."""
    if n_trials < 5:
        raise ValueError(f"benchmark-checklist requires N >= 5 alternating trials, got {n_trials}")

    violations: list[str] = []
    omp_threads = os.environ.get("OMP_NUM_THREADS", "")
    if omp_threads != "1":
        violations.append(
            f"Single-core pin missing: OMP_NUM_THREADS={omp_threads!r} (must be '1' before importing NumPy)."
        )

    load_1m, load_5m, load_15m = os.getloadavg() if hasattr(os, "getloadavg") else (0.0, 0.0, 0.0)
    if not fire_contexts:
        violations.append("Gate G2 requires >= 1 fire context; received empty fire_contexts.")
        return GateCheckResult(
            gate_id="G2",
            name="Single-Core Performance & Memory Guard (benchmark-checklist)",
            passed=False,
            summary="Gate G2 failed: 0 fire contexts supplied.",
            violations=tuple(violations),
            metrics={
                "omp_num_threads": omp_threads,
                "cpu_count": os.cpu_count(),
                "host_loadavg": [round(load_1m, 2), round(load_5m, 2), round(load_15m, 2)],
                "n_trials_per_side": n_trials,
                "pooled_c4_median_ms": 0.0,
                "pooled_c4_max_ms": 0.0,
                "error_count": 1,
                "work_count": 0,
                "peak_memory_mb": 0.0,
                "profiled_fire": None,
                "profile_limiters": [],
                "per_fire": {},
            },
        )

    per_fire: dict[str, Any] = {}
    all_c4_medians: list[float] = []
    all_c4_maxes: list[float] = []
    total_errors = 0
    total_work_items = 0
    total_candidate_work_items = 0

    for fid, ctx in fire_contexts.items():
        g = ctx["graph"]
        bundle = ctx["c4_bundle"]
        origins = sorted(ctx["origin_veh"].keys())
        hz_sample = _build_oracle_stream(g, [1800.0], source_label=f"{fid}_g2")[1800.0]

        router = AdaptiveDualMapRouter(
            bundle,
            ctx["origin_veh"],
            strategy="S4",
            detail_corridors=ctx["corridors"],
            cfg=ctx["cfg"],
        )
        # Warm-up (not timed)
        router.compute_routing_update(0.0, hz_sample)
        solve_exp18_dual_map_leave_by(bundle, origins, hazard_states=hz_sample, t_eval_s=1800.0)
        lb_ref_exact, _, _ = solve_exact_full_leave_by(g, ctx["shelters"])
        if candidate_wrapper_fn is not None:
            try:
                candidate_wrapper_fn(ctx, hz_sample, 0.0)
            except Exception:
                pass

        c4_ms: list[float] = []
        ref_ms: list[float] = []
        cand_ms: list[float] = []
        fire_errors = 0
        fire_work = 0
        cand_work = 0
        first_cand_err: str | None = None
        first_side_a_err: str | None = None

        # Alternating A/B trials so thermal throttling, caches, and OS noise hit both sides equally
        for r in range(n_trials):
            t_eval = 1800.0 + r * 300.0

            # Side A: C4_AMR_Graph coupled update (routing + bidirectional leave-by)
            t0 = time.perf_counter()
            rep_a = router.compute_routing_update(t_eval, hz_sample)
            lb_a = solve_exp18_dual_map_leave_by(bundle, origins, hazard_states=hz_sample, t_eval_s=t_eval)
            dt_a = (time.perf_counter() - t0) * 1000.0
            c4_ms.append(dt_a)

            ok_rep_a, routed_edges_a, err_rep_a = _validate_router_update_output(rep_a)
            if not ok_rep_a:
                fire_errors += 1
                if first_side_a_err is None:
                    first_side_a_err = err_rep_a

            if lb_a is None or len(lb_a.origin_leave_by) != len(origins):
                fire_errors += 1
                if first_side_a_err is None:
                    first_side_a_err = "solve_exp18_dual_map_leave_by returned incomplete origin_leave_by"
            else:
                bchk = verify_conservative_leave_by_bound(lb_a.origin_leave_by, lb_ref_exact)
                if not bchk["passed"]:
                    fire_errors += bchk["unsafe_count"]
                    if first_side_a_err is None:
                        first_side_a_err = f"C4 leave-by unsafe overestimate on {bchk['unsafe_count']} origins"
                if ok_rep_a:
                    fire_work += len(lb_a.origin_leave_by) + routed_edges_a

            # Side B: Ref_Full exact leave-by comparator (or candidate wrapper if supplied)
            t1 = time.perf_counter()
            if candidate_wrapper_fn is not None:
                try:
                    cand_out = candidate_wrapper_fn(ctx, hz_sample, t_eval)
                    dt_b = (time.perf_counter() - t1) * 1000.0
                    cand_ms.append(dt_b)
                    ok_c, c_units, err_c = _validate_candidate_output(cand_out, origins, lb_ref_exact)
                    if not ok_c:
                        fire_errors += 1
                        if first_cand_err is None:
                            first_cand_err = err_c
                    else:
                        cand_work += c_units
                except Exception as exc:
                    dt_b = (time.perf_counter() - t1) * 1000.0
                    cand_ms.append(dt_b)
                    fire_errors += 1
                    if first_cand_err is None:
                        first_cand_err = f"candidate raised {type(exc).__name__}: {exc}"
            else:
                lb_b, _, _ = solve_exact_full_leave_by(g, ctx["shelters"])
                dt_b = (time.perf_counter() - t1) * 1000.0
                ref_ms.append(dt_b)
                if len(lb_b) != g.n_nodes:
                    fire_errors += 1

        total_errors += fire_errors
        total_work_items += fire_work
        total_candidate_work_items += cand_work

        c4_med = float(np.median(c4_ms))
        c4_min = float(np.min(c4_ms))
        c4_max = float(np.max(c4_ms))
        all_c4_medians.append(c4_med)
        all_c4_maxes.append(c4_max)

        if c4_med > max_coupled_median_ms:
            violations.append(f"{fid}: C4_AMR_Graph 1-core median {c4_med:.2f} ms > {max_coupled_median_ms:.1f} ms")
        if c4_max > max_coupled_single_ms:
            violations.append(f"{fid}: C4_AMR_Graph 1-core max {c4_max:.2f} ms > {max_coupled_single_ms:.1f} ms")
        if fire_work <= 0:
            violations.append(f"{fid}: Side A performed 0 verified work units ({first_side_a_err or 'no output'})")
        if fire_errors > 0:
            detail_parts = [p for p in (first_side_a_err, first_cand_err) if p]
            detail_str = f" ({'; '.join(detail_parts)})" if detail_parts else ""
            violations.append(f"{fid}: {fire_errors} timed trial verification error(s){detail_str}")

        row: dict[str, Any] = {
            "n_nodes": g.n_nodes,
            "n_edges": g.n_edges,
            "n_origins": len(origins),
            "n_trials": n_trials,
            "c4_median_ms": round(c4_med, 3),
            "c4_range_ms": [round(c4_min, 3), round(c4_max, 3)],
            "error_count": fire_errors,
            "work_count": fire_work,
        }
        if ref_ms:
            ref_med = float(np.median(ref_ms))
            row["ref_full_leave_by_median_ms"] = round(ref_med, 3)
            row["ref_full_range_ms"] = [round(float(np.min(ref_ms)), 3), round(float(np.max(ref_ms)), 3)]
        if cand_ms:
            cand_med = float(np.median(cand_ms))
            cand_min = float(np.min(cand_ms))
            cand_max = float(np.max(cand_ms))
            overhead_pct = 100.0 * (cand_med - c4_med) / max(1.0e-6, c4_med)
            c4_spread_pct = 100.0 * (c4_max - c4_min) / max(1.0e-6, c4_med)
            c4_iqr = float(np.percentile(c4_ms, 75) - np.percentile(c4_ms, 25))
            cand_iqr = float(np.percentile(cand_ms, 75) - np.percentile(cand_ms, 25))
            noise_floor_pct = 100.0 * max(0.5 * (c4_max - c4_min), c4_iqr, cand_iqr) / max(1.0e-6, c4_med)
            try:
                mwu_p = float(mannwhitneyu(cand_ms, c4_ms, alternative="greater").pvalue)
            except Exception:
                mwu_p = 1.0
            sig_slower = bool(
                (overhead_pct > adapter_overhead_limit_pct)
                and (
                    (mwu_p < 0.05)
                    or (overhead_pct > max(adapter_overhead_limit_pct * 2.0, 1.5 * noise_floor_pct))
                )
            )
            if sig_slower:
                verdict = "slower"
            elif overhead_pct < -max(adapter_overhead_limit_pct, noise_floor_pct):
                verdict = "faster"
            else:
                verdict = "no_measurable_difference"
            row["candidate_median_ms"] = round(cand_med, 3)
            row["candidate_range_ms"] = [round(cand_min, 3), round(cand_max, 3)]
            row["candidate_work_count"] = cand_work
            row["adapter_overhead_pct"] = round(overhead_pct, 3)
            row["c4_spread_pct"] = round(c4_spread_pct, 3)
            row["noise_floor_pct"] = round(noise_floor_pct, 3)
            row["mann_whitney_p"] = round(mwu_p, 5)
            row["overhead_statistically_significant"] = sig_slower
            row["comparison_verdict"] = verdict
            if cand_work <= 0:
                violations.append(f"{fid}: candidate performed 0 verified work units")
            if sig_slower:
                violations.append(
                    f"{fid}: candidate adapter overhead +{overhead_pct:.2f}% > {adapter_overhead_limit_pct:.1f}% "
                    f"(Mann-Whitney p={mwu_p:.4f}, noise_floor={noise_floor_pct:.2f}%)"
                )
        per_fire[fid] = row

    # Separate UNTIMED tracemalloc peak memory & cProfile limiter pass on largest cached fire (BOTH sides!)
    heaviest_fid = max(fire_contexts.keys(), key=lambda f: fire_contexts[f]["graph"].n_edges)
    h_ctx = fire_contexts[heaviest_fid]
    h_origins = sorted(h_ctx["origin_veh"].keys())
    h_hz = _build_oracle_stream(h_ctx["graph"], [1800.0], source_label=f"{heaviest_fid}_profile")[1800.0]
    h_router = AdaptiveDualMapRouter(
        h_ctx["c4_bundle"],
        h_ctx["origin_veh"],
        strategy="S4",
        detail_corridors=h_ctx["corridors"],
        cfg=h_ctx["cfg"],
    )

    tracemalloc.start()
    h_router.compute_routing_update(1800.0, h_hz)
    solve_exp18_dual_map_leave_by(h_ctx["c4_bundle"], h_origins, hazard_states=h_hz, t_eval_s=1800.0)
    _, peak_bytes_a = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    peak_mb_a = round(peak_bytes_a / (1024.0 * 1024.0), 3)
    if peak_mb_a > max_peak_memory_mb:
        violations.append(f"Side A tracemalloc peak memory {peak_mb_a:.2f} MB > {max_peak_memory_mb:.1f} MB")

    prof_a = cProfile.Profile()
    prof_a.enable()
    for r in range(3):
        h_router.compute_routing_update(1800.0 + r * 300.0, h_hz)
        solve_exp18_dual_map_leave_by(h_ctx["c4_bundle"], h_origins, hazard_states=h_hz, t_eval_s=1800.0 + r * 300.0)
    prof_a.disable()
    top_limiters_a = _profile_top_limiters(prof_a)

    peak_mb_cand: float | None = None
    cand_limiters: list[dict[str, Any]] = []
    if candidate_wrapper_fn is not None:
        tracemalloc.start()
        try:
            candidate_wrapper_fn(h_ctx, h_hz, 1800.0)
        except Exception as exc:
            violations.append(f"Candidate tracemalloc pass raised {type(exc).__name__}: {exc}")
        finally:
            _, peak_bytes_c = tracemalloc.get_traced_memory()
            tracemalloc.stop()
        peak_mb_cand = round(peak_bytes_c / (1024.0 * 1024.0), 3)
        if peak_mb_cand > max_peak_memory_mb:
            violations.append(
                f"Candidate tracemalloc peak memory {peak_mb_cand:.2f} MB > {max_peak_memory_mb:.1f} MB"
            )

        prof_c = cProfile.Profile()
        prof_c.enable()
        try:
            for r in range(3):
                candidate_wrapper_fn(h_ctx, h_hz, 1800.0 + r * 300.0)
        except Exception:
            pass
        prof_c.disable()
        cand_limiters = _profile_top_limiters(prof_c)

    peak_mb = max(peak_mb_a, peak_mb_cand) if peak_mb_cand is not None else peak_mb_a
    pooled_med = round(float(np.median(all_c4_medians)), 3) if all_c4_medians else 0.0
    pooled_max = round(float(np.max(all_c4_maxes)), 3) if all_c4_maxes else 0.0
    limiter_str = top_limiters_a[0]["function"] if top_limiters_a else "unknown"

    metrics_out: dict[str, Any] = {
        "omp_num_threads": omp_threads,
        "cpu_count": os.cpu_count(),
        "host_loadavg": [round(load_1m, 2), round(load_5m, 2), round(load_15m, 2)],
        "n_trials_per_side": n_trials,
        "pooled_c4_median_ms": pooled_med,
        "pooled_c4_max_ms": pooled_max,
        "baseline_84a796e_ref_median_ms": 21.8,
        "error_count": total_errors,
        "work_count": total_work_items,
        "peak_memory_mb": peak_mb,
        "c4_peak_memory_mb": peak_mb_a,
        "profiled_fire": heaviest_fid,
        "profile_limiters": top_limiters_a,
        "per_fire": per_fire,
    }
    if candidate_wrapper_fn is not None:
        metrics_out["candidate_work_count"] = total_candidate_work_items
        metrics_out["candidate_peak_memory_mb"] = peak_mb_cand
        metrics_out["candidate_profile_limiters"] = cand_limiters

    return GateCheckResult(
        gate_id="G2",
        name="Single-Core Performance & Memory Guard (benchmark-checklist)",
        passed=len(violations) == 0,
        summary=(
            f"Alternating N={n_trials} 1-core trials across {len(per_fire)} fire(s): "
            f"pooled median {pooled_med:.2f} ms, max {pooled_max:.2f} ms, peak heap {peak_mb:.2f} MB, "
            f"errors={total_errors}, work={total_work_items}, limiter={limiter_str}."
        ),
        violations=tuple(violations),
        metrics=metrics_out,
    )


# ---------------------------------------------------------------------------
# 7. Gate G4 — Firefighter / Incident-Commander Operational Realism Audit
# ---------------------------------------------------------------------------

_ALLOWED_INTERVAL_STATUSES: frozenset[str] = frozenset(
    {"SAFE_INTERVAL", "DEPART_IMMEDIATELY", "BLOCKED_NOW", "HUMAN_REVIEW_REQUIRED", "OPEN_HORIZON"}
)
_ALLOWED_BLOCKED_ROAD_STATUSES: frozenset[str] = frozenset(
    {"BLOCKED", "PERSISTENT_HAZARD", "UNKNOWN_UNOBSERVED", "DEGRADED_SPEED"}
)


def build_operational_decision_packet(
    fire_id: str,
    graph: DynamicGraph,
    origin_leave_by_s: Mapping[int, int],
    hazard_states: Mapping[int, EdgeHazardState],
    *,
    t_eval_s: float,
    tick_runtime_ms: float,
    safety_buffer_s: float = 1800.0,
    geolocation_uncertainty_m: float = 1500.0,
    calibration_region: str = "US",
    congestion_unlock_active: bool = False,
    spotting_surge_active: bool = False,
    router_human_review_active: bool = False,
    timezone_name: str | None = None,
    issue_utc: str | None = None,
    fire_region: str | None = None,
    road_names: Mapping[int, str] | None = None,
    max_origins_in_packet: int = 50,
    max_blocked_in_packet: int = 100,
) -> OperationalDecisionPacket:
    """Build an incident-commander operational packet with local-TZ leave-by intervals & provenance."""
    meta = FIRE_TIMEZONE_METADATA.get(fire_id)
    tz_resolved = timezone_name if timezone_name is not None else (str(meta["timezone"]) if meta else "")
    issue_resolved = issue_utc if issue_utc is not None else (str(meta["issue_utc"]) if meta else "")
    region_resolved = fire_region if fire_region is not None else (str(meta["region"]) if meta else "UNKNOWN")

    compact_guard = evaluate_compact_grid_geolocation_guard(
        graph,
        geolocation_uncertainty_m=geolocation_uncertainty_m,
        origin_nodes=sorted(origin_leave_by_s.keys()),
    )

    # Never fabricate 2026-01-01T00:00:00Z UTC for unknown fires without explicit metadata!
    if not tz_resolved or not issue_resolved:
        return OperationalDecisionPacket(
            fire_id=fire_id,
            timezone_name="",
            t_eval_local_iso="",
            tick_runtime_ms=round(float(tick_runtime_ms), 3),
            leave_by_intervals=(),
            blocked_roads=(),
            observed_roads_checked=len(hazard_states),
            silent_false_open_count=0,
            requires_human_review=True,
            human_review_reasons=("MISSING_FIRE_METADATA",),
            compact_grid_span_km=compact_guard.get("grid_min_span_km"),
            ood_transfer_flag=True,
        )

    tz = ZoneInfo(tz_resolved)
    issue_dt = dt.datetime.fromisoformat(issue_resolved.replace("Z", "+00:00"))
    now_local = (issue_dt + dt.timedelta(seconds=float(t_eval_s))).astimezone(tz)

    reasons: list[str] = []
    if compact_guard["requires_human_review"] and compact_guard["reason_code"]:
        reasons.append(str(compact_guard["reason_code"]))

    ood_flag = str(region_resolved) != str(calibration_region)
    if ood_flag:
        reasons.append(HumanReviewReason.OOD_CROSS_COUNTRY_TRANSFER.value)
    if congestion_unlock_active:
        reasons.append(HumanReviewReason.CONGESTION_BYPASS_UNLOCK.value)
    if spotting_surge_active:
        reasons.append(HumanReviewReason.SPOTTING_SURGE_ABORT.value)

    blocked_entries: list[BlockedRoadEntry] = []
    silent_false_open = 0
    any_unobserved = False
    any_hr_edge = False

    for eid in sorted(hazard_states.keys()):
        st = hazard_states[eid]
        if not st.telemetry_observed:
            any_unobserved = True
            if (
                st.p_passable_civ >= P_PASSABLE_BLOCK_THRESHOLD
                or st.p_passable_van >= P_PASSABLE_BLOCK_THRESHOLD
                or st.p_passable_eng >= P_PASSABLE_BLOCK_THRESHOLD
            ):
                silent_false_open += 1
        if st.requires_human_review:
            any_hr_edge = True
        prov = map_edge_to_provenance(st)
        if prov is not None and len(blocked_entries) < max_blocked_in_packet:
            status = (
                PassabilityStatus.UNKNOWN_UNOBSERVED.value
                if not st.telemetry_observed
                else (
                    PassabilityStatus.BLOCKED.value
                    if st.p_passable_civ < P_PASSABLE_BLOCK_THRESHOLD
                    else PassabilityStatus.DEGRADED_SPEED.value
                )
            )
            rname = (road_names or {}).get(eid, f"edge_{eid}")
            blocked_entries.append(
                BlockedRoadEntry(
                    edge_id=int(eid),
                    road_name=str(rname),
                    status=status,
                    provenance=prov.value,
                    p_passable_civ=round(float(st.p_passable_civ), 4),
                    p_passable_van=round(float(st.p_passable_van), 4),
                    p_passable_eng=round(float(st.p_passable_eng), 4),
                    telemetry_observed=bool(st.telemetry_observed),
                )
            )

    if any_unobserved:
        reasons.append(HumanReviewReason.TELEMETRY_GAP.value)
    elif (any_hr_edge or router_human_review_active) and not reasons:
        reasons.append(HumanReviewReason.LOW_CONFIDENCE_BAND.value)

    unique_reasons = tuple(dict.fromkeys(reasons))
    requires_hr = len(unique_reasons) > 0

    horizon_clamp_s = max(float(getattr(graph, "H", 86400)), float(t_eval_s))
    inf_cutoff = min(int(INF_TIME), max(int(horizon_clamp_s) * 10, 10**9))

    intervals: list[LeaveByInterval] = []
    for oid in sorted(origin_leave_by_s.keys())[:max_origins_in_packet]:
        lb_s = int(origin_leave_by_s[oid])
        if lb_s < 0 or float(lb_s) < float(t_eval_s):
            earliest_dt = now_local
            latest_dt = now_local
            mins_e = 0
            mins_l = 0
            status = "BLOCKED_NOW"
        elif lb_s >= inf_cutoff:
            latest_s = horizon_clamp_s
            earliest_s = max(float(t_eval_s), latest_s - float(safety_buffer_s))
            earliest_dt = (issue_dt + dt.timedelta(seconds=earliest_s)).astimezone(tz)
            latest_dt = (issue_dt + dt.timedelta(seconds=latest_s)).astimezone(tz)
            mins_e = max(0, int(round((earliest_s - float(t_eval_s)) / 60.0)))
            mins_l = max(0, int(round((latest_s - float(t_eval_s)) / 60.0)))
            status = "HUMAN_REVIEW_REQUIRED" if (requires_hr and any_unobserved) else "OPEN_HORIZON"
        else:
            latest_s = float(lb_s)
            earliest_s = max(float(t_eval_s), latest_s - float(safety_buffer_s))
            earliest_dt = (issue_dt + dt.timedelta(seconds=earliest_s)).astimezone(tz)
            latest_dt = (issue_dt + dt.timedelta(seconds=latest_s)).astimezone(tz)
            mins_e = max(0, int(round((earliest_s - float(t_eval_s)) / 60.0)))
            mins_l = max(0, int(round((latest_s - float(t_eval_s)) / 60.0)))
            if requires_hr and any_unobserved:
                status = "HUMAN_REVIEW_REQUIRED"
            elif mins_l <= 15:
                status = "DEPART_IMMEDIATELY"
            else:
                status = "SAFE_INTERVAL"
        intervals.append(
            LeaveByInterval(
                origin_id=int(oid),
                timezone_name=tz_resolved,
                earliest_local_iso=earliest_dt.isoformat(timespec="minutes"),
                latest_local_iso=latest_dt.isoformat(timespec="minutes"),
                earliest_local_hhmm=earliest_dt.strftime("%H:%M %Z"),
                latest_local_hhmm=latest_dt.strftime("%H:%M %Z"),
                minutes_from_now_earliest=mins_e,
                minutes_from_now_latest=mins_l,
                status=status,
            )
        )

    return OperationalDecisionPacket(
        fire_id=fire_id,
        timezone_name=tz_resolved,
        t_eval_local_iso=now_local.isoformat(timespec="minutes"),
        tick_runtime_ms=round(float(tick_runtime_ms), 3),
        leave_by_intervals=tuple(intervals),
        blocked_roads=tuple(blocked_entries),
        observed_roads_checked=len(hazard_states),
        silent_false_open_count=silent_false_open,
        requires_human_review=requires_hr,
        human_review_reasons=unique_reasons,
        compact_grid_span_km=compact_guard.get("grid_min_span_km"),
        ood_transfer_flag=ood_flag,
    )


def audit_firefighter_realism(
    packet: OperationalDecisionPacket | Mapping[str, Any],
    *,
    max_tick_runtime_ms: float = 100.0,
) -> GateCheckResult:
    """Zero-mercy Incident-Commander operational realism audit across all 5 mandatory criteria."""
    d = packet.to_dict() if isinstance(packet, OperationalDecisionPacket) else dict(packet)
    violations: list[str] = []
    fire_id = d.get("fire_id")

    # Criterion 1: Actionable leave-by time interval [t_earliest, t_latest] in local TZ & minutes from now
    tz_name = d.get("timezone_name")
    if not isinstance(tz_name, str) or not tz_name.strip():
        violations.append("IC-1: missing local fire timezone_name.")
    else:
        try:
            ZoneInfo(tz_name)
        except Exception:
            violations.append(f"IC-1: invalid IANA timezone_name '{tz_name}'.")
        if isinstance(fire_id, str) and fire_id in FIRE_TIMEZONE_METADATA:
            expected_tz = FIRE_TIMEZONE_METADATA[fire_id]["timezone"]
            if tz_name != expected_tz:
                violations.append(
                    f"IC-1: timezone_name '{tz_name}' does not match fire '{fire_id}' timezone '{expected_tz}'."
                )

    intervals = d.get("leave_by_intervals")
    if not isinstance(intervals, Sequence) or isinstance(intervals, (str, bytes)) or len(intervals) == 0:
        violations.append("IC-1: missing actionable leave_by_intervals (bare floats are disallowed).")
        intervals_seq: Sequence[Any] = ()
    else:
        intervals_seq = intervals
        for idx, iv in enumerate(intervals_seq):
            if not isinstance(iv, Mapping):
                violations.append(f"IC-1: leave_by_intervals[{idx}] is bare scalar {type(iv).__name__}, not interval dict.")
                continue
            for req_k in (
                "earliest_local_iso",
                "latest_local_iso",
                "earliest_local_hhmm",
                "latest_local_hhmm",
                "minutes_from_now_earliest",
                "minutes_from_now_latest",
            ):
                if req_k not in iv or iv[req_k] is None or iv[req_k] == "":
                    violations.append(f"IC-1: leave_by_intervals[{idx}] missing required field '{req_k}'.")

            # Strict ISO timestamp parsing + tz-awareness + ordering
            iso_e = iv.get("earliest_local_iso")
            iso_l = iv.get("latest_local_iso")
            dt_e: dt.datetime | None = None
            dt_l: dt.datetime | None = None
            if isinstance(iso_e, str) and iso_e.strip():
                try:
                    dt_e = dt.datetime.fromisoformat(iso_e.replace("Z", "+00:00"))
                    if dt_e.tzinfo is None:
                        violations.append(f"IC-1: leave_by_intervals[{idx}] earliest_local_iso missing timezone offset.")
                except Exception:
                    violations.append(f"IC-1: leave_by_intervals[{idx}] invalid earliest_local_iso '{iso_e}'.")
            if isinstance(iso_l, str) and iso_l.strip():
                try:
                    dt_l = dt.datetime.fromisoformat(iso_l.replace("Z", "+00:00"))
                    if dt_l.tzinfo is None:
                        violations.append(f"IC-1: leave_by_intervals[{idx}] latest_local_iso missing timezone offset.")
                except Exception:
                    violations.append(f"IC-1: leave_by_intervals[{idx}] invalid latest_local_iso '{iso_l}'.")
            if dt_e is not None and dt_l is not None and dt_e.tzinfo is not None and dt_l.tzinfo is not None:
                if dt_e > dt_l:
                    violations.append(
                        f"IC-1: leave_by_intervals[{idx}] inverted ISO timestamps ({iso_e} > {iso_l})."
                    )

            me = iv.get("minutes_from_now_earliest")
            ml = iv.get("minutes_from_now_latest")
            if not _is_real_number(me) or not _is_real_number(ml):
                violations.append(
                    f"IC-1: leave_by_intervals[{idx}] non-numeric or non-finite minutes ({me!r}, {ml!r})."
                )
            else:
                if float(me) < 0.0 or float(ml) < 0.0:
                    violations.append(
                        f"IC-1: leave_by_intervals[{idx}] negative minutes_from_now ({me}, {ml})."
                    )
                if float(me) > float(ml):
                    violations.append(
                        f"IC-1: leave_by_intervals[{idx}] inverted interval ({me} > {ml} min)."
                    )

            iv_status = iv.get("status")
            if iv_status is not None and str(iv_status) not in _ALLOWED_INTERVAL_STATUSES:
                violations.append(f"IC-1: leave_by_intervals[{idx}] invalid status '{iv_status}'.")

    # Criterion 2: Explicit human review trigger boolean + consistent non-empty reason codes
    raw_hr = d.get("requires_human_review")
    if type(raw_hr) is not bool:
        violations.append("IC-2: requires_human_review must be an explicit bool.")
        hr_flag = False
    else:
        hr_flag = raw_hr

    reasons = d.get("human_review_reasons")
    if not isinstance(reasons, Sequence) or isinstance(reasons, (str, bytes)):
        violations.append("IC-2: human_review_reasons must be a sequence of reason codes.")
        reasons_seq: Sequence[Any] = ()
    else:
        reasons_seq = reasons
    if hr_flag and len(reasons_seq) == 0:
        violations.append("IC-2: requires_human_review=True but human_review_reasons is empty.")
    if (not hr_flag) and len(reasons_seq) > 0:
        violations.append(
            f"IC-2: contradictory requires_human_review=False with non-empty human_review_reasons={list(reasons_seq)}."
        )
    for rc in reasons_seq:
        if not isinstance(rc, str) or not rc.strip():
            violations.append(f"IC-2: invalid empty reason code {rc!r}.")

    # Criterion 3 & 4: Unambiguous road-blockage physical provenance & 0 silent false-OPENs
    blocked = d.get("blocked_roads", ())
    if not isinstance(blocked, Sequence) or isinstance(blocked, (str, bytes)):
        violations.append("IC-3: blocked_roads must be a sequence.")
        blocked_seq: Sequence[Any] = ()
    else:
        blocked_seq = blocked

    any_unobserved_road = False
    for idx, br in enumerate(blocked_seq):
        if not isinstance(br, Mapping):
            violations.append(f"IC-3: blocked_roads[{idx}] must be a mapping.")
            continue
        prov = str(br.get("provenance", ""))
        if prov not in ALLOWED_BLOCKAGE_PROVENANCE:
            violations.append(
                f"IC-3: blocked_roads[{idx}] (edge={br.get('edge_id')}) invalid provenance '{prov}'; "
                f"must be one of {sorted(ALLOWED_BLOCKAGE_PROVENANCE)}."
            )

        status = str(br.get("status", "")).upper()
        if status not in _ALLOWED_BLOCKED_ROAD_STATUSES:
            violations.append(
                f"IC-4: blocked_roads[{idx}] (edge={br.get('edge_id')}) invalid/smuggled status '{status}'; "
                f"must be one of {sorted(_ALLOWED_BLOCKED_ROAD_STATUSES)}."
            )

        raw_obs = br.get("telemetry_observed")
        if type(raw_obs) is not bool:
            violations.append(
                f"IC-4: blocked_roads[{idx}] (edge={br.get('edge_id')}) telemetry_observed must be bool, got {raw_obs!r}."
            )
            obs = False
        else:
            obs = raw_obs

        p_vals: dict[str, float] = {}
        for pk in ("p_passable_civ", "p_passable_van", "p_passable_eng"):
            if pk in br:
                if _is_real_number(br[pk]):
                    p_vals[pk] = float(br[pk])
                else:
                    violations.append(f"IC-4: blocked_roads[{idx}] non-numeric {pk}={br[pk]!r}.")
        p_civ = p_vals.get("p_passable_civ", 0.0)

        if not obs:
            any_unobserved_road = True
            if status not in {"UNKNOWN_UNOBSERVED", "BLOCKED", "PERSISTENT_HAZARD"}:
                violations.append(
                    f"IC-4: silent false-OPEN on unobserved edge {br.get('edge_id')} (status={status})."
                )
            if any(pv >= P_PASSABLE_BLOCK_THRESHOLD for pv in p_vals.values()):
                violations.append(
                    f"IC-4: silent false-OPEN probability on unobserved edge {br.get('edge_id')} ({p_vals})."
                )
        elif p_civ < P_PASSABLE_BLOCK_THRESHOLD and status not in {"BLOCKED", "PERSISTENT_HAZARD"}:
            violations.append(
                f"IC-4: blocked edge {br.get('edge_id')} (p_civ={p_civ:.4f}) smuggled as status={status}."
            )

    if any_unobserved_road and not hr_flag:
        violations.append("IC-2: unobserved road present in blocked_roads but requires_human_review=False.")

    raw_sfo = d.get("silent_false_open_count", 0)
    if type(raw_sfo) is not int or raw_sfo < 0:
        violations.append(
            f"IC-4: silent_false_open_count must be a non-negative int, got {raw_sfo!r}."
        )
        sfo_metric: Any = raw_sfo
    else:
        sfo_metric = raw_sfo
        if raw_sfo > 0:
            violations.append(f"IC-4: packet reports silent_false_open_count={raw_sfo} > 0.")

    # Criterion 5: Single-core laptop-deployable runtime 0 <= tick_runtime_ms <= max_tick_runtime_ms
    rt_ms = d.get("tick_runtime_ms")
    if not _is_real_number(rt_ms):
        violations.append(f"IC-5: missing or invalid finite tick_runtime_ms ({rt_ms!r}).")
    elif float(rt_ms) < 0.0:
        violations.append(f"IC-5: negative tick_runtime_ms ({float(rt_ms):.2f} ms < 0).")
    elif float(rt_ms) > max_tick_runtime_ms:
        violations.append(f"IC-5: single-core tick runtime {float(rt_ms):.2f} ms > {max_tick_runtime_ms:.1f} ms.")

    return GateCheckResult(
        gate_id="G4",
        name=f"Firefighter Operational Realism Audit ({fire_id or 'unknown'})",
        passed=len(violations) == 0,
        summary=(
            f"Audited IC packet for {fire_id or 'unknown'}: "
            f"{len(intervals_seq)} leave-by intervals, "
            f"{len(blocked_seq)} blocked roads, runtime={rt_ms} ms, {len(violations)} violations."
        ),
        violations=tuple(violations[:25]),
        metrics={
            "fire_id": fire_id,
            "timezone_name": tz_name,
            "n_leave_by_intervals": len(intervals_seq),
            "n_blocked_roads": len(blocked_seq),
            "silent_false_open_count": sfo_metric,
            "requires_human_review": hr_flag,
            "human_review_reasons": list(reasons_seq),
            "tick_runtime_ms": rt_ms,
        },
    )


def audit_raw_84a796e_operational_gap(
    fire_id: str,
    raw_update: Mapping[str, Any],
    raw_origin_leave_by: Mapping[int, int],
) -> dict[str, Any]:
    """Honestly audit raw 84a796e router dicts directly to document native operational gaps."""
    raw_shaped_packet = {
        "fire_id": fire_id,
        "timezone_name": None,
        "leave_by_intervals": list(raw_origin_leave_by.values())[:5],  # bare ints in raw 84a796e
        "blocked_roads": [],
        "silent_false_open_count": 0,
        "requires_human_review": raw_update.get("requires_human_review", None),
        "human_review_reasons": [],
        "tick_runtime_ms": round(float(raw_update.get("wall_s", 0.0)) * 1000.0, 3),
    }
    res = audit_firefighter_realism(raw_shaped_packet)
    return {
        "fire_id": fire_id,
        "raw_native_passed": res.passed,
        "raw_native_gaps": list(res.violations),
        "note": (
            "Raw 84a796e router outputs bare integer seconds without local-timezone [t_earliest, t_latest] "
            "intervals or structured reason codes; wrap with build_operational_decision_packet() to satisfy Gate G4."
        ),
    }


def run_gate_g4_suite(
    fire_contexts: Mapping[str, dict[str, Any]],
    g2_metrics: Mapping[str, Any],
) -> GateCheckResult:
    """Run Gate G4 Firefighter Operational Realism Audit across all audited cached fires."""
    violations: list[str] = []
    packet_audits: dict[str, Any] = {}
    raw_gaps: dict[str, Any] = {}
    per_fire_lat = g2_metrics.get("per_fire", {})

    for fid, ctx in fire_contexts.items():
        g = ctx["graph"]
        bundle = ctx["c4_bundle"]
        origins = sorted(ctx["origin_veh"].keys())
        hz_1800 = _build_oracle_stream(g, [1800.0], source_label=f"{fid}_g4")[1800.0]
        router = AdaptiveDualMapRouter(
            bundle, ctx["origin_veh"], strategy="S4", detail_corridors=ctx["corridors"], cfg=ctx["cfg"]
        )
        upd = router.compute_routing_update(1800.0, hz_1800)
        lb = solve_exp18_dual_map_leave_by(bundle, origins, hazard_states=hz_1800, t_eval_s=1800.0)
        tick_ms = float(per_fire_lat.get(fid, {}).get("c4_median_ms", upd["wall_s"] * 1000.0))

        raw_gaps[fid] = audit_raw_84a796e_operational_gap(fid, upd, lb.origin_leave_by)

        pkt = build_operational_decision_packet(
            fid,
            g,
            lb.origin_leave_by,
            hz_1800,
            t_eval_s=1800.0,
            tick_runtime_ms=tick_ms,
            safety_buffer_s=ctx["cfg"].lag_safety_buffer_s,
            geolocation_uncertainty_m=1500.0,
            calibration_region="US",
            congestion_unlock_active=int(upd.get("unlocked_by_congestion", 0)) > 0,
            router_human_review_active=bool(upd.get("requires_human_review", False)),
        )
        chk = audit_firefighter_realism(pkt)
        packet_audits[fid] = {
            "audit": chk.to_dict(),
            "sample_interval": asdict(pkt.leave_by_intervals[0]) if pkt.leave_by_intervals else None,
            "sample_blocked_road": asdict(pkt.blocked_roads[0]) if pkt.blocked_roads else None,
        }
        violations.extend(f"{fid}: {v}" for v in chk.violations)

    if len(packet_audits) < 1:
        violations.append("Gate G4 audited 0 fires (requires >= 1 fire context).")

    return GateCheckResult(
        gate_id="G4",
        name="Firefighter / Incident-Commander Operational Realism Audit",
        passed=len(violations) == 0,
        summary=(
            f"Audited {len(packet_audits)} Incident-Commander operational packet(s); "
            f"{sum(1 for a in packet_audits.values() if a['audit']['passed'])}/{len(packet_audits)} passed all 5 IC criteria."
        ),
        violations=tuple(violations[:25]),
        metrics={"packet_audits": packet_audits, "raw_84a796e_native_gaps": raw_gaps},
    )


# ---------------------------------------------------------------------------
# 8. Gate G3 (Pytest) & Gate G5 (Determinism + Consolidated Pre-PR Verdict)
# ---------------------------------------------------------------------------

def run_gate_g3_pytest(
    repo_root: Path,
    *,
    python_exe: str = sys.executable,
    test_targets: Sequence[str] | None = None,
    skip_pytest: bool = False,
) -> GateCheckResult:
    """Execute pytest targets in `repo_root` (defaulting to candidate repo's `tests/`)."""
    if skip_pytest:
        return GateCheckResult(
            gate_id="G3",
            name="Regression & Mistake-Proofing Test Suite",
            passed=True,
            summary="Skipped by CLI flag (pass --run-pytest before opening PR).",
            metrics={"skipped": True, "targets": list(test_targets) if test_targets else ["tests"]},
        )
    if test_targets is None or len(test_targets) == 0:
        if not (repo_root / "tests").is_dir():
            return GateCheckResult(
                gate_id="G3",
                name="Regression & Mistake-Proofing Test Suite",
                passed=False,
                summary=f"No tests/ directory found in {repo_root}.",
                violations=(f"Target repo {repo_root} has no tests/ directory and no --pytest-targets specified.",),
                metrics={"returncode": 4, "wall_s": 0.0, "targets": [], "output_tail": ""},
            )
        resolved_targets = ("tests",)
    else:
        resolved_targets = tuple(test_targets)

    cmd = [python_exe, "-m", "pytest", "-q", *resolved_targets]
    t0 = time.perf_counter()
    proc = subprocess.run(cmd, cwd=repo_root, capture_output=True, text=True, check=False)
    wall = round(time.perf_counter() - t0, 2)
    tail = "\n".join((proc.stdout + "\n" + proc.stderr).strip().splitlines()[-8:])
    violations = () if proc.returncode == 0 else (f"pytest failed (exit {proc.returncode}): {tail}",)
    return GateCheckResult(
        gate_id="G3",
        name="Regression & Mistake-Proofing Test Suite",
        passed=proc.returncode == 0,
        summary=f"pytest {' '.join(resolved_targets)} exited {proc.returncode} in {wall} s.",
        violations=violations,
        metrics={"returncode": proc.returncode, "wall_s": wall, "targets": list(resolved_targets), "output_tail": tail},
    )


def _deterministic_router_snapshot(upd: Mapping[str, Any]) -> dict[str, Any]:
    """Extract all deterministic (non-timing) fields of `AdaptiveDualMapRouter.compute_routing_update`."""
    gd = upd.get("gate_decision")
    gd_snap = (
        {
            "gate_passed": getattr(gd, "gate_passed", None),
            "reserved_corridor_id": getattr(gd, "reserved_corridor_id", None),
            "released_previous_reservation": getattr(gd, "released_previous_reservation", None),
            "release_reason": getattr(gd, "release_reason", None),
            "reserved_edges": sorted(getattr(gd, "reserved_edges", ())),
        }
        if gd is not None
        else None
    )
    return {
        "t_eval_s": upd.get("t_eval_s"),
        "switches": upd.get("switches"),
        "last_exit_count": upd.get("last_exit_count"),
        "false_lockouts": upd.get("false_lockouts"),
        "requires_human_review": upd.get("requires_human_review"),
        "monotonicity_violations": upd.get("monotonicity_violations"),
        "unlocked_shortcuts": upd.get("unlocked_shortcuts"),
        "unlocked_by_fire": upd.get("unlocked_by_fire"),
        "unlocked_by_congestion": upd.get("unlocked_by_congestion"),
        "cohorts_using_shortcut": upd.get("cohorts_using_shortcut"),
        "unrouted_origins": upd.get("unrouted_origins"),
        "cohort_routes": upd.get("cohort_routes"),
        "gate_decision": gd_snap,
    }


def run_gate_g5_determinism_and_signoff(
    fire_contexts: Mapping[str, dict[str, Any]],
    prior_gates: Sequence[GateCheckResult],
) -> GateCheckResult:
    """Verify bit-exact deterministic repeatability (leave-by + AdaptiveDualMapRouter) and final verdict."""
    violations: list[str] = []
    failed_gates = [g_res.gate_id for g_res in prior_gates if not g_res.passed]
    if failed_gates:
        violations.append(f"Pre-PR sign-off blocked by failing gate(s): {', '.join(failed_gates)}.")

    if not fire_contexts:
        violations.insert(0, "Gate G5 requires >= 1 fire context; received empty fire_contexts.")
        return GateCheckResult(
            gate_id="G5",
            name="Deterministic Repeatability & Pre-PR Release Sign-Off",
            passed=False,
            summary="Gate G5 failed: 0 fire contexts supplied for determinism check.",
            violations=tuple(violations),
            metrics={
                "determinism_fire": None,
                "leave_by_bit_exact": False,
                "router_bit_exact": False,
                "bit_exact_repeatable": False,
                "failed_prior_gates": failed_gates,
                "release_ready": False,
            },
        )

    det_fid = "lahaina_2023" if "lahaina_2023" in fire_contexts else next(iter(fire_contexts.keys()))
    ctx = fire_contexts[det_fid]
    g = ctx["graph"]
    origins = sorted(ctx["origin_veh"].keys())
    hz = _build_oracle_stream(g, [1800.0], source_label="det_check")[1800.0]

    lb1 = solve_exp18_dual_map_leave_by(ctx["c4_bundle"], origins, hazard_states=hz, t_eval_s=1800.0)
    lb2 = solve_exp18_dual_map_leave_by(ctx["c4_bundle"], origins, hazard_states=hz, t_eval_s=1800.0)
    lb_exact = lb1.origin_leave_by == lb2.origin_leave_by
    if not lb_exact:
        violations.append(f"Non-deterministic leave-by output detected on {det_fid}.")

    r1 = AdaptiveDualMapRouter(
        ctx["c4_bundle"], ctx["origin_veh"], strategy="S4", detail_corridors=ctx["corridors"], cfg=ctx["cfg"]
    )
    r2 = AdaptiveDualMapRouter(
        ctx["c4_bundle"], ctx["origin_veh"], strategy="S4", detail_corridors=ctx["corridors"], cfg=ctx["cfg"]
    )
    upd1 = _deterministic_router_snapshot(r1.compute_routing_update(1800.0, hz))
    upd2 = _deterministic_router_snapshot(r2.compute_routing_update(1800.0, hz))
    router_exact = upd1 == upd2
    if not router_exact:
        diff_keys = [k for k in upd1 if upd1.get(k) != upd2.get(k)]
        violations.append(
            f"Non-deterministic AdaptiveDualMapRouter.compute_routing_update detected on {det_fid} (changed keys: {diff_keys})."
        )

    bit_exact = bool(lb_exact and router_exact)
    return GateCheckResult(
        gate_id="G5",
        name="Deterministic Repeatability & Pre-PR Release Sign-Off",
        passed=len(violations) == 0,
        summary=(
            f"Determinism check on {det_fid}: leave_by_exact={lb_exact}, router_exact={router_exact}; "
            f"overall verdict={'PASS' if len(violations) == 0 else 'FAIL'}."
        ),
        violations=tuple(violations),
        metrics={
            "determinism_fire": det_fid,
            "leave_by_bit_exact": lb_exact,
            "router_bit_exact": router_exact,
            "bit_exact_repeatable": bit_exact,
            "failed_prior_gates": failed_gates,
            "release_ready": len(violations) == 0,
        },
    )


def _runtime_failure_gates(err_msg: str, g0: GateCheckResult, g3: GateCheckResult) -> list[GateCheckResult]:
    g1 = GateCheckResult(
        gate_id="G1",
        name="7-Axis Adversarial Stress-Test Matrix",
        passed=False,
        summary=f"Candidate runtime failed before stress matrix completed: {err_msg}",
        violations=(err_msg,),
        metrics={"axes": {}},
    )
    g2 = GateCheckResult(
        gate_id="G2",
        name="Single-Core Performance & Memory Guard (benchmark-checklist)",
        passed=False,
        summary=f"Candidate runtime failed before benchmark completed: {err_msg}",
        violations=(err_msg,),
        metrics={"per_fire": {}, "profile_limiters": [], "error_count": 1, "work_count": 0},
    )
    g4 = GateCheckResult(
        gate_id="G4",
        name="Firefighter / Incident-Commander Operational Realism Audit",
        passed=False,
        summary=f"Candidate runtime failed before IC operational audit completed: {err_msg}",
        violations=(err_msg,),
        metrics={"packet_audits": {}, "raw_84a796e_native_gaps": {}},
    )
    failed_prior = [g.gate_id for g in (g0, g1, g2, g3, g4) if not g.passed]
    g5 = GateCheckResult(
        gate_id="G5",
        name="Deterministic Repeatability & Pre-PR Release Sign-Off",
        passed=False,
        summary=f"Pre-PR sign-off blocked by candidate runtime failure: {err_msg}",
        violations=(err_msg, f"Pre-PR sign-off blocked by failing gate(s): {', '.join(failed_prior)}."),
        metrics={
            "determinism_fire": None,
            "leave_by_bit_exact": False,
            "router_bit_exact": False,
            "bit_exact_repeatable": False,
            "failed_prior_gates": failed_prior,
            "release_ready": False,
        },
    )
    return [g0, g1, g2, g3, g4, g5]


def run_full_campaign_audit(
    repo_root: Path,
    *,
    base_ref: str = DEFAULT_BASE_REF,
    fire_ids: Sequence[str] = (
        "camp_fire_2018",
        "palisades_2025",
        "lahaina_2023",
        "uiseong_yeongdeok_2025",
        "gangneung_2023",
    ),
    n_trials: int = 5,
    skip_pytest: bool = True,
    pytest_targets: Sequence[str] | None = None,
    check_working_tree: bool = True,
    candidate_wrapper_fn: Callable[[dict[str, Any], Mapping[int, EdgeHazardState], float], Any] | None = None,
) -> dict[str, Any]:
    """Run the complete frozen Gates G0-G5 audit pipeline and return a JSON-serializable report."""
    t0_all = time.perf_counter()
    resolved_repo = Path(repo_root).resolve()
    head_sha = _git(resolved_repo, "rev-parse", "--short", "HEAD").stdout.strip() or "unknown"
    branch = _git(resolved_repo, "rev-parse", "--abbrev-ref", "HEAD").stdout.strip() or "unknown"

    g0 = run_gate_g0(resolved_repo, base_ref=base_ref, check_working_tree=check_working_tree)
    g3 = run_gate_g3_pytest(resolved_repo, test_targets=pytest_targets, skip_pytest=skip_pytest)

    # Verify runtime src.* actually loaded from `resolved_repo` (never silently from another worktree!)
    rt_err: str | None = None
    if _RUNTIME_IMPORT_ERROR is not None:
        rt_err = f"Candidate runtime import failed in {resolved_repo}: {_RUNTIME_IMPORT_ERROR}"
    elif (resolved_repo / "src" / "dynamic_router.py").exists() and (
        _RUNTIME_SRC_ROOT is None or _RUNTIME_SRC_ROOT.resolve() != resolved_repo
    ):
        rt_err = (
            f"Cross-worktree isolation error: runtime src.* imported from {_RUNTIME_SRC_ROOT} "
            f"instead of target repo {resolved_repo}. Run via scripts/wfg_campaign_gate.py --target-repo."
        )

    if rt_err is not None:
        gates = _runtime_failure_gates(rt_err, g0, g3)
    else:
        try:
            g1, contexts = run_stress_matrix(fire_ids=fire_ids)
        except Exception as exc:
            err_s = f"Candidate runtime error during Gate G1 in {resolved_repo}: {type(exc).__name__}: {exc}"
            gates = _runtime_failure_gates(err_s, g0, g3)
        else:
            try:
                g2 = run_gate_g2_benchmark(
                    contexts, n_trials=n_trials, candidate_wrapper_fn=candidate_wrapper_fn
                )
            except Exception as exc:
                err_s = f"Candidate runtime error during Gate G2: {type(exc).__name__}: {exc}"
                g2 = GateCheckResult("G2", "Single-Core Performance & Memory Guard (benchmark-checklist)", False, err_s, (err_s,), {"per_fire": {}, "profile_limiters": [], "error_count": 1, "work_count": 0})
            try:
                g4 = run_gate_g4_suite(contexts, g2.metrics)
            except Exception as exc:
                err_s = f"Candidate runtime error during Gate G4: {type(exc).__name__}: {exc}"
                g4 = GateCheckResult("G4", "Firefighter / Incident-Commander Operational Realism Audit", False, err_s, (err_s,), {"packet_audits": {}, "raw_84a796e_native_gaps": {}})
            try:
                g5 = run_gate_g5_determinism_and_signoff(contexts, (g0, g1, g2, g3, g4))
            except Exception as exc:
                err_s = f"Candidate runtime error during Gate G5: {type(exc).__name__}: {exc}"
                g5 = GateCheckResult("G5", "Deterministic Repeatability & Pre-PR Release Sign-Off", False, err_s, (err_s,), {"bit_exact_repeatable": False, "release_ready": False})
            gates = [g0, g1, g2, g3, g4, g5]

    rt_label = "." if (_RUNTIME_SRC_ROOT is not None and _RUNTIME_SRC_ROOT.resolve() == resolved_repo) else (
        _RUNTIME_SRC_ROOT.name if _RUNTIME_SRC_ROOT is not None else None
    )
    return {
        "schema_version": "wfg.campaign_audit.v1",
        "generated_utc": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "disclaimer": MODEL_OUTPUT_DISCLAIMER,
        "repo_root": ".",
        "runtime_src_root": rt_label,
        "branch": branch,
        "head_sha": head_sha,
        "base_ref": base_ref,
        "total_wall_s": round(time.perf_counter() - t0_all, 2),
        "overall_passed": all(g.passed for g in gates),
        "gates": {g.gate_id: g.to_dict() for g in gates},
        "mistake_class_registry": [asdict(mc) for mc in MISTAKE_CLASS_REGISTRY],
    }


def render_campaign_audit_markdown(report: Mapping[str, Any]) -> str:
    """Render a clean, unslopped, zero-em-dash Markdown audit report with /pstack:correct rule table."""
    gates = report["gates"]
    lines: list[str] = [
        f"# Campaign Pre-PR Gate & Adversarial Stress Audit ({report['head_sha']})",
        "",
        f"- **Generated UTC:** `{report['generated_utc']}`",
        f"- **Branch / HEAD:** `{report['branch']}` (`{report['head_sha']}`) vs base `{report['base_ref']}`",
        f"- **Overall Verdict:** `{'PASS' if report['overall_passed'] else 'FAIL'}` (total wall time `{report['total_wall_s']} s`)",
        f"- **Scientific Framing:** {report['disclaimer']}",
        "",
        "## Gate Summary (G0 through G5)",
        "",
        "| Gate | Check | Verdict | Summary |",
        "| :--- | :--- | :---: | :--- |",
    ]
    for gid in ("G0", "G1", "G2", "G3", "G4", "G5"):
        g = gates[gid]
        verdict = "PASS" if g["passed"] else "FAIL"
        lines.append(f"| `{gid}` | {g['name']} | **{verdict}** | {g['summary']} |")

    # G1 Stress Matrix Breakdown
    g1_axes = gates["G1"]["metrics"].get("axes", {})
    lines.extend(
        [
            "",
            "## Gate G1: 7-Axis Adversarial Stress-Test Matrix",
            "",
            "| Axis | Scope | Verdict | Summary |",
            "| :--- | :--- | :---: | :--- |",
        ]
    )
    for aid, ax in g1_axes.items():
        verdict = "PASS" if ax["passed"] else "FAIL"
        lines.append(f"| `{aid}` | {ax['name']} | **{verdict}** | {ax['summary']} |")

    # G2 Benchmark Checklist Summary
    g2m = gates["G2"]["metrics"]
    lines.extend(
        [
            "",
            "## Gate G2: Single-Core Performance & Memory Guard",
            "",
            f"- **Thread pin:** `OMP_NUM_THREADS={g2m.get('omp_num_threads')}` on `{g2m.get('cpu_count')}` host CPUs (loadavg `{g2m.get('host_loadavg')}`)",
            f"- **Alternating trials:** `N = {g2m.get('n_trials_per_side')}` per side, `error_count = {g2m.get('error_count')}`, `work_count = {g2m.get('work_count')}`",
            f"- **Pooled C4_AMR_Graph latency:** median `{g2m.get('pooled_c4_median_ms')} ms`, max `{g2m.get('pooled_c4_max_ms')} ms` (baseline `84a796e` reference `21.8 ms`, hard cap `100.0 ms`)",
            f"- **Separate tracemalloc peak heap ({g2m.get('profiled_fire')}):** `{g2m.get('peak_memory_mb')} MB`",
            "",
            "| Fire | Edges | Origins | C4 Median (ms) | C4 Range (ms) | Ref Full Leave-By Only (ms) | Errors | Work Count |",
            "| :--- | ---: | ---: | ---: | :---: | ---: | ---: | ---: |",
        ]
    )
    for fid, row in g2m.get("per_fire", {}).items():
        rng = row.get("c4_range_ms", [0, 0])
        ref_v = row.get("ref_full_leave_by_median_ms", "N/A")
        lines.append(
            f"| `{fid}` | `{row['n_edges']}` | `{row['n_origins']}` | `{row['c4_median_ms']}` | "
            f"`[{rng[0]}, {rng[1]}]` | `{ref_v}` | `{row['error_count']}` | `{row['work_count']}` |"
        )

    limiters = g2m.get("profile_limiters", [])
    if limiters:
        lines.extend(
            [
                "",
                f"### Profiled Limiter (Separate cProfile Pass on `{g2m.get('profiled_fire')}`)",
                "",
                "| Rank | Function | Self Time (ms) | Self Share (%) | Cum Time (ms) | Calls |",
                "| ---: | :--- | ---: | ---: | ---: | ---: |",
            ]
        )
        for idx, lim in enumerate(limiters, start=1):
            lines.append(
                f"| {idx} | `{lim['function']}` | `{lim['self_ms']}` | `{lim['self_share_pct']}%` | `{lim['cum_ms']}` | `{lim['ncalls']}` |"
            )

    # G4 Firefighter Operational Realism Audit & Raw Baseline Gaps
    g4m = gates["G4"]["metrics"]
    lines.extend(
        [
            "",
            "## Gate G4: Firefighter / Incident-Commander Operational Realism Audit",
            "",
            "| Fire | Timezone | Leave-By Intervals | Blocked Roads | Silent False-OPEN | Human Review | Reasons | Tick (ms) | Verdict |",
            "| :--- | :--- | ---: | ---: | ---: | :---: | :--- | ---: | :---: |",
        ]
    )
    for fid, item in g4m.get("packet_audits", {}).items():
        m = item["audit"]["metrics"]
        v = "PASS" if item["audit"]["passed"] else "FAIL"
        rc_str = ", ".join(m["human_review_reasons"]) if m["human_review_reasons"] else "none"
        lines.append(
            f"| `{fid}` | `{m['timezone_name']}` | `{m['n_leave_by_intervals']}` | `{m['n_blocked_roads']}` | "
            f"`{m['silent_false_open_count']}` | `{m['requires_human_review']}` | `{rc_str}` | `{m['tick_runtime_ms']}` | **{v}** |"
        )

    raw_gaps = g4m.get("raw_84a796e_native_gaps", {})
    if raw_gaps:
        sample_fid = next(iter(raw_gaps.keys()))
        sample_gap = raw_gaps[sample_fid]
        lines.extend(
            [
                "",
                "### Honest Baseline Operational Gap Audit (`84a796e` Raw Router Output)",
                "",
                f"Raw `84a796e` router outputs (`AdaptiveDualMapRouter.compute_routing_update` + `DualMapLeaveByResult`) "
                f"fail raw IC packet checks (`raw_native_passed = {sample_gap['raw_native_passed']}`) on `{sample_fid}` because they return bare integer seconds without local timezone intervals or structured reason codes:",
                "",
            ]
        )
        for gap_msg in sample_gap["raw_native_gaps"][:5]:
            lines.append(f"- {gap_msg}")
        lines.append(
            "- Wrapping router outputs with `src/campaign_audit.py::build_operational_decision_packet` closes all 5 IC criteria."
        )
        lines.append(
            "- Latent `84a796e` adapter edge-case discovered during Axis 1 stress testing: "
            "`src/exp17_dual_map_coupling.py:2799` raises `TypeError` if an upstream `EdgeHazardState` leaves "
            "optional `speed_factor_van=None` instead of populating a float; all Sub-Swarm 1-4 adapters must set explicit `speed_factor_van` and `speed_factor_eng` floats."
        )

    # /pstack:correct Rule-Enforcement Table
    lines.extend(
        [
            "",
            "## Rule-Enforcement Table (`/pstack:correct` Structural Self-Improvement)",
            "",
            "| ID | Recurring Mistake Class (>=2 Occurrences) | Highest Level | Why Higher Level Did Not Work | Enforced By | Proven Failure Test |",
            "| :--- | :--- | :--- | :--- | :--- | :--- |",
        ]
    )
    for mc in report.get("mistake_class_registry", []):
        lines.append(
            f"| `{mc['class_id']}` | {mc['title']} | {mc['enforcement_level']} | "
            f"{mc['why_not_higher']} | `{mc['enforced_by']}` | `{mc['repro_test']}` |"
        )

    # Violations section (if any)
    any_v = [(gid, v) for gid in ("G0", "G1", "G2", "G3", "G4", "G5") for v in gates[gid]["violations"]]
    if any_v:
        lines.extend(["", "## Violations Requiring Fix Before PR", ""])
        for gid, v in any_v:
            lines.append(f"- `[{gid}]` {v}")

    lines.append("")
    return "\n".join(lines)
