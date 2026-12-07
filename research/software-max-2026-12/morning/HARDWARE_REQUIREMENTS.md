# Detection requirements from leave-by times (F1-Da)

**Status: UNCHECKED.** The simulator's GOES check failed: it detected about 1 h later than the real GOES on 2 of 3 fires. The transfer test failed too: the curve from two fires missed the other two by more than 10 points at 80 % of grid points. Treat every number below as a model sketch, not a requirement. Source: RESULTS.json, requirement_curve.csv, setups.csv (commit 1b32726a). No hardware design.

## Numbers

These are model output on 4 fires (camp 2018, creek 2020, palisades 2025, eaton 2025) and 941 communities. Bound U, alert delay 15 min. Goal: 90 % of communities have at least 30 min between the order and the leave-by time.

| delivery delay D | smallest detectable burned area A | largest revisit R that meets the goal (unchecked) |
|---|---|---|
| 0 to 15 min | 0.001 km2 (any burned 375 m cell) | 120 min, unchecked |
| 15 min | 1 km2 | 30 min, unchecked |
| 30 min | 0.001 km2 | 90 min, unchecked |
| 30 min | 1 km2 | 1 min, unchecked |
| 60 min | 0.001 km2 | 30 min, unchecked |
| 90 min or more | any | not met at any revisit on the grid, unchecked |
| any | 10 km2 or more | not met, unchecked |

Reference points, same settings:

| sensor | share of communities with positive margin (unchecked) |
|---|---|
| GOES as specified (10 min, 266 s) | 0.95, unchecked |
| polar orbiters with real passes, 30 min delivery | 0.76, unchecked |
| polar orbiters with real passes, 180 min delivery | 0.49, unchecked |
| hypothetical camera towers, 10 km spacing | 0.97, unchecked |

**False alarms.** At 1 alarm per 10,000 km2 per day, one community's 20 km watch zone gets about 15 false alerts in a 120-day season (unchecked). This is arithmetic of stated inputs only.

## What these numbers assume

1. Fire timing is the latest bound (U) from public perimeters, detections and reports. On the earliest bound (E), even instant detection gives only 42 % (unchecked) of communities a positive margin, because their leave-by time is already at or near ignition. That is a limit no sensor can fix.
2. The burned area is a 375 m step function. It is too slow in the first hour, which is why the GOES check failed. Requirements on early detection are therefore likely too loose.
3. Leave-by times come from the RLF solver at 40 km/h with no traffic. They were reproduced exactly on Eaton.
4. The alert delay of 15 min, the delivery delays and the camera delay are assumptions, not measurements.
5. No cloud, smoke, night, view angle or probability of detection is modelled. A fire is detected once its burned area reaches A at a look.
6. Detection is per fire, and every community is warned at the same time.
7. There are only 4 fires, and the transfer from two fires to the other two failed.
