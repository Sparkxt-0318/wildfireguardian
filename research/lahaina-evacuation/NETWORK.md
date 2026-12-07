# NETWORK: the Lahaina road network of Lu et al., converted for the backward search

Source: A. Lu, H. K. Tan, A. Xue, A. Koniges, A. Bertozzi, arXiv 2603.29055v2 (sources/arxiv_2603.29055v2.pdf), and
their code, https://github.com/alexxue99/Traffic-Simulation at commit 85658d6c57e2dc172391e6079f1943cc86451818
(third_party/README.md). Their code is imported unchanged; nothing in it was edited.

Converter: `tools/extract_network.py` → `data/network.json`. Instance builder: `lahaina/instance.py`.

## What their model contains

Their code builds eight networks that follow each other in time. Each one is a deep copy of one of two master
networks (AM, PM) with some roads removed (`am_networks_setup.py`, `pm_networks_setup.py`). The clock times below
come from their step counts (`phase4_experiment.py`, `nts`; dt = 0.1 s), with t = 0 at 11:00 HST.

| network | steps | clock (HST) | roads | junctions |
|---|---|---|---|---|
| AM Base | 87,000 | 11:00–13:25 | 64 | 29 |
| AM 2 | 33,600 | 13:25–14:21 | 61 | 29 |
| AM 3 | 20,400 | 14:21–14:55 | 58 | 29 |
| PM Base | 18,600 | 14:55–15:26 | 81 | 38 |
| PM 2 | 37,800 | 15:26–16:29 | 80 | 37 |
| PM 3 | 4,200 | 16:29–16:36 | 81 | 37 |
| PM 4 | 6,600 | 16:36–16:47 | 79 | 37 |
| PM 5 | 13,800 | 16:47–17:10 | 105 | 37 |

The road and junction counts are those of the network objects their code builds (data/network.json, `networks`).

## Conversion

* **One directed graph for the whole day.** The graph is the union of the roads of all eight networks, so a road
  that exists in any of them is an edge. A road's absence from a network is handled as a blocking over that time
  interval, but only in the "paper" timeline (BLOCKING.md).
* **Nodes.** The PM junctions are the nodes. Each AM junction is identified with the PM junction that shares the
  most road names with it (f1→f4, f2→f5, f3→f6, f4→f7, f5→f8, f6→f9, h1→h3, h2→h4, h3→h5, h4→h6, h5→h7,
  w1→w5, w2→w6, w3→w7, w4→w8, l7_left/l7_right→l7; the rest keep their names). The map is recorded in
  data/network.json. Each source road gets its own tail node `src:<road>`, and each exit road its own head node
  `exit:<road>`.
* **Edges.** Every road of their model is one directed edge, in the direction their code gives it. A two-way street
  is two edges ("left/right", "up/down" in their names). Each edge keeps their length (mi and m), free-flow speed
  (mph), lanes and capacity (veh/h/lane).
* **Travel time.** The free-speed travel time is D = max(1, ⌈length_m / (speed_mph · 0.44704)⌉) whole seconds.
* **Turns.** At a junction every incoming road may continue onto every outgoing road, including the reverse
  direction of the same street (a U-turn). This follows their model: their default junction preferences split
  each incoming flow equally over all outgoing roads (`Network.get_default_preferences`). A no-U-turn variant is
  also run (RESULTS.md, Step 3).
* **Origins.** Origins are the places where vehicles enter their model, that is, their source roads (22 of them).
  A vehicle departs from `src:<road>` and begins by driving the source road. Three AM-only sources (`front source ->
  lahainaluna`, `hwy30 source -> lahainaluna`, `wainee source -> lahainaluna`) stand for through-traffic that
  their AM networks feed in from roads outside the AM area. They are not used as origins.
* **Destinations.** Destinations are the exits of their model (7 exit edges): `hwy30 7: front -> exit` (north,
  all networks); the south exits `hwy30 0`, `front 0`, `wainee 0` and `bypass 0` (their PM 5 only); `gateway`
  (the shopping centre, PM 2 on); and `oil road` (PM 3 on). An arrival over an exit edge is accepted at any second
  up to 19:30.
* **Waiting.** In the main run nobody waits. In a variant, waiting is allowed at junctions.
* **Capacity.** Lanes and capacity are recorded but play no part in the free-speed search. They enter only through
  the travel times of their traffic model (Step 5a).

## Counts

| quantity | value |
|---|---|
| nodes | 70 (junctions plus 25 source tails plus 7 exit heads, after merging) |
| directed edges | 119: 87 road, 25 source, 7 exit |
| origins | 22 |
| exits (destinations) | 7 |
| total road length (road edges, both directions counted) | 12.88 mi |
| free-speed travel time D per edge | 1 to 141 s, median 17 s |
| horizon | 11:00–19:30 HST, H = 30,600 s |

## Map

![network](figures/fig1_network_blocking.png)

Their label map (`Lahaina_network_info/label_map.npy`) gives the pixels of 67 roads (one label per street segment,
shared by both directions). Each segment is coloured by the earliest time either of its directions is blocked in the
early timeline; grey means no blocking. The gateway, oil road and dirt road are not in their label map and are not
drawn.

## Choices to note

1. Both directions of a two-way street are separate edges. A blocking applies to whichever directions the source
   names (BLOCKING.md).
2. Papalaua St and the AM-only Lahainaluna Rd segments west of Hwy-30 are in the union graph. They are blocked
   only where a source or (in the paper timeline) their network sequence says so.
3. The southbound internal roads that their model adds only in PM 5 (`hwy30_down`, `front_down`, `wainee_down`)
   are open in the source-based timelines unless a source reports them blocked. The south exits themselves are
   blocked until reopening (event E14).
4. Lengths, speeds, lanes and capacities are taken as their code sets them.
