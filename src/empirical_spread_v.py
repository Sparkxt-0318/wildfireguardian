"""Empirical R-a Maximum Spread Rate Estimation & Held-Out Coverage Verification (Exp 6 Part 2B).

Replaces R-a's assumed `v = 10 km/h` (from an assumed 100 km/h 10-m wind under the 10% rule)
with an empirically estimated maximum spread rate `v_emp` derived STRICTLY from the 19
allowlisted GOFER v0.2 calibration/dev fires (9 FIT + 10 H-dev; 7 sealed H-test fires and
all 4 held-out RLF test fires NEVER read during estimation).

Held-out verification evaluates R-a's one-sided perimeter tightening:
    E'_i = max( E_i,
                t0 + d(cell_i, ignition) / v,
                max_{k: t_k < U_i, cell_i outside P_k} (t_k + d(cell_i, P_k) / v) )
on the 4 untouched RLF test fires (camp_2018, creek_2020, palisades_2025, eaton_2025) and
measures independent `ROAD_BLOCKED` coverage miss, contradictions, and cells tightened.

All results are model outputs on reconstructed/replay fire timing.
"""
from __future__ import annotations

import csv
import gzip
import json
import math
import random
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import shapely
from pyproj import Transformer
from scipy.ndimage import distance_transform_edt, label
from shapely.geometry import Point, box, shape
from shapely.ops import transform as shp_transform
from shapely.validation import make_valid

CELL_M = 375.0
NEVER_I32 = int(np.iinfo(np.int32).max)

# Strict zero-leakage allowlist (matches F-b PROTOCOL.md §2; 7 sealed H-test fires + Caldor + Creek EXCLUDED)
FIT_FIRES: tuple[str, ...] = (
    "Antelope",
    "August_Complex",
    "Dixie",
    "McCash",
    "Monument",
    "North_Complex",
    "Red_Salmon_Complex",
    "River_Complex",
    "SQF_Complex",
)
H_DEV_FIRES: tuple[str, ...] = (
    "Beckwourth_Complex",
    "Bobcat",
    "CZU_Lightning_Complex",
    "Glass",
    "July_Complex",
    "KNP_Complex",
    "LNU_Lightning_Complex",
    "Slater_and_Devil",
    "Tamarack",
    "Zogg",
)
SEALED_EXCLUDED_FIRES: frozenset[str] = frozenset({
    "Windy",
    "SCU_Lightning_Complex",
    "Dolan",
    "Walker",
    "W-5_Cold_Springs",
    "Kincade",
    "McFarland",
    "Caldor",
    "Creek",
})
RLF_TEST_FIRES: tuple[str, ...] = (
    "camp_2018",
    "creek_2020",
    "palisades_2025",
    "eaton_2025",
)

DEFAULT_GOFER_NPZ_DIR = Path("/Users/jp/Desktop/wfg-software-max/work/F-b/gofer_arrival")
DEFAULT_RLF_DIR = Path("/Users/jp/Desktop/wfg-road-lost-first")


def kmh_to_mps(v_kmh: float) -> float:
    return float(v_kmh) * 1000.0 / 3600.0


def measure_fire_spread_rates_from_arrival_grid(
    A: np.ndarray,
    *,
    cell_m: float = CELL_M,
    max_component_jump_m: float = 15000.0,
    dt_hours: int = 1,
) -> dict:
    """Measure planar front advance rates (km/h) from an integer hourly arrival-hour raster `A`.

    For each step `t -> t + dt_hours` where both known area `{A <= t}` and new cells
    `{t < A <= t + dt_hours}` are non-empty:
      - Computes exact 2-D Euclidean distance transform from `{A <= t}` to every new cell,
        subtracting one cell width (`cell_m`) to match R-a's nearest-point-of-box planar distance.
      - Applies 8-connected component filtering: excludes disconnected new components whose
        minimum distance to `{A <= t}` exceeds `max_component_jump_m` (separate multi-complex
        ignitions rather than front advance/spotting).
    """
    A_int = np.asarray(A, dtype=np.int64)
    finite_mask = A_int < NEVER_I32
    if not np.any(finite_mask):
        return {"n_active_steps": 0, "max_kmh": 0.0, "p99_kmh": 0.0, "p95_kmh": 0.0, "step_rates_kmh": []}

    t_max = int(A_int[finite_mask].max())
    struct8 = np.ones((3, 3), dtype=int)
    step_rates: list[float] = []
    n_excluded_components = 0

    for t in range(0, max(0, t_max - dt_hours + 1)):
        known = A_int <= t
        if not np.any(known):
            continue
        new_mask = (A_int > t) & (A_int <= t + dt_hours)
        if not np.any(new_mask):
            continue
        dist_m = distance_transform_edt(~known) * float(cell_m)
        d_box_m = np.maximum(0.0, dist_m - float(cell_m))

        if math.isfinite(max_component_jump_m):
            lbl, n_comp = label(new_mask, structure=struct8)
            kept = np.zeros_like(new_mask)
            for cid in range(1, n_comp + 1):
                cmask = lbl == cid
                if float(d_box_m[cmask].min()) <= max_component_jump_m:
                    kept |= cmask
                else:
                    n_excluded_components += 1
        else:
            kept = new_mask

        if not np.any(kept):
            continue
        max_d_km = float(d_box_m[kept].max()) / 1000.0
        step_rates.append(max_d_km / float(dt_hours))

    if not step_rates:
        return {
            "n_active_steps": 0,
            "n_excluded_components": n_excluded_components,
            "max_kmh": 0.0,
            "p99_kmh": 0.0,
            "p95_kmh": 0.0,
            "step_rates_kmh": [],
        }

    arr = np.array(step_rates, dtype=float)
    return {
        "n_active_steps": int(len(arr)),
        "n_excluded_components": int(n_excluded_components),
        "max_kmh": round(float(arr.max()), 4),
        "p99_kmh": round(float(np.percentile(arr, 99)), 4),
        "p95_kmh": round(float(np.percentile(arr, 95)), 4),
        "median_kmh": round(float(np.median(arr)), 4),
        "step_rates_kmh": [round(float(x), 4) for x in arr],
    }


def estimate_empirical_v_from_gofer(
    gofer_dir: Path = DEFAULT_GOFER_NPZ_DIR,
    *,
    alpha: float = 0.05,
    max_component_jump_m: float = 15000.0,
) -> dict:
    """Estimate empirical maximum spread rate `v_emp` strictly from FIT (9) + H-dev (10) GOFER fires.

    Zero test fires and zero sealed H-test fires are opened or inspected.
    """
    allowlist = FIT_FIRES + H_DEV_FIRES
    assert len(set(allowlist) & SEALED_EXCLUDED_FIRES) == 0, "Leakage guard failed: sealed fire in allowlist!"
    assert len(set(allowlist) & set(RLF_TEST_FIRES)) == 0, "Leakage guard failed: test fire in allowlist!"

    per_fire: dict[str, dict] = {}
    step_rates_by_fire: dict[str, list[float]] = {}
    sens_5km: dict[str, float] = {}
    sens_unfiltered: dict[str, float] = {}
    sens_3h: dict[str, float] = {}
    files_opened: list[str] = []

    allowlist_log_info = None
    alog_path = gofer_dir / "allowlist_log.json"
    if alog_path.exists():
        allowlist_log_info = json.loads(alog_path.read_text(encoding="utf-8"))

    for fname in allowlist:
        p = gofer_dir / f"{fname}.npz"
        if not p.exists():
            raise FileNotFoundError(f"Allowlisted calibration fire missing: {p}")
        files_opened.append(p.name)
        with np.load(p) as z:
            A = z["A"].copy()
        m_15 = measure_fire_spread_rates_from_arrival_grid(A, max_component_jump_m=max_component_jump_m, dt_hours=1)
        m_5 = measure_fire_spread_rates_from_arrival_grid(A, max_component_jump_m=5000.0, dt_hours=1)
        m_inf = measure_fire_spread_rates_from_arrival_grid(A, max_component_jump_m=float("inf"), dt_hours=1)
        m_3h = measure_fire_spread_rates_from_arrival_grid(A, max_component_jump_m=max_component_jump_m, dt_hours=3)
        step_rates_by_fire[fname] = m_15["step_rates_kmh"]
        split = "FIT" if fname in FIT_FIRES else "H_DEV"
        per_fire[fname] = {
            "split": split,
            "n_active_hours": m_15["n_active_steps"],
            "n_excluded_components_15km": m_15["n_excluded_components"],
            "max_1h_kmh": m_15["max_kmh"],
            "p99_1h_kmh": m_15["p99_kmh"],
            "p95_1h_kmh": m_15["p95_kmh"],
            "max_1h_5km_filter_kmh": m_5["max_kmh"],
            "max_1h_unfiltered_kmh": m_inf["max_kmh"],
            "max_3h_avg_kmh": m_3h["max_kmh"],
        }
        sens_5km[fname] = m_5["max_kmh"]
        sens_unfiltered[fname] = m_inf["max_kmh"]
        sens_3h[fname] = m_3h["max_kmh"]

    assert len(files_opened) == 19 and set(files_opened) == {f"{n}.npz" for n in allowlist}

    fit_vals = sorted(per_fire[f]["max_1h_kmh"] for f in FIT_FIRES)
    hdev_vals = sorted(per_fire[f]["max_1h_kmh"] for f in H_DEV_FIRES)
    all_vals = sorted(per_fire[f]["max_1h_kmh"] for f in allowlist)

    # Internal validation: FIT (9) -> H-dev (10)
    v_fit_max = float(fit_vals[-1])
    hdev_fire_exceed = sum(1 for v in hdev_vals if v > v_fit_max)
    # Count active H-dev hours exceeding v_fit_max
    hdev_total_hrs = sum(per_fire[f]["n_active_hours"] for f in H_DEV_FIRES)
    hdev_exceed_hrs = sum(1 for f in H_DEV_FIRES for r in step_rates_by_fire[f] if r > v_fit_max)

    # Pre-registered conformal quantile over N = 19 fires at alpha = 0.05
    n_cal = len(all_vals)
    rank_idx = min(n_cal, int(math.ceil((n_cal + 1) * (1.0 - alpha)))) - 1
    v_emp_kmh = float(all_vals[rank_idx])

    # Leave-one-fire-out cross-validation over all 19 fires
    lofo_exceed = 0
    for i in range(n_cal):
        loo = [all_vals[j] for j in range(n_cal) if j != i]
        r_loo = min(len(loo), int(math.ceil((len(loo) + 1) * (1.0 - alpha)))) - 1
        if all_vals[i] > loo[r_loo]:
            lofo_exceed += 1

    return {
        "protocol_rule": "Fire-level exchangeable conformal upper bound (alpha=0.05) on 1-h front advance rate across 19 GOFER FIT+H-dev fires (15 km separate-ignition filter).",
        "n_calibration_fires": n_cal,
        "n_fit": len(FIT_FIRES),
        "n_hdev": len(H_DEV_FIRES),
        "sealed_or_test_fires_read": 0,
        "files_opened": sorted(files_opened),
        "allowlist_log_records_never_decoded": (
            int(allowlist_log_info.get("records_not_allowlisted_never_decoded", -1))
            if isinstance(allowlist_log_info, dict)
            else None
        ),
        "alpha": alpha,
        "conformal_rank": rank_idx + 1,
        "v_emp_kmh": round(v_emp_kmh, 4),
        "v_emp_mps": round(kmh_to_mps(v_emp_kmh), 4),
        "internal_validation_fit_to_hdev": {
            "v_fit_max_kmh": round(v_fit_max, 4),
            "hdev_fires_exceeding": hdev_fire_exceed,
            "hdev_fires_total": len(H_DEV_FIRES),
            "hdev_hours_exceeding": hdev_exceed_hrs,
            "hdev_hours_total": hdev_total_hrs,
            "hdev_hour_exceed_rate": round(hdev_exceed_hrs / max(1, hdev_total_hrs), 5),
        },
        "lofo_cv": {
            "exceeding_fires": lofo_exceed,
            "total_fires": n_cal,
            "lofo_exceed_rate": round(lofo_exceed / n_cal, 4),
        },
        "sensitivities_kmh": {
            "conformal_19fires_15km_filter": round(v_emp_kmh, 4),
            "conformal_19fires_5km_filter": round(max(sens_5km.values()), 4),
            "conformal_19fires_unfiltered": round(max(sens_unfiltered.values()), 4),
            "conformal_19fires_3h_avg": round(max(sens_3h.values()), 4),
            "p99_median_across_fires": round(float(np.median([per_fire[f]["p99_1h_kmh"] for f in allowlist])), 4),
            "assumed_ra_100kmh_wind_rule": 10.0,
        },
        "per_fire": per_fire,
    }


# ---------------------------------------------------------------------------
# Held-Out R-a Perimeter Tightening & Coverage Scoring on 4 RLF Test Fires
# ---------------------------------------------------------------------------

def _parse_utc(s: str) -> datetime:
    s = s.strip()
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    dt = datetime.fromisoformat(s)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _load_geojson_projected(path: Path, transformer: Transformer):
    raw = json.loads(path.read_text(encoding="utf-8"))
    if raw.get("type") == "FeatureCollection":
        geoms = [make_valid(shape(feat["geometry"])) for feat in raw["features"] if feat.get("geometry")]
        g = shapely.union_all(geoms)
    elif raw.get("type") == "Feature":
        g = make_valid(shape(raw["geometry"]))
    else:
        g = make_valid(shape(raw))
    return make_valid(shp_transform(lambda x, y, z=None: transformer.transform(x, y), g))


def perimeter_bound_tighten(
    cell_boxes: list,
    E_s: np.ndarray,
    U_s: np.ndarray,
    perims: list[dict],
    ign_xy: tuple[float, float] | None,
    v_mps: float,
) -> tuple[np.ndarray, list[str]]:
    """Exact R-a one-sided perimeter tightening bound (never earlier than E_s)."""
    if not (v_mps > 0.0 and math.isfinite(v_mps)):
        raise ValueError(f"v_mps must be positive and finite, got {v_mps}")
    E_arr = np.asarray(E_s, dtype=float)
    U_arr = np.asarray(U_s, dtype=float)
    boxes = np.asarray(cell_boxes, dtype=object)
    best = E_arr.copy()
    src = ["E"] * len(E_arr)

    if ign_xy is not None:
        d = shapely.distance(boxes, Point(ign_xy))
        cand = d / v_mps
        for i in np.nonzero(cand > best)[0]:
            best[i] = cand[i]
            src[i] = "ignition"

    for p in perims:
        t_s = p.get("t_s")
        if t_s is None:
            continue
        g = p["geom"]
        shapely.prepare(g)
        hit = shapely.intersects(g, boxes)
        d = shapely.distance(boxes, g)
        cand = float(t_s) + d / v_mps
        ok = (~hit) & (float(t_s) < U_arr) & (cand > best)
        for i in np.nonzero(ok)[0]:
            best[i] = cand[i]
            src[i] = p["id"]
    return best, src


def _cluster_bootstrap_ci(per_fire: dict[str, tuple[int, int]], *, seed: int = 20261208, draws: int = 10000) -> list[float] | None:
    fires = [f for f, (_, n) in per_fire.items() if n > 0]
    if not fires:
        return None
    rng = random.Random(seed)
    vals = []
    for _ in range(draws):
        pick = [fires[rng.randrange(len(fires))] for _ in fires]
        n_tot = sum(per_fire[f][1] for f in pick)
        vals.append(sum(per_fire[f][0] for f in pick) / n_tot if n_tot > 0 else 0.0)
    vals.sort()
    return [round(vals[int(0.025 * draws)], 4), round(vals[int(0.975 * draws) - 1], 4)]


def _extract_source_label(page_text: str) -> str | None:
    m = re.search(r"Source #\s*([^;]+)", page_text or "")
    return m.group(1).strip() if m else None


def _blocking_seconds(E_new: np.ndarray, U_s: np.ndarray) -> list[int]:
    return [int(min(math.floor(float(e)), float(u))) for e, u in zip(E_new, U_s)]


def _compute_rlf_leave_by_stats(
    rlf_dir: Path,
    fire: str,
    cells: list[int],
    E_s: np.ndarray,
    U_s: np.ndarray,
    Ep_emp: np.ndarray,
    Ep_10: np.ndarray,
) -> dict:
    """Compute exact R-a community leave-by shift using read-only `wfgrl.solve` (write_certs=False)."""
    rlf_str = str(rlf_dir)
    vendor_str = str(rlf_dir / "vendor")
    if rlf_str not in sys.path:
        sys.path.insert(0, rlf_str)
    if vendor_str not in sys.path:
        sys.path.insert(0, vendor_str)
    from wfgrl.common import fire_dir as wf_fire_dir, load_json as wf_load_json, read_csv as wf_read_csv
    from wfgrl.pipeline import POS_S, _ctx
    from wfgrl.solve import Road, binding, out_nodes_of, run_one

    _, perim, _, g = _ctx(fire)
    H = int(wf_load_json(wf_fire_dir(fire) / "out/timing.json")["H_s"])
    out_nodes = out_nodes_of(g, perim)
    road = Road(g, 40, out_nodes)
    ce = wf_read_csv(wf_fire_dir(fire) / "out/communities_entry.csv")
    origins = [(f"comm_{r['comm_id']}", int(r["node"])) for r in ce if r["node"] != ""]
    reached_ok = {f"comm_{r['comm_id']}" for r in ce if r["status"] == "reached" and r["number"] == "ok"}

    def _run_bounds(close_list: list[int], tag: str) -> dict[str, dict]:
        close_s = {c: int(b) for c, b in zip(cells, close_list)}
        res, _, _, _ = run_one(fire, road, close_s, H, origins, tag, Path("/tmp"), write_certs=False)
        rows = {}
        for name, _ in origins:
            r = res[name]
            cls, _, _ = binding(road, close_s, r)
            A, L = r["A"], r["L"]
            lead = (A - (L if L is not None else 0)) if A is not None else None
            pos = None
            if A is not None:
                pos = int((L is not None and lead >= POS_S and cls == "ROAD_CELL") or (L is None and A >= POS_S))
            rows[name] = {
                "reached_ok": int(name in reached_ok),
                "A_s": A,
                "L_s": L,
                "lead_s": lead,
                "positive": pos,
                "lost_at_start": int(L is None),
            }
        return rows

    base = _run_bounds([int(x) for x in E_s], "E40_base")
    emp = _run_bounds(_blocking_seconds(Ep_emp, U_s), "Ep40_emp")
    v10 = _run_bounds(_blocking_seconds(Ep_10, U_s), "Ep40_v10")
    reach = [k for k in base if base[k]["reached_ok"]]

    def _delta_min(a_map: dict, b_map: dict) -> list[float]:
        return [((a_map[k]["L_s"] or 0) - (b_map[k]["L_s"] or 0)) / 60.0 for k in reach]

    dL_emp = _delta_min(emp, base)
    dL_10 = _delta_min(v10, base)
    dL_emp_vs_10 = _delta_min(emp, v10)
    earlier_emp = sum(
        1 for k in base
        if (emp[k]["L_s"] if emp[k]["L_s"] is not None else -1) < (base[k]["L_s"] if base[k]["L_s"] is not None else -1)
    )
    earlier_10 = sum(
        1 for k in base
        if (v10[k]["L_s"] if v10[k]["L_s"] is not None else -1) < (base[k]["L_s"] if base[k]["L_s"] is not None else -1)
    )
    return {
        "total_origins": len(origins),
        "reached_ok": len(reach),
        "lost_at_start_base": sum(base[k]["lost_at_start"] for k in reach),
        "lost_at_start_v_emp": sum(emp[k]["lost_at_start"] for k in reach),
        "lost_at_start_v_10": sum(v10[k]["lost_at_start"] for k in reach),
        "positive_lead_base": sum(1 for k in reach if base[k]["positive"] == 1),
        "positive_lead_v_emp": sum(1 for k in reach if emp[k]["positive"] == 1),
        "positive_lead_v_10": sum(1 for k in reach if v10[k]["positive"] == 1),
        "leave_by_earlier_violations_v_emp": int(earlier_emp),
        "leave_by_earlier_violations_v_10": int(earlier_10),
        "leave_by_shift_min_median_v_emp": round(float(np.median(dL_emp)), 2) if dL_emp else None,
        "leave_by_shift_min_median_v_10": round(float(np.median(dL_10)), 2) if dL_10 else None,
        "leave_by_shift_min_median_emp_minus_10": round(float(np.median(dL_emp_vs_10)), 2) if dL_emp_vs_10 else None,
        "leave_by_moved_later_count_v_emp": int(sum(1 for x in dL_emp if x > 0)),
        "leave_by_moved_later_count_v_10": int(sum(1 for x in dL_10 if x > 0)),
        "_dL_emp_raw": dL_emp,
        "_dL_10_raw": dL_10,
        "_dL_emp_vs_10_raw": dL_emp_vs_10,
    }


def evaluate_ra_on_heldout_rlf_fires(
    v_emp_kmh: float,
    *,
    rlf_dir: Path = DEFAULT_RLF_DIR,
    fires: tuple[str, ...] = RLF_TEST_FIRES,
    sweep_kmh: tuple[float, ...] = (2.0, 4.0, 6.0, 10.0, 20.0, 40.0),
    include_leave_by: bool = True,
) -> dict:
    """Evaluate R-a perimeter tightening, ROAD_BLOCKED coverage, and leave-by shift at `v_emp_kmh` vs 10 km/h."""
    sweep_list = sorted(set(list(sweep_kmh) + [round(float(v_emp_kmh), 4)]))
    per_fire_out: dict[str, dict] = {}
    indep_miss_by_fire_emp: dict[str, tuple[int, int]] = {}
    indep_miss_by_fire_10: dict[str, tuple[int, int]] = {}
    indep_miss_by_fire_base: dict[str, tuple[int, int]] = {}
    shared_miss_emp = [0, 0]
    strict_nonoverlap_miss = {"base": 0, "emp": 0, "v10": 0, "n": 0}
    nist_overlap_within_indep = {"base": 0, "emp": 0, "v10": 0, "n": 0, "n_td": 0, "n_non_td": 0}
    pooled_dL_emp: list[float] = []
    pooled_dL_10: list[float] = []
    pooled_dL_emp_vs_10: list[float] = []

    for fire in fires:
        fdir = rlf_dir / "fires" / fire
        fj = json.loads((fdir / "inputs/fire.json").read_text(encoding="utf-8"))
        t0 = _parse_utc(fj["t0_utc"])
        epsg = int(fj.get("metric_epsg") or fj["utm_epsg"])
        fwd = Transformer.from_crs(4326, epsg, always_xy=True)

        with gzip.open(rlf_dir / "scratch" / fire / "graph.json.gz", "rt", encoding="utf-8") as gfh:
            g_raw = json.load(gfh)
        grid = g_raw["grid"]
        x0, y0, res, W = float(grid["x0"]), float(grid["y0"]), float(grid["resolution"]), int(grid["width"])

        # Node -> cell map (same as wfgrl.solve.Road.node_cell)
        node_cell = {}
        for idx_n, n in enumerate(g_raw["nodes"]):
            c_idx = int((float(n["y"]) - y0) // res) * W + int((float(n["x"]) - x0) // res)
            node_cell[idx_n] = c_idx

        with (fdir / "out/cell_bounds.csv").open(encoding="utf-8") as cfh:
            cb_rows = list(csv.DictReader(cfh))
        cells = [int(r["cell"]) for r in cb_rows]
        E_s = np.array([float(r["E_s"]) for r in cb_rows], dtype=float)
        U_s = np.array([float(r["U_s"]) for r in cb_rows], dtype=float)
        cell_boxes = []
        for c in cells:
            r_i, col_i = divmod(c, W)
            cx0 = x0 + col_i * res
            cy0 = y0 + r_i * res
            cell_boxes.append(box(cx0, cy0, cx0 + res, cy0 + res))

        perims = []
        pcsv = fdir / "inputs/perimeters.csv"
        if pcsv.exists():
            with pcsv.open(encoding="utf-8") as pfh:
                for r in csv.DictReader(pfh):
                    tl = (r.get("t_lower_utc") or "").strip()
                    if not tl:
                        continue
                    t_s = (_parse_utc(tl) - t0).total_seconds()
                    geom = _load_geojson_projected(fdir / "inputs/perimeters" / f"{r['perim_id']}.geojson", fwd)
                    perims.append({"id": r["perim_id"], "t_s": float(t_s), "geom": geom})

        ign_xy = None
        if fj.get("ignition_lon") is not None and fj.get("ignition_lat") is not None:
            ign_xy = fwd.transform(float(fj["ignition_lon"]), float(fj["ignition_lat"]))

        Ep_emp, _ = perimeter_bound_tighten(cell_boxes, E_s, U_s, perims, ign_xy, kmh_to_mps(v_emp_kmh))
        Ep_10, _ = perimeter_bound_tighten(cell_boxes, E_s, U_s, perims, ign_xy, kmh_to_mps(10.0))

        sweep_bounds = {}
        for vk in sweep_list:
            eb, _ = perimeter_bound_tighten(cell_boxes, E_s, U_s, perims, ign_xy, kmh_to_mps(vk))
            sweep_bounds[vk] = eb

        # Score documented ROAD_BLOCKED events (matching R-a PROTOCOL.md §5 exactly)
        with (fdir / "inputs/events.csv").open(encoding="utf-8") as efh:
            ev_map = {r["event_id"]: r for r in csv.DictReader(efh)}
        with (fdir / "out/events_placed.csv").open(encoding="utf-8") as plfh:
            placed_map = {r["event_id"]: r for r in csv.DictReader(plfh)}
        pts_src: set[str] = set()
        pts_src_labels: set[str] = set()
        if (fdir / "inputs/points.csv").exists():
            with (fdir / "inputs/points.csv").open(encoding="utf-8") as ptfh:
                for r in csv.DictReader(ptfh):
                    pts_src.add(r["source_id"])
                    lbl = _extract_source_label(r.get("page", ""))
                    if lbl is not None:
                        pts_src_labels.add(lbl)
        cell_to_i = {c: i for i, c in enumerate(cells)}

        indep_events = []
        shared_events = []
        for eid, r in ev_map.items():
            if r.get("type") != "ROAD_BLOCKED":
                continue
            if (r.get("cause_fire") or "").strip().lower() != "yes":
                continue
            if not (r.get("t_utc") or "").strip():
                continue
            if eid not in placed_map or placed_map[eid]["node"] == "":
                continue
            node = int(placed_map[eid]["node"])
            c_idx = node_cell.get(node)
            if c_idx not in cell_to_i:
                continue
            T_s = (_parse_utc(r["t_utc"]) - t0).total_seconds()
            src_lbl = _extract_source_label(r.get("page", ""))
            shares_lbl = (src_lbl is not None) and (src_lbl in pts_src_labels)
            rec = {
                "event_id": eid,
                "i": cell_to_i[c_idx],
                "T_s": float(T_s),
                "source_label": src_lbl,
                "shares_source_label_with_points": shares_lbl,
            }
            if r.get("source_id", "") in pts_src:
                shared_events.append(rec)
            else:
                indep_events.append(rec)

        def _count_miss(evs, arr):
            return sum(1 for e in evs if e["T_s"] < float(arr[e["i"]]))

        def _miss_ids(evs, arr):
            return sorted(e["event_id"] for e in evs if e["T_s"] < float(arr[e["i"]]))

        m_base_ind = _count_miss(indep_events, E_s)
        m_emp_ind = _count_miss(indep_events, Ep_emp)
        m_10_ind = _count_miss(indep_events, Ep_10)
        m_emp_sh = _count_miss(shared_events, Ep_emp)

        indep_overlap = [e for e in indep_events if e["shares_source_label_with_points"]]
        indep_strict = [e for e in indep_events if not e["shares_source_label_with_points"]]
        n_ov_td = sum(1 for e in indep_overlap if (e["source_label"] or "").startswith("TD-"))
        nist_overlap_within_indep["n"] += len(indep_overlap)
        nist_overlap_within_indep["n_td"] += n_ov_td
        nist_overlap_within_indep["n_non_td"] += len(indep_overlap) - n_ov_td
        nist_overlap_within_indep["base"] += _count_miss(indep_overlap, E_s)
        nist_overlap_within_indep["emp"] += _count_miss(indep_overlap, Ep_emp)
        nist_overlap_within_indep["v10"] += _count_miss(indep_overlap, Ep_10)
        strict_nonoverlap_miss["n"] += len(indep_strict)
        strict_nonoverlap_miss["base"] += _count_miss(indep_strict, E_s)
        strict_nonoverlap_miss["emp"] += _count_miss(indep_strict, Ep_emp)
        strict_nonoverlap_miss["v10"] += _count_miss(indep_strict, Ep_10)

        indep_miss_by_fire_base[fire] = (m_base_ind, len(indep_events))
        indep_miss_by_fire_emp[fire] = (m_emp_ind, len(indep_events))
        indep_miss_by_fire_10[fire] = (m_10_ind, len(indep_events))
        shared_miss_emp[0] += m_emp_sh
        shared_miss_emp[1] += len(shared_events)

        gains_emp = (Ep_emp - E_s) / 60.0
        gains_10 = (Ep_10 - E_s) / 60.0
        n_t0_before = int(np.sum(E_s == 0))
        n_t0_after_emp = int(np.sum(Ep_emp == 0))
        n_t0_after_10 = int(np.sum(Ep_10 == 0))

        lb_stats = None
        if include_leave_by:
            lb_raw = _compute_rlf_leave_by_stats(rlf_dir, fire, cells, E_s, U_s, Ep_emp, Ep_10)
            pooled_dL_emp.extend(lb_raw.pop("_dL_emp_raw"))
            pooled_dL_10.extend(lb_raw.pop("_dL_10_raw"))
            pooled_dL_emp_vs_10.extend(lb_raw.pop("_dL_emp_vs_10_raw"))
            lb_stats = lb_raw

        per_fire_out[fire] = {
            "cells": len(cells),
            "perimeters_used": len(perims),
            "never_earlier_emp": bool(np.all(Ep_emp >= E_s)),
            "cells_E_eq_t0_before": n_t0_before,
            "cells_E_eq_t0_after_emp": n_t0_after_emp,
            "cells_E_eq_t0_after_10": n_t0_after_10,
            "cells_tightened_emp": int(np.sum(Ep_emp > E_s)),
            "cells_tightened_10": int(np.sum(Ep_10 > E_s)),
            "gain_min_median_all_emp": round(float(np.median(gains_emp)), 2),
            "gain_min_median_tightened_emp": round(float(np.median(gains_emp[gains_emp > 0])), 2) if np.any(gains_emp > 0) else 0.0,
            "gain_min_median_all_10": round(float(np.median(gains_10)), 2),
            "contradictions_emp": int(np.sum(Ep_emp > U_s)),
            "contradictions_10": int(np.sum(Ep_10 > U_s)),
            "leave_by": lb_stats,
            "independent_events": {
                "n": len(indep_events),
                "miss_E_base": m_base_ind,
                "miss_v_emp": m_emp_ind,
                "miss_v_10": m_10_ind,
                "miss_ids_v_emp": _miss_ids(indep_events, Ep_emp),
                "shared_source_label_with_points_n": len(indep_overlap),
                "shared_source_label_td_n": n_ov_td,
                "shared_source_label_non_td": sorted(
                    (e["event_id"], e["source_label"])
                    for e in indep_overlap
                    if not (e["source_label"] or "").startswith("TD-")
                ),
                "shared_source_label_miss_v_emp": _count_miss(indep_overlap, Ep_emp),
                "strict_non_overlapping_n": len(indep_strict),
                "strict_non_overlapping_miss_v_emp": _count_miss(indep_strict, Ep_emp),
                "strict_non_overlapping_labels": sorted(
                    {e["source_label"] for e in indep_strict if e["source_label"] is not None}
                ),
                "sweep_miss": {str(vk): _count_miss(indep_events, sweep_bounds[vk]) for vk in sweep_list},
            },
            "shared_source_events": {
                "n": len(shared_events),
                "miss_E_base": _count_miss(shared_events, E_s),
                "miss_v_emp": m_emp_sh,
                "miss_v_10": _count_miss(shared_events, Ep_10),
            },
        }

    tot_ind_n = sum(v[1] for v in indep_miss_by_fire_emp.values())
    tot_ind_miss_emp = sum(v[0] for v in indep_miss_by_fire_emp.values())
    tot_ind_miss_10 = sum(v[0] for v in indep_miss_by_fire_10.values())
    tot_ind_miss_base = sum(v[0] for v in indep_miss_by_fire_base.values())
    tot_t0_before = sum(v["cells_E_eq_t0_before"] for v in per_fire_out.values())
    tot_t0_after_emp = sum(v["cells_E_eq_t0_after_emp"] for v in per_fire_out.values())
    t0_tightened_share = (tot_t0_before - tot_t0_after_emp) / max(1, tot_t0_before)
    all_monotone = all(v["never_earlier_emp"] for v in per_fire_out.values())
    miss_rate_emp = tot_ind_miss_emp / max(1, tot_ind_n)
    miss_rate_10 = tot_ind_miss_10 / max(1, tot_ind_n)

    sweep_pooled = {}
    for vk in sweep_list:
        ms = sum(per_fire_out[f]["independent_events"]["sweep_miss"][str(vk)] for f in fires)
        sweep_pooled[str(vk)] = {
            "indep_miss": ms,
            "indep_n": tot_ind_n,
            "indep_miss_rate": round(ms / max(1, tot_ind_n), 4),
        }

    return {
        "note": "Model output on held-out RLF test fires (never used to estimate v_emp).",
        "v_emp_kmh": round(float(v_emp_kmh), 4),
        "v_assumed_kmh": 10.0,
        "pooled": {
            "total_cells": sum(v["cells"] for v in per_fire_out.values()),
            "cells_E_eq_t0_before": tot_t0_before,
            "cells_E_eq_t0_after_emp": tot_t0_after_emp,
            "t0_cells_tightened_share_emp": round(t0_tightened_share, 4),
            "contradictions_emp": sum(v["contradictions_emp"] for v in per_fire_out.values()),
            "contradictions_10": sum(v["contradictions_10"] for v in per_fire_out.values()),
            "independent_n": tot_ind_n,
            "independent_miss_base": tot_ind_miss_base,
            "independent_miss_v_emp": tot_ind_miss_emp,
            "independent_miss_rate_v_emp": round(miss_rate_emp, 4),
            "independent_miss_ci95_v_emp": _cluster_bootstrap_ci(indep_miss_by_fire_emp),
            "independent_miss_v_10": tot_ind_miss_10,
            "independent_miss_rate_v_10": round(miss_rate_10, 4),
            "independent_miss_ci95_v_10": _cluster_bootstrap_ci(indep_miss_by_fire_10),
            "shared_source_n": shared_miss_emp[1],
            "shared_source_miss_v_emp": shared_miss_emp[0],
            "shared_source_label_audit_within_independent": {
                "note": "Exact NIST `Source #` label overlap against `points.csv` within the 42 source_id-independent events (Camp events_coverage.csv: 34/41 Camp = 34/42 pooled; 31 TD-* + 3 non-TD: 911-111-1, 2x PPD-02).",
                "overlapping_source_label": nist_overlap_within_indep,
                "strict_non_overlapping": strict_nonoverlap_miss,
            },
            "leave_by_pooled": (
                {
                    "reached_ok": len(pooled_dL_emp),
                    "lost_at_start_base": sum(v["leave_by"]["lost_at_start_base"] for v in per_fire_out.values()),
                    "lost_at_start_v_emp": sum(v["leave_by"]["lost_at_start_v_emp"] for v in per_fire_out.values()),
                    "lost_at_start_v_10": sum(v["leave_by"]["lost_at_start_v_10"] for v in per_fire_out.values()),
                    "positive_lead_base": sum(v["leave_by"]["positive_lead_base"] for v in per_fire_out.values()),
                    "positive_lead_v_emp": sum(v["leave_by"]["positive_lead_v_emp"] for v in per_fire_out.values()),
                    "positive_lead_v_10": sum(v["leave_by"]["positive_lead_v_10"] for v in per_fire_out.values()),
                    "leave_by_earlier_violations_v_emp": sum(v["leave_by"]["leave_by_earlier_violations_v_emp"] for v in per_fire_out.values()),
                    "leave_by_earlier_violations_v_10": sum(v["leave_by"]["leave_by_earlier_violations_v_10"] for v in per_fire_out.values()),
                    "leave_by_shift_min_median_v_emp": round(float(np.median(pooled_dL_emp)), 2) if pooled_dL_emp else None,
                    "leave_by_shift_min_median_v_10": round(float(np.median(pooled_dL_10)), 2) if pooled_dL_10 else None,
                    "leave_by_shift_min_median_emp_minus_10": round(float(np.median(pooled_dL_emp_vs_10)), 2) if pooled_dL_emp_vs_10 else None,
                }
                if include_leave_by
                else None
            ),
            "all_cells_monotone": all_monotone,
            "sweep": sweep_pooled,
        },
        "per_fire": per_fire_out,
        "verdict_P2B_2_coverage": "PASS" if (tot_ind_n >= 20 and miss_rate_emp <= 0.05) else "FAIL",
        "verdict_P2B_3_monotone_and_utility": "PASS" if (all_monotone and t0_tightened_share >= 0.50) else "FAIL",
    }
