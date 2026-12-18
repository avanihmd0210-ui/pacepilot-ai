"""Historical baseline models passed into the pure-Python strength metrics engine."""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, Field

from app.models.parsed import RawParsedSet


class PreviousOccurrence(BaseModel):
    date: datetime
    sets: list[RawParsedSet]  # working sets only


class ExerciseBests(BaseModel):
    heaviest_weight_kg: float | None = None
    best_e1rm_kg: float | None = None
    max_reps_at_weight: dict[float, int] = Field(default_factory=dict)
    highest_exercise_volume_kg: float | None = None


class SessionBests(BaseModel):
    highest_session_volume_kg: float | None = None
