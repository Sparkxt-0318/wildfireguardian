#!/usr/bin/env python3
"""Rebuild the auto-generated Multi-Agent Run Index inside PROJECT_MASTER_CONTEXT.md
from append-only files in context/runs/*.md (zero merge conflicts across agents)
and regenerate the private local Research Framework & Multi-Agent Dashboard."""
from __future__ import annotations

import importlib.util
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MASTER = ROOT / "PROJECT_MASTER_CONTEXT.md"
RUNS_DIR = ROOT / "context" / "runs"

START_MARKER = "<!-- AUTO-RUN-INDEX:START -->"
END_MARKER = "<!-- AUTO-RUN-INDEX:END -->"


def summarize_run(path: Path) -> str:
    text = path.read_text(encoding="utf-8")
    title = path.stem
    agent = "unknown"
    status = "unknown"
    commit = "-"
    for line in text.splitlines():
        if line.startswith("# "):
            title = line[2:].replace("Run Record:", "").strip()
        elif line.startswith("- **Agent"):
            agent = line.split(":**", 1)[-1].strip()
        elif line.startswith("- **Commit"):
            commit = line.split(":**", 1)[-1].strip()
        elif line.startswith("- **Status"):
            status = line.split(":**", 1)[-1].strip()
    rel = f"context/runs/{path.name}"
    sep = " - " if path.name >= "2026-12-25" else " — "
    return f"- [`{path.name}`]({rel}){sep}**{title}** | {agent} | {status} | {commit}"


def main() -> None:
    RUNS_DIR.mkdir(parents=True, exist_ok=True)
    run_files = sorted(RUNS_DIR.glob("*.md"), reverse=True)
    lines = [summarize_run(p) for p in run_files] if run_files else ["- *(No individual run logs recorded yet.)*"]
    block = f"{START_MARKER}\n" + "\n".join(lines) + f"\n{END_MARKER}"

    master_text = MASTER.read_text(encoding="utf-8")
    if START_MARKER in master_text and END_MARKER in master_text:
        new_text = re.sub(
            rf"{re.escape(START_MARKER)}.*?{re.escape(END_MARKER)}",
            block,
            master_text,
            flags=re.DOTALL,
        )
    else:
        new_text = master_text.rstrip() + "\n\n### Auto-Synced Multi-Agent Run Index (`context/runs/`)\n\n" + block + "\n"

    MASTER.write_text(new_text, encoding="utf-8")
    print(f"Synced {len(run_files)} run record(s) into {MASTER.name}")

    # Rebuild the private local Research Framework & Multi-Agent Command Dashboard
    try:
        dash_script = Path(__file__).resolve().parent / "build_dashboard.py"
        if dash_script.exists():
            spec = importlib.util.spec_from_file_location("build_dashboard", dash_script)
            if spec and spec.loader:
                mod = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(mod)
                mod.main()
    except Exception as exc:
        print(f"Warning: dashboard rebuild skipped ({exc})")


if __name__ == "__main__":
    main()
