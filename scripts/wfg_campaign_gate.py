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
import importlib
import importlib.util
import json
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

HARNESS_ROOT = Path(os.environ.get("WFG_SW5_HARNESS_ROOT", str(Path(__file__).resolve().parent.parent))).resolve()

DEFAULT_FIRES: tuple[str, ...] = (
    "camp_fire_2018",
    "palisades_2025",
    "lahaina_2023",
    "uiseong_yeongdeok_2025",
    "gangneung_2023",
)
DEFAULT_BASE_REF = "84a796e"


def _atomic_write_json(path: Path, payload: Any) -> None:
    """Write JSON atomically via temp file + os.replace without extra repo imports."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(payload, f, indent=2, sort_keys=False)
            f.write("\n")
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_path, path)
    except Exception:
        if tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass
        raise


def _load_campaign_audit_module(target_repo: Path) -> Any:
    """Load campaign_audit.py isolated against `target_repo` so all `src.*` imports come from target_repo."""
    target_resolved = target_repo.resolve()
    harness_resolved = HARNESS_ROOT.resolve()

    if target_resolved == harness_resolved:
        if str(harness_resolved) not in sys.path:
            sys.path.insert(0, str(harness_resolved))
        return importlib.import_module("src.campaign_audit")

    # Cross-worktree isolation: put ONLY target_repo first, NEVER harness_root!
    os.chdir(target_resolved)
    cleaned: list[str] = []
    for entry in sys.path:
        try:
            rp = Path(entry or ".").resolve()
        except Exception:
            cleaned.append(entry)
            continue
        if rp == harness_resolved or rp == (harness_resolved / "scripts"):
            continue
        cleaned.append(entry)
    sys.path[:] = [str(target_resolved)] + [p for p in cleaned if p != str(target_resolved)]

    # Clear any pre-imported src.* modules to prevent cross-worktree cache contamination
    for mod_name in list(sys.modules.keys()):
        if mod_name == "src" or mod_name.startswith("src.") or mod_name == "scripts" or mod_name.startswith("scripts."):
            sys.modules.pop(mod_name, None)

    ca_path = harness_resolved / "src" / "campaign_audit.py"
    spec = importlib.util.spec_from_file_location("_wfg_sw5_campaign_audit", ca_path)
    if spec is None or spec.loader is None:
        raise ImportError(f"Unable to load campaign_audit module from {ca_path}")
    mod = importlib.util.module_from_spec(spec)
    sys.modules["_wfg_sw5_campaign_audit"] = mod
    spec.loader.exec_module(mod)
    return mod


def _resolve_candidate_hook(hook_spec: str) -> Any:
    if ":" not in hook_spec:
        raise ValueError(f"--candidate-hook must be '<module>:<callable>', got {hook_spec!r}")
    mod_name, fn_name = hook_spec.split(":", 1)
    mod = importlib.import_module(mod_name.strip())
    fn = getattr(mod, fn_name.strip())
    if not callable(fn):
        raise TypeError(f"Resolved hook {hook_spec!r} is not callable")
    return fn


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
        default=HARNESS_ROOT,
        help="Target git checkout/worktree to audit across all Gates G0-G5 (default: this repo).",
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
        "--candidate-hook",
        default=None,
        help="Optional Gate G2 candidate comparator callable as '<module.path>:<callable_name>'.",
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
        default=None,
        help="Pytest target paths when --run-pytest is enabled (default: candidate repo's tests/).",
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
    orig_cwd = Path.cwd()
    args = _parse_args(argv)
    target_repo = args.target_repo.resolve()
    out_json = (orig_cwd / args.out_json).resolve() if args.out_json is not None and not args.out_json.is_absolute() else args.out_json
    out_md = (orig_cwd / args.out_md).resolve() if args.out_md is not None and not args.out_md.is_absolute() else args.out_md
    check_wt = not bool(args.no_working_tree)

    # Re-exec inside a clean isolated child Python process when auditing an external candidate repo
    if (
        not args.g0_only
        and target_repo != HARNESS_ROOT.resolve()
        and os.environ.get("WFG_SW5_ISOLATED_CHILD") != "1"
    ):
        child_argv: list[str] = [
            sys.executable,
            str(Path(__file__).resolve()),
            "--base-ref",
            str(args.base_ref),
            "--target-repo",
            str(target_repo),
            "--n-trials",
            str(args.n_trials),
            "--fires",
            *[str(f) for f in args.fires],
        ]
        if args.candidate_hook:
            child_argv.extend(["--candidate-hook", str(args.candidate_hook)])
        if args.run_pytest:
            child_argv.append("--run-pytest")
        if args.pytest_targets:
            child_argv.extend(["--pytest-targets", *[str(t) for t in args.pytest_targets]])
        if args.no_working_tree:
            child_argv.append("--no-working-tree")
        if out_json is not None:
            child_argv.extend(["--out-json", str(out_json)])
        if out_md is not None:
            child_argv.extend(["--out-md", str(out_md)])

        child_env = dict(os.environ)
        for _k in (
            "OMP_NUM_THREADS",
            "OPENBLAS_NUM_THREADS",
            "MKL_NUM_THREADS",
            "VECLIB_MAXIMUM_THREADS",
            "NUMEXPR_NUM_THREADS",
        ):
            child_env[_k] = "1"
        child_env["WFG_SW5_ISOLATED_CHILD"] = "1"
        child_env["WFG_SW5_HARNESS_ROOT"] = str(HARNESS_ROOT.resolve())
        child_env["PYTHONPATH"] = str(target_repo)
        proc = subprocess.run(child_argv, cwd=str(target_repo), env=child_env, check=False)
        return int(proc.returncode)

    ca = _load_campaign_audit_module(target_repo)

    if args.g0_only:
        g0 = ca.run_gate_g0(target_repo, base_ref=args.base_ref, check_working_tree=check_wt)
        payload = {"mode": "g0_only", "target_repo": str(target_repo), "base_ref": args.base_ref, "G0": g0.to_dict()}
        if out_json is not None:
            _atomic_write_json(out_json, payload)
        status = "PASS" if g0.passed else "FAIL"
        print(f"[wfg_campaign_gate] G0={status} | {g0.summary}")
        for v in g0.violations:
            print(f"  - VIOLATION: {v}")
        return 0 if g0.passed else 1

    cand_fn = _resolve_candidate_hook(args.candidate_hook) if args.candidate_hook else None
    report = ca.run_full_campaign_audit(
        target_repo,
        base_ref=args.base_ref,
        fire_ids=tuple(args.fires),
        n_trials=int(args.n_trials),
        skip_pytest=not bool(args.run_pytest),
        pytest_targets=tuple(args.pytest_targets) if args.pytest_targets else None,
        check_working_tree=check_wt,
        candidate_wrapper_fn=cand_fn,
    )

    if out_json is not None:
        _atomic_write_json(out_json, report)

    md_text = ca.render_campaign_audit_markdown(report)
    if out_md is not None:
        out_md.parent.mkdir(parents=True, exist_ok=True)
        out_md.write_text(md_text, encoding="utf-8")

    verdict = "PASS" if report["overall_passed"] else "FAIL"
    print(
        f"[wfg_campaign_gate] OVERALL={verdict} | branch={report['branch']} head={report['head_sha']} "
        f"runtime_src={report.get('runtime_src_root')} wall={report['total_wall_s']}s"
    )
    for gid in ("G0", "G1", "G2", "G3", "G4", "G5"):
        g = report["gates"][gid]
        print(f"  [{gid}] {'PASS' if g['passed'] else 'FAIL'} | {g['summary']}")
        for v in g["violations"][:10]:
            print(f"       VIOLATION: {v}")
    return 0 if report["overall_passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
