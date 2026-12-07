# Lahaina, 8 August 2023: backward evacuation search on the road network of Lu et al.

Model output on a timeline rebuilt from published reports. Nothing here describes what happened to any person.

| file | contents |
|---|---|
| NETWORK.md | the network of Lu et al. (arXiv 2603.29055v2) converted into solver input |
| BLOCKING.md | road blockings rebuilt from the FSRI timeline report and the MPD after-action report; early, late and paper timelines |
| RESULTS.md | tables and figures for Steps 3–5 |
| SUMMARY_FOR_UCLA.md | one page for the authors of the network |
| REPORT.md | what was done, what failed, what the user must decide |
| NUMBERS.md | every quoted number with its file and line |
| REFERENCES_CHECK.md | every source, how it was obtained and checked |
| NEEDS.md | what was missing |

## Reproduce

The commands run from this folder (research/lahaina-evacuation). Python 3 with numpy and matplotlib. The third-party clone must be in
place before running them (third_party/README.md).

```bash
python3 tools/extract_network.py
```

```bash
python3 tools/write_blocking_sets.py
```

```bash
python3 tools/run_step3.py
```

```bash
python3 tools/exhaustive_full.py
```

```bash
python3 tools/run_step4.py
```

```bash
python3 tools/test_td_random.py
```

```bash
python3 tools/run_step5b.py
```

```bash
python3 tools/run_lwr.py --lanes 2 --gamma2 0.0375 --out runs/lwr_L2_g0.0375
```

```bash
python3 tools/run_lwr.py --lanes 3 --gamma2 0.0375 --out runs/lwr_L3_g0.0375
```

```bash
python3 tools/run_step5a.py
```

```bash
python3 tools/make_figures.py
```

```bash
python3 tools/collect_numbers.py
```

`tools/run_lwr.py` takes about 25 minutes per configuration. The other steps take seconds to a few minutes.
