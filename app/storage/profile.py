"""Single-row athlete profile repository, mutable at runtime via /profile."""

from __future__ import annotations

from app.models.profile import AthleteProfile
from app.storage.db import Database

_PROFILE_COLUMNS = (
    "max_hr, resting_hr, lthr, bodyweight_kg, weight_unit, distance_unit, training_goal"
)
_ALLOWED_FIELDS = frozenset(
    {"max_hr", "resting_hr", "lthr", "bodyweight_kg", "weight_unit", "distance_unit", "training_goal"}
)


class ProfileRepo:
    def __init__(self, db: Database) -> None:
        self._db = db

    def get(self) -> AthleteProfile:
        with self._db.connection() as conn:
            row = conn.execute(
                f"SELECT {_PROFILE_COLUMNS} FROM athlete_profile WHERE id = 1"
            ).fetchone()
        if row is None:
            return AthleteProfile()
        max_hr, resting_hr, lthr, bodyweight_kg, weight_unit, distance_unit, training_goal = row
        return AthleteProfile(
            max_hr=max_hr,
            resting_hr=resting_hr,
            lthr=lthr,
            bodyweight_kg=bodyweight_kg,
            weight_unit=weight_unit,
            distance_unit=distance_unit,
            training_goal=training_goal,
        )

    def update(self, **fields: object) -> AthleteProfile:
        if not fields:
            return self.get()
        unknown = set(fields) - _ALLOWED_FIELDS
        if unknown:
            raise ValueError(f"Unknown athlete profile field(s): {sorted(unknown)}")
        clause = ", ".join(f"{col} = %s" for col in fields)
        with self._db.connection() as conn:
            conn.execute(
                f"UPDATE athlete_profile SET {clause}, updated_at = now() WHERE id = 1",
                tuple(fields.values()),
            )
        return self.get()
