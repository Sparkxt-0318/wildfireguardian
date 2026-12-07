"""Sensor models. All times in seconds after the fire's t0 (t0 itself is fixed per fire; scan schedules are anchored
to UTC through t0_epoch, the UNIX time of t0).

A sensor sees the fire at the first look (scan or overpass) at or after T_A, the earliest time the burned area reaches
the sensor's smallest detectable area A (area.time_area_reaches). Detection time delivered to the user = look + D.
"""
from __future__ import annotations

import numpy as np


def next_scan(t: float, period: float, phase: float, t0_epoch: float) -> float:
    """First scan time >= t for scans at UTC epoch times phase + k*period (all seconds)."""
    if not np.isfinite(t):
        return float("inf")
    abs_t = t0_epoch + t
    k = np.ceil((abs_t - phase) / period - 1e-9)
    return float(phase + k * period - t0_epoch)


def detect_periodic(T_A: float, R: float, D: float, phase: float, t0_epoch: float) -> float:
    """Periodic sensor (geostationary or generic): revisit R, phase (s of UTC epoch), delivery delay D."""
    return next_scan(T_A, R, phase, t0_epoch) + D


def detect_periodic_mean(T_A: float, R: float, D: float, n_phase: int = 12) -> float:
    """Mean detection time over n_phase equally spaced scan phases (no UTC anchor): T_A + mean wait + D.
    Mean wait over phases k*R/n_phase, k = 0..n-1, is R*(n-1)/(2n)."""
    if not np.isfinite(T_A):
        return float("inf")
    return T_A + R * (n_phase - 1) / (2.0 * n_phase) + D


def detect_passes(T_A: float, passes_s: np.ndarray, D: float = 0.0):
    """Polar orbiter: first overpass time >= T_A (passes in s after t0, sorted). Returns (time + D, pass index)."""
    i = int(np.searchsorted(passes_s, T_A, side="left"))
    if not np.isfinite(T_A) or i >= len(passes_s):
        return float("inf"), None
    return float(passes_s[i]) + D, i


def within_one_overpass(i_sim, i_obs) -> bool:
    return i_sim is not None and i_obs is not None and abs(int(i_sim) - int(i_obs)) <= 1


def false_alerts_per_season(rate_per_1e4km2_day: float, zone_km2: float, season_days: float) -> float:
    """Expected false alerts reaching one community's watch zone per season (arithmetic of the stated inputs)."""
    return rate_per_1e4km2_day * zone_km2 / 1e4 * season_days
