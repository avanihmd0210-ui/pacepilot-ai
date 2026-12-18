"""PostgreSQL repository for activity history, sets, PRs, metrics, and briefings.

Key invariants:
- `record_strength_session` and `record_endurance_session` are idempotent per
  `strava_id`: existing child rows (`exercise_sets`, `personal_records`, `metrics`)
  are deleted and re-inserted inside the same transaction so reprocessing or
  backfilling never creates duplicate totals.
- `activities.expires_at` is populated from `cache_ttl_days` so the daily cache
  purge cron actually expires raw Strava payloads.
"""

from __future__ import annotations

import json
import statistics
from datetime import UTC, datetime, timedelta

from psycopg.types.json import Json

from app.metrics.muscle_mapping import normalize_exercise_name
from app.models.enums import SetType
from app.models.history import ExerciseBests, PreviousOccurrence, SessionBests
from app.models.parsed import RawParsedSet
from app.models.workout import EnduranceWorkoutContext, StrengthWorkoutContext
from app.storage.db import Database

SESSION_PR_KEY = "__session__"


class ExerciseHistoryRepo:
    def __init__(self, db: Database, *, cache_ttl_days: int = 7) -> None:
        self._db = db
        self._cache_ttl_days = cache_ttl_days

    def _expires_at(self) -> datetime:
        return datetime.now(UTC) + timedelta(days=self._cache_ttl_days)

    def get_previous_occurrence(self, exercise_key: str, before: datetime) -> PreviousOccurrence | None:
        with self._db.connection() as conn:
            row = conn.execute(
                """
                SELECT a.strava_id, a.start_date
                FROM exercise_sets es
                JOIN activities a ON a.strava_id = es.strava_id
                WHERE es.exercise_template_key = %s AND a.start_date < %s
                ORDER BY a.start_date DESC
                LIMIT 1
                """,
                (exercise_key, before),
            ).fetchone()
            if row is None:
                return None
            strava_id, start_date = row

            set_rows = conn.execute(
                """
                SELECT weight_kg, reps, set_type
                FROM exercise_sets
                WHERE strava_id = %s AND exercise_template_key = %s AND set_type != 'warmup'
                ORDER BY set_index
                """,
                (strava_id, exercise_key),
            ).fetchall()

        sets = [RawParsedSet(weight_kg=float(w), reps=int(r), set_type=SetType(t)) for w, r, t in set_rows]
        return PreviousOccurrence(date=start_date, sets=sets)

    def get_exercise_bests(self, exercise_key: str) -> ExerciseBests:
        with self._db.connection() as conn:
            pr_rows = conn.execute(
                """
                SELECT record_type, MAX(value)
                FROM personal_records
                WHERE exercise_template_key = %s
                GROUP BY record_type
                """,
                (exercise_key,),
            ).fetchall()
            reps_rows = conn.execute(
                """
                SELECT weight_kg, MAX(reps)
                FROM exercise_sets
                WHERE exercise_template_key = %s AND set_type != 'warmup'
                GROUP BY weight_kg
                """,
                (exercise_key,),
            ).fetchall()

        by_type = {str(rtype): float(val) for rtype, val in pr_rows if val is not None}
        return ExerciseBests(
            heaviest_weight_kg=by_type.get("heaviest_weight"),
            best_e1rm_kg=by_type.get("best_e1rm"),
            highest_exercise_volume_kg=by_type.get("highest_exercise_volume"),
            max_reps_at_weight={round(float(w), 2): int(r) for w, r in reps_rows},
        )

    def get_recent_prs(self, limit: int = 10) -> list[tuple[str, str, float, datetime]]:
        with self._db.connection() as conn:
            rows = conn.execute(
                """
                SELECT exercise_template_key, record_type, value, achieved_at
                FROM personal_records
                ORDER BY achieved_at DESC
                LIMIT %s
                """,
                (limit,),
            ).fetchall()
        return [(str(k), str(rt), float(v), dt) for k, rt, v, dt in rows]

    def get_exercise_e1rm_series(self, exercise_key: str, limit: int = 20) -> list[tuple[datetime, float]]:
        """Return chronological (start_date, best_epley_e1rm) points for s03 charting."""
        with self._db.connection() as conn:
            rows = conn.execute(
                """
                SELECT a.start_date, MAX(es.weight_kg * (1.0 + es.reps / 30.0)) AS est
                FROM exercise_sets es
                JOIN activities a ON a.strava_id = es.strava_id
                WHERE es.exercise_template_key = %s
                  AND es.set_type != 'warmup'
                  AND es.reps BETWEEN 1 AND 12
                GROUP BY a.strava_id, a.start_date
                ORDER BY a.start_date DESC
                LIMIT %s
                """,
                (exercise_key, limit),
            ).fetchall()
        return [(dt, round(float(val), 1)) for dt, val in reversed(rows) if val is not None]

    def get_session_bests(self) -> SessionBests:
        with self._db.connection() as conn:
            row = conn.execute(
                """
                SELECT MAX(value)
                FROM personal_records
                WHERE exercise_template_key = %s AND record_type = 'highest_session_volume'
                """,
                (SESSION_PR_KEY,),
            ).fetchone()
        val = row[0] if row else None
        return SessionBests(highest_session_volume_kg=float(val) if val is not None else None)

    def get_most_recent_activity_id(self) -> int | None:
        with self._db.connection() as conn:
            row = conn.execute(
                "SELECT strava_id FROM activities ORDER BY start_date DESC LIMIT 1"
            ).fetchone()
        return int(row[0]) if row else None

    def get_latest_briefing_text(self, activity_id: int | None = None) -> tuple[int, str] | None:
        """Fetch cached briefing analysis for /last without re-calling Strava or Gemini."""
        with self._db.connection() as conn:
            if activity_id is not None:
                row = conn.execute(
                    """
                    SELECT source_id, analysis_text
                    FROM briefings
                    WHERE source_id = %s AND analysis_text IS NOT NULL
                    ORDER BY sent_at DESC
                    LIMIT 1
                    """,
                    (activity_id,),
                ).fetchone()
            else:
                row = conn.execute(
                    """
                    SELECT source_id, analysis_text
                    FROM briefings
                    WHERE analysis_text IS NOT NULL
                    ORDER BY sent_at DESC
                    LIMIT 1
                    """
                ).fetchone()
        if row is None or not row[1]:
            return None
        return int(row[0]), str(row[1])

    def record_briefing(self, source_id: int, message_ids: list[int], analysis_text: str) -> None:
        with self._db.connection() as conn:
            conn.execute(
                """
                INSERT INTO briefings (source_id, message_ids, analysis_text)
                VALUES (%s, %s, %s)
                """,
                (source_id, json.dumps(message_ids), analysis_text),
            )

    def get_endurance_load_window(self, as_of: datetime) -> tuple[float, float, float | None]:
        """Return (acute_7d_distance_m, chronic_28d_distance_m, median_28d_distance_m)."""
        since_28d = as_of - timedelta(days=28)
        since_7d = as_of - timedelta(days=7)
        with self._db.connection() as conn:
            rows = conn.execute(
                """
                SELECT a.start_date, m.metric_value
                FROM metrics m
                JOIN activities a ON a.strava_id = m.source_id
                WHERE m.source_type = 'activity'
                  AND m.metric_key = 'distance_m'
                  AND a.sport_type != 'WeightTraining'
                  AND a.start_date >= %s
                  AND a.start_date < %s
                ORDER BY a.start_date DESC
                """,
                (since_28d, as_of),
            ).fetchall()

        distances_28d = [float(d) for _, d in rows if d and d > 0]
        acute_7d = sum(float(d) for dt, d in rows if dt >= since_7d and d and d > 0)
        chronic_28d = sum(distances_28d)
        median_28d = statistics.median(distances_28d) if len(distances_28d) >= 3 else None
        return acute_7d, chronic_28d, median_28d

    def get_recent_activity_summaries(self, *, sport_filter: str | None = None, limit: int = 5) -> list[dict]:
        with self._db.connection() as conn:
            if sport_filter == "strength":
                rows = conn.execute(
                    """
                    SELECT a.strava_id, a.sport_type, a.title, a.start_date, a.duration_s,
                           COALESCE(m.metric_value, 0)
                    FROM activities a
                    LEFT JOIN metrics m
                      ON m.source_id = a.strava_id
                     AND m.source_type = 'activity'
                     AND m.metric_key = 'total_volume_kg'
                    WHERE a.sport_type = 'WeightTraining'
                    ORDER BY a.start_date DESC
                    LIMIT %s
                    """,
                    (limit,),
                ).fetchall()
                return [
                    {
                        "strava_id": int(sid),
                        "sport_type": str(st),
                        "title": str(title),
                        "date": dt.isoformat(),
                        "duration_s": int(dur),
                        "total_volume_kg": round(float(val), 1),
                    }
                    for sid, st, title, dt, dur, val in rows
                ]

            rows = conn.execute(
                """
                SELECT a.strava_id, a.sport_type, a.title, a.start_date, a.duration_s,
                       COALESCE(m.metric_value, 0)
                FROM activities a
                LEFT JOIN metrics m
                  ON m.source_id = a.strava_id
                 AND m.source_type = 'activity'
                 AND m.metric_key = 'distance_m'
                WHERE a.sport_type != 'WeightTraining'
                ORDER BY a.start_date DESC
                LIMIT %s
                """,
                (limit,),
            ).fetchall()
            return [
                {
                    "strava_id": int(sid),
                    "sport_type": str(st),
                    "title": str(title),
                    "date": dt.isoformat(),
                    "duration_s": int(dur),
                    "distance_km": round(float(val) / 1000.0, 2),
                }
                for sid, st, title, dt, dur, val in rows
            ]

    def record_strength_session(
        self,
        *,
        activity_raw_json: dict,
        context: StrengthWorkoutContext,
    ) -> None:
        expires_at = self._expires_at()
        with self._db.connection() as conn:
            conn.execute(
                """
                INSERT INTO activities (strava_id, sport_type, title, start_date, duration_s, raw_json, expires_at)
                VALUES (%s, 'WeightTraining', %s, %s, %s, %s, %s)
                ON CONFLICT (strava_id) DO UPDATE SET
                    title = EXCLUDED.title,
                    raw_json = EXCLUDED.raw_json,
                    fetched_at = now(),
                    expires_at = EXCLUDED.expires_at
                """,
                (
                    context.strava_activity_id,
                    context.title,
                    context.start_time,
                    context.duration_s,
                    Json(activity_raw_json),
                    expires_at,
                ),
            )

            # Replace child rows atomically so reprocessing never duplicates metrics/PRs/sets.
            conn.execute("DELETE FROM exercise_sets WHERE strava_id = %s", (context.strava_activity_id,))
            conn.execute("DELETE FROM personal_records WHERE source_id = %s", (context.strava_activity_id,))
            conn.execute(
                "DELETE FROM metrics WHERE source_type = 'activity' AND source_id = %s",
                (context.strava_activity_id,),
            )

            for exercise in context.exercises:
                key = normalize_exercise_name(exercise.exercise_name)
                for s in exercise.sets:
                    conn.execute(
                        """
                        INSERT INTO exercise_sets
                            (strava_id, exercise_name, exercise_template_key, set_index,
                             set_type, weight_kg, reps, rpe, rest_seconds)
                        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                        """,
                        (
                            context.strava_activity_id,
                            exercise.exercise_name,
                            key,
                            s.set_index,
                            s.set_type.value,
                            s.weight_kg,
                            s.reps,
                            s.rpe,
                            s.rest_seconds,
                        ),
                    )

            for pr in context.personal_records:
                key = (
                    SESSION_PR_KEY
                    if pr.exercise_name == SESSION_PR_KEY
                    else normalize_exercise_name(pr.exercise_name)
                )
                conn.execute(
                    """
                    INSERT INTO personal_records
                        (exercise_template_key, record_type, value, achieved_at, source_id)
                    VALUES (%s, %s, %s, %s, %s)
                    """,
                    (key, pr.record_type.value, pr.value, pr.achieved_at, context.strava_activity_id),
                )

            conn.execute(
                """
                INSERT INTO metrics (source_id, source_type, metric_key, metric_value)
                VALUES (%s, 'activity', 'total_volume_kg', %s)
                """,
                (context.strava_activity_id, context.total_volume_kg),
            )
            for mv in context.volume_by_muscle_group:
                conn.execute(
                    """
                    INSERT INTO metrics (source_id, source_type, metric_key, metric_value)
                    VALUES (%s, 'activity', %s, %s)
                    """,
                    (context.strava_activity_id, f"muscle_volume_kg:{mv.muscle_group}", mv.volume_kg),
                )

    def record_endurance_session(
        self,
        *,
        activity_raw_json: dict,
        context: EnduranceWorkoutContext,
    ) -> None:
        expires_at = self._expires_at()
        with self._db.connection() as conn:
            conn.execute(
                """
                INSERT INTO activities (strava_id, sport_type, title, start_date, duration_s, raw_json, expires_at)
                VALUES (%s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT (strava_id) DO UPDATE SET
                    title = EXCLUDED.title,
                    raw_json = EXCLUDED.raw_json,
                    fetched_at = now(),
                    expires_at = EXCLUDED.expires_at
                """,
                (
                    context.strava_activity_id,
                    context.sport_type,
                    activity_raw_json.get("name") or context.sport_type,
                    context.start_time,
                    int(context.elapsed_time_s),
                    Json(activity_raw_json),
                    expires_at,
                ),
            )

            conn.execute(
                "DELETE FROM metrics WHERE source_type = 'activity' AND source_id = %s",
                (context.strava_activity_id,),
            )
            conn.execute(
                """
                INSERT INTO metrics (source_id, source_type, metric_key, metric_value)
                VALUES (%s, 'activity', 'distance_m', %s)
                """,
                (context.strava_activity_id, context.distance_m),
            )
            if context.trimp is not None:
                conn.execute(
                    """
                    INSERT INTO metrics (source_id, source_type, metric_key, metric_value)
                    VALUES (%s, 'activity', 'trimp', %s)
                    """,
                    (context.strava_activity_id, context.trimp),
                )
