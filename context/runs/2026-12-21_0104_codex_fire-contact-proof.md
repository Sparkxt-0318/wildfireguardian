# Run Record: Passenger fire contact and minimum trajectory evidence
- **Date/Time (KST):** 2026-12-21 01:04
- **Agent & Model:** `codex` (`GPT-6`)
- **Commit(s):** f59c700 reviewed
- **Status:** exploratory

## 1. Goal
Identify how the transport metric could overstate evidence of completed evacuation with fixed driver behavior and communications. Design a reproducible next study.

## 2. What Was Tried & Audited Results
The Camp loader at src/data_loader.py:564–570,626–637 uses nominal travel ticks for the blocked-entry threshold. The fleet checker at src/fleet_milp.py:2075–2081,2110–2116 compares the entry time before using the traffic-adjusted arrival. A constructed input to that checker passed with entry 640 s, exit 760 s and ignition 690 s. The same times permit crossings at 664–676 or 724–736 s under the specified geometry and delay allocation. The fixture built the graph directly. No historical trips were classified.
A proposed reduction of minimum time records to interval hitting matched brute enumeration on 29,809 permanent and 50,040 finite fire-window synthetic examples. All three scripts reproduced their JSONs under wfg311. These are deterministic software checks, pending independent reimplementation. No physical or production validation. Graph refresh requests were unavailable on this pass. Used prior graph traces, current coverage checks and direct source inspection.

## 3. What Failed / Was Rejected (Preserve Dead Ends!)
An initial finite-window implementation charged for a free endpoint on boundary times 0,1,3. Corrected both endpoint rules. Rejected uniform interpolation as ground truth and separate clear crossings as evidence of a jointly possible journey. No claim to novelty for space–time prisms or interval hitting.

## 4. Files Created / Modified
[Prompt](/Users/jp/Documents/Codex/2026-09-24/fu/outputs/wfg_fire_contact_20261221/START_HERE.md) and [pilot](/Users/jp/Documents/Codex/2026-09-24/fu/outputs/wfg_fire_contact_20261221/PILOT.md) with code and JSON outputs outside the research repository. Updated the run log, idea ledger and auto-index. No change to model or benchmark status.

## 5. Open Questions & Recommended Next Step
Trace actual queue semantics and data support. Recover exact trip records, test fixed paired plans with common fire fields, distinguish forced contact from ambiguity, and examine whether the passenger advantage persists. Audit origin-level demographic coverage and literal zero entrapments separately.
