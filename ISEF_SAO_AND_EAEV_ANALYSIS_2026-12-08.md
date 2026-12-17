# Regeneron ISEF Special Award Organization (SAO) & EAEV Competitive Analysis

- **Date:** 2026-12-08
- **Companion technical report:** [RESEARCH_GAP_AND_SOFTWARE_STRATEGY_2026-12-08.md](RESEARCH_GAP_AND_SOFTWARE_STRATEGY_2026-12-08.md)
- **Prior EAEV Grand Award ledger:** [context/2026-12-07_EAEV_awards_and_research_priorities.md](context/2026-12-07_EAEV_awards_and_research_priorities.md)
- **Scope:** Empirical audit of all official Society for Science Regeneron ISEF Special Award Organizations (2026 official roster of 45 organizations), all announced Special Award winners across 2024–2026 (`1,099` parsed award entries: `410` in 2024, `333` in 2025, `356` in 2026), and all 2024–2026 EAEV Grand Awards, fair-wide Top Awards, and cross-category wildfire/evacuation competitors.

> **Mandatory ISEF Eligibility Gate (Read Before Acting on Breakthroughs #1–#3):**
> Per the 2027 Society for Science International Rules (*Documentation and Approval §8*) and the Official FAQ on post-qualifying work—documented in [context/2026-12-07_EAEV_awards_and_research_priorities.md](context/2026-12-07_EAEV_awards_and_research_priorities.md)—a finalist may collect additional data after an affiliated qualifying fair **only under the already-approved methodology**. Adding new variables, new physics modules, or new experimental procedures outside the affiliate-approved research plan is prohibited for the same competition cycle. Therefore, every alignment below distinguishes between:
> - **Track A (Qualifying ISEF 2027 Scope):** Presentation, framing, replication, and interactive booth visualization of the affiliate-approved WildfireGuardian methods (road-blocking leave-by analysis, Camp Fire / Korea ground-truth ledger, and route certificate).
> - **Track B (Post-Qualifying Publication / Next-Cycle R&D Scope):** Full implementation of Breakthroughs #1–#3 (`CA-Eikonal-ACI-VoI`, `PASS-4`, and `P3-HyperBenders + CL-DRO-PNR + CertBind v2`) and the future `CorridorSentinelPacket v1` hardware hook.
>
> Confirm the exact approved research plan and pre-fair addenda with the Korean affiliated fair coordinator in writing before incorporating any Track B method into the 2027 display board.

---

## Executive Summary

1. **Major Roster Correction — Legacy SAO Targets Are Almost Entirely Gone in 2026:** Previous planning assumptions (including legacy notes in `PROJECT_MASTER_CONTEXT.md` §6) targeted INFORMS, the American Meteorological Society (AMS), AFRL, NOAA, Oracle Academy, EPA, USAID, and National Geographic Society. Direct parsing of the official 2026 Society for Science SAO roster and the 2024–2026 press releases reveals **massive attrition**:
   - **INFORMS** and the **American Meteorological Society** gave **0 awards** in 2024, 2025, and 2026 and are absent from the 2026 SAO roster (only the *American Mathematical Society* is active, and it awarded exclusively in `MATH`).
   - **EPA**, **USAID**, **National Geographic Society**, and **CAST** dropped out after 2024.
   - **NOAA**, **Air Force Research Laboratory (AFRL)**, **Oracle Academy**, **Fondazione Bruno Kessler**, **QRDI**, and **Serving Society Through Science** gave **0 awards in 2026** and are absent from the 2026 SAO roster.
   - **NRDC (Natural Resources Defense Council)** is **not** an SAO; in 2026 it sponsored the `EAEV` Grand Award category itself (category judges still select Grand Award winners).
   - Between 2024 and 2026, **9 of the 12** organizations that awarded `EAEV` Special Awards in 2024 left or stopped awarding in `EAEV`, replaced in 2026 by **COMAP**, **Westlake University**, **Zydus Pharmaceuticals USA**, **Association of Old Crows Educational Foundation**, **Ricoh USA**, and **Missouri S&T**.
2. **Solo + South Korean Eligibility Traps:** Several prominent surviving SAOs are either structurally ineligible or empirically inaccessible to a solo South Korean finalist:
   - **Sigma Xi:** `0` solo / `18` team awards across 2024–2026 (`100%` team-only policy -> **ineligible** for a solo finalist).
   - **Office of Naval Research (ONR, `$20,000` in 2026):** `16` US / `0` international (`100%` US citizens/permanent residents under NSAP rules -> **ineligible**).
   - **NC State College of Engineering (`37` US / `0` Intl)** and **Qorvo (`9` US / `0` Intl):** `100%` US winners across 2024–2026 (verify 2027 eligibility before investing booth prep).
   - **Zydus Pharmaceuticals USA Inc. (debuted 2026, `15` awards):** `9` India / `6` US (`0` other countries in its inaugural year — strong topical fit in `EAEV`, but treat international reach beyond India/US as unverified until 2027).
3. **Top Verified Active SAOs for a Solo South Korean `EAEV` Finalist (2026 Evidence):**
   - **Primary `EAEV`-Walking SAOs:** **COMAP** (`3` `EAEV` awards in 2026; solo + international eligible), **Association of Old Crows Educational Foundation** (awarded `EAEV053` `$1,500` in 2026 AND gave 1st Place to South Korea in 2025), **Westlake University** (`2` `EAEV` 4-year full scholarships in 2026; `100%` solo; awards international), **Arizona State University** (`2` `EAEV` in 2026; awards international, though `60/63` US), and **Ricoh USA (`$10,000`)** (awarded `EAEV052` in 2026; `100%` solo; verify international eligibility since `3/3` in 2024–2026 were US).
   - **High-Value Cross-Category SAOs (Actively Award Solo South Korean Finalists, Rarely Walk `EAEV` Unless Flagged):** **INCOSE** (active all 3 years, `100%` solo, `28%` international, awarded wildfire projects in 2024 and 2025, `0/43` in `EAEV` so far), **Midjourney** (`2` solo South Korean `$2,500` First Awards in 2026 + `ENEV043`), **Non-Trivial Ventures** (`10` solo global-impact fellowships, `35%` international), **Society Alumni Special Award** (`64%` international, including Rookie of the Year and Science Communication), and **Patent and Trademark Office Society** (awarded wildfire robot `ROBO050` in 2026; `100%` solo; `19%` international).
   - **Category Trade-Off Warning:** **ACM** (`$4,000` 1st), **AAAI** (`37/37` awards in `SFTD` in 2026, including a South Korean evacuation-routing team `SFTD059T`), and **IEEE Foundation** (`$10,000`) all award solo international finalists—but gave **`0/113` combined awards in `EAEV`** across 2024–2026. Staying in `EAEV` trades away ACM/AAAI/IEEE visibility in exchange for a cleaner scientific home (physical wildfire-to-road hazard coupling, where 2 of the last 3 **Gordon E. Moore `$50,000`** Top Awards went to `EAEV`/`ENEV`).
4. **Competitive Differentiation Across All Categories (2024–2026):** Across the full 2024–2026 ISEF record, wildfire projects cluster in four crowded lanes: (a) satellite DL + fireline suppression (`EAEV039` *FireChain*, 2026), (b) hardware/IoT/UAV smoke or hotspot detection (`EBED027` 2024, `ETSD041` 2024, `EBED032` 2025, `EAEV070` 2025), (c) inverse thermofluid PDEs or suppression robots (`PHYS082` *FireAIDSS* 2026, `ROBO050` 2026), and (d) smoke impacts/filters (`EAEV028T` 2026, `MATS075T` 2026). Meanwhile, a 2026 South Korean team (`SFTD059T`) built an indoor NIST FDS evacuation-route visualizer. **Zero** 2024–2026 ISEF projects across any category combine satellite-observed wildfire progression, physical road-passability coupling validated against real blocked/passable road logs, traffic-spillback assisted evacuation leave-by times, and an independently auditable route certificate.

---

## 1. Official 2024–2026 SAO Attrition & Reality-Check Audit

All statistics below were parsed directly from the official Society for Science HTML pages retrieved on 2026-12-08:
- [2026 Special Award Organizations Roster](https://www.societyforscience.org/get-involved/special-award-organizations/) (`45` listed organizations)
- [2024 Special Awards Winners](https://www.societyforscience.org/press-release/regeneron-isef-2024-special-awards-winners/) (`410` parsed entries)
- [2025 Special Awards Winners](https://www.societyforscience.org/press-release/regeneron-isef-2025-special-awards-winners/) (`333` parsed entries)
- [2026 Special Awards Winners](https://www.societyforscience.org/press-release/regeneron-isef-2026-special-awards-ceremony/) (`356` parsed entries)

### 1.1 Legacy Targets vs. Verified 2024–2026 Status (Attrition Audit)

| Organization | 2024 Awards (EAEV) | 2025 Awards (EAEV) | 2026 Awards (EAEV) | On 2026 SAO Roster? | Verified Status & Actionable Implication |
|---|---:|---:|---:|---|---|
| **INFORMS** | 0 (0) | 0 (0) | 0 (0) | No | **Inactive (3+ years).** Remove from ISEF SAO target list. |
| **American Meteorological Society (AMS)** | 0 (0) | 0 (0) | 0 (0) | No | **Inactive (3+ years).** Do not confuse with *American Mathematical Society* (`MATH`-only). |
| **NOAA** | 5 (3) | 5 (3) | 0 (0) | No | **Dropped in 2026.** NOAA's own site confirms no 2026 ISEF Special Award; `10/10` winners in 2024–2025 were US. Recheck only if reinstated in 2027. |
| **Air Force Research Laboratory (AFRL)** | 44 (2) | 22 (1) | 0 (0) | No | **Dropped in 2026** (also `65/66` US in 2024–2025). Remove unless reinstated. |
| **U.S. EPA** | 2 (1) | 0 (0) | 0 (0) | No | **Dropped after 2024.** Remove. |
| **USAID** | 12 (0) | 0 (0) | 0 (0) | No | **Dropped after 2024.** Remove. |
| **National Geographic Society** | 5 (4) | 0 (0) | 0 (0) | No | **Dropped after 2024.** Formerly the single largest `EAEV` SAO. |
| **Oracle Academy** | 0 (0) | 4 (0) | 0 (0) | No | **Dropped in 2026** (awarded `SOFT`-only in 2025). Remove. |
| **CAST (China Assoc. for Sci. & Tech.)** | 10 (1) | 0 (0) | 0 (0) | No | **Dropped after 2024.** |
| **Fondazione Bruno Kessler (FBK)** | 5 (1) | 4 (1) | 0 (0) | No | **Dropped in 2026.** |
| **Qatar RDI Council (QRDI)** | 10 (1) | 10 (0) | 0 (0) | No | **Dropped in 2026.** |
| **Serving Society Through Science** | 10 (0) | 10 (1) | 0 (0) | No | **Dropped in 2026** (`20/20` US). |
| **NRDC** | — | — | — | No (Grand Award sponsor) | **Category sponsor for 2026 `EAEV` Grand Awards, NOT an SAO.** Category judges still pick Grand Award winners independently of sponsor identity. |

### 1.2 The Complete EAEV Special Award Shift (2024 -> 2025 -> 2026)

| Year | Total `EAEV` Special Award Slots | Organizations Awarding in `EAEV` (count) |
|---|---:|---|
| **2024** | 21 | National Geographic (4), Univ. of Arizona (4), NOAA (3), AFRL (2), ASU (1), CAST (1), Florida Tech (1), FBK (1), Long Island Univ. (1), QRDI (1), UT Dallas (1), U.S. EPA (1) |
| **2025** | 8 | NOAA (3), AFRL (1), FBK (1), NC State (1), National Taiwan Sci. Ed. Center (1), Serving Society Through Science (1) |
| **2026** | 15 | **COMAP (3)**, **ASU (2)**, **NC State (2, incl. 1 alternate)**, **Westlake Univ. (2)**, **Zydus Pharmaceuticals (2)**, **Association of Old Crows (1)**, **Florida Tech (1)**, **Missouri S&T (1)**, **Ricoh USA (1)** |

**Key Structural Takeaway:** Because NOAA, AFRL, National Geographic, and EPA exited between 2025 and 2026, `EAEV` Special Award judging in 2026 shifted decisively away from federal environmental agencies toward **mathematical modeling (COMAP)**, **sensing/RF platforms (Association of Old Crows)**, **sustainable deployment (Ricoh)**, **applied data/causal science (Zydus)**, and **research universities (Westlake, ASU, Florida Tech, Missouri S&T)**. Every single one of those surviving themes favors an evidence-backed, mathematically rigorous system over a generic satellite-classification neural network.

---

## 2. Solo + South Korean Finalist Eligibility Matrix (Active 2026 SAOs)

Counts below reflect **all 2024–2026 parsed award rows** for organizations listed on the official 2026 SAO roster (`Solo/Team` and `US/Intl` counts reflect observed winners; always confirm official 2027 rules when the 2027 roster publishes).

| Active 2026 SAO | 2024 / 2025 / 2026 Awards | `EAEV` (24/25/26) | `ENEV` / `SFTD+SOFT` | Solo / Team | US / Intl (KR wins) | Eligibility & Category Verdict for Solo Korean `EAEV` Finalist |
|---|---:|---:|---:|---:|---:|---|
| **COMAP (Consortium for Mathematics and Its Applications)** | 0 / 0 / 15 | 0 / 0 / **3** | 0 / 0 | 13 / 2 | 11 / 4 (0 KR) | **TIER 1 TARGET.** Walked straight into `EAEV` in debut year (`EAEV054` `$1,000` Outstanding; `EAEV025`, `EAEV047` `$500` Finalist). Awarded 4 international projects (Canada, Philippines, Saudi Arabia, Vietnam) in HM tier; verify whether cash tiers are open internationally in 2027. |
| **Association of Old Crows Educational Foundation** | 0 / 3 / 3 | 0 / 0 / **1** | 0 / 0 | 5 / 1 | 4 / 2 (**1 KR**) | **TIER 1 TARGET.** Awarded `$1,500` 2nd Award to `EAEV053` (*WindDrift*, Canada) and `$1,000` 3rd Award to LoRa link-budget study `EBED040` in 2026; gave **1st Place in 2025 to South Korea (`EBED027T`, KSA of KAIST)**. Directly aligns with Breakthrough #1 telemetry + future LoRa Sentinel hook. |
| **Westlake University** | 2 / 4 / 11 | 0 / 0 / **2** | 1 / 0 | **17 / 0** | 12 / 5 (0 KR) | **TIER 1 TARGET (Scholarship).** `100%` solo, expanded sharply in 2026 (full 4-year undergrad scholarship + Hangzhou/Shanghai summer program), walked into `EAEV` twice (`EAEV032` Ukraine remote-sensing conflict destruction, `EAEV055` paleoclimate). |
| **Ricoh USA, Inc.** | 1 / 1 / 1 | 0 / 0 / **1** | 1 / 0 | **3 / 0** | 3 / 0 (0 KR) | **TIER 1B (Verify Intl Eligibility).** Single `$10,000` Sustainable Development Award; `100%` solo; won by `EAEV052` (Tina Jin) in 2026 and `ENEV027` in 2025. Historically open internationally in prior decades, though `3/3` in 2024–2026 were US—confirm 2027 international eligibility. |
| **Arizona State University** | 18 / 23 / 22 | 1 / 0 / **2** | 4 / 3 | 52 / 11 | 60 / 3 (0 KR) | **TIER 2 (Scholarship).** Walks `EAEV` (`2` in 2026), renewable scholarship valued at least `$24,000` in 2026, awards international students occasionally (`3/63`). |
| **Florida Institute of Technology** | 3 / 3 / 3 | 1 / 0 / **1** | 1 / 0 | **9 / 0** | 7 / 2 (0 KR) | **TIER 2 (Scholarship).** Full-tuition Presidential Scholarship; walks `EAEV` (`EAEV003` 2024, `EAEV009` 2026); awards solo international finalists (`2/9`). |
| **Missouri Univ. of Science & Tech.** | 7 / 9 / 11 | 0 / 0 / **1** | 0 / 1 | 23 / 4 | 24 / 3 (0 KR) | **TIER 2 (Scholarship).** Walks `EAEV` (`EAEV029` 2026); `$2,500`/yr renewable or summer camp; awards international (`3/27`). |
| **INCOSE** | 17 / 13 / 13 | 0 / 0 / 0 | **5 / 5** | **43 / 0** | 31 / 12 (0 KR) | **TIER 2 (High-Value Cross-Category).** Up to `$3,000` + `$1,000` school grant + Bill Ewald Socio-Technical Systems Award (`$1,000`); `100%` solo, `28%` international. Awarded wildfire projects in 2024 (`EBED027` `$3,000` 1st) and 2025 (`EBED032` HM), plus `ENEV075` path planning (2025). **Caveat:** `0/43` awards in `EAEV`—requires explicit Systems Engineering V&V framing on board/abstract so INCOSE scouts find it. |
| **Midjourney** | 0 / 4 / 8 | 0 / 0 / 0 | 1 / 1 | 11 / 1 | 7 / 5 (**2 KR**) | **TIER 2 (Cross-Category).** `$2,500` First Awards in 2026; awarded **two solo South Korean finalists in 2026** (`ENBM056`, `SFTD036`) plus `ENEV043`. Loves visually striking interactive AI/scientific visualization. |
| **Non-Trivial Ventures** | 10 / 0 / 10 | 0 / 0 / 0 | 0 / 1 | **20 / 0** | 13 / 7 (0 KR) | **TIER 2 (Fellowship + Grant).** `100%` solo, `35%` international; explicitly targets teenagers solving high-impact global problems (e.g., disaster/outbreak/health systems). |
| **Society Alumni Special Award** | 0 / 2 / 12 | 0 / 0 / 0 | 0 / 2 | 11 / 3 | 5 / 9 (0 KR) | **TIER 2 (Cross-Category).** Expanded 6x in 2026 (`$1,000` main awards, `$600` Rookie of the Year, `$100` Excellence in Science Communication); **`64%` international**. |
| **Patent & Trademark Office Society (PTOS)** | 11 / 10 / 10 | 0 / 0 / 0 | 1 / 1 | **31 / 0** | 25 / 6 (0 KR) | **TIER 2 (Cross-Category).** `100%` solo, `19%` international (`$500`–`$1,000`); awarded wildfire robot `ROBO050` in 2026 and aviation physics forecasting `PHYS026` in 2025. |
| **The Knowledge Society (TKS)** | 0 / 0 / 5 | 0 / 0 / 0 | 1 / 0 | 3 / 2 | 3 / 2 (0 KR) | **TIER 3 (Watchlist).** Debuted 2026 (`$1,000`–`$2,500`), awarded `ENEV045` (Canada). |
| **Adam R. Scripps Foundation** | 0 / 1 / 2 | 0 / 0 / 0 | 0 / 0 | 1 / 2 | 2 / 1 (0 KR) | **TIER 3 (Watchlist).** `$10,000`/finalist in 2026; awarded international (`China`) in 2026. |
| **Zydus Pharmaceuticals USA Inc.** | 0 / 0 / 15 | 0 / 0 / **2** | 1 / 0 | 13 / 2 | 6 / 9 (0 KR) | **CONDITIONAL WATCHLIST.** Great topical fit in `EAEV` (`EAEV063` `$1,250` causal ML sand mining; `EAEV066` `$500` satellite ocean dynamics), **but `9/9` international winners in 2026 were from India** (`6` USA, `0` other countries). Treat as bonus upside, not a primary target. |
| **ACM** | 6 / 6 / 6 | **0 / 0 / 0** | 0 / **8** | 13 / 5 | 13 / 5 (0 KR) | **CATEGORY-GATED.** `$4,000` 1st, solo + international eligible, **never awarded in `EAEV`** (mainly `SFTD`/`ROBO`/`EBED`). |
| **AAAI** | 24 / 24 / 37 | **0 / 0 / 0** | 3 / **46** | 56 / 29 | 56 / 29 (**2 KR**) | **CATEGORY-GATED.** Awarded `37/37` prizes exclusively in `SFTD` in 2026 (including Korean team `SFTD059T` for FDS evacuation routing). Zero `EAEV` presence. |
| **IEEE Foundation** | 4 / 3 / 3 | **0 / 0 / 0** | 1 / **4** | **10 / 0** | 9 / 1 (0 KR) | **CATEGORY-GATED.** `$10,000` Presidents' Scholarship; `0/10` in `EAEV` (mostly `ETSD`/`SFTD`/`EBED`/`ROBO`). |
| **Sigma Xi** | 6 / 6 / 6 | 0 / 0 / 0 | 3 / 0 | **0 / 18** | 6 / 12 (**1 KR**) | **INELIGIBLE (TEAM-ONLY).** `18/18` team projects (`T` suffix) across 2024–2026. Do not target for solo entry. |
| **Office of Naval Research (ONR)** | 5 / 5 / 6 | 0 / 0 / 0 | 1 / 0 | 16 / 0 | **16 / 0** (0 KR) | **INELIGIBLE (US-ONLY).** NSAP restricts awards to US citizens/permanent residents (`$20,000` in 2026). |
| **NC State College of Engineering** | 12 / 8 / 17 | 0 / 1 / 2 | 5 / 0 | 36 / 1 | **37 / 0** (0 KR) | **LIKELY US-ONLY.** Awarded `EAEV039` *FireChain* in 2026, but `37/37` recipients (2024–2026) were US students (in-person Raleigh summer camp). |
| **Qorvo** | 3 / 3 / 3 | 0 / 0 / 0 | 0 / 0 | 9 / 0 | **9 / 0** (0 KR) | **LIKELY US-ONLY.** Awarded `EBED032` wildfire IoT (2025) and `EBED040` LoRa (2026), but `9/9` recipients were US students. |
| **Aramco / KACST / Mawhiba** | — | 0 / 0 / 0 | 9 / 6 | — | Mostly Intl (**4 KR**) | **ENERGY/HARDWARE FOCUS.** Aramco (`CHEM017T` KR 2026) targets energy/materials; Mawhiba (`SOFT030` KR 2025, `ENBM056` KR 2026) awards solo Korean projects outside `EAEV`; KACST awarded 2 Saudi + 1 Jordan in 2026. |
| **DataClassroom** | 0 / 0 / 0 | 0 / 0 / 0 | 0 / 0 | — | — | Listed on 2026 SAO roster; `0` awards announced in 2026 press release. Recheck in 2027. |

---

## 3. Exact SAO Mission Alignment & Booth Strategy Mapped to Top 3 Software Breakthroughs

Each row below maps a verified active SAO's stated mission and actual 2024–2026 winners to our Top 3 software breakthroughs from [RESEARCH_GAP_AND_SOFTWARE_STRATEGY_2026-12-08.md](RESEARCH_GAP_AND_SOFTWARE_STRATEGY_2026-12-08.md) (**Track B** when new methods exceed qualifying scope; **Track A** analog noted where already in scope), plus the **exact tangible booth artifact** engineered to stop that SAO's judges in 15 seconds.

| Target SAO (Active 2026) | Official Mission & Past-Winner Signal | Primary Breakthrough Match | Exact Booth Visual / Interactive Element to Attract Judges |
|---|---|---|---|
| **1. COMAP** (`$1,000` Outstanding / `$500` Finalist; 3 `EAEV` wins in 2026) | *"Using mathematical tools to explore real-world problems."* In 2026 rewarded `EAEV054` (coral bleaching), `EAEV025` (hurricane modeling), `EAEV047` (ensemble precipitation), `TMED040` (graph optimization), and `TMED044` (spatiotemporal ABM). | **Breakthrough #1 (`CA-Eikonal-ACI-VoI`)** + **Breakthrough #3 (`P3-HyperBenders + CL-DRO-PNR`)** *(Track A analog: exact parametric `P3` leave-by theorem & exact MILP)* | **Side-by-side 1-page Math Card + Live Interactive Sliders:** Show the exact finite-sample Gibbs–Candès ACI coverage guarantee, the non-submodular counterexample (`0 + 0 -> +26` evacuees via 2-corridor synergy vs. greedy), and a live slider demonstrating how `Delta_t*` shifts smoothly until an exact Benders cut proves optimality in `< 5 s` on a laptop. |
| **2. Association of Old Crows Educational Foundation** (`$2,500` / `$1,500` / `$1,000`; `EAEV053` 2026 + South Korea 1st Place 2025) | *"Electromagnetic warfare, spectrum, and real-time sensing community."* Awarded `EAEV053` (*WindDrift* adaptive atmospheric/marine sensing, `$1,500`) and `EBED040` (LoRa RF propagation characterization, `$1,000`) in 2026, plus South Korea `EBED027T` (electromagnetic UAV sensing) in 2025. | **Breakthrough #1 (`CA-Eikonal-ACI-VoI` satellite-to-ground Value-of-Information sensor tasking)** + **Hardware Hook (`CorridorSentinelPacket v1` LoRaWAN/Meshtastic contract)** *(Track A analog: satellite thermal sensing latency & road-observation timing uncertainty)* | **Satellite-to-Road Information-Bottleneck Diagram:** Display actual Himawari-8/9 (10-min, 2 km) and VIIRS (375 m, multi-hour gap) latency bands overlaid on Uiseong's blocked expressways, showing mathematically where sub-minute local RF/thermal/visibility telemetry (`CorridorSentinelPacket v1`, 48-byte LoRa payload) yields maximum `VoI`—turning a pure-software weakness into a rigorous sensing-architecture specification. |
| **3. INCOSE** (`$3,000` 1st + `$1,000` school / `$1,500` Best Use / `$1,000` Bill Ewald Socio-Technical Award; `28%` Intl; `100%` solo) | *"Interdisciplinary principles and practices that enable successful systems"*—specifically **requirements traceability, interface contracts, V&V, and socio-technical human-in-the-loop operations**. Awarded wildfire systems in 2024 (`EBED027`) and 2025 (`EBED032`). | **Breakthrough #3 (`CertBind v2` SHA-256 tamper-evident verifier + 3-agency `Fire / Police / Civil` coupling)** + **Breakthrough #2 (`PASS-4` 3-tier vehicle operational envelope)** *(Track A analog: existing independent certificate verifier + human-review protocol)* | **Systems Engineering Architecture & V&V Panel (explicitly titled "Socio-Technical V&V & Interface Control"):** Include a clean SysML-style block diagram linking `Satellite Feed -> Physics Hazard -> Traffic CTM -> Multi-Agency Dispatch -> SHA-256 Auditable Route Certificate`, plus a live "Tamper Test" button on the laptop where modifying a single road-blocking timestamp or fleet arrival causes `CertBind v2` to reject the plan immediately with an exact violation trace. *(Include the exact words "Systems Engineering" and "Verification & Validation" in the abstract/board header so INCOSE scouts locate the booth in `EAEV`!)* |
| **4. Ricoh USA, Inc.** (`$10,000` Sustainable Development Award; `EAEV052` 2026; `100%` solo) | *"Principles and technical innovations that offer the greatest potential for sustainable development"*—especially resilient, low-resource community protection that scales without expensive proprietary infrastructure. | **Breakthrough #2 (`PASS-4` zero-cost physics road safety)** + **Breakthrough #1 (open-data Himawari/VIIRS + OSM resilience for rural aging communities)** *(Track A analog: zero-proprietary-data Korean rural elderly assisted evacuation)* | **Uiseong-Andong Rural Equity Impact Map:** Show how aging mountain villages (high non-ambulatory elderly share, single-exit valleys, zero commercial wildfire-software budget) run the entire pipeline on open public feeds (`Himawari/VIIRS + SRTM + OSM`) on a standard laptop—framing disaster equity for resource-limited rural municipalities. |
| **5. Westlake University / ASU / Florida Tech / Missouri S&T** (Full-tuition to `$24k+` scholarships; all walked `EAEV` in 2026) | Fundamental physical/earth-science rigor coupled with real-world societal problems (e.g., Westlake awarded `EAEV032` multitemporal satellite damage analysis in Ukraine and `EAEV055` orbital paleoclimate; ASU awarded `EAEV012` predictive model comparison). | **Breakthrough #2 (`PASS-4` multi-mechanism convective/radiative/smoke physics)** + **Experiment V Fuel-Physics Audit** *(Track A analog: historical Korea + Camp Fire ground-truth road ledger)* | **Transparent "Both Sides of the Ledger" Audit Table:** Universities prize scientific honesty over hype. Display a clean panel showing *both* successes and failures—how naive permanent buffers flagged `22/23` passable Camp Fire crew passages and missed `8/14` official Korean road blockages, and how decomposing mechanism physics (`radiative + steep-slope convective + downwind smoke + burnout recovery + 3 vehicle tiers`) resolves the exact physical error mode. |
| **6. Midjourney & Society Alumni Special Award** (`$2,500` Midjourney — 2 solo KR wins 2026; `$1,000` / `$600` / `$100` Alumni — `64%` Intl) | Midjourney rewards visually extraordinary, interactive AI/computational tools; Society Alumni explicitly reward **Science Communication (`$100`)**, **Rookie impact (`$600`)**, and bold independent student research (`$1,000`). | **Unified Interactive Evacuation Replay UI** (all 3 breakthroughs rendered on a single synchronized timeline) | **60-Second Synchronized "Road Clock" Replay on Laptop/Tablet:** One clean interactive map of Uiseong-Andong (March 2025) and Lahaina (August 2023) with a single time scrubber showing (i) fire arrival uncertainty band, (ii) road color transitioning `Green -> Amber (Smoke/Heat) -> Red (Blocked) -> Blue (Burnout-Cleared)`, (iii) live community **leave-by countdown clock** hitting zero *before* fire reaches the village, and (iv) one-click certificate audit badge. |
| **7. Non-Trivial Ventures** (Fellowship + project grant; `100%` solo; `35%` Intl) | *"Exceptional teenagers working on important global problems... reasoning skills... optimized for positive impact."* | **End-to-End Bottleneck Formulation** (why road-blocking precedes flame arrival by 20–90 min in mountainous WUI fires) | **First-Principles "Why Current Tools Fail" Framing:** Open with the empirical gap table comparing operational tools (`Watch Duty`, `Genasys Protect`, `Technosylva`, `NIFoS`)—showing why no operational system closes the loop from physical road passability to verified assisted-evacuation leave-by certificates. |
| **8. Zydus Pharmaceuticals USA** (`$1,250`/`$750`/`$500`; `2` `EAEV` wins in 2026 — *conditional on broader international scope*) | Rewarded interpretable ML + causal inference (`EAEV063`) and satellite physical field reconstruction (`EAEV066`) in `EAEV`. | **Breakthrough #1 (causal censored-interval assimilation)** + **Breakthrough #2 (interpretable physical passability)** | Highlight **zero black-box neural networks** in the safety-critical passability loop: every road-blocking call traces directly to an auditable physical equation (heat flux `kW/m^2`, visibility `m`, or conformal uncertainty quantile). |

---

## 4. Regeneron ISEF 2024–2026 EAEV Grand Award & Cross-Category Competitor Analysis

### 4.1 Four-Year EAEV Grand Award & Fair-Wide Top Award Structure

Reconciling [context/2026-12-07_EAEV_awards_and_research_priorities.md](context/2026-12-07_EAEV_awards_and_research_priorities.md) with our direct parse of `grand_{2024,2025,2026}.html`:

- **EAEV Cohort Scale (2023–2026):** `319` total finalists (`82` in 2023, `99` in 2024, `69` in 2025, `69` in 2026); `8` First Awards (`2` per year, `2.5%`); `88` total Grand Awards (`27.6%`); `27` additional Special-Award-only projects.
- **Environmental Projects Win Fair-Wide Top Awards (`$50,000`):** Two of the three **Gordon E. Moore Award for Positive Outcomes for Future Generations (`$50,000`)** winners across 2024–2026 came from `EAEV` / `ENEV`:
  - **2024:** `EAEV062T` (Justin Huang & Victoria Ou) — Ultrasonic microplastic filtration (`$50,000` Gordon E. Moore Award). Also in 2024, `EAEV019` (Nikhil Vemuri, soil `N2O` remote sensing + 1,200 field samples) won the **EU Contest for Young Scientists** Top Award.
  - **2025:** `ENEV001` (XinYan Chen, China) — Portable trace formaldehyde catalysis apparatus (`$10,000` Craig R. Barrett Award for Innovation).
  - **2026:** `ENEV043` (Evan Budz, Canada) — Autonomous bionic sea turtle holographic microplastic detection (`$50,000` Gordon E. Moore Award). Also in 2026, `CHEM047` (Lakshmi Agrawal — who had won `EAEV` First Award in 2025!) won a `$50,000` **Regeneron Young Scientist Award** for stormwater 6PPD remediation, and `ENEV044T` won the **EU Contest for Young Scientists** Top Award.
- **What Every 2023–2026 EAEV First Award Has in Common:** As established in [context/2026-12-07_EAEV_awards_and_research_priorities.md](context/2026-12-07_EAEV_awards_and_research_priorities.md), **every single `EAEV` First Award** (all `8/8`) anchors its modeling or engineering to **independent physical measurements outside the software** (river ice-breakup discharge records, household radon tests, 1,200 farm soil cores, multi-stage polymer removal, water chemical assays, hydrothermal uracil assays, field water-filter tests). Purely synthetic ML benchmarks without independent physical ground truth rarely clear Third/Fourth Award in `EAEV`.

### 4.2 Direct Wildfire, Evacuation & Hazard Competitors Across ALL Categories (2024–2026)

Searching all 22 categories across the 2024–2026 Grand Award and Special Award releases reveals **12 direct wildfire, evacuation, or corridor-hazard competitors**. Mapping them reveals the exact uncrowded gap WildfireGuardian owns:

| Year | Code & Category | Finalist (Country) | Awards Won | What They Built | Exact Distinction / Gap Left Open for WildfireGuardian |
|---|---|---|---|---|---|
| **2026** | `EAEV039` (`EAEV`) | Karan Bahl (USA) | NC State Summer Camp (Special only; no Grand Award) | *FireChain*: Satellite-driven DL wildfire spread + autonomous crew fireline optimization | Focuses on suppression firelines via black-box DL; **zero civilian evacuation routing, zero road-passability physics, zero leave-by time, zero route certificate.** |
| **2026** | `PHYS082` (`PHYS`) | Yecheng Gong (China) | **3rd Grand Award (`$1,200`)** | *FireAIDSS*: Real-time in-situ reconstruction of wildfire thermofluid dynamics via physics-constrained inverse PDE modeling | Micro-scale plume/thermofluid PDE inverse problem; **no road network, no civilian traffic/evacuation coupling, no regional satellite-to-road operational ledger.** |
| **2026** | `SFTD059T` (`SFTD`) | Donggun Ko, Inchang Lee, Juwon Seo (**South Korea**, YSC) | AAAI Student Membership (Special only) | FDS-grounded risk-aware evacuation route design and visualization for incident support | Uses NIST Fire Dynamics Simulator (**indoor building fires**), team project, `SFTD` category. **Not outdoor WUI wildfire spread, not regional road-network CTM traffic spillback, not satellite-coupled.** |
| **2026** | `EAEV067` (`EAEV`) | Hao Lin (USA) | **2nd Grand Award (`$2,400`)** | Physics-anchored short-term earthquake hazard characterization; chronological fixed-budget corridor prioritization (`26.7% -> 31.9%` capture) | **Gold-standard methodological benchmark for `EAEV`!** Proves `EAEV` judges strongly reward chronological leakage-safe evaluation, fixed-budget corridor tests, and honest absolute gains on independent historical observations. |
| **2026** | `EAEV028T` (`EAEV`) | A. Thogerson & T. Osborne (USA) | **2nd Grand Award (`$2,400`)** | Chemical/structural effects of wildfire smoke on wheat, rice, and broccoli crops | Agricultural biology / microscopy — zero overlap with evacuation or road-hazard modeling. |
| **2026** | `EAEV034` (`EAEV`) | Jack Gao (USA) | **3rd Grand Award (`$1,200`)** | *TorSight*: Pre-tornadic prediction signatures | Severe-storm meteorology; demonstrates `EAEV` rewards lead-time warning metrics when validated against observed events. |
| **2026** | `ROBO050` (`ROBO`) | Aditya Menon (USA) | PTOS 1st Award (`$500`) | Autonomous wildfire suppression firefighting robot | Hardware suppression robot; zero overlap with evacuation software. |
| **2026** | `MATS075T` (`MATS`) | B. Lee & F. Zhang (USA) | ASU Scholarship | *Purifire*: Zeolite-TiO2 photocatalytic VOC filter for firefighters | Materials chemistry / PPE; zero overlap. |
| **2026** | `MATH005` (`MATH`) | Gabrielle Christie (USA) | AMS Honorable Mention | Selfish routing / Wardrop equilibrium / Price of Anarchy in Conyers, GA | Pure static traffic equilibrium without wildfire hazard dynamics, road-blocking physics, or emergency fleet coordination. |
| **2025** | `EBED032` (`EBED`) | Ryan Honary (USA) | **2nd Grand Award (`$2,400`)** + ONR (`$15k`) + Qorvo 1st + INCOSE HM | AI-driven thermodynamics IoT sensor network for ultra-early wildfire detection without line-of-sight | Hardware early-detection sensor mesh — **confirms how crowded hardware wildfire detection already is** (`EBED027` 2024 also won INCOSE `$3k` 1st for radio forest-fire detection, `ETSD041` 2024 won 2nd Grand + CAST for rocket-launched wildfire UAV, `EAEV070` 2025 won 4th Grand for MLP wildfire camera siting). |
| **2025** | `MATH004T` (`MATH`) | Team (USA) | AMS Membership | Expected dispatches of firefighting helicopters under optimal strategy | Abstract queueing/dispatch model for aerial suppression; no road network, no civilian evacuation, no historical fire validation. |
| **2024** | `EAEV058` (`EAEV`) | Jiahe Liu (USA) | National Geographic (Special only) | Post-wildfire vegetation recovery in California via ConvLSTM tensor regression | Post-fire ecology — zero overlap with active emergency response. |

### 4.3 Why No Wildfire Project Has Won EAEV First Award Yet (2023–2026) — And How to Break That Ceiling

Across 2023–2026, `13` wildfire-titled `EAEV` projects yielded `6` Grand Awards (`0` Firsts) and `FireChain` (`EAEV039`, 2026) received no Grand Award despite bundling satellite DL and optimization. Comparing `EAEV039` (*FireChain*) against `EAEV067` (Hao Lin, 2nd Award 2026) and the eight `EAEV` First Awards exposes the exact reason:

1. **Crowded "AI + Satellite -> Fire Map" projects fail the physical-measurement test:** Judges in `EAEV` are Earth scientists, hydrologists, atmospheric physicists, and ecologists—not Kaggle reviewers. A deep-learning fire-spread map evaluated only against synthetic simulations or inflated IoU scores looks like a black-box software wrapper.
2. **What wins high Grand Awards in `EAEV` (`EAEV067`, `EAEV019`, `EAEV032`):**
   - A **concrete, measurable environmental-physical quantity** observed independently of the software (for WildfireGuardian: *whether a specific road segment was physically blocked or passable at a specific timestamp during March 2025 Uiseong-Andong and November 2018 Camp Fire, and whether that road failed before flames reached the settlement*).
   - **Chronological, leakage-safe validation with honest baselines and both error types** (showing *both* missed blockages and false flags, separating civilian vehicles from fire engines, and reporting Wilson confidence intervals and abstentions).
   - **Physical explainability** (slope-wind convective attachment, radiative view-factor falloff, downwind smoke visibility, and finite burnout recovery—not opaque pixel weights).

---

## 5. Category Placement & Two-Track Strategy (`EAEV` vs. `SFTD` / `ENEV`)

### 5.1 Should WildfireGuardian Stay in `EAEV`?

| Dimension | `EAEV` (Earth & Environmental Sciences) | `ENEV` (Environmental Engineering) | `SFTD` (Systems Software) |
|---|---|---|---|
| **Historical Top-Award Ceiling** | **Very High** (`EAEV062T` Moore `$50k` 2024; `EAEV019` EU Contest 2024; NRDC category sponsor 2026) | **Very High** (`ENEV043` Moore `$50k` 2026; `ENEV001` Barrett `$10k` 2025) | Medium-High (heavy competition from ML frameworks, compilers, formal verification) |
| **Active 2026 SAOs Walking Category** | **COMAP (3)**, **Westlake (2)**, **ASU (2)**, **Zydus (2)**, **Old Crows (1)**, **Ricoh (1)**, **Florida Tech (1)**, **Missouri S&T (1)** | INCOSE (active), Aramco, ASU, Midjourney, TKS, Ricoh (2025) | **AAAI (`37/37`)**, **ACM (`$4k`)**, IEEE, INCOSE, Midjourney |
| **Direct Competition Density** | Low for physical road-hazard coupling; `FireChain` missed Grand Award; Hao Lin (`EAEV067`) proved corridor-hazard rigor wins 2nd+ | Moderate (mostly water/microplastic/capture hardware devices) | High (Korean team `SFTD059T` already ran FDS evacuation routing in `SFTD` in 2026) |
| **Recommendation** | **STAY IN `EAEV` (for current qualified entry).** Keep the physical environmental question front and center: *when does wildfire make a settlement's last road unusable before flames reach town, and how reliably do environmental observations determine that leave-by time?* | Only consider for a future hardware-integrated or pure engineering cycle. | Do **not** switch for the current entry; switching categories after qualification violates ISEF rules, and `SFTD` judges penalize domain-heavy environmental uncertainty. |

### 5.2 Actionable Two-Track Execution Roadmap

1. **Track A — Qualifying ISEF 2027 Entry (Strict Affiliate-Scope Compliance):**
   - Immediately obtain written confirmation of the approved research plan and pre-fair addenda from the Korean fair coordinator.
   - Center the display board and 25-point interview on **one sharp environmental measurement** (last-road blocking before local fire arrival on March 2025 Korea + honest Camp Fire both-sides ledger distinguishing `19/23` fire-crew passages from civilian safety, backed by the independently verifiable route certificate).
   - Add two zero-rule-change booth upgrades tailored to active 2026 SAOs: (a) a crisp **1-page Mathematical Model & Parametric Leave-By Card** for **COMAP** judges, (b) an explicit **Socio-Technical V&V & Interface Diagram** (including live certificate tamper check) so **INCOSE** scouts recognize Systems Engineering rigor inside `EAEV`, and (c) a **60-second synchronized "Road Clock" interactive replay** on laptop for **EAEV Grand Award**, **Midjourney**, **Society Alumni**, and **Ricoh** judges.
2. **Track B — Separate Peer-Reviewed Publication / Next-Cycle R&D (`RESEARCH_GAP_AND_SOFTWARE_STRATEGY_2026-12-08.md` Breakthroughs #1–#3):**
   - Implement and benchmark **Breakthrough #2 (`PASS-4`)** first (fastest path to resolving the `6/14` Korean misses and `22/23` Camp Fire crew-passage conflation on existing public logs in `< 10 s` on this Mac), followed by **Breakthrough #1 (`CA-Eikonal-ACI-VoI`)** and **Breakthrough #3 (`P3-HyperBenders + CL-DRO-PNR + CertBind v2`)**, fixing the `wfg-exp4-audit` certificate-binding and `129.3 s` MILP bottlenecks cleanly.
   - Re-verify the **official 2027 Society for Science SAO roster** as soon as it publishes in spring 2027 (checking specifically whether COMAP, Old Crows, Ricoh, INCOSE, Midjourney, Westlake, and Non-Trivial return, whether NOAA or AFRL return, and each organization's explicit international eligibility clauses).

---

## Appendix: Verified Public Data Sources (Opened 2026-12-08)

All counts and award titles in this document were parsed programmatically from official Society for Science web pages downloaded on 2026-12-08 (HTTP 200; zero paywalls or bot checks bypassed):

1. Society for Science — 2026 Special Award Organizations Roster: `https://www.societyforscience.org/get-involved/special-award-organizations/` (`45` organizations verified)
2. Society for Science — Regeneron ISEF 2024 Special Awards Winners: `https://www.societyforscience.org/press-release/regeneron-isef-2024-special-awards-winners/` (`410` entries parsed)
3. Society for Science — Regeneron ISEF 2025 Special Awards Winners: `https://www.societyforscience.org/press-release/regeneron-isef-2025-special-awards-winners/` (`333` entries parsed)
4. Society for Science — Regeneron ISEF 2026 Special Awards Ceremony: `https://www.societyforscience.org/press-release/regeneron-isef-2026-special-awards-ceremony/` (`356` entries parsed)
5. Society for Science — Regeneron ISEF 2024 Full Grand Awards: `https://www.societyforscience.org/press-release/regeneron-isef-2024-full-awards/`
6. Society for Science — Regeneron ISEF 2025 Full Grand Awards: `https://www.societyforscience.org/press-release/regeneron-isef-2025-full-awards/`
7. Society for Science — Regeneron ISEF 2026 Full Grand Awards: `https://www.societyforscience.org/press-release/regeneron-isef-2026-full-awards/`
8. Prior verified 2023–2026 EAEV cohort ledger and ISEF 2027 eligibility rule citations: [context/2026-12-07_EAEV_awards_and_research_priorities.md](context/2026-12-07_EAEV_awards_and_research_priorities.md)
