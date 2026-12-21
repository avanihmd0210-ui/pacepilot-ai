-- Weekly user-defined workout plan (Mon=0 .. Sun=6) for VayuFit dashboard & AI Coach.
-- Idempotent and safe to re-run.

CREATE TABLE IF NOT EXISTS workout_plan_days (
    day_of_week SMALLINT PRIMARY KEY CHECK (day_of_week BETWEEN 0 AND 6),
    sport_type  TEXT NOT NULL DEFAULT 'Rest',
    title       TEXT NOT NULL DEFAULT 'Rest / Recovery',
    notes       TEXT NOT NULL DEFAULT '',
    updated_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);
