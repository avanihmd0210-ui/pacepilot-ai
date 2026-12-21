"""Server-side dashboard aggregation, TTL caching, CSV export, and goals persistence."""

from __future__ import annotations

import csv
import io
import logging
import time
from datetime import UTC, date, datetime, timedelta
from typing import Any

from app.agents.data_agent import build_endurance_context, build_strength_context
from app.dashboard.ai_insights import (
    answer_dashboard_chat,
    generate_dashboard_insights,
    invalidate_insights_cache,
)
from app.dashboard.demo_data import build_demo_dataset
from app.metrics.endurance import resolve_zone_boundaries
from app.metrics.load import (
    compute_ctl_atl_tsb,
    compute_pct_change,
    compute_streaks,
    downsample_series,
    estimate_race_readiness,
    proxy_daily_load,
)
from app.metrics.muscle_mapping import LOWER_GROUPS, PULL_GROUPS, PUSH_GROUPS, UPPER_GROUPS, muscle_groups_for
from app.metrics.strength import epley_e1rm, is_bilateral_dumbbell
from app.models.history import SessionBests
from app.models.profile import AthleteProfile
from app.parsers.gpx import parse_gpx
from app.parsers.hevy_strava_description import parse_hevy_strava_description
from app.storage.db import Database
from app.storage.exercise_history import ExerciseHistoryRepo

logger = logging.getLogger(__name__)

_CACHE: dict[str, tuple[float, Any]] = {}
_CACHE_TTL_S = 60.0
_DEMO_ADDED_ACTIVITIES: list[dict] = []
_DEMO_PLAN_OVERRIDE: list[dict] | None = None

_DAY_NAMES: tuple[str, ...] = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")

_DEFAULT_PLAN: list[dict] = [
    {"day_of_week": 0, "day_name": "Monday", "sport_type": "WeightTraining", "title": "Upper Body Push/Pull", "notes": "Bench press 4x6, row 4x8, shoulder press 3x10"},
    {"day_of_week": 1, "day_name": "Tuesday", "sport_type": "Run", "title": "Easy Aerobic Run", "notes": "6–8 km conversational Z2 + 4 strides"},
    {"day_of_week": 2, "day_name": "Wednesday", "sport_type": "WeightTraining", "title": "Lower Body Strength", "notes": "Squat 4x5, RDL 3x8, lunges 3x10"},
    {"day_of_week": 3, "day_name": "Thursday", "sport_type": "Run", "title": "Tempo / Threshold Run", "notes": "8–10 km with 20 min at Z3–Z4"},
    {"day_of_week": 4, "day_name": "Friday", "sport_type": "WeightTraining", "title": "Full Body Hypertrophy", "notes": "Accessories, core, and posture balance"},
    {"day_of_week": 5, "day_name": "Saturday", "sport_type": "Ride", "title": "Cross-Training Ride", "notes": "30–45 min easy Z2 spin or walk"},
    {"day_of_week": 6, "day_name": "Sunday", "sport_type": "Run", "title": "Sunday Long Run", "notes": "12–18 km steady aerobic progression"},
]


def invalidate_dashboard_cache() -> None:
    _CACHE.clear()
    invalidate_insights_cache()


def _parse_range_bounds(
    range_key: str,
    from_str: str | None,
    to_str: str | None,
    *,
    today: date | None = None,
) -> tuple[date, date, str]:
    end = today or date.today()
    rk = (range_key or "30d").lower()
    if rk == "custom" and from_str and to_str:
        try:
            start = date.fromisoformat(from_str)
            custom_end = date.fromisoformat(to_str)
            if start <= custom_end:
                return start, custom_end, "custom"
        except ValueError:
            pass
    days_map = {"7d": 7, "30d": 30, "90d": 90, "1y": 365}
    days = days_map.get(rk, 30)
    return end - timedelta(days=days - 1), end, rk if rk in days_map else "30d"


def _load_live_dataset(db: Database) -> dict:
    """Load durable activities, metrics, PRs, sets, briefings, and goals from Postgres."""
    with db.connection() as conn:
        act_rows = conn.execute(
            """
            SELECT a.strava_id, a.sport_type, a.title, a.start_date, a.duration_s, a.raw_json,
                   COALESCE(md.metric_value, 0) AS distance_m,
                   COALESCE(mv.metric_value, 0) AS total_volume_kg,
                   mt.metric_value AS trimp
            FROM activities a
            LEFT JOIN metrics md ON md.source_type='activity' AND md.source_id=a.strava_id AND md.metric_key='distance_m'
            LEFT JOIN metrics mv ON mv.source_type='activity' AND mv.source_id=a.strava_id AND mv.metric_key='total_volume_kg'
            LEFT JOIN metrics mt ON mt.source_type='activity' AND mt.source_id=a.strava_id AND mt.metric_key='trimp'
            ORDER BY a.start_date DESC
            """
        ).fetchall()

        briefing_rows = conn.execute(
            """
            SELECT DISTINCT ON (source_id) source_id, analysis_text
            FROM briefings
            WHERE analysis_text IS NOT NULL
            ORDER BY source_id, sent_at DESC
            """
        ).fetchall()
        briefing_map = {int(sid): str(txt) for sid, txt in briefing_rows}

        pr_rows = conn.execute(
            """
            SELECT exercise_template_key, record_type, value, achieved_at
            FROM personal_records
            ORDER BY achieved_at DESC
            LIMIT 12
            """
        ).fetchall()

        profile = _load_profile_with_goals(conn)

    activities: list[dict] = []
    for sid, sport, title, start_dt, dur_s, raw_json, dist_m, vol_kg, trimp in act_rows:
        raw = raw_json if isinstance(raw_json, dict) else {}
        d_m = float(dist_m or raw.get("distance") or 0.0)
        moving_s = int(raw.get("moving_time") or dur_s or 0)
        avg_hr = raw.get("average_heartrate")
        max_hr = raw.get("max_heartrate")
        elev = float(raw.get("total_elevation_gain") or 0.0)
        cad = raw.get("average_cadence")
        cad_spm = round(float(cad) * 2.0, 1) if cad and sport != "WeightTraining" else None
        pace = round(moving_s / (d_m / 1000.0), 1) if d_m > 0 and moving_s > 0 else None
        route_pts = raw.get("gpx_route") if isinstance(raw.get("gpx_route"), list) else []
        splits_list = raw.get("gpx_splits") if isinstance(raw.get("gpx_splits"), list) else []
        stream_obj = raw.get("gpx_stream") if isinstance(raw.get("gpx_stream"), dict) else None
        has_gps = bool(route_pts) or bool((raw.get("map") or {}).get("summary_polyline"))
        source = (
            "gpx_upload"
            if route_pts
            else ("strava_gps" if has_gps else ("manual_log" if sport != "WeightTraining" else "strength_log"))
        )

        activities.append(
            {
                "id": int(sid),
                "sport_type": str(sport),
                "title": str(title),
                "start_date": start_dt.isoformat(),
                "date": start_dt.date().isoformat(),
                "distance_m": d_m,
                "duration_s": int(dur_s or 0),
                "moving_time_s": moving_s,
                "pace_s_per_km": pace,
                "avg_hr": int(round(float(avg_hr))) if avg_hr is not None else None,
                "max_hr": int(round(float(max_hr))) if max_hr is not None else None,
                "elevation_gain_m": elev,
                "cadence_spm": cad_spm,
                "suffer_score": raw.get("suffer_score"),
                "trimp": float(trimp) if trimp is not None else None,
                "total_volume_kg": float(vol_kg or 0.0),
                "has_gps": has_gps,
                "data_source": source,
                "route": route_pts,
                "splits": splits_list,
                "stream": stream_obj,
                "sets": [],
                "briefing": briefing_map.get(int(sid), ""),
            }
        )

    strength_prs = [
        {
            "label": f"{str(key).replace('_', ' ').title()} ({str(rt).replace('_', ' ')})",
            "value": f"{float(val):g}",
            "date": dt.date().isoformat(),
            "category": "strength",
        }
        for key, rt, val, dt in pr_rows
    ]
    return {"activities": activities, "strength_prs": strength_prs, "profile": profile}


def _load_profile_with_goals(conn) -> dict:
    """Read athlete_profile including goal columns if migration 003 is applied."""
    try:
        row = conn.execute(
            """
            SELECT max_hr, resting_hr, lthr, bodyweight_kg, weight_unit, distance_unit, training_goal,
                   weekly_distance_goal_km, race_name, race_date, race_distance_km, race_target_time_s
            FROM athlete_profile
            WHERE id = 1
            """
        ).fetchone()
    except Exception:
        conn.rollback()
        row = conn.execute(
            """
            SELECT max_hr, resting_hr, lthr, bodyweight_kg, weight_unit, distance_unit, training_goal
            FROM athlete_profile
            WHERE id = 1
            """
        ).fetchone()
        if row is None:
            return {"weekly_distance_goal_km": 40.0, "training_goal": "Hybrid — lifting + running, general fitness"}
        return {
            "max_hr": row[0],
            "resting_hr": row[1],
            "lthr": row[2],
            "bodyweight_kg": row[3],
            "weight_unit": row[4],
            "distance_unit": row[5],
            "training_goal": row[6],
            "weekly_distance_goal_km": 40.0,
            "race_name": None,
            "race_date": None,
            "race_distance_km": None,
            "race_target_time_s": None,
        }

    if row is None:
        return {"weekly_distance_goal_km": 40.0, "training_goal": "Hybrid — lifting + running, general fitness"}
    return {
        "max_hr": row[0],
        "resting_hr": row[1],
        "lthr": row[2],
        "bodyweight_kg": row[3],
        "weight_unit": row[4],
        "distance_unit": row[5],
        "training_goal": row[6],
        "weekly_distance_goal_km": float(row[7]) if row[7] is not None else 40.0,
        "race_name": row[8],
        "race_date": row[9].isoformat() if row[9] else None,
        "race_distance_km": float(row[10]) if row[10] is not None else None,
        "race_target_time_s": int(row[11]) if row[11] is not None else None,
    }


def _get_dataset(db: Database | None, *, demo: bool) -> dict:
    if demo or db is None:
        base = build_demo_dataset()
        if not _DEMO_ADDED_ACTIVITIES:
            return base
        combined = sorted(
            [*_DEMO_ADDED_ACTIVITIES, *base["activities"]],
            key=lambda a: a["start_date"],
            reverse=True,
        )
        return {**base, "activities": combined}
    key = "live_dataset"
    now = time.time()
    cached = _CACHE.get(key)
    if cached and (now - cached[0]) < _CACHE_TTL_S:
        return cached[1]
    data = _load_live_dataset(db)
    _CACHE[key] = (now, data)
    return data


def _daily_loads_from_activities(activities: list[dict]) -> tuple[dict[date, float], str]:
    daily: dict[date, float] = {}
    has_trimp = False
    for act in activities:
        d = date.fromisoformat(act["date"])
        val, src = proxy_daily_load(
            distance_m=float(act.get("distance_m") or 0.0),
            duration_s=float(act.get("duration_s") or 0.0),
            trimp=act.get("trimp"),
            sport_type=str(act.get("sport_type") or ""),
        )
        if src == "trimp":
            has_trimp = True
        daily[d] = daily.get(d, 0.0) + val
    return daily, ("trimp" if has_trimp else "distance_proxy")


def _compute_endurance_prs(activities: list[dict]) -> list[dict]:
    """Compute best 5K, 10K, half marathon, longest run, and biggest climb."""
    runs = [a for a in activities if a["sport_type"] == "Run" and a["distance_m"] > 0 and a["moving_time_s"] > 0]
    prs: list[dict] = []

    def _best_for_bracket(label: str, min_m: float, max_m: float, target_m: float) -> None:
        candidates = [r for r in runs if min_m <= r["distance_m"] <= max_m]
        if not candidates:
            return
        best = min(candidates, key=lambda r: r["moving_time_s"] / r["distance_m"])
        est_s = int(round((best["moving_time_s"] / best["distance_m"]) * target_m))
        mins, secs = divmod(est_s, 60)
        hours, mins = divmod(mins, 60)
        formatted = f"{hours}:{mins:02d}:{secs:02d}" if hours else f"{mins}:{secs:02d}"
        prs.append({"label": label, "value": formatted, "date": best["date"], "category": "endurance", "estimated": True})

    _best_for_bracket("Best 5K", 4800, 7500, 5000)
    _best_for_bracket("Best 10K", 9500, 14000, 10000)
    _best_for_bracket("Best Half Marathon", 20500, 23500, 21097.5)

    if runs:
        longest = max(runs, key=lambda r: r["distance_m"])
        prs.append(
            {
                "label": "Longest Run",
                "value": f"{longest['distance_m'] / 1000.0:.2f} km",
                "date": longest["date"],
                "category": "endurance",
                "estimated": False,
            }
        )
        climbs = [r for r in runs if (r.get("elevation_gain_m") or 0) > 0]
        if climbs:
            biggest = max(climbs, key=lambda r: float(r.get("elevation_gain_m") or 0))
            prs.append(
                {
                    "label": "Biggest Climb",
                    "value": f"{float(biggest['elevation_gain_m']):.0f} m",
                    "date": biggest["date"],
                    "category": "endurance",
                    "estimated": False,
                }
            )
    return prs


def _period_totals(acts: list[dict]) -> dict[str, float]:
    dist_m = sum(float(a["distance_m"] or 0.0) for a in acts)
    dur_s = sum(float(a["duration_s"] or 0.0) for a in acts)
    elev_m = sum(float(a.get("elevation_gain_m") or 0.0) for a in acts)
    runs = [a for a in acts if a["sport_type"] == "Run" and a["distance_m"] > 0 and a["moving_time_s"] > 0]
    run_dist = sum(float(r["distance_m"]) for r in runs)
    run_time = sum(float(r["moving_time_s"]) for r in runs)
    avg_pace = (run_time / (run_dist / 1000.0)) if run_dist > 0 else 0.0
    return {
        "distance_km": round(dist_m / 1000.0, 2),
        "duration_s": round(dur_s, 0),
        "elevation_m": round(elev_m, 0),
        "avg_pace_s_per_km": round(avg_pace, 1),
        "activity_count": len(acts),
    }


def _sparkline(acts: list[dict], start: date, end: date, key: str) -> list[float]:
    span_days = max(1, (end - start).days + 1)
    buckets = min(8, span_days)
    bucket_size = span_days / buckets
    values = [0.0] * buckets
    for a in acts:
        d = date.fromisoformat(a["date"])
        idx = min(buckets - 1, max(0, int((d - start).days / bucket_size)))
        if key == "distance_km":
            values[idx] += float(a["distance_m"] or 0.0) / 1000.0
        elif key == "duration_s":
            values[idx] += float(a["duration_s"] or 0.0) / 60.0
        elif key == "elevation_m":
            values[idx] += float(a.get("elevation_gain_m") or 0.0)
        elif key == "activity_count":
            values[idx] += 1.0
        elif key == "avg_pace_s_per_km" and a.get("pace_s_per_km"):
            values[idx] = float(a["pace_s_per_km"])
    return [round(v, 1) for v in values]


def get_overview(
    db: Database | None,
    *,
    range_key: str = "30d",
    from_str: str | None = None,
    to_str: str | None = None,
    demo: bool = False,
) -> dict:
    ds = _get_dataset(db, demo=demo)
    acts = ds["activities"]
    profile = ds["profile"]
    start, end, norm_range = _parse_range_bounds(range_key, from_str, to_str)
    window_days = (end - start).days + 1
    prev_end = start - timedelta(days=1)
    prev_start = prev_end - timedelta(days=window_days - 1)

    cur_acts = [a for a in acts if start <= date.fromisoformat(a["date"]) <= end]
    prev_acts = [a for a in acts if prev_start <= date.fromisoformat(a["date"]) <= prev_end]
    cur = _period_totals(cur_acts)
    prev = _period_totals(prev_acts)

    active_days = {date.fromisoformat(a["date"]) for a in acts}
    cur_streak, longest_streak = compute_streaks(active_days, today=date.today())

    # 7-day rolling totals for Goals & readiness
    today = date.today()
    acts_7d = [a for a in acts if (today - timedelta(days=6)) <= date.fromisoformat(a["date"]) <= today]
    dist_7d_km = round(sum(float(a["distance_m"] or 0.0) for a in acts_7d) / 1000.0, 2)
    recent_runs = [a for a in acts[:20] if a["sport_type"] == "Run" and a.get("pace_s_per_km")]
    best_recent_pace = min((float(r["pace_s_per_km"]) for r in recent_runs), default=None)

    daily_loads, load_source = _daily_loads_from_activities(acts)
    load_curve = compute_ctl_atl_tsb(daily_loads, start_day=today - timedelta(days=120), end_day=today)
    latest_load = load_curve[-1] if load_curve else None

    weekly_goal = float(profile.get("weekly_distance_goal_km") or 40.0)
    readiness = estimate_race_readiness(
        weekly_distance_km=dist_7d_km,
        weekly_goal_km=weekly_goal,
        latest_tsb=latest_load.tsb if latest_load else 0.0,
        best_recent_pace_s_per_km=best_recent_pace,
        race_distance_km=profile.get("race_distance_km"),
        race_target_time_s=profile.get("race_target_time_s"),
    )

    days_to_race: int | None = None
    if profile.get("race_date"):
        try:
            days_to_race = (date.fromisoformat(str(profile["race_date"])) - today).days
        except ValueError:
            days_to_race = None

    # Current calendar week (Mon..Sun) completion map for the Overview week strip
    week_monday = today - timedelta(days=today.weekday())
    week_sunday = week_monday + timedelta(days=6)
    week_completed: dict[str, list[str]] = {}
    for a in acts:
        ad = date.fromisoformat(a["date"])
        if week_monday <= ad <= week_sunday:
            week_completed.setdefault(a["date"], []).append(str(a["sport_type"]))

    return {
        "demo": demo or db is None,
        "range": norm_range,
        "from": start.isoformat(),
        "to": end.isoformat(),
        "load_source": load_source,
        "week_completed": week_completed,
        "kpis": {
            "distance_km": {
                "value": cur["distance_km"],
                "delta_pct": compute_pct_change(cur["distance_km"], prev["distance_km"]),
                "sparkline": _sparkline(cur_acts, start, end, "distance_km"),
            },
            "duration_s": {
                "value": cur["duration_s"],
                "delta_pct": compute_pct_change(cur["duration_s"], prev["duration_s"]),
                "sparkline": _sparkline(cur_acts, start, end, "duration_s"),
            },
            "elevation_m": {
                "value": cur["elevation_m"],
                "delta_pct": compute_pct_change(cur["elevation_m"], prev["elevation_m"]),
                "sparkline": _sparkline(cur_acts, start, end, "elevation_m"),
            },
            "avg_pace_s_per_km": {
                "value": cur["avg_pace_s_per_km"],
                "delta_pct": compute_pct_change(cur["avg_pace_s_per_km"], prev["avg_pace_s_per_km"]),
                "sparkline": _sparkline(cur_acts, start, end, "avg_pace_s_per_km"),
            },
            "activity_count": {
                "value": cur["activity_count"],
                "delta_pct": compute_pct_change(cur["activity_count"], prev["activity_count"]),
                "sparkline": _sparkline(cur_acts, start, end, "activity_count"),
            },
        },
        "streaks": {"current_days": cur_streak, "longest_days": longest_streak},
        "goals": {
            "weekly_distance_goal_km": weekly_goal,
            "weekly_distance_done_km": dist_7d_km,
            "race_name": profile.get("race_name"),
            "race_date": profile.get("race_date"),
            "days_to_race": days_to_race,
            "race_distance_km": profile.get("race_distance_km"),
            "race_target_time_s": profile.get("race_target_time_s"),
            **readiness,
        },
        "form": {
            "ctl": latest_load.ctl if latest_load else 0.0,
            "atl": latest_load.atl if latest_load else 0.0,
            "tsb": latest_load.tsb if latest_load else 0.0,
            "zone": latest_load.zone if latest_load else "optimal",
        },
        "empty": len(acts) == 0,
    }


def get_charts_payload(
    db: Database | None,
    *,
    range_key: str = "30d",
    from_str: str | None = None,
    to_str: str | None = None,
    demo: bool = False,
) -> dict:
    ds = _get_dataset(db, demo=demo)
    acts = ds["activities"]
    profile = ds["profile"]
    start, end, norm_range = _parse_range_bounds(range_key, from_str, to_str)
    filtered = [a for a in acts if start <= date.fromisoformat(a["date"]) <= end]

    # Weekly training volume (bar chart with toggle for distance / time / elevation)
    weeks: dict[str, dict[str, float]] = {}
    for a in filtered:
        d = date.fromisoformat(a["date"])
        week_start = (d - timedelta(days=d.weekday())).isoformat()
        bucket = weeks.setdefault(week_start, {"distance_km": 0.0, "time_min": 0.0, "elevation_m": 0.0})
        bucket["distance_km"] += float(a["distance_m"] or 0.0) / 1000.0
        bucket["time_min"] += float(a["duration_s"] or 0.0) / 60.0
        bucket["elevation_m"] += float(a.get("elevation_gain_m") or 0.0)
    weekly_volume = [
        {
            "week": wk,
            "distance_km": round(vals["distance_km"], 1),
            "time_min": round(vals["time_min"], 0),
            "elevation_m": round(vals["elevation_m"], 0),
        }
        for wk, vals in sorted(weeks.items())
    ]

    # Pace & HR trend lines (runs sorted chronologically, downsampled cleanly)
    run_points = [
        {
            "date": a["date"],
            "title": a["title"],
            "pace_s_per_km": a["pace_s_per_km"],
            "avg_hr": a["avg_hr"],
        }
        for a in sorted(filtered, key=lambda x: x["start_date"])
        if a["sport_type"] == "Run" and a.get("pace_s_per_km")
    ]
    pace_hr_trend = downsample_series(run_points, max_points=100)

    # CTL / ATL / TSB training load curve
    daily_loads, load_source = _daily_loads_from_activities(acts)
    warmup_start = start - timedelta(days=90)
    full_curve = compute_ctl_atl_tsb(daily_loads, start_day=warmup_start, end_day=end)
    visible_curve = [
        {"date": p.day.isoformat(), "load": p.load, "ctl": p.ctl, "atl": p.atl, "tsb": p.tsb, "zone": p.zone}
        for p in full_curve
        if p.day >= start
    ]
    training_load = downsample_series(visible_curve, max_points=140)

    # HR zone distribution (computed from avg HR across sessions in range)
    boundaries, zone_source, _ = resolve_zone_boundaries(profile.get("max_hr"), profile.get("lthr"))
    zone_minutes: dict[str, float] = {b.name: 0.0 for b in boundaries}
    for a in filtered:
        hr = a.get("avg_hr")
        if hr is None:
            continue
        mins = float(a["duration_s"] or 0.0) / 60.0
        matched = boundaries[-1].name
        for b in boundaries:
            if float(hr) < b.high:
                matched = b.name
                break
        zone_minutes[matched] += mins
    hr_zones = [{"zone": name, "minutes": round(mins, 1)} for name, mins in zone_minutes.items()]

    # 365-day calendar heatmap
    heat_end = date.today()
    heat_start = heat_end - timedelta(days=364)
    day_totals: dict[str, dict[str, Any]] = {}
    for a in acts:
        d_str = a["date"]
        d_obj = date.fromisoformat(d_str)
        if not (heat_start <= d_obj <= heat_end):
            continue
        entry = day_totals.setdefault(d_str, {"date": d_str, "count": 0, "distance_km": 0.0, "minutes": 0.0, "sports": []})
        entry["count"] += 1
        entry["distance_km"] = round(entry["distance_km"] + float(a["distance_m"] or 0.0) / 1000.0, 1)
        entry["minutes"] = round(entry["minutes"] + float(a["duration_s"] or 0.0) / 60.0, 0)
        if a["sport_type"] not in entry["sports"]:
            entry["sports"].append(a["sport_type"])

    endurance_prs = _compute_endurance_prs(acts)
    strength_prs = ds["strength_prs"]

    return {
        "demo": demo or db is None,
        "range": norm_range,
        "load_source": load_source,
        "zone_source": zone_source,
        "weekly_volume": weekly_volume,
        "pace_hr_trend": pace_hr_trend,
        "training_load": training_load,
        "hr_zones": hr_zones,
        "heatmap": list(day_totals.values()),
        "personal_records": endurance_prs + strength_prs,
    }


def get_activities_page(
    db: Database | None,
    *,
    query: str = "",
    sport: str = "",
    min_km: float = 0.0,
    sort_by: str = "start_date",
    sort_dir: str = "desc",
    page: int = 1,
    limit: int = 20,
    demo: bool = False,
) -> dict:
    ds = _get_dataset(db, demo=demo)
    items = list(ds["activities"])

    if query:
        q = query.lower().strip()
        items = [a for a in items if q in a["title"].lower() or q in a["sport_type"].lower()]
    if sport and sport.lower() != "all":
        items = [a for a in items if a["sport_type"].lower() == sport.lower()]
    if min_km > 0:
        items = [a for a in items if (a["distance_m"] / 1000.0) >= min_km]

    allowed_sort = {
        "start_date": lambda a: a["start_date"],
        "distance_m": lambda a: float(a["distance_m"] or 0.0),
        "duration_s": lambda a: int(a["duration_s"] or 0),
        "avg_hr": lambda a: int(a["avg_hr"] or 0),
        "elevation_gain_m": lambda a: float(a.get("elevation_gain_m") or 0.0),
        "pace_s_per_km": lambda a: float(a.get("pace_s_per_km") or 9999.0),
    }
    key_fn = allowed_sort.get(sort_by, allowed_sort["start_date"])
    items.sort(key=key_fn, reverse=(sort_dir.lower() != "asc"))

    total = len(items)
    safe_limit = max(1, min(100, limit))
    safe_page = max(1, page)
    offset = (safe_page - 1) * safe_limit
    sliced = items[offset : offset + safe_limit]

    compact = [
        {
            "id": a["id"],
            "sport_type": a["sport_type"],
            "title": a["title"],
            "date": a["date"],
            "start_date": a["start_date"],
            "distance_m": a["distance_m"],
            "duration_s": a["duration_s"],
            "pace_s_per_km": a["pace_s_per_km"],
            "avg_hr": a["avg_hr"],
            "elevation_gain_m": a["elevation_gain_m"],
            "total_volume_kg": a["total_volume_kg"],
            "has_gps": a["has_gps"],
            "data_source": a["data_source"],
        }
        for a in sliced
    ]
    return {
        "items": compact,
        "total": total,
        "page": safe_page,
        "limit": safe_limit,
        "pages": max(1, (total + safe_limit - 1) // safe_limit),
    }


def get_activity_detail(db: Database | None, activity_id: int, *, demo: bool = False) -> dict | None:
    ds = _get_dataset(db, demo=demo)
    found = next((a for a in ds["activities"] if int(a["id"]) == activity_id), None)
    if found is None:
        return None
    if demo or db is None:
        return found

    # Enrich live strength sessions with sets from Postgres
    detail = dict(found)
    if detail["sport_type"] == "WeightTraining":
        with db.connection() as conn:
            rows = conn.execute(
                """
                SELECT exercise_name, set_index, set_type, weight_kg, reps
                FROM exercise_sets
                WHERE strava_id = %s
                ORDER BY id
                """,
                (activity_id,),
            ).fetchall()
        detail["sets"] = [
            {"exercise_name": str(n), "set_index": int(i), "set_type": str(t), "weight_kg": float(w), "reps": int(r)}
            for n, i, t, w, r in rows
        ]
    return detail


def export_activities_csv(db: Database | None, *, demo: bool = False) -> str:
    ds = _get_dataset(db, demo=demo)
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["Date", "Title", "Sport", "Distance (km)", "Duration (s)", "Pace (s/km)", "Avg HR", "Elevation (m)", "Volume (kg)", "Source"])
    for a in ds["activities"]:
        writer.writerow(
            [
                a["date"],
                a["title"],
                a["sport_type"],
                round(float(a["distance_m"] or 0.0) / 1000.0, 2),
                int(a["duration_s"] or 0),
                a.get("pace_s_per_km") or "",
                a.get("avg_hr") or "",
                a.get("elevation_gain_m") or 0,
                a.get("total_volume_kg") or 0,
                a.get("data_source") or "",
            ]
        )
    return buf.getvalue()


def get_ai_insights(
    db: Database | None,
    *,
    gemini=None,
    model: str | None = None,
    llm_enabled: bool = False,
    demo: bool = False,
) -> dict:
    overview = get_overview(db, range_key="7d", demo=demo)
    ds = _get_dataset(db, demo=demo)
    today = date.today()
    acts_7d = [a for a in ds["activities"] if (today - timedelta(days=6)) <= date.fromisoformat(a["date"]) <= today]
    total_vol_7d = sum(float(a.get("total_volume_kg") or 0.0) for a in acts_7d)
    form = overview["form"]
    acwr = round(form["atl"] / form["ctl"], 2) if form["ctl"] > 0 else None
    goals = overview["goals"]
    cache_key = f"{'demo' if demo or db is None else 'live'}:{today.isoformat()}:{overview['kpis']['activity_count']['value']}"

    today_plan = get_today_plan(db, demo=demo)
    return generate_dashboard_insights(
        cache_key=f"{cache_key}:{today_plan.get('title', '') if today_plan else ''}",
        weekly_distance_km=goals["weekly_distance_done_km"],
        weekly_goal_km=goals["weekly_distance_goal_km"],
        sessions_7d=int(overview["kpis"]["activity_count"]["value"]),
        total_volume_kg_7d=total_vol_7d,
        tsb=float(form["tsb"]),
        form_zone=str(form["zone"]),
        acwr=acwr,
        training_goal=str(ds["profile"].get("training_goal") or "Hybrid fitness"),
        today_plan=today_plan,
        gemini=gemini,
        model=model,
        llm_enabled=llm_enabled and not demo,
    )


def save_goals(db: Database | None, payload: dict, *, demo: bool = False) -> dict:
    weekly_km = payload.get("weekly_distance_goal_km")
    race_name = (str(payload.get("race_name") or "").strip()) or None
    race_date_raw = (str(payload.get("race_date") or "").strip()) or None
    race_dist = payload.get("race_distance_km")
    race_target = payload.get("race_target_time_s")

    weekly_val = float(weekly_km) if weekly_km not in {None, ""} else 40.0
    if weekly_val < 1 or weekly_val > 500:
        raise ValueError("weekly_distance_goal_km must be between 1 and 500.")
    dist_val = float(race_dist) if race_dist not in {None, ""} else None
    target_val = int(race_target) if race_target not in {None, ""} else None
    if race_date_raw is not None:
        date.fromisoformat(race_date_raw)

    result = {
        "weekly_distance_goal_km": weekly_val,
        "race_name": race_name,
        "race_date": race_date_raw,
        "race_distance_km": dist_val,
        "race_target_time_s": target_val,
    }
    if demo or db is None:
        return {**result, "saved": True, "demo": True}

    with db.connection() as conn:
        conn.execute(
            """
            UPDATE athlete_profile
            SET weekly_distance_goal_km = %s,
                race_name = %s,
                race_date = %s,
                race_distance_km = %s,
                race_target_time_s = %s,
                updated_at = now()
            WHERE id = 1
            """,
            (weekly_val, race_name, race_date_raw, dist_val, target_val),
        )
    invalidate_dashboard_cache()
    return {**result, "saved": True, "demo": False}


def get_workout_plan(db: Database | None, *, demo: bool = False) -> list[dict]:
    """Return ordered Mon..Sun workout plan days."""
    if demo or db is None:
        return list(_DEMO_PLAN_OVERRIDE) if _DEMO_PLAN_OVERRIDE is not None else [dict(d) for d in _DEFAULT_PLAN]

    try:
        with db.connection() as conn:
            rows = conn.execute(
                """
                SELECT day_of_week, sport_type, title, notes
                FROM workout_plan_days
                ORDER BY day_of_week
                """
            ).fetchall()
    except Exception:
        logger.warning("workout_plan_days unavailable; returning default starter plan.")
        return [dict(d) for d in _DEFAULT_PLAN]

    if not rows:
        return [dict(d) for d in _DEFAULT_PLAN]

    by_day = {int(dow): (str(st), str(t), str(n)) for dow, st, t, n in rows}
    result: list[dict] = []
    for base in _DEFAULT_PLAN:
        dow = base["day_of_week"]
        if dow in by_day:
            sport, title, notes = by_day[dow]
            result.append(
                {
                    "day_of_week": dow,
                    "day_name": _DAY_NAMES[dow],
                    "sport_type": sport,
                    "title": title,
                    "notes": notes,
                }
            )
        else:
            result.append(dict(base))
    return result


def get_today_plan(db: Database | None, *, demo: bool = False) -> dict | None:
    today_dow = date.today().weekday()
    plan = get_workout_plan(db, demo=demo)
    return next((d for d in plan if d["day_of_week"] == today_dow), None)


def save_workout_plan(db: Database | None, payload: dict, *, demo: bool = False) -> dict:
    global _DEMO_PLAN_OVERRIDE
    raw_days = payload.get("days")
    if not isinstance(raw_days, list) or len(raw_days) != 7:
        raise ValueError("Plan payload must contain a 'days' list of 7 day objects (Mon–Sun).")

    cleaned: list[dict] = []
    for item in raw_days:
        if not isinstance(item, dict):
            raise ValueError("Each plan day must be an object.")
        dow = int(item.get("day_of_week", -1))
        if not (0 <= dow <= 6):
            raise ValueError(f"Invalid day_of_week: {dow}")
        sport = str(item.get("sport_type") or "Rest").strip()[:40] or "Rest"
        title = str(item.get("title") or "Rest / Recovery").strip()[:80] or "Rest / Recovery"
        notes = str(item.get("notes") or "").strip()[:300]
        cleaned.append(
            {
                "day_of_week": dow,
                "day_name": _DAY_NAMES[dow],
                "sport_type": sport,
                "title": title,
                "notes": notes,
            }
        )
    cleaned.sort(key=lambda d: d["day_of_week"])

    if demo or db is None:
        _DEMO_PLAN_OVERRIDE = cleaned
        invalidate_insights_cache()
        return {"days": cleaned, "saved": True, "demo": True}

    with db.connection() as conn:
        for d in cleaned:
            conn.execute(
                """
                INSERT INTO workout_plan_days (day_of_week, sport_type, title, notes, updated_at)
                VALUES (%s, %s, %s, %s, now())
                ON CONFLICT (day_of_week) DO UPDATE SET
                    sport_type = EXCLUDED.sport_type,
                    title = EXCLUDED.title,
                    notes = EXCLUDED.notes,
                    updated_at = now()
                """,
                (d["day_of_week"], d["sport_type"], d["title"], d["notes"]),
            )
    invalidate_dashboard_cache()
    return {"days": cleaned, "saved": True, "demo": False}


def log_workout_from_dashboard(db: Database | None, payload: dict, *, demo: bool = False) -> dict:
    """Parse and save a strength or endurance workout submitted from the dashboard modal."""
    kind = str(payload.get("kind") or "strength").lower()
    date_raw = str(payload.get("date") or date.today().isoformat()).strip()
    workout_day = date.fromisoformat(date_raw)
    now_dt = datetime.now(UTC)
    start_dt = datetime(workout_day.year, workout_day.month, workout_day.day, now_dt.hour, now_dt.minute, tzinfo=UTC)
    synthetic_id = int(now_dt.timestamp() * 1000)

    if kind == "endurance":
        sport = str(payload.get("sport_type") or "Run").strip()
        if sport not in {"Run", "Ride", "Walk"}:
            raise ValueError("sport_type must be Run, Ride, or Walk.")
        distance_km = float(payload.get("distance_km") or 0)
        duration_min = float(payload.get("duration_min") or 0)
        if distance_km <= 0 or duration_min <= 0:
            raise ValueError("distance_km and duration_min must be positive numbers.")
        avg_hr = int(payload["avg_hr"]) if payload.get("avg_hr") not in {None, ""} else None
        cad_spm = float(payload["cadence_spm"]) if payload.get("cadence_spm") not in {None, ""} else None
        elev_m = float(payload.get("elevation_gain_m") or 0)
        title = str(payload.get("title") or f"{sport} — {distance_km:g} km").strip()[:80]
        distance_m = distance_km * 1000.0
        duration_s = int(round(duration_min * 60.0))

        activity = {
            "id": synthetic_id,
            "name": title,
            "sport_type": sport,
            "start_date": start_dt.isoformat().replace("+00:00", "Z"),
            "distance": distance_m,
            "moving_time": duration_s,
            "elapsed_time": duration_s,
            "average_heartrate": avg_hr,
            "max_heartrate": avg_hr + 15 if avg_hr else None,
            "total_elevation_gain": elev_m,
            "average_cadence": cad_spm / 2.0 if cad_spm else None,
            "description": "Logged via VayuFit dashboard",
        }
        profile_dict = _get_dataset(db, demo=demo)["profile"]
        profile = AthleteProfile(
            max_hr=profile_dict.get("max_hr"),
            resting_hr=profile_dict.get("resting_hr"),
            lthr=profile_dict.get("lthr"),
        )
        ctx = build_endurance_context(
            activity,
            {},
            [],
            profile=profile,
            median_28d_distance_m=None,
            acute_7d_load=0.0,
            chronic_28d_load=0.0,
        )
        if demo or db is None:
            pace = round(duration_s / distance_km, 1)
            _DEMO_ADDED_ACTIVITIES.insert(
                0,
                {
                    "id": synthetic_id,
                    "sport_type": sport,
                    "title": title,
                    "start_date": start_dt.isoformat(),
                    "date": workout_day.isoformat(),
                    "distance_m": distance_m,
                    "duration_s": duration_s,
                    "moving_time_s": duration_s,
                    "pace_s_per_km": pace,
                    "avg_hr": avg_hr,
                    "max_hr": avg_hr + 15 if avg_hr else None,
                    "elevation_gain_m": elev_m,
                    "cadence_spm": cad_spm,
                    "suffer_score": None,
                    "trimp": ctx.trimp,
                    "total_volume_kg": 0.0,
                    "has_gps": False,
                    "data_source": "manual_log",
                    "route": [],
                    "splits": [],
                    "stream": None,
                    "sets": [],
                    "briefing": f"**{title}** — {distance_km:.2f} km in {duration_min:.0f} min logged via dashboard.",
                },
            )
            invalidate_insights_cache()
            return {"saved": True, "id": synthetic_id, "title": title, "sport_type": sport, "demo": True}

        history = ExerciseHistoryRepo(db)
        history.record_endurance_session(activity_raw_json=activity, context=ctx)
        history.record_briefing(
            synthetic_id,
            [],
            f"**{title}** — {distance_km:.2f} km in {duration_min:.0f} min logged via dashboard.",
        )
        invalidate_dashboard_cache()
        return {"saved": True, "id": synthetic_id, "title": title, "sport_type": sport, "demo": False}

    # Strength workout
    title = str(payload.get("title") or "Strength Session").strip()[:80] or "Strength Session"
    description = str(payload.get("description") or "").strip()
    if not description:
        raise ValueError("Please enter at least one exercise and set line.")
    parsed = parse_hevy_strava_description(description, title)
    if not parsed.exercises:
        raise ValueError("No sets could be parsed. Example:\nBench Press (Barbell)\nSet 1: 80 kg x 8")

    duration_min = float(payload.get("duration_min") or 0)
    duration_s = int(round(duration_min * 60)) if duration_min > 0 else max(900, sum(len(ex.sets) for ex in parsed.exercises) * 180)
    activity = {
        "id": synthetic_id,
        "name": title,
        "sport_type": "WeightTraining",
        "start_date": start_dt.isoformat().replace("+00:00", "Z"),
        "elapsed_time": duration_s,
        "description": description,
    }
    if demo or db is None:
        s_ctx = build_strength_context(
            activity,
            previous_occurrences={},
            exercise_bests={},
            session_bests=SessionBests(),
        )
        sets_list = [
            {
                "exercise_name": ex.exercise_name,
                "set_index": s.set_index + 1,
                "set_type": s.set_type.value,
                "weight_kg": s.weight_kg,
                "reps": s.reps,
            }
            for ex in s_ctx.exercises
            for s in ex.sets
        ]
        _DEMO_ADDED_ACTIVITIES.insert(
            0,
            {
                "id": synthetic_id,
                "sport_type": "WeightTraining",
                "title": title,
                "start_date": start_dt.isoformat(),
                "date": workout_day.isoformat(),
                "distance_m": 0.0,
                "duration_s": duration_s,
                "moving_time_s": duration_s,
                "pace_s_per_km": None,
                "avg_hr": None,
                "max_hr": None,
                "elevation_gain_m": 0.0,
                "cadence_spm": None,
                "suffer_score": None,
                "trimp": round((duration_s / 60.0) * 0.9, 1),
                "total_volume_kg": s_ctx.total_volume_kg,
                "has_gps": False,
                "data_source": "strength_log",
                "route": [],
                "splits": [],
                "stream": None,
                "sets": sets_list,
                "briefing": f"**{title}** — {s_ctx.total_volume_kg:,.0f} kg across {s_ctx.working_set_count} working sets.",
            },
        )
        invalidate_insights_cache()
        return {
            "saved": True,
            "id": synthetic_id,
            "title": title,
            "sport_type": "WeightTraining",
            "total_volume_kg": s_ctx.total_volume_kg,
            "working_sets": s_ctx.working_set_count,
            "demo": True,
        }

    history = ExerciseHistoryRepo(db)
    s_ctx = build_strength_context(
        activity,
        previous_occurrences={},
        exercise_bests={},
        session_bests=history.get_session_bests(),
    )
    history.record_strength_session(activity_raw_json=activity, context=s_ctx)
    history.record_briefing(
        synthetic_id,
        [],
        f"**{title}** — {s_ctx.total_volume_kg:,.0f} kg across {s_ctx.working_set_count} working sets.",
    )
    invalidate_dashboard_cache()
    return {
        "saved": True,
        "id": synthetic_id,
        "title": title,
        "sport_type": "WeightTraining",
        "total_volume_kg": s_ctx.total_volume_kg,
        "working_sets": s_ctx.working_set_count,
        "demo": False,
    }


def get_strength_analytics(
    db: Database | None,
    *,
    range_key: str = "30d",
    from_str: str | None = None,
    to_str: str | None = None,
    demo: bool = False,
) -> dict:
    """Aggregate muscle-group volume, push/pull ratios, and per-exercise e1RM trends."""
    ds = _get_dataset(db, demo=demo)
    start, end, norm_range = _parse_range_bounds(range_key, from_str, to_str)

    muscle_totals: dict[str, float] = {}
    exercise_series: dict[str, dict[str, float]] = {}
    total_volume_kg = 0.0
    total_sets = 0
    session_count = 0

    lift_acts = [
        a
        for a in ds["activities"]
        if a["sport_type"] == "WeightTraining" and start <= date.fromisoformat(a["date"]) <= end
    ]

    # For live Postgres sessions, pull exercise_sets in one batch query.
    live_sets_by_id: dict[int, list[dict]] = {}
    if not (demo or db is None) and lift_acts:
        ids = [int(a["id"]) for a in lift_acts]
        with db.connection() as conn:
            rows = conn.execute(
                """
                SELECT strava_id, exercise_name, set_type, weight_kg, reps
                FROM exercise_sets
                WHERE strava_id = ANY(%s)
                ORDER BY set_index
                """,
                (ids,),
            ).fetchall()
        for sid, name, stype, w, reps in rows:
            live_sets_by_id.setdefault(int(sid), []).append(
                {
                    "exercise_name": str(name),
                    "set_type": str(stype),
                    "weight_kg": float(w),
                    "reps": int(reps),
                }
            )

    for act in sorted(lift_acts, key=lambda x: x["start_date"]):
        session_count += 1
        d_str = act["date"]
        sets = act["sets"] if (demo or db is None or act.get("sets")) else live_sets_by_id.get(int(act["id"]), [])
        for s in sets:
            if s.get("set_type") == "warmup":
                continue
            name = str(s["exercise_name"])
            w = float(s["weight_kg"])
            reps = int(s["reps"])
            mult = 2.0 if is_bilateral_dumbbell(name) else 1.0
            vol = w * reps * mult
            total_volume_kg += vol
            total_sets += 1

            weights, found = muscle_groups_for(name)
            if found:
                for grp, wt in weights.items():
                    muscle_totals[grp] = muscle_totals.get(grp, 0.0) + vol * wt

            est = epley_e1rm(w, reps)
            if est is not None:
                per_date = exercise_series.setdefault(name, {})
                per_date[d_str] = max(per_date.get(d_str, 0.0), round(est, 1))

    muscle_volumes = [
        {"muscle_group": grp, "volume_kg": round(val, 0)}
        for grp, val in sorted(muscle_totals.items(), key=lambda x: x[1], reverse=True)
    ]
    push_vol = sum(v for g, v in muscle_totals.items() if g in PUSH_GROUPS)
    pull_vol = sum(v for g, v in muscle_totals.items() if g in PULL_GROUPS)
    upper_vol = sum(v for g, v in muscle_totals.items() if g in UPPER_GROUPS)
    lower_vol = sum(v for g, v in muscle_totals.items() if g in LOWER_GROUPS)

    e1rm_payload = {
        name: [{"date": d, "e1rm_kg": v} for d, v in sorted(pts.items())]
        for name, pts in sorted(exercise_series.items(), key=lambda x: len(x[1]), reverse=True)
    }
    return {
        "range": norm_range,
        "session_count": session_count,
        "total_volume_kg": round(total_volume_kg, 0),
        "total_sets": total_sets,
        "push_pull_ratio": round(push_vol / pull_vol, 2) if pull_vol > 0 and push_vol > 0 else None,
        "upper_lower_ratio": round(upper_vol / lower_vol, 2) if lower_vol > 0 and upper_vol > 0 else None,
        "muscle_volumes": muscle_volumes,
        "exercises": list(e1rm_payload.keys()),
        "e1rm_series": e1rm_payload,
    }


def upload_gpx_activity(db: Database | None, payload: dict, *, demo: bool = False) -> dict:
    """Parse a free `.gpx` upload and persist full GPS route, splits, and stream."""
    gpx_text = str(payload.get("gpx_xml") or "")
    sport = str(payload.get("sport_type") or "Run").strip()
    if sport not in {"Run", "Ride", "Walk"}:
        raise ValueError("sport_type must be Run, Ride, or Walk.")
    fallback_title = str(payload.get("title") or "").strip() or f"GPX {sport}"
    parsed = parse_gpx(gpx_text, default_title=fallback_title)
    title = str(payload.get("title") or "").strip() or parsed.title
    synthetic_id = int(datetime.now(UTC).timestamp() * 1000)

    pace = round(parsed.duration_s / (parsed.distance_m / 1000.0), 1) if parsed.distance_m > 0 else None
    activity = {
        "id": synthetic_id,
        "name": title,
        "sport_type": sport,
        "start_date": parsed.start_time.isoformat().replace("+00:00", "Z"),
        "distance": parsed.distance_m,
        "moving_time": parsed.duration_s,
        "elapsed_time": parsed.duration_s,
        "average_heartrate": parsed.avg_hr,
        "max_heartrate": parsed.max_hr,
        "total_elevation_gain": parsed.elevation_gain_m,
        "description": "Uploaded via GPX file in VayuFit",
        "gpx_route": parsed.route,
        "gpx_splits": parsed.splits,
        "gpx_stream": parsed.stream,
    }
    profile_dict = _get_dataset(db, demo=demo)["profile"]
    profile = AthleteProfile(
        max_hr=profile_dict.get("max_hr"),
        resting_hr=profile_dict.get("resting_hr"),
        lthr=profile_dict.get("lthr"),
    )
    ctx = build_endurance_context(
        activity,
        {},
        [],
        profile=profile,
        median_28d_distance_m=None,
        acute_7d_load=0.0,
        chronic_28d_load=0.0,
    )
    summary_text = (
        f"**{title}** — {parsed.distance_m / 1000.0:.2f} km in {parsed.duration_s // 60} min "
        f"({parsed.elevation_gain_m:.0f} m elev gain, {len(parsed.route)} GPS points, {len(parsed.splits)} split(s))."
    )

    if demo or db is None:
        _DEMO_ADDED_ACTIVITIES.insert(
            0,
            {
                "id": synthetic_id,
                "sport_type": sport,
                "title": title,
                "start_date": parsed.start_time.isoformat(),
                "date": parsed.start_time.date().isoformat(),
                "distance_m": parsed.distance_m,
                "duration_s": parsed.duration_s,
                "moving_time_s": parsed.duration_s,
                "pace_s_per_km": pace,
                "avg_hr": parsed.avg_hr,
                "max_hr": parsed.max_hr,
                "elevation_gain_m": parsed.elevation_gain_m,
                "cadence_spm": None,
                "suffer_score": None,
                "trimp": ctx.trimp,
                "total_volume_kg": 0.0,
                "has_gps": True,
                "data_source": "gpx_upload",
                "route": parsed.route,
                "splits": parsed.splits,
                "stream": parsed.stream,
                "sets": [],
                "briefing": summary_text,
            },
        )
        invalidate_insights_cache()
    else:
        history = ExerciseHistoryRepo(db)
        history.record_endurance_session(activity_raw_json=activity, context=ctx)
        history.record_briefing(synthetic_id, [], summary_text)
        invalidate_dashboard_cache()

    return {
        "saved": True,
        "id": synthetic_id,
        "title": title,
        "sport_type": sport,
        "distance_km": round(parsed.distance_m / 1000.0, 2),
        "duration_min": round(parsed.duration_s / 60.0, 1),
        "elevation_gain_m": parsed.elevation_gain_m,
        "gps_points": len(parsed.route),
        "splits": len(parsed.splits),
        "demo": demo or db is None,
    }


def _select_inline_chart(
    message: str,
    charts: dict,
    strength: dict,
) -> dict | None:
    """Attach a live Chart.js payload when a chat message asks for a visual/metric."""
    q = message.lower()

    if any(k in q for k in ("hr zone", "heart rate zone", "heart-rate zone", "zones")):
        return {
            "type": "doughnut",
            "title": "Heart-Rate Zones (minutes)",
            "labels": [z["zone"] for z in charts["hr_zones"]],
            "values": [z["minutes"] for z in charts["hr_zones"]],
            "unit": "min",
        }

    if any(k in q for k in ("load", "ctl", "atl", "tsb", "fatigue chart", "fitness trend")):
        pts = charts["training_load"][-45:]
        return {
            "type": "load",
            "title": "Training Load (CTL / ATL / TSB)",
            "labels": [p["date"][5:] for p in pts],
            "ctl": [p["ctl"] for p in pts],
            "atl": [p["atl"] for p in pts],
            "tsb": [p["tsb"] for p in pts],
        }

    if any(k in q for k in ("muscle", "push", "pull", "balance")):
        mvs = strength["muscle_volumes"][:8]
        if mvs:
            return {
                "type": "bar",
                "title": "Volume by Muscle Group (kg)",
                "labels": [m["muscle_group"].title() for m in mvs],
                "values": [m["volume_kg"] for m in mvs],
                "unit": "kg",
            }

    if any(k in q for k in ("bench", "squat", "deadlift", "overhead", "shoulder", "e1rm", "1rm", "progress", "chart")):
        matched_ex = None
        for ex_name in strength["exercises"]:
            if any(tok in ex_name.lower() for tok in q.split() if len(tok) >= 4):
                matched_ex = ex_name
                break
        if matched_ex is None and strength["exercises"] and any(w in q for w in ("bench", "squat", "deadlift", "e1rm", "strength")):
            matched_ex = strength["exercises"][0]
        if matched_ex:
            pts = strength["e1rm_series"][matched_ex][-20:]
            return {
                "type": "line",
                "title": f"Estimated 1RM — {matched_ex}",
                "labels": [p["date"][5:] for p in pts],
                "values": [p["e1rm_kg"] for p in pts],
                "unit": "kg",
            }

    if any(k in q for k in ("volume", "weekly", "distance chart")):
        pts = charts["weekly_volume"][-8:]
        return {
            "type": "bar",
            "title": "Weekly Distance (km)",
            "labels": [p["week"][5:] for p in pts],
            "values": [p["distance_km"] for p in pts],
            "unit": "km",
        }

    return None


def chat_with_coach(
    db: Database | None,
    *,
    message: str,
    history: list[dict],
    gemini=None,
    model: str | None = None,
    fallback_model: str | None = None,
    llm_enabled: bool = False,
    demo: bool = False,
) -> dict:
    clean = message.strip()
    if not clean:
        raise ValueError("Message cannot be empty.")
    if len(clean) > 1000:
        raise ValueError("Message must be 1000 characters or fewer.")

    overview = get_overview(db, range_key="7d", demo=demo)
    charts = get_charts_payload(db, range_key="30d", demo=demo)
    today_plan = get_today_plan(db, demo=demo)
    ds = _get_dataset(db, demo=demo)

    context = {
        "mode": "demo" if demo or db is None else "live",
        "training_goal": ds["profile"].get("training_goal"),
        "kpis": overview["kpis"],
        "form": overview["form"],
        "goals": overview["goals"],
        "streaks": overview["streaks"],
        "today_plan": today_plan,
        "top_prs": charts["personal_records"][:6],
        "recent_activities": [
            {
                "date": a["date"],
                "title": a["title"],
                "sport": a["sport_type"],
                "distance_km": round(float(a["distance_m"] or 0.0) / 1000.0, 2),
                "duration_min": round(float(a["duration_s"] or 0.0) / 60.0, 0),
                "avg_hr": a.get("avg_hr"),
                "volume_kg": a.get("total_volume_kg") or 0,
            }
            for a in ds["activities"][:6]
        ],
    }
    strength = get_strength_analytics(db, range_key="90d", demo=demo)
    inline_chart = _select_inline_chart(clean, charts, strength)
    context["hr_zones"] = charts["hr_zones"]
    context["strength_summary"] = {
        "total_volume_kg": strength["total_volume_kg"],
        "total_sets": strength["total_sets"],
        "push_pull_ratio": strength["push_pull_ratio"],
        "upper_lower_ratio": strength["upper_lower_ratio"],
        "top_muscles": strength["muscle_volumes"][:5],
    }
    if inline_chart is not None:
        context["inline_chart"] = inline_chart
    reply = answer_dashboard_chat(
        message=clean,
        history=history,
        context=context,
        gemini=gemini,
        model=model,
        fallback_model=fallback_model,
        llm_enabled=llm_enabled and not demo,
    )
    if inline_chart is not None:
        reply["chart"] = inline_chart
    return reply


def current_timestamp_iso() -> str:
    return datetime.now(UTC).isoformat()
