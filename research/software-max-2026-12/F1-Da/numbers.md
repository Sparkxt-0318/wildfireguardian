| value | file:line | what it does not show |
|---|---|---|
| C1 4 of 4 fires within one overpass | RESULTS.json:160 | weak test: passes are sparse; FEDS perimeters (camp, creek) remain in the area |
| C2 1 of 3 fires within 30 min (palisades +3725 s, eaton +3365 s) | RESULTS.json:204, 190, 199 | the simulator's area is too slow in the first hour |
| T 19.6 % of grid points within 10 points (MAE 0.179) | RESULTS.json:664-665 | 2 training and 2 test fires only |
| eaton leave-by recomputed: share equal 1.0 (228) | RESULTS.json:19 | only one fire, run U40 |
| GOES positive-margin share 0.949 [0.858, 1.0], unchecked | setups.csv:15 | bound U only; on bound E the ceiling is 0.42 |
| polar D180 positive-margin share 0.492 [0.357, 0.756], unchecked | setups.csv:13 | delivery delay assumed |
| max revisit 120 min for 90% at >=30 min (D 15, A 0.001), unchecked | requirement_curve.csv:46 | bound U, alert 15 min assumed |
