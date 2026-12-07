# RESULTS

Everything below is model output on a timeline rebuilt from reports (BLOCKING.md), on the road network of Lu et al.
(NETWORK.md). A feasible departure means only this: in the model, a vehicle leaving that origin at that second can
reach an exit along roads that no blocking in the timeline has blocked by the time it drives them. It says nothing
about smoke, visibility, traffic (except in Step 5a), information, or any person's situation. A road that no source
reports blocked counts as open. Clock times are HST on 8 August 2023; the horizon is 11:00–19:30. Every number is
listed with its file and line in NUMBERS.md.

## The network and its blockings

![network](figures/fig1_network_blocking.png)

**Figure 1.** The road network of Lu et al. (67 street segments of their label map; both directions share one segment),
coloured by the earliest blocking of either direction in the early timeline (24 events, BLOCKING.md). Blocking moves
inward from the Bypass and upper Lahainaluna Rd (15:20–15:26) to the streets between Lahainaluna Rd and Dickenson
St (16:20–16:36), and reaches Front St and Hwy-30 north of Kenui St last (17:55–19:00). Hwy-30 between Front St and
the north exit is never blocked in the sourced timeline (grey). Triangles: exits of their model; Gateway and Oil Road
are not in their label map.

## Step 3: feasible departure time intervals per origin

Backward search from the 7 exits (the solver copy, `wfg/deadline_field/core.py`), free-speed travel times, no
waiting. The route is the earliest-arrival route at the leave-by time (the latest feasible departure); "edges" is its
number of edges. Full output: runs/step3.json, runs/step3_origins.csv.

| origin (source road) | early: feasible departures | early: leave-by | exit (early) | edges | late: feasible departures | late: leave-by | paper: leave-by |
|---|---|---|---|---|---|---|---|
| baker left | 11:00–18:56 | 18:56:47 | Hwy-30 north | 5 | 11:00–18:57 | 18:57:53 | 19:27:52 |
| baker right | 11:00–18:56 | 18:56:16 | Hwy-30 north | 7 | 11:00–18:57 | 18:57:27 | 19:28:08 |
| bypass 0: source -> lahainaluna | 11:00–15:21 | 15:21:57 | Hwy-30 north | 16 | 11:00–15:25; 16:29–19:29 | 19:29:56 | 19:29:56 |
| canal | 11:00–17:09 | 17:09:46 | Front St south | 3 | 11:00–18:59 | 18:59:46 | 19:29:45 |
| dirt road | none | – | – | – | none | – | 19:29:21 |
| front 0: source -> prison | 11:00–18:59 | 18:59:55 | Front St south | 2 | 11:00–19:13 | 19:13:55 | 19:29:56 |
| hale | 11:00–19:29 | 19:29:30 | Waine'e St south | 3 | 11:00–19:29 | 19:29:30 | 19:29:30 |
| hwy30 0: source -> prison | 11:00–17:36 | 17:36:57 | Waine'e St south | 3 | 11:00–17:53 | 17:53:57 | 19:29:56 |
| kahoma village way | 11:00–18:57 | 18:57:00 | Hwy-30 north | 5 | 11:00–18:57 | 18:57:04 | 19:28:22 |
| kale | 11:00–16:19 | 16:19:00 | Hwy-30 north | 11 | 11:00–16:19 | 16:19:00 | 19:28:24 |
| kalena | 11:00–16:18 | 16:18:24 | Hwy-30 north | 14 | 11:00–16:18 | 16:18:24 | 19:29:10 |
| komo mai | 11:00–18:56 | 18:56:26 | Oil Road | 2 | 11:00–19:29 | 19:29:25 | 19:29:25 |
| kuhua | 11:00–16:30 | 16:30:42 | Hwy-30 north | 9 | 11:00–16:32 | 16:32:42 | 19:27:55 |
| lahainaluna right 10: bypass <- source | 11:00–15:21 | 15:21:57 | Hwy-30 north | 16 | 11:00–15:25 | 15:25:57 | 14:54:57 |
| luakini down | 11:00–16:35 | 16:35:48 | Hwy-30 north | 11 | 11:00–16:35 | 16:35:48 | 19:29:10 |
| luakini up | 11:00–16:35 | 16:35:48 | Hwy-30 north | 11 | 11:00–16:35 | 16:35:48 | 19:29:10 |
| panaewa | none | – | – | – | 11:00–18:57 | 18:57:21 | 19:28:52 |
| paunau | 11:00–16:18 | 16:18:45 | Hwy-30 north | 12 | 11:00–16:18 | 16:18:45 | 19:28:39 |
| pauoa | 11:00–16:19 | 16:19:17 | Hwy-30 north | 10 | 11:00–16:19 | 16:19:17 | 19:28:07 |
| puanoa | 11:00–18:57 | 18:57:36 | Hwy-30 north | 3 | 11:00–18:57 | 18:57:36 | 19:27:46 |
| wahie | 11:00–18:55 | 18:55:58 | Hwy-30 north | 7 | 11:00–18:58 | 18:58:42 | 19:28:41 |
| wainee 0: source -> prison | 11:00–19:29 | 19:29:56 | Waine'e St south | 2 | 11:00–19:29 | 19:29:56 | 19:29:56 |

**Reading the table.**

* The leave-by times fall into groups set by single blockings. For the Lahainaluna Rd origins (Kuhua, Pauoa, Kale,
  Paunau, Kalena) the limit is the structure collapse near Pauoa St (E08, 16:20) and the westbound blocking (E09,
  16:32). For the Dickenson St origins (Luakini up/down) it is E11 (16:36). For the western origins with routes to the
  north exit along Front St it is E17 (19:00). For the Bypass and the source above it, it is E04/E05 (15:22 early,
  15:26 late).
* Dirt road: no feasible departure in either source-based timeline. Its gate is locked until 16:45 (E24), and it
  joins Lahainaluna Rd, which is blocked westbound from 16:32/16:34 (E09). In their model the dirt road is a source
  that feeds Lahainaluna Rd. A route from the dirt road away from Lahainaluna Rd is not in their network.
* Panaewa: no feasible departure in the early timeline. The early timeline includes the pole blocking of Waine'e St
  between Lahainaluna Rd and Dickenson St (E13). It has no stated time, so it is placed from 11:00 and never lifted,
  and that cuts Panaewa's only junction off. In the late timeline, without E13, Panaewa's leave-by time is 18:57.
* Hale, the Waine'e St south source, and (late) the Bypass and Komo Mai have leave-by times within a minute of 19:30.
  That only means no source reports their exit route blocked before the horizon. It does not mean the route was
  usable.
* The paper timeline (their network sequence) blocks nothing after 16:47, so nearly every origin stays feasible
  until about 19:28. It reproduces their model's topology, not the fire.

**Variants.** Allowing waiting at junctions changes no feasible set in any timeline (0 of 22 origins, early, late
and paper). Forbidding U-turns changes none either. The main run is therefore representative of both variants.

**Checks** (runs/step3.json; runs/exhaustive_full.json).

| check | early | late | paper |
|---|---|---|---|
| backward search + all 22 origin sets, mean of 200 runs (ms) | 0.58 | 1.18 | 1.56 |
| peak memory of the search (tracemalloc, kB) | 31 | 31 | 31 |
| certificate: fixed-point check, edge states | 119 of 119 | 119 of 119 | 119 of 119 |
| independent recomputation (worklist of wfg/verify_certificate.py), sets equal | yes, 22/22 | yes, 22/22 | yes, 22/22 |
| witness routes accepted by the independent checker (wfg/checker.py) | 40 of 40 | 43 of 43 | 44 of 44 |
| exhaustive search (BFS, no pruning) on a sample: interval ends, ±1 s, 20 random seconds per origin, agree | 499 of 499 | 507 of 507 | 506 of 506 |
| exhaustive search at **every** second 0–30,600 for every origin: sets equal | yes (673,222 seconds) | yes (673,222) | yes (673,222) |

The same checks pass for the waiting and the no-U-turn variants (runs/step3.json). The process's peak resident memory
(413 MB) comes from the exhaustive search's visited set, not the solver.

## Step 4: which blocked road matters most

Each blocking event, one at a time, is kept open 10, 30 or 60 minutes longer (start moved later). The measure is
the total feasible departure time gained, summed over the 22 origins, and the number of origins that gain.
Reverse: the event is blocked 30 minutes earlier. 209 searches, 0.23 s in all. Full output: runs/step4.json,
runs/step4_ranking.csv.

| event | road | blocked from (early) | +10 min: gain (origins) | +30 min | +60 min | late +30 min | 30 min earlier: loss (origins) |
|---|---|---|---|---|---|---|---|
| E17 | Front St north of Lahainaluna Rd | 19:00 | 50.0 (5) | 150.0 (5) | 150.0 (5) | 172.8 (6) | -150.0 (5) |
| E11 | Dickenson St (all segments; both directions) | 16:36 | 20.0 (2) | 60.0 (2) | 119.1 (2) | 60.0 (2) | -60.0 (2) |
| E08 | Lahainaluna Rd near Pauoa St (structure collapse) | 16:20 | 40.0 (4) | 46.3 (4) | 46.3 (4) | 53.4 (4) | -120.0 (4) |
| E09 | Lahainaluna Rd westbound (blocked in multiple locations) | 16:32 | 10.0 (1) | 30.0 (1) | 60.0 (1) | 30.0 (1) | -103.7 (5) |
| E15 | Hwy-30 at Shaw St (south exit and south source) | 17:37 | 10.0 (1) | 30.0 (1) | 60.0 (1) | 30.0 (1) | -30.0 (1) |
| E16 | Front St south of Lahainaluna Rd | 17:10 | 10.0 (1) | 30.0 (1) | 60.0 (1) | 20.0 (7) | -30.0 (1) |
| E04 | Lahaina Bypass south of Lahainaluna Rd (exit and source) | 15:22 | 10.0 (1) | 30.0 (1) | 60.0 (1) | 30.0 (1) | -30.0 (1) |
| E05 | Lahainaluna Rd above the Bypass (source road) | 15:22 | 10.0 (1) | 30.0 (1) | 56.5 (1) | 30.0 (1) | -30.0 (1) |
| E21 | Komo Mai St (source road) | 18:57 | 10.0 (1) | 30.0 (1) | 33.0 (1) | – | -30.0 (1) |
| E18 | Front St at its south end (exit and source) | 19:00 | 10.0 (1) | 30.0 (1) | 30.0 (1) | 16.0 (1) | -30.0 (1) |
| E20 | Prison St (both segments; both directions) | 18:00 | 0.0 (0) | 0.0 (0) | 3.4 (3) | 0.0 (0) | 0.0 (0) |
| E01 | Hwy-30 between Lahainaluna Rd and Papalaua St (both directions) | 13:25 | 0.0 (0) | 0.0 (0) | 0.0 (0) | 0.0 (0) | 0.0 (0) |
| E02 | Lahainaluna Rd between Front St and Waine'e St (both directions) | 12:36 | 0.0 (0) | 0.0 (0) | 0.0 (0) | 0.0 (0) | 0.0 (0) |
| E03 | Lahaina Bypass between Lahainaluna Rd and Keawe St | 15:22 | 0.0 (0) | 0.0 (0) | 0.0 (0) | 0.0 (0) | 0.0 (0) |
| E06 | Lahainaluna Rd eastbound from Hwy-30 (ingress blocked) | 15:20 | 0.0 (0) | 0.0 (0) | 0.0 (0) | 0.0 (0) | 0.0 (0) |
| E10 | Paunau St (source road) | 16:32 | 0.0 (0) | 0.0 (0) | 0.0 (0) | 0.0 (0) | -17.3 (1) |
| E12 | Waine'e St at Dickenson St (both directions) | 16:26 | 0.0 (0) | 0.0 (0) | 0.0 (0) | 0.0 (0) | 0.0 (0) |
| E19 | Hwy-30 at Kenui St (both directions) | 17:55 | 0.0 (0) | 0.0 (0) | 0.0 (0) | 0.0 (0) | 0.0 (0) |

Gains and losses are in minutes of feasible departure time, summed over the 22 origins; in brackets, the number of origins whose feasible set changes. Events that start at 11:00 (E07, E13, E14, E22, E23, E24) are not in this table: keeping a road open longer that was already blocked when the horizon starts is not meaningful. Opening them earlier is discussed below.

![ranking](figures/fig3_road_ranking.png)

**Figure 3.** Feasible departure time gained when one blocked road is kept open longer, summed over 22 origins,
early timeline (bars) and late timeline at +30 min (circles); 18 events with a start after 11:00, 3 extensions each.
Three roads gain more than one origin's worth: Front St north of Lahainaluna Rd (E17, 5 origins), Lahainaluna Rd near
Pauoa St (E08, 4) and Dickenson St (E11, 2). Seven more each gain the full extension for one origin. Prison St (E20)
gains 3.4 min, at +60 only. Seven gain nothing at any extension, because every origin they affect has another open
route. The E17 bars stop growing past
+30 min because 19:30 ends the horizon.

**Reading the ranking.**

* **One road, many origins.** E17 (Front St north of Lahainaluna Rd, 19:00) gains the most because five (late: six)
  western origins reach the north exit along it, and nothing else blocks those routes until then. The horizon caps
  its gain at 30 minutes per origin.
* **The 16:20–16:36 cluster.** E08 (Lahainaluna Rd near Pauoa St, 16:20) gains 40 min at +10 across 4 origins, but
  only 46 min at +30: E09 blocks the same corridor 12 minutes later. E11 (Dickenson St, 16:36) gains for its 2
  origins in proportion to the extension.
* **Roads that do not matter here.** E01 (Hwy-30 between Lahainaluna Rd and Papalaua St), E02, E03, E06, E12 and E19
  gain nothing. The search finds another open route for every affected origin, for example around E01 by Waine'e St →
  Papalaua St → Hwy-30. Their paper removes Papalaua St at 13:25 instead (BLOCKING.md), which would remove this
  route.
* **Reverse (30 minutes earlier).** The costliest are E17 (−150 min, 5 origins; late −174, 6), E08 (−120, 4), E09
  (−104, 5; late −96) and E11 (−60, 2). E09 loses more than it gains when shifted, because blocked 30 minutes earlier
  it also cuts routes that E08 leaves open.
* **Exits blocked from the start** (south exits E14, Oil Road E22, Gateway E23): opened 10–60 minutes earlier, they
  gain nothing in either timeline. The northern exit is never blocked in the sourced timeline, and every origin that
  could use a south exit or the Oil Road can still reach the north exit at that time. The free-speed search counts
  reachability, not capacity, so an extra exit only counts once the other exits are cut off (Step 5c). The dirt-road
  gate (E24) opened 30 or 60 minutes earlier gains 3.1 and 33.1 minutes for its one origin.

## Step 5a: their traffic model's travel times

**Their code ran.** Their model was imported unchanged and run over their eight-network sequence (306,000 steps
of 0.1 s, 11:00–19:30) in about 22 minutes per configuration on this Mac (1,327 s for γ1 = γ2 = 0.0375). No stand-in
was needed. Settings: γ1 = 0.0375; γ2 = 0.0375 (main) and 0.10; their default equal-split junction preferences,
because their optimised preference files are not in their repository (NEEDS.md). Their PM 5 ends at 17:10; from
17:10 to 19:30 the same network and inflows were run on. That part is **extrapolation** and labelled as such.
Driver: tools/run_lwr.py; outputs: runs/lwr_L2_g0.0375/ and the other three configurations.

**Travel time as a function of clock time.** On every road of the active network, a probe vehicle enters every 10 s
and moves at the model's local speed v = f(ρ)/ρ, updated every second (238,840 probes in the main run). Entry times
between probes are interpolated. A probe that has not reached the end of its road by 19:30 means "does not arrive
within the horizon". The raw probe data are nearly FIFO: 54 of 238,840 probes overtake an earlier one, by at most
14.4 s, on 7 roads. FIFO is then enforced by a running maximum of arrival time. Apart from those 54, this touches
only roads at the moment their network removes them; congestion is carried up to the switch, which is
conservative (12 roads, at most 1,701 s, on the AM-only feed road and on sections that are blocked in the timeline
by then). Roads not in the active network keep free-speed times. Analysis: tools/run_step5a.py → runs/step5a_all.json.

**Solver extension.** `wfg/td_core.py` replaces the fixed travel time D by an arrival table arr_j(t) (≥ t + 1,
nondecreasing). The set update stays exact because the preimage of an interval under a nondecreasing map is an
interval, so interval sets stay closed under the update; the equation keeps exactly one solution because every move
takes at least one second (module docstring). An independent checker for the same model (`wfg/checker_td.py`,
standard library only, written from the model definition) runs exhaustive BFS. **Test on 2,500 random
time-dependent networks** (3–8 nodes, 3–16 edges, random FIFO travel times, blocked intervals with reopenings,
waiting, forbidden turns): 13,787 origins, 631,382 departure seconds compared, **0 mismatches**. 237,361 witness
routes were checked, all valid, and 2,315 of the sets had gaps. With constant travel times it reproduces the
original solver on 500 more networks (0 mismatches). A planted error (travel time read at second 0 instead of at
departure) was caught. Output: runs/td_random_test.json.

**Rerun of Step 3 with their travel times** (early and late timelines, no waiting; certificate, witness and
exhaustive checks as in Step 3, all passing; the free-speed tables fed through the extension reproduce Step 3
exactly. For the main configuration, exhaustive search at every second 0–30,600 for every origin agrees with the
search in both timelines: 673,222 seconds each, runs/exhaustive_full_td.json):

| origin | early: free speed | early: their model, γ2 = 0.0375 | change (min) | early: γ2 = 0.10 | change (min) | late: free speed | late: γ2 = 0.0375 | change (min) |
|---|---|---|---|---|---|---|---|---|
| baker left | 18:56:47 | 18:42:57 | -13.8 | 18:40:47 | -16.0 | 18:57:53 | 18:42:57 | -14.9 |
| baker right | 18:56:16 | 18:35:29 | -20.8 | 18:33:06 | -23.2 | 18:57:27 | 18:35:29 | -22.0 |
| bypass 0: source -> lahainaluna | 15:21:57 | 15:21:40 | -0.3 | 15:21:40 | -0.3 | 19:29:56 | 19:29:40 | -0.3 |
| canal | 17:09:46 | 17:07:54 | -1.9 | 17:07:40 | -2.1 | 18:59:46 | 18:57:52 | -1.9 |
| dirt road | – | – | – | – | – | – | – | – |
| front 0: source -> prison | 18:59:55 | 18:59:45 | -0.2 | 18:59:44 | -0.2 | 19:13:55 | 19:13:45 | -0.2 |
| hale | 19:29:30 | 19:27:08 | -2.4 | 19:25:30 | -4.0 | 19:29:30 | 19:27:08 | -2.4 |
| hwy30 0: source -> prison | 17:36:57 | 17:36:57 | +0.0 | 17:36:56 | -0.0 | 17:53:57 | 17:53:57 | +0.0 |
| kahoma village way | 18:57:00 | 18:46:37 | -10.4 | 18:44:57 | -12.1 | 18:57:04 | 18:46:37 | -10.4 |
| kale | 16:19:00 | 15:13:23 | -65.6 | 15:01:59 | -77.0 | 16:19:00 | 15:13:23 | -65.6 |
| kalena | 16:18:24 | 14:38:12 | -100.2 | 14:38:12 | -100.2 | 16:18:24 | 14:45:23 | -93.0 |
| komo mai | 18:56:26 | 18:56:26 | +0.0 | 18:56:26 | +0.0 | 19:29:25 | 19:29:17 | -0.1 |
| kuhua | 16:30:42 | 16:15:42 | -15.0 | 15:57:24 | -33.3 | 16:32:42 | 16:17:42 | -15.0 |
| lahainaluna right 10: bypass <- source | 15:21:57 | 15:21:55 | -0.0 | 15:21:55 | -0.0 | 15:25:57 | 15:25:55 | -0.0 |
| luakini down | 16:35:48 | 16:29:41 | -6.1 | 16:21:41 | -14.1 | 16:35:48 | 16:29:43 | -6.1 |
| luakini up | 16:35:48 | 16:29:41 | -6.1 | 16:21:41 | -14.1 | 16:35:48 | 16:29:43 | -6.1 |
| panaewa | – | – | – | – | – | 18:57:21 | 18:16:22 | -41.0 |
| paunau | 16:18:45 | 14:49:34 | -89.2 | 14:42:52 | -95.9 | 16:18:45 | 14:49:34 | -89.2 |
| pauoa | 16:19:17 | 15:48:58 | -30.3 | 15:33:40 | -45.6 | 16:19:17 | 15:48:58 | -30.3 |
| puanoa | 18:57:36 | 18:56:38 | -1.0 | 18:56:30 | -1.1 | 18:57:36 | 18:56:38 | -1.0 |
| wahie | 18:55:58 | 17:46:20 | -69.6 | 17:42:12 | -73.8 | 18:58:42 | 18:07:37 | -51.1 |
| wainee 0: source -> prison | 19:29:56 | 19:29:48 | -0.1 | 19:29:34 | -0.4 | 19:29:56 | 19:29:48 | -0.1 |

![latest departure](figures/fig2_latest_departure.png)

**Figure 2.** Leave-by time per origin with free-speed travel times (circles) and with the travel times of their
model (squares), early timeline, γ2 = 0.0375; 20 origins with a feasible departure (dirt road and Panaewa have none
in this timeline). With their travel times, 18 of the 20 leave-by times move earlier, by up to 100 minutes (Kalena,
16:18 → 14:38). The largest moves are on the Lahainaluna Rd sources (Kalena, Paunau, Kale, Pauoa) and on Wahie Ln.
Two origins do not move (the Hwy-30 south source and Komo Mai).

**Reading it.**

* **Where the time goes.** In their model the source roads off Lahainaluna Rd fill up: a vehicle entering Kalena St
  takes up to 5,994 s to reach Lahainaluna Rd (free speed: 28 s), Paunau St up to 5,933 s, Kale St 3,926 s. A source
  road in their model is where demand waits to enter the network, so this time is queueing for the network. Lower
  Front St (`front 3`) reaches 5,893 s. The southbound Front St roads that their PM 5 adds queue after 17:10, in the
  extrapolated part.
* **No leave-by time moves later**, in any of the 12 timeline × configuration runs (runs/step5a_all.json). This is
  expected but not guaranteed. Their travel times are never shorter than free speed, and a slower drive could only
  help where a road reopens in time, which in these timelines happens on few roads (E03/E04 late, E14, E22–E24).
* **γ2 = 0.10** (more urgent inflow) moves the same origins slightly further: Kuhua −33 min instead of −15, Pauoa −46
  instead of −30.
* **What this does not show.** Their model was run with default junction preferences, not the optimised ones of their
  paper, and its demand is their γ parameters. These leave-by times therefore depend on those choices. They are not an
  estimate of conditions on the day.

## Step 5b: screening many blocking scenarios

Each scenario is one full backward search over all 22 origins (free speed, early timeline as base). A scenario
"needs the slow model" if its answer changes for some origin, that is, if the feasible departure set of at least
one origin differs from the base. The rest could be screened out without running the traffic model. Full output:
runs/step5b.json. The rates were measured while four runs of their model used the same machine.

| family | scenarios | answer unchanged for every origin | changed (would need the slow model) | some leave-by time moves ≥ 1 min | scenarios decided per minute |
|---|---|---|---|---|---|
| F1: one event shifted by −60…+60 min (5-min steps), each of 24 events | 576 | 294 (51%) | 282 (49%) | 282 | 65,925 |
| F2: one more road segment blocked from 11:00, 11:15, …, 19:15 (80 segments × 34 times) | 2720 | 1535 (56%) | 1185 (44%) | 962 | 30,665 |
| F3: every event shifted independently, uniform ±30 min | 5000 | 0 (0%) | 5000 (100%) | 5000 | 62,480 |

* Shifting **one** event by up to an hour changes no origin's answer in about half the cases. Those are the events of
  Step 4 that gain nothing; every change that does occur moves some origin's leave-by time by a minute or more.
* Blocking **one more** road segment, from one of 34 clock times, leaves every answer unchanged in 56% of the
  scenarios.
* When **every** event is moved at random by up to ±30 minutes, all 5,000 scenarios change some origin's answer. As
  a screen this only helps when few blockings change at once.

## Step 5c: one southbound lane reversed on the northern exit

**(a) The free-speed search cannot see it.** Its input is the travel time of each road (length ÷ speed) and the
blocking sets; lanes and capacity are not part of it. Reversing a lane changes neither, so the answer is identical
by construction (checked: the instances are equal; runs/step5c.json). Step 4 shows the same thing from the other
side: opening extra exits earlier gains nothing while the northern exit stays reachable.

**(b) Through their travel times, it can.** Their model was run again with 3 lanes on Hwy30[7] from PM 2 on (same
calls as their Phase-4 block, with 3 lanes; REPORT.md). The extra lane shortens queues
upstream on Front St and Hwy-30; the exit segment itself is never slow (at most 2 s in both runs). Leave-by times
that change, γ2 = 0.0375:

| origin | early, γ2 = 0.0375: 2 lanes | 3 lanes | change (s) | late, γ2 = 0.0375: 2 lanes | 3 lanes | change (s) |
|---|---|---|---|---|---|---|
| baker left | 18:42:57 | 18:45:55 | +178 | 18:42:57 | 18:45:55 | +178 |
| baker right | 18:35:29 | 18:38:45 | +196 | 18:35:29 | 18:38:45 | +196 |
| canal | 17:07:54 | 17:07:56 | +2 | no change |  | 0 |
| kahoma village way | 18:46:37 | 18:48:55 | +138 | 18:46:37 | 18:48:55 | +138 |
| luakini down | 16:29:41 | 16:29:51 | +10 | 16:29:43 | 16:29:53 | +10 |
| luakini up | 16:29:41 | 16:29:51 | +10 | 16:29:43 | 16:29:53 | +10 |
| panaewa | no change |  | 0 | 18:16:22 | 18:21:16 | +294 |
| puanoa | 18:56:38 | 18:56:58 | +20 | 18:56:38 | 18:56:58 | +20 |
| wahie | 17:46:20 | 17:57:35 | +675 | 18:07:37 | 18:09:14 | +97 |

Early timeline: 8 origins gain, 1,229 s of feasible departure time in total; Wahie Ln gains the most (+675 s).
Late timeline: 8 origins, 943 s. With γ2 = 0.10, 13 origins gain 3,360 s (early). No origin loses.

**(c) Their own measure, for comparison.** Cars exited over PM 2–PM 4, summed over their per-network counters:
2,810.7 with 2 lanes and 2,986.3 with 3 lanes, a difference of 175.6 (γ2 = 0.0375). With γ2 = 0.10 the difference is
684.9. Their paper reports about 140 more cars for 3 lanes at γ2 = 0.0375 with optimised preferences (ntopt = 1).
The runs here use default preferences, so the two figures are not the same experiment.

**So:** the search alone does not register the lane reversal. Combined with their model's travel times it does, as
later leave-by times for the western origins (by up to 11 minutes) and none earlier.
