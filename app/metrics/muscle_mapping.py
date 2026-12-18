"""Static exercise -> muscle-group lookup with synonym and qualifier normalization."""

from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path

_MAPPING_FILE = Path(__file__).parent / "muscle_mapping.json"

PUSH_GROUPS = frozenset({"chest", "shoulders", "triceps"})
PULL_GROUPS = frozenset({"back", "biceps", "traps"})
UPPER_GROUPS = frozenset({"chest", "back", "shoulders", "biceps", "triceps", "traps", "forearms"})
LOWER_GROUPS = frozenset({"quads", "hamstrings", "glutes", "calves"})

_SYNONYMS: dict[str, str] = {
    "triceps": "tricep",
    "biceps": "bicep",
    "quadriceps": "quad",
    "abs": "core",
}

# Qualifiers that describe setup/attachment without materially altering the muscles worked.
# Biomechanically meaningful qualifiers (incline, decline, close_grip, reverse, sumo, front, rear)
# are intentionally excluded.
_STRIPPABLE_QUALIFIERS = frozenset(
    {
        "single_arm",
        "one_arm",
        "alternating",
        "alternate",
        "iso_lateral",
        "isolateral",
        "seated",
        "standing",
        "lying",
        "bent_over",
        "rope",
        "bar",
        "v_bar",
        "straight_bar",
        "smith",
        "assisted",
        "banded",
        "kneeling",
    }
)


@lru_cache
def _load_seed_table() -> dict[str, dict[str, list[str]]]:
    raw = json.loads(_MAPPING_FILE.read_text(encoding="utf-8"))
    raw.pop("_comment", None)
    return raw


def normalize_exercise_name(name: str) -> str:
    """Convert display name like 'Bench Press (Barbell)' into 'bench_press'."""
    stripped = re.sub(r"\([^)]*\)", "", name).strip().lower()
    return re.sub(r"[^a-z0-9]+", "_", stripped).strip("_")


def _candidate_keys(normalized_key: str) -> list[str]:
    tokens = normalized_key.split("_")
    canonical = [_SYNONYMS.get(tok, tok) for tok in tokens]
    candidates = ["_".join(canonical)]

    reduced = [tok for tok in canonical if tok not in _STRIPPABLE_QUALIFIERS]
    if reduced and reduced != canonical:
        candidates.append("_".join(reduced))
    return candidates


def muscle_groups_for(exercise_name: str) -> tuple[dict[str, float], bool]:
    """Return ({muscle_group: weight}, found), using 1.0 primary and 0.5 secondary."""
    table = _load_seed_table()
    key = normalize_exercise_name(exercise_name)

    entry = table.get(key)
    if entry is None:
        for candidate in _candidate_keys(key):
            entry = table.get(candidate)
            if entry is not None:
                break

    if entry is None:
        return {}, False

    weights: dict[str, float] = {}
    for group in entry.get("primary", []):
        weights[group] = max(weights.get(group, 0.0), 1.0)
    for group in entry.get("secondary", []):
        weights[group] = max(weights.get(group, 0.0), 0.5)
    return weights, True


def known_exercise_keys() -> set[str]:
    return set(_load_seed_table().keys())
