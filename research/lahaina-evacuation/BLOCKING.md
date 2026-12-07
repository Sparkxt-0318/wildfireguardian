# BLOCKING: road blockings on 8 August 2023, rebuilt from published reports

This is a timeline rebuilt from reports. Every time below is a reported time, or a bound inferred from where an
entry sits in a report's sequence; none was measured for this work. Times are HST on 8 August 2023.

Sources, opened and checked page by page (REFERENCES_CHECK.md):

* **FSRI**: UL Fire Safety Research Institute, *Lahaina Fire Comprehensive Timeline Report*, 17 April 2024
  (redacted final), DOI 10.54206/102376/VQKQ5427. Page numbers are the printed page numbers.
* **MPD-AAR**: Maui Police Department, *Maui Wildfires August 2023 Preliminary After Action Report* (2024).
  Page numbers are the printed "N | P a g e" footers.
* **MFD after-action report**: not obtained. Every copy found sits behind a bot-verification page, which was not
  bypassed (NEEDS.md). No time below rests on it.

Event table: `data/blocking_events.csv` (one row per road or road group, mapped to the exact edge names of
data/network.json). Per-edge time intervals for every timeline: `data/blocking_sets.csv`.

## Three timelines

* **early**: each blocking starts at its earliest supported time and ends at its latest supported reopening, so
  more is blocked. Events marked "early only" are included.
* **late**: each blocking starts at its latest supported time and ends at its earliest supported reopening, so
  less is blocked. "Early only" events are left out.
* **paper**: their network sequence (NETWORK.md). An edge is blocked while it is absent from the active network,
  except that a road present in PM Base is not blocked during the AM networks (there its absence is model scope,
  not a blockage).

How a blocking becomes solver input: a road blocked over the clock interval [b, r) cannot be started at any second
t whose drive [t, t + D] meets [b, r). That gives the start seconds [b − D, r − 1], or [b − D, 19:30] if no reopening
is stated. With their model's travel times (Step 5a), the same rule uses the time-dependent arrival t + D(t).

## Events used

| id | road (directions) | cause | blocked from: early / late | usable again: early / late | sources |
|---|---|---|---|---|---|
| E01 | Hwy-30 between Lahainaluna Rd and Papalaua St (both) | downed poles and power lines | 13:25 / 14:20 | not stated | MPD-AAR p.32; FSRI p.204 (table 4.3.3.2, item 10), p.207, p.232; FSRI p.143 (16:00 barricade at Lahainaluna/Hwy-30) |
| E02 | Lahainaluna Rd, Front St–Waine'e St (both) | metal roofing debris, live wires | 12:36 / 14:40 | not stated | MPD-AAR p.32 (12:36); FSRI p.204 item 11 (time unavailable), p.207 (between the 14:21 and 14:40 entries) |
| E03 | Lahaina Bypass, Lahainaluna Rd–Keawe St | fire crossed the Bypass; blocked by officers | 15:22 / 15:26 | not stated / 16:29 | MPD-AAR p.34 (15:22); FSRI p.204 item 14 (15:26; reopened southbound after the fire passed, no time), p.211; MPD-AAR p.37 (16:29 Bypass clear of smoke and fire) |
| E04 | Bypass south of Lahainaluna Rd (exit and source) | fire at the Bypass / Lahainaluna Rd intersection | 15:22 / 15:26 | not stated / 16:29 | as E03 |
| E05 | Lahainaluna Rd above the Bypass (source road) | fire | 15:22 / 15:26 | not stated | MPD-AAR p.33 (14:55 fire at Kuialua St), p.34; FSRI p.209, p.204 item 14 |
| E06 | Lahainaluna Rd eastbound from Hwy-30 (inbound blocked) | police blocking of inbound traffic; both lanes used westbound | 15:20 / 15:28 | not stated | MPD-AAR p.34 (15:20, 15:28); FSRI p.209 (15:23), p.143 (16:00 barricade) |
| E07 | Lahainaluna Rd eastbound at Kelawea St | police traffic control for the morning fire | 11:00 / — (early only) | 14:17 / — | FSRI p.204 item 3 (opened after fire control, no time), p.205; MPD-AAR p.32 (14:17 morning fire reported out; used as the latest bound) |
| E08 | Lahainaluna Rd near Pauoa St (westbound) | structure collapse across the road | 16:20 / 16:20 | not stated | FSRI p.144 |
| E09 | Lahainaluna Rd westbound, Hwy-30 to Bypass | fire; "blocked in multiple locations" | 16:32 / 16:34 | not stated | FSRI p.133 (16:32), p.120 (16:34) |
| E10 | Paunau St (source road) | fire | 16:32 / 16:32 | not stated | FSRI p.133 |
| E11 | Dickenson St, all segments (both) | fire; way in and way out lost | 16:36 / 16:36 | not stated | FSRI p.205 item 17, p.213 |
| E12 | Waine'e St at Dickenson St (both) | fire | 16:26 / 16:36 | not stated | FSRI p.205 item 17, p.213 (16:36). The early bound 16:26 is MPD-AAR p.36: "multiple structure fires along Wainee Street", street being evacuated. That entry does not say the road was blocked; it is used only as the earliest time a blocking is plausible. |
| E13 | Waine'e St, Lahainaluna Rd–Dickenson St (both) | leaning utility pole; blocked by MPD | 11:00 / — (early only) | not stated | FSRI p.231 (table 4.3.4.1; reported 05:51; blocking time not stated) |
| E14 | South exits: Hwy-30, Front St, Waine'e St towards Hokiokio Pl | downed utility poles across Hwy-30 | 11:00 / 11:00 | 16:48 / 16:37 | FSRI p.231 (southbound lane cleared about 16:48), p.205 item 6b, p.214 (16:47); MPD-AAR p.37 (16:37) |
| E15 | Hwy-30 at Shaw St (south exit and south source) | fire | 17:37 / 17:54 | not stated | FSRI p.214 (traffic post kept until about 17:37); MPD-AAR p.38 (17:54) |
| E16 | Front St south of Lahainaluna Rd (both) | fire, no visibility | 17:10 / 19:00 | not stated | FSRI p.214 (17:10); MPD-AAR p.39 and FSRI p.64 (19:00) |
| E17 | Front St north of Lahainaluna Rd (both) | fire | 19:00 / 19:00 | not stated | MPD-AAR p.39; FSRI p.64 |
| E18 | Front St at its south end (exit and source) | fire | 19:00 / 19:14 | not stated | FSRI p.64 |
| E19 | Hwy-30 at Kenui St (both) | fire | 17:55 / 17:55 | not stated | FSRI p.57 |
| E20 | Prison St, both segments (both) | fire | 18:00 / 18:00 | not stated | FSRI p.57 |
| E21 | Komo Mai St (source road) | fire debris (tree and sign) | 18:57 / — (early only) | not stated | FSRI p.106 |
| E22 | Oil Road (exit) | locked gate, opened by an officer | 11:00 / 11:00 | 16:29 / 15:26 | FSRI p.211 (after the 15:26 entry), p.204 item 16, p.213 (16:29 all gates open) |
| E23 | Gateway shopping centre (exit of their model) | not a road blockage: the time officers began directing traffic there | 11:00 / 11:00 | 15:56 / 15:26 | FSRI p.211 |
| E24 | Dirt road from the Kelawea neighbourhood (source road) | locked gate, cut open | 11:00 / 11:00 | 16:45 / 16:45 | FSRI p.213 |

"Not stated" means no source gives a time the road was usable again, so the blocking lasts to the end of the horizon
(19:30). A blocking "from 11:00" began before the horizon starts.

## Reports considered and not used

| id | report | why not used |
|---|---|---|
| N01 | Hwy-30 between Keawe St and Kapunakea St, five poles down (FSRI p.232, 15:01; MPD-AAR p.33, 14:50) | lanes blocked, but the report says it was possible to drive around |
| N02 | Hwy-30 near Lahaina Civic Center, poles down (FSRI p.232) | outside the network (north of the exit); road not fully blocked |
| N03 | Keawe St northbound right-turn lane at Hwy-30 (FSRI p.231, p.203) | one lane blocked, not the road |
| N04 | Kelawea St between Kauhi Pl and Aki St, downed lines (FSRI p.204; MPD-AAR p.31) | not a road of their network |
| N05 | Dickenson St and Mill St east of Hwy-30, poles falling (MPD-AAR p.32) | east of Hwy-30, not in the network |
| N06 | Front St impassable due to traffic, 17:02 (FSRI p.121) | congestion is not a blockage in this model |
| N07 | Kahoma Village / Puunoa Pl structure fires (MPD-AAR p.38, p.39; FSRI p.214) | no road reported blocked |

## Where the paper's sequence and the reports differ

* The paper (section 5.2.1) puts the 13:25 incident "between Papalaua Street and Lahainaluna Road" and represents it
  by removing Papalaua Street. MPD-AAR p.32 and FSRI p.204/p.207/p.232 describe Hwy-30 between Lahainaluna Rd and
  Papalaua St as blocked ("Police close roadway"). That is edge `hwy30 3`, which stays open in their model. The source-based timelines block
  `hwy30 3` (E01) and leave Papalaua St open. With Papalaua St open, the route Waine'e St → Papalaua St → Hwy-30
  north goes around the blocking (RESULTS.md, Step 4: E01 changes no origin's answer). This is question 1 in
  SUMMARY_FOR_UCLA.md.
* The paper places the metal-roof incident on Lahainaluna Rd at about 14:21 (AM 3). MPD-AAR p.32 logs a road blocking
  there at 12:36. The early timeline uses 12:36 and the late timeline 14:40.
* Their PM 2 begins at 15:26 (code step counts) and the paper says 15:25. PM Base begins at 14:55 by the step
  counts, and at 15:00 in the paper's text.

## Blocking sets as time intervals

`data/blocking_sets.csv` lists, for each timeline and each blocked edge: the events, the blocked clock intervals
[from, until), the start-second set given to the solver (closed intervals, seconds after 11:00), and the free-speed
D. The early timeline blocks 73 edges, the late 70 and the paper 42. Written by `tools/write_blocking_sets.py`.
