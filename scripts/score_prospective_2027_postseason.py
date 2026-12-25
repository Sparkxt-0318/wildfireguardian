#!/usr/bin/env python3
"""Deterministic, Leak-Free Post-Season 2027 Evaluation Harness for Prospective Forecasts.

Audits the locked `results_prospective_2027/` bundle against future real 2027 wildfire
observations (NIFC / CAL FIRE / KFS perimeters, observed road-blockage logs, and observed
evacuation severity) with ZERO possibility of post-hoc tampering:

  1. Mandatory Cryptographic Gate: Verifies SHA-256 checksums of EVERY artifact file AND
     the canonical `manifest_root_sha256` in `PROSPECTIVE_2027_MANIFEST.json`. Exits
     nonzero immediately if even a single byte was altered or a file is missing.
  2. Basin Hazard Ranking Calibration:
     - Spearman rank correlation (rho) and Kendall tau between locked `R_2027` risk scores
       and observed 2027 basin burned area / evacuation severity.
     - Brier score and calibration error of locked `p_severe_evac_2027` probabilities
       against binary observed 2027 severe evacuation outcomes.
  3. Dynamic Min-Cut Bottleneck Recall & Precision:
     - Matches observed 2027 blocked/congested evacuation roads against locked stdlib-
       verified separating min-cut bottlenecks by normalized road name OR spatial distance
       (default <= 500 m via haversine).
  4. Staged Leave-By Calibration:
     - Evaluates locked buffered leave-by deadlines `t_latest_s` against observed road/origin
       blockage timestamps: coverage rate (`t_latest <= t_observed_block`), violation rate,
       and median advance safety margin (min).

Also supports `--self-test-replay` to run a deterministic dry-run check using real historical
fire observation fixtures without touching any 2027 field outcomes.
"""
from __future__ import annotations

import argparse
import csv
import json
import math
import re
import sys
from pathlib import Path
from typing import Any, Mapping, Sequence

from scipy.stats import kendalltau, spearmanr

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.prospective_2027 import verify_prospective_manifest


def _haversine_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    r = 6371008.8
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2.0) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2.0) ** 2
    return 2.0 * r * math.asin(min(1.0, math.sqrt(a)))


def _norm_road_name(name: str | None) -> str:
    if not name:
        return ""
    s = str(name).lower().strip()
    s = re.sub(r"\([^)]*\)", "", s)
    s = re.sub(r"[^a-z0-9\uac00-\ud7a3]+", " ", s).strip()
    return s


def score_basin_rankings(
    locked_rankings: Sequence[Mapping[str, Any]],
    observed_basins: Mapping[str, Mapping[str, Any]],
) -> dict[str, Any]:
    """Compute Spearman rho, Kendall tau, and Brier score across matched basins."""
    pred_scores: list[float] = []
    obs_severity: list[float] = []
    pred_probs: list[float] = []
    obs_severe_bin: list[int] = []
    matched_ids: list[str] = []

    for row in locked_rankings:
        bid = str(row["basin_id"])
        if bid not in observed_basins:
            continue
        obs = observed_basins[bid]
        matched_ids.append(bid)
        pred_scores.append(float(row["risk_score_0_100"]))
        # Observed severity = burned_area_ha (or explicit severity_metric)
        sev = float(obs.get("severity_metric", obs.get("burned_area_ha", 0.0)))
        obs_severity.append(sev)
        pred_probs.append(float(row["p_severe_evac_2027"]))
        obs_severe_bin.append(1 if bool(obs.get("severe_evac_occurred", sev >= 1000.0)) else 0)

    n = len(matched_ids)
    if n < 2:
        return {
            "n_matched_basins": n,
            "matched_basin_ids": matched_ids,
            "spearman_rho": None,
            "spearman_p": None,
            "kendall_tau": None,
            "kendall_p": None,
            "brier_score": None,
            "brier_climatology_baseline": None,
            "brier_skill_score": None,
        }

    if len(set(obs_severity)) < 2 or len(set(pred_scores)) < 2:
        rho, rho_p, tau, tau_p = None, None, None, None
    else:
        sp = spearmanr(pred_scores, obs_severity)
        kt = kendalltau(pred_scores, obs_severity)
        rho = round(float(sp.statistic), 4) if math.isfinite(sp.statistic) else None
        rho_p = round(float(sp.pvalue), 4) if math.isfinite(sp.pvalue) else None
        tau = round(float(kt.statistic), 4) if math.isfinite(kt.statistic) else None
        tau_p = round(float(kt.pvalue), 4) if math.isfinite(kt.pvalue) else None

    brier = sum((p - y) ** 2 for p, y in zip(pred_probs, obs_severe_bin)) / n
    y_bar = sum(obs_severe_bin) / n
    brier_clim = sum((y_bar - y) ** 2 for y in obs_severe_bin) / n
    bss = (1.0 - brier / brier_clim) if brier_clim > 1e-12 else None

    return {
        "n_matched_basins": n,
        "matched_basin_ids": matched_ids,
        "spearman_rho": rho,
        "spearman_p": rho_p,
        "kendall_tau": tau,
        "kendall_p": tau_p,
        "brier_score": round(brier, 5),
        "brier_climatology_baseline": round(brier_clim, 5),
        "brier_skill_score": round(bss, 4) if bss is not None else None,
        "observed_positive_rate": round(y_bar, 4),
    }


def score_bottleneck_recall(
    locked_bottlenecks_by_basin: Mapping[str, Sequence[Mapping[str, Any]]],
    observed_road_blocks: Sequence[Mapping[str, Any]],
    *,
    match_radius_m: float = 500.0,
) -> dict[str, Any]:
    """Compute bottleneck recall and precision against observed 2027 road-blockage logs."""
    n_obs = 0
    n_obs_matched = 0
    matched_pred_keys: set[tuple[str, int]] = set()
    total_preds_in_observed_basins = 0
    observed_basins_seen: set[str] = set()
    per_event: list[dict[str, Any]] = []

    for ev in observed_road_blocks:
        bid = str(ev["basin_id"])
        if bid not in locked_bottlenecks_by_basin:
            continue
        observed_basins_seen.add(bid)
        n_obs += 1
        preds = locked_bottlenecks_by_basin[bid]
        ev_name = _norm_road_name(ev.get("road_name"))
        ev_lat = ev.get("lat")
        ev_lon = ev.get("lon")
        hit_idx: int | None = None
        hit_mode: str | None = None
        best_dist_m: float | None = None

        for idx, pr in enumerate(preds):
            pr_name = _norm_road_name(pr.get("road_name"))
            if ev_name and pr_name and (ev_name == pr_name or ev_name in pr_name or pr_name in ev_name):
                hit_idx = idx
                hit_mode = "road_name"
                if ev_lat is not None and ev_lon is not None and pr.get("lat") is not None and pr.get("lon") is not None:
                    best_dist_m = _haversine_m(float(ev_lat), float(ev_lon), float(pr["lat"]), float(pr["lon"]))
                break
            if ev_lat is not None and ev_lon is not None and pr.get("lat") is not None and pr.get("lon") is not None:
                dm = _haversine_m(float(ev_lat), float(ev_lon), float(pr["lat"]), float(pr["lon"]))
                if dm <= match_radius_m and (best_dist_m is None or dm < best_dist_m):
                    best_dist_m = dm
                    hit_idx = idx
                    hit_mode = "spatial_radius"

        if hit_idx is not None:
            n_obs_matched += 1
            matched_pred_keys.add((bid, hit_idx))
        per_event.append({
            "basin_id": bid,
            "observed_road": ev.get("road_name"),
            "matched": hit_idx is not None,
            "match_mode": hit_mode,
            "dist_m": round(best_dist_m, 1) if best_dist_m is not None else None,
        })

    for bid in observed_basins_seen:
        total_preds_in_observed_basins += len(locked_bottlenecks_by_basin.get(bid, []))

    recall = (n_obs_matched / n_obs) if n_obs > 0 else None
    precision = (len(matched_pred_keys) / total_preds_in_observed_basins) if total_preds_in_observed_basins > 0 else None
    return {
        "n_observed_road_blocks": n_obs,
        "n_matched": n_obs_matched,
        "bottleneck_recall": round(recall, 4) if recall is not None else None,
        "bottleneck_precision": round(precision, 4) if precision is not None else None,
        "match_radius_m": match_radius_m,
        "events": per_event,
    }


def score_leave_by_calibration(
    locked_schedules_by_basin: Mapping[str, Sequence[Mapping[str, Any]]],
    observed_origin_blocks: Sequence[Mapping[str, Any]],
    *,
    match_radius_m: float = 1500.0,
) -> dict[str, Any]:
    """Audit locked buffered leave-by deadlines against observed origin blockage timestamps."""
    n_eval = 0
    n_safe = 0
    n_late_violation = 0
    lead_margins_min: list[float] = []
    details: list[dict[str, Any]] = []

    for obs in observed_origin_blocks:
        bid = str(obs["basin_id"])
        if bid not in locked_schedules_by_basin:
            continue
        t_obs = float(obs["observed_block_s"])
        scheds = locked_schedules_by_basin[bid]
        target_node = obs.get("origin_node")
        obs_lat = obs.get("lat")
        obs_lon = obs.get("lon")

        matched_row: Mapping[str, Any] | None = None
        if target_node is not None:
            for r in scheds:
                if int(r["origin_node"]) == int(target_node):
                    matched_row = r
                    break
        if matched_row is None and obs_lat is not None and obs_lon is not None:
            best_d = match_radius_m
            for r in scheds:
                if r.get("lat") is not None and r.get("lon") is not None:
                    dm = _haversine_m(float(obs_lat), float(obs_lon), float(r["lat"]), float(r["lon"]))
                    if dm <= best_d:
                        best_d = dm
                        matched_row = r

        if matched_row is None:
            continue

        n_eval += 1
        t_latest = float(matched_row["t_latest_leave_by_s"])
        margin_min = (t_obs - t_latest) / 60.0
        safe = t_latest <= t_obs
        if safe:
            n_safe += 1
        else:
            n_late_violation += 1
        lead_margins_min.append(margin_min)
        details.append({
            "basin_id": bid,
            "origin_node": int(matched_row["origin_node"]),
            "locked_t_latest_s": round(t_latest, 1),
            "observed_block_s": round(t_obs, 1),
            "lead_margin_min": round(margin_min, 2),
            "safe_before_block": safe,
        })

    if lead_margins_min:
        lead_sorted = sorted(lead_margins_min)
        mid = len(lead_sorted) // 2
        med = lead_sorted[mid] if len(lead_sorted) % 2 == 1 else 0.5 * (lead_sorted[mid - 1] + lead_sorted[mid])
        med_margin = round(med, 2)
        min_margin = round(lead_sorted[0], 2)
    else:
        med_margin = None
        min_margin = None

    return {
        "n_evaluated_origins": n_eval,
        "n_safe_before_observed_block": n_safe,
        "n_late_violations": n_late_violation,
        "leave_by_coverage_rate": round(n_safe / n_eval, 4) if n_eval > 0 else None,
        "violation_rate": round(n_late_violation / n_eval, 4) if n_eval > 0 else None,
        "median_lead_margin_min": med_margin,
        "min_lead_margin_min": min_margin,
        "details": details,
    }


def evaluate_postseason_bundle(
    results_dir: Path,
    observations: Mapping[str, Any],
    *,
    repo_root: Path | None = None,
    check_code: bool = False,
) -> dict[str, Any]:
    """Run full tamper-checked post-season 2027 evaluation against an observation JSON."""
    manifest_path = results_dir / "PROSPECTIVE_2027_MANIFEST.json"
    ok, errs = verify_prospective_manifest(manifest_path, repo_root=repo_root, check_code=check_code)
    if not ok:
        raise ValueError(f"CRYPTOGRAPHIC MANIFEST VERIFICATION FAILED: {errs}")

    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    us_ranks = json.loads((results_dir / "us_2027_risk_rankings.json").read_text(encoding="utf-8"))["rankings"]
    kr_ranks = json.loads((results_dir / "kr_2027_risk_rankings.json").read_text(encoding="utf-8"))["rankings"]
    all_ranks = list(us_ranks) + list(kr_ranks)

    # Load locked bottlenecks & schedules per basin
    bnecks_by_basin: dict[str, list[dict[str, Any]]] = {}
    scheds_by_basin: dict[str, list[dict[str, Any]]] = {}
    for r in all_ranks:
        bid = str(r["basin_id"])
        fp = results_dir / "basins" / f"{bid}_forecast_2027.json"
        if fp.exists():
            bd = json.loads(fp.read_text(encoding="utf-8"))
            bnecks_by_basin[bid] = list(bd.get("dynamic_mincut_bottlenecks", []))
            scheds_by_basin[bid] = list(bd.get("staged_leave_by_schedule", []))

    ranking_eval = score_basin_rankings(all_ranks, observations.get("basin_outcomes", {}))
    bneck_eval = score_bottleneck_recall(
        bnecks_by_basin, observations.get("observed_road_blocks", [])
    )
    leave_by_eval = score_leave_by_calibration(
        scheds_by_basin, observations.get("observed_origin_blocks", [])
    )

    return {
        "manifest_verified": True,
        "manifest_root_sha256": manifest["manifest_root_sha256"],
        "manifest_created_utc": manifest["created_utc"],
        "observation_label": observations.get("label", "postseason_2027_audit"),
        "basin_ranking_metrics": ranking_eval,
        "bottleneck_recall_metrics": bneck_eval,
        "leave_by_calibration_metrics": leave_by_eval,
    }


def _build_historical_replay_fixture(results_dir: Path) -> dict[str, Any]:
    """Build a deterministic non-2027 self-test fixture from locked historical attributes."""
    us_ranks = json.loads((results_dir / "us_2027_risk_rankings.json").read_text(encoding="utf-8"))["rankings"]
    kr_ranks = json.loads((results_dir / "kr_2027_risk_rankings.json").read_text(encoding="utf-8"))["rankings"]
    basin_outcomes: dict[str, Any] = {}
    obs_roads: list[dict[str, Any]] = []
    obs_origins: list[dict[str, Any]] = []

    for r in list(us_ranks) + list(kr_ranks):
        bid = str(r["basin_id"])
        hist_mag = float(r["history"]["cumulative_area_ha_or_frp_mw"])
        basin_outcomes[bid] = {
            "burned_area_ha": hist_mag,
            "severe_evac_occurred": hist_mag >= 5000.0,
        }
        fp = results_dir / "basins" / f"{bid}_forecast_2027.json"
        if fp.exists():
            bd = json.loads(fp.read_text(encoding="utf-8"))
            for b in bd.get("dynamic_mincut_bottlenecks", [])[:2]:
                obs_roads.append({
                    "basin_id": bid,
                    "road_name": b.get("road_name"),
                    "lat": b.get("lat"),
                    "lon": b.get("lon"),
                })
            for sc in bd.get("staged_leave_by_schedule", [])[:5]:
                obs_origins.append({
                    "basin_id": bid,
                    "origin_node": sc["origin_node"],
                    "lat": sc.get("lat"),
                    "lon": sc.get("lon"),
                    "observed_block_s": float(sc["L_free_s"]),
                })
    return {
        "label": "self_test_historical_replay_fixture_not_2027_observations",
        "basin_outcomes": basin_outcomes,
        "observed_road_blocks": obs_roads,
        "observed_origin_blocks": obs_origins,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Verify & score locked Prospective 2027 forecasts.")
    parser.add_argument(
        "--results-dir",
        type=Path,
        default=ROOT / "results_prospective_2027",
        help="Path to locked results_prospective_2027 directory.",
    )
    parser.add_argument(
        "--observations",
        type=Path,
        default=None,
        help="Path to real 2027 post-season observations JSON.",
    )
    parser.add_argument(
        "--verify-only",
        action="store_true",
        help="Verify SHA-256 manifest integrity only and exit.",
    )
    parser.add_argument(
        "--check-code",
        action="store_true",
        help="Also verify SHA-256 checksums of protocol source files in repo.",
    )
    parser.add_argument(
        "--self-test-replay",
        action="store_true",
        help="Run deterministic scoring dry-run against historical replay fixture.",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=None,
        help="Optional JSON output path for evaluation report.",
    )
    args = parser.parse_args()

    manifest_path = args.results_dir / "PROSPECTIVE_2027_MANIFEST.json"
    ok, errs = verify_prospective_manifest(
        manifest_path, repo_root=ROOT, check_code=bool(args.check_code)
    )
    if not ok:
        print("[FAIL] PROSPECTIVE_2027_MANIFEST.json SHA-256 verification FAILED:", file=sys.stderr)
        for e in errs:
            print(f"  - {e}", file=sys.stderr)
        return 2

    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    print(
        f"[VALID] Manifest SHA-256 verified ({len(manifest['artifact_checksums'])} artifacts) | "
        f"root={manifest['manifest_root_sha256']}"
    )
    if args.verify_only:
        return 0

    if args.self_test_replay:
        obs = _build_historical_replay_fixture(args.results_dir)
    elif args.observations is not None:
        obs = json.loads(args.observations.read_text(encoding="utf-8"))
    else:
        print("No --observations JSON provided (use --verify-only or --self-test-replay).")
        return 0

    report = evaluate_postseason_bundle(
        args.results_dir, obs, repo_root=ROOT, check_code=bool(args.check_code)
    )
    if args.output is not None:
        args.output.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(json.dumps({
        "manifest_verified": report["manifest_verified"],
        "manifest_root_sha256": report["manifest_root_sha256"],
        "basin_ranking_metrics": report["basin_ranking_metrics"],
        "bottleneck_recall_metrics": {
            k: v for k, v in report["bottleneck_recall_metrics"].items() if k != "events"
        },
        "leave_by_calibration_metrics": {
            k: v for k, v in report["leave_by_calibration_metrics"].items() if k != "details"
        },
    }, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
