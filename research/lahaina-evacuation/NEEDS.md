# NEEDS

Things that were missing or could not be reached. Work continued without them, as noted.

1. **The data folder named in the brief was not on the computer used**, so nothing was read from it. Nothing in
   this work depends on that data: the network comes from the paper's code, and the timeline from the reports.
2. **The keys file named in the brief was not on the computer used.** No key was needed: every source was a
   public download, and no service with an API key was called. No key name is missing because none was required.
3. **MFD after-action report: not obtained.** Every copy found (DocumentCloud, mauicounty.gov) is behind a
   bot-verification page, and lessons.wildfire.gov returned HTTP 403. Bot verification was not bypassed. The
   timeline rests on FSRI and MPD-AAR. To add it: download the MFD after-action report in a browser, put the PDF
   in sources/, and check E01–E24 against it.
4. **Their optimised junction preferences.** Their phase 2–4 runs read `opt_parameters_*.txt` files written by
   their optimiser. These files are outputs and are not in the repository. The runs here use their default (equal
   split) preferences. Running their optimiser (`optimization_script_parallel.py`, ntopt = 10 per network) was not
   attempted (REPORT.md).
5. **A licence for Traffic-Simulation.** The repository has none (third_party/README.md). The clone is kept out of
   the commits until the authors state terms.
