#!/usr/bin/env python3
"""Deterministic, Leak-Free Post-Season 2027 Evaluation Harness for Prospective Forecasts.

Audits the locked `results_prospective_2027/` bundle against future real 2027 wildfire
observations (NIFC / CAL FIRE / KFS perimeters, observed road-blockage logs, and observed
evacuation severity) with ZERO possibility of post-hoc tampering:

  1. Mandatory Cryptographic Gate: Verifies SHA-256 checksums and exact byte lengths of
     EVERY artifact file, protocol code file (enabled by default), unlisted-file guard,
     and the canonical `manifest_root_digest` (SHA-256 over the full manifest payload) in
     `PROSPECTIVE_2027_MANIFEST.json`, plus optional `--expected-root-sha256` pinning.
     Exits nonzero immediately if even a single byte or metadata field was altered.
  2. Basin Hazard Ranking Calibration:
     - Spearman rank correlation (rho) and Kendall tau between locked `R_2027` risk scores
       and observed 2027 basin burned area / evacuation severity.
     - Brier score (computed for n >= 1) and calibration skill of locked
       `p_severe_evac_2027` probabilities against strict boolean severe-evacuation labels.
  3. Dynamic Min-Cut Bottleneck Recall & Precision:
     - Prioritizes exact spatial matching (<= 500 m via haversine) over named matching.
     - Rejects generic road-type stop-tokens (`road`, `highway`, `unnamed`, `로`, `길`) and
       unbounded substring matching; enforces a <= 2,000 m spatial guard on named matches
       whenever coordinates are present, and counts unmatched basins in recall denominators.
  4. Staged Leave-By Calibration:
     - Evaluates locked buffered leave-by deadlines `t_latest_leave_by_s` against finite,
       non-negative observed blockage timestamps and reports unmatched basins/origins
       explicitly without silent drops.

Also supports `--self-test-replay` to run a deterministic dry-run check using real historical
fire observation fixtures without touching any 2027 field outcomes.
"""
from __future__ import annotations

import argparse
from datetime import datetime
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

GENERIC_ROAD_TOKENS: frozenset[str] = frozenset({
    "road", "rd", "highway", "hwy", "street", "st", "avenue", "ave",
    "boulevard", "blvd", "drive", "dr", "lane", "ln", "way", "route",
    "rte", "parkway", "pkwy", "freeway", "fwy", "expressway", "expwy",
    "corridor", "loop", "trail", "trl", "place", "pl", "court", "ct",
    "circle", "cir", "terrace", "ter", "unnamed", "unknown",
    "north", "south", "east", "west", "n", "s", "e", "w",
    "로", "길", "대로", "고속도로", "국도", "지방도", "도로",
})

ROAD_TYPE_SUFFIXES: frozenset[str] = frozenset({
    "road", "rd", "highway", "hwy", "street", "st", "avenue", "ave",
    "boulevard", "blvd", "drive", "dr", "lane", "ln", "way", "route",
    "rte", "parkway", "pkwy", "freeway", "fwy", "expressway", "expwy",
    "corridor", "loop", "trail", "trl", "place", "pl", "court", "ct",
    "circle", "cir", "terrace", "ter",
})

_ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def _reject_nonfinite_json_constant(token: str) -> Any:
    raise ValueError(f"Non-finite JSON constant not allowed: {token}")


def _require_finite_nonneg_float(val: Any, field_name: str) -> float:
    if val is None or isinstance(val, bool):
        raise ValueError(f"Invalid {field_name}: expected finite non-negative number, got {val!r}")
    try:
        fval = float(val)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"Invalid {field_name}: expected finite non-negative number, got {val!r}") from exc
    if not math.isfinite(fval) or fval < 0.0:
        raise ValueError(f"Invalid {field_name}: must be finite and >= 0, got {val!r}")
    return fval


def _validate_optional_lat_lon(lat: Any, lon: Any, ctx: str) -> tuple[float | None, float | None]:
    if lat is None and lon is None:
        return None, None
    if lat is None or lon is None:
        raise ValueError(f"Incomplete coordinates for {ctx}: lat={lat!r}, lon={lon!r}")
    if isinstance(lat, bool) or isinstance(lon, bool):
        raise ValueError(f"Boolean coordinates not allowed for {ctx}: lat={lat!r}, lon={lon!r}")
    try:
        fla = float(lat)
        flo = float(lon)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"Non-numeric coordinates for {ctx}: lat={lat!r}, lon={lon!r}") from exc
    if not (math.isfinite(fla) and math.isfinite(flo)):
        raise ValueError(f"Non-finite coordinates for {ctx}: lat={lat!r}, lon={lon!r}")
    if not (-90.0 <= fla <= 90.0 and -180.0 <= flo <= 180.0):
        raise ValueError(f"Out-of-range WGS84 coordinates for {ctx}: lat={fla}, lon={flo}")
    return fla, flo


def _validate_observation_date(obs_date: Any, *, allow_pre_2027: bool) -> str | None:
    if obs_date is None:
        return None
    if not isinstance(obs_date, str) or not _ISO_DATE_RE.match(obs_date.strip()):
        raise ValueError(f"Invalid observation_date (must be ISO YYYY-MM-DD): {obs_date!r}")
    s = obs_date.strip()
    try:
        dt = datetime.strptime(s, "%Y-%m-%d")
    except ValueError as exc:
        raise ValueError(f"Invalid calendar observation_date: {obs_date!r}") from exc
    if not allow_pre_2027 and dt.year < 2027:
        raise ValueError(
            f"Pre-2027 observation_date {s!r} rejected for prospective 2027 scoring "
            f"(pass --self-test-replay for historical dry-runs)"
        )
    return s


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


def _road_names_match(obs_name: str | None, pred_name: str | None) -> bool:
    """Strict road-name matching forbidding unbounded substring hits and generic stop-tokens."""
    ev_norm = _norm_road_name(obs_name)
    pr_norm = _norm_road_name(pred_name)
    if not ev_norm or not pr_norm:
        return False
    if ev_norm in GENERIC_ROAD_TOKENS or pr_norm in GENERIC_ROAD_TOKENS:
        return False

    # Unnamed road identifiers never match on generic prefix "unnamed"; require exact full ID
    if ev_norm.startswith("unnamed") or pr_norm.startswith("unnamed"):
        return ev_norm == pr_norm and ev_norm != "unnamed"

    if ev_norm == pr_norm:
        return True

    ev_core = [t for t in ev_norm.split() if t not in ROAD_TYPE_SUFFIXES]
    pr_core = [t for t in pr_norm.split() if t not in ROAD_TYPE_SUFFIXES]
    if not ev_core or not pr_core:
        return False
    if all(t in GENERIC_ROAD_TOKENS for t in ev_core):
        return False
    return ev_core == pr_core


def score_basin_rankings(
    locked_rankings: Sequence[Mapping[str, Any]],
    observed_basins: Mapping[str, Mapping[str, Any]],
) -> dict[str, Any]:
    """Compute Spearman rho, Kendall tau, and Brier score across matched basins with strict validation."""
    if not isinstance(observed_basins, Mapping):
        raise ValueError("observed_basins must be a mapping of basin_id -> outcome dict")

    # Validate every supplied basin outcome at the boundary before scoring
    validated_obs: dict[str, tuple[float, int]] = {}
    for bid_raw, obs in observed_basins.items():
        bid = str(bid_raw)
        if not isinstance(obs, Mapping):
            raise ValueError(f"Invalid outcome record for basin {bid}: expected mapping, got {type(obs).__name__}")
        if "severity_metric" in obs:
            sev = _require_finite_nonneg_float(obs["severity_metric"], f"basin_outcomes[{bid}].severity_metric")
        elif "burned_area_ha" in obs:
            sev = _require_finite_nonneg_float(obs["burned_area_ha"], f"basin_outcomes[{bid}].burned_area_ha")
        else:
            raise ValueError(f"Missing burned_area_ha/severity_metric for basin {bid}")

        if "severe_evac_occurred" in obs:
            raw_flag = obs["severe_evac_occurred"]
            if not isinstance(raw_flag, bool):
                raise ValueError(
                    f"Invalid basin_outcomes[{bid}].severe_evac_occurred: expected JSON boolean, got {raw_flag!r}"
                )
            sev_bin = 1 if raw_flag else 0
        else:
            sev_bin = 1 if sev >= 1000.0 else 0
        validated_obs[bid] = (sev, sev_bin)

    locked_ids = {str(r["basin_id"]) for r in locked_rankings}
    unmatched_basin_ids = sorted(bid for bid in validated_obs if bid not in locked_ids)

    pred_scores: list[float] = []
    obs_severity: list[float] = []
    pred_probs: list[float] = []
    obs_severe_bin: list[int] = []
    matched_ids: list[str] = []

    for row in locked_rankings:
        bid = str(row["basin_id"])
        if bid not in validated_obs:
            continue
        sev, sev_bin = validated_obs[bid]
        matched_ids.append(bid)
        pred_scores.append(float(row["risk_score_0_100"]))
        obs_severity.append(sev)
        pred_probs.append(float(row["p_severe_evac_2027"]))
        obs_severe_bin.append(sev_bin)

    n = len(matched_ids)
    if n == 0:
        return {
            "n_matched_basins": 0,
            "matched_basin_ids": [],
            "n_unmatched_basins": len(unmatched_basin_ids),
            "unmatched_basin_ids": unmatched_basin_ids,
            "spearman_rho": None,
            "spearman_p": None,
            "kendall_tau": None,
            "kendall_p": None,
            "brier_score": None,
            "brier_climatology_baseline": None,
            "brier_skill_score": None,
            "observed_positive_rate": None,
        }

    brier = sum((p - y) ** 2 for p, y in zip(pred_probs, obs_severe_bin)) / n
    y_bar = sum(obs_severe_bin) / n
    brier_clim = sum((y_bar - y) ** 2 for y in obs_severe_bin) / n if n >= 2 else None
    bss = (1.0 - brier / brier_clim) if (brier_clim is not None and brier_clim > 1e-12) else None

    if n < 2 or len(set(obs_severity)) < 2 or len(set(pred_scores)) < 2:
        rho, rho_p, tau, tau_p = None, None, None, None
    else:
        sp = spearmanr(pred_scores, obs_severity)
        kt = kendalltau(pred_scores, obs_severity)
        rho = round(float(sp.statistic), 4) if math.isfinite(sp.statistic) else None
        rho_p = round(float(sp.pvalue), 4) if math.isfinite(sp.pvalue) else None
        tau = round(float(kt.statistic), 4) if math.isfinite(kt.statistic) else None
        tau_p = round(float(kt.pvalue), 4) if math.isfinite(kt.pvalue) else None

    return {
        "n_matched_basins": n,
        "matched_basin_ids": matched_ids,
        "n_unmatched_basins": len(unmatched_basin_ids),
        "unmatched_basin_ids": unmatched_basin_ids,
        "spearman_rho": rho,
        "spearman_p": rho_p,
        "kendall_tau": tau,
        "kendall_p": tau_p,
        "brier_score": round(brier, 5),
        "brier_climatology_baseline": round(brier_clim, 5) if brier_clim is not None else None,
        "brier_skill_score": round(bss, 4) if bss is not None else None,
        "observed_positive_rate": round(y_bar, 4),
    }


def score_bottleneck_recall(
    locked_bottlenecks_by_basin: Mapping[str, Sequence[Mapping[str, Any]]],
    observed_road_blocks: Sequence[Mapping[str, Any]],
    *,
    match_radius_m: float = 500.0,
    name_match_max_dist_m: float = 2000.0,
) -> dict[str, Any]:
    """Compute bottleneck recall and precision with spatial priority, name guards, and zero silent drops."""
    n_obs = 0
    n_obs_matched = 0
    n_unmatched_basins = 0
    unmatched_basin_ids_set: set[str] = set()
    matched_pred_keys: set[tuple[str, int]] = set()
    observed_basins_seen: set[str] = set()
    per_event: list[dict[str, Any]] = []

    for ev_i, ev in enumerate(observed_road_blocks):
        if not isinstance(ev, Mapping) or "basin_id" not in ev:
            raise ValueError(f"Malformed observed_road_blocks[{ev_i}]: missing basin_id")
        bid = str(ev["basin_id"])
        ev_lat, ev_lon = _validate_optional_lat_lon(
            ev.get("lat"), ev.get("lon"), f"observed_road_blocks[{ev_i}] ({bid})"
        )
        n_obs += 1

        if bid not in locked_bottlenecks_by_basin:
            n_unmatched_basins += 1
            unmatched_basin_ids_set.add(bid)
            per_event.append({
                "basin_id": bid,
                "observed_road": ev.get("road_name"),
                "matched": False,
                "match_mode": "unmatched_basin",
                "matched_road": None,
                "dist_m": None,
            })
            continue

        observed_basins_seen.add(bid)
        preds = locked_bottlenecks_by_basin[bid]
        hit_idx: int | None = None
        hit_mode: str | None = None
        best_dist_m: float | None = None

        # Priority 1: Exact spatial match within `match_radius_m` (default 500 m)
        if ev_lat is not None and ev_lon is not None:
            for idx, pr in enumerate(preds):
                if pr.get("lat") is not None and pr.get("lon") is not None:
                    dm = _haversine_m(ev_lat, ev_lon, float(pr["lat"]), float(pr["lon"]))
                    if dm <= match_radius_m and (best_dist_m is None or dm < best_dist_m):
                        best_dist_m = dm
                        hit_idx = idx
                        hit_mode = "spatial_radius"

        # Priority 2: Strict normalized full/core road-name match with <= 2,000 m spatial guard
        if hit_idx is None:
            for idx, pr in enumerate(preds):
                if not _road_names_match(ev.get("road_name"), pr.get("road_name")):
                    continue
                if ev_lat is not None and ev_lon is not None and pr.get("lat") is not None and pr.get("lon") is not None:
                    dm = _haversine_m(ev_lat, ev_lon, float(pr["lat"]), float(pr["lon"]))
                    if dm > name_match_max_dist_m:
                        continue
                    if best_dist_m is None or dm < best_dist_m:
                        best_dist_m = dm
                        hit_idx = idx
                        hit_mode = "road_name"
                else:
                    hit_idx = idx
                    hit_mode = "road_name"
                    best_dist_m = None
                    break

        if hit_idx is not None:
            n_obs_matched += 1
            matched_pred_keys.add((bid, hit_idx))
        per_event.append({
            "basin_id": bid,
            "observed_road": ev.get("road_name"),
            "matched": hit_idx is not None,
            "match_mode": hit_mode,
            "matched_road": preds[hit_idx].get("road_name") if hit_idx is not None else None,
            "dist_m": round(best_dist_m, 1) if best_dist_m is not None else None,
        })

    total_preds_in_observed_basins = sum(
        len(locked_bottlenecks_by_basin.get(bid, [])) for bid in observed_basins_seen
    )
    recall = (n_obs_matched / n_obs) if n_obs > 0 else None
    precision = (len(matched_pred_keys) / total_preds_in_observed_basins) if total_preds_in_observed_basins > 0 else None
    return {
        "n_observed_road_blocks": n_obs,
        "n_matched": n_obs_matched,
        "n_unmatched_basins": n_unmatched_basins,
        "unmatched_basin_ids": sorted(unmatched_basin_ids_set),
        "bottleneck_recall": round(recall, 4) if recall is not None else None,
        "bottleneck_precision": round(precision, 4) if precision is not None else None,
        "match_radius_m": match_radius_m,
        "name_match_max_dist_m": name_match_max_dist_m,
        "events": per_event,
    }


def score_leave_by_calibration(
    locked_schedules_by_basin: Mapping[str, Sequence[Mapping[str, Any]]],
    observed_origin_blocks: Sequence[Mapping[str, Any]],
    *,
    match_radius_m: float = 1500.0,
) -> dict[str, Any]:
    """Audit locked buffered leave-by deadlines against observed origin blockage timestamps."""
    n_total_obs = 0
    n_eval = 0
    n_safe = 0
    n_late_violation = 0
    n_unmatched_basins = 0
    n_unmatched_origins = 0
    unmatched_basin_ids_set: set[str] = set()
    lead_margins_min: list[float] = []
    details: list[dict[str, Any]] = []
    unmatched_events: list[dict[str, Any]] = []

    for obs_i, obs in enumerate(observed_origin_blocks):
        if not isinstance(obs, Mapping) or "basin_id" not in obs:
            raise ValueError(f"Malformed observed_origin_blocks[{obs_i}]: missing basin_id")
        bid = str(obs["basin_id"])
        t_obs = _require_finite_nonneg_float(
            obs.get("observed_block_s"), f"observed_origin_blocks[{obs_i}].observed_block_s"
        )
        obs_lat, obs_lon = _validate_optional_lat_lon(
            obs.get("lat"), obs.get("lon"), f"observed_origin_blocks[{obs_i}] ({bid})"
        )
        target_node = obs.get("origin_node")
        if target_node is not None and isinstance(target_node, bool):
            raise ValueError(f"Invalid origin_node for observed_origin_blocks[{obs_i}]: {target_node!r}")
        n_total_obs += 1

        if bid not in locked_schedules_by_basin:
            n_unmatched_basins += 1
            unmatched_basin_ids_set.add(bid)
            unmatched_events.append({
                "basin_id": bid,
                "origin_node": target_node,
                "reason": "unmatched_basin",
            })
            continue

        scheds = locked_schedules_by_basin[bid]
        matched_row: Mapping[str, Any] | None = None
        if target_node is not None:
            target_node_int = int(target_node)
            for r in scheds:
                if int(r["origin_node"]) == target_node_int:
                    matched_row = r
                    break
        if matched_row is None and obs_lat is not None and obs_lon is not None:
            best_d = match_radius_m
            for r in scheds:
                if r.get("lat") is not None and r.get("lon") is not None:
                    dm = _haversine_m(obs_lat, obs_lon, float(r["lat"]), float(r["lon"]))
                    if dm <= best_d:
                        best_d = dm
                        matched_row = r

        if matched_row is None:
            n_unmatched_origins += 1
            unmatched_events.append({
                "basin_id": bid,
                "origin_node": target_node,
                "reason": "unmatched_origin",
            })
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
        "n_total_observed_origins": n_total_obs,
        "n_evaluated_origins": n_eval,
        "n_unmatched_basins": n_unmatched_basins,
        "n_unmatched_origins": n_unmatched_origins,
        "unmatched_basin_ids": sorted(unmatched_basin_ids_set),
        "n_safe_before_observed_block": n_safe,
        "n_late_violations": n_late_violation,
        "leave_by_coverage_rate": round(n_safe / n_eval, 4) if n_eval > 0 else None,
        "violation_rate": round(n_late_violation / n_eval, 4) if n_eval > 0 else None,
        "median_lead_margin_min": med_margin,
        "min_lead_margin_min": min_margin,
        "details": details,
        "unmatched_events": unmatched_events,
    }


def evaluate_postseason_bundle(
    results_dir: Path,
    observations: Mapping[str, Any],
    *,
    repo_root: Path | None = None,
    check_code: bool = True,
    expected_root_sha256: str | None = None,
    allow_pre_2027: bool = False,
) -> dict[str, Any]:
    """Run full tamper-checked post-season 2027 evaluation against an observation JSON."""
    if not isinstance(observations, Mapping):
        raise ValueError("observations payload must be a JSON object")

    manifest_path = results_dir / "PROSPECTIVE_2027_MANIFEST.json"
    ok, errs = verify_prospective_manifest(
        manifest_path,
        repo_root=repo_root,
        check_code=check_code,
        expected_root_sha256=expected_root_sha256,
        check_unlisted_artifacts=True,
    )
    if not ok:
        raise ValueError(f"CRYPTOGRAPHIC MANIFEST VERIFICATION FAILED: {errs}")

    obs_date = _validate_observation_date(observations.get("observation_date"), allow_pre_2027=allow_pre_2027)

    manifest = json.loads(
        manifest_path.read_text(encoding="utf-8"),
        parse_constant=_reject_nonfinite_json_constant,
    )
    sealed_artifacts = set(manifest["artifact_checksums"].keys())
    for req_rel in ("us_2027_risk_rankings.json", "kr_2027_risk_rankings.json"):
        if req_rel not in sealed_artifacts:
            raise ValueError(f"CRYPTOGRAPHIC MANIFEST VERIFICATION FAILED: {req_rel} not sealed in manifest")

    us_ranks = json.loads((results_dir / "us_2027_risk_rankings.json").read_text(encoding="utf-8"))["rankings"]
    kr_ranks = json.loads((results_dir / "kr_2027_risk_rankings.json").read_text(encoding="utf-8"))["rankings"]
    all_ranks = list(us_ranks) + list(kr_ranks)

    # Load locked bottlenecks & schedules per basin, refusing any unsealed file
    bnecks_by_basin: dict[str, list[dict[str, Any]]] = {}
    scheds_by_basin: dict[str, list[dict[str, Any]]] = {}
    for r in all_ranks:
        bid = str(r["basin_id"])
        brel = f"basins/{bid}_forecast_2027.json"
        if brel not in sealed_artifacts:
            raise ValueError(f"CRYPTOGRAPHIC MANIFEST VERIFICATION FAILED: {brel} omitted from manifest")
        fp = results_dir / brel
        if not fp.exists():
            raise ValueError(f"CRYPTOGRAPHIC MANIFEST VERIFICATION FAILED: missing {brel}")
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
        "manifest_root_digest": manifest["manifest_root_digest"],
        "manifest_created_utc": manifest["created_utc"],
        "observation_label": observations.get("label", "postseason_2027_audit"),
        "observation_date": obs_date,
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
        default=True,
        help="Verify SHA-256 checksums of protocol source files in repo (enabled by default).",
    )
    parser.add_argument(
        "--skip-code-check",
        action="store_true",
        help="Skip verifying protocol source files on disk (for standalone results-only bundles).",
    )
    parser.add_argument(
        "--expected-root-sha256",
        type=str,
        default=None,
        help="Optional externally pinned 64-hex SHA-256 root digest to verify against PROSPECTIVE_2027_MANIFEST.json.",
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

    check_code = not bool(args.skip_code_check)
    manifest_path = args.results_dir / "PROSPECTIVE_2027_MANIFEST.json"
    ok, errs = verify_prospective_manifest(
        manifest_path,
        repo_root=ROOT,
        check_code=check_code,
        expected_root_sha256=args.expected_root_sha256,
        check_unlisted_artifacts=True,
    )
    if not ok:
        print("[FAIL] PROSPECTIVE_2027_MANIFEST.json SHA-256 verification FAILED:", file=sys.stderr)
        for e in errs:
            print(f"  - {e}", file=sys.stderr)
        return 2

    manifest = json.loads(
        manifest_path.read_text(encoding="utf-8"),
        parse_constant=_reject_nonfinite_json_constant,
    )
    print(
        f"[VALID] Manifest SHA-256 verified ({len(manifest['artifact_checksums'])} artifacts) | "
        f"root={manifest['manifest_root_digest']}"
    )
    if args.verify_only:
        return 0

    try:
        if args.self_test_replay:
            obs = _build_historical_replay_fixture(args.results_dir)
        elif args.observations is not None:
            obs = json.loads(
                args.observations.read_text(encoding="utf-8"),
                parse_constant=_reject_nonfinite_json_constant,
            )
        else:
            print("No --observations JSON provided (use --verify-only or --self-test-replay).")
            return 0

        report = evaluate_postseason_bundle(
            args.results_dir,
            obs,
            repo_root=ROOT,
            check_code=check_code,
            expected_root_sha256=args.expected_root_sha256,
            allow_pre_2027=bool(args.self_test_replay),
        )
        out_summary = {
            "manifest_verified": report["manifest_verified"],
            "manifest_root_digest": report["manifest_root_digest"],
            "basin_ranking_metrics": report["basin_ranking_metrics"],
            "bottleneck_recall_metrics": {
                k: v for k, v in report["bottleneck_recall_metrics"].items() if k != "events"
            },
            "leave_by_calibration_metrics": {
                k: v for k, v in report["leave_by_calibration_metrics"].items() if k not in ("details", "unmatched_events")
            },
        }
        rendered_summary = json.dumps(out_summary, indent=2, allow_nan=False)
        if args.output is not None:
            rendered_full = json.dumps(report, indent=2, ensure_ascii=False, allow_nan=False) + "\n"
            args.output.write_text(rendered_full, encoding="utf-8")
        print(rendered_summary)
    except ValueError as exc:
        print(f"[FAIL] Post-season scoring validation error: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
