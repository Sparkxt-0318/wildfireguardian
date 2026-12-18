#!/usr/bin/env python3
"""Generate the private local WildfireGuardian Research Framework & Multi-Agent Dashboard
at dashboard/index.html using Python stdlib only.

Reads:
  - context/FRAMEWORK_STATE.json
  - context/runs/*.md
  - live git metadata (current branch, worktrees, recent commits)
"""
from __future__ import annotations

import json
import re
import subprocess
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
STATE_PATH = ROOT / "context" / "FRAMEWORK_STATE.json"
RUNS_DIR = ROOT / "context" / "runs"
OUT_DIR = ROOT / "dashboard"
OUT_HTML = OUT_DIR / "index.html"


def _run_git(args: list[str]) -> str:
    try:
        res = subprocess.run(
            ["git", *args],
            cwd=str(ROOT),
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
        return res.stdout.strip() if res.returncode == 0 else ""
    except Exception:
        return ""


def collect_git_info() -> dict:
    branch = _run_git(["rev-parse", "--abbrev-ref", "HEAD"]) or "unknown"
    head_short = _run_git(["rev-parse", "--short", "HEAD"]) or "unknown"
    status_lines = [ln for ln in _run_git(["status", "-sb"]).splitlines() if ln.strip()]

    worktrees: list[dict] = []
    wt_raw = _run_git(["worktree", "list", "--porcelain"])
    cur: dict = {}
    for line in wt_raw.splitlines():
        if not line.strip():
            if cur:
                worktrees.append(cur)
                cur = {}
            continue
        if line.startswith("worktree "):
            cur["path"] = line.split(" ", 1)[1].strip()
        elif line.startswith("HEAD "):
            cur["head"] = line.split(" ", 1)[1].strip()[:7]
        elif line.startswith("branch "):
            cur["branch"] = line.split(" ", 1)[1].strip().replace("refs/heads/", "")
    if cur:
        worktrees.append(cur)

    commits_raw = _run_git(["log", "-n", "30", "--date=short", "--format=%h|%ad|%an|%s"])
    commits: list[dict] = []
    for ln in commits_raw.splitlines():
        parts = ln.split("|", 3)
        if len(parts) == 4:
            commits.append({
                "hash": parts[0],
                "date": parts[1],
                "author": parts[2],
                "subject": parts[3],
            })

    return {
        "repo_path": str(ROOT),
        "branch": branch,
        "head": head_short,
        "dirty_count": max(0, len(status_lines) - 1),
        "worktrees": worktrees,
        "commits": commits,
    }


def _extract_agent_key(agent_raw: str, filename: str) -> str:
    low = (agent_raw + " " + filename).lower()
    if "antigravity" in low:
        return "antigravity"
    if "codex" in low:
        return "codex"
    if "claude" in low:
        return "claude"
    if "gemini" in low:
        return "gemini"
    return "other"


def _normalize_status(status_raw: str) -> str:
    low = status_raw.lower()
    if "block" in low or "fail" in low:
        return "blocked"
    if "explor" in low:
        return "exploratory"
    if "partial" in low or "progress" in low:
        return "partial"
    if "complet" in low or "done" in low or "pass" in low:
        return "completed"
    return "other"


def _extract_section(text: str, heading_pattern: str) -> str:
    m = re.search(rf"^##\s+{heading_pattern}.*?\n(.*?)(?=^##\s+|\Z)", text, flags=re.MULTILINE | re.DOTALL | re.IGNORECASE)
    if not m:
        return ""
    body = m.group(1).strip()
    return body[:2200] + ("..." if len(body) > 2200 else "")


def parse_runs(nodes: list[dict]) -> list[dict]:
    runs: list[dict] = []
    if not RUNS_DIR.exists():
        return runs

    for path in sorted(RUNS_DIR.glob("*.md"), reverse=True):
        text = path.read_text(encoding="utf-8", errors="replace")
        title = path.stem
        dt_str = path.stem[:15].replace("_", " ")
        agent_raw = "unknown"
        commits = "-"
        status_raw = "unknown"

        for line in text.splitlines()[:25]:
            if line.startswith("# "):
                title = line[2:].replace("Run Record:", "").strip()
            elif line.startswith("- **Date/Time"):
                dt_str = line.split(":**", 1)[-1].strip()
            elif line.startswith("- **Agent"):
                agent_raw = line.split(":**", 1)[-1].strip()
            elif line.startswith("- **Commit"):
                commits = line.split(":**", 1)[-1].strip()
            elif line.startswith("- **Status"):
                status_raw = line.split(":**", 1)[-1].strip()

        agent_key = _extract_agent_key(agent_raw, path.name)
        status_key = _normalize_status(status_raw)

        goal = _extract_section(text, r"1\.\s*Goal")
        results = _extract_section(text, r"2\.\s*What Was Tried")
        failed = _extract_section(text, r"3\.\s*What Failed")
        files_mod = _extract_section(text, r"4\.\s*Files")
        next_step = _extract_section(text, r"5\.\s*Open Questions")

        haystack = (path.name + " " + title + " " + goal + " " + results[:600]).lower()
        matched_nodes: list[str] = []
        for nd in nodes:
            tags = [t.lower() for t in nd.get("tags", [])]
            if any(tag in haystack for tag in tags):
                matched_nodes.append(nd["id"])
        if not matched_nodes:
            matched_nodes = ["experimental-rd"] if status_key == "exploratory" else ["verification"]

        runs.append({
            "filename": path.name,
            "rel_path": f"context/runs/{path.name}",
            "abs_path": str(path),
            "title": title,
            "datetime": dt_str,
            "agent_key": agent_key,
            "agent_raw": agent_raw.replace("`", ""),
            "status_key": status_key,
            "status_raw": status_raw.replace("`", ""),
            "commits": commits.replace("`", ""),
            "goal": goal,
            "results": results,
            "failed": failed,
            "files_mod": files_mod,
            "next_step": next_step,
            "matched_nodes": matched_nodes,
        })
    return runs


def build_html(payload: dict) -> str:
    data_json = json.dumps(payload, ensure_ascii=False).replace("</script>", "<\\/script>")
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8" />
<meta name="viewport" content="width=device-width, initial-scale=1.0" />
<title>WildfireGuardian Command Dashboard (Private)</title>
<style>
  :root {{
    --bg: #f6f7f9;
    --surface: #ffffff;
    --surface-2: #f0f2f5;
    --border: #dfe3ea;
    --text: #161b26;
    --muted: #5a6477;
    --accent: #14532d;
    --accent-soft: #e8f5ec;
    --accent-border: #86c59c;
    --blue: #1d4ed8;
    --blue-soft: #eff6ff;
    --amber: #b45309;
    --amber-soft: #fffbeb;
    --amber-border: #f3c978;
    --red: #b91c1c;
    --red-soft: #fef2f2;
    --red-border: #f5b3b3;
    --purple: #6d28d9;
    --purple-soft: #f5f3ff;
    --shadow: 0 2px 8px rgba(15, 23, 42, 0.05);
    --radius: 12px;
    --mono: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
    --sans: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Inter, sans-serif;
  }}
  * {{ box-sizing: border-box; }}
  body {{
    margin: 0;
    font-family: var(--sans);
    background: var(--bg);
    color: var(--text);
    line-height: 1.5;
  }}
  a {{ color: var(--blue); text-decoration: none; }}
  a:hover {{ text-decoration: underline; }}

  /* Header */
  .topbar {{
    background: #101828;
    color: #f8fafc;
    padding: 16px 24px;
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    justify-content: space-between;
    gap: 12px;
    border-bottom: 1px solid #1e293b;
  }}
  .brand h1 {{
    margin: 0;
    font-size: 18px;
    font-weight: 700;
    letter-spacing: -0.01em;
    display: flex;
    align-items: center;
    gap: 8px;
  }}
  .brand .pill-private {{
    font-size: 11px;
    font-weight: 600;
    background: #1e293b;
    color: #93c5fd;
    padding: 2px 8px;
    border-radius: 999px;
    border: 1px solid #334155;
  }}
  .brand p {{
    margin: 3px 0 0;
    font-size: 12.5px;
    color: #94a3b8;
  }}
  .meta-strip {{
    display: flex;
    flex-wrap: wrap;
    gap: 8px;
    font-family: var(--mono);
    font-size: 11.5px;
  }}
  .meta-chip {{
    background: #1e293b;
    border: 1px solid #334155;
    color: #e2e8f0;
    padding: 4px 10px;
    border-radius: 8px;
  }}
  .meta-chip strong {{ color: #86efac; }}

  /* Nav */
  .nav {{
    background: var(--surface);
    border-bottom: 1px solid var(--border);
    padding: 0 24px;
    display: flex;
    gap: 6px;
    overflow-x: auto;
  }}
  .nav-btn {{
    background: none;
    border: none;
    border-bottom: 2.5px solid transparent;
    padding: 13px 16px;
    font-size: 13.5px;
    font-weight: 600;
    color: var(--muted);
    cursor: pointer;
    white-space: nowrap;
  }}
  .nav-btn:hover {{ color: var(--text); }}
  .nav-btn.active {{
    color: var(--accent);
    border-bottom-color: var(--accent);
  }}

  /* Main Container */
  .container {{
    max-width: 1420px;
    margin: 0 auto;
    padding: 20px 24px 48px;
  }}
  .tab-panel {{ display: none; }}
  .tab-panel.active {{ display: block; }}

  /* Cards & Badges */
  .card {{
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: var(--radius);
    padding: 18px;
    box-shadow: var(--shadow);
  }}
  .badge {{
    display: inline-flex;
    align-items: center;
    padding: 2px 8px;
    border-radius: 999px;
    font-size: 11px;
    font-weight: 600;
    text-transform: uppercase;
    letter-spacing: 0.03em;
  }}
  .b-promoted, .b-completed {{ background: var(--accent-soft); color: var(--accent); border: 1px solid var(--accent-border); }}
  .b-experimental, .b-exploratory {{ background: var(--purple-soft); color: var(--purple); border: 1px solid #d8b4fe; }}
  .b-partial {{ background: var(--amber-soft); color: var(--amber); border: 1px solid var(--amber-border); }}
  .b-blocked {{ background: var(--red-soft); color: var(--red); border: 1px solid var(--red-border); }}
  .b-agent {{ background: #eef2ff; color: #3730a3; border: 1px solid #c7d2fe; }}

  /* Framework Flow Diagram */
  .focus-banner {{
    background: var(--accent-soft);
    border: 1px solid var(--accent-border);
    color: #123c22;
    padding: 12px 16px;
    border-radius: 10px;
    font-size: 13.5px;
    margin-bottom: 18px;
  }}
  .flow-wrap {{
    display: flex;
    align-items: stretch;
    gap: 10px;
    overflow-x: auto;
    padding-bottom: 8px;
  }}
  .flow-node {{
    flex: 1 1 210px;
    min-width: 200px;
    background: var(--surface);
    border: 2px solid var(--border);
    border-radius: var(--radius);
    padding: 14px;
    cursor: pointer;
    transition: all 0.15s ease;
    display: flex;
    flex-direction: column;
    justify-content: space-between;
  }}
  .flow-node:hover {{ border-color: #64748b; transform: translateY(-2px); }}
  .flow-node.selected {{
    border-color: var(--accent);
    box-shadow: 0 0 0 3px rgba(20, 83, 45, 0.14);
    background: #fbfffc;
  }}
  .flow-node.exp-node {{
    border-style: dashed;
    border-color: #c4b5fd;
    background: #fcfaff;
  }}
  .flow-node.exp-node.selected {{
    border-style: solid;
    border-color: var(--purple);
    box-shadow: 0 0 0 3px rgba(109, 40, 217, 0.14);
  }}
  .flow-arrow {{
    display: flex;
    align-items: center;
    color: #94a3b8;
    font-size: 20px;
    font-weight: 700;
    user-select: none;
  }}
  .node-step {{
    font-family: var(--mono);
    font-size: 11px;
    font-weight: 700;
    color: var(--muted);
  }}
  .node-title {{
    font-size: 14.5px;
    font-weight: 700;
    margin: 6px 0 6px;
    line-height: 1.3;
  }}
  .node-counts {{
    display: flex;
    gap: 6px;
    flex-wrap: wrap;
    margin-top: 10px;
    font-size: 11.5px;
    font-family: var(--mono);
  }}
  .cnt-ok {{ color: var(--accent); font-weight: 600; }}
  .cnt-warn {{ color: var(--amber); font-weight: 600; }}
  .cnt-runs {{ color: var(--muted); }}

  /* Inspector */
  .inspector {{
    margin-top: 18px;
    display: grid;
    grid-template-columns: 1.35fr 1fr;
    gap: 18px;
  }}
  @media (max-width: 980px) {{
    .inspector {{ grid-template-columns: 1fr; }}
  }}
  .sec-title {{
    font-size: 12px;
    font-weight: 700;
    text-transform: uppercase;
    letter-spacing: 0.05em;
    color: var(--muted);
    margin: 16px 0 8px;
  }}
  .sec-title:first-child {{ margin-top: 0; }}

  .metric-grid {{
    display: grid;
    grid-template-columns: repeat(auto-fill, minmax(260px, 1fr));
    gap: 10px;
  }}
  .metric-card {{
    border-radius: 10px;
    padding: 11px 13px;
    border: 1px solid var(--border);
  }}
  .metric-card.good {{ background: var(--accent-soft); border-color: var(--accent-border); }}
  .metric-card.weak {{ background: var(--amber-soft); border-color: var(--amber-border); }}
  .metric-label {{ font-size: 11.5px; font-weight: 700; color: var(--muted); }}
  .metric-val {{ font-family: var(--mono); font-size: 13.5px; font-weight: 700; margin: 3px 0; color: var(--text); }}
  .metric-detail {{ font-size: 12px; color: #334155; }}

  .blocker-list {{
    margin: 0;
    padding-left: 18px;
    font-size: 13px;
    color: #7f1d1d;
  }}
  .blocker-list li {{ margin-bottom: 6px; }}

  .file-list {{
    display: flex;
    flex-direction: column;
    gap: 8px;
  }}
  .file-row {{
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 10px;
    padding: 8px 11px;
    background: var(--surface-2);
    border: 1px solid var(--border);
    border-radius: 8px;
    font-size: 12.5px;
  }}
  .file-path {{
    font-family: var(--mono);
    font-size: 11.5px;
    color: var(--muted);
  }}
  .btn-sm {{
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: 6px;
    padding: 4px 9px;
    font-size: 11.5px;
    font-weight: 600;
    cursor: pointer;
    color: var(--text);
  }}
  .btn-sm:hover {{ background: #e2e8f0; }}
  .btn-primary {{
    background: var(--accent);
    color: #fff;
    border: 1px solid var(--accent);
    border-radius: 8px;
    padding: 9px 16px;
    font-size: 13px;
    font-weight: 600;
    cursor: pointer;
  }}
  .btn-primary:hover {{ background: #166534; }}

  /* Agent Board */
  .agent-grid {{
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(300px, 1fr));
    gap: 16px;
    margin-bottom: 20px;
  }}
  .agent-card h3 {{
    margin: 0 0 6px;
    font-size: 16px;
    display: flex;
    align-items: center;
    justify-content: space-between;
  }}
  .agent-kv {{ font-size: 12.5px; margin: 5px 0; color: #334155; }}
  .agent-kv strong {{ color: var(--text); }}
  .snippet-box {{
    background: var(--surface-2);
    border-radius: 8px;
    padding: 9px 11px;
    font-size: 12px;
    white-space: pre-wrap;
    max-height: 120px;
    overflow-y: auto;
    margin-top: 6px;
    border: 1px solid var(--border);
  }}
  .snippet-box.fail {{ background: var(--red-soft); border-color: var(--red-border); }}

  /* Tables */
  table {{ width: 100%; border-collapse: collapse; font-size: 12.5px; }}
  th, td {{ text-align: left; padding: 8px 10px; border-bottom: 1px solid var(--border); }}
  th {{ font-size: 11px; text-transform: uppercase; letter-spacing: 0.04em; color: var(--muted); background: var(--surface-2); }}
  .mono {{ font-family: var(--mono); font-size: 11.5px; }}

  /* Run Logs */
  .filters {{
    display: flex;
    flex-wrap: wrap;
    gap: 10px;
    margin-bottom: 16px;
  }}
  .filters select, .filters input {{
    padding: 8px 12px;
    border: 1px solid var(--border);
    border-radius: 8px;
    font-size: 13px;
    background: var(--surface);
  }}
  .filters input {{ flex: 1 1 240px; }}
  .run-card {{
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: 10px;
    margin-bottom: 10px;
    overflow: hidden;
  }}
  .run-header {{
    padding: 12px 16px;
    cursor: pointer;
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    justify-content: space-between;
    gap: 10px;
  }}
  .run-header:hover {{ background: #f8fafc; }}
  .run-body {{
    display: none;
    padding: 14px 16px;
    border-top: 1px solid var(--border);
    background: #fcfcfd;
    font-size: 12.5px;
  }}
  .run-card.open .run-body {{ display: block; }}
  .run-cols {{
    display: grid;
    grid-template-columns: 1fr 1fr;
    gap: 12px;
    margin-top: 8px;
  }}
  @media (max-width: 820px) {{ .run-cols {{ grid-template-columns: 1fr; }} }}
  .run-sec {{
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: 8px;
    padding: 10px 12px;
    white-space: pre-wrap;
    max-height: 240px;
    overflow-y: auto;
  }}
  .run-sec.deadend {{ background: var(--red-soft); border-color: var(--red-border); }}

  /* Prompt Builder */
  .prompt-grid {{
    display: grid;
    grid-template-columns: 360px 1fr;
    gap: 18px;
  }}
  @media (max-width: 900px) {{ .prompt-grid {{ grid-template-columns: 1fr; }} }}
  .field {{ margin-bottom: 14px; }}
  .field label {{ display: block; font-size: 12px; font-weight: 700; color: var(--muted); margin-bottom: 5px; text-transform: uppercase; }}
  .field select, .field textarea {{
    width: 100%;
    padding: 9px 11px;
    border: 1px solid var(--border);
    border-radius: 8px;
    font-family: var(--sans);
    font-size: 13px;
  }}
  .prompt-out {{
    width: 100%;
    min-height: 460px;
    font-family: var(--mono);
    font-size: 12px;
    padding: 14px;
    border: 1px solid var(--border);
    border-radius: 10px;
    background: #0f172a;
    color: #e2e8f0;
    line-height: 1.55;
  }}
  .chk-list {{ display: flex; flex-direction: column; gap: 6px; font-size: 13px; }}
  .fig-preview {{
    margin-top: 8px;
    border: 1px solid var(--border);
    border-radius: 8px;
    max-width: 100%;
    display: block;
  }}
</style>
</head>
<body>

<header class="topbar">
  <div class="brand">
    <h1>WildfireGuardian Command Center <span class="pill-private">PRIVATE LOCAL</span></h1>
    <p id="subtitle"></p>
  </div>
  <div class="meta-strip" id="metaStrip"></div>
</header>

<nav class="nav">
  <button class="nav-btn active" data-tab="framework">1. Research Framework &amp; Inspector</button>
  <button class="nav-btn" data-tab="agents">2. Agent Board (Codex / Claude / Antigravity)</button>
  <button class="nav-btn" data-tab="logs">3. Unified Run Logs &amp; Dead Ends</button>
  <button class="nav-btn" data-tab="handoff">4. Synced Handoff Prompt Builder</button>
</nav>

<main class="container">
  <!-- TAB 1: FRAMEWORK -->
  <section id="tab-framework" class="tab-panel active">
    <div class="focus-banner" id="focusBanner"></div>
    <div class="sec-title">Core Evacuation Pipeline (Grounded in Environmental Mapping) &mdash; Click any module to inspect</div>
    <div class="flow-wrap" id="coreFlow"></div>
    <div class="sec-title" style="margin-top:14px;">Isolated Experimental R&amp;D Track (Opt-In Only, Kept Separate from Core)</div>
    <div class="flow-wrap" id="expFlow"></div>
    <div class="inspector" id="nodeInspector"></div>
  </section>

  <!-- TAB 2: AGENT BOARD -->
  <section id="tab-agents" class="tab-panel">
    <div class="sec-title">Latest Status by AI Agent (Who Did What, What Worked, What Failed)</div>
    <div class="agent-grid" id="agentGrid"></div>
    <div class="card" style="margin-bottom:18px;">
      <div class="sec-title">Active Git Worktrees &amp; Branches</div>
      <table>
        <thead><tr><th>Branch</th><th>HEAD</th><th>Worktree Path</th></tr></thead>
        <tbody id="wtTable"></tbody>
      </table>
    </div>
    <div class="card">
      <div class="sec-title">Recent Git Commits (Current Branch)</div>
      <table>
        <thead><tr><th>Hash</th><th>Date</th><th>Commit Message</th></tr></thead>
        <tbody id="commitTable"></tbody>
      </table>
    </div>
  </section>

  <!-- TAB 3: RUN LOGS -->
  <section id="tab-logs" class="tab-panel">
    <div class="filters">
      <select id="fAgent">
        <option value="all">All Agents</option>
        <option value="antigravity">Antigravity</option>
        <option value="codex">Codex</option>
        <option value="claude">Claude</option>
        <option value="gemini">Gemini</option>
      </select>
      <select id="fStatus">
        <option value="all">All Statuses</option>
        <option value="completed">Completed</option>
        <option value="exploratory">Exploratory</option>
        <option value="partial">Partial</option>
        <option value="blocked">Blocked</option>
      </select>
      <select id="fNode"><option value="all">All Framework Modules</option></select>
      <input id="fSearch" type="text" placeholder="Search metrics, failures, files, commits..." />
    </div>
    <div id="runFeed"></div>
  </section>

  <!-- TAB 4: HANDOFF PROMPT BUILDER -->
  <section id="tab-handoff" class="tab-panel">
    <div class="prompt-grid">
      <div class="card">
        <div class="sec-title">Configure Synced Handoff Prompt</div>
        <div class="field">
          <label>Target Agent</label>
          <select id="pAgent">
            <option value="codex">Codex</option>
            <option value="claude">Claude</option>
            <option value="antigravity">Antigravity (Gemini)</option>
          </select>
        </div>
        <div class="field">
          <label>Target Framework Module(s)</label>
          <div class="chk-list" id="pNodes"></div>
        </div>
        <div class="field">
          <label>Your Specific Task / Goal</label>
          <textarea id="pGoal" rows="4" placeholder="e.g., Resolve Camp Fire 500m recall diagnostic or integrate Exp IV-VI into manuscript..."></textarea>
        </div>
        <div class="field">
          <label><input type="checkbox" id="pCrossAgent" checked /> Include latest updates from the other agents (prevents drift)</label>
        </div>
        <button class="btn-primary" id="copyPromptBtn" style="width:100%;">Copy Synced Handoff Prompt</button>
        <div id="copyMsg" style="font-size:12px; color:var(--accent); margin-top:8px; font-weight:600;"></div>
      </div>
      <div class="card">
        <div class="sec-title">Generated Prompt (Auto-Synced to Current Repo &amp; Logs)</div>
        <textarea class="prompt-out" id="promptOut" readonly></textarea>
      </div>
    </div>
  </section>
</main>

<script>
const DATA = {data_json};
let selectedNodeId = DATA.state.nodes[0].id;

function esc(s) {{
  return String(s || "").replace(/&/g,"&amp;").replace(/</g,"&lt;").replace(/>/g,"&gt;");
}}

function copyText(txt, btn) {{
  navigator.clipboard.writeText(txt).then(() => {{
    if (btn) {{
      const orig = btn.textContent;
      btn.textContent = "Copied!";
      setTimeout(() => btn.textContent = orig, 1200);
    }}
  }});
}}

function initHeader() {{
  document.getElementById("subtitle").textContent = DATA.state.subtitle;
  document.getElementById("focusBanner").innerHTML = "<strong>Core Focus:</strong> " + esc(DATA.state.focus_statement);
  const g = DATA.git;
  document.getElementById("metaStrip").innerHTML = `
    <span class="meta-chip">branch: <strong>${{esc(g.branch)}}</strong> @ ${{esc(g.head)}}</span>
    <span class="meta-chip">worktrees: <strong>${{g.worktrees.length}}</strong></span>
    <span class="meta-chip">run logs: <strong>${{DATA.runs.length}}</strong></span>
    <span class="meta-chip">refreshed: <strong>${{esc(DATA.generated_at)}}</strong></span>
  `;
}}

function renderFlow() {{
  const coreEl = document.getElementById("coreFlow");
  const expEl = document.getElementById("expFlow");
  coreEl.innerHTML = "";
  expEl.innerHTML = "";

  const coreNodes = DATA.state.nodes.filter(n => n.track === "core");
  const expNodes = DATA.state.nodes.filter(n => n.track !== "core");

  coreNodes.forEach((n, idx) => {{
    const runsCount = DATA.runs.filter(r => r.matched_nodes.includes(n.id)).length;
    const div = document.createElement("div");
    div.className = "flow-node" + (n.id === selectedNodeId ? " selected" : "");
    div.onclick = () => {{ selectedNodeId = n.id; renderFlow(); renderInspector(); }};
    div.innerHTML = `
      <div>
        <div style="display:flex;justify-content:space-between;align-items:center;">
          <span class="node-step">STEP ${{esc(n.step)}}</span>
          <span class="badge b-${{esc(n.status)}}">${{esc(n.status)}}</span>
        </div>
        <div class="node-title">${{esc(n.short_title)}}</div>
      </div>
      <div class="node-counts">
        <span class="cnt-ok">${{n.metrics_worked.length}} wins</span>
        <span class="cnt-warn">${{n.limitations_blockers.length}} limits</span>
        <span class="cnt-runs">${{runsCount}} runs</span>
      </div>
    `;
    coreEl.appendChild(div);
    if (idx < coreNodes.length - 1) {{
      const arr = document.createElement("div");
      arr.className = "flow-arrow";
      arr.innerHTML = "&rarr;";
      coreEl.appendChild(arr);
    }}
  }});

  expNodes.forEach(n => {{
    const runsCount = DATA.runs.filter(r => r.matched_nodes.includes(n.id)).length;
    const div = document.createElement("div");
    div.className = "flow-node exp-node" + (n.id === selectedNodeId ? " selected" : "");
    div.onclick = () => {{ selectedNodeId = n.id; renderFlow(); renderInspector(); }};
    div.innerHTML = `
      <div>
        <div style="display:flex;justify-content:space-between;align-items:center;">
          <span class="node-step">${{esc(n.step)}} TRACK</span>
          <span class="badge b-${{esc(n.status)}}">${{esc(n.status)}}</span>
        </div>
        <div class="node-title">${{esc(n.title)}}</div>
      </div>
      <div class="node-counts">
        <span class="cnt-ok">${{n.metrics_worked.length}} findings</span>
        <span class="cnt-warn">${{n.metrics_failed_or_weak.length}} failed/open</span>
        <span class="cnt-runs">${{runsCount}} runs</span>
      </div>
    `;
    expEl.appendChild(div);
  }});
}}

function renderInspector() {{
  const n = DATA.state.nodes.find(x => x.id === selectedNodeId);
  const el = document.getElementById("nodeInspector");
  if (!n) return;

  const nodeRuns = DATA.runs.filter(r => r.matched_nodes.includes(n.id));
  const goodHtml = n.metrics_worked.map(m => `
    <div class="metric-card good">
      <div class="metric-label">${{esc(m.label)}}</div>
      <div class="metric-val">${{esc(m.value)}}</div>
      <div class="metric-detail">${{esc(m.detail)}}</div>
    </div>
  `).join("");

  const weakHtml = n.metrics_failed_or_weak.map(m => `
    <div class="metric-card weak">
      <div class="metric-label">${{esc(m.label)}}</div>
      <div class="metric-val">${{esc(m.value)}}</div>
      <div class="metric-detail">${{esc(m.detail)}}</div>
    </div>
  `).join("");

  const blockersHtml = n.limitations_blockers.map(b => `<li>${{esc(b)}}</li>`).join("");

  const filesHtml = n.linked_files.map(f => {{
    const abs = DATA.git.repo_path + "/" + f.path;
    const isPng = f.path.toLowerCase().endsWith(".png");
    return `
      <div class="file-row">
        <div>
          <strong>${{esc(f.label)}}</strong> <span class="badge b-agent">${{esc(f.type)}}</span><br/>
          <a class="file-path" href="file://${{encodeURI(abs)}}" target="_blank">${{esc(f.path)}}</a>
        </div>
        <button class="btn-sm" onclick="copyText('${{esc(f.path)}}', this)">Copy Path</button>
      </div>
      ${{isPng ? `<img class="fig-preview" src="../${{esc(f.path)}}" alt="${{esc(f.label)}}" loading="lazy" />` : ""}}
    `;
  }}).join("");

  const runsHtml = nodeRuns.length ? nodeRuns.map(r => `
    <div class="run-card" onclick="this.classList.toggle('open')">
      <div class="run-header">
        <div>
          <strong>${{esc(r.title)}}</strong><br/>
          <span class="mono" style="color:var(--muted);">${{esc(r.datetime)}}</span>
        </div>
        <div style="display:flex;gap:6px;align-items:center;">
          <span class="badge b-agent">${{esc(r.agent_key)}}</span>
          <span class="badge b-${{esc(r.status_key)}}">${{esc(r.status_key)}}</span>
        </div>
      </div>
      <div class="run-body" onclick="event.stopPropagation()">
        <div><strong>Commits:</strong> <span class="mono">${{esc(r.commits)}}</span> &middot; <a href="file://${{encodeURI(r.abs_path)}}" target="_blank">Open Log</a></div>
        <div class="run-cols">
          <div class="run-sec"><strong>Audited Results / What Worked</strong>\n${{esc(r.results || r.goal)}}</div>
          <div class="run-sec deadend"><strong>What Failed / Rejected Dead Ends</strong>\n${{esc(r.failed || "None recorded.")}}</div>
        </div>
        ${{r.next_step ? `<div class="run-sec" style="margin-top:8px;"><strong>Next Step / Handoff</strong>\n${{esc(r.next_step)}}</div>` : ""}}
      </div>
    </div>
  `).join("") : `<p style="font-size:13px;color:var(--muted);">No run logs matched this module yet.</p>`;

  el.innerHTML = `
    <div class="card">
      <div style="display:flex;justify-content:space-between;align-items:flex-start;gap:10px;">
        <div>
          <span class="node-step">MODULE ${{esc(n.step)}}</span>
          <h2 style="margin:2px 0 6px;font-size:19px;">${{esc(n.title)}}</h2>
        </div>
        <span class="badge b-${{esc(n.status)}}">${{esc(n.status)}}</span>
      </div>
      <p style="margin:0 0 14px;font-size:13.5px;color:#334155;">${{esc(n.summary)}}</p>

      <div class="sec-title">What Worked (Verified Real Metrics)</div>
      <div class="metric-grid">${{goodHtml}}</div>

      <div class="sec-title">What Didn't Work / Trade-Offs</div>
      <div class="metric-grid">${{weakHtml}}</div>

      <div class="sec-title">Open Limitations &amp; Blockers</div>
      <ul class="blocker-list">${{blockersHtml}}</ul>
    </div>

    <div class="card">
      <div class="sec-title">Chronological Agent Runs Touching This Module (${{nodeRuns.length}})</div>
      <div style="max-height:460px;overflow-y:auto;padding-right:4px;">${{runsHtml}}</div>

      <div class="sec-title" style="margin-top:18px;">Linked Source Files, Reports &amp; Figures</div>
      <div class="file-list">${{filesHtml}}</div>
    </div>
  `;
}}

function renderAgents() {{
  const agents = ["antigravity", "codex", "claude", "gemini"];
  const labels = {{ antigravity: "Antigravity (Gemini)", codex: "Codex", claude: "Claude", gemini: "Gemini" }};
  const grid = document.getElementById("agentGrid");
  grid.innerHTML = "";

  agents.forEach(a => {{
    const list = DATA.runs.filter(r => r.agent_key === a);
    const latest = list[0];
    const card = document.createElement("div");
    card.className = "card agent-card";
    if (!latest) {{
      card.innerHTML = `<h3>${{labels[a]}} <span class="badge">No runs</span></h3>`;
    }} else {{
      const completedCount = list.filter(x => x.status_key === "completed").length;
      const expCount = list.filter(x => x.status_key === "exploratory").length;
      card.innerHTML = `
        <h3>
          <span>${{labels[a]}}</span>
          <span class="badge b-${{esc(latest.status_key)}}">${{esc(latest.status_key)}}</span>
        </h3>
        <div class="agent-kv"><strong>Total Logged Runs:</strong> ${{list.length}} (${{completedCount}} completed, ${{expCount}} exploratory)</div>
        <div class="agent-kv"><strong>Latest Run:</strong> ${{esc(latest.title)}}</div>
        <div class="agent-kv"><strong>When:</strong> <span class="mono">${{esc(latest.datetime)}}</span></div>
        <div class="agent-kv"><strong>Commit/Branch:</strong> <span class="mono">${{esc(latest.commits)}}</span></div>
        <div class="sec-title" style="margin:10px 0 4px;">Latest Goal &amp; Outcome</div>
        <div class="snippet-box">${{esc((latest.goal + "\\n\\n" + latest.results).trim())}}</div>
        <div class="sec-title" style="margin:10px 0 4px;">What Failed / Dead Ends</div>
        <div class="snippet-box fail">${{esc(latest.failed || "No failure section logged.")}}</div>
        <div style="margin-top:10px;">
          <a class="btn-sm" href="file://${{encodeURI(latest.abs_path)}}" target="_blank">Open Full Run Log</a>
        </div>
      `;
    }}
    grid.appendChild(card);
  }});

  document.getElementById("wtTable").innerHTML = DATA.git.worktrees.map(w => `
    <tr>
      <td class="mono"><strong>${{esc(w.branch || "(detached)")}}</strong></td>
      <td class="mono">${{esc(w.head || "-")}}</td>
      <td class="mono">${{esc(w.path || "-")}}</td>
    </tr>
  `).join("");

  document.getElementById("commitTable").innerHTML = DATA.git.commits.map(c => `
    <tr>
      <td class="mono"><strong>${{esc(c.hash)}}</strong></td>
      <td class="mono">${{esc(c.date)}}</td>
      <td>${{esc(c.subject)}}</td>
    </tr>
  `).join("");
}}

function renderLogs() {{
  const fa = document.getElementById("fAgent").value;
  const fs = document.getElementById("fStatus").value;
  const fn = document.getElementById("fNode").value;
  const q = document.getElementById("fSearch").value.toLowerCase().trim();

  const filtered = DATA.runs.filter(r => {{
    if (fa !== "all" && r.agent_key !== fa) return false;
    if (fs !== "all" && r.status_key !== fs) return false;
    if (fn !== "all" && !r.matched_nodes.includes(fn)) return false;
    if (q) {{
      const blob = (r.title + " " + r.goal + " " + r.results + " " + r.failed + " " + r.commits + " " + r.files_mod).toLowerCase();
      if (!blob.includes(q)) return false;
    }}
    return true;
  }});

  const feed = document.getElementById("runFeed");
  if (!filtered.length) {{
    feed.innerHTML = `<div class="card"><p style="margin:0;color:var(--muted);">No run logs match those filters.</p></div>`;
    return;
  }}

  feed.innerHTML = filtered.map(r => `
    <div class="run-card" onclick="this.classList.toggle('open')">
      <div class="run-header">
        <div>
          <strong>${{esc(r.title)}}</strong><br/>
          <span class="mono" style="color:var(--muted);">${{esc(r.datetime)}} &middot; ${{esc(r.filename)}}</span>
        </div>
        <div style="display:flex;gap:6px;flex-wrap:wrap;align-items:center;">
          <span class="badge b-agent">${{esc(r.agent_key)}}</span>
          <span class="badge b-${{esc(r.status_key)}}">${{esc(r.status_key)}}</span>
        </div>
      </div>
      <div class="run-body" onclick="event.stopPropagation()">
        <div style="margin-bottom:8px;">
          <strong>Agent:</strong> ${{esc(r.agent_raw)}} &middot;
          <strong>Commits:</strong> <span class="mono">${{esc(r.commits)}}</span> &middot;
          <a href="file://${{encodeURI(r.abs_path)}}" target="_blank">Open Markdown File</a>
        </div>
        <div class="run-sec" style="margin-bottom:8px;"><strong>1. Goal</strong>\n${{esc(r.goal)}}</div>
        <div class="run-cols">
          <div class="run-sec"><strong>2. Audited Results / What Worked</strong>\n${{esc(r.results)}}</div>
          <div class="run-sec deadend"><strong>3. What Failed / Rejected Dead Ends</strong>\n${{esc(r.failed || "None recorded.")}}</div>
        </div>
        <div class="run-cols">
          <div class="run-sec"><strong>4. Files Created / Modified</strong>\n${{esc(r.files_mod)}}</div>
          <div class="run-sec"><strong>5. Open Questions &amp; Next Step</strong>\n${{esc(r.next_step)}}</div>
        </div>
      </div>
    </div>
  `).join("");
}}

function initPromptBuilder() {{
  const pNodes = document.getElementById("pNodes");
  const fNode = document.getElementById("fNode");
  DATA.state.nodes.forEach((n, i) => {{
    const lbl = document.createElement("label");
    lbl.innerHTML = `<input type="checkbox" value="${{esc(n.id)}}" ${{i === 2 ? "checked" : ""}} onchange="updatePrompt()" /> ${{esc(n.step)}}: ${{esc(n.short_title)}}`;
    pNodes.appendChild(lbl);

    const opt = document.createElement("option");
    opt.value = n.id;
    opt.textContent = n.step + ": " + n.short_title;
    fNode.appendChild(opt);
  }});
  document.getElementById("pAgent").onchange = updatePrompt;
  document.getElementById("pGoal").oninput = updatePrompt;
  document.getElementById("pCrossAgent").onchange = updatePrompt;
  document.getElementById("copyPromptBtn").onclick = () => {{
    copyText(document.getElementById("promptOut").value);
    document.getElementById("copyMsg").textContent = "Copied synced prompt to clipboard!";
    setTimeout(() => document.getElementById("copyMsg").textContent = "", 2000);
  }};
  updatePrompt();
}}

function updatePrompt() {{
  const targetAgent = document.getElementById("pAgent").value;
  const checked = Array.from(document.querySelectorAll("#pNodes input:checked")).map(x => x.value);
  const customGoal = document.getElementById("pGoal").value.trim() || "[Describe your exact objective for this run here]";
  const includeCross = document.getElementById("pCrossAgent").checked;

  const selectedNodes = DATA.state.nodes.filter(n => checked.includes(n.id));
  const moduleBlock = selectedNodes.map(n => {{
    const wins = n.metrics_worked.map(m => `  - [WORKED] ${{m.label}}: ${{m.value}}`).join("\\n");
    const fails = n.metrics_failed_or_weak.map(m => `  - [WEAK/FAILED] ${{m.label}}: ${{m.value}}`).join("\\n");
    const limits = n.limitations_blockers.map(l => `  - [LIMITATION] ${{l}}`).join("\\n");
    const files = n.linked_files.map(f => f.path).join(", ");
    return `### Module ${{n.step}}: ${{n.title}} (${{n.status}})\\nFiles: ${{files}}\\n${{wins}}\\n${{fails}}\\n${{limits}}`;
  }}).join("\\n\\n");

  let crossBlock = "";
  if (includeCross) {{
    const others = ["antigravity", "codex", "claude"].filter(a => a !== targetAgent);
    const lines = others.map(a => {{
      const latest = DATA.runs.find(r => r.agent_key === a);
      if (!latest) return `- ${{a}}: no logged runs yet.`;
      return `- ${{a.toUpperCase()}} (${{latest.datetime}}, status=${{latest.status_key}}): ${{latest.title}} | commits=${{latest.commits}}`;
    }}).join("\\n");
    crossBlock = `\\n## Latest Updates from Other Agents (Read-Only Sync)\\n${{lines}}\\n`;
  }}

  const prompt = `Rules for this run. Do not add any watermark or attribution line (no "Generated with", no "Co-Authored-By") to commits, pull requests or files. Never modify frozen Sparkxt-0318/wildfireguardian Main, wildfireguardiandata, /Users/jp/Desktop/wildfire, data_cache/, or results/. Commit as Siyeong Park <noreply@example.com>. Use exact wording: "blocked", "time interval", "leave-by", "safety buffer", "human review", "burned area".

## Startup Sync
- Workspace: ${{DATA.git.repo_path}} (current branch: ${{DATA.git.branch}} @ ${{DATA.git.head}})
- First read AGENTS.md, PROJECT_MASTER_CONTEXT.md, and context/FRAMEWORK_STATE.json.
${{crossBlock}}
## Objective for ${{targetAgent.toUpperCase()}}
${{customGoal}}

## Current State of Target Module(s)
${{moduleBlock || "(No specific module selected)"}}

## Mandatory End-of-Run Handoff
1. Write a new timestamped log to context/runs/YYYY-MM-DD_HHMM_${{targetAgent}}_<short-topic>.md following context/RUN_TEMPLATE.md (include real metrics, what worked, and what failed/dead ends).
2. If you changed module metrics or limitations, update context/FRAMEWORK_STATE.json and context/IDEAS_AND_TRIALS.md.
3. Run: python3 scripts/sync_context.py (this automatically refreshes PROJECT_MASTER_CONTEXT.md and dashboard/index.html).`;

  document.getElementById("promptOut").value = prompt;
}}

// Navigation
document.querySelectorAll(".nav-btn").forEach(btn => {{
  btn.onclick = () => {{
    document.querySelectorAll(".nav-btn").forEach(b => b.classList.remove("active"));
    document.querySelectorAll(".tab-panel").forEach(p => p.classList.remove("active"));
    btn.classList.add("active");
    document.getElementById("tab-" + btn.dataset.tab).classList.add("active");
  }};
}});

["fAgent", "fStatus", "fNode"].forEach(id => document.getElementById(id).onchange = renderLogs);
document.getElementById("fSearch").oninput = renderLogs;

initHeader();
renderFlow();
renderInspector();
renderAgents();
initPromptBuilder();
renderLogs();
</script>
</body>
</html>
"""


def main() -> None:
    if not STATE_PATH.exists():
        raise FileNotFoundError(f"Missing {STATE_PATH}")
    state = json.loads(STATE_PATH.read_text(encoding="utf-8"))
    git_info = collect_git_info()
    runs = parse_runs(state.get("nodes", []))
    payload = {
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M KST"),
        "state": state,
        "git": git_info,
        "runs": runs,
    }
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    OUT_HTML.write_text(build_html(payload), encoding="utf-8")
    print(f"Built private dashboard: {OUT_HTML} ({len(runs)} run logs, {len(state.get('nodes', []))} framework nodes)")


if __name__ == "__main__":
    main()
