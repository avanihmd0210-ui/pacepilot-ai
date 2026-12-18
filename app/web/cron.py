"""Scheduled cron job logic: raw Strava cache expiry and weekly training digest."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import TypedDict

from app.storage.db import Database


class WeeklyStats(TypedDict):
    total_volume_kg: float
    total_distance_km: float
    session_count: int


def purge_expired_activities(db: Database) -> int:
    """Clear expired `raw_json` payloads while preserving derived metrics and PRs."""
    with db.connection() as conn:
        cursor = conn.execute(
            """
            UPDATE activities
            SET raw_json = '{}'::jsonb
            WHERE expires_at IS NOT NULL
              AND expires_at < now()
              AND raw_json != '{}'::jsonb
            """
        )
        return int(cursor.rowcount or 0)


def compute_weekly_stats(db: Database, *, days: int = 7) -> WeeklyStats:
    """Aggregate trailing-window stats anchored to `activities.start_date`."""
    since = datetime.now(UTC) - timedelta(days=days)
    with db.connection() as conn:
        volume_row = conn.execute(
            """
            SELECT COALESCE(SUM(m.metric_value), 0)
            FROM metrics m
            JOIN activities a ON a.strava_id = m.source_id
            WHERE m.metric_key = 'total_volume_kg'
              AND m.source_type = 'activity'
              AND a.start_date >= %s
            """,
            (since,),
        ).fetchone()
        distance_row = conn.execute(
            """
            SELECT COALESCE(SUM(m.metric_value), 0)
            FROM metrics m
            JOIN activities a ON a.strava_id = m.source_id
            WHERE m.metric_key = 'distance_m'
              AND m.source_type = 'activity'
              AND a.sport_type != 'WeightTraining'
              AND a.start_date >= %s
            """,
            (since,),
        ).fetchone()
        count_row = conn.execute(
            "SELECT COUNT(*) FROM activities WHERE start_date >= %s",
            (since,),
        ).fetchone()

    total_vol = float(volume_row[0]) if volume_row and volume_row[0] is not None else 0.0
    total_dist_m = float(distance_row[0]) if distance_row and distance_row[0] is not None else 0.0
    session_count = int(count_row[0]) if count_row and count_row[0] is not None else 0

    return {
        "total_volume_kg": round(total_vol, 1),
        "total_distance_km": round(total_dist_m / 1000.0, 2),
        "session_count": session_count,
    }


def weekly_digest_text(*, total_volume_kg: float, total_distance_km: float, session_count: int) -> str:
    return (
        "**VayuFit — Weekly Digest**\n"
        f"- Total lifting volume: {total_volume_kg:,.0f} kg\n"
        f"- Total endurance distance: {total_distance_km:.2f} km\n"
        f"- Sessions logged: {session_count}"
    )
