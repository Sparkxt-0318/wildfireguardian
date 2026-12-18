# Shared Multi-Agent Entry Point (Codex / Antigravity / Claude / Gemini)

**Mandatory Startup Protocol (Execute Before Any Action):**
1. Read `PROJECT_MASTER_CONTEXT.md` and `context/FRAMEWORK_STATE.json` — together they are the single source of truth for rules, frozen repos, module-level verified metrics (what worked vs. what failed), open limitations, ISEF `EAEV` strategy, and roadmap items.
2. Check the latest 3 files in `context/runs/` (sorted by filename descending) and scan `context/IDEAS_AND_TRIALS.md` so you see every recent trial, dead end, and decision made by other agents (Claude, Codex, or Gemini/Antigravity).
3. Follow **Section 2 (Standing Rules)** of `PROJECT_MASTER_CONTEXT.md` strictly:
   - Never modify frozen `Sparkxt-0318/wildfireguardian` `Main`, `wildfireguardiandata`, or `/Users/jp/Desktop/wildfire`.
   - Commit as `Siyeong Park <noreply@example.com>` with zero attribution, watermark, `"Generated with"`, or `"Co-Authored-By"` lines.
   - Use exact wording: `"blocked"` (not closed/cut off), `"time interval"`, `"leave-by"`, `"safety buffer"`, `"human review"`, `"burned area"`.

**Mandatory Handoff Protocol (Execute Before Ending Every Run):**
1. Create a **new** timestamped run log in `context/runs/YYYY-MM-DD_HHMM_<agent>_<short-topic>.md` following `context/RUN_TEMPLATE.md` (never overwrite another agent's run file — this prevents merge conflicts; always report real metrics, what worked, and what failed/dead ends).
2. Record any new ideas, rejected trials, or failure modes in `context/IDEAS_AND_TRIALS.md`, and update `context/FRAMEWORK_STATE.json` if you changed a module's verified metrics, status, linked files, or open limitations.
3. Run `python3 scripts/sync_context.py` to refresh the Living Run Index in `PROJECT_MASTER_CONTEXT.md` AND automatically rebuild the private local dashboard (`dashboard/index.html`).
4. If you changed core metrics or project status, update the relevant section in `PROJECT_MASTER_CONTEXT.md` and commit cleanly (never commit `dashboard/` or `Open_WFG_Dashboard.command`).
