# third_party

## Traffic-Simulation (Lu, Tan, Xue, Koniges, Bertozzi)

* Source: https://github.com/alexxue99/Traffic-Simulation
* Commit used: 85658d6c57e2dc172391e6079f1943cc86451818 (2026-02-21)
* Paper: arXiv 2603.29055v2
* Fetched as a shallow, sparse clone (`git clone --depth 1 --filter=blob:none`, then sparse checkout of `*.py`,
  `*.md`, `*.txt`, `.gitignore`, `Lahaina_network_info/`, `toy/`). The full repository is about 1.2 GB, mostly
  simulation outputs.
* **Licence: the repository has no licence file** (GitHub reports no licence). The authors gave permission to use
  their code for this work. Because no licence states the terms for copies, the clone is kept here unchanged but
  is **not committed** (.gitignore). To restore it:

```bash
git clone https://github.com/alexxue99/Traffic-Simulation third_party/Traffic-Simulation
```

```bash
git -C third_party/Traffic-Simulation checkout 85658d6c57e2dc172391e6079f1943cc86451818
```

Nothing in it was edited. Every use goes through imports from tools/ (tools/extract_network.py, tools/run_lwr.py).
