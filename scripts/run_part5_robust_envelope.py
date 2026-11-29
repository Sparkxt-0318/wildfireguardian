"""Part 5B Benchmark: Active Pre-Staging + 3-Speed Robust Corridor Envelope (1.0x, 1.5x, 2.0x)
across all 12 real-event snapshots (8 Uiseong-Andong + 4 Camp Fire).

Specifically evaluates:
- All 10 extreme-regime human-review snapshots + 2 routine Uiseong snapshots.
- Robustness classification (ROBUST_3OF3, ROBUST_2OF3, FRAGILE_1OF3), worst-case Delta_t_robust,
  latest safe crew pull-back times, and total 3-speed envelope wall time.
- Exact 3-speed survival audit of headline corridors:
  추목로, 안동JCT8교, 일직점곡로, Skyway, Clark Road, Coutolenc Road (and Concow Road).
- Structured Green Auto-Prep (safe-zone van pre-staging + lead time + SMS verification queue)
  and Red Commander Sign-Off packets with standalone-verified JSON certificates.

Output:
- results/part5_robust_envelope.json
- results/certificates/robust__*.json
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.data_loader import load_camp_fire_snapshot, load_uiseong_andong_snapshot
from src.robust_envelope import build_robust_envelope_packet

HEADLINE_ROADS = ("추목로", "안동JCT8교", "일직점곡로", "Skyway", "Clark Road", "Coutolenc Road", "Concow Road")


def _load_all_12_snapshots():
    uiseong_specs = [
        ("2025-03-24T15:00:00+00:00", "fire_discs"),
        ("2025-03-24T16:00:00+00:00", "fire_discs"),
        ("2025-03-25T03:00:00+00:00", "fire_discs"),
        ("2025-03-25T05:00:00+00:00", "fire_discs"),
        ("2025-03-25T06:00:00+00:00", "fire_discs"),
        ("2025-03-25T07:00:00+00:00", "fire_discs"),
        ("2025-03-25T09:00:00+00:00", "choi_raster"),
        ("2025-03-25T12:00:00+00:00", "choi_raster"),
    ]
    snaps = [load_uiseong_andong_snapshot(iso, source=src, tau_load=600) for iso, src in uiseong_specs]
    for hm in ("07:30", "08:00", "08:30", "09:00"):
        snaps.append(load_camp_fire_snapshot(hm, tau_load=600))
    return snaps


def main() -> None:
    t0 = time.perf_counter()
    cert_dir = ROOT / "results" / "certificates"
    snaps = _load_all_12_snapshots()

    packets = []
    all_certs = []
    headline_audit: list[dict] = []

    for snap in snaps:
        pkt = build_robust_envelope_packet(
            snap,
            F=2, C_van=8, tau_load=600, K=2, max_hold_s=3600, corr_L=1000.0,
            cert_dir=cert_dir, export_top_cert=True,
            probe_road_keywords=HEADLINE_ROADS,
        )
        packets.append(pkt)
        all_certs.extend(pkt["red_commander_signoff"]["certificates_verified"])

        # Collect exact 3-speed audit of headline corridors present in this snapshot
        for cand in pkt["red_commander_signoff"]["ranked_robust_candidates"]:
            names = [c["name"] for c in cand["corridors"]]
            matched_kws = [kw for kw in HEADLINE_ROADS if any(kw in nm for nm in names)]
            if matched_kws:
                headline_audit.append({
                    "snapshot_id": snap.snapshot_id,
                    "event": snap.event,
                    "human_review_required": snap.human_review_required,
                    "headline_roads": matched_kws,
                    "corridor_names": names,
                    "origin": cand["origin"],
                    "robustness_class": cand["robustness_class"],
                    "fleet_robustness_class": cand["fleet_robustness_class"],
                    "speeds_passed": cand["speeds_passed"],
                    "fleet_speeds_passed": cand.get("fleet_speeds_passed", []),
                    "delta_t_robust_min": cand["delta_t_robust_min"],
                    "latest_safe_pullback_min": cand["latest_safe_pullback_min"],
                    "by_speed_summary": {
                        sp: {
                            "reach": cand["by_speed"][sp]["crew_reachable_all"],
                            "margin_m": cand["by_speed"][sp]["min_crew_margin_min"],
                            "add_p": cand["by_speed"][sp]["additional_pickups"],
                            "add_r": cand["by_speed"][sp]["additional_residents"],
                            "p3_trapped_u": len(cand["by_speed"][sp]["p3_trapped_villages_unlocked"]),
                            "lb_gain_m": cand["by_speed"][sp]["leave_by_gained_min"],
                            "gain_mode": cand["by_speed"][sp]["gain_mode"],
                            "holds_min": cand["by_speed"][sp]["exact_min_holds_min"],
                            "pass": cand["by_speed"][sp]["pass_operational"],
                            "fleet_pass": cand["by_speed"][sp]["fleet_pass"],
                            "fail": cand["by_speed"][sp]["failure_reason"],
                        }
                        for sp in ("1.0x", "1.5x", "2.0x")
                    },
                    "verified_certificate_path": cand["verified_certificate_path"],
                })

        rc = pkt["robustness_counts"]
        s1 = pkt["three_speed_independent_runs"]["1.0x"]
        s15 = pkt["three_speed_independent_runs"]["1.5x"]
        s2 = pkt["three_speed_independent_runs"]["2.0x"]
        lt2 = pkt["green_auto_prep"]["safe_zone_van_prestaging"]["lead_time_by_speed"]["2.0x"]
        top_c = pkt["red_commander_signoff"]["ranked_robust_candidates"][0] if pkt["red_commander_signoff"]["ranked_robust_candidates"] else None
        top_desc = (
            f"{top_c['robustness_class']} {' + '.join(c['name'] for c in top_c['corridors'])} d_rob={top_c['delta_t_robust_min']}"
            if top_c else "none"
        )
        print(
            f"[{snap.snapshot_id:44s}] hr={str(snap.human_review_required):5s} wall={pkt['total_3speed_envelope_wall_s']:5.2f}s | "
            f"3of3={rc['ROBUST_3OF3']} 2of3={rc['ROBUST_2OF3']} 1of3={rc['FRAGILE_1OF3']} | "
            f"1x:{s1['base_pickups']}+{s1['additional_pickups']} 1.5x:{s15['base_pickups']}+{s15['additional_pickups']} 2x:{s2['base_pickups']}+{s2['additional_pickups']} | "
            f"lead2x={lt2['prestaging_lead_time_min']}m | top={top_desc}",
            flush=True,
        )

    hr_pkts = [p for p in packets if p["human_review_required"]]
    summary = {
        "n_snapshots_total": len(packets),
        "n_human_review_snapshots": len(hr_pkts),
        "n_routine_snapshots": len(packets) - len(hr_pkts),
        "human_review_snapshots_with_ROBUST_3OF3": sum(1 for p in hr_pkts if p["robustness_counts"]["ROBUST_3OF3"] > 0),
        "human_review_snapshots_with_ROBUST_2OF3_or_better": sum(
            1 for p in hr_pkts if (p["robustness_counts"]["ROBUST_3OF3"] + p["robustness_counts"]["ROBUST_2OF3"]) > 0
        ),
        "total_ROBUST_3OF3_candidates_hr": sum(p["robustness_counts"]["ROBUST_3OF3"] for p in hr_pkts),
        "total_ROBUST_2OF3_candidates_hr": sum(p["robustness_counts"]["ROBUST_2OF3"] for p in hr_pkts),
        "total_FRAGILE_1OF3_candidates_hr": sum(p["robustness_counts"]["FRAGILE_1OF3"] for p in hr_pkts),
        "mean_3speed_wall_s": round(sum(p["total_3speed_envelope_wall_s"] for p in packets) / len(packets), 2),
        "max_3speed_wall_s": round(max(p["total_3speed_envelope_wall_s"] for p in packets), 2),
        "robust_certificates_verified_count": len(all_certs),
    }

    out = {
        "elapsed_s": round(time.perf_counter() - t0, 2),
        "summary": summary,
        "headline_corridors_3speed_audit": headline_audit,
        "certificates_verified": all_certs,
        "packets": packets,
    }
    out_path = ROOT / "results" / "part5_robust_envelope.json"
    out_path.write_text(json.dumps(out, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"\nWrote {out_path} in {out['elapsed_s']}s")
    print("Summary:", json.dumps(summary, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
