# REFERENCES_CHECK

Every source used was downloaded and opened, and each cited page was read. The PDFs are not committed (size,
copyright). They are identified by URL and SHA-256 so the same file can be fetched again.

| # | source | how obtained | file (not committed) | SHA-256 | checked |
|---|---|---|---|---|---|
| 1 | A. Lu, H. K. Tan, A. Xue, A. Koniges, A. Bertozzi, arXiv 2603.29055v2 (title page: "arXiv:2603.29055v2 [math.NA] 1 Apr 2026") | https://arxiv.org/pdf/2603.29055v2 | sources/arxiv_2603.29055v2.pdf (60 pages) | c1b1145b93b6a642e4b0931a94f9ab3ba44435e878d1d7609d31e42d572e77f4 | read in full; network tables, section 5.2.1 (network sequence), section 5.2.5 (Phase 4, lane reversal), the code link (p.1 footnote and section 3) |
| 2 | Traffic-Simulation code, github.com/alexxue99/Traffic-Simulation | git clone, commit 85658d6c57e2dc172391e6079f1943cc86451818 | third_party/Traffic-Simulation | (git commit) | every .py file used was read: roads_setup.py, am_networks_setup.py, pm_networks_setup.py, road.py, junction.py, network.py, base_script.py, phase4_experiment.py |
| 3 | S. Kerber, D. Alkonis, *Lahaina Fire Comprehensive Timeline Report*, UL FSRI, 17 April 2024 (redacted final), DOI 10.54206/102376/VQKQ5427. This is reference [33] of source 1 (which lists it as 2023). | https://d1gi3fvbl0xj2a.cloudfront.net/2024-04/FSRI_Lahaina_Fire-Comprehensive_Timeline_Report_04_17_2024_Redacted_Final_0.pdf | sources/FSRI_Lahaina_Timeline_2024-04-17.pdf (199 PDF pages = two-page spreads) | 601c662b2ece260d6eaa007a71cfe8e62daacecad47157273ded2b28a8622ea2 | printed pages 57, 64, 106, 120, 133, 143, 144, 203–216, 231, 232 confirmed on rendered page images. The text layer uses a font shifted by 29 code points; tools/decode_fsri.py decodes it for searching, and every cited page was then confirmed on the page image. Page 121 (the 17:02 "impassable due to traffic" entry, N06, **not used**) was located only in the decoded text, not confirmed on an image. |
| 4 | Maui Police Department, *Maui Wildfires August 2023 Preliminary After Action Report* (2024) | https://lessonslearned-prod-media-bucket.s3.us-gov-west-1.amazonaws.com/s3fs-public/2024-09/Maui%20Wildfires%20August%202023%20Preliminary%20After%20Action%20Report.pdf (6,291,636 bytes; an earlier download was truncated and fetched again) | sources/MPD_Preliminary_AAR_2024.pdf (98 pages) | ca33453d42b9de7f2726d1a6afff59801fb53e0e58a4058d738bcf9611dd5bad | timeline pages 31–39 (by the "N \| P a g e" footers) read; the entries for 12:36, 13:25, 14:17, 14:50, 14:55, 15:20, 15:22, 15:26, 15:28, 16:26, 16:29, 16:37, 17:38, 17:54, 18:03, 19:00 were checked against the text |
| 4b | the same report, a second copy (NPR) | https://npr.brightspotcdn.com (NPR document copy) | sources/MPD_pre-aar_npr.pdf | 9a4fa3b98f1e338ff6afc678e55978698dd43c7e335b1547a5b9ecc00e23a95b | its bytes differ from 4; its timeline text was compared with 4 for the pages cited and gives the same entries. Only 4 is cited. |
| 5 | Maui Fire Department after-action report | **not obtained** | none | the only download attempt returned a bot-verification HTML page (SHA-256 1875bc9559dfb76155e51f54425a2bd7e3ebb288aeb856ad574f082d8112ae3c), since deleted | not used. The copies on DocumentCloud and mauicounty.gov are behind bot verification, which was not bypassed; lessons.wildfire.gov returned HTTP 403 (NEEDS.md). |

## Checks on claims that rest on the sources

* **Death toll.** The user's brief says 101 people died. Source 1 says 102 (abstract and introduction). No count is
  stated in any deliverable. The difference is noted in REPORT.md.
* **13:25 incident.** Source 1 (section 5.2.1) describes it as between Papalaua Street and Lahainaluna Road and
  removes Papalaua Street. Source 4 p.32 reads "Utility poles fracturing and falling on Honoapiilani Highway,
  between Lahainaluna Road and Papalaua Street. Police close roadway." Source 3 p.204 (table 4.3.3.2, item 10)
  also gives a complete blocking ("complete closure" in its words) at 13:25. Both are checked (BLOCKING.md).
* **Lane reversal.** Source 1, section 5.2.5, says the reversal is examined for PM networks 2, 3 and 4 with
  ntopt = 1. Step 5c here sets 3 lanes on PM 2–PM 5 (REPORT.md, cautious choice 10).
* **Nothing in this repository cites a source that was not opened.**
