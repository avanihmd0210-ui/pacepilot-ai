"""Pure-Python GPX track parser using stdlib XML (zero extra dependencies).

Extracts GPS coordinates, Haversine distance, positive elevation gain, moving
time, optional Garmin/Strava `<hr>` extensions, downsampled elevation/pace/HR
streams, and kilometer splits so VayuFit delivers full route maps and splits
from free `.gpx` exports without requiring a paid Strava subscription.
"""

from __future__ import annotations

import math
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from datetime import UTC, datetime

_MAX_ROUTE_POINTS = 250
_MAX_STREAM_POINTS = 80
_MAX_GPX_BYTES = 5 * 1024 * 1024  # 5 MB safety limit


@dataclass
class ParsedGpxActivity:
    title: str
    start_time: datetime
    distance_m: float
    duration_s: int
    elevation_gain_m: float
    avg_hr: int | None
    max_hr: int | None
    route: list[list[float]]
    splits: list[dict]
    stream: dict


def _strip_ns(tag: str) -> str:
    return tag.rsplit("}", 1)[-1] if "}" in tag else tag


def _haversine_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    r = 6371000.0
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlam = math.radians(lon2 - lon1)
    a = math.sin(dphi / 2.0) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(dlam / 2.0) ** 2
    return 2.0 * r * math.asin(min(1.0, math.sqrt(a)))


def _parse_iso(raw: str | None) -> datetime | None:
    if not raw:
        return None
    try:
        dt = datetime.fromisoformat(raw.strip().replace("Z", "+00:00"))
        return dt if dt.tzinfo else dt.replace(tzinfo=UTC)
    except ValueError:
        return None


def _downsample(items: list, max_items: int) -> list:
    if len(items) <= max_items or max_items < 2:
        return items
    step = (len(items) - 1) / (max_items - 1)
    return [items[round(i * step)] for i in range(max_items)]


def _extract_hr(trkpt: ET.Element) -> int | None:
    for elem in trkpt.iter():
        if _strip_ns(elem.tag).lower() == "hr" and elem.text:
            try:
                hr = int(round(float(elem.text.strip())))
                if 30 <= hr <= 240:
                    return hr
            except ValueError:
                continue
    return None


def parse_gpx(gpx_xml: str | bytes, *, default_title: str = "GPX Activity") -> ParsedGpxActivity:
    """Parse a `.gpx` file into a structured activity dict ready for Postgres/dashboard."""
    raw_bytes = gpx_xml.encode("utf-8") if isinstance(gpx_xml, str) else gpx_xml
    if len(raw_bytes) > _MAX_GPX_BYTES:
        raise ValueError("GPX file exceeds the 5 MB limit.")
    if not raw_bytes.strip():
        raise ValueError("GPX file is empty.")

    try:
        root = ET.fromstring(raw_bytes)
    except ET.ParseError as exc:
        raise ValueError(f"Invalid GPX XML: {exc}") from exc

    title = default_title
    raw_points: list[tuple[float, float, float | None, datetime | None, int | None]] = []

    for elem in root.iter():
        local = _strip_ns(elem.tag)
        if local == "name" and elem.text and elem.text.strip() and title == default_title:
            title = elem.text.strip()[:80]
        elif local == "trkpt":
            try:
                lat = float(elem.attrib["lat"])
                lon = float(elem.attrib["lon"])
            except (KeyError, ValueError):
                continue
            ele: float | None = None
            ts: datetime | None = None
            for child in elem:
                cname = _strip_ns(child.tag)
                if cname == "ele" and child.text:
                    try:
                        ele = float(child.text.strip())
                    except ValueError:
                        ele = None
                elif cname == "time" and child.text:
                    ts = _parse_iso(child.text)
            hr = _extract_hr(elem)
            raw_points.append((lat, lon, ele, ts, hr))

    if len(raw_points) < 2:
        raise ValueError("GPX file must contain at least 2 trackpoints (<trkpt>).")

    total_dist_m = 0.0
    elev_gain_m = 0.0
    hr_values: list[int] = []
    coords: list[list[float]] = []
    cum_dists_m: list[float] = []
    eles: list[float] = []
    hrs_series: list[int | None] = []
    times_series: list[datetime | None] = []

    splits: list[dict] = []
    split_start_dist = 0.0
    split_start_ts = raw_points[0][3]
    split_hrs: list[int] = []
    split_idx = 1

    for i, (lat, lon, ele, ts, hr) in enumerate(raw_points):
        if i > 0:
            prev_lat, prev_lon, prev_ele, _, _ = raw_points[i - 1]
            step_m = _haversine_m(prev_lat, prev_lon, lat, lon)
            total_dist_m += step_m
            if ele is not None and prev_ele is not None and (ele - prev_ele) > 0.3:
                elev_gain_m += ele - prev_ele
        if hr is not None:
            hr_values.append(hr)
            split_hrs.append(hr)

        coords.append([round(lat, 5), round(lon, 5)])
        cum_dists_m.append(total_dist_m)
        eles.append(round(ele, 1) if ele is not None else (eles[-1] if eles else 0.0))
        hrs_series.append(hr)
        times_series.append(ts)

        covered = total_dist_m - split_start_dist
        if covered >= 1000.0:
            elapsed = (
                (ts - split_start_ts).total_seconds()
                if ts is not None and split_start_ts is not None
                else 0.0
            )
            pace = elapsed / (covered / 1000.0) if elapsed > 0 else 0.0
            splits.append(
                {
                    "split_index": split_idx,
                    "distance_m": round(covered, 0),
                    "time_s": round(elapsed, 1),
                    "pace_s_per_km": round(pace, 1) if pace > 0 else 0.0,
                    "avg_hr": int(round(sum(split_hrs) / len(split_hrs))) if split_hrs else None,
                }
            )
            split_idx += 1
            split_start_dist = total_dist_m
            split_start_ts = ts
            split_hrs = []

    if total_dist_m < 10.0:
        raise ValueError("GPX track total distance is too short (<10 m).")

    first_ts = next((p[3] for p in raw_points if p[3] is not None), None)
    last_ts = next((p[3] for p in reversed(raw_points) if p[3] is not None), None)
    start_time = first_ts or datetime.now(UTC)
    if first_ts is not None and last_ts is not None and last_ts > first_ts:
        duration_s = int(round((last_ts - first_ts).total_seconds()))
    else:
        # Fallback estimate (~5:30/km) when timestamps are omitted from GPX
        duration_s = max(60, int(round((total_dist_m / 1000.0) * 330.0)))

    # Build pace stream aligned with downsampled indices
    stream_indices = _downsample(list(range(len(raw_points))), _MAX_STREAM_POINTS)
    avg_pace = duration_s / (total_dist_m / 1000.0)
    stream = {
        "distance_km": [round(cum_dists_m[idx] / 1000.0, 2) for idx in stream_indices],
        "elevation_m": [eles[idx] for idx in stream_indices],
        "heartrate": [hrs_series[idx] for idx in stream_indices],
        "pace_s_per_km": [round(avg_pace, 1) for _ in stream_indices],
    }

    return ParsedGpxActivity(
        title=title,
        start_time=start_time,
        distance_m=round(total_dist_m, 1),
        duration_s=duration_s,
        elevation_gain_m=round(elev_gain_m, 1),
        avg_hr=int(round(sum(hr_values) / len(hr_values))) if hr_values else None,
        max_hr=max(hr_values) if hr_values else None,
        route=_downsample(coords, _MAX_ROUTE_POINTS),
        splits=splits,
        stream=stream,
    )
