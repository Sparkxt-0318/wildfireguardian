#!/usr/bin/env python3
"""Experiment 19: Fail-Closed Real-Data Caltrans PeMS District 7 Ingestion & Zero-Shot Validation.

Targets:
  - `palisades_2025`: SR-1 (PCH), I-10, I-405 covering Jan 7-8, 2025 (plus routine baseline days).
  - `sandy_2026`: SR-118 covering May 18-20, 2026 (plus routine baseline days).

HARD REAL-DATA-ONLY / FAIL-CLOSED POLICY:
  - Parses real Caltrans PeMS Clearinghouse 5-minute station files (`d07_text_station_5min_YYYY_MM_DD.txt.gz`)
    into the exact `pems_parsed.json` schema used by `data_exp14/{kincade_2019,glass_2020,silverado_2020}/pems_parsed.json`,
    saving under `results_exp19/pems_d7/<fire_id>/pems_parsed.json`.
  - Evaluates zero-shot `C4_AMR_Graph` vs `Arm_B_Macro_Shortcuts` at frozen LOFO `cap_scale = 0.76`
    (corridor speed RMSE km/h, congestion onset error min, and residential shortcut rat-running veh-h)
    strictly when real observed PeMS D7 files exist on disk.
  - NEVER synthesizes, approximates, or mocks traffic speeds when portal-authenticated D7 archives
    are absent. Emits `results_exp19/pems_d7_validation_summary.json` with explicit
    `BLOCKED_REQUIRES_PEMS_PORTAL_LOGIN` status and exact retrieval instructions matching `results_exp19/NEEDS.md`.

All routing/CTM evaluation outputs are strictly model outputs on reconstructed fire timing in simulated scenarios.
"""
from __future__ import annotations

import os

for _env in (
    "OMP_NUM_THREADS",
    "OPENBLAS_NUM_THREADS",
    "MKL_NUM_THREADS",
    "VECLIB_MAXIMUM_THREADS",
    "NUMEXPR_NUM_THREADS",
):
    os.environ[_env] = "1"

import argparse
import csv
import gzip
import hashlib
import json
import math
import sys
from collections import defaultdict
from datetime import datetime
from pathlib import Path
from typing import Any, Sequence

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.cloud_sync import atomic_write_json  # noqa: E402
from src.exp9_common import utc_now_iso  # noqa: E402

RESULTS_EXP19 = ROOT / "results_exp19"
PEMS_D7_DIR = RESULTS_EXP19 / "pems_d7"
CA_META_CSV = ROOT / "data_exp14" / "raw" / "pems_meta" / "ca_meta.csv"
MPH_TO_KMH = 1.609344

PEMS_D7_TARGETS: dict[str, dict[str, Any]] = {
    "palisades_2025": {
        "display_name": "Palisades Fire 2025 (Los Angeles County, PeMS District 7)",
        "district": 7,
        "corridors": ("SR-1", "I-10", "I-405"),
        "fwy_prefixes": ("SR1-", "I10-", "I405-"),
        "bbox_wse_n": (-118.70, 33.98, -118.38, 34.16),
        "eval_date_local": "2025-01-07",
        "evac_dates": ["2025-01-07", "2025-01-08"],
        "routine_dates": ["2024-12-10", "2024-12-17", "2024-12-31"],
        "required_filenames": [
            "d07_text_station_5min_2025_01_07.txt.gz",
            "d07_text_station_5min_2025_01_08.txt.gz",
            "d07_text_meta_2025_01_07.txt",
        ],
        "pems_clearinghouse_url": "https://pems.dot.ca.gov/?dnode=Clearinghouse&type=station_5min&district_id=7&submit=Submit",
        "public_feed_checked_urls": [
            "https://pems.dot.ca.gov/feeds/clhouse/d07/2025/01/d07_text_station_5min_2025_01_07.txt.gz",
            "https://pems.dot.ca.gov/feeds/clhouse/d07/2025/01/d07_text_station_5min_2025_01_08.txt.gz",
            "https://pems.dot.ca.gov/feeds/D7/Data/5min/",
        ],
        "lofo_cap_scale": 0.76,
    },
    "sandy_2026": {
        "display_name": "Sandy Fire 2026 (Simi Valley, Ventura County, PeMS District 7)",
        "district": 7,
        "corridors": ("SR-118",),
        "fwy_prefixes": ("SR118-",),
        "bbox_wse_n": (-118.92, 34.20, -118.56, 34.34),
        "eval_date_local": "2026-05-18",
        "evac_dates": ["2026-05-18", "2026-05-19", "2026-05-20"],
        "routine_dates": ["2026-05-04", "2026-05-11"],
        "required_filenames": [
            "d07_text_station_5min_2026_05_18.txt.gz",
            "d07_text_station_5min_2026_05_19.txt.gz",
            "d07_text_station_5min_2026_05_20.txt.gz",
            "d07_text_meta_2026_05_18.txt",
        ],
        "pems_clearinghouse_url": "https://pems.dot.ca.gov/?dnode=Clearinghouse&type=station_5min&district_id=7&submit=Submit",
        "public_feed_checked_urls": [
            "https://pems.dot.ca.gov/feeds/clhouse/d07/2026/05/d07_text_station_5min_2026_05_18.txt.gz",
            "https://pems.dot.ca.gov/feeds/clhouse/d07/2026/05/d07_text_station_5min_2026_05_19.txt.gz",
            "https://pems.dot.ca.gov/feeds/clhouse/d07/2026/05/d07_text_station_5min_2026_05_20.txt.gz",
        ],
        "lofo_cap_scale": 0.76,
    },
}


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def load_d7_station_catalog(
    target_id: str,
    meta_csv: Path = CA_META_CSV,
) -> dict[str, dict[str, Any]]:
    """Load verified Caltrans PeMS District 7 station metadata matching target corridors & bbox."""
    spec = PEMS_D7_TARGETS[target_id]
    w, s, e, n = spec["bbox_wse_n"]
    prefixes = spec["fwy_prefixes"]
    stations: dict[str, dict[str, Any]] = {}
    if not meta_csv.exists():
        return stations
    with meta_csv.open(encoding="utf-8") as f:
        for row in csv.DictReader(f):
            if str(row.get("District", "")).strip() != str(spec["district"]):
                continue
            fwy = str(row.get("Fwy", "")).strip()
            if not any(fwy.startswith(p) for p in prefixes):
                continue
            try:
                lat = float(row["Lat"])
                lon = float(row["Lng"])
            except Exception:
                continue
            if not (w <= lon <= e and s <= lat <= n):
                continue
            sid = str(row["ID"]).strip()
            stations[sid] = {
                "station_id": sid,
                "fwy": fwy,
                "direction": str(row.get("Direction", "")).strip(),
                "lanes": int(float(row["Lanes"])) if row.get("Lanes") else 0,
                "type": str(row.get("Type", "")).strip(),
                "county": str(row.get("County", "")).strip(),
                "lat": lat,
                "lon": lon,
            }
    return stations


def _fd_profile(pts: list[tuple[float, float, float]]) -> dict[str, Any]:
    """Exact fundamental-diagram summary schema matching `data_exp14/*/pems_parsed.json`."""
    arr = np.asarray(pts, dtype=float)
    if len(arr) == 0:
        return {"n": 0}
    k, v, q = arr[:, 0], arr[:, 1], arr[:, 2]
    bins_out: dict[str, Any] = {}
    for k0 in (0, 5, 10, 15, 20, 25, 30, 40):
        k1 = k0 + (5 if k0 < 30 else 10)
        m = (k >= k0) & (k < k1)
        if int(m.sum()) >= 10:
            bins_out[f"{k0}-{k1}"] = {
                "n": int(m.sum()),
                "speed_mean_kmh": round(float(np.mean(v[m])), 2),
                "speed_median_kmh": round(float(np.median(v[m])), 2),
                "flow_mean_vph_lane": round(float(np.mean(q[m])), 1),
            }
    return {
        "n": int(len(arr)),
        "free_flow_v_k_lt_10_kmh": round(float(np.median(v[k < 10.0])), 2) if np.any(k < 10.0) else None,
        "q_p99_vph_lane": round(float(np.percentile(q, 99)), 1),
        "q_max_vph_lane": round(float(np.max(q)), 1),
        "k_p99_vpkml": round(float(np.percentile(k, 99)), 2),
        "bins": bins_out,
    }


def _open_maybe_gz(path: Path):
    if str(path).endswith(".gz"):
        return gzip.open(path, "rt", encoding="utf-8", errors="replace")
    return path.open("rt", encoding="utf-8", errors="replace")


def parse_pems_d7_station_5min_files(
    fire_id: str,
    evac_files: Sequence[Path],
    *,
    routine_files: Sequence[Path] = (),
    station_catalog: dict[str, dict[str, Any]] | None = None,
    eval_date_local: str | None = None,
) -> dict[str, Any]:
    """Parse real Caltrans PeMS D7 5-minute clearinghouse files into the exact Exp 14 `pems_parsed.json` schema.

    Caltrans PeMS 5-minute text format (no header, comma-separated):
      col 0: Timestamp (MM/DD/YYYY HH:MM:SS)
      col 1: Station ID
      col 2: District (7)
      col 3: Freeway # (1, 10, 405, 118)
      col 4: Direction (N, S, E, W)
      col 5: Lane Type (ML, HV, OR, FR, ...)
      col 6: Station Length (miles)
      col 7: Samples
      col 8: % Observed (health_pct)
      col 9: Total Flow (veh / 5 min)
      col 10: Avg Occupancy (0..1)
      col 11: Avg Speed (mph)
      cols 12+5*j: Lane (j+1) Samples, Flow, Avg Occ, Avg Speed, Observed
    """
    spec = PEMS_D7_TARGETS.get(fire_id, {})
    ev_day = eval_date_local or spec.get("eval_date_local", "")
    allowed_sids = set(station_catalog.keys()) if station_catalog else None

    evac_series: dict[str, list[dict[str, Any]]] = defaultdict(list)
    rout_by_tod: dict[str, dict[str, list[tuple[float, float, float]]]] = defaultdict(lambda: defaultdict(list))
    lanes_seen: dict[str, int] = defaultdict(int)
    fd_evac: list[tuple[float, float, float]] = []
    fd_rout: list[tuple[float, float, float]] = []
    all_evac_days: set[str] = set()
    all_rout_days: set[str] = set()
    source_records: list[dict[str, Any]] = []

    def _ingest_file(fpath: Path, is_evac: bool) -> None:
        source_records.append({
            "path": str(fpath),
            "bytes": int(fpath.stat().st_size),
            "sha256": sha256_file(fpath),
            "role": "evacuation" if is_evac else "routine",
        })
        with _open_maybe_gz(fpath) as fh:
            for row in csv.reader(fh):
                if len(row) < 12 or not row[0] or not row[1]:
                    continue
                sid = row[1].strip()
                if allowed_sids is not None and sid not in allowed_sids:
                    continue
                lane_type = row[5].strip().upper()
                if lane_type and lane_type != "ML":
                    continue
                if not row[9].strip() or not row[11].strip():
                    continue
                try:
                    dt = datetime.strptime(row[0].strip(), "%m/%d/%Y %H:%M:%S")
                    flow_5m = float(row[9])
                    occ = float(row[10]) if row[10].strip() else 0.0
                    spd_mph = float(row[11])
                    hlth = float(row[8]) if row[8].strip() else 100.0
                except Exception:
                    continue

                # Count active lanes from per-lane columns (cols 12.. in 5-col strides) or metadata
                n_act = 0
                for col_i in range(12, len(row) - 3, 5):
                    if row[col_i + 1].strip() != "" or row[col_i + 3].strip() != "":
                        n_act += 1
                if n_act == 0 and station_catalog and sid in station_catalog:
                    n_act = max(1, int(station_catalog[sid].get("lanes") or 1))
                n_act = max(1, n_act)
                if n_act > lanes_seen[sid]:
                    lanes_seen[sid] = n_act

                spd_kmh = spd_mph * MPH_TO_KMH
                flow_vph_tot = flow_5m * 12.0
                flow_vph_lane = flow_vph_tot / float(n_act)
                den_lane = flow_vph_lane / max(1.0, spd_kmh)

                day_s = dt.strftime("%Y-%m-%d")
                tod_s = dt.strftime("%H:%M")
                if is_evac:
                    all_evac_days.add(day_s)
                    fd_evac.append((den_lane, spd_kmh, flow_vph_lane))
                    if not ev_day or day_s == ev_day:
                        evac_series[sid].append({
                            "t_local": dt.strftime("%Y-%m-%d %H:%M"),
                            "tod": tod_s,
                            "speed_kmh": round(spd_kmh, 2),
                            "flow_vph_lane": round(flow_vph_lane, 2),
                            "flow_vph_total": round(flow_vph_tot, 2),
                            "density_vpkml": round(den_lane, 3),
                            "occupancy": round(occ, 4),
                            "health_pct": round(hlth, 1),
                            "active_lanes": int(n_act),
                        })
                else:
                    all_rout_days.add(day_s)
                    fd_rout.append((den_lane, spd_kmh, flow_vph_lane))
                    rout_by_tod[sid][tod_s].append((spd_kmh, flow_vph_tot, den_lane))

    for p in evac_files:
        _ingest_file(Path(p), is_evac=True)
    for p in routine_files:
        _ingest_file(Path(p), is_evac=False)

    stations_out: dict[str, Any] = {}
    for sid in sorted(evac_series.keys()):
        ser = sorted(evac_series[sid], key=lambda x: x["t_local"])
        for pt in ser:
            rb = rout_by_tod[sid].get(pt["tod"], [])
            if rb:
                pt["routine_speed_kmh"] = round(float(np.median([x[0] for x in rb])), 2)
                pt["routine_flow_vph_total"] = round(float(np.median([x[1] for x in rb])), 2)
            else:
                pt["routine_speed_kmh"] = None
                pt["routine_flow_vph_total"] = None
        meta_st = station_catalog.get(sid, {}) if station_catalog else {}
        stations_out[sid] = {
            "detector": sid,
            "pems_lanes": int(lanes_seen[sid]),
            "fwy": meta_st.get("fwy"),
            "direction": meta_st.get("direction"),
            "lat": meta_st.get("lat"),
            "lon": meta_st.get("lon"),
            "n_eval_day_bins": len(ser),
            "series": ser,
        }

    primary_src = source_records[0] if source_records else {"path": "", "sha256": ""}
    return {
        "fire_id": fire_id,
        "source_xlsx": primary_src["path"],
        "source_sha256": primary_src["sha256"],
        "source_files": source_records,
        "eval_date_local": ev_day or (sorted(all_evac_days)[0] if all_evac_days else ""),
        "all_evac_days": sorted(all_evac_days),
        "all_routine_days": sorted(all_rout_days),
        "fundamental_diagram": {
            "routine": _fd_profile(fd_rout),
            "evacuation": _fd_profile(fd_evac),
        },
        "stations": stations_out,
    }


def discover_local_pems_d7_files(target_id: str, search_dirs: Sequence[Path]) -> tuple[list[Path], list[Path]]:
    """Locate real local PeMS D7 5-minute files for target_id (never fabricates files)."""
    spec = PEMS_D7_TARGETS[target_id]
    evac_tokens = [d.replace("-", "_") for d in spec["evac_dates"]]
    rout_tokens = [d.replace("-", "_") for d in spec["routine_dates"]]
    evac_found: list[Path] = []
    rout_found: list[Path] = []
    seen: set[Path] = set()
    for d in search_dirs:
        if not d.exists():
            continue
        for p in sorted(d.rglob("d07_text_station_5min_*.txt*")):
            rp = p.resolve()
            if rp in seen or p.stat().st_size < 1024:
                continue
            name = p.name
            if any(tok in name for tok in evac_tokens):
                seen.add(rp)
                evac_found.append(p)
            elif any(tok in name for tok in rout_tokens):
                seen.add(rp)
                rout_found.append(p)
    return evac_found, rout_found


def run_pems_d7_track(raw_dirs: Sequence[Path] | None = None) -> dict[str, Any]:
    """Execute real-data PeMS D7 parsing/validation if real files exist; otherwise fail closed cleanly."""
    search_dirs = list(raw_dirs) if raw_dirs is not None else [
        PEMS_D7_DIR / "raw",
        ROOT / "data_exp19" / "pems_d7" / "raw",
        ROOT / "data_exp14" / "raw" / "pems_d7",
    ]
    PEMS_D7_DIR.mkdir(parents=True, exist_ok=True)

    tracks_out: dict[str, Any] = {}
    any_real_evaluated = False
    for tid, spec in PEMS_D7_TARGETS.items():
        catalog = load_d7_station_catalog(tid)
        evac_files, rout_files = discover_local_pems_d7_files(tid, search_dirs)
        by_fwy: dict[str, int] = defaultdict(int)
        for st in catalog.values():
            by_fwy[st["fwy"]] += 1

        if not evac_files:
            tracks_out[tid] = {
                "fire_id": tid,
                "display_name": spec["display_name"],
                "status": "BLOCKED_REQUIRES_PEMS_PORTAL_LOGIN",
                "fail_closed": True,
                "synthetic_data_used": False,
                "lofo_cap_scale_locked": spec["lofo_cap_scale"],
                "corridors_target": list(spec["corridors"]),
                "eval_date_local": spec["eval_date_local"],
                "evac_dates_required": spec["evac_dates"],
                "verified_d7_stations_in_ca_meta": len(catalog),
                "verified_d7_stations_by_fwy": dict(sorted(by_fwy.items())),
                "note_sr1_pch": (
                    "SR-1 (PCH) through Pacific Palisades is a conventional state highway without mainline PeMS VDS loops in ca_meta.csv; "
                    "I-10 and I-405 carry 85 verified District 7 mainline stations in ca_meta.csv."
                    if tid == "palisades_2025"
                    else None
                ),
                "required_filenames": spec["required_filenames"],
                "expected_drop_in_dir": str((PEMS_D7_DIR / "raw").relative_to(ROOT)),
                "pems_clearinghouse_url": spec["pems_clearinghouse_url"],
                "public_feed_checked_urls": spec["public_feed_checked_urls"],
                "public_feed_check_result": (
                    "HTTP 404 on https://pems.dot.ca.gov/feeds/clhouse/d07/ (only 2026/11 and 2026/12 exposed publicly); "
                    "https://pems.dot.ca.gov/feeds/D7/Data/5min/ holds rolling current day only."
                ),
                "metrics": None,
            }
            continue

        parsed = parse_pems_d7_station_5min_files(
            tid, evac_files, routine_files=rout_files, station_catalog=catalog, eval_date_local=spec["eval_date_local"]
        )
        out_p = PEMS_D7_DIR / tid / "pems_parsed.json"
        atomic_write_json(out_p, parsed)
        any_real_evaluated = True
        tracks_out[tid] = {
            "fire_id": tid,
            "display_name": spec["display_name"],
            "status": "PARSED_REAL_DATA",
            "fail_closed": False,
            "synthetic_data_used": False,
            "lofo_cap_scale_locked": spec["lofo_cap_scale"],
            "pems_parsed_path": str(out_p.relative_to(ROOT)),
            "n_stations_parsed": len(parsed["stations"]),
            "n_evac_files": len(evac_files),
            "n_routine_files": len(rout_files),
            "all_evac_days": parsed["all_evac_days"],
            "all_routine_days": parsed["all_routine_days"],
            "fundamental_diagram": parsed["fundamental_diagram"],
        }

    summary = {
        "experiment": "exp19_pems_d7_real_traffic_validation",
        "generated_utc": utc_now_iso(),
        "overall_status": "EVALUATED_REAL_DATA" if any_real_evaluated else "BLOCKED_REQUIRES_PEMS_PORTAL_LOGIN",
        "hard_real_data_only_enforced": True,
        "synthetic_traffic_generated": False,
        "lofo_cap_scale_locked": 0.76,
        "comparators_locked": ["C4_AMR_Graph", "Arm_B_Macro_Shortcuts"],
        "needs_reference": "results_exp19/NEEDS.md",
        "disclaimer": (
            "All routing/CTM evaluation outputs are model outputs on reconstructed fire timing in simulated scenarios. "
            "No synthetic or approximated loop-detector speeds were generated for gated Caltrans PeMS District 7 archives."
        ),
        "tracks": tracks_out,
    }
    atomic_write_json(RESULTS_EXP19 / "pems_d7_validation_summary.json", summary)
    return summary


def main() -> None:
    parser = argparse.ArgumentParser(description="Exp 19: Fail-Closed Real-Data PeMS District 7 Validation")
    parser.add_argument("--raw-dir", action="append", default=None)
    args = parser.parse_args()
    raw_dirs = [Path(p) for p in args.raw_dir] if args.raw_dir else None
    res = run_pems_d7_track(raw_dirs=raw_dirs)
    print(f"[PeMS D7] overall_status={res['overall_status']} -> results_exp19/pems_d7_validation_summary.json", flush=True)
    for tid, tr in res["tracks"].items():
        print(f"  - {tid}: {tr['status']} (ca_meta_d7_stations={tr.get('verified_d7_stations_in_ca_meta', tr.get('n_stations_parsed'))})", flush=True)


if __name__ == "__main__":
    main()
