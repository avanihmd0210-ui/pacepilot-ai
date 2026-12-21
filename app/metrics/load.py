"""Pure-Python training load (CTL/ATL/TSB), streak, delta, and downsampling engine.

All calculations are deterministic and zero-I/O so they are fully unit-testable:
- CTL (Fitness): 42-day exponential weighted moving average (tau = 42)
- ATL (Fatigue): 7-day exponential weighted moving average (tau = 7)
- TSB (Form): yesterday's CTL minus yesterday's ATL
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import date, timedelta

CTL_TAU_DAYS = 42.0
ATL_TAU_DAYS = 7.0


@dataclass(frozen=True)
class DailyLoadPoint:
    day: date
    load: float
    ctl: float
    atl: float
    tsb: float
    zone: str


def classify_form_zone(tsb: float) -> str:
    """Classify training balance (TSB) into human-readable readiness zones."""
    if tsb > 15.0:
        return "fresh"
    if tsb >= -10.0:
        return "optimal"
    if tsb >= -25.0:
        return "fatigued"
    return "overtrained"


def proxy_daily_load(
    *,
    distance_m: float,
    duration_s: float,
    trimp: float | None,
    sport_type: str,
) -> tuple[float, str]:
    """Compute session training load using TRIMP when HR exists, else a clear proxy.

    Returns `(load_value, load_source)`.
    """
    if trimp is not None and trimp > 0:
        return round(trimp, 1), "trimp"
    if sport_type == "WeightTraining":
        # Conservative session-duration load for resistance training (~0.9 pts/min)
        return round((duration_s / 60.0) * 0.9, 1), "duration_proxy"
    # Endurance distance-based proxy (e.g. 10 km ~ 65 load points)
    km = max(0.0, distance_m / 1000.0)
    return round(km * 6.5, 1), "distance_proxy"


def compute_ctl_atl_tsb(
    daily_loads: dict[date, float],
    *,
    start_day: date,
    end_day: date,
) -> list[DailyLoadPoint]:
    """Compute daily CTL/ATL/TSB curve across `[start_day, end_day]` inclusive."""
    if end_day < start_day:
        return []

    alpha_ctl = 1.0 - math.exp(-1.0 / CTL_TAU_DAYS)
    alpha_atl = 1.0 - math.exp(-1.0 / ATL_TAU_DAYS)

    ctl = 0.0
    atl = 0.0
    points: list[DailyLoadPoint] = []
    cur = start_day
    while cur <= end_day:
        tsb = ctl - atl
        load = max(0.0, float(daily_loads.get(cur, 0.0)))
        ctl = ctl + alpha_ctl * (load - ctl)
        atl = atl + alpha_atl * (load - atl)
        points.append(
            DailyLoadPoint(
                day=cur,
                load=round(load, 1),
                ctl=round(ctl, 1),
                atl=round(atl, 1),
                tsb=round(tsb, 1),
                zone=classify_form_zone(tsb),
            )
        )
        cur += timedelta(days=1)
    return points


def compute_pct_change(current: float, previous: float) -> float | None:
    """Return percentage delta rounded to 1 decimal, or None when prior baseline is 0."""
    if previous <= 0:
        return None
    return round((current - previous) / previous * 100.0, 1)


def compute_streaks(active_days: set[date], *, today: date) -> tuple[int, int]:
    """Return `(current_streak_days, longest_streak_days)`."""
    if not active_days:
        return 0, 0

    sorted_days = sorted(active_days)
    longest = 1
    run = 1
    for i in range(1, len(sorted_days)):
        if (sorted_days[i] - sorted_days[i - 1]).days == 1:
            run += 1
            if run > longest:
                longest = run
        else:
            run = 1

    anchor = today if today in active_days else (today - timedelta(days=1) if (today - timedelta(days=1)) in active_days else None)
    if anchor is None:
        return 0, longest

    current = 0
    cursor = anchor
    while cursor in active_days:
        current += 1
        cursor -= timedelta(days=1)
    return current, longest


def estimate_race_readiness(
    *,
    weekly_distance_km: float,
    weekly_goal_km: float,
    latest_tsb: float,
    best_recent_pace_s_per_km: float | None,
    race_distance_km: float | None,
    race_target_time_s: int | None,
) -> dict[str, float | int | str | None]:
    """Estimate race readiness score (0–100) and projected finish time (Riegel formula)."""
    projected_time_s: int | None = None
    if best_recent_pace_s_per_km and best_recent_pace_s_per_km > 0 and race_distance_km and race_distance_km > 0:
        # Assume baseline effort corresponds to a 10 km threshold-adjusted reference
        ref_dist = 10.0
        ref_time = best_recent_pace_s_per_km * ref_dist
        projected_time_s = int(round(ref_time * (race_distance_km / ref_dist) ** 1.06))

    vol_ratio = min(1.0, weekly_distance_km / weekly_goal_km) if weekly_goal_km > 0 else 0.0
    form_score = 1.0 if -5 <= latest_tsb <= 20 else (0.75 if -18 <= latest_tsb < -5 or latest_tsb > 20 else 0.45)
    pace_factor = 1.0
    if projected_time_s and race_target_time_s and race_target_time_s > 0:
        pace_factor = max(0.3, min(1.0, race_target_time_s / projected_time_s))

    readiness_pct = int(round((vol_ratio * 0.45 + form_score * 0.25 + pace_factor * 0.30) * 100))
    label = (
        "Race-ready"
        if readiness_pct >= 82
        else ("On track" if readiness_pct >= 65 else ("Building base" if readiness_pct >= 45 else "Early phase"))
    )
    return {
        "readiness_pct": max(0, min(100, readiness_pct)),
        "readiness_label": label,
        "projected_time_s": projected_time_s,
    }


def downsample_series(points: list[dict], max_points: int = 120) -> list[dict]:
    """Evenly downsample large time series while preserving first and last points."""
    if len(points) <= max_points or max_points < 2:
        return points
    step = (len(points) - 1) / (max_points - 1)
    indices = [round(i * step) for i in range(max_points)]
    return [points[idx] for idx in indices]
