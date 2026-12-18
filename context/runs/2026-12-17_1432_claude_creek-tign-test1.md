# Run Record: Creek Fire last road out, rerun with the WRF-SFIRE fire arrival time file (creek-tign test 1)

- **Date/Time (KST):** 2026-12-17 13:45 to 15:45 (CST 12:45 to 14:45)
- **Agent & Model:** `claude` (Claude Opus 5.5)
- **Commit(s):** `/Users/jp/Desktop/wfg-creek-tign` (local git, no remote), see `git log` there. Nothing was committed or pushed in this workspace, in `wfg-road-lost-first`, or in `Sparkxt-0318/wildfireguardian` / `wildfireguardiandata`.
- **Status:** `completed`

## 1. Goal
Rerun the Creek Fire last-road-out result of `wfg-road-lost-first` (commit 830a119) with the fire arrival times of `creek_tign_g.nc`, a WRF-SFIRE fire arrival time reconstruction shared by Angel Farguell (SJSU, WIRC), and measure how the result changes. For the call with Prof. Adam Kochanski and Angel at 08:00 Shanghai time on 18 December. Every result is model output, not a record of road closures.

## 2. What Was Tried & Audited Results
- **Input file.** `/Users/jp/Downloads/creek_tign_g.nc`, 184,400,908 bytes, SHA-256 c96260cf...be32, as expected; read in place, not copied. Every fact stated on 17 December was checked in `tests/test_file_facts.py` and holds (netCDF 64-bit offset, three (1, 3920, 3920) float32 variables, START_DATE 2020-09-05 00:00 UTC, unburned value 3,456,000 s, 78,300-cell zero frame, 1,796,457 burned cells from 60 s to 2,073,594 s, start near the agency origin 01:43:32 UTC, a 622-cell 0.48 km² disc burning at 60 s 20.1 km WNW), with one qualification: no road cell lies within 2 km of the disc centre to centre (nearest 2,086 m), but 2 road cells lie within 2 km edge to edge (nearest 1,393 m; it burns on 23 to 24 September in the file, so the disc sets no result).
- **Baseline reproduced unchanged** (code copied byte for byte, hashes checked): 49 of 80 blocks positive at latest times, 51 of 80 at earliest, median lead 9.9 and 8.3 min, median road-cell interval width 13.2 h, CRK_E01 MISS, CRK_E02 UNDETERMINED, CRK_E03 MISS. 10 of 10 output files byte-identical, identical solver instance hashes, verifier 163 of 163 pass in each run. Only the 20 km/h runs were not rerun.
- **Agreement check** (1,533 bounded road cells) reproduces the 17 December numbers exactly: 1,038 overlap, 141 file later (median 11.1 h), 264 file earlier (median 8.6 h), 90 with no burn (19 with a public latest bound before 29 September); median spread of file times inside a road cell 2.0 h against 13.2 h for the public interval.
- **Run F (file times):** 55 of 80 positive at latest times, 49 of 80 at earliest; median lead 42.2 and 47.8 min. 28 blocks change at latest times and 24 at earliest; in 37 of the 52 changes a cell that sets the result is one where file and public interval disagree. Every block that loses a positive lead does so because its own entry cell now cuts the last route (lead under 1 min). Road cell 15411 (file 20.3 h earlier than the public interval) sets 6 and 5 of the changes. Timed records keep their results, with leave-by times within 2.7, 0.2 and 3.9 h of the records.
- **F+P (union):** 49 and 48 of 80. **F±k (same widening for all cells):** both counts unchanged up to 6 h (one block changes on side E at 12 h); the records turn UNDETERMINED from 3 h (CRK_E01) and 6 h (all three).
- **Independent per-cell error** (added; 60 draws per k): 5 to 95 % of the count at latest times 50 to 59 at ±1 h, 50 to 61 at ±3 h, 52 to 64 at ±6 h. Independent errors bias leave-by earlier (a route is cut by its first blocked cell), so leads grow with k.
- **Start time:** moving t0 to 01:33 (WFIGS) or 01:43:32 (the file's start) changes no lead, count or record in runs P and F.
- Run F certificates checked by the vendored verifier: 163 of 163 pass on each side (U and E).
- Tests: `python3 -m pytest -q tests` in the new folder (synthetic Lambert grid reader tests, file facts, reproduction).

## 3. What Failed / Was Rejected (Preserve Dead Ends!)
- F±k with one k for every cell is close to a translation: it cannot show what an error of k hours in individual cells does to the result. Keep it as asked, but read the per-cell error test (T4) for that question.
- Independent uniform per-cell error is not neutral either: it pulls leave-by earlier and inflates leads. It bounds how far the count can move; it is not a corrected estimate.
- The data folder `/Users/jp/Desktop/wildfire` does not exist on this Mac; recorded in NEEDS.md of the new folder.

## 4. Files Created / Modified
- New repository `/Users/jp/Desktop/wfg-creek-tign/`: RESULTS.md, README.md, NEEDS.md, run_all.sh, creektign/ (reader, agreement, runs, errors, origin_disc, public_summary, figures, report), tests/, figures/fig1_agreement_map.png, figures/fig2_lead_public_vs_F.png, out/, certificates/, copied wfgrl/ and vendor/ (unchanged), reference/public_830a119/.
- In this workspace: this run log only.

## 5. Open Questions & Recommended Next Step
- Ask Angel what the 60 s disc at 37.2958 N, 119.4651 W is (a second ignition point or a run setting) and why the file's fire starts at 01:43:32 UTC.
- Ask what error in hours to attach to a single fire cell's arrival time, especially for the night of 6 to 7 September; then rerun T4 with that error model instead of a uniform one.
- Road cell 15411 and the cells around 15411 and 9797 decide most changes; checking them against any independent record would be the most useful next test.
- No number or status in PROJECT_MASTER_CONTEXT.md was changed by this run.
