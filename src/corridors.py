"""Part 1: Road corridor abstraction units (G1, G2, G3, G4) for wildfire defense.

Analogous to Forest Service Potential Operational Delineations (POD) control lines,
solving the single-OSM-edge granularity problem on OSM/Overture road graphs:
- G1: Single physical OSM road edge (pairing directed edge + its reverse_edge).
- G2: Topological super-edges (contracting degree-2 chains between junctions / POIs).
- G3: Contiguous fire-front cut-segments within length budget L in {250, 500, 1000, 2000} m.
- G4: Articulation / bridge bottlenecks whose blocking disconnects villages from all shelters
      (G4a static bridges in the t=0 open graph; G4b dynamic time-ordered last-exit bridges).
"""
from __future__ import annotations

import math
from collections import deque
from dataclasses import dataclass

from .model import CorridorInfo, DynamicGraph


@dataclass
class _PhysicalSeg:
    seg_id: int
    u: int
    v: int
    dir_edges: list[int]
    length_m: float
    earliest_future_block_s: int | None   # min onset a > 0 across dir_edges, or None
    latest_future_block_s: int | None     # max onset a > 0 across dir_edges, or None
    blocked_at_zero: bool
    road_name: str | None
    road_class: str | None
    source_way: int | None


def _extract_physical_segments(g: DynamicGraph) -> tuple[list[_PhysicalSeg], list[int]]:
    """Pair each directed edge with its reverse_edge (if any) into undirected physical road segments."""
    E = g.n_edges
    visited = [False] * E
    segs: list[_PhysicalSeg] = []
    edge_to_seg = [-1] * E

    for e in range(E):
        if visited[e]:
            continue
        dir_edges = [e]
        visited[e] = True
        rev = g.reverse_edge[e]
        if rev is not None and 0 <= rev < E and not visited[rev]:
            dir_edges.append(rev)
            visited[rev] = True

        onsets_pos = [a for de in dir_edges for a, _ in g.B[de] if a > 0]
        blocked_zero = any(a == 0 for de in dir_edges for a, _ in g.B[de])
        length = sum(g.length_m[de] for de in dir_edges) / len(dir_edges)
        rname = None
        rcls = None
        sway = None
        if g.edge_names is not None:
            for de in dir_edges:
                if g.edge_names[de]:
                    rname = g.edge_names[de]
                    break
        if g.edge_classes is not None:
            for de in dir_edges:
                if g.edge_classes[de]:
                    rcls = g.edge_classes[de]
                    break
        if g.source_ways is not None:
            for de in dir_edges:
                if g.source_ways[de] is not None:
                    sway = g.source_ways[de]
                    break

        sid = len(segs)
        segs.append(
            _PhysicalSeg(
                seg_id=sid,
                u=g.tail[e],
                v=g.head[e],
                dir_edges=dir_edges,
                length_m=length,
                earliest_future_block_s=min(onsets_pos) if onsets_pos else None,
                latest_future_block_s=max(onsets_pos) if onsets_pos else None,
                blocked_at_zero=blocked_zero,
                road_name=rname,
                road_class=rcls,
                source_way=sway,
            )
        )
        for de in dir_edges:
            edge_to_seg[de] = sid

    return segs, edge_to_seg


def _make_corridor_info(
    g: DynamicGraph,
    cid: int,
    strategy: str,
    group_segs: list[_PhysicalSeg],
) -> CorridorInfo:
    dir_edges = [de for s in group_segs for de in s.dir_edges]
    total_len = sum(s.length_m for s in group_segs)
    onsets_pos = [s.earliest_future_block_s for s in group_segs if s.earliest_future_block_s is not None]
    onsets_max = [s.latest_future_block_s for s in group_segs if s.latest_future_block_s is not None]
    names = sorted({s.road_name for s in group_segs if s.road_name})
    classes = sorted({s.road_class for s in group_segs if s.road_class})
    defendable = bool(onsets_pos)

    cxy = None
    if g.node_xy is not None and group_segs:
        xs, ys = [], []
        for s in group_segs:
            ux, uy = g.node_xy[s.u]
            vx, vy = g.node_xy[s.v]
            xs.append(0.5 * (ux + vx))
            ys.append(0.5 * (uy + vy))
        cxy = (sum(xs) / len(xs), sum(ys) / len(ys))

    label = f"{strategy}:{cid}"
    if names:
        label = f"{names[0]} ({strategy}:{cid})"
    return CorridorInfo(
        corridor_id=cid,
        name=label,
        edges=dir_edges,
        undirected_count=len(group_segs),
        length_m=round(total_len, 1),
        earliest_block_s=min(onsets_pos) if onsets_pos else (0 if any(s.blocked_at_zero for s in group_segs) else None),
        latest_block_s=max(onsets_max) if onsets_max else None,
        road_names=names,
        road_classes=classes,
        defendable=defendable,
        strategy=strategy,
        centroid_xy=cxy,
    )


def _attach_groups(
    g: DynamicGraph,
    strategy: str,
    groups: list[list[_PhysicalSeg]],
) -> DynamicGraph:
    c_of_e: list[int | None] = [None] * g.n_edges
    corridors: dict[int, CorridorInfo] = {}
    cid = 0
    for grp in groups:
        if not grp:
            continue
        info = _make_corridor_info(g, cid, strategy, grp)
        if not info.defendable:
            continue
        corridors[cid] = info
        for de in info.edges:
            c_of_e[de] = cid
        cid += 1
    return g.with_corridors(c_of_e, corridors)


# ---------------------------------------------------------------------------
# G1: Single OSM physical edge (baseline)
# ---------------------------------------------------------------------------

def build_corridors_g1(g: DynamicGraph) -> tuple[DynamicGraph, dict]:
    """G1: Each threatened physical road edge (directed pair) is its own corridor."""
    segs, _ = _extract_physical_segments(g)
    threatened = [s for s in segs if s.earliest_future_block_s is not None and not s.blocked_at_zero]
    # Also include mixed segments that have future blocks on one direction
    groups = [[s] for s in segs if s.earliest_future_block_s is not None]
    g1 = _attach_groups(g, "G1", groups)
    meta = _summarize_abstraction("G1", segs, g1)
    meta["strictly_future_threatened_segs"] = len(threatened)
    return g1, meta


# ---------------------------------------------------------------------------
# G2: Topological super-edges (contracting degree-2 chains between junctions/POIs)
# ---------------------------------------------------------------------------

def _contract_super_edges(
    g: DynamicGraph,
    segs: list[_PhysicalSeg],
    protected_nodes: set[int],
    active_seg_mask: list[bool] | None = None,
) -> list[list[_PhysicalSeg]]:
    """Contract all degree-2 chains (not passing through protected_nodes) into super-edges."""
    adj: list[list[int]] = [[] for _ in range(g.n_nodes)]
    for s in segs:
        if active_seg_mask is not None and not active_seg_mask[s.seg_id]:
            continue
        adj[s.u].append(s.seg_id)
        adj[s.v].append(s.seg_id)

    def is_anchor(node: int) -> bool:
        return node in protected_nodes or len(adj[node]) != 2

    visited_seg = [False] * len(segs)
    chains: list[list[_PhysicalSeg]] = []

    # 1. Start chains from every anchor node
    for u in range(g.n_nodes):
        if not adj[u] or not is_anchor(u):
            continue
        for sid in adj[u]:
            if visited_seg[sid]:
                continue
            chain = []
            cur_sid = sid
            cur_node = u
            while not visited_seg[cur_sid]:
                visited_seg[cur_sid] = True
                s = segs[cur_sid]
                chain.append(s)
                nxt_node = s.v if s.u == cur_node else s.u
                if is_anchor(nxt_node):
                    break
                # nxt_node has degree 2 and is not protected
                s_a, s_b = adj[nxt_node]
                cur_sid = s_b if s_a == cur_sid else s_a
                cur_node = nxt_node
            chains.append(chain)

    # 2. Any remaining unvisited segments form pure degree-2 cycles
    for s in segs:
        if active_seg_mask is not None and not active_seg_mask[s.seg_id]:
            continue
        if visited_seg[s.seg_id]:
            continue
        chain = []
        cur_sid = s.seg_id
        cur_node = s.u
        while not visited_seg[cur_sid]:
            visited_seg[cur_sid] = True
            cs = segs[cur_sid]
            chain.append(cs)
            nxt_node = cs.v if cs.u == cur_node else cs.u
            s_a, s_b = adj[nxt_node]
            cur_sid = s_b if s_a == cur_sid else s_a
            cur_node = nxt_node
        chains.append(chain)

    return chains


def build_corridors_g2(g: DynamicGraph, protected_nodes: set[int] | None = None) -> tuple[DynamicGraph, dict]:
    """G2: Topological super-edges contracting degree-2 chains between junctions and POIs."""
    prot = set() if protected_nodes is None else set(protected_nodes)
    segs, _ = _extract_physical_segments(g)
    chains = _contract_super_edges(g, segs, prot)
    threatened_chains = [ch for ch in chains if any(s.earliest_future_block_s is not None for s in ch)]
    g2 = _attach_groups(g, "G2", threatened_chains)
    meta = _summarize_abstraction("G2", segs, g2)
    meta["total_super_edges"] = len(chains)
    return g2, meta


# ---------------------------------------------------------------------------
# G3: Contiguous fire-front cut-segments within length budget L
# ---------------------------------------------------------------------------

def build_corridors_g3(
    g: DynamicGraph,
    length_budget_m: float,
    protected_nodes: set[int] | None = None,
) -> tuple[DynamicGraph, dict]:
    """G3(L): Partition threatened road segments into contiguous fire-front cut-segments
    of road length <= length_budget_m (analogous to Forest Service POD control lines)."""
    segs, _ = _extract_physical_segments(g)
    threatened = [s for s in segs if s.earliest_future_block_s is not None]
    t_ids = {s.seg_id for s in threatened}
    prot = set() if protected_nodes is None else set(protected_nodes)

    # Build adjacency restricted to threatened segments
    node_to_tsegs: dict[int, list[int]] = {}
    for s in threatened:
        node_to_tsegs.setdefault(s.u, []).append(s.seg_id)
        node_to_tsegs.setdefault(s.v, []).append(s.seg_id)

    # Sort seeds chronologically by earliest fire arrival, then road name, then seg_id
    ordered = sorted(
        threatened,
        key=lambda s: (s.earliest_future_block_s, s.road_name or "", s.seg_id),
    )

    assigned: set[int] = set()
    groups: list[list[_PhysicalSeg]] = []

    for seed in ordered:
        if seed.seg_id in assigned:
            continue
        assigned.add(seed.seg_id)
        grp = [seed]
        cur_len = seed.length_m
        seed_t = seed.earliest_future_block_s
        grp_ways = {seed.source_way} if seed.source_way is not None else set()
        grp_names = {seed.road_name} if seed.road_name else set()
        frontier_nodes = {seed.u, seed.v}

        while cur_len < length_budget_m:
            best_cand: _PhysicalSeg | None = None
            best_key = None
            for fn in list(frontier_nodes):
                for nsid in node_to_tsegs.get(fn, ()):
                    if nsid in assigned:
                        continue
                    cand = segs[nsid]
                    if cur_len + cand.length_m > length_budget_m:
                        continue
                    same_way = 0 if (cand.source_way is not None and cand.source_way in grp_ways) else 1
                    same_name = 0 if (cand.road_name and cand.road_name in grp_names) else 1
                    dt = abs((cand.earliest_future_block_s or 0) - (seed_t or 0))
                    # Avoid jumping across POI nodes unless same named road
                    cross_poi = 1 if (fn in prot and same_name == 1) else 0
                    key = (cross_poi, same_way, same_name, dt, cand.length_m, cand.seg_id)
                    if best_key is None or key < best_key:
                        best_key = key
                        best_cand = cand
            if best_cand is None:
                break
            assigned.add(best_cand.seg_id)
            grp.append(best_cand)
            cur_len += best_cand.length_m
            if best_cand.source_way is not None:
                grp_ways.add(best_cand.source_way)
            if best_cand.road_name:
                grp_names.add(best_cand.road_name)
            frontier_nodes.add(best_cand.u)
            frontier_nodes.add(best_cand.v)

        groups.append(grp)

    label = f"G3_{int(length_budget_m)}m"
    g3 = _attach_groups(g, label, groups)
    meta = _summarize_abstraction(label, segs, g3)
    meta["length_budget_m"] = length_budget_m
    return g3, meta


def build_corridors_g3_reach_aware(
    g: DynamicGraph,
    length_budget_m: float,
    crew_node_arrival_s: list[int],
    buffer_s: int = 900,
    protected_nodes: set[int] | None = None,
) -> tuple[DynamicGraph, dict]:
    """Reachability-aware G3(L): prevents temporal smearing / reachability poisoning by
    keeping crew-reachable edges (earliest_block_s - min(t_u, t_v) >= buffer_s) in their own
    contiguous clusters separate from already-imminent unreachable edges."""
    segs, _ = _extract_physical_segments(g)
    threatened = [s for s in segs if s.earliest_future_block_s is not None]
    prot = set() if protected_nodes is None else set(protected_nodes)

    seg_reach: dict[int, bool] = {}
    for s in threatened:
        tu = crew_node_arrival_s[s.u]
        tv = crew_node_arrival_s[s.v]
        t_c = tu if tu < tv else tv
        eb = s.earliest_future_block_s
        seg_reach[s.seg_id] = (eb is not None and t_c < (1 << 45) and (eb - t_c) >= buffer_s)

    node_to_tsegs: dict[int, list[int]] = {}
    for s in threatened:
        node_to_tsegs.setdefault(s.u, []).append(s.seg_id)
        node_to_tsegs.setdefault(s.v, []).append(s.seg_id)

    ordered = sorted(
        threatened,
        key=lambda s: (0 if seg_reach[s.seg_id] else 1, s.earliest_future_block_s, s.road_name or "", s.seg_id),
    )
    assigned: set[int] = set()
    groups: list[list[_PhysicalSeg]] = []

    for seed in ordered:
        if seed.seg_id in assigned:
            continue
        assigned.add(seed.seg_id)
        grp = [seed]
        cur_len = seed.length_m
        seed_t = seed.earliest_future_block_s
        seed_r = seg_reach[seed.seg_id]
        grp_ways = {seed.source_way} if seed.source_way is not None else set()
        grp_names = {seed.road_name} if seed.road_name else set()
        frontier_nodes = {seed.u, seed.v}

        while cur_len < length_budget_m:
            best_cand = None
            best_key = None
            for fn in list(frontier_nodes):
                for nsid in node_to_tsegs.get(fn, ()):
                    if nsid in assigned or seg_reach[nsid] != seed_r:
                        continue
                    cand = segs[nsid]
                    if cur_len + cand.length_m > length_budget_m:
                        continue
                    same_way = 0 if (cand.source_way is not None and cand.source_way in grp_ways) else 1
                    same_name = 0 if (cand.road_name and cand.road_name in grp_names) else 1
                    dt = abs((cand.earliest_future_block_s or 0) - (seed_t or 0))
                    cross_poi = 1 if (fn in prot and same_name == 1) else 0
                    key = (cross_poi, same_way, same_name, dt, cand.length_m, cand.seg_id)
                    if best_key is None or key < best_key:
                        best_key = key
                        best_cand = cand
            if best_cand is None:
                break
            assigned.add(best_cand.seg_id)
            grp.append(best_cand)
            cur_len += best_cand.length_m
            if best_cand.source_way is not None:
                grp_ways.add(best_cand.source_way)
            if best_cand.road_name:
                grp_names.add(best_cand.road_name)
            frontier_nodes.add(best_cand.u)
            frontier_nodes.add(best_cand.v)
        groups.append(grp)

    label = f"G3r_{int(length_budget_m)}m"
    g3r = _attach_groups(g, label, groups)
    meta = _summarize_abstraction(label, segs, g3r)
    meta["length_budget_m"] = length_budget_m
    return g3r, meta


# ---------------------------------------------------------------------------
# G4: Articulation / bridge bottlenecks disconnecting villages from all shelters
# ---------------------------------------------------------------------------

def _find_separating_bridges(
    n_nodes: int,
    super_edges: list[tuple[int, int, int]],
    villages: set[int],
    shelters: set[int],
) -> set[int]:
    """Iterative Tarjan bridge-finding on super-edge multigraph; returns super-edge indices
    whose removal disconnects at least one village from ALL shelters."""
    adj: list[list[tuple[int, int]]] = [[] for _ in range(n_nodes)]
    for se_id, u, v in super_edges:
        if u == v:
            continue
        adj[u].append((v, se_id))
        adj[v].append((u, se_id))

    disc = [-1] * n_nodes
    low = [0] * n_nodes
    parent = [-1] * n_nodes
    parent_edge = [-1] * n_nodes
    timer = 0
    order: list[int] = []
    # Bridge check: se_id connecting (p, child) is bridge iff low[child] > disc[p]
    bridge_child: dict[int, int] = {}

    for root in range(n_nodes):
        if disc[root] != -1 or not adj[root]:
            continue
        # Iterative DFS
        stack: list[tuple[int, int]] = [(root, 0)]
        disc[root] = low[root] = timer
        timer += 1
        order.append(root)
        while stack:
            u, idx = stack[-1]
            if idx < len(adj[u]):
                stack[-1] = (u, idx + 1)
                v, se_id = adj[u][idx]
                if se_id == parent_edge[u]:
                    continue
                if disc[v] == -1:
                    parent[v] = u
                    parent_edge[v] = se_id
                    disc[v] = low[v] = timer
                    timer += 1
                    order.append(v)
                    stack.append((v, 0))
                else:
                    if disc[v] < low[u]:
                        low[u] = disc[v]
            else:
                stack.pop()
                p = parent[u]
                if p != -1:
                    if low[u] < low[p]:
                        low[p] = low[u]
                    if low[u] > disc[p]:
                        bridge_child[parent_edge[u]] = u

    if not bridge_child:
        return set()

    # Subtree counts of villages and shelters in each DFS tree
    sub_v = [1 if u in villages else 0 for u in range(n_nodes)]
    sub_s = [1 if u in shelters else 0 for u in range(n_nodes)]
    comp_root = [0] * n_nodes
    for u in order:
        comp_root[u] = u if parent[u] == -1 else comp_root[parent[u]]
    for u in reversed(order):
        p = parent[u]
        if p != -1:
            sub_v[p] += sub_v[u]
            sub_s[p] += sub_s[u]

    separating: set[int] = set()
    for se_id, child in bridge_child.items():
        rt = comp_root[child]
        tot_v = sub_v[rt]
        tot_s = sub_s[rt]
        if tot_s == 0 or tot_v == 0:
            continue
        # Cutting bridge separates subtree(child) from rest(rt)
        cv, cs = sub_v[child], sub_s[child]
        rv, rs = tot_v - cv, tot_s - cs
        # Village side has >= 1 village and 0 shelters (while whole component had >= 1 shelter)
        if (cv > 0 and cs == 0) or (rv > 0 and rs == 0):
            separating.add(se_id)

    return separating


def build_corridors_g4(
    g: DynamicGraph,
    villages: list[int],
    shelters: list[int],
    protected_nodes: set[int] | None = None,
    *,
    dynamic: bool = False,
) -> tuple[DynamicGraph, dict]:
    """G4: Articulation / bridge bottlenecks whose blocking disconnects villages from all shelters.

    dynamic=False (G4a): Static bridges in the t=0 open graph.
    dynamic=True  (G4b): Includes dynamic last-exit bridges that become bridges after earlier-blocked
                         edges are removed chronologically.
    """
    prot = set(villages) | set(shelters)
    if protected_nodes is not None:
        prot |= set(protected_nodes)
    v_set = set(villages)
    s_set = set(shelters)

    segs, _ = _extract_physical_segments(g)
    # Exclude segments already burning at t=0
    open_mask = [not s.blocked_at_zero for s in segs]
    chains = _contract_super_edges(g, segs, prot, active_seg_mask=open_mask)

    # Endpoints and earliest fire arrival time for each super-edge chain
    se_meta: list[tuple[int, int, int, int | None]] = []  # (se_id, u_end, v_end, earliest_block_s)
    for idx, ch in enumerate(chains):
        if len(ch) == 1:
            u_end, v_end = ch[0].u, ch[0].v
        else:
            # Find endpoints: nodes of degree 1 inside the chain
            deg: dict[int, int] = {}
            for s in ch:
                deg[s.u] = deg.get(s.u, 0) + 1
                deg[s.v] = deg.get(s.v, 0) + 1
            ends = [n for n, d in deg.items() if d == 1]
            if len(ends) == 2:
                u_end, v_end = ends[0], ends[1]
            else:
                # Cycle (cannot be a bridge)
                u_end, v_end = ch[0].u, ch[0].u
        onsets = [s.earliest_future_block_s for s in ch if s.earliest_future_block_s is not None]
        se_meta.append((idx, u_end, v_end, min(onsets) if onsets else None))

    # 1. Static bridges at t = 0
    all_se = [(idx, u, v) for idx, u, v, _ in se_meta]
    sep_ids = _find_separating_bridges(g.n_nodes, all_se, v_set, s_set)
    chosen_ids = {idx for idx in sep_ids if se_meta[idx][3] is not None}

    # 2. Dynamic bridges (optional G4b): evaluate at distinct fire-arrival timestamps
    if dynamic:
        times = sorted({t for _, _, _, t in se_meta if t is not None})
        # Sample up to 80 distinct chronological timestamps (or all if <= 80) for speed
        if len(times) > 80:
            step = max(1, len(times) // 80)
            eval_times = times[::step]
            if times[-1] not in eval_times:
                eval_times.append(times[-1])
        else:
            eval_times = times
        for t in eval_times:
            rem_se = [(idx, u, v) for idx, u, v, bt in se_meta if bt is None or bt >= t]
            dyn_sep = _find_separating_bridges(g.n_nodes, rem_se, v_set, s_set)
            for idx in dyn_sep:
                if se_meta[idx][3] is not None:
                    chosen_ids.add(idx)

    groups = [chains[idx] for idx in sorted(chosen_ids)]
    label = "G4b_dynamic_bridge" if dynamic else "G4a_static_bridge"
    g4 = _attach_groups(g, label, groups)
    meta = _summarize_abstraction(label, segs, g4)
    meta["static_bridge_count"] = len({idx for idx in sep_ids if se_meta[idx][3] is not None})
    meta["selected_bridge_count"] = len(groups)
    return g4, meta


def _summarize_abstraction(strategy: str, segs: list[_PhysicalSeg], g_out: DynamicGraph) -> dict:
    total_phys = len(segs)
    threat_phys = sum(1 for s in segs if s.earliest_future_block_s is not None)
    corrs = list(g_out.corridors.values())
    lengths = sorted(c.length_m for c in corrs)
    edges_per = sorted(c.undirected_count for c in corrs)

    def _pct(arr: list[float], p: float) -> float:
        if not arr:
            return 0.0
        k = (len(arr) - 1) * p
        f = math.floor(k)
        c = math.ceil(k)
        if f == c:
            return float(arr[int(k)])
        return float(arr[f] * (c - k) + arr[c] * (k - f))

    return {
        "strategy": strategy,
        "total_physical_edges": total_phys,
        "threatened_physical_edges": threat_phys,
        "n_defendable_corridors": len(corrs),
        "compression_ratio_vs_g1": round(threat_phys / len(corrs), 2) if corrs else 0.0,
        "total_corridor_length_km": round(sum(lengths) / 1000.0, 2),
        "median_length_m": round(_pct(lengths, 0.5), 1),
        "p90_length_m": round(_pct(lengths, 0.9), 1),
        "max_length_m": round(max(lengths), 1) if lengths else 0.0,
        "median_edges_per_corridor": round(_pct([float(x) for x in edges_per], 0.5), 1),
        "max_edges_per_corridor": max(edges_per) if edges_per else 0,
    }
