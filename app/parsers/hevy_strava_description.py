"""Parser for Hevy-synced Strava activity descriptions.

Handles real exports shaped like:
    Logged with hevyapp.com

    Shoulder Press (Dumbbell)
    Set 1: 40 kg x 8
    Set 2: 50 kg x 8

Also tolerates missing `Set N:` prefixes, lbs/pounds, decimal weights, and
inline set-type tags (`warm up`, `failure`, `drop set`). Lines with no
parseable sets under them (such as personal notes or unknown footers) are
dropped with an explicit warning rather than creating phantom exercises.
"""

from __future__ import annotations

import re

from app.models.enums import SetType
from app.models.parsed import RawParsedExercise, RawParsedSet, RawParsedWorkout

_LB_TO_KG = 0.45359237

_SET_LINE_RE = re.compile(
    r"^\s*(?:set\s*\d+\s*[:.]?\s*)?"
    r"(?P<weight>\d+(?:\.\d+)?)\s*(?P<unit>kg|lbs?|kilograms?|pounds?)\b"
    r"\s*x\s*(?P<reps>\d+)"
    r"\s*(?P<tag>.*)$",
    re.IGNORECASE,
)

_BOILERPLATE_RE = re.compile(r"\bhevy|^strava$", re.IGNORECASE)

_TAG_PATTERNS: tuple[tuple[re.Pattern[str], SetType], ...] = (
    (re.compile(r"warm", re.IGNORECASE), SetType.WARMUP),
    (re.compile(r"fail", re.IGNORECASE), SetType.FAILURE),
    (re.compile(r"drop", re.IGNORECASE), SetType.DROPSET),
)


def _convert_to_kg(weight: float, unit: str) -> float:
    return weight * _LB_TO_KG if unit.lower().startswith(("lb", "pound")) else weight


def _parse_set_type(tag: str) -> SetType:
    for pattern, set_type in _TAG_PATTERNS:
        if pattern.search(tag):
            return set_type
    return SetType.NORMAL


def parse_hevy_strava_description(description: str, activity_title: str) -> RawParsedWorkout:
    """Parse raw Strava activity description text into structured exercises and sets."""
    exercises: list[RawParsedExercise] = []
    warnings: list[str] = []
    current_name: str | None = None
    current_sets: list[RawParsedSet] = []

    def _flush() -> None:
        if current_name is None:
            return
        if not current_sets:
            warnings.append(
                f"Exercise '{current_name}' had no parseable set lines under it — dropped."
            )
            return
        exercises.append(RawParsedExercise(exercise_name=current_name, sets=list(current_sets)))

    for raw_line in description.splitlines():
        line = raw_line.strip()
        if not line or _BOILERPLATE_RE.search(line):
            continue

        match = _SET_LINE_RE.match(line)
        if match:
            if current_name is None:
                warnings.append(f"Set line '{line}' appeared before any exercise name — skipped.")
                continue
            weight_kg = _convert_to_kg(float(match.group("weight")), match.group("unit"))
            reps = int(match.group("reps"))
            set_type = _parse_set_type(match.group("tag"))
            current_sets.append(RawParsedSet(weight_kg=weight_kg, reps=reps, set_type=set_type))
            continue

        _flush()
        current_name = line
        current_sets = []

    _flush()

    if not exercises:
        warnings.append(
            "No exercises could be parsed from this description — verify the export format."
        )

    return RawParsedWorkout(title=activity_title, exercises=exercises, parser_warnings=warnings)
