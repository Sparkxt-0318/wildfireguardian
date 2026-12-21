# Run Record: Information delay certification and experimental prompts
- **Date/Time (KST):** 2026-12-21 00:47
- **Agent & Model:** `codex` (`GPT-6`)
- **Commit(s):** design against f59c700
- **Status:** exploratory

## 1. Goal
Design independent traffic and ember studies and propose a wildfire-specific policy certificate.

## 2. What Was Tried & Audited Results
Reviewed the standalone verifier and the shared trip check called by the fleet solver and experiment runner. Proposed two witnesses for the maximum delay at which observation-dependent decisions can still complete a modeled journey. No experiments or metric updates.

## 3. What Failed / Was Rejected (Preserve Dead Ends!)
Separate feasible paths with advance knowledge cannot establish a common action before a distinguishing report arrives. Monotonicity requires that earlier reports can be buffered without changing physical state.

## 4. Files Created / Modified
[Local prompts and design](/Users/jp/Documents/Codex/2026-09-24/fu/outputs/wfg_research_prompts_20261221/wildfireguardian_research_briefs.zip), this log, ideas ledger and synchronized index.

## 5. Open Questions & Recommended Next Step
Test the fork fixture against exhaustive policy enumeration and investigate prior art in dynamic controllability and partial-observation games before any novelty claim.
