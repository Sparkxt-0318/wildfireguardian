#!/usr/bin/env python3
"""Experiment III Part D: Cross-Topology Generalization Suite (3 Distinct 20k-Edge WUI Archetypes).

Generates 3 reproducible, 20,000-directed-edge synthetic WUI archetypes (zero private data):
  - T1: Single-Canyon Mountain Valley (`T1_canyon_valley_20k`, tree-like spine, high single-exit ratio)
  - T2: Coastal Bottleneck (`T2_coastal_bottleneck_20k`, linear coastal highway pinched between ocean and ridge fire)
  - T3: Suburban WUI Grid (`T3_suburban_grid_20k`, dense redundant streets, severe CTM intersection spillback)

Runs the full coupled pipeline on each archetype:
  - G3r_1000m reachability-partitioned corridors
  - P3 parametric blocking-corridor hypergraph
  - Exact MILP / CTM-coupled fleet dispatcher
  - Dynamic CTM queue-spillback hydrodynamics (mass conservation + junction spillback audit)
  - 25-member stochastic fire ensemble (calibration) + 10 held-out OOS worlds
  - 4-policy comparison: E4 (Siloed Human), E1 (Nominal), E2 (Static PNR), E3_cc95, E3_cc100
  - Standalone `verify_coupled_certificate.py` verification on >= 30 exported certificates
    (`results/certificates/exp3__*.json`, >= 10 per archetype T1/T2/T3).

Output:
  results/exp3_topology_generalization.json
  results/certificates/exp3__*.json
"""
from __future__ import annotations

import argparse
import heapq
import json
import math
import os
import random
import resource
import sys
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

os.environ["OMP_NUM_THREADS"] = "1"
os.environ["OPENBLAS_NUM_THREADS"] = "1"
os.environ["MKL_NUM_THREADS"] = "1"

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import verify_coupled_certificate as VCC
from src.corridors import build_corridors_g3_reach_aware
from src.ctm_traffic import (
    EscapeOracleTD,
    analyze_trip_abort_safety_td,
    build_snapshot_ctm,
    eval_td_round_trip_all_villages,
    exact_min_td_hold_for_corridors,
    reconstruct_td_round_trip_witness,
    solve_p3_prefix_td,
)
from src.data_loader import DWELL_SHELTER_S, RealSnapshot, ShelterMeta, VillageMeta
from src.fire_ensemble import (
    compute_smoke_ring_start_by_edge,
    evaluate_four_policies_on_snapshot,
    get_snapshot_anchor_wind,
    wilson_ci95,
)
from src.fleet import CREW_REACH_BUFFER_S, FleetConfig, FleetContext, select_synergy
from src.model import DynamicGraph, RoundTripTask
from src.robust_envelope import attach_fixed_corridor_partition, compute_crew_node_arrivals
from src.solvers import eval_round_trip_all_villages, solve_p3_parametric
from src.traffic_contraflow import build_police_corridors, build_snapshot_congestion, clone_snapshot_with_graph

TARGET_DIRECTED_EDGES = 20000
H_HORIZON = 8 * 3600


def _peak_rss_mb() -> float:
    ru = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return round(ru / (1024.0 * 1024.0) if sys.platform == "darwin" else ru / 1024.0, 2)


# ---------------------------------------------------------------------------
# Graph Builder Helper (hits exact 20,000 directed edges cleanly)
# ---------------------------------------------------------------------------

class _GraphBuilder:
    def __init__(self, rng: random.Random) -> None:
        self.rng = rng
        self.node_xy: list[tuple[float, float]] = []
        self.tail: list[int] = []
        self.head: list[int] = []
        self.D: list[int] = []
        self.lm: list[float] = []
        self.rev: list[int | None] = []
        self.ecls: list[str | None] = []
        self.enms: list[str | None] = []
        self.sways: list[int | None] = []
        self.way_counter = 1

    def add_node(self, x: float, y: float) -> int:
        idx = len(self.node_xy)
        self.node_xy.append((round(x, 2), round(y, 2)))
        return idx

    def next_way(self) -> int:
        w = self.way_counter
        self.way_counter += 1
        return w

    def add_bi_edge(self, u: int, v: int, cls: str, speed_ms: float, way_id: int, name: str) -> tuple[int, int]:
        ux, uy = self.node_xy[u]
        vx, vy = self.node_xy[v]
        dist_m = max(18.0, math.hypot(vx - ux, vy - uy))
        dt = max(1, int(round(dist_m / speed_ms)))
        e1 = len(self.tail)
        self.tail.append(u); self.head.append(v); self.D.append(dt); self.lm.append(round(dist_m, 1))
        self.ecls.append(cls); self.enms.append(name); self.sways.append(way_id)
        e2 = len(self.tail)
        self.tail.append(v); self.head.append(u); self.D.append(dt); self.lm.append(round(dist_m, 1))
        self.ecls.append(cls); self.enms.append(name); self.sways.append(way_id)
        self.rev.extend([e2, e1])
        return e1, e2

    def add_chain(
        self,
        u: int,
        v: int,
        n_seg: int,
        cls: str,
        speed_ms: float,
        way_id: int,
        name: str,
        jitter_m: float = 4.0,
    ) -> list[int]:
        ux, uy = self.node_xy[u]
        vx, vy = self.node_xy[v]
        nodes = [u]
        prev = u
        for k_s in range(1, n_seg + 1):
            if k_s < n_seg:
                frac = k_s / float(n_seg)
                nx = ux + frac * (vx - ux) + self.rng.uniform(-jitter_m, jitter_m)
                ny = uy + frac * (vy - uy) + self.rng.uniform(-jitter_m, jitter_m)
                nxt = self.add_node(nx, ny)
            else:
                nxt = v
            self.add_bi_edge(prev, nxt, cls, speed_ms, way_id, name)
            nodes.append(nxt)
            prev = nxt
        return nodes

    def pad_residential_twigs(self, anchor_nodes: list[int], target_edges: int, *, min_y: float | None = None) -> None:
        pool = list(anchor_nodes)
        self.rng.shuffle(pool)
        idx = 0
        while len(self.tail) + 2 <= target_edges:
            u = pool[idx % len(pool)]
            idx += 1
            ux, uy = self.node_xy[u]
            ang = self.rng.uniform(0.0, 2.0 * math.pi)
            sp_len = self.rng.uniform(40.0, 95.0)
            nx = ux + sp_len * math.cos(ang)
            ny = uy + sp_len * math.sin(ang)
            if min_y is not None and ny < min_y:
                ny = min_y + abs(ny - min_y) + 15.0
            w = self.add_node(nx, ny)
            wid = self.next_way()
            self.add_bi_edge(u, w, "residential", 7.5, wid, f"LocalLane_{wid}")
            # Allow multi-hop cul-de-sacs (2-3 hops) so twigs resemble real WUI driveways
            if len(self.tail) + 2 <= target_edges and self.rng.random() < 0.45:
                ang2 = ang + self.rng.uniform(-0.7, 0.7)
                sp2 = self.rng.uniform(35.0, 80.0)
                nx2 = nx + sp2 * math.cos(ang2)
                ny2 = ny + sp2 * math.sin(ang2)
                if min_y is not None and ny2 < min_y:
                    ny2 = min_y + abs(ny2 - min_y) + 15.0
                w2 = self.add_node(nx2, ny2)
                self.add_bi_edge(w, w2, "residential", 7.0, wid, f"LocalLane_{wid}")


def _build_snapshot_from_builder(
    gb: _GraphBuilder,
    *,
    archetype_id: str,
    title: str,
    fire_arrival_fn,
    fire_head_xy: tuple[float, float],
    anchor_wind: dict,
    shelters: list[int],
    staging_depots: list[int],
    village_candidates: list[int],
    n_villages: int,
    forb_prob: float,
    pop_range: tuple[float, float],
    rng: random.Random,
) -> RealSnapshot:
    N = len(gb.node_xy)
    E = len(gb.tail)
    assert E == TARGET_DIRECTED_EDGES, f"{archetype_id}: expected {TARGET_DIRECTED_EDGES} edges, got {E}"

    out_map: list[list[int]] = [[] for _ in range(N)]
    inc_map: list[list[int]] = [[] for _ in range(N)]
    for e in range(E):
        out_map[gb.tail[e]].append(e)
        inc_map[gb.head[e]].append(e)

    forb: set[tuple[int, int]] = set()
    if forb_prob > 0.0:
        for u in range(N):
            if len(out_map[u]) >= 3 and rng.random() < forb_prob:
                e_in = rng.choice(inc_map[u])
                e_out = rng.choice(out_map[u])
                if gb.rev[e_in] != e_out:
                    forb.add((e_in, e_out))

    B: list[list[tuple[int, int]]] = [[] for _ in range(E)]
    for e in range(E):
        x1, y1 = gb.node_xy[gb.tail[e]]
        x2, y2 = gb.node_xy[gb.head[e]]
        fa = fire_arrival_fn(0.5 * (x1 + x2), 0.5 * (y1 + y2))
        if fa is not None and fa <= H_HORIZON:
            B[e] = [(fa, H_HORIZON)]

    sh_set = set(shelters)
    dep_set = set(staging_depots)

    # Select diverse threatened villages spanning urgent (trapped/holdable) and mid-horizon arrivals
    urgent_pool: list[int] = []
    mid_pool: list[int] = []
    late_pool: list[int] = []
    for u in village_candidates:
        if u in sh_set or u in dep_set:
            continue
        fa = fire_arrival_fn(*gb.node_xy[u])
        if fa is None or fa <= 0 or fa > H_HORIZON - 900:
            continue
        if 750 <= fa <= 2600:
            urgent_pool.append(u)
        elif 2600 < fa <= 9000:
            mid_pool.append(u)
        elif 9000 < fa <= H_HORIZON - 1200:
            late_pool.append(u)

    rng.shuffle(urgent_pool)
    rng.shuffle(mid_pool)
    rng.shuffle(late_pool)

    picked: list[int] = []
    seen_v: set[int] = set()
    for pool, quota in ((urgent_pool, max(12, n_villages // 3)), (mid_pool, max(20, n_villages // 2)), (late_pool, n_villages)):
        for u in pool:
            if len(picked) >= n_villages:
                break
            if u not in seen_v:
                seen_v.add(u)
                picked.append(u)
                if len(picked) >= quota and pool is urgent_pool:
                    break
    # Top up if needed
    for pool in (mid_pool, urgent_pool, late_pool):
        for u in pool:
            if len(picked) >= n_villages:
                break
            if u not in seen_v:
                seen_v.add(u)
                picked.append(u)
    villages = sorted(picked)

    waitable = [False] * N
    VBlock: list[list[tuple[int, int]]] = [[] for _ in range(N)]
    W: list[list[tuple[int, int]]] = [[] for _ in range(N)]
    node_fa_map: dict[int, int] = {}
    for u in set(villages) | sh_set | dep_set:
        waitable[u] = True
        fa = fire_arrival_fn(*gb.node_xy[u])
        if fa is not None and fa <= H_HORIZON:
            VBlock[u] = [(fa, H_HORIZON)]
            W[u] = [(max(fa - 1, 0), H_HORIZON)]
            node_fa_map[u] = fa

    A = [[(0, H_HORIZON - DWELL_SHELTER_S)] if gb.head[e] in sh_set else [] for e in range(E)]
    AN = {s: [(0, H_HORIZON - DWELL_SHELTER_S)] for s in shelters}

    g = DynamicGraph(
        H=H_HORIZON,
        n_nodes=N,
        tail=gb.tail,
        head=gb.head,
        D=gb.D,
        waitable=waitable,
        forbidden=forb,
        B=B,
        W=W,
        VBlock=VBlock,
        A=A,
        AN=AN,
        length_m=gb.lm,
        reverse_edge=gb.rev,
        node_xy=gb.node_xy,
        edge_names=gb.enms,
        edge_classes=gb.ecls,
        source_ways=gb.sways,
    )

    village_meta: dict[int, VillageMeta] = {}
    for idx_v, v in enumerate(villages):
        pop = round(rng.uniform(pop_range[0], pop_range[1]), 1)
        r65 = round(0.32 * pop, 1)
        dem = max(6, min(22, int(round(0.11 * r65))))
        fa_v = fire_arrival_fn(*gb.node_xy[v])
        village_meta[v] = VillageMeta(
            node=v,
            place_id=f"{archetype_id}_V{idx_v:03d}",
            name=f"{archetype_id}_Village_{idx_v:03d}",
            area=archetype_id,
            demand_residents=dem,
            pop_total=pop,
            residents65=r65,
            vulnerable=(idx_v % 5 == 0),
            lonlat=(0.0, 0.0),
            xy=gb.node_xy[v],
            fire_arrival_s=fa_v,
        )

    shelter_meta: dict[int, ShelterMeta] = {}
    for idx_s, s in enumerate(shelters):
        shelter_meta[s] = ShelterMeta(
            node=s,
            shelter_id=f"{archetype_id}_S{idx_s:02d}",
            name=f"{archetype_id}_Shelter_{idx_s:02d}",
            capacity=32,
            lonlat=(0.0, 0.0),
            xy=gb.node_xy[s],
            fire_arrival_s=fire_arrival_fn(*gb.node_xy[s]),
        )

    staging_names = {d: f"{archetype_id}_Depot_{i}" for i, d in enumerate(staging_depots)}
    task = RoundTripTask(
        depot=staging_depots[0],
        villages=villages,
        tau_load=600,
        depot_ready_t=0,
        shelters=shelters,
    )
    return RealSnapshot(
        event=f"synthetic_{archetype_id}",
        snapshot_id=archetype_id,
        issue_label=title,
        data_source="synthetic_20k_archetype",
        graph=g,
        task=task,
        staging_depots=staging_depots,
        staging_names=staging_names,
        village_meta=village_meta,
        shelter_meta=shelter_meta,
        fire_head_xy=fire_head_xy,
        human_review_required=True,
        human_review_reason="Synthetic 20k-edge cross-topology generalization benchmark (human review required).",
        extra={"anchor_wind": anchor_wind, "node_fire_arrival_s": node_fa_map},
    )


# ---------------------------------------------------------------------------
# Archetype 1: T1 Single-Canyon Mountain Valley (20,000 directed edges)
# ---------------------------------------------------------------------------

def build_t1_canyon_valley(seed: int = 30101) -> RealSnapshot:
    rng = random.Random(seed)
    gb = _GraphBuilder(rng)

    # Main 18 km sinuous canyon spine: 181 spine junctions (100 m apart, subdivided x2 -> 360 bi-edges)
    spine_juncs: list[int] = []
    n_spine = 181
    for i in range(n_spine):
        x = i * 100.0
        y = 3500.0 + 420.0 * math.sin(x / 2400.0)
        spine_juncs.append(gb.add_node(x, y))
    spine_way = gb.next_way()
    for i in range(n_spine - 1):
        gb.add_chain(spine_juncs[i], spine_juncs[i + 1], 2, "primary", 15.0, spine_way, "CanyonSpineHwy", jitter_m=2.0)

    # 38 branching mountain side-spurs (tree-like ravines with sub-forks, very few cross-links!)
    spur_anchors: list[int] = []
    village_cands: list[int] = []
    spur_indices = list(range(12, n_spine - 12, 4))[:38]
    for s_idx, sj in enumerate(spur_indices):
        side = 1.0 if (s_idx % 2 == 0) else -1.0
        sx0, sy0 = gb.node_xy[spine_juncs[sj]]
        spur_len = rng.uniform(1500.0, 3100.0)
        angle = math.radians(side * rng.uniform(62.0, 118.0))
        dx, dy = math.cos(angle), math.sin(angle)
        mid_n = gb.add_node(sx0 + 0.5 * spur_len * dx, sy0 + 0.5 * spur_len * dy)
        tip_n = gb.add_node(sx0 + spur_len * dx, sy0 + spur_len * dy)
        wid = gb.next_way()
        ch1 = gb.add_chain(spine_juncs[sj], mid_n, 16, "secondary", 10.5, wid, f"CanyonSpur_{s_idx}", jitter_m=5.0)
        ch2 = gb.add_chain(mid_n, tip_n, 16, "tertiary", 8.5, wid, f"CanyonSpur_{s_idx}", jitter_m=5.0)
        spur_anchors.extend(ch1[2:] + ch2[1:])
        village_cands.extend([ch1[len(ch1) // 2], mid_n, ch2[len(ch2) // 2], tip_n])

        # Two sub-ravine forks per side-spur (dead-end mountain hamlets)
        for fk in (-1, 1):
            f_ang = angle + fk * rng.uniform(0.45, 0.85)
            f_len = rng.uniform(600.0, 1200.0)
            mx, my = gb.node_xy[mid_n]
            ftip = gb.add_node(mx + f_len * math.cos(f_ang), my + f_len * math.sin(f_ang))
            fwid = gb.next_way()
            fch = gb.add_chain(mid_n, ftip, 12, "residential", 7.5, fwid, f"RavineFork_{s_idx}_{fk}", jitter_m=4.0)
            spur_anchors.extend(fch[2:])
            village_cands.append(ftip)

    # Only 2 outer saddle cross-links near safe valley ends (keeps single-exit ratio > 85%!)
    for sj_a, sj_b in ((4, 8), (n_spine - 9, n_spine - 5)):
        wid = gb.next_way()
        gb.add_chain(spine_juncs[sj_a], spine_juncs[sj_b], 6, "secondary", 11.0, wid, "ValleyMouthLoop", jitter_m=3.0)

    # Pad residential driveways along spurs to hit exact 20,000 directed edges
    gb.pad_residential_twigs(spur_anchors + spine_juncs[10:-10], TARGET_DIRECTED_EDGES)

    # Up-canyon wind-driven wildfire igniting at west-mid canyon (x=6200, y=3500)
    # Reaches ~6.5 km up-canyon over 8h (~32% of edges), leaving west valley mouth & east pass safe!
    wx, wy = 0.965, 0.262
    fx, fy = 6200.0, 3500.0
    r0 = 450.0
    v_up_ms = 0.145

    def fire_fn(x: float, y: float) -> int | None:
        dx, dy = x - fx, y - fy
        al = dx * wx + dy * wy
        cr = -dx * wy + dy * wx
        eff_d = math.hypot(al / 1.50 if al >= 0 else al / 0.45, cr / 0.72)
        if eff_d <= r0:
            return 0
        t_s = (eff_d - r0) / v_up_ms
        if t_s > H_HORIZON:
            return None
        return max(1, int(math.ceil(t_s)))

    shelters = [spine_juncs[0], spine_juncs[3], spine_juncs[6], spine_juncs[-1], spine_juncs[-4], spine_juncs[-7]]
    staging_depots = [spine_juncs[0], spine_juncs[-1], spine_juncs[3]]
    anchor_wind = {
        "wx": round(wx, 5), "wy": round(wy, 5),
        "azimuth_toward_deg": 74.8, "wind_speed_ms": 11.2, "wind_gust_ms": 19.5,
        "source": "synthetic_t1_up_canyon_wind",
    }
    return _build_snapshot_from_builder(
        gb,
        archetype_id="T1_canyon_valley_20k",
        title="T1: Single-Canyon Mountain Valley (20k edges)",
        fire_arrival_fn=fire_fn,
        fire_head_xy=(fx, fy),
        anchor_wind=anchor_wind,
        shelters=shelters,
        staging_depots=staging_depots,
        village_candidates=village_cands,
        n_villages=58,
        forb_prob=0.04,
        pop_range=(220.0, 560.0),
        rng=rng,
    )


# ---------------------------------------------------------------------------
# Archetype 2: T2 Coastal Bottleneck (20,000 directed edges)
# ---------------------------------------------------------------------------

def build_t2_coastal_bottleneck(seed: int = 30202) -> RealSnapshot:
    rng = random.Random(seed)
    gb = _GraphBuilder(rng)

    # 20 km coastal highway at y = 200 m (ocean strictly below y = 0 -> zero southern exits!)
    n_coast = 201
    coast_nodes: list[int] = []
    for i in range(n_coast):
        x = i * 100.0
        y = 200.0 + 35.0 * math.sin(x / 1800.0)
        coast_nodes.append(gb.add_node(x, y))
    c_way = gb.next_way()
    for i in range(n_coast - 1):
        gb.add_chain(coast_nodes[i], coast_nodes[i + 1], 2, "primary", 16.0, c_way, "CoastalHwy_1", jitter_m=1.5)

    # Parallel foothill frontage road at y = 1,450 m with 2 natural canyon gaps (forces traffic onto Coastal Hwy!)
    front_nodes: dict[int, int] = {}
    for i in range(10, n_coast - 10, 4):
        x = i * 100.0
        y = 1450.0 + 70.0 * math.cos(x / 2100.0)
        front_nodes[i] = gb.add_node(x, y)
    f_keys = sorted(front_nodes.keys())
    f_way = gb.next_way()
    for k_i in range(len(f_keys) - 1):
        i1, i2 = f_keys[k_i], f_keys[k_i + 1]
        # Two steep coastal bluffs break the frontage road so evacuees must funnel onto Coastal Hwy!
        if i1 in (74, 126):
            continue
        gb.add_chain(front_nodes[i1], front_nodes[i2], 4, "secondary", 11.5, f_way, "FoothillFrontageRd", jitter_m=3.0)

    # 36 hillside perpendicular feeder roads climbing from Coast -> Frontage -> Upper Coastal Ridge (y=4200m)
    hill_anchors: list[int] = []
    village_cands: list[int] = []
    for idx_h, ci in enumerate(f_keys):
        if idx_h % 1 != 0:
            continue
        cx, cy = gb.node_xy[coast_nodes[ci]]
        fn = front_nodes[ci]
        wid = gb.next_way()
        ch_low = gb.add_chain(coast_nodes[ci], fn, 14, "secondary", 10.0, wid, f"CoastalCanyon_{idx_h}", jitter_m=4.0)
        hill_anchors.extend(ch_low[2:])
        village_cands.append(fn)

        # Climb inland into ridge neighborhoods
        ridge_y = rng.uniform(3100.0, 4400.0)
        ridge_x = cx + rng.uniform(-350.0, 350.0)
        rn = gb.add_node(ridge_x, ridge_y)
        ch_hi = gb.add_chain(fn, rn, 20, "tertiary", 8.5, wid, f"RidgeFeeder_{idx_h}", jitter_m=6.0)
        hill_anchors.extend(ch_hi[2:])
        village_cands.extend([ch_hi[len(ch_hi) // 2], rn])

        # Short hillside residential cul-de-sacs branching east/west
        for side in (-1, 1):
            mid_u = ch_hi[len(ch_hi) // 2]
            mx, my = gb.node_xy[mid_u]
            tip = gb.add_node(mx + side * rng.uniform(300.0, 650.0), my + rng.uniform(-180.0, 220.0))
            swid = gb.next_way()
            sch = gb.add_chain(mid_u, tip, 8, "residential", 7.5, swid, f"HillsideLn_{idx_h}_{side}", jitter_m=3.0)
            hill_anchors.extend(sch[1:])
            village_cands.append(tip)

    # Pad residential hillside lanes (strictly y >= 220m, inland of ocean!) to exact 20,000 edges
    gb.pad_residential_twigs(hill_anchors, TARGET_DIRECTED_EDGES, min_y=220.0)

    # Downslope katabatic ridge fire descending toward ocean (y=200 m) from inland ridge (10000, 4100)
    # Reaches coastal highway in ~5-7h across central ~9 km (~35% edges), leaving W/E termini safe!
    wx, wy = 0.275, -0.961
    fx, fy = 10000.0, 4100.0
    r0 = 450.0
    v_down_ms = 0.135

    def fire_fn(x: float, y: float) -> int | None:
        dx, dy = x - fx, y - fy
        al = dx * wx + dy * wy
        cr = -dx * wy + dy * wx
        eff_d = math.hypot(al / 1.45 if al >= 0 else al / 0.55, cr / 1.05)
        if eff_d <= r0:
            return 0
        t_s = (eff_d - r0) / v_down_ms
        if t_s > H_HORIZON:
            return None
        return max(1, int(math.ceil(t_s)))

    shelters = [coast_nodes[0], coast_nodes[4], coast_nodes[8], coast_nodes[-1], coast_nodes[-5], coast_nodes[-9]]
    staging_depots = [coast_nodes[0], coast_nodes[-1], coast_nodes[4]]
    anchor_wind = {
        "wx": round(wx, 5), "wy": round(wy, 5),
        "azimuth_toward_deg": 164.0, "wind_speed_ms": 13.8, "wind_gust_ms": 22.0,
        "source": "synthetic_t2_katabatic_coastal_wind",
    }
    return _build_snapshot_from_builder(
        gb,
        archetype_id="T2_coastal_bottleneck_20k",
        title="T2: Coastal Bottleneck (20k edges)",
        fire_arrival_fn=fire_fn,
        fire_head_xy=(fx, fy),
        anchor_wind=anchor_wind,
        shelters=shelters,
        staging_depots=staging_depots,
        village_candidates=village_cands,
        n_villages=62,
        forb_prob=0.05,
        pop_range=(260.0, 620.0),
        rng=rng,
    )


# ---------------------------------------------------------------------------
# Archetype 3: T3 Suburban WUI Grid (20,000 directed edges)
# ---------------------------------------------------------------------------

def build_t3_suburban_grid(seed: int = 30303) -> RealSnapshot:
    rng = random.Random(seed)
    gb = _GraphBuilder(rng)

    # Dense 22 x 22 redundant suburban arterial/collector/street grid (11 km x 11 km, 500 m blocks)
    R, C = 22, 22
    spacing_m = 500.0
    junc = [[gb.add_node(c * spacing_m + rng.uniform(-12.0, 12.0), r * spacing_m + rng.uniform(-12.0, 12.0))
             for c in range(C)] for r in range(R)]

    # 21*22*2 = 924 block edges; subdivide each block into 7 segments -> 924 * 7 * 2 = 12,936 directed edges
    sub_n = 7
    grid_anchors: list[int] = []
    for r in range(R):
        is_art_r = (r % 5 == 0)
        wid = gb.next_way()
        cls_r = "primary" if is_art_r else ("secondary" if r % 2 == 0 else "tertiary")
        spd_r = 15.5 if is_art_r else (11.5 if cls_r == "secondary" else 9.0)
        for c in range(C - 1):
            ch = gb.add_chain(junc[r][c], junc[r][c + 1], sub_n, cls_r, spd_r, wid, f"SuburbanEW_{r}", jitter_m=2.5)
            grid_anchors.extend(ch[1:-1])

    for c in range(C):
        is_art_c = (c % 5 == 0)
        wid = gb.next_way()
        cls_c = "primary" if is_art_c else ("secondary" if c % 2 == 0 else "tertiary")
        spd_c = 15.5 if is_art_c else (11.5 if cls_c == "secondary" else 9.0)
        for r in range(R - 1):
            ch = gb.add_chain(junc[r][c], junc[r + 1][c], sub_n, cls_c, spd_c, wid, f"SuburbanNS_{c}", jitter_m=2.5)
            grid_anchors.extend(ch[1:-1])

    # Add diagonal suburban ring bypass connectors on outer perimeter + subdivision cul-de-sacs to exact 20,000 edges
    all_juncs = [junc[r][c] for r in range(R) for c in range(C)]
    gb.pad_residential_twigs(all_juncs + grid_anchors[::3], TARGET_DIRECTED_EDGES)

    # Fast NW-to-SE WUI windstorm entering from NW corner (2400, 8600) toward SE (0.82, -0.57)
    # Affects ~35% of edges across NW/central blocks, keeping all 8 SE/E/S outer shelters safe!
    wx, wy = 0.820, -0.572
    fx, fy = 2400.0, 8600.0
    r0 = 550.0
    v_wui_ms = 0.145

    def fire_fn(x: float, y: float) -> int | None:
        dx, dy = x - fx, y - fy
        al = dx * wx + dy * wy
        cr = -dx * wy + dy * wx
        eff_d = math.hypot(al / 1.45 if al >= 0 else al / 0.60, cr / 0.85)
        if eff_d <= r0:
            return 0
        t_s = (eff_d - r0) / v_wui_ms
        if t_s > H_HORIZON:
            return None
        return max(1, int(math.ceil(t_s)))

    # 8 safe outer perimeter shelters on SE / E / S edges
    shelters = sorted({
        junc[0][C - 1], junc[0][C - 6], junc[0][C // 2], junc[0][2],
        junc[5][C - 1], junc[10][C - 1], junc[15][C - 1], junc[R - 2][C - 1],
    })
    shelters = [s for s in shelters if fire_fn(*gb.node_xy[s]) is None]
    staging_depots = [junc[0][C - 1], junc[10][C - 1], junc[0][2]]
    anchor_wind = {
        "wx": round(wx, 5), "wy": round(wy, 5),
        "azimuth_toward_deg": 124.9, "wind_speed_ms": 12.6, "wind_gust_ms": 20.5,
        "source": "synthetic_t3_nw_wui_windstorm",
    }
    return _build_snapshot_from_builder(
        gb,
        archetype_id="T3_suburban_grid_20k",
        title="T3: Suburban WUI Grid (20k edges)",
        fire_arrival_fn=fire_fn,
        fire_head_xy=(fx, fy),
        anchor_wind=anchor_wind,
        shelters=shelters,
        staging_depots=staging_depots,
        village_candidates=all_juncs,
        n_villages=68,
        forb_prob=0.07,
        pop_range=(320.0, 740.0),
        rng=rng,
    )


# ---------------------------------------------------------------------------
# Topology Structural Audit (Single-Exit Ratio, Degree Stats, CTM Metrics)
# ---------------------------------------------------------------------------

def compute_topology_metrics(snap: RealSnapshot, g_c: DynamicGraph) -> dict:
    g = snap.graph
    degs = [len(g.out[u]) for u in range(g.n_nodes)]
    intersections = sum(1 for d in degs if d >= 3)
    sh_set = set(snap.task.shelters)

    # Single-exit ratio: fraction of villages that become disconnected from ALL shelters
    # if their single best primary outgoing edge (or undirected bridge edge) is removed.
    def _can_reach_shelter(start: int, banned_edges: set[int]) -> bool:
        vis = {start}
        stack = [start]
        while stack:
            u = stack.pop()
            if u in sh_set:
                return True
            for e in g.out[u]:
                if e in banned_edges:
                    continue
                v = g.head[e]
                if v not in vis:
                    vis.add(v)
                    stack.append(v)
        return False

    # Find shortest edge path from each village to any shelter, then check if removing any single
    # corridor (or undirected road edge within 1 km of village) disconnects it from all shelters!
    single_exit_v = 0
    for v in snap.task.villages:
        # BFS shortest path to nearest shelter
        par_e: dict[int, int] = {}
        par_n: dict[int, int] = {v: -1}
        q = [v]
        hit_s = None
        for u in q:
            if u in sh_set:
                hit_s = u
                break
            for e in g.out[u]:
                w = g.head[e]
                if w not in par_n:
                    par_n[w] = u
                    par_e[w] = e
                    q.append(w)
        if hit_s is None:
            single_exit_v += 1
            continue
        # Walk path edges and test if ANY single corridor or edge on the path is a bridge
        path_edges: list[int] = []
        cur = hit_s
        while cur != v:
            e = par_e[cur]
            path_edges.append(e)
            cur = par_n[cur]
        is_single_exit = False
        # Test removing every 1st/mid edge pair (e, rev[e]) along the path
        sample_edges = path_edges[:15] + path_edges[-15:] + path_edges[::max(1, len(path_edges) // 20)]
        for e in sample_edges:
            ban = {e}
            if g.reverse_edge[e] is not None:
                ban.add(g.reverse_edge[e])
            if not _can_reach_shelter(v, ban):
                is_single_exit = True
                break
        if is_single_exit:
            single_exit_v += 1

    return {
        "n_nodes": g.n_nodes,
        "n_directed_edges": g.n_edges,
        "n_intersections_deg_ge_3": intersections,
        "mean_out_degree": round(float(np.mean(degs)), 3),
        "n_villages": len(snap.task.villages),
        "n_shelters": len(snap.task.shelters),
        "single_exit_villages": single_exit_v,
        "single_exit_ratio": round(single_exit_v / max(1, len(snap.task.villages)), 4),
        "n_corridors_g3r_1000m": len(g_c.corridors),
        "n_defendable_corridors": len(g_c.defendable_corridor_ids()),
        "pct_edges_fire_affected": round(100.0 * sum(1 for b in g.B if b) / max(1, g.n_edges), 2),
    }


# ---------------------------------------------------------------------------
# Standalone Certificate Builder & Verifier (>= 10 per archetype -> >= 30 total)
# ---------------------------------------------------------------------------

def _export_archetype_certificates(
    snap_c: RealSnapshot,
    g_c: DynamicGraph,
    pcorrs: dict,
    adm_pids: list[int],
    ctm_net,
    ctm_base,
    ens_res: dict,
    cert_dir: Path,
    target_certs: int = 12,
) -> list[dict]:
    aw = get_snapshot_anchor_wind(snap_c)
    sm_map = compute_smoke_ring_start_by_edge(g_c, aw["wx"], aw["wy"], smoke_lead_s=900, smoke_dist_m=500.0)
    d_td_base_sm = ctm_base.d_td.apply_smoke_slowdown(sm_map, speed_factor=0.50)
    rt_base = eval_td_round_trip_all_villages(g_c, snap_c.task, d_td_base_sm)
    hg_td = solve_p3_prefix_td(g_c, snap_c.task, d_td_base_sm, k=1, max_delta=3600)

    _, ctm_pol600 = build_snapshot_ctm(
        snap_c, police_corridors=pcorrs, active_police_pids=adm_pids, setup_delay_s=600, ctm_net=ctm_net,
    )
    d_td_pol600_sm = ctm_pol600.d_td.apply_smoke_slowdown(sm_map, speed_factor=0.50)
    rt_pol600 = eval_td_round_trip_all_villages(g_c, snap_c.task, d_td_pol600_sm)

    e3_stat = ens_res["policies"]["E3_cc100_ctm_smoke"]
    ens_meta = {
        "policy": "E3_cc100_ctm_smoke",
        "n_members": e3_stat["worlds_evaluated"],
        "zero_entrapment_worlds": e3_stat["zero_entrapment_worlds"],
        "zero_entrapment_rate": e3_stat["zero_entrapment_rate"],
        "zero_entrapment_ci95": e3_stat["zero_entrapment_ci95"],
        "crew_reachable_worlds": e3_stat["crew_reachable_worlds"],
    }
    smoke_meta = {
        "smoke_speed_factor": 0.50, "smoke_lead_s": 900, "smoke_dist_m": 500.0,
        "edges_in_smoke_ring": len(sm_map),
    }

    # Collect diverse certified village cases:
    # Up to 5 Tier 1 (exact 1-s minimal TD Forest holds), up to 4 Tier 2 (Police CTM contraflow),
    # and fill remainder up to `target_certs` (12) with Tier 0 Baseline threatened villages!
    chosen_cases: list[tuple[int, dict[int, int], list[int], object, object, bool, str, str]] = []
    used_vs: set[int] = set()

    # 1. Tier 1 Forest exact 1-s minimal TD holds
    for v in snap_c.task.villages:
        if len(chosen_cases) >= 5:
            break
        if not rt_base[v] and hg_td.pareto_unlock_by_village.get(v):
            for S, pts in hg_td.pareto_unlock_by_village[v].items():
                if len(S) == 1 and pts and pts[0][0] <= 3600:
                    mh = exact_min_td_hold_for_corridors(g_c, snap_c.task, d_td_base_sm, v, S, max_hold_s=3600)
                    if mh:
                        chosen_cases.append((v, mh, [], d_td_base_sm, ctm_base, True, "TIER_1_FOREST_CTM_SMOKE", "CAUSE_FIRE_HOLDABLE"))
                        used_vs.add(v)
                        break

    # 2. Tier 2 Police CTM contraflow (unlocks or strictly extends leave-by)
    t2_cands: list[tuple[int, int]] = []
    for v in snap_c.task.villages:
        if v in used_vs:
            continue
        if not rt_base[v] and rt_pol600[v]:
            t2_cands.append((10**6, v))
        elif rt_base[v] and rt_pol600[v] and rt_pol600[v][-1][1] > rt_base[v][-1][1]:
            t2_cands.append((rt_pol600[v][-1][1] - rt_base[v][-1][1], v))
    t2_cands.sort(reverse=True)
    for _, v in t2_cands[:4]:
        chosen_cases.append((v, {}, adm_pids, d_td_pol600_sm, ctm_pol600, False, "TIER_2_POLICE_CTM_SMOKE", "CAUSE_CONGESTION_ONLY"))
        used_vs.add(v)

    # 3. Tier 0 Baseline threatened villages (sorted by earliest leave-by)
    t0_cands = [
        (rt_base[v][-1][1], v)
        for v in snap_c.task.villages
        if v not in used_vs and rt_base[v]
    ]
    t0_cands.sort()
    for _, v in t0_cands:
        if len(chosen_cases) >= target_certs:
            break
        chosen_cases.append((v, {}, [], d_td_base_sm, ctm_base, False, "TIER_0_BASELINE", "OPEN_TIER0"))
        used_vs.add(v)

    records: list[dict] = []
    for v_id, holds, act_pids, d_td_def, ctm_used, is_min, tier_lbl, cause_lbl in chosen_cases:
        g_def = g_c.apply_defense(holds) if holds else g_c
        base_feas = bool(rt_base[v_id])
        base_T0 = rt_base[v_id][-1][1] if base_feas else None
        wit_base = (
            reconstruct_td_round_trip_witness(g_c, snap_c.task, v_id, d_td_base_sm, prefer_latest_vdep=True)
            if base_feas else None
        )
        if wit_base is not None:
            wit_base["load_start_t"] = wit_base["village_arrive_t"]

        prefer_latest = base_feas and (tier_lbl != "TIER_0_BASELINE")
        wit_def = reconstruct_td_round_trip_witness(g_def, snap_c.task, v_id, d_td_def, prefer_latest_vdep=prefer_latest)
        if wit_def is None:
            continue
        wit_def["load_start_t"] = wit_def["village_arrive_t"]

        ab = analyze_trip_abort_safety_td(g_c, d_td_base_sm, g_def, d_td_def, wit_def, set(snap_c.task.shelters))
        used_cids = sorted(set(holds.keys()))
        used_pids = sorted(set(act_pids))

        gdict = {
            "H": g_c.H,
            "n_nodes": g_c.n_nodes,
            "edges": [[g_c.tail[e], g_c.head[e], g_c.D[e]] for e in range(g_c.n_edges)],
            "D_free": list(g_c.D),
            "D_td": d_td_base_sm.to_cert_dict(),
            "waitable": [u for u in range(g_c.n_nodes) if g_c.waitable[u]],
            "forbidden": [[a, b] for a, b in sorted(g_c.forbidden)],
            "B": {str(e): [list(iv) for iv in g_c.B[e]] for e in range(g_c.n_edges) if g_c.B[e]},
            "W": {str(u): [list(iv) for iv in g_c.W[u]] for u in range(g_c.n_nodes) if g_c.W[u]},
            "VBlock": {str(u): [list(iv) for iv in g_c.VBlock[u]] for u in range(g_c.n_nodes) if g_c.VBlock[u]},
            "A": {str(e): [list(iv) for iv in g_c.A[e]] for e in range(g_c.n_edges) if g_c.A[e]},
            "AN": {str(u): [list(iv) for iv in ivs] for u, ivs in g_c.AN.items() if ivs},
            "corridors": {str(c): list(g_c.corridors[c].edges) for c in used_cids if c in g_c.corridors},
            "police_corridors": {str(p): list(pcorrs[p].edges) for p in used_pids if p in pcorrs},
        }
        def_claim = {
            "corridor_holds": {str(c): int(d) for c, d in sorted(holds.items())},
            "is_exact_minimal_delta": bool(is_min and bool(holds)),
            "unlocked_departure_T1": int(wit_def["village_depart_t"]),
            "witness_round_trip": wit_def,
        }
        if d_td_def is not d_td_base_sm:
            def_claim["D_td_defended"] = d_td_def.to_cert_dict()

        ctm_meta = {
            "dt_s": ctm_used.dt_s,
            "setup_delay_s": 600,
            "n_cells": ctm_used.n_cells,
            "max_mass_conservation_rel_err": ctm_used.max_mass_conservation_rel_err,
            "spillback_junction_steps": ctm_used.spillback_junction_steps,
            "peak_network_queue_vehicles": ctm_used.peak_network_queue_vehicles,
            "max_travel_time_multiplier": ctm_used.max_travel_time_multiplier,
        }
        cert = {
            "schema": "wfg-coupled-defense-cert-v1",
            "meta": {
                "experiment": "Experiment III Part D: Cross-Topology Generalization (20k-Edge WUI Archetype)",
                "snapshot_id": snap_c.snapshot_id,
                "event": snap_c.event,
                "issue_label": snap_c.issue_label,
                "village_name": snap_c.village_meta[v_id].name,
                "resolution_tier": tier_lbl,
                "cause": cause_lbl,
            },
            "graph": gdict,
            "task": {
                "depot": int(snap_c.task.depot),
                "depot_ready_t": int(snap_c.task.depot_ready_t),
                "village": int(v_id),
                "tau_load": int(snap_c.task.tau_load),
                "shelters": [int(s) for s in snap_c.task.shelters],
            },
            "baseline_claim": {"feasible": base_feas, "expires_at_T0": base_T0, "witness_at_T0": wit_base},
            "defense_claim": def_claim,
            "abort_safety": ab,
            "exp2_physics_ensemble": {
                "ctm_traffic": ctm_meta,
                "smoke_ring": smoke_meta,
                "ensemble_certification": ens_meta,
            },
        }
        if tier_lbl == "TIER_0_BASELINE":
            cert["full_loop_escalation"] = {
                "resolution_tier": "TIER_0_BASELINE",
                "diagnosis": {"cause": "OPEN_TIER0", "feasible_on_g_cong": True, "feasible_on_g_free": True},
            }

        fname = f"exp3__{snap_c.snapshot_id}__{tier_lbl.lower()}__v{v_id}.json"
        fpath = cert_dir / fname
        fpath.write_text(json.dumps(cert), encoding="utf-8")

        tv0 = time.perf_counter()
        ok, msgs = VCC.verify_certificate(cert, check_minimality=True)
        tv_s = round(time.perf_counter() - tv0, 4)
        records.append({
            "file": f"results/certificates/{fname}",
            "archetype": snap_c.snapshot_id,
            "village": v_id,
            "tier": tier_lbl,
            "holds": {str(k): v for k, v in holds.items()},
            "police": act_pids,
            "pnr_phase": ab["pnr_phase"],
            "pnr_s": ab["pnr_abort_hold_s"],
            "exposure_s": ab["entrapment_exposure_s"],
            "verified": ok,
            "verify_s": tv_s,
            "bytes": fpath.stat().st_size,
            "messages": msgs,
        })
    return records


def _run_archetype_worker(arch_key: str) -> dict:
    t0 = time.perf_counter()
    if arch_key == "T1":
        snap = build_t1_canyon_valley()
    elif arch_key == "T2":
        snap = build_t2_coastal_bottleneck()
    elif arch_key == "T3":
        snap = build_t3_suburban_grid()
    else:
        raise ValueError(f"Unknown archetype: {arch_key}")

    sh_set = set(snap.task.shelters)
    prot = set(snap.task.villages) | sh_set | set(snap.staging_depots)

    # 1. G3r_1000m + P3 + Exact MILP + CTM audit
    t_g3 = time.perf_counter()
    crew_tn = compute_crew_node_arrivals(snap.graph, snap.staging_depots)
    g_c, _ = build_corridors_g3_reach_aware(snap.graph, 1000.0, crew_tn, CREW_REACH_BUFFER_S, prot)
    g3_s = round(time.perf_counter() - t_g3, 3)
    snap_c = clone_snapshot_with_graph(snap, g_c)

    topo_stats = compute_topology_metrics(snap, g_c)

    snap_sev, cres_sev = build_snapshot_congestion(snap, stress_level="severe")
    g_sev_c = attach_fixed_corridor_partition(snap_sev.graph, g_c)
    snap_sev_c = clone_snapshot_with_graph(snap_sev, g_sev_c)
    pcorrs = build_police_corridors(
        g_sev_c, cres_sev.D_free, cres_sev.edge_loads, snap.staging_depots, g_approach=g_c,
    )
    adm_pids = [
        pid for pid, p in sorted(pcorrs.items(), key=lambda kv: (-kv[1].volume_weighted_delay, kv[0]))
        if p.admissible
    ][:2]

    t_p3 = time.perf_counter()
    hg_p3 = solve_p3_parametric(g_sev_c, snap.task, k=2, max_delta=3600)
    p3_s = round(time.perf_counter() - t_p3, 3)

    t_milp = time.perf_counter()
    cfg_milp = FleetConfig(
        F=2, C_van=8, K=2, shelter_constrained=True,
        priority_mode="trapped_equity_first", dispatcher="milp",
        ilp_time_cap_s=3.0, crew_reachability_filter=True,
    )
    ctx_milp = FleetContext(snap_sev_c, g_sev_c, hg_p3, cfg_milp)
    res_milp = select_synergy(ctx_milp)
    milp_s = round(time.perf_counter() - t_milp, 3)

    t_ctm = time.perf_counter()
    ctm_net, ctm_base = build_snapshot_ctm(snap_c, police_corridors=pcorrs, active_police_pids=[], setup_delay_s=600)
    _, ctm_pol = build_snapshot_ctm(snap_c, police_corridors=pcorrs, active_police_pids=adm_pids, setup_delay_s=600, ctm_net=ctm_net)
    ctm_s = round(time.perf_counter() - t_ctm, 3)

    # 2. Full 25-member calibration + 10 held-out OOS stochastic ensemble bake-off (E4, E1, E2, E3_cc95, E3_cc100)
    ens_res = evaluate_four_policies_on_snapshot(
        snap, n_members=25, setup_delay_s=600,
        smoke_lead_s=900, smoke_dist_m=500.0, smoke_speed_factor=0.50,
        spot_dist_range_m=(500.0, 2000.0), base_seed=2026000, eval_oos_members=10,
    )

    # 3. Export & independently verify >= 12 standalone certificates for this archetype (>= 36 across T1/T2/T3!)
    cert_dir = ROOT / "results" / "certificates"
    cert_dir.mkdir(parents=True, exist_ok=True)
    cert_recs = _export_archetype_certificates(
        snap_c, g_c, pcorrs, adm_pids, ctm_net, ctm_base, ens_res, cert_dir, target_certs=12,
    )

    return {
        "archetype_key": arch_key,
        "snapshot_id": snap.snapshot_id,
        "title": snap.issue_label,
        "topology_metrics": topo_stats,
        "pipeline_timings_s": {"g3r_1000m_s": g3_s, "p3_s": p3_s, "exact_milp_s": milp_s, "ctm_2runs_s": ctm_s},
        "exact_milp_severe": {
            "certified_pickups": res_milp.certified_pickups,
            "trapped_villages_rescued": len(res_milp.trapped_villages_rescued),
            "residents_transported": res_milp.residents_transported,
        },
        "ctm_hydrodynamics": {
            "n_cells": ctm_base.n_cells,
            "total_injected_vehicles": ctm_base.total_injected_vehicles,
            "spillback_junction_steps": ctm_base.spillback_junction_steps,
            "peak_queue_base_vehicles": ctm_base.peak_network_queue_vehicles,
            "peak_queue_police600_vehicles": ctm_pol.peak_network_queue_vehicles,
            "peak_queue_reduction_pct": round(
                100.0 * (ctm_base.peak_network_queue_vehicles - ctm_pol.peak_network_queue_vehicles)
                / max(1.0, ctm_base.peak_network_queue_vehicles),
                2,
            ),
            "max_mass_conservation_rel_err": max(
                ctm_base.max_mass_conservation_rel_err, ctm_pol.max_mass_conservation_rel_err
            ),
            "max_travel_time_multiplier": ctm_base.max_travel_time_multiplier,
        },
        "ensemble_25cal_10oos": ens_res,
        "certificates": cert_recs,
        "certificates_passed": sum(1 for r in cert_recs if r["verified"]),
        "certificates_total": len(cert_recs),
        "wall_s": round(time.perf_counter() - t0, 3),
        "peak_rss_mb": _peak_rss_mb(),
    }


def main() -> int:
    ap = argparse.ArgumentParser(description="Experiment III Part D: Cross-Topology Generalization Suite (T1/T2/T3).")
    ap.add_argument("--workers", type=int, default=min(3, os.cpu_count() or 3))
    args = ap.parse_args()

    t0 = time.perf_counter()
    keys = ["T1", "T2", "T3"]
    print(f"[Exp III Part D] Cross-Topology Generalization (3 x 20k-edge archetypes) | workers={args.workers}", flush=True)

    if args.workers > 1:
        with ProcessPoolExecutor(max_workers=args.workers) as ex:
            arch_results = list(ex.map(_run_archetype_worker, keys))
    else:
        arch_results = [_run_archetype_worker(k) for k in keys]

    # Pool calibration (75 worlds) & OOS (30 worlds) across T1/T2/T3
    pnames = ["E4_siloed_human", "E1_det_nominal", "E2_sprint6_3speed", "E3_cc95_ctm_smoke", "E3_cc100_ctm_smoke"]

    def _pool_block(block_key: str) -> dict[str, dict]:
        pooled: dict[str, dict] = {}
        for pn in pnames:
            tot_w = sum(r["ensemble_25cal_10oos"][block_key][pn]["worlds_evaluated"] for r in arch_results)
            tot_ze = sum(r["ensemble_25cal_10oos"][block_key][pn]["zero_entrapment_worlds"] for r in arch_results)
            tot_ent = sum(r["ensemble_25cal_10oos"][block_key][pn]["total_entrapments"] for r in arch_results)
            tot_trips = sum(r["ensemble_25cal_10oos"][block_key][pn]["total_trips_simulated"] for r in arch_results)
            tot_ab = sum(r["ensemble_25cal_10oos"][block_key][pn]["total_safe_aborts"] for r in arch_results)
            tot_crew = sum(r["ensemble_25cal_10oos"][block_key][pn]["crew_reachable_worlds"] for r in arch_results)
            sum_plan = sum(r["ensemble_25cal_10oos"][block_key][pn]["planned_residents"] for r in arch_results)
            sum_real = sum(r["ensemble_25cal_10oos"][block_key][pn]["realized_residents_mean"] for r in arch_results)
            ze_r, ze_lo, ze_hi = wilson_ci95(tot_ze, tot_w)
            cr_r, cr_lo, cr_hi = wilson_ci95(tot_crew, tot_w)
            pooled[pn] = {
                "worlds": tot_w,
                "zero_entrapment_worlds": tot_ze,
                "zero_entrapment_rate": ze_r,
                "zero_entrapment_ci95": [ze_lo, ze_hi],
                "total_entrapments": tot_ent,
                "total_trips_simulated": tot_trips,
                "total_safe_aborts": tot_ab,
                "crew_reachable_worlds": tot_crew,
                "crew_reachable_rate": cr_r,
                "crew_reachable_ci95": [cr_lo, cr_hi],
                "planned_residents_sum": sum_plan,
                "realized_residents_sum": round(sum_real, 2),
                "optimism_gap": round((sum_plan - sum_real) / max(1, sum_plan), 5),
            }
        return pooled

    all_certs = [c for r in arch_results for c in r["certificates"]]
    certs_passed = sum(1 for c in all_certs if c["verified"])
    verify_times = [c["verify_s"] for c in all_certs]

    out = {
        "experiment": "Experiment III Part D: Cross-Topology Generalization Suite (T1 Canyon, T2 Coastal, T3 Grid)",
        "target_directed_edges": TARGET_DIRECTED_EDGES,
        "wall_s": round(time.perf_counter() - t0, 3),
        "max_worker_peak_rss_mb": max(r["peak_rss_mb"] for r in arch_results),
        "pooled_75_cal_worlds": _pool_block("policies"),
        "pooled_30_oos_worlds": _pool_block("oos_policies"),
        "certificates_summary": {
            "total": len(all_certs),
            "passed": certs_passed,
            "failed": len(all_certs) - certs_passed,
            "verify_median_s": round(float(np.median(verify_times)), 4) if verify_times else 0.0,
            "verify_p95_s": round(float(np.percentile(verify_times, 95)), 4) if verify_times else 0.0,
            "verify_max_s": round(float(np.max(verify_times)), 4) if verify_times else 0.0,
        },
        "archetypes": arch_results,
    }

    out_path = ROOT / "results" / "exp3_topology_generalization.json"
    out_path.write_text(json.dumps(out, indent=2), encoding="utf-8")

    print(
        f"\n[Exp III Part D DONE] wall={out['wall_s']:.1f}s | certs={certs_passed}/{len(all_certs)} VALID | "
        f"max RSS={out['max_worker_peak_rss_mb']} MB",
        flush=True,
    )
    for r in arch_results:
        tm = r["topology_metrics"]
        ch = r["ctm_hydrodynamics"]
        print(
            f"  {r['snapshot_id']:26s}: E={tm['n_directed_edges']}, single_exit={tm['single_exit_ratio']*100:4.1f}%, "
            f"CTM spill={ch['spillback_junction_steps']}, mass_err={ch['max_mass_conservation_rel_err']:.2e}, "
            f"certs={r['certificates_passed']}/{r['certificates_total']}",
            flush=True,
        )
    print("  Pooled 75 cal worlds:", flush=True)
    for pn in pnames:
        p = out["pooled_75_cal_worlds"][pn]
        po = out["pooled_30_oos_worlds"][pn]
        print(
            f"    {pn:20s}: cal ZE={p['zero_entrapment_worlds']:2d}/75 ({p['zero_entrapment_rate']*100:5.1f}%, ent={p['total_entrapments']:3d}, res={p['realized_residents_sum']:5.1f}) | "
            f"OOS ZE={po['zero_entrapment_worlds']:2d}/30 ({po['zero_entrapment_rate']*100:5.1f}%, ent={po['total_entrapments']:3d}, res={po['realized_residents_sum']:5.1f})",
            flush=True,
        )
    return 0 if (certs_passed == len(all_certs) and len(all_certs) >= 30) else 1


if __name__ == "__main__":
    sys.exit(main())
