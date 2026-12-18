-- Cached LLM-resolved and manual exercise -> muscle-group mappings.
-- Manual overrides (`source = 'manual'`) are protected from automatic overwrite.

CREATE TABLE IF NOT EXISTS learned_exercise_muscles (
    exercise_key     TEXT PRIMARY KEY,
    display_name     TEXT NOT NULL,
    primary_groups   TEXT[] NOT NULL DEFAULT '{}',
    secondary_groups TEXT[] NOT NULL DEFAULT '{}',
    source           TEXT NOT NULL DEFAULT 'llm' CHECK (source IN ('llm', 'manual')),
    created_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at       TIMESTAMPTZ NOT NULL DEFAULT now()
);
