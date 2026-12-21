# Shared road capacity and fire contact

Two opt-in research checks answer different questions. Neither changes routing defaults. Read [experiment decisions](EXPERIMENTS.md) before extending either one.

## Run from the repository root

Use Python 3.11 with assertions enabled. The package uses the standard library.

```sh
python3 -B -m unittest discover -s research/evacuation_evidence -t .
python3 -B -m research.evacuation_evidence
```

The second command recounts the Exp13 transport summaries, verifies the synthetic timing certificates, checks 81,360 small cases and compares stored traffic tables. The base checkout includes the summaries. To recompute all 876 flow values and check matching residual cuts, supply the original Uiseong snapshot from the Traffic-research package.

```sh
python3 -B -m research.evacuation_evidence --snapshot /path/to/data/snapshot.json.gz
```

The CLI pins the input digest. This PR omits the network snapshot and private working files. Table checks alone cannot reproduce the network experiment. The diagnostic trips and geometry sensitivity are summarized in records/ and require the separate FC1 study for a raw replay.

## Can the travelers share the road?

Call `shared_flow(snapshot, destination, advance_s, capacities=None)` on a validated snapshot. Inspect flow, eligible and excluded together. Each eligible assignment can start up to advance_s seconds earlier than its individual deadline. One directed road has a common entry capacity per second across all turns. The default is one vehicle. The solver expands feasible states in integer seconds with positive travel times, permitted waits and a required stay at first arrival. Road entry availability must be a prefix of the time interval. Use a separate run for each fixed destination. These maxima cannot establish simultaneous feasibility across destinations or model physical queues.

## Does a recorded trip establish clearance?

```python
from research.evacuation_evidence import classify_journey

args = ([1, 1], {0: 0, 2: 4}, [(0, 2, None)])
assert classify_journey(*args)[0] == "unknown"
assert classify_journey(*args, coverage=[True, True])[0] == "mixed"
```

Supply minimum durations for ordered pieces, recorded event times including both endpoints, and fire intervals (piece index, start inclusive, end exclusive or None for ongoing). Use integer or rational seconds. In the example, the first piece can end before fire starts at second 2 or overlap it. Include waits and destination stays explicitly. Each true coverage flag must attest complete support over all feasible times for that piece. The caller owns that evidence.

The first return value is clear if all compatible histories avoid modeled contact, forced if every history contacts fire, mixed if both are possible, and unknown for insufficient support or inconsistent timing. The [proof](PROOF.md) specifies the restricted timestamp encoding model. Its minimum concerns timestamp counts. It makes no claim about file size or physical safety.
