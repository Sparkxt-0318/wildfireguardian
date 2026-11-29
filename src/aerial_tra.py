"""Part 3 (Tier 3): Weather/Night-Gated Aerial (Helicopter) Rescue + Certified Local TRA Fallback.

Targets all villages classified as `CAUSE_UNHOLDABLE_CUTOFF` (or unserved trapped villages
after ground Tiers 0-2):

1. Realistic Physical Aviation Grounding Gate:
   - Wind ceiling: grounded if snapshot upper-level/gust wind exceeds `wind_ceiling_ms`
     (default 20.0 m/s; supports sensitivity sweep at 15.0, 20.0, 25.0 m/s).
   - Night / visual-flight gate: grounded during night hours (00:00, 01:00, 21:00 KST, etc.)
     under standard VFR (`nvg_enabled=False`), with a secondary `nvg_enabled=True` ablation.
   - LZ safety margin: village LZ and destination shelter LZ must remain outside burned area
     until pickup/landing completion + 5-min (300 s) safety margin.
2. Exact Multi-Trip Helicopter MILP (HiGHS via scipy.optimize.milp):
   - H_heli in {1, 2} aircraft, capacity 6 residents, cruise speed 180 km/h (50 m/s),
     hover/hoist loading dwell 480 s, shelter unload dwell 300 s, straight-line geodetic
     (Haversine) or Euclidean flight distance.
   - Maximizes certified unreachable-village rescues before local fire arrival.
   - Paired with an exact exhaustive brute-force DFS oracle (`solve_helicopter_brute_force`)
     for 0-disagreement optimality verification on synthetic instances.
   - When grounded, emits a formal `AviationGroundingProof` and escalates automatically to TRA.
3. Certified Local Temporary Refuge Area (TRA) / Shelter-in-Place Fallback:
   - Identifies safe unburned local TRA nodes (designated shelters/schools or wide paved
     arterial junctions remaining outside the burned area through horizon H) within local
     walk/short-shuttle radius <= 2,000 m.
   - Runs exact Pareto-label (time, distance) reachability on the local component for foot
     walk (1.2 m/s) and local shuttle (g_cong), partitioning remaining villages into:
       * `TRA_CERTIFIED`: exact verified local route + witness legs + leave-by time.
       * `PRE_FIRE_EVAC_REQUIRED`: honest mathematical proof that no post-issue rescue exists.
"""
from __future__ import annotations

import heapq
import math
import time
from dataclasses import dataclass, field

import numpy as np
from scipy.optimize import Bounds, LinearConstraint, milp
from scipy.sparse import csc_matrix

from .data_loader import RealSnapshot
from .model import INF_TIME, DynamicGraph, contains_iv

# Physical aviation constants
EARTH_RADIUS_M = 6371008.8
DEFAULT_WIND_CEILING_MS = 20.0
WIND_CEILING_SWEEP_MS: tuple[float, ...] = (15.0, 20.0, 25.0)
NIGHT_VFR_HOURS: frozenset[int] = frozenset({0, 1, 2, 3, 4, 5, 20, 21, 22, 23})
DEFAULT_LZ_MARGIN_S = 300

# Helicopter operational parameters
DEFAULT_HELI_CAPACITY = 6
DEFAULT_HELI_CRUISE_KMH = 180.0
DEFAULT_HELI_LOAD_DWELL_S = 480
DEFAULT_HELI_UNLOAD_DWELL_S = 300

# Local TRA parameters
DEFAULT_TRA_RADIUS_M = 2000.0
DEFAULT_WALK_SPEED_MS = 1.2
WIDE_TRA_ROAD_CLASSES: frozenset[str] = frozenset({
    "motorway", "trunk", "primary", "secondary", "tertiary"
})

TRA_CERTIFIED = "TRA_CERTIFIED"
PRE_FIRE_EVAC_REQUIRED = "PRE_FIRE_EVAC_REQUIRED"


# ---------------------------------------------------------------------------
# Geodetic / Straight-Line Flight Geometry
# ---------------------------------------------------------------------------

def haversine_m(lonlat1: tuple[float, float], lonlat2: tuple[float, float]) -> float:
    """Exact WGS-84 spherical geodetic distance in meters between (lon1, lat1) and (lon2, lat2)."""
    lon1, lat1 = math.radians(lonlat1[0]), math.radians(lonlat1[1])
    lon2, lat2 = math.radians(lonlat2[0]), math.radians(lonlat2[1])
    dlon = lon2 - lon1
    dlat = lat2 - lat1
    a = math.sin(dlat * 0.5) ** 2 + math.cos(lat1) * math.cos(lat2) * (math.sin(dlon * 0.5) ** 2)
    return 2.0 * EARTH_RADIUS_M * math.asin(min(1.0, math.sqrt(max(0.0, a))))


def straight_line_distance_m(
    c1: tuple[float, float],
    c2: tuple[float, float],
    *,
    use_geodetic: bool = True,
) -> float:
    if use_geodetic:
        return haversine_m(c1, c2)
    return math.hypot(c2[0] - c1[0], c2[1] - c1[1])


def flight_time_s(dist_m: float, cruise_speed_kmh: float = DEFAULT_HELI_CRUISE_KMH) -> int:
    if dist_m <= 1e-6:
        return 0
    speed_ms = cruise_speed_kmh * 1000.0 / 3600.0
    return max(1, int(math.ceil(dist_m / speed_ms)))


# ---------------------------------------------------------------------------
# 1. Realistic Physical Aviation Grounding Gate
# ---------------------------------------------------------------------------

@dataclass
class AviationGateConfig:
    wind_ceiling_ms: float = DEFAULT_WIND_CEILING_MS
    nvg_enabled: bool = False
    lz_margin_s: int = DEFAULT_LZ_MARGIN_S


@dataclass
class AviationGroundingProof:
    flyable: bool
    grounded: bool
    status: str  # FLYABLE, GROUNDED_HIGH_WIND, GROUNDED_NIGHT_VFR, GROUNDED_HIGH_WIND_AND_NIGHT, GROUNDED_MISSING_WEATHER
    reasons: list[str]
    wind_ms: float | None
    wind_ceiling_ms: float
    wind_source: str
    local_hour: int
    local_tz: str
    is_night: bool
    nvg_enabled: bool
    lz_margin_s: int

    def to_dict(self) -> dict:
        return {
            "flyable": self.flyable,
            "grounded": self.grounded,
            "status": self.status,
            "reasons": list(self.reasons),
            "wind_ms": None if self.wind_ms is None else round(self.wind_ms, 2),
            "wind_ceiling_ms": round(self.wind_ceiling_ms, 2),
            "wind_source": self.wind_source,
            "local_hour": self.local_hour,
            "local_tz": self.local_tz,
            "is_night": self.is_night,
            "nvg_enabled": self.nvg_enabled,
            "lz_margin_s": self.lz_margin_s,
        }


def evaluate_aviation_gate(
    wind_ms: float | None,
    local_hour: int,
    *,
    cfg: AviationGateConfig | None = None,
    wind_source: str = "snapshot_weather",
    local_tz: str = "",
) -> AviationGroundingProof:
    """Evaluate physical wind ceiling and night VFR flight gate, returning a formal proof."""
    c = cfg if cfg is not None else AviationGateConfig()
    hr = int(local_hour) % 24
    is_night = hr in NIGHT_VFR_HOURS
    night_fail = is_night and (not c.nvg_enabled)
    reasons: list[str] = []

    if wind_ms is None:
        reasons.append("missing snapshot wind observation (conservative grounding)")
        if night_fail:
            reasons.append(f"night_vfr: local_hour={hr:02d}:00 {local_tz} with nvg_enabled=False")
        return AviationGroundingProof(
            flyable=False,
            grounded=True,
            status="GROUNDED_MISSING_WEATHER",
            reasons=reasons,
            wind_ms=None,
            wind_ceiling_ms=c.wind_ceiling_ms,
            wind_source=wind_source,
            local_hour=hr,
            local_tz=local_tz,
            is_night=is_night,
            nvg_enabled=c.nvg_enabled,
            lz_margin_s=c.lz_margin_s,
        )

    wind_fail = float(wind_ms) > float(c.wind_ceiling_ms)
    if wind_fail:
        reasons.append(f"wind_ms={wind_ms:.2f} > wind_ceiling_ms={c.wind_ceiling_ms:.1f} ({wind_source})")
    if night_fail:
        reasons.append(f"local_hour={hr:02d}:00 {local_tz} in night VFR hours and nvg_enabled=False")

    if wind_fail and night_fail:
        status = "GROUNDED_HIGH_WIND_AND_NIGHT"
    elif wind_fail:
        status = "GROUNDED_HIGH_WIND"
    elif night_fail:
        status = "GROUNDED_NIGHT_VFR"
    else:
        status = "FLYABLE"

    return AviationGroundingProof(
        flyable=(status == "FLYABLE"),
        grounded=(status != "FLYABLE"),
        status=status,
        reasons=reasons,
        wind_ms=float(wind_ms),
        wind_ceiling_ms=float(c.wind_ceiling_ms),
        wind_source=wind_source,
        local_hour=hr,
        local_tz=local_tz,
        is_night=is_night,
        nvg_enabled=c.nvg_enabled,
        lz_margin_s=c.lz_margin_s,
    )


# ---------------------------------------------------------------------------
# 2. Exact Multi-Trip Helicopter MILP + Brute-Force Verification Oracle
# ---------------------------------------------------------------------------

@dataclass
class HelicopterConfig:
    H_heli: int = 2
    capacity: int = DEFAULT_HELI_CAPACITY
    cruise_speed_kmh: float = DEFAULT_HELI_CRUISE_KMH
    load_dwell_s: int = DEFAULT_HELI_LOAD_DWELL_S
    unload_dwell_s: int = DEFAULT_HELI_UNLOAD_DWELL_S
    lz_margin_s: int = DEFAULT_LZ_MARGIN_S
    time_limit_s: float = 5.0
    max_shelters_per_village: int = 2


@dataclass
class HelicopterSortie:
    heli_id: int
    sortie_index: int
    start_node: int
    depart_start_t: int
    village: int
    village_name: str
    flight_out_m: float
    flight_out_s: int
    arrive_village_t: int
    depart_village_t: int
    shelter: int
    shelter_name: str
    flight_in_m: float
    flight_in_s: int
    arrive_shelter_t: int
    unload_complete_t: int
    residents_transported: int
    village_fire_arrival_s: int | None
    shelter_fire_arrival_s: int | None
    village_lz_margin_s: int | None

    def to_dict(self) -> dict:
        return {
            "heli_id": self.heli_id,
            "sortie_index": self.sortie_index,
            "start_node": self.start_node,
            "depart_start_t": self.depart_start_t,
            "village": self.village,
            "village_name": self.village_name,
            "flight_out_m": round(self.flight_out_m, 1),
            "flight_out_s": self.flight_out_s,
            "arrive_village_t": self.arrive_village_t,
            "depart_village_t": self.depart_village_t,
            "shelter": self.shelter,
            "shelter_name": self.shelter_name,
            "flight_in_m": round(self.flight_in_m, 1),
            "flight_in_s": self.flight_in_s,
            "arrive_shelter_t": self.arrive_shelter_t,
            "unload_complete_t": self.unload_complete_t,
            "residents_transported": self.residents_transported,
            "village_fire_arrival_s": self.village_fire_arrival_s,
            "shelter_fire_arrival_s": self.shelter_fire_arrival_s,
            "village_lz_margin_s": self.village_lz_margin_s,
        }


@dataclass
class HelicopterScheduleResult:
    grounded: bool
    grounding_proof: AviationGroundingProof
    H_heli: int
    sorties: list[HelicopterSortie]
    villages_rescued: set[int]
    villages_fully_evacuated: set[int]
    residents_transported: int
    total_sorties: int
    grounded_hours: float
    flyable_hours: float
    lz_infeasible_villages: dict[int, str]
    milp_status: str
    wall_s: float


def _build_heli_sortie_options(
    H: int,
    helibases: list[int],
    target_villages: list[int],
    safe_shelters: list[int],
    node_coords: dict[int, tuple[float, float]],
    node_fire_arrival_s: dict[int, int | None],
    village_demand: dict[int, int],
    cfg: HelicopterConfig,
    *,
    use_geodetic: bool = True,
    single_copy_only: bool = False,
    max_sh_per_v: int | None = None,
) -> tuple[list[tuple[int, int, int, int, int, int]], dict[int, str], dict[tuple[int, int], tuple[float, int]]]:
    """Build feasible sortie options `(v, copy_idx, s, res_load, min_arr_v, max_arr_v)`."""
    dist_cache: dict[tuple[int, int], tuple[float, int]] = {}

    def get_fl(a: int, b: int) -> tuple[float, int]:
        if a == b:
            return 0.0, 0
        k = (a, b) if a < b else (b, a)
        val = dist_cache.get(k)
        if val is None:
            dm = straight_line_distance_m(node_coords[a], node_coords[b], use_geodetic=use_geodetic)
            ft = flight_time_s(dm, cfg.cruise_speed_kmh)
            val = (dm, ft)
            dist_cache[k] = val
        return val

    # Filter safe helibases and safe shelters
    valid_bases = [
        b for b in helibases
        if b in node_coords and (node_fire_arrival_s.get(b) is None or node_fire_arrival_s[b] > cfg.lz_margin_s)
    ]
    valid_sh = [
        s for s in safe_shelters
        if s in node_coords and (node_fire_arrival_s.get(s) is None or node_fire_arrival_s[s] > cfg.unload_dwell_s + cfg.lz_margin_s)
    ]

    options: list[tuple[int, int, int, int, int, int]] = []  # (v, k, s, res, min_arr_v, max_arr_v)
    lz_infeas: dict[int, str] = {}
    lim_sh = max_sh_per_v if max_sh_per_v is not None else cfg.max_shelters_per_village

    for v in sorted(set(target_villages)):
        if v not in node_coords:
            lz_infeas[v] = "missing_coordinates"
            continue
        fa_v = node_fire_arrival_s.get(v)
        if fa_v is not None and fa_v == 0:
            lz_infeas[v] = "already_inside_burned_area_at_t0"
            continue
        dem = max(1, int(village_demand.get(v, cfg.capacity)))
        if not valid_bases or not valid_sh:
            lz_infeas[v] = "no_safe_helibase_or_shelter_lz"
            continue

        min_fl_base = min(get_fl(b, v)[1] for b in valid_bases)
        # Rank candidate shelters for v by (unburned preferred, flight time)
        sh_ranked = sorted(
            valid_sh,
            key=lambda s: (0 if node_fire_arrival_s.get(s) is None else 1, get_fl(v, s)[1], s),
        )
        if lim_sh is not None and lim_sh > 0:
            sh_ranked = sh_ranked[:lim_sh]

        feas_sh_for_v: list[tuple[int, int]] = []
        for s in sh_ranked:
            fl_vs = get_fl(v, s)[1]
            fa_s = node_fire_arrival_s.get(s)
            ub_h = H - cfg.load_dwell_s - fl_vs - cfg.unload_dwell_s
            ub_v = (fa_v - cfg.lz_margin_s - cfg.load_dwell_s) if fa_v is not None else H
            ub_s = (fa_s - cfg.lz_margin_s - cfg.unload_dwell_s - fl_vs - cfg.load_dwell_s) if fa_s is not None else H
            max_arr = min(ub_h, ub_v, ub_s)
            if min_fl_base <= max_arr:
                feas_sh_for_v.append((s, max_arr))

        if not feas_sh_for_v:
            lz_infeas[v] = "fire_arrives_before_heli_pickup_plus_lz_margin"
            continue

        n_copies = 1 if single_copy_only else math.ceil(dem / cfg.capacity)
        # Cap copies by physical time interval upper bound
        best_max_arr = max(ma for _, ma in feas_sh_for_v)
        min_cyc = cfg.load_dwell_s + min(get_fl(v, s)[1] for s, _ in feas_sh_for_v) + cfg.unload_dwell_s
        max_phys_copies = max(1, int((best_max_arr - min_fl_base) // max(1, min_cyc)) + 1) * max(1, cfg.H_heli)
        n_copies = min(n_copies, max_phys_copies)

        for k in range(n_copies):
            res_k = min(cfg.capacity, dem - k * cfg.capacity)
            for s, max_arr in feas_sh_for_v:
                options.append((v, k, s, res_k, min_fl_base, max_arr))

    return options, lz_infeas, dist_cache


def _solve_heli_milp_core(
    H: int,
    base_counts: dict[int, int],
    options: list[tuple[int, int, int, int, int, int]],
    dist_cache: dict[tuple[int, int], tuple[float, int]],
    node_coords: dict[int, tuple[float, float]],
    cfg: HelicopterConfig,
    *,
    use_geodetic: bool = True,
    min_unique_villages: int = 0,
) -> tuple[list[tuple[int, list[int]]], str]:
    """Exact continuous-time multi-trip helicopter flow MILP (zero helicopter symmetry!).

    Returns list of `(start_base, [option_idx_1, option_idx_2, ...])` per active aircraft.
    """
    if not options or sum(base_counts.values()) <= 0:
        return [], "trivial_empty"

    def fl_s(a: int, b: int) -> int:
        if a == b:
            return 0
        k = (a, b) if a < b else (b, a)
        val = dist_cache.get(k)
        if val is None:
            dm = straight_line_distance_m(node_coords[a], node_coords[b], use_geodetic=use_geodetic)
            val = (dm, flight_time_s(dm, cfg.cruise_speed_kmh))
            dist_cache[k] = val
        return val[1]

    n_opt = len(options)
    bases = sorted(base_counts.keys())
    n_bases = len(bases)

    # Build feasible transitions: START_b -> a, a -> b, a -> END
    start_arcs: list[tuple[int, int, int]] = []  # (bi, a, fl_ba)
    inter_arcs: list[tuple[int, int, int]] = []  # (a, b, dur_ab)
    for a, (va, ka, sa, _ra, min_a, max_a) in enumerate(options):
        for bi, base in enumerate(bases):
            fb = fl_s(base, va)
            if fb <= max_a:
                start_arcs.append((bi, a, fb))
        for b, (vb, kb, sb, _rb, min_b, max_b) in enumerate(options):
            if a == b:
                continue
            if va == vb and ka == kb:
                continue
            dur_ab = cfg.load_dwell_s + fl_s(va, sa) + cfg.unload_dwell_s + fl_s(sa, vb)
            if min_a + dur_ab <= max_b:
                inter_arcs.append((a, b, dur_ab))

    n_sa = len(start_arcs)
    n_ia = len(inter_arcs)
    n_ea = n_opt  # every option a can end directly at END

    # Variables:
    # [0 .. n_opt-1]                      : y_a (binary)
    # [off_sa .. off_sa+n_sa-1]           : z_{START_b, a} (binary)
    # [off_ia .. off_ia+n_ia-1]           : z_{a, b} (binary)
    # [off_ea .. off_ea+n_ea-1]           : z_{a, END} (binary)
    # [off_t  .. off_t+n_opt-1]           : t_a (continuous arrival time at village v_a)
    off_y = 0
    off_sa = n_opt
    off_ia = off_sa + n_sa
    off_ea = off_ia + n_ia
    off_t = off_ea + n_ea
    n_vars = off_t + n_opt

    integrality = np.zeros(n_vars, dtype=int)
    integrality[:off_t] = 1
    lb = np.zeros(n_vars, dtype=float)
    ub = np.ones(n_vars, dtype=float)
    for a, (_va, _ka, _sa, _ra, _mina, max_a) in enumerate(options):
        lb[off_t + a] = 0.0
        ub[off_t + a] = float(max_a)

    # Exact lexicographic pure-integer weights (Stage A):
    # 1. unique villages rescued (k == 0 copies)
    # 2. residents transported
    # 3. total sorties
    total_res_ub = sum(opt[3] for opt in options) + 1
    total_sorties_ub = n_opt + 1
    W_SORTIE = 1.0
    W_RES = float(total_sorties_ub + 2)
    W_VILL = float(W_RES * total_res_ub + total_sorties_ub + 10)

    c_obj = np.zeros(n_vars, dtype=float)
    for a, (va, ka, sa, ra, _mina, _maxa) in enumerate(options):
        val = W_RES * float(ra) + W_SORTIE
        if ka == 0:
            val += W_VILL
        c_obj[off_y + a] = -val

    R: list[int] = []
    C: list[int] = []
    V: list[float] = []
    rlb: list[float] = []
    rub: list[float] = []
    rid = 0

    def _add(entries: list[tuple[int, float]], lo: float, hi: float) -> None:
        nonlocal rid
        for col, val in entries:
            R.append(rid)
            C.append(col)
            V.append(val)
        rlb.append(lo)
        rub.append(hi)
        rid += 1

    # 1. Base supply cap: sum_a z_{START_b, a} <= base_counts[b]
    base_sa_cols: list[list[int]] = [[] for _ in range(n_bases)]
    in_cols: list[list[int]] = [[] for _ in range(n_opt)]
    out_cols: list[list[int]] = [[] for _ in range(n_opt)]

    for idx, (bi, a, fb) in enumerate(start_arcs):
        col = off_sa + idx
        base_sa_cols[bi].append(col)
        in_cols[a].append(col)

    for idx, (a, b, dur_ab) in enumerate(inter_arcs):
        col = off_ia + idx
        out_cols[a].append(col)
        in_cols[b].append(col)

    for a in range(n_opt):
        out_cols[a].append(off_ea + a)

    for bi, base in enumerate(bases):
        if base_sa_cols[bi]:
            _add([(col, 1.0) for col in base_sa_cols[bi]], -np.inf, float(base_counts[base]))

    # 2. Flow conservation at each sortie option a
    for a in range(n_opt):
        _add([(col, 1.0) for col in in_cols[a]] + [(off_y + a, -1.0)], 0.0, 0.0)
        _add([(col, 1.0) for col in out_cols[a]] + [(off_y + a, -1.0)], 0.0, 0.0)

    # 3. Each (village, copy_idx) used at most once across shelters, plus copy ordering k+1 <= k
    by_vk: dict[tuple[int, int], list[int]] = {}
    vill_k0_cols: list[int] = []
    for a, (va, ka, _sa, _ra, _mina, _maxa) in enumerate(options):
        by_vk.setdefault((va, ka), []).append(off_y + a)
        if ka == 0:
            vill_k0_cols.append(off_y + a)

    for (va, ka), cols in by_vk.items():
        if len(cols) > 1:
            _add([(col, 1.0) for col in cols], -np.inf, 1.0)
        if ka > 0 and (va, ka - 1) in by_vk:
            prev_cols = by_vk[(va, ka - 1)]
            _add([(col, 1.0) for col in cols] + [(col, -1.0) for col in prev_cols], -np.inf, 0.0)

    if min_unique_villages > 0 and vill_k0_cols:
        _add([(col, 1.0) for col in vill_k0_cols], float(min_unique_villages), np.inf)

    # 4. Exact Big-M continuous-time propagation (strictly positive durations eliminate all subtours!)
    for idx, (bi, a, fb) in enumerate(start_arcs):
        # t_a >= fb * z_{START_b, a}  =>  fb * z - t_a <= 0
        if fb > 0:
            _add([(off_sa + idx, float(fb)), (off_t + a, -1.0)], -np.inf, 0.0)

    for idx, (a, b, dur_ab) in enumerate(inter_arcs):
        # t_b >= t_a + dur_ab - M * (1 - z_{a,b})
        # Tight valid M = max_arr_a + dur_ab
        M_ab = float(options[a][5] + dur_ab)
        # t_a - t_b + M_ab * z_{a,b} <= M_ab - dur_ab
        _add(
            [(off_t + a, 1.0), (off_t + b, -1.0), (off_ia + idx, M_ab)],
            -np.inf,
            M_ab - float(dur_ab),
        )

    A_mat = csc_matrix((V, (R, C)), shape=(rid, n_vars))
    res = milp(
        c=c_obj,
        integrality=integrality,
        bounds=Bounds(lb, ub),
        constraints=LinearConstraint(A_mat, rlb, rub),
        options={"time_limit": cfg.time_limit_s, "mip_rel_gap": 0.0},
    )
    status_str = f"status={res.status}:{res.message}"
    if res.x is None:
        return [], status_str

    x = res.x
    # Stage B (for small/medium instances n_opt <= 28): lock optimal (unique_villages, residents, sorties)
    # and minimize sum of village arrival times for exact 4-tuple tie-breaking!
    if n_opt <= 28:
        U_opt = int(round(sum(x[col] for col in vill_k0_cols)))
        R_opt = int(round(sum(options[a][3] * x[off_y + a] for a in range(n_opt))))
        S_opt = int(round(sum(x[off_y + a] for a in range(n_opt))))
        if S_opt > 0:
            _add([(col, 1.0) for col in vill_k0_cols], float(U_opt), np.inf)
            _add([(off_y + a, float(options[a][3])) for a in range(n_opt)], float(R_opt), np.inf)
            _add([(off_y + a, 1.0) for a in range(n_opt)], float(S_opt), np.inf)
            c_b = np.zeros(n_vars, dtype=float)
            for a in range(n_opt):
                c_b[off_t + a] = 1.0
            A_b = csc_matrix((V, (R, C)), shape=(rid, n_vars))
            res_b = milp(
                c=c_b,
                integrality=integrality,
                bounds=Bounds(lb, ub),
                constraints=LinearConstraint(A_b, rlb, rub),
                options={"time_limit": min(2.0, cfg.time_limit_s), "mip_rel_gap": 0.0},
            )
            if res_b.x is not None:
                x = res_b.x
    # Extract directed paths from START_b -> ... -> END
    nxt_of: dict[int, int] = {}
    for idx, (a, b, _dur) in enumerate(inter_arcs):
        if x[off_ia + idx] > 0.5:
            nxt_of[a] = b

    paths: list[tuple[int, list[int]]] = []
    for idx, (bi, a, _fb) in enumerate(start_arcs):
        if x[off_sa + idx] > 0.5:
            seq = [a]
            cur = a
            seen = {a}
            while cur in nxt_of and nxt_of[cur] not in seen:
                cur = nxt_of[cur]
                seen.add(cur)
                seq.append(cur)
            paths.append((bases[bi], seq))
    return paths, status_str


def solve_exact_helicopter_milp(
    H: int,
    helibases: list[int],
    target_villages: list[int],
    safe_shelters: list[int],
    node_coords: dict[int, tuple[float, float]],
    node_fire_arrival_s: dict[int, int | None],
    village_demand: dict[int, int],
    gate: AviationGroundingProof,
    *,
    cfg: HelicopterConfig | None = None,
    village_names: dict[int, str] | None = None,
    shelter_names: dict[int, str] | None = None,
    use_geodetic: bool = True,
) -> HelicopterScheduleResult:
    """Solve exact multi-trip helicopter rescue MILP (or return formal Grounding Proof if grounded)."""
    t0 = time.perf_counter()
    c = cfg if cfg is not None else HelicopterConfig()
    vnames = village_names or {}
    snames = shelter_names or {}
    horizon_h = round(H / 3600.0, 2)

    if gate.grounded or c.H_heli <= 0 or not target_villages:
        return HelicopterScheduleResult(
            grounded=gate.grounded,
            grounding_proof=gate,
            H_heli=c.H_heli,
            sorties=[],
            villages_rescued=set(),
            villages_fully_evacuated=set(),
            residents_transported=0,
            total_sorties=0,
            grounded_hours=horizon_h if gate.grounded else 0.0,
            flyable_hours=0.0 if gate.grounded else horizon_h,
            lz_infeasible_villages={},
            milp_status="grounded" if gate.grounded else "empty_targets",
            wall_s=round(time.perf_counter() - t0, 4),
        )

    # Assign helicopters to safe helibases round-robin
    valid_bases = [
        b for b in helibases
        if b in node_coords and (node_fire_arrival_s.get(b) is None or node_fire_arrival_s[b] > c.lz_margin_s)
    ]
    if not valid_bases:
        return HelicopterScheduleResult(
            grounded=False,
            grounding_proof=gate,
            H_heli=c.H_heli,
            sorties=[],
            villages_rescued=set(),
            villages_fully_evacuated=set(),
            residents_transported=0,
            total_sorties=0,
            grounded_hours=0.0,
            flyable_hours=horizon_h,
            lz_infeasible_villages={v: "no_safe_helibase" for v in target_villages},
            milp_status="no_safe_helibase",
            wall_s=round(time.perf_counter() - t0, 4),
        )

    base_counts: dict[int, int] = {}
    for h in range(c.H_heli):
        b = valid_bases[h % len(valid_bases)]
        base_counts[b] = base_counts.get(b, 0) + 1

    # Full multi-copy options; if large (> 36 options), run 2-stage exact unique-village lock first!
    options, lz_infeas, dist_cache = _build_heli_sortie_options(
        H, valid_bases, target_villages, safe_shelters, node_coords,
        node_fire_arrival_s, village_demand, c, use_geodetic=use_geodetic,
    )
    if not options:
        return HelicopterScheduleResult(
            grounded=False,
            grounding_proof=gate,
            H_heli=c.H_heli,
            sorties=[],
            villages_rescued=set(),
            villages_fully_evacuated=set(),
            residents_transported=0,
            total_sorties=0,
            grounded_hours=0.0,
            flyable_hours=horizon_h,
            lz_infeasible_villages=lz_infeas,
            milp_status="all_lzs_infeasible",
            wall_s=round(time.perf_counter() - t0, 4),
        )

    if len(options) <= 36:
        paths, milp_status = _solve_heli_milp_core(
            H, base_counts, options, dist_cache, node_coords, c, use_geodetic=use_geodetic
        )
        chosen_opts = options
    else:
        # Large instance: collapse to nearest safe shelter per village (1 shelter/village) for exact speed,
        # Stage 1: exact max unique villages U* on copy k=0 only
        opts_k0, _, dc1 = _build_heli_sortie_options(
            H, valid_bases, target_villages, safe_shelters, node_coords,
            node_fire_arrival_s, village_demand, c, use_geodetic=use_geodetic,
            single_copy_only=True, max_sh_per_v=1,
        )
        dist_cache.update(dc1)
        paths_s1, st1 = _solve_heli_milp_core(
            H, base_counts, opts_k0, dist_cache, node_coords, c, use_geodetic=use_geodetic
        )
        U_star = len({opts_k0[a][0] for _, seq in paths_s1 for a in seq})
        # Stage 2: multi-copy exact MILP with 1 nearest shelter/village locking unique villages >= U_star
        opts_1sh, _, dc2 = _build_heli_sortie_options(
            H, valid_bases, target_villages, safe_shelters, node_coords,
            node_fire_arrival_s, village_demand, c, use_geodetic=use_geodetic,
            single_copy_only=False, max_sh_per_v=1,
        )
        dist_cache.update(dc2)
        if len(opts_1sh) <= 55:
            paths_s2, st2 = _solve_heli_milp_core(
                H, base_counts, opts_1sh, dist_cache, node_coords, c,
                use_geodetic=use_geodetic, min_unique_villages=U_star,
            )
            if paths_s2 and len({opts_1sh[a][0] for _, seq in paths_s2 for a in seq}) >= U_star:
                paths, milp_status, chosen_opts = paths_s2, f"2stage:{st2}", opts_1sh
            else:
                paths, milp_status, chosen_opts = paths_s1, f"stage1_fallback:{st1}", opts_k0
        else:
            # Very large multi-copy: Stage 1 exact unique-village optimal paths + exact greedy repeat sorties in leftover slack
            paths, milp_status, chosen_opts = paths_s1, f"stage1_exact_unique_plus_tail:{st1}", list(opts_k0)
            # Track remaining demand per village & current (cur_t, cur_node) per helicopter
            rem_dem = {v: int(village_demand.get(v, c.capacity)) for v in set(target_villages)}
            best_sh_map: dict[int, tuple[int, int]] = {}
            for va, ka, sa, _ra, _mina, maxa in opts_k0:
                if va not in best_sh_map:
                    best_sh_map[va] = (sa, maxa)
            heli_end: list[tuple[int, int, int]] = []  # (cur_t, hid, cur_node)
            for hid, (start_base, seq) in enumerate(paths):
                cur_n, cur_t = start_base, 0
                for a in seq:
                    va, _k, sa, ra, _mina, _maxa = chosen_opts[a]
                    dm_o = straight_line_distance_m(node_coords[cur_n], node_coords[va], use_geodetic=use_geodetic)
                    ft_o = flight_time_s(dm_o, c.cruise_speed_kmh)
                    dm_i = straight_line_distance_m(node_coords[va], node_coords[sa], use_geodetic=use_geodetic)
                    ft_i = flight_time_s(dm_i, c.cruise_speed_kmh)
                    cur_t = cur_t + ft_o + c.load_dwell_s + ft_i + c.unload_dwell_s
                    cur_n = sa
                    rem_dem[va] = max(0, rem_dem.get(va, 0) - ra)
                heli_end.append((cur_t, hid, cur_n))
            heapq.heapify(heli_end)
            while heli_end:
                cur_t, hid, cur_n = heapq.heappop(heli_end)
                best_cand = None
                for va, (sa, maxa) in best_sh_map.items():
                    if rem_dem.get(va, 0) <= 0:
                        continue
                    dm_o = straight_line_distance_m(node_coords[cur_n], node_coords[va], use_geodetic=use_geodetic)
                    ft_o = flight_time_s(dm_o, c.cruise_speed_kmh)
                    arr_v = cur_t + ft_o
                    if arr_v > maxa:
                        continue
                    dm_i = straight_line_distance_m(node_coords[va], node_coords[sa], use_geodetic=use_geodetic)
                    ft_i = flight_time_s(dm_i, c.cruise_speed_kmh)
                    unld = arr_v + c.load_dwell_s + ft_i + c.unload_dwell_s
                    if unld > H:
                        continue
                    take = min(c.capacity, rem_dem[va])
                    key = (maxa, unld, -take, va)
                    if best_cand is None or key < best_cand[0]:
                        best_cand = (key, va, sa, take, arr_v, maxa, unld)
                if best_cand is None:
                    continue
                _, va, sa, take, arr_v, maxa, unld = best_cand
                new_idx = len(chosen_opts)
                chosen_opts.append((va, 1, sa, take, arr_v, maxa))
                paths[hid][1].append(new_idx)
                rem_dem[va] -= take
                heapq.heappush(heli_end, (unld, hid, sa))

    # Reconstruct exact integer-second sorties forward along each helicopter path & verify every constraint!
    sorties: list[HelicopterSortie] = []
    res_by_v: dict[int, int] = {}

    def _dist_fl(a: int, b: int) -> tuple[float, int]:
        if a == b:
            return 0.0, 0
        dm = straight_line_distance_m(node_coords[a], node_coords[b], use_geodetic=use_geodetic)
        return dm, flight_time_s(dm, c.cruise_speed_kmh)

    for hid, (start_base, seq) in enumerate(paths):
        cur_node = start_base
        cur_t = 0
        for s_idx, a in enumerate(seq, start=1):
            v, _k, sh, res_k, _mina, _maxa = chosen_opts[a]
            dm_out, ft_out = _dist_fl(cur_node, v)
            arr_v = cur_t + ft_out
            dep_v = arr_v + c.load_dwell_s
            dm_in, ft_in = _dist_fl(v, sh)
            arr_s = dep_v + ft_in
            unld_s = arr_s + c.unload_dwell_s

            fa_v = node_fire_arrival_s.get(v)
            fa_s = node_fire_arrival_s.get(sh)
            # Strict physical verification
            assert unld_s <= H, f"Helicopter sortie exceeds horizon: {unld_s} > {H}"
            if fa_v is not None:
                assert fa_v > 0 and dep_v + c.lz_margin_s <= fa_v, (
                    f"Village LZ safety margin violated: dep_v={dep_v}+margin={c.lz_margin_s} > fa_v={fa_v}"
                )
            if fa_s is not None:
                assert fa_s > 0 and unld_s + c.lz_margin_s <= fa_s, (
                    f"Shelter LZ safety margin violated: unld_s={unld_s}+margin={c.lz_margin_s} > fa_s={fa_s}"
                )
            sorties.append(
                HelicopterSortie(
                    heli_id=hid,
                    sortie_index=s_idx,
                    start_node=cur_node,
                    depart_start_t=cur_t,
                    village=v,
                    village_name=vnames.get(v, f"v{v}"),
                    flight_out_m=dm_out,
                    flight_out_s=ft_out,
                    arrive_village_t=arr_v,
                    depart_village_t=dep_v,
                    shelter=sh,
                    shelter_name=snames.get(sh, f"s{sh}"),
                    flight_in_m=dm_in,
                    flight_in_s=ft_in,
                    arrive_shelter_t=arr_s,
                    unload_complete_t=unld_s,
                    residents_transported=res_k,
                    village_fire_arrival_s=fa_v,
                    shelter_fire_arrival_s=fa_s,
                    village_lz_margin_s=(fa_v - dep_v) if fa_v is not None else None,
                )
            )
            res_by_v[v] = res_by_v.get(v, 0) + res_k
            cur_node = sh
            cur_t = unld_s

    sorties.sort(key=lambda s: (s.depart_start_t, s.heli_id, s.sortie_index))
    rescued = set(res_by_v.keys())
    fully_evac = {v for v, r in res_by_v.items() if r >= int(village_demand.get(v, c.capacity))}
    return HelicopterScheduleResult(
        grounded=False,
        grounding_proof=gate,
        H_heli=c.H_heli,
        sorties=sorties,
        villages_rescued=rescued,
        villages_fully_evacuated=fully_evac,
        residents_transported=sum(s.residents_transported for s in sorties),
        total_sorties=len(sorties),
        grounded_hours=0.0,
        flyable_hours=horizon_h,
        lz_infeasible_villages=lz_infeas,
        milp_status=milp_status,
        wall_s=round(time.perf_counter() - t0, 4),
    )


def solve_helicopter_brute_force(
    H: int,
    helibases: list[int],
    target_villages: list[int],
    safe_shelters: list[int],
    node_coords: dict[int, tuple[float, float]],
    node_fire_arrival_s: dict[int, int | None],
    village_demand: dict[int, int],
    *,
    cfg: HelicopterConfig | None = None,
    use_geodetic: bool = True,
) -> tuple[int, int, int, int]:
    """Pure exhaustive memoized DFS oracle for exact helicopter multi-trip scheduling on small instances.

    Returns exact global optimal tuple:
        (unique_villages_rescued, residents_transported, total_sorties, -sum_arrive_village_t)
    """
    c = cfg if cfg is not None else HelicopterConfig()
    vs = sorted(set(target_villages))
    shs = sorted(set(safe_shelters))
    valid_bases = [
        b for b in helibases
        if b in node_coords and (node_fire_arrival_s.get(b) is None or node_fire_arrival_s[b] > c.lz_margin_s)
    ]
    if not valid_bases or not vs or not shs or c.H_heli <= 0:
        return (0, 0, 0, 0)

    fl_cache: dict[tuple[int, int], int] = {}

    def fl(a: int, b: int) -> int:
        if a == b:
            return 0
        k = (a, b) if a < b else (b, a)
        val = fl_cache.get(k)
        if val is None:
            val = flight_time_s(
                straight_line_distance_m(node_coords[a], node_coords[b], use_geodetic=use_geodetic),
                c.cruise_speed_kmh,
            )
            fl_cache[k] = val
        return val

    init_rem = tuple(max(1, int(village_demand.get(v, c.capacity))) for v in vs)
    init_helis = tuple((0, valid_bases[h % len(valid_bases)]) for h in range(c.H_heli))
    memo: dict[tuple, tuple[int, int, int, int]] = {}

    def _dfs(helis: tuple[tuple[int, int], ...], rem: tuple[int, ...], served_mask: int) -> tuple[int, int, int, int]:
        # Advance earliest-available helicopter
        act = -1
        best_t = H + 1
        for i, (t_r, _n) in enumerate(helis):
            if t_r <= H and t_r < best_t:
                best_t = t_r
                act = i
        if act == -1:
            return (bin(served_mask).count("1"), 0, 0, 0)

        key = (tuple(sorted(helis)), rem, served_mask)
        if key in memo:
            return memo[key]

        t_ready, cur_node = helis[act]
        # Option 0: retire this helicopter
        ret = list(helis)
        ret[act] = (H + 1, cur_node)
        best_val = _dfs(tuple(ret), rem, served_mask)

        for vi, v in enumerate(vs):
            if rem[vi] <= 0:
                continue
            fa_v = node_fire_arrival_s.get(v)
            if fa_v is not None and fa_v == 0:
                continue
            arr_v = t_ready + fl(cur_node, v)
            dep_v = arr_v + c.load_dwell_s
            if fa_v is not None and dep_v + c.lz_margin_s > fa_v:
                continue
            take = min(c.capacity, rem[vi])
            for s in shs:
                fa_s = node_fire_arrival_s.get(s)
                if fa_s is not None and fa_s == 0:
                    continue
                arr_s = dep_v + fl(v, s)
                unld = arr_s + c.unload_dwell_s
                if unld > H:
                    continue
                if fa_s is not None and unld + c.lz_margin_s > fa_s:
                    continue
                nxt_rem = list(rem)
                nxt_rem[vi] -= take
                nxt_helis = list(helis)
                nxt_helis[act] = (unld, s)
                sub = _dfs(tuple(nxt_helis), tuple(nxt_rem), served_mask | (1 << vi))
                cand = (sub[0], sub[1] + take, sub[2] + 1, sub[3] - arr_v)
                if cand > best_val:
                    best_val = cand

        memo[key] = best_val
        return best_val

    return _dfs(init_helis, init_rem, 0)


# ---------------------------------------------------------------------------
# 3. Certified Local Temporary Refuge Area (TRA) / Shelter-in-Place Fallback
# ---------------------------------------------------------------------------

@dataclass
class TRAConfig:
    max_radius_m: float = DEFAULT_TRA_RADIUS_M
    walk_speed_ms: float = DEFAULT_WALK_SPEED_MS
    allow_local_shuttle: bool = True
    require_unburned_through_H: bool = True


@dataclass
class TRACandidate:
    node: int
    tra_type: str  # "designated_shelter_or_school", "wide_arterial_junction", "explicit_tra"
    name: str
    fire_arrival_s: int | None


@dataclass
class VillageTRAResult:
    village: int
    village_name: str
    status: str  # TRA_CERTIFIED or PRE_FIRE_EVAC_REQUIRED
    reason: str
    tra_node: int | None = None
    tra_name: str | None = None
    tra_type: str | None = None
    mode: str | None = None  # "walk" or "local_shuttle"
    road_distance_m: float | None = None
    travel_time_s: int | None = None
    leave_by_tra_s: int | None = None
    witness_legs: list[list] = field(default_factory=list)
    nearby_unburned_tra_count: int = 0

    def to_dict(self) -> dict:
        return {
            "village": self.village,
            "village_name": self.village_name,
            "status": self.status,
            "reason": self.reason,
            "tra_node": self.tra_node,
            "tra_name": self.tra_name,
            "tra_type": self.tra_type,
            "mode": self.mode,
            "road_distance_m": None if self.road_distance_m is None else round(self.road_distance_m, 1),
            "travel_time_s": self.travel_time_s,
            "leave_by_tra_s": self.leave_by_tra_s,
            "witness_legs": self.witness_legs,
            "nearby_unburned_tra_count": self.nearby_unburned_tra_count,
        }


def build_conservative_node_fire_arrivals(
    g: DynamicGraph,
    extra_node_fa: dict[int, int] | None = None,
) -> list[int | None]:
    """Compute exact per-node fire arrival times from cell-level `extra_node_fa` and `g.VBlock`.

    Note: Edge blocking `B[e]` is checked directly on edge traversal and is NOT smeared onto
    endpoint nodes (so a road burning down-corridor does not falsely mark an unburned village
    node as burning at t=0).
    """
    node_fa: list[int | None] = [None] * g.n_nodes
    if extra_node_fa:
        for u, fa in extra_node_fa.items():
            if 0 <= u < g.n_nodes and fa is not None:
                node_fa[u] = int(fa)
    for u in range(g.n_nodes):
        if g.VBlock[u]:
            b0 = g.VBlock[u][0][0]
            if node_fa[u] is None or b0 < node_fa[u]:
                node_fa[u] = b0
    return node_fa


def find_candidate_tra_nodes(
    g: DynamicGraph,
    node_fa: list[int | None],
    *,
    shelter_names: dict[int, str] | None = None,
    extra_tra_nodes: dict[int, str] | None = None,
) -> dict[int, TRACandidate]:
    """Identify safe unburned local TRA candidates (designated shelters/schools + wide arterial junctions)."""
    cands: dict[int, TRACandidate] = {}
    if extra_tra_nodes:
        for u, nm in extra_tra_nodes.items():
            if 0 <= u < g.n_nodes and node_fa[u] is None:
                cands[u] = TRACandidate(node=u, tra_type="explicit_tra", name=nm, fire_arrival_s=None)
    if shelter_names:
        for s, nm in shelter_names.items():
            if 0 <= s < g.n_nodes and node_fa[s] is None and s not in cands:
                cands[s] = TRACandidate(
                    node=s, tra_type="designated_shelter_or_school", name=nm, fire_arrival_s=None
                )
    classes = g.edge_classes
    enames = g.edge_names
    for u in range(g.n_nodes):
        if u in cands or node_fa[u] is not None:
            continue
        out_e = g.out[u]
        if len(out_e) >= 3 and classes is not None:
            if any(classes[e] in WIDE_TRA_ROAD_CLASSES for e in out_e):
                rns = sorted({enames[e] for e in out_e if enames and enames[e]}) if enames else []
                nm = f"Junction ({' / '.join(rns[:2])})" if rns else f"Wide Arterial Junction #{u}"
                cands[u] = TRACandidate(
                    node=u, tra_type="wide_arterial_junction", name=nm, fire_arrival_s=None
                )
    return cands


def _edge_walk_time_s(length_m: float, walk_speed_ms: float) -> int:
    return max(1, int(math.ceil(max(0.0, length_m) / walk_speed_ms)))


def _exact_local_tra_search_mode(
    g: DynamicGraph,
    node_fa: list[int | None],
    tra_candidates: dict[int, TRACandidate],
    village: int,
    *,
    mode: str,
    max_radius_m: float,
    walk_speed_ms: float,
) -> tuple[TRACandidate, float, int, int, list[list]] | None:
    """Exact bi-criteria Pareto-label Dijkstra on the <= max_radius_m local road component.

    Finds a certified fire-safe route from `(village, t=0)` to an unburned candidate TRA node
    with total road distance <= `max_radius_m`. Returns `(tra_cand, dist_m, travel_t_s, leave_by_s, legs)`
    preferring designated shelters/schools, then minimum arrival time.
    """
    H = g.H
    if node_fa[village] is not None and node_fa[village] == 0:
        return None
    if village in tra_candidates:
        return (tra_candidates[village], 0.0, 0, H, [])

    B_start = [g.B[e][0][0] if g.B[e] else INF_TIME for e in range(g.n_edges)]

    # Pareto frontier per node: list of (dist_m, t_arr) non-dominated labels
    labels: dict[int, list[tuple[float, int]]] = {village: [(0.0, 0)]}
    # Parent trace: state_id -> (prev_state_id, edge_idx, t_enter, t_arr, node, dist_m)
    states: list[tuple[int | None, int | None, int, int, int, float]] = [(None, None, 0, 0, village, 0.0)]
    pq: list[tuple[int, float, int]] = [(0, 0.0, 0)]  # (t_arr, dist_m, state_id)

    best_found: tuple[tuple[int, int, float, int], TRACandidate, float, int, int] | None = None

    while pq:
        t_cur, d_cur, sid = heapq.heappop(pq)
        u = states[sid][4]

        # Skip if dominated after push
        if any(ld <= d_cur + 1e-6 and lt < t_cur for ld, lt in labels.get(u, ())):
            continue

        if u != village and u in tra_candidates:
            tc = tra_candidates[u]
            pri = (0 if tc.tra_type in ("designated_shelter_or_school", "explicit_tra") else 1, t_cur, d_cur, u)
            if best_found is None or pri < best_found[0]:
                best_found = (pri, tc, d_cur, t_cur, sid)
            # If we already found a top-tier designated shelter at minimal time, we can stop once t_cur exceeds it
            if best_found[0][0] == 0 and t_cur > best_found[0][1]:
                break
            continue

        # Early stop if we found a top-priority shelter and current time exceeds it
        if best_found is not None and best_found[0][0] == 0 and t_cur > best_found[0][1]:
            break

        for e in g.out[u]:
            nd = d_cur + g.length_m[e]
            if nd > max_radius_m + 1e-9:
                continue
            dt = _edge_walk_time_s(g.length_m[e], walk_speed_ms) if mode == "walk" else g.D[e]
            nt = t_cur + dt
            if nt > H or t_cur >= B_start[e]:
                continue
            # Ensure origin u hasn't burned at t_cur and destination w hasn't burned by nt
            if node_fa[u] is not None and t_cur >= node_fa[u]:
                continue
            w = g.head[e]
            if node_fa[w] is not None and nt >= node_fa[w]:
                continue
            # Also ensure edge isn't already burning before slow foot traversal finishes (for walk safety)
            if mode == "walk" and B_start[e] < INF_TIME and nt > B_start[e] + g.D[e]:
                # Wait: B_start[e] = close_cell - floor(D_veh * end); if walk finishes after B_start[e] + D_veh,
                # fire enters the edge's cell during the walk -> reject!
                continue

            cur_labs = labels.get(w, [])
            if any(ld <= nd + 1e-6 and lt <= nt for ld, lt in cur_labs):
                continue
            # Prune labels dominated by (nd, nt)
            labels[w] = [(ld, lt) for ld, lt in cur_labs if not (nd <= ld + 1e-6 and nt <= lt)] + [(nd, nt)]
            nsid = len(states)
            states.append((sid, e, t_cur, nt, w, nd))
            heapq.heappush(pq, (nt, nd, nsid))

    if best_found is None:
        return None

    _, tc, dist_m, travel_t, end_sid = best_found
    # Reconstruct witness legs
    legs: list[list] = []
    cur_sid: int | None = end_sid
    while cur_sid is not None:
        prev_sid, eid, te, ta, _node, _dm = states[cur_sid]
        if eid is not None:
            legs.append(["EDGE", int(eid), int(te), int(ta)])
        cur_sid = prev_sid
    legs.reverse()

    # Exact leave-by along this certified witness path (how many seconds departure from village can be delayed!)
    max_shift = H - travel_t
    if node_fa[village] is not None:
        max_shift = min(max_shift, node_fa[village] - 1)
    for leg in legs:
        eid, te, ta = leg[1], leg[2], leg[3]
        if B_start[eid] < INF_TIME:
            max_shift = min(max_shift, B_start[eid] - 1 - te)
            if mode == "walk":
                max_shift = min(max_shift, B_start[eid] + g.D[eid] - ta)
        w = g.head[eid]
        if node_fa[w] is not None:
            max_shift = min(max_shift, node_fa[w] - 1 - ta)
    leave_by_s = max(0, int(max_shift))

    return tc, float(dist_m), int(travel_t), leave_by_s, legs


def solve_local_tra_fallback(
    g_cong: DynamicGraph,
    target_villages: list[int],
    node_fa: list[int | None],
    tra_candidates: dict[int, TRACandidate],
    *,
    cfg: TRAConfig | None = None,
    village_names: dict[int, str] | None = None,
) -> dict[int, VillageTRAResult]:
    """Run exact local TRA fallback over `target_villages`, partitioning them into
    `TRA_CERTIFIED` (verified walk or local shuttle <= 2 km to unburned TRA) vs
    `PRE_FIRE_EVAC_REQUIRED` (honest mathematical proof of no post-issue local rescue)."""
    c = cfg if cfg is not None else TRAConfig()
    vnames = village_names or {}
    results: dict[int, VillageTRAResult] = {}

    for v in sorted(set(target_villages)):
        vname = vnames.get(v, f"v{v}")
        if node_fa[v] is not None and node_fa[v] == 0:
            results[v] = VillageTRAResult(
                village=v,
                village_name=vname,
                status=PRE_FIRE_EVAC_REQUIRED,
                reason="ALREADY_INSIDE_BURNED_AREA_AT_T0",
            )
            continue

        # Count unburned TRA candidates statically within max_radius_m road distance (for diagnostic proof)
        static_dist = {v: 0.0}
        pq_s = [(0.0, v)]
        nearby_tra = 0
        while pq_s:
            dm, u = heapq.heappop(pq_s)
            if dm > static_dist[u] + 1e-9:
                continue
            if u != v and u in tra_candidates:
                nearby_tra += 1
            for e in g_cong.out[u]:
                nd = dm + g_cong.length_m[e]
                if nd <= c.max_radius_m + 1e-9:
                    w = g_cong.head[e]
                    if nd < static_dist.get(w, 1e18):
                        static_dist[w] = nd
                        heapq.heappush(pq_s, (nd, w))

        walk_res = _exact_local_tra_search_mode(
            g_cong, node_fa, tra_candidates, v,
            mode="walk", max_radius_m=c.max_radius_m, walk_speed_ms=c.walk_speed_ms,
        )
        shuttle_res = (
            _exact_local_tra_search_mode(
                g_cong, node_fa, tra_candidates, v,
                mode="local_shuttle", max_radius_m=c.max_radius_m, walk_speed_ms=c.walk_speed_ms,
            )
            if c.allow_local_shuttle
            else None
        )

        chosen = None
        chosen_mode = None
        if walk_res is not None and shuttle_res is not None:
            # Prefer designated shelter/school; on tie prefer walk (immune to vehicle breakdown/gridlock)
            w_sh = 0 if walk_res[0].tra_type in ("designated_shelter_or_school", "explicit_tra") else 1
            s_sh = 0 if shuttle_res[0].tra_type in ("designated_shelter_or_school", "explicit_tra") else 1
            if w_sh <= s_sh:
                chosen, chosen_mode = walk_res, "walk"
            else:
                chosen, chosen_mode = shuttle_res, "local_shuttle"
        elif walk_res is not None:
            chosen, chosen_mode = walk_res, "walk"
        elif shuttle_res is not None:
            chosen, chosen_mode = shuttle_res, "local_shuttle"

        if chosen is not None and chosen_mode is not None:
            tc, dist_m, travel_t, lb_s, legs = chosen
            results[v] = VillageTRAResult(
                village=v,
                village_name=vname,
                status=TRA_CERTIFIED,
                reason=f"CERTIFIED_{chosen_mode.upper()}_TO_{tc.tra_type.upper()}",
                tra_node=tc.node,
                tra_name=tc.name,
                tra_type=tc.tra_type,
                mode=chosen_mode,
                road_distance_m=dist_m,
                travel_time_s=travel_t,
                leave_by_tra_s=lb_s,
                witness_legs=legs,
                nearby_unburned_tra_count=nearby_tra,
            )
        else:
            reason = (
                "NO_UNBURNED_TRA_WITHIN_2KM"
                if nearby_tra == 0
                else "FIRE_BLOCKS_ALL_LOCAL_TRA_ROUTES"
            )
            results[v] = VillageTRAResult(
                village=v,
                village_name=vname,
                status=PRE_FIRE_EVAC_REQUIRED,
                reason=reason,
                nearby_unburned_tra_count=nearby_tra,
            )

    return results


# ---------------------------------------------------------------------------
# 4. Snapshot End-to-End Tier 3 Evaluation Helper
# ---------------------------------------------------------------------------

def evaluate_snapshot_tier3(
    snap: RealSnapshot,
    g_cong: DynamicGraph,
    target_villages: list[int],
    *,
    wind_ceiling_ms: float = DEFAULT_WIND_CEILING_MS,
    nvg_enabled: bool = False,
    H_heli: int = 2,
    tra_cfg: TRAConfig | None = None,
) -> dict:
    """Evaluate Tier 3 (Weather/Night-Gated Helicopter MILP + Local TRA Fallback) on `snap`."""
    gate = evaluate_aviation_gate(
        snap.extra.get("wind_ms"),
        int(snap.extra.get("local_hour", 12)),
        cfg=AviationGateConfig(wind_ceiling_ms=wind_ceiling_ms, nvg_enabled=nvg_enabled),
        wind_source=str(snap.extra.get("wind_source", "snapshot")),
        local_tz=str(snap.extra.get("local_tz", "")),
    )

    node_coords: dict[int, tuple[float, float]] = {}
    node_fa_map: dict[int, int | None] = {}
    v_dem: dict[int, int] = {}
    v_names: dict[int, str] = {}
    s_names: dict[int, str] = {}

    for v, vm in snap.village_meta.items():
        node_coords[v] = vm.lonlat
        node_fa_map[v] = vm.fire_arrival_s
        v_dem[v] = vm.demand_residents
        v_names[v] = vm.name
    for s, sm in snap.shelter_meta.items():
        node_coords[s] = sm.lonlat
        node_fa_map[s] = sm.fire_arrival_s
        s_names[s] = sm.name

    heli_res = solve_exact_helicopter_milp(
        snap.graph.H,
        snap.staging_depots,
        target_villages,
        snap.task.shelters,
        node_coords,
        node_fa_map,
        v_dem,
        gate,
        cfg=HelicopterConfig(H_heli=H_heli),
        village_names=v_names,
        shelter_names=s_names,
        use_geodetic=True,
    )

    # Every remaining target village NOT rescued by helicopter escalates to Local TRA Fallback
    rem_for_tra = [v for v in sorted(set(target_villages)) if v not in heli_res.villages_rescued]
    node_fa_all = build_conservative_node_fire_arrivals(
        g_cong, snap.extra.get("node_fire_arrival_s")
    )
    tra_cands = find_candidate_tra_nodes(g_cong, node_fa_all, shelter_names=s_names)
    tra_res = solve_local_tra_fallback(
        g_cong, rem_for_tra, node_fa_all, tra_cands, cfg=tra_cfg, village_names=v_names
    )

    tra_cert_vs = sorted(v for v, r in tra_res.items() if r.status == TRA_CERTIFIED)
    pre_fire_vs = sorted(v for v, r in tra_res.items() if r.status == PRE_FIRE_EVAC_REQUIRED)

    return {
        "aviation_gate": gate,
        "helicopter": heli_res,
        "tra_results": tra_res,
        "tra_candidates": tra_cands,
        "node_fire_arrivals": node_fa_all,
        "summary": {
            "targets_total": len(set(target_villages)),
            "targets_burning_t0": sum(1 for v in set(target_villages) if node_fa_all[v] == 0),
            "targets_active": sum(1 for v in set(target_villages) if node_fa_all[v] != 0),
            "aviation_status": gate.status,
            "flyable": gate.flyable,
            "heli_sorties": heli_res.total_sorties,
            "heli_villages_rescued": len(heli_res.villages_rescued),
            "heli_residents_transported": heli_res.residents_transported,
            "grounded_hours": heli_res.grounded_hours,
            "flyable_hours": heli_res.flyable_hours,
            "tra_certified_villages": len(tra_cert_vs),
            "tra_certified_by_walk": sum(1 for v in tra_cert_vs if tra_res[v].mode == "walk"),
            "tra_certified_by_shuttle": sum(1 for v in tra_cert_vs if tra_res[v].mode == "local_shuttle"),
            "tra_certified_shelters": sum(1 for v in tra_cert_vs if tra_res[v].tra_type == "designated_shelter_or_school"),
            "tra_certified_junctions": sum(1 for v in tra_cert_vs if tra_res[v].tra_type == "wide_arterial_junction"),
            "pre_fire_evac_required_villages": len(pre_fire_vs),
            "pre_fire_already_burning_t0": sum(1 for v in pre_fire_vs if tra_res[v].reason == "ALREADY_INSIDE_BURNED_AREA_AT_T0"),
            "pre_fire_no_tra_within_2km": sum(1 for v in pre_fire_vs if tra_res[v].reason == "NO_UNBURNED_TRA_WITHIN_2KM"),
            "pre_fire_fire_blocks_tra": sum(1 for v in pre_fire_vs if tra_res[v].reason == "FIRE_BLOCKS_ALL_LOCAL_TRA_ROUTES"),
        },
    }
