"""Thin Exp 9 compatibility wrapper delegating G4 radiant-heat mode directly to `src/pass4_v3.py`.

Retired the temporary pre-merge physics fallback now that `exp7-radiant-heat-g4`
(`97c2d8e`) is merged into `src/pass4_v3.py`. All G4 constants, tilted-wide
radiant-flux equations, and asymmetric `[0.50, 0.70)` avoidance logic now come
directly from `src/pass4_v3.py`.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .pass4 import (
    P_PASSABLE_BLOCK_THRESHOLD,
    PASS4Evaluation,
    VehicleClass,
)
from .pass4_v3 import (
    G4_ASYMMETRIC_AVOID_P_THRESHOLD,
    G4_MAX_TILT_DEG,
    G4_WIDE_FLAME_LF_MULT,
    G4_WIDE_FLAME_MIN_WIDTH_M,
    Q_CRIT_G4_PHYSICAL_KW_M2,
    PASS4V3Config,
    UpstreamFront,
    evaluate_pass4_v3_point,
    tilted_wide_radiant_flux_vec,
)


@dataclass(frozen=True)
class G4Params:
    q_crit_civ_kw_m2: float = Q_CRIT_G4_PHYSICAL_KW_M2[VehicleClass.CIV]
    q_crit_van_kw_m2: float = Q_CRIT_G4_PHYSICAL_KW_M2[VehicleClass.VAN]
    q_crit_eng_kw_m2: float = Q_CRIT_G4_PHYSICAL_KW_M2[VehicleClass.ENG]
    use_tilted_wide_flame: bool = True
    p_passable_avoid_threshold: float = G4_ASYMMETRIC_AVOID_P_THRESHOLD

    def __post_init__(self) -> None:
        if not (0.0 < self.q_crit_civ_kw_m2 <= self.q_crit_van_kw_m2 <= self.q_crit_eng_kw_m2):
            raise ValueError(
                f"q_crit must satisfy 0 < CIV <= VAN <= ENG; "
                f"got ({self.q_crit_civ_kw_m2}, {self.q_crit_van_kw_m2}, {self.q_crit_eng_kw_m2})"
            )
        if self.p_passable_avoid_threshold < P_PASSABLE_BLOCK_THRESHOLD:
            raise ValueError("p_passable_avoid_threshold must be >= P_PASSABLE_BLOCK_THRESHOLD")

    def q_crit_for(self, vc: VehicleClass) -> float:
        if vc == VehicleClass.CIV:
            return float(self.q_crit_civ_kw_m2)
        if vc == VehicleClass.VAN:
            return float(self.q_crit_van_kw_m2)
        return float(self.q_crit_eng_kw_m2)


def evaluate_pass4_v3_mode(
    road_xy: tuple[float, float],
    t_eval_s: float,
    front: UpstreamFront,
    *,
    mode: str = "legacy",
    wind_mps: float,
    wind_from_deg: float,
    vehicle_class: VehicleClass = VehicleClass.CIV,
    road_elev_m: float | None = None,
    road_slope_pct: float = 0.0,
    telemetry_last_update_s: float | None = None,
    telemetry_alive: bool = True,
    base_cfg: PASS4V3Config | None = None,
    g4: G4Params | None = None,
) -> PASS4Evaluation:
    """Evaluate PASS-4 v3 in `legacy` or `g4` mode via `src/pass4_v3.py`."""
    cfg = base_cfg if base_cfg is not None else PASS4V3Config()
    if mode == "legacy":
        eff_cfg = cfg
    elif mode == "g4":
        gp = g4 if g4 is not None else G4Params()
        eff_cfg = PASS4V3Config.g4_asymmetric_physical(
            vh_default_m=cfg.vh_default_m,
            flame_depth_m=cfg.flame_depth_m,
            byram_intensity_kw_m=cfg.byram_intensity_kw_m,
            is_crown_fire=cfg.is_crown_fire,
            burn_condition=cfg.burn_condition,
            use_slope_wind=cfg.use_slope_wind,
            use_smoke=cfg.use_smoke,
            use_burnout=cfg.use_burnout,
            q_crit_civ_kw_m2=gp.q_crit_civ_kw_m2,
            q_crit_van_kw_m2=gp.q_crit_van_kw_m2,
            q_crit_eng_kw_m2=gp.q_crit_eng_kw_m2,
            use_tilted_wide_flame=gp.use_tilted_wide_flame,
            p_passable_avoid_threshold=gp.p_passable_avoid_threshold,
        )
    else:
        raise ValueError(f"Unsupported mode={mode!r}; expected 'legacy' or 'g4'")

    return evaluate_pass4_v3_point(
        road_xy=road_xy,
        t_eval_s=t_eval_s,
        front=front,
        wind_mps=wind_mps,
        wind_from_deg=wind_from_deg,
        vehicle_class=vehicle_class,
        road_elev_m=road_elev_m,
        road_slope_pct=road_slope_pct,
        telemetry_last_update_s=telemetry_last_update_s,
        telemetry_alive=telemetry_alive,
        cfg=eff_cfg,
    )


def summarize_pass4_pair(
    records: list[dict],
) -> dict:
    """Aggregate legacy vs G4 evaluations keyed by vehicle class and optional truth label."""
    out: dict = {"legacy": {}, "g4_physical": {}, "deltas": {}}
    for vc in ("CIV", "VAN", "ENG"):
        sub = [r for r in records if r["vehicle_class"] == vc]
        n = len(sub)
        if n == 0:
            continue
        leg_b = sum(1 for r in sub if r["legacy_blocked"])
        g4_b = sum(1 for r in sub if r["g4_blocked"])
        leg_hr = sum(1 for r in sub if r["legacy_human_review"])
        g4_hr = sum(1 for r in sub if r["g4_human_review"])
        g4_avoid = sum(1 for r in sub if (not r["g4_blocked"]) and (0.50 <= r["g4_p_passable"] < 0.70))
        flips_open_to_blocked = sum(1 for r in sub if (not r["legacy_blocked"]) and r["g4_blocked"])
        flips_blocked_to_open = sum(1 for r in sub if r["legacy_blocked"] and (not r["g4_blocked"]))
        pos = [r for r in sub if r.get("label_blocked") is True]
        neg = [r for r in sub if r.get("label_blocked") is False]

        def _cls_stats(key_b: str, key_p: str, key_hr: str, avoid_cnt: int) -> dict:
            d = {
                "n_eval": n,
                "blocked_count": sum(1 for r in sub if r[key_b]),
                "blocked_rate": round(sum(1 for r in sub if r[key_b]) / n, 4),
                "human_review_count": sum(1 for r in sub if r[key_hr]),
                "avoid_band_050_070_count": avoid_cnt,
                "mean_p_passable": round(float(np.mean([r[key_p] for r in sub])), 4),
            }
            if pos:
                tp = sum(1 for r in pos if r[key_b])
                d["n_pos"] = len(pos)
                d["tp"] = tp
                d["sensitivity"] = round(tp / len(pos), 4)
                d["fnr"] = round(1.0 - tp / len(pos), 4)
                d["pos_blocked_or_avoid_rate"] = round(
                    sum(1 for r in pos if r[key_b] or r[key_p] < 0.70) / len(pos), 4
                )
            if neg:
                tn = sum(1 for r in neg if not r[key_b])
                d["n_neg"] = len(neg)
                d["tn"] = tn
                d["specificity"] = round(tn / len(neg), 4)
                d["fpr"] = round(1.0 - tn / len(neg), 4)
            return d

        leg_avoid = sum(1 for r in sub if (not r["legacy_blocked"]) and (0.50 <= r["legacy_p_passable"] < 0.70))
        out["legacy"][vc] = _cls_stats("legacy_blocked", "legacy_p_passable", "legacy_human_review", leg_avoid)
        out["g4_physical"][vc] = _cls_stats("g4_blocked", "g4_p_passable", "g4_human_review", g4_avoid)
        out["deltas"][vc] = {
            "blocked_diff": g4_b - leg_b,
            "blocked_rate_diff": round((g4_b - leg_b) / n, 4),
            "human_review_diff": g4_hr - leg_hr,
            "flips_open_to_blocked": flips_open_to_blocked,
            "flips_blocked_to_open": flips_blocked_to_open,
        }
    return out


__all__ = [
    "G4Params",
    "G4_ASYMMETRIC_AVOID_P_THRESHOLD",
    "G4_MAX_TILT_DEG",
    "G4_WIDE_FLAME_LF_MULT",
    "G4_WIDE_FLAME_MIN_WIDTH_M",
    "Q_CRIT_G4_PHYSICAL_KW_M2",
    "evaluate_pass4_v3_mode",
    "summarize_pass4_pair",
    "tilted_wide_radiant_flux_vec",
]
