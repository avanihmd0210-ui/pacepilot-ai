"""Three-tier exercise -> muscle-group resolver.

Lookup order (cheapest first):
  1. Static JSON seed table (in-memory, zero I/O)
  2. Postgres learned_exercise_muscles cache
  3. One-time LLM classification (validated against ALLOWED_GROUPS + confidence floor)
"""

from __future__ import annotations

import logging
from typing import Protocol

from app.clients.gemini import GeminiClient, GeminiDailyCapExceeded, GeminiStructuredOutputError
from app.metrics.muscle_mapping import (
    LOWER_GROUPS,
    UPPER_GROUPS,
    muscle_groups_for,
    normalize_exercise_name,
)
from app.models.agent_io import ExerciseMuscleClassification
from app.prompts.loader import load_prompt

logger = logging.getLogger(__name__)

ALLOWED_GROUPS: frozenset[str] = UPPER_GROUPS | LOWER_GROUPS | frozenset({"core", "adductors", "abductors", "neck"})
MIN_CONFIDENCE = 0.4


class LearnedMuscleRepoLike(Protocol):
    def get(self, exercise_key: str) -> tuple[list[str], list[str]] | None: ...
    def save(
        self,
        exercise_key: str,
        display_name: str,
        primary_groups: list[str],
        secondary_groups: list[str],
        *,
        source: str = "llm",
    ) -> None: ...


def _to_weights(primary: list[str], secondary: list[str]) -> dict[str, float]:
    weights: dict[str, float] = {}
    for group in primary:
        weights[group] = max(weights.get(group, 0.0), 1.0)
    for group in secondary:
        weights[group] = max(weights.get(group, 0.0), 0.5)
    return weights


class MuscleMapResolver:
    def __init__(
        self,
        repo: LearnedMuscleRepoLike,
        gemini: GeminiClient | None = None,
        model: str | None = None,
    ) -> None:
        self._repo = repo
        self._gemini = gemini
        self._model = model
        self._cache: dict[str, tuple[dict[str, float], bool]] = {}

    def __call__(self, exercise_name: str) -> tuple[dict[str, float], bool]:
        key = normalize_exercise_name(exercise_name)
        if key in self._cache:
            return self._cache[key]
        result = self._resolve(key, exercise_name)
        self._cache[key] = result
        return result

    def _resolve(self, key: str, display_name: str) -> tuple[dict[str, float], bool]:
        weights, found = muscle_groups_for(display_name)
        if found:
            return weights, True

        try:
            cached = self._repo.get(key)
        except Exception:
            logger.exception("Learned muscle-map lookup failed for %r.", key)
            cached = None

        if cached is not None:
            primary, secondary = cached
            return _to_weights(primary, secondary), bool(primary or secondary)

        classified = self._classify_with_llm(display_name)
        if classified is None:
            return {}, False

        primary, secondary = classified
        try:
            self._repo.save(key, display_name, primary, secondary, source="llm")
        except Exception:
            logger.exception("Failed persisting learned muscle mapping for %r.", key)
        return _to_weights(primary, secondary), bool(primary or secondary)

    def _classify_with_llm(self, display_name: str) -> tuple[list[str], list[str]] | None:
        if self._gemini is None or not self._model:
            return None

        prompt = load_prompt(
            "muscle_resolver",
            exercise_name=display_name,
            allowed_groups="\n".join(f"- {g}" for g in sorted(ALLOWED_GROUPS)),
        )
        try:
            result = self._gemini.generate_structured(
                model=self._model,
                prompt=prompt,
                response_schema=ExerciseMuscleClassification,
            )
        except (GeminiStructuredOutputError, GeminiDailyCapExceeded):
            logger.warning("LLM muscle classification unavailable for %r.", display_name)
            return None
        except Exception:
            logger.exception("Unexpected error during muscle classification for %r.", display_name)
            return None

        if result.confidence < MIN_CONFIDENCE:
            logger.info("Rejected low-confidence muscle map for %r (%.2f).", display_name, result.confidence)
            return None

        primary = [g for g in result.primary if g in ALLOWED_GROUPS]
        secondary = [g for g in result.secondary if g in ALLOWED_GROUPS and g not in primary]
        if not primary and not secondary:
            return None
        return primary, secondary
