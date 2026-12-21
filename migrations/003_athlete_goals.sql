-- Optional endurance/race goal columns on the single-row athlete_profile table.
-- Idempotent and backwards-compatible with existing rows.

ALTER TABLE athlete_profile
    ADD COLUMN IF NOT EXISTS weekly_distance_goal_km DOUBLE PRECISION DEFAULT 40.0,
    ADD COLUMN IF NOT EXISTS race_name TEXT,
    ADD COLUMN IF NOT EXISTS race_date DATE,
    ADD COLUMN IF NOT EXISTS race_distance_km DOUBLE PRECISION,
    ADD COLUMN IF NOT EXISTS race_target_time_s INTEGER;
