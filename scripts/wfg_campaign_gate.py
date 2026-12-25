#!/usr/bin/env python3
"""Unified Pre-PR Gate & Adversarial Stress-Test CLI (`wfg_campaign_gate.py`).

Enforces Gates G0 through G5, the 7-axis adversarial stress-test matrix on real
cached fire graphs, single-core alternating N >= 5 benchmarking with separate
tracemalloc/cProfile limiter measurement, and the Firefighter / Incident-Commander
Operational Realism Audit.

Example (full audit against a candidate worktree or current checkout):
  OMP_NUM_THREADS=1 /Users/jp/miniforge3/envs/wfg311/bin/python \
    scripts/wfg_campaign_gate.py \
    --base-ref 84a796e \
    --target-repo /path/to/candidate/worktree \
    --out-json results_sw5_stress_audit/candidate_audit.json \
    --out-md results_sw5_stress_audit/candidate_audit.md

Exit codes:
  0 = All executed gates PASSED
  1 = One or more gates FAILED (zero-mercy Pre-PR block)
"""
from __future__ import annotations

import os

# Pin single-core BLAS/OpenMP BEFORE importing NumPy or SciPy (Gate G2 requirement).
for _env_key in (
    "OMP_NUM_THREADS",
    "OPENBLAS_NUM_THREADS",
    "MKL_NUM_THREADS",
    "VECLIB_MAXIMUM_THREADS",
    "NUMEXPR_NUM_THREADS",
):
    os.environ[_env_key] = "1"

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.cloud_sync import atomic_write_json  # noqa: E402
from src.campaign_audit import (  # noqa: E402
    DEFAULT_BASE_REF,
    render_campaign_audit_markdown,
    run_full_campaign_audit,
    run_gate_g0,
)

DEFAULT_FIRES: tuple[str, ...] = (
    "camp_fire_2018",
    "palisades_2025",
    "lahaina_2023",
    "uiseong_yeongdeok_2025",
    "gangneung_2023",
)


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="WildfireGuardian Zero-Mercy Pre-PR Gate & 7-Axis Adversarial Stress Harness"
    )
    parser.add_argument(
        "--base-ref",
        default=DEFAULT_BASE_REF,
        help=f"Git base commit/ref for diff, freeze, and hygiene checks (default: {DEFAULT_BASE_REF}).",
    )
    parser.add_argument(
        "--target-repo",
        type=Path,
        default=ROOT,
        help="Target git checkout/worktree to audit for Gate G0 and pytest (default: this repo).",
    )
    parser.add_argument(
        "--fires",
        nargs="+",
        default=list(DEFAULT_FIRES),
        help="Cached fire IDs for Gate G1 stress matrix, G2 benchmark, and G4 operational audit.",
    )
    parser.add_argument(
        "--n-trials",
        type=int,
        default=5,
        help="Alternating single-core benchmark trials per side (must be >= 5; default: 5).",
    )
    parser.add_argument(
        "--g0-only",
        action="store_true",
        help="Run only fast static Gate G0 checks (freeze, author/watermark, wording, manifests, locked-zip, AST).",
    )
    parser.add_argument(
        "--run-pytest",
        action="store_true",
        help="Execute pytest inside Gate G3 (otherwise Gate G3 records skipped status).",
    )
    parser.add_argument(
        "--pytest-targets",
        nargs="+",
        default=["tests/test_sw5_stress_audit.py"],
        help="Pytest target paths when --run-pytest is enabled.",
    )
    parser.add_argument(
        "--no-working-tree",
        action="store_true",
        help="Audit only committed git history base_ref..HEAD (ignore uncommitted working-tree files).",
    )
    parser.add_argument(
        "--out-json",
        type=Path,
        default=None,
        help="Optional output path for atomic JSON audit report.",
    )
    parser.add_argument(
        "--out-md",
        type=Path,
        default=None,
        help="Optional output path for Markdown audit report.",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    target_repo = args.target_repo.resolve()
    check_wt = not bool(args.no_working_tree)

    if args.g0_only:
        g0 = run_gate_g0(target_repo, base_ref=args.base_ref, check_working_tree=check_wt)
        payload = {"mode": "g0_only", "target_repo": str(target_repo), "base_ref": args.base_ref, "G0": g0.to_dict()}
        if args.out_json is not None:
            atomic_write_json(args.out_json, payload)
        status = "PASS" if g0.passed else "FAIL"
        print(f"[wfg_campaign_gate] G0={status} | {g0.summary}")
        for v in g0.violations:
            print(f"  - VIOLATION: {v}")
        return 0 if g0.passed else 1

    report = run_full_campaign_audit(
        target_repo,
        base_ref=args.base_ref,
        fire_ids=tuple(args.fires),
        n_trials=int(args.n_trials),
        skip_pytest=not bool(args.run_pytest),
        pytest_targets=tuple(args.pytest_targets),
        check_working_tree=check_wt,
    )

    if args.out_json is not None:
        atomic_write_json(args.out_json, report)

    md_text = render_campaign_audit_markdown(report)
    if args.out_md is not None:
        args.out_md.parent.mkdir(parents=True, exist_ok=True)
        args.out_md.write_text(md_text, encoding="utf-8")

    verdict = "PASS" if report["overall_passed"] else "FAIL"
    print(f"[wfg_campaign_gate] OVERALL={verdict} | branch={report['branch']} head={report['head_sha']} wall={report['total_wall_s']}s")
    for gid in ("G0", "G1", "G2", "G3", "G4", "G5"):
        g = report["gates"][gid]
        print(f"  [{gid}] {'PASS' if g['passed'] else 'FAIL'} | {g['summary']}")
        for v in g["violations"][:10]:
            print(f"       VIOLATION: {v}")
    return 0 if report["overall_passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
