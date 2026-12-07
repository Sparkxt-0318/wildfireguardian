"""Polar-orbiter overpass times over a fire, derived from the FIRMS archive country files on disk (keyless).

Method. For each satellite in the files, take every FIRMS detection (any confidence) inside a wide box: the fire's
final-perimeter bounding box widened by BOX_DEG degrees, from t0 - BEFORE_H to t0 + AFTER_H. Sort by acquisition
time; a gap of more than GAP_MIN minutes starts a new pass. Each pass gets one time: the acquisition time of the
pass's detection nearest to the ignition point. A pass therefore exists only if the satellite detected SOMETHING in
the wide box; passes with no detection anywhere in the box are missed (limit). FIRMS acq_time is to the minute.

Observed first FIRMS detection: the earliest detection at or after t0 within OBS_BUF_M of the final perimeter
(same files, same satellites). Its pass index is the index of the pass that contains it.
"""
from __future__ import annotations

import math
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

BOX_DEG = 3.0
BEFORE_H = 24
AFTER_H = 96
GAP_MIN = 20
OBS_BUF_M = 1000.0


def _sat_name(row_sat, instrument):
    s = str(row_sat)
    return {"N": "VIIRS S-NPP", "1": "VIIRS NOAA-20", "N20": "VIIRS NOAA-20", "2": "VIIRS NOAA-21", "N21": "VIIRS NOAA-21",
            "Terra": "MODIS Terra", "Aqua": "MODIS Aqua", "T": "MODIS Terra", "A": "MODIS Aqua"}.get(s, "%s %s" % (instrument, s))


def load_firms(files, box, t0_epoch):
    """Rows of the FIRMS files inside box (w, s, e, n) and the time window. Returns a DataFrame with t_s (s after t0)."""
    w, s, e, n = box
    out = []
    for f in files:
        df = pd.read_csv(f, usecols=["latitude", "longitude", "acq_date", "acq_time", "satellite", "instrument"],
                         dtype={"acq_time": str, "satellite": str})
        df = df[(df.longitude >= w) & (df.longitude <= e) & (df.latitude >= s) & (df.latitude <= n)]
        if df.empty:
            continue
        hhmm = df.acq_time.str.zfill(4)
        ts = pd.to_datetime(df.acq_date + " " + hhmm.str[:2] + ":" + hhmm.str[2:], utc=True)
        secs = (ts - pd.Timestamp("1970-01-01", tz="UTC")).dt.total_seconds().round().astype("int64")
        df = df.assign(t_s=(secs - t0_epoch).astype(float), file=Path(f).name)
        df = df[(df.t_s >= -BEFORE_H * 3600) & (df.t_s <= AFTER_H * 3600)]
        df["sat"] = [_sat_name(a, b) for a, b in zip(df.satellite, df.instrument)]
        out.append(df)
    return pd.concat(out, ignore_index=True) if out else pd.DataFrame()


def passes_from_rows(df, ign_lon, ign_lat, gap_min=GAP_MIN):
    """Group rows into passes per satellite. Returns list of dicts sorted by time: sat, t_s, n_det, t_first, t_last."""
    passes = []
    for sat, d in df.groupby("sat"):
        d = d.sort_values("t_s")
        t = d.t_s.to_numpy()
        brk = np.nonzero(np.diff(t) > gap_min * 60)[0]
        starts = np.r_[0, brk + 1]
        ends = np.r_[brk + 1, len(t)]
        for a, b in zip(starts, ends):
            g = d.iloc[a:b]
            dist = (g.longitude - ign_lon) ** 2 * math.cos(math.radians(ign_lat)) ** 2 + (g.latitude - ign_lat) ** 2
            passes.append({"sat": sat, "t_s": float(g.t_s.iloc[int(np.argmin(dist.to_numpy()))]), "n_det": int(b - a),
                           "t_first": float(g.t_s.min()), "t_last": float(g.t_s.max())})
    passes.sort(key=lambda p: p["t_s"])
    return passes


def observed_first(df, perim_m, fwd, passes):
    """Earliest detection at or after t0 within OBS_BUF_M of the final perimeter; returns (t_s, sat, pass index)."""
    import shapely
    from shapely.geometry import Point
    zone = perim_m.buffer(OBS_BUF_M)
    shapely.prepare(zone)
    d = df[df.t_s >= 0].sort_values("t_s")
    for _, r in d.iterrows():
        x, y = fwd.transform(float(r.longitude), float(r.latitude))
        if zone.contains(Point(x, y)):
            idx = next((i for i, p in enumerate(passes) if p["sat"] == r.sat and p["t_first"] <= r.t_s <= p["t_last"]),
                       None)
            return float(r.t_s), r.sat, idx
    return None, None, None


def epoch(iso_utc: str) -> int:
    return int(datetime.strptime(iso_utc, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc).timestamp())
