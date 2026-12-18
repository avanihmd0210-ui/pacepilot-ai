"""Google Gemini client with Pydantic structured outputs, retry, and daily call cap."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any, Protocol, TypeVar

from pydantic import BaseModel, ValidationError

from app.storage.redis import UpstashRedis

T = TypeVar("T", bound=BaseModel)


class GeminiDailyCapExceeded(RuntimeError):
    """Raised when the UTC daily Gemini call cap has been reached."""


class GeminiStructuredOutputError(RuntimeError):
    """Raised when Gemini fails to return valid schema-conforming output."""


def _seconds_until_utc_midnight() -> int:
    now = datetime.now(UTC)
    tomorrow = (now + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
    return max(1, int((tomorrow - now).total_seconds()))


class DailyCallCounter:
    """UTC-daily Redis counter enforcing a hard ceiling on Gemini API spend."""

    def __init__(self, redis: UpstashRedis, cap: int) -> None:
        self._redis = redis
        self._cap = cap

    def current_key(self) -> str:
        return f"gemini:calls:{datetime.now(UTC):%Y-%m-%d}"

    def peek(self) -> int:
        raw = self._redis.get(self.current_key())
        return int(raw) if raw is not None else 0

    def check_and_increment(self) -> int:
        key = self.current_key()
        count = self._redis.incr(key)
        if count == 1:
            self._redis.expire(key, _seconds_until_utc_midnight())
        if count > self._cap:
            raise GeminiDailyCapExceeded(
                f"Daily Gemini call cap ({self._cap}) exceeded; falling back to deterministic output."
            )
        return count


class ModelRunner(Protocol):
    @property
    def models(self) -> Any: ...


class GeminiClient:
    def __init__(self, runner: ModelRunner, call_counter: DailyCallCounter) -> None:
        self._runner = runner
        self._call_counter = call_counter

    def generate_structured(
        self,
        *,
        model: str,
        prompt: str,
        response_schema: type[T],
        max_retries: int = 1,
    ) -> T:
        last_error: Exception | None = None
        for _ in range(max_retries + 1):
            self._call_counter.check_and_increment()
            response = self._invoke(model=model, prompt=prompt, response_schema=response_schema)
            try:
                return self._parse(response, response_schema)
            except (ValidationError, ValueError) as exc:
                last_error = exc
        raise GeminiStructuredOutputError(
            f"Gemini failed to produce valid {response_schema.__name__} after {max_retries + 1} attempt(s)."
        ) from last_error

    def _invoke(self, *, model: str, prompt: str, response_schema: type[T]):
        from google.genai import types

        return self._runner.models.generate_content(
            model=model,
            contents=prompt,
            config=types.GenerateContentConfig(
                response_mime_type="application/json",
                response_schema=response_schema,
            ),
        )

    @staticmethod
    def _parse(response: object, response_schema: type[T]) -> T:
        parsed = getattr(response, "parsed", None)
        if isinstance(parsed, response_schema):
            return parsed
        text = getattr(response, "text", None)
        if not text:
            raise ValueError("Gemini response contained neither `.parsed` nor `.text`.")
        return response_schema.model_validate_json(text)
