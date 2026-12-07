# Your Lahaina network with a backward evacuation search: what was run and what came out

For A. Lu, H. K. Tan, A. Xue, A. Koniges and A. Bertozzi (arXiv 2603.29055v2). Thank you for permission to use your
code. Everything below is model output on a timeline rebuilt from published reports. It says nothing about what any
person could or should have done.

## What was run

* **Your network, unchanged.** Your setup functions were imported unchanged at commit 85658d6c. The roads of your
  eight networks (AM Base to PM 5) were joined into one directed graph: 70 nodes, 119 edges, with your 22 source
  roads as origins and your 7 exit roads as destinations. Free-speed travel time per road is your length divided by
  your speed, in whole seconds.
* **Road blockings from the reports.** 24 blocking events were rebuilt from the UL FSRI *Lahaina Fire Comprehensive
  Timeline Report* (your reference [33]) and the MPD preliminary after-action report, with page numbers. There is an
  early version (each blocking at its earliest supported time) and a late version. Your network sequence was also run
  as a third timeline.
* **The search.** A backward search from the exits gives, for every origin, every departure second (11:00–19:30)
  from which an exit can still be reached on roads not yet blocked. It also gives a route and a certificate. Every
  certificate was checked independently, and an exhaustive search at every second agreed on all 22 origins in all
  three timelines.
* **Your model inside the search.** Your model was run over the full sequence with γ1 = γ2 = 0.0375 and default
  (equal-split) junction preferences; PM 5 was continued to 19:30. Probe vehicles gave each road's travel time as a
  function of entry time. The search was extended to such time-dependent travel times (FIFO) and checked against
  exhaustive search on 2,500 random networks with no mismatch. The run was repeated with 3 lanes on Hwy30[7] from
  PM 2 on, as in your Phase 4, and with γ2 = 0.1.

## The three most useful numbers

1. **16:18–16:36: leave-by times for the Lahainaluna Rd and Dickenson St sources** (Kuhua, Pauoa, Kale, Paunau,
   Kalena, Luakini) at free speed, early timeline. They are set by three reported blockings: the structure collapse
   near Pauoa St (16:20), Lahainaluna Rd westbound (16:32) and Dickenson St (16:36). Keeping one blocked road open 30
   minutes longer gains, summed over the 22 origins, at most 150 minutes (Front St north of Lahainaluna Rd, 19:00, 5
   origins). For 7 of the 18 blockings that start after 11:00, keeping the road open even 60 minutes longer gains
   no departure time for any origin, because another open route exists.
2. **Up to 100 minutes earlier with your model's travel times.** Using the per-road travel times of your model
   (γ1 = γ2 = 0.0375, default preferences) instead of free speed moves 18 of 20 leave-by times earlier. The largest
   moves come from queues on the Lahainaluna Rd source roads: Kalena 16:18 → 14:38, Paunau 16:18 → 14:49. On Kalena
   St itself, entry to Lahainaluna Rd takes up to 5,994 s.
3. **+176 cars and later leave-by times for 8 origins with a third exit lane.** With 3 lanes on Hwy30[7] from PM 2
   (default preferences), your cars-exited count over PM 2–PM 4 rises from 2,810.7 to 2,986.3. Your paper reports
   about 140 with optimised preferences. Through your travel times, 8 origins' leave-by times move later, by up to
   11 minutes (Wahie Ln). The free-speed search alone sees no difference, since lanes are not in its input.

## What did not work

* The free-speed search has no notion of capacity. Lane changes and extra exits are invisible to it unless travel
  times come from a traffic model such as yours.
* Two origins have no feasible departure in the early timeline. The dirt road joins Lahainaluna Rd after it is
  blocked, because in your network it feeds Lahainaluna Rd. Panaewa is cut off by a Waine'e St pole blocking whose time
  no report gives.
* Your optimised junction preferences are not in the repository, so your model ran with equal splits. The
  travel-time results depend on that (question 2). PM 5 was continued past 17:10 to 19:30 with the same inflows, and
  that part is extrapolation.
* The Maui Fire Department after-action report could not be obtained, so the timeline uses the FSRI and police
  reports only.

## Two questions

1. **13:25: Papalaua Street or Hwy-30?** Your section 5.2.1 removes Papalaua Street in AM 2. The MPD report (p.32)
   and the FSRI report (p.204, item 10; p.232) describe Hwy-30 *between* Lahainaluna Road and Papalaua Street as
   blocked, which is your Hwy30[3]; that road stays open in your AM 2. With Papalaua St open and Hwy30[3] blocked,
   the search routes around the blocking (Waine'e St → Papalaua St → Hwy-30), so that blocking changes no leave-by
   time. Was removing Papalaua Street meant to stand for the Hwy-30 blocking, or for something else?
2. **Junction preferences.** Your Phase 2–4 runs read optimised preference files (`opt_parameters_*.txt`) that are
   not in the repository, so these runs use default equal splits. Would you share the optimised preferences for
   AM Base through PM 5 (γ1 = 0.0375; γ2 = 0.0375 and 0.10)? Then the travel times here would come from the same
   model state as your paper's figures.
