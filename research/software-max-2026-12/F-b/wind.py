"""Hourly ERA5 10 m wind (speed m/s, direction deg FROM) at one point, Open-Meteo historical archive (keyless).

Used as a perfect-forecast proxy (ASSUMED, PROTOCOL.md). Cached as JSON in RUN/cache/F-b/wind/.
"""
import json
import time
import urllib.request
from pathlib import Path

import numpy as np

URL = ("https://archive-api.open-meteo.com/v1/archive?latitude={lat:.4f}&longitude={lon:.4f}&start_date={a}"
       "&end_date={b}&hourly=wind_speed_10m,wind_direction_10m&wind_speed_unit=ms&timezone=GMT")


def fetch(name, lon, lat, start, end, cache_dir):
    p = Path(cache_dir) / f"{name}.json"
    if p.exists():
        return json.loads(p.read_text())
    p.parent.mkdir(parents=True, exist_ok=True)
    url = URL.format(lat=lat, lon=lon, a=start, b=end)
    for attempt in range(5):
        try:
            with urllib.request.urlopen(url, timeout=60) as r:
                d = json.loads(r.read())
            break
        except Exception:
            if attempt == 4:
                raise
            time.sleep(3 * (attempt + 1))
    p.write_text(json.dumps(d))
    return d


def series(d):
    """Return (times datetime64[s] UTC, u_east, v_north) of the wind VECTOR (blowing toward)."""
    h = d["hourly"]
    t = np.array(h["time"], dtype="datetime64[s]")
    sp = np.array([np.nan if x is None else x for x in h["wind_speed_10m"]], float)
    di = np.array([np.nan if x is None else x for x in h["wind_direction_10m"]], float)
    toward = np.radians((di + 180.0) % 360.0)
    return t, sp * np.sin(toward), sp * np.cos(toward)


def mean_wind(t_series, u, v, t_start, hours):
    """Mean wind vector over the hourly samples in [t_start, t_start + hours]. Returns (speed, downwind bearing)."""
    t_start = np.datetime64(t_start, "s")
    sel = (t_series >= t_start) & (t_series <= t_start + np.timedelta64(int(hours) * 3600, "s"))
    if not sel.any() or np.all(np.isnan(u[sel])):
        return 0.0, 0.0
    mu, mv = np.nanmean(u[sel]), np.nanmean(v[sel])
    return float(np.hypot(mu, mv)), float(np.degrees(np.arctan2(mu, mv)) % 360.0)
