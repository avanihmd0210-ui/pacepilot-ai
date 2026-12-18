#!/usr/bin/env python3
"""Backfill recent Strava strength & endurance history into Postgres (paginated + idempotent).

Usage:
    python scripts/backfill_history.py --days 90 --per-page 100
"""

from __future__ import annotations

import argparse
import sys
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.agents.data_agent import build_endurance_context, build_strength_context
from app.clients.strava import StravaClient
from app.config import get_settings
from app.metrics.muscle_mapping import normalize_exercise_name
from app.parsers.hevy_strava_description import parse_hevy_strava_description
from app.platform.bootstrap import build_database, build_redis, build_strava_client
from app.storage.exercise_history import ExerciseHistoryRepo
from app.storage.profile import ProfileRepo


def load_strength(strava: StravaClient, history: ExerciseHistoryRepo, activity: dict) -> None:
    detail = strava.get_activity(int(activity["id"]))
    start_time = datetime.fromisoformat(detail["start_date"].replace("Z", "+00:00"))
    parsed = parse_hevy_strava_description(detail.get("description") or "", detail.get("name", "Workout"))

    prev_occ, ex_bests = {}, {}
    for ex in parsed.exercises:
        key = normalize_exercise_name(ex.exercise_name)
        prev = history.get_previous_occurrence(key, before=start_time)
        if prev:
            prev_occ[key] = prev
        ex_bests[key] = history.get_exercise_bests(key)

    context = build_strength_context(
        detail,
        previous_occurrences=prev_occ,
        exercise_bests=ex_bests,
        session_bests=history.get_session_bests(),
    )
    history.record_strength_session(activity_raw_json=detail, context=context)
    print(f"  [lift] {detail.get('name')} ({start_time:%Y-%m-%d}) — {context.total_volume_kg:.0f} kg")


def load_endurance(
    strava: StravaClient,
    history: ExerciseHistoryRepo,
    profile_repo: ProfileRepo,
    activity: dict,
) -> None:
    detail = strava.get_activity(int(activity["id"]))
    start_time = datetime.fromisoformat(detail["start_date"].replace("Z", "+00:00"))
    streams = strava.get_activity_streams(
        int(detail["id"]),
        ["time", "heartrate", "distance", "altitude", "velocity_smooth", "cadence", "grade_smooth", "moving"],
    )
    laps = strava.get_activity_laps(int(detail["id"]))
    acute_7d, chronic_28d, median_28d = history.get_endurance_load_window(start_time)

    context = build_endurance_context(
        detail,
        streams,
        laps,
        profile=profile_repo.get(),
        median_28d_distance_m=median_28d,
        acute_7d_load=acute_7d,
        chronic_28d_load=chronic_28d,
    )
    history.record_endurance_session(activity_raw_json=detail, context=context)
    print(
        f"  [{context.sport_type.lower()}] {detail.get('name')} ({start_time:%Y-%m-%d}) — "
        f"{context.distance_m / 1000.0:.2f} km"
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="Backfill Strava activities into VayuFit Postgres.")
    parser.add_argument("--days", type=int, default=90)
    parser.add_argument("--per-page", type=int, default=100)
    args = parser.parse_args()

    settings = get_settings()
    db = build_database(settings)
    redis = build_redis(settings)
    strava = build_strava_client(settings, db, redis)
    history = ExerciseHistoryRepo(db, cache_ttl_days=settings.strava_cache_ttl_days)
    profile_repo = ProfileRepo(db)

    after_ts = int((datetime.now(UTC) - timedelta(days=args.days)).timestamp())
    activities = strava.list_all_activities(after=after_ts, per_page=args.per_page)
    activities.sort(key=lambda a: a["start_date"])

    print(f"Found {len(activities)} activities in the trailing {args.days} day(s).")
    for activity in activities:
        if activity.get("sport_type") == "WeightTraining":
            load_strength(strava, history, activity)
        else:
            load_endurance(strava, history, profile_repo, activity)
        time.sleep(0.4)

    print("Backfill complete.")


if __name__ == "__main__":
    main()
