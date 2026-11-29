"""Part 6B Benchmark: Parallel 3-Speed Robust Corridor Envelope + Fixed Union Target Pool
across all 12 real-event snapshots (8 Uiseong-Andong + 4 Camp Fire).

Measures:
1. End-to-end wall-clock speedup of 3-speed parallel execution (`parallel_speeds=True`,
   main process 1.0x + 2 spawned workers for 1.5x & 2.0x) vs serial execution (`parallel_speeds=False`)
   across all 12 snapshots (target: <45 s worst-case!).
2. Strict cross-speed baseline pickup monotonicity (`base(1.0x) >= base(1.5x) >= base(2.0x)`)
   under the fixed union target pool (`use_union_target_pool=True`, anchored to the 2.0x
   threatened set), eliminating the legacy Camp 08:30 PST `22 -> 23` perimeter-expansion artifact.
3. Exact deterministic equivalence between parallel and serial classifications and metrics.

Output:
- results/part6_parallel_envelope.json
"""
from __future__ import annotations

from concurrent.futures import ProcessPoolExecutor
import json
import multiprocessing
import os
import sys
import time
from pathlib import Path

os.environ["OMP_NUM_THREADS"] = "1"
os.environ["OPENBLAS_NUM_THREADS"] = "1"
os.environ["MKL_NUM_THREADS"] = "1"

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
    t0_all = time.perf_counter()
    snaps = _load_all_12_snapshots()

    # Load Sprint 5 legacy baseline times/artifacts for clean before-vs-after audit if present
    legacy_by_id: dict[str, dict] = {}
    p5_path = ROOT / "results" / "part5_robust_envelope.json"
    if p5_path.exists():
        p5 = json.loads(p5_path.read_text(encoding="utf-8"))
        for pkt in p5.get("packets", []):
            legacy_by_id[pkt["snapshot_id"]] = pkt

    rows: list[dict] = []
    packets_par: list[dict] = []
    cross_speed_violations: list[dict] = []
    equivalence_mismatches: list[dict] = []

    mp_ctx = multiprocessing.get_context("spawn")
    with ProcessPoolExecutor(max_workers=2, mp_context=mp_ctx) as pool:
        for snap in snaps:
            pkt_par = build_robust_envelope_packet(
                snap,
                F=2, C_van=8, tau_load=600, K=2, max_hold_s=3600, corr_L=1000.0,
                export_top_cert=False,
                probe_road_keywords=HEADLINE_ROADS,
                parallel_speeds=True,
                use_union_target_pool=True,
                executor=pool,
            )
            pkt_ser = build_robust_envelope_packet(
                snap,
                F=2, C_van=8, tau_load=600, K=2, max_hold_s=3600, corr_L=1000.0,
                export_top_cert=False,
                probe_road_keywords=HEADLINE_ROADS,
                parallel_speeds=False,
                use_union_target_pool=True,
            )

            runs_p = pkt_par["three_speed_independent_runs"]
            runs_s = pkt_ser["three_speed_independent_runs"]
            b1, b15, b2 = runs_p["1.0x"]["base_pickups"], runs_p["1.5x"]["base_pickups"], runs_p["2.0x"]["base_pickups"]
            mono_ok = (b1 >= b15 >= b2)
            if not mono_ok:
                cross_speed_violations.append({
                    "snapshot_id": snap.snapshot_id,
                    "base_pickups": {"1.0x": b1, "1.5x": b15, "2.0x": b2},
                })

            # Verify exact deterministic equivalence between parallel and serial runs
            eq_ok = (
                pkt_par["robustness_counts"] == pkt_ser["robustness_counts"]
                and all(
                    runs_p[sp]["base_pickups"] == runs_s[sp]["base_pickups"]
                    and runs_p[sp]["coupled_pickups"] == runs_s[sp]["coupled_pickups"]
                    for sp in ("1.0x", "1.5x", "2.0x")
                )
            )
            if not eq_ok:
                equivalence_mismatches.append({"snapshot_id": snap.snapshot_id})

            w_par = pkt_par["total_3speed_envelope_wall_s"]
            w_ser = pkt_ser["total_3speed_envelope_wall_s"]
            speedup = round(w_ser / w_par, 2) if w_par > 0 else 1.0

            leg = legacy_by_id.get(snap.snapshot_id)
            leg_wall = leg["total_3speed_envelope_wall_s"] if leg else None
            leg_base = (
                {sp: leg["three_speed_independent_runs"][sp]["base_pickups"] for sp in ("1.0x", "1.5x", "2.0x")}
                if leg else None
            )

            rows.append({
                "snapshot_id": snap.snapshot_id,
                "event": snap.event,
                "issue_label": snap.issue_label,
                "human_review_required": snap.human_review_required,
                "union_target_pool_size": pkt_par["params"]["union_target_pool_size"],
                "base_pickups_union": {"1.0x": b1, "1.5x": b15, "2.0x": b2},
                "coupled_pickups_union": {
                    sp: runs_p[sp]["coupled_pickups"] for sp in ("1.0x", "1.5x", "2.0x")
                },
                "cross_speed_base_monotone": mono_ok,
                "parallel_serial_equivalent": eq_ok,
                "serial_wall_s": w_ser,
                "parallel_wall_s": w_par,
                "speedup_vs_serial": speedup,
                "legacy_sprint5_wall_s": leg_wall,
                "legacy_sprint5_base_pickups": leg_base,
                "robustness_counts": pkt_par["robustness_counts"],
            })
            packets_par.append(pkt_par)
            print(
                f"[{snap.snapshot_id}] ser={w_ser:.2f}s -> par={w_par:.2f}s ({speedup:.2f}x) | "
                f"pool={pkt_par['params']['union_target_pool_size']} | base=({b1},{b15},{b2}) mono={mono_ok} eq={eq_ok}",
                flush=True,
            )

    tot_ser = round(sum(r["serial_wall_s"] for r in rows), 2)
    tot_par = round(sum(r["parallel_wall_s"] for r in rows), 2)
    worst_par = max(rows, key=lambda r: r["parallel_wall_s"])
    worst_ser = max(rows, key=lambda r: r["serial_wall_s"])

    out = {
        "schema": "wfg-part6-parallel-envelope-v1",
        "total_script_wall_s": round(time.perf_counter() - t0_all, 2),
        "summary": {
            "n_snapshots": len(rows),
            "total_serial_wall_s": tot_ser,
            "total_parallel_wall_s": tot_par,
            "aggregate_speedup": round(tot_ser / tot_par, 2) if tot_par > 0 else 1.0,
            "worst_case_serial_snapshot": worst_ser["snapshot_id"],
            "worst_case_serial_wall_s": worst_ser["serial_wall_s"],
            "worst_case_parallel_snapshot": worst_par["snapshot_id"],
            "worst_case_parallel_wall_s": worst_par["parallel_wall_s"],
            "all_under_45s_target": all(r["parallel_wall_s"] < 45.0 for r in rows),
            "cross_speed_monotonicity_violations": len(cross_speed_violations),
            "parallel_serial_equivalence_mismatches": len(equivalence_mismatches),
        },
        "cross_speed_violations": cross_speed_violations,
        "equivalence_mismatches": equivalence_mismatches,
        "rows": rows,
        "packets": packets_par,
    }
    out_path = ROOT / "results" / "part6_parallel_envelope.json"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(out, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"Saved {out_path} | agg speedup={out['summary']['aggregate_speedup']}x | worst_par={worst_par['parallel_wall_s']:.2f}s")


if __name__ == "__main__":
    main()
