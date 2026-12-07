"""E-a runner (PROTOCOL.md). One frozen run on the test fires:

    PYTHONDONTWRITEBYTECODE=1 python3 run_ea.py --out <dir> [--commit <hash>]
    PYTHONDONTWRITEBYTECODE=1 python3 run_ea.py --smoke --out <scratch dir>   # Phase 1: creek_2020 only, no orders

Writes only into --out. Reads RLF (read only) and A4's order_times.csv.
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import ea_core as ea  # noqa: E402


def write_csv(p, rows, fields):
    with open(p, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        for r in rows:
            w.writerow({k: r.get(k, "") for k in fields})


def recheck(fire, comms):
    """PROTOCOL section 3: recompute L_E, L_U at 40 km/h for every community of one fire; count mismatches."""
    t = time.time()
    rec = ea.recompute_leave_by(fire, [c["entry_node"] for c in comms])
    mism = []
    for c in comms:
        for side, key, lost in (("E", "L_E", "lost_E"), ("U", "L_U", "lost_U")):
            v = rec[side][c["entry_node"]]
            mine = 0 if v is None else int(v)
            if mine != c[key] or (v is None) != c[lost]:
                mism.append({"comm_id": c["comm_id"], "side": side, "rlf": c[key], "recomputed": v})
    return {"fire": fire, "communities": len(comms), "values_compared": 2 * len(comms), "mismatches": len(mism),
            "examples": mism[:5], "wall_s": round(time.time() - t, 1)}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--smoke", action="store_true")
    ap.add_argument("--commit", default="")
    ap.add_argument("--dry", action="store_true",
                    help="Phase 1 only: whole pipeline on creek_2020 with a synthetic order table (not test data)")
    a = ap.parse_args()
    os.makedirs(a.out, exist_ok=True)
    if a.dry:
        synth = os.path.join(a.out, "synthetic_orders.csv")
        with open(synth, "w", newline="") as f:
            w = csv.writer(f)
            w.writerow(["fire", "zone_or_place", "order_type", "local_time", "utc", "source", "date_read"])
            w.writerow(["SYNTH", "Auberry", "synthetic order", "", "2020-09-08 12:00Z", "synthetic", ""])
            w.writerow(["SYNTH", "fire-level", "synthetic first order", "", "2020-09-05 06:00Z", "synthetic", ""])
            w.writerow(["SYNTH", "zone 9", "synthetic order", "", "2020-09-06 06:00Z", "synthetic", ""])
        ea.A4_ORDERS = synth
        ea.FIRE_KEY = {"SYNTH": "creek_2020"}
        ea.MATCH_RULES = {("SYNTH", "Auberry"): ("place", "Auberry CDP", None),
                          ("SYNTH", "fire-level"): ("fire_level", None, None),
                          ("SYNTH", "zone 9"): ("unmatched", "synthetic unmatched", None)}
        ea.TEST_FIRES = ["creek_2020"]

    if a.smoke:
        comms, t0 = ea.load_rlf_communities("creek_2020")
        chk = recheck("creek_2020", comms)
        k, n, s = ea.share_exceeding([c for c in comms if not c["lost_U"]], ea.PASS_DELAY_MIN)
        json.dump({"smoke_fire": "creek_2020 (not test data: no documented order)", "recheck": chk,
                   "smoke_share_delay60_gt_width": [k, n, s]}, open(os.path.join(a.out, "smoke.json"), "w"), indent=1)
        print(json.dumps(chk))
        return

    # ---------------- data
    all_comms, t0s = {}, {}
    for fire in ea.TEST_FIRES:
        all_comms[fire], t0s[fire] = ea.load_rlf_communities(fire)
    lake = ea.lake_nodes_of("eaton_2025")
    orders = ea.load_orders(ea.A4_ORDERS)

    # ---------------- leave-by recheck (PROTOCOL section 3)
    rf = "creek_2020" if a.dry else "eaton_2025"
    checks = [recheck(rf, all_comms[rf])]

    # ---------------- per community table
    pc = []
    for fire in ea.TEST_FIRES:
        for c in all_comms[fire]:
            row = {k: c[k] for k in ("fire", "comm_id", "place", "pop", "L_E", "L_U", "lost_E", "lost_U", "A_E", "A_U")}
            row["width_min"] = round((c["L_U"] - c["L_E"]) / 60, 2)
            row["order_by_lo_utc_d60"] = ea.to_utc(t0s[fire], ea.order_by(c["L_E"], 60)).strftime("%Y-%m-%dT%H:%M:%SZ")
            row["order_by_hi_utc_d60"] = ea.to_utc(t0s[fire], ea.order_by(c["L_U"], 60)).strftime("%Y-%m-%dT%H:%M:%SZ")
            row["delay60_exceeds_width"] = int(ea.delay_term_exceeds_width(c["L_E"], c["L_U"], 60))
            row["matched_orders"] = ""
            pc.append(row)
    pc_by = {(r["fire"], r["comm_id"]): r for r in pc}

    # ---------------- pass mark (PROTOCOL section 7)
    denom = [c for f in ea.TEST_FIRES for c in all_comms[f] if not c["lost_U"]]
    curve = []
    for d in ea.DELAY_SWEEP_MIN:
        k, n, s = ea.share_exceeding(denom, d)
        b = ea.boot_by_fire(denom, d)
        per_fire = {f: ea.share_exceeding([c for c in denom if c["fire"] == f], d) for f in ea.TEST_FIRES}
        curve.append({"delay_min": d, "k": k, "n": n, "share": s, "boot_lo95": b["lo95"], "boot_hi95": b["hi95"],
                      **{"share_" + f: per_fire[f][2] for f in ea.TEST_FIRES},
                      **{"n_" + f: per_fire[f][1] for f in ea.TEST_FIRES}})
    primary = next(r for r in curve if r["delay_min"] == ea.PASS_DELAY_MIN)
    passed = ea.pass_mark(primary["share"])

    # ---------------- matching and descriptive comparison (PROTOCOL sections 4 and 6)
    zones, unmatched = [], []
    for o in orders:
        kind, info, side = o["rule"]
        r = o["row"]
        base = {"fire": r["fire"], "zone_or_place": r["zone_or_place"], "order_type": r["order_type"],
                "utc": r["utc"], "source": r["source"], "rule": kind, "rule_info": info or "", "side": side or ""}
        if kind not in ("place", "fire_level", "sensitivity") or o["T_utc"] is None:
            unmatched.append(dict(base, n_matched=0, why=info))
            continue
        fire = o["fire"]
        rule = ("fire_level", None, None) if kind == "sensitivity" else o["rule"]
        matched = [c for c in all_comms[fire] if ea.match_community(rule, c, lake)]
        if not matched:
            unmatched.append(dict(base, n_matched=0, why="rule applied, no reached community matched"))
            continue
        T = ea.secs_after(t0s[fire], o["T_utc"])
        is_bound = kind in ("fire_level", "sensitivity") or ea.order_kind(r) == "bound"
        for c in matched:
            pr = pc_by[(fire, c["comm_id"])]
            pr["matched_orders"] = (pr["matched_orders"] + ";" if pr["matched_orders"] else "") + \
                "%s@%s" % (r["zone_or_place"], r["utc"])
        for d in ea.DELAY_SWEEP_MIN:
            cls = {"after": 0, "before": 0, "inside": 0, "undetermined": 0}
            m_hi, m_lo, flip_lo, flip_hi = [], [], [], []
            for c in matched:
                lo, hi = ea.order_by_interval(c["L_E"], c["L_U"], d)
                cls[ea.classify_bound(T, lo, hi) if is_bound else ea.classify(T, lo, hi)] += 1
                m_hi.append((T - hi) / 60)
                m_lo.append((T - lo) / 60)
                flip_lo.append(ea.flip_delay_min(T, c["L_E"]))
                flip_hi.append(ea.flip_delay_min(T, c["L_U"]))
            zones.append(dict(base, T_s_after_t0=T, bound=int(is_bound), delay_min=d, n_matched=len(matched),
                              n_after=cls["after"], n_before=cls["before"], n_inside=cls["inside"],
                              n_undetermined=cls["undetermined"],
                              median_T_minus_orderby_hi_min=round(ea.median(m_hi), 1),
                              median_T_minus_orderby_lo_min=round(ea.median(m_lo), 1),
                              median_flip_delay_E_min=round(ea.median(flip_lo), 1),
                              median_flip_delay_U_min=round(ea.median(flip_hi), 1)))
        # baseline B2: order at A - 5 h (roadlayer immediate stage), as an interval over E/U
        cls = {"after": 0, "before": 0, "inside": 0, "undetermined": 0, "no_A": 0}
        for c in matched:
            if c["A_E"] is None or c["A_U"] is None:
                cls["no_A"] += 1
                continue
            lo, hi = c["A_E"] - ea.STAGE_IMMEDIATE_H * 3600, c["A_U"] - ea.STAGE_IMMEDIATE_H * 3600
            cls[ea.classify_bound(T, lo, hi) if is_bound else ea.classify(T, lo, hi)] += 1
        zones.append(dict(base, T_s_after_t0=T, bound=int(is_bound), delay_min="B2_A_minus_5h",
                          n_matched=len(matched), n_after=cls["after"], n_before=cls["before"],
                          n_inside=cls["inside"], n_undetermined=cls["undetermined"]))

    # secondary pass-mark view: communities matched to a place order
    placed = [c for f in ea.TEST_FIRES for c in all_comms[f] if not c["lost_U"]
              and any(o["rule"][0] == "place" and o["fire"] == f and ea.match_community(o["rule"], c, lake)
                      for o in orders if o["fire"])]
    ks, ns, ss = ea.share_exceeding(placed, ea.PASS_DELAY_MIN)

    zf = ["fire", "zone_or_place", "order_type", "utc", "source", "rule", "rule_info", "side", "T_s_after_t0", "bound",
          "delay_min", "n_matched", "n_after", "n_before", "n_inside", "n_undetermined",
          "median_T_minus_orderby_hi_min", "median_T_minus_orderby_lo_min", "median_flip_delay_E_min",
          "median_flip_delay_U_min"]
    write_csv(os.path.join(a.out, "zones.csv"), zones, zf)
    write_csv(os.path.join(a.out, "unmatched_orders.csv"), unmatched,
              ["fire", "zone_or_place", "order_type", "utc", "source", "rule", "why", "n_matched"])
    write_csv(os.path.join(a.out, "communities_orderby.csv"), pc, list(pc[0].keys()))
    write_csv(os.path.join(a.out, "passmark_curve.csv"), curve, list(curve[0].keys()))
    res = {"build": "E-a", "frozen_commit": a.commit, "test_fires": ea.TEST_FIRES,
           "delay_sweep_min": ea.DELAY_SWEEP_MIN, "leave_by_recheck": checks,
           "pass_mark": {"rule": "share of communities (not lost at start in run U) with delay 60 min > L_U - L_E is "
                                 ">= 0.25", "k": primary["k"], "n": primary["n"], "share": primary["share"],
                         "boot_by_fire_95": [primary["boot_lo95"], primary["boot_hi95"]], "pass": passed},
           "secondary_place_matched": {"k": ks, "n": ns, "share": ss},
           "n_orders_in_table": len(orders), "n_unmatched_or_out_of_scope": len(unmatched),
           "n_zone_records": len({(z["fire"], z["zone_or_place"]) for z in zones})}
    json.dump(res, open(os.path.join(a.out, "RESULTS.json"), "w"), indent=1, default=str)
    print(json.dumps(res, indent=1, default=str))


if __name__ == "__main__":
    main()
