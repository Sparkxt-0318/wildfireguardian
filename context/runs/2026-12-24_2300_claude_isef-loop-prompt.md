# Run Record: Claude chat, ISEF loop prompt, clean test sets and new data sources

- **Date/Time (KST):** 2026-12-24 23:00
- **Agent & Model:** `claude` (Claude Opus 5.6, claude.ai chat in the "korea code fair" Project; not a Claude Code run)
- **Commit(s):** uncommitted (this file and one entry in `context/IDEAS_AND_TRIALS.md`; nothing committed or pushed)
- **Status:** `completed`

## 1. Goal
Write one prompt that can run the ISEF development on its own, after reading the last two months of work and the arrival-time paper of Farguell et al. 2021, and hand over everything that exists only on this Mac.

## 2. What Was Tried & Audited Results
- **Rehearsal in a cloud copy.** Public repo, `exp18-adaptive-multiepoch-cartography` (84a796e), plus the git-ignored caches of this folder: `259/259` tests pass in 6 min 5 s on two cores in a clean Python environment. The package list needs `requests`.
- **One theory check** on leave-by times passed (`tools/bridge_check.py` in the private lab repo). A check, not a proof.
- **VIIRS fire files without a login** since February 2024: `noaa-nesdis-snpp-pds`, `noaa-nesdis-n20-pds`, `noaa-nesdis-n21-pds`, folder `VIIRS_EFIRE_VIIRSI_EDR/`. They hold the fire mask with clear pixels. Uiseong box on 25 March 2025: nine looks, up to 1,246 fire pixels, files 24 to 94 min after the look.
- **S-NPP** sent its last fire files on 2 November 2026.
- **Crew-mapped spot fires.** The 2018, 2019 and 2020 US operations archives keep "Spot Fire" as its own category: 1,186, 534 and 698 approved points on 58, 23 and 75 incident names; 595 have an observation time. From 2021 on the category is mixed with hot spots.
- **Fires with five or more infrared-mapped outline times:** 18 (2020), 42 (2021), 42 (2022), 29 (2023), 74 (2024), 42 (2025). Counted from attributes only.
- **The 2026 US archive** was not public on 24 December. Creation dates of earlier ones: 14 Jan 2021, 21 Jan 2022, 4 Jan 2023, 22 Jan 2024, 15 Jan 2025, 30 Jan 2026.

## 3. What Failed / Was Rejected (Preserve Dead Ends!)
- **The closed lists b, c and d are not untouched.** `research/drift/measurements/compact/FULL_COMPONENT_LEDGER.csv` on `research/continuation-and-spotting-2026-12-13` contains 14 of 30, 20 of 30 and 20 of 31 of their fires. Do not use them as a confirmatory set. Use the 2026 archive.
- **Exp 18, to settle before quoting:** the C3 gate changed after Camp was seen (83.7% to 86.2%); "every sub-step strictly dominated" does not match its own table for C1 (simulated entrapments 10,420.1 to 10,502.6) and C2 (M03 entrapments 13,266.4 to 13,862.9); joint flow over reference is above 1 at Uiseong (2.09), Uljin (1.67) and Lahaina (1.15), so the compact map is not a safe bound there.
- The public Mendeley link of the airborne archive answers 403 to cloud machines. Use the local copy.
- `ftp.wildfire.gov/public/incident_specific_data` is gone from the public area. Infrared products there now need a FAMAuth login.

## 4. Files Created / Modified
- `/Users/jp/Desktop/wfg-isef-loop/repo`: git repo with branches `main` (prompt, rules, four tools) and `handoff` (Mac-only branches as a bundle, caches, open airborne outlines, locked test file). Not pushed.
- This file and one entry in `context/IDEAS_AND_TRIALS.md`.

## 5. Open Questions & Recommended Next Step
- John creates the private repo and starts the loop. Until then nobody else is working on it.
- The live service has had no satellite data since 19 November. The free files above can replace FIRMS.
