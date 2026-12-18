#!/usr/bin/env python3
"""
WildfireGuardian-ISEF Cloud Sync & Atomic Checkpointing Utility.

Ensures zero quality compromise between local Mac and GCP Spot VM runs:
- Atomic JSON writes (temp file + os.replace) so Spot VM preemption never corrupts outputs.
- Mandatory pytest verification before uploading experiment results to GCS.
- Clean sync of heavy datasets and verified results with gs://wildfireguardian-isef-data.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

DEFAULT_BUCKET = os.environ.get("GCS_BUCKET", "gs://wildfireguardian-isef-data")
REPO_ROOT = Path(__file__).resolve().parent.parent


def atomic_write_json(path: str | Path, payload: Any, indent: int = 2) -> Path:
    """Write JSON atomically so interruption/preemption never leaves a half-written file."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=target.parent, prefix=f".{target.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(payload, f, indent=indent, ensure_ascii=False)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_name, target)
    except Exception:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)
        raise
    return target


def _run(cmd: list[str], check: bool = True) -> subprocess.CompletedProcess:
    print(f"[cloud_sync] $ {' '.join(cmd)}")
    return subprocess.run(cmd, cwd=REPO_ROOT, check=check)


def sync_inputs(direction: str, bucket: str, folders: list[str]) -> None:
    for folder in folders:
        local_dir = REPO_ROOT / folder
        remote_dir = f"{bucket.rstrip('/')}/inputs/{folder.strip('/')}"
        if direction == "up":
            if not local_dir.exists():
                print(f"[cloud_sync] Skipping missing local folder: {local_dir}")
                continue
            _run(["gcloud", "storage", "rsync", "-r", str(local_dir), remote_dir])
        elif direction == "down":
            local_dir.mkdir(parents=True, exist_ok=True)
            _run(["gcloud", "storage", "rsync", "-r", remote_dir, str(local_dir)])
        else:
            raise ValueError(f"Unknown direction: {direction}")


def verify_and_upload_results(bucket: str, results_dir: str, skip_pytest: bool = False) -> None:
    local_dir = REPO_ROOT / results_dir
    if not local_dir.exists():
        raise FileNotFoundError(f"Results directory not found: {local_dir}")

    if not skip_pytest:
        print("[cloud_sync] Running pytest verification gate before cloud upload...")
        _run([sys.executable, "-m", "pytest", "-q"])

    remote_dir = f"{bucket.rstrip('/')}/results/{results_dir.strip('/')}"
    _run(["gcloud", "storage", "rsync", "-r", str(local_dir), remote_dir])
    print(f"[cloud_sync] Verified and synced {results_dir} -> {remote_dir}")


def download_results(bucket: str, results_dir: str) -> None:
    local_dir = REPO_ROOT / results_dir
    local_dir.mkdir(parents=True, exist_ok=True)
    remote_dir = f"{bucket.rstrip('/')}/results/{results_dir.strip('/')}"
    _run(["gcloud", "storage", "rsync", "-r", remote_dir, str(local_dir)])
    print(f"[cloud_sync] Downloaded {remote_dir} -> {results_dir}")


def main() -> None:
    parser = argparse.ArgumentParser(description="WildfireGuardian-ISEF GCS sync utility")
    parser.add_argument("--bucket", default=DEFAULT_BUCKET, help=f"GCS bucket URI (default: {DEFAULT_BUCKET})")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_up = sub.add_parser("upload-inputs", help="Sync local input datasets to GCS")
    p_up.add_argument("folders", nargs="+", help="Relative folders (e.g. data_cache data_exp9)")

    p_dn = sub.add_parser("download-inputs", help="Sync GCS input datasets to local/VM")
    p_dn.add_argument("folders", nargs="+", help="Relative folders (e.g. data_cache data_exp9)")

    p_res_up = sub.add_parser("verify-and-upload", help="Run pytest then sync results dir to GCS")
    p_res_up.add_argument("results_dir", help="Relative results folder (e.g. results_exp11)")
    p_res_up.add_argument("--skip-pytest", action="store_true", help="Skip pytest gate (use only for partial checkpoints)")

    p_res_dn = sub.add_parser("download-results", help="Pull verified results dir from GCS")
    p_res_dn.add_argument("results_dir", help="Relative results folder (e.g. results_exp11)")

    args = parser.parse_args()
    if args.cmd == "upload-inputs":
        sync_inputs("up", args.bucket, args.folders)
    elif args.cmd == "download-inputs":
        sync_inputs("down", args.bucket, args.folders)
    elif args.cmd == "verify-and-upload":
        verify_and_upload_results(args.bucket, args.results_dir, skip_pytest=args.skip_pytest)
    elif args.cmd == "download-results":
        download_results(args.bucket, args.results_dir)


if __name__ == "__main__":
    main()
