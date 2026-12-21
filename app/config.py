"""Centralized runtime configuration for VayuFit (pacepilot-ai).

All environment variable reads happen exclusively in this module. Calling
`get_settings()` at entrypoint startup fails fast on missing or malformed values,
while importing `app.config` never touches the environment (keeping unit tests
independent of `.env`).
"""

from __future__ import annotations

from functools import lru_cache
from typing import Literal

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # ── Telegram Bot API ──────────────────────────────────
    telegram_bot_token: str
    telegram_webhook_secret: str
    telegram_owner_chat_id: int

    # ── Strava API (optional — omit to run via Telegram /log) ─
    strava_client_id: str = ""
    strava_client_secret: str = ""
    strava_verify_token: str = ""
    strava_athlete_id: int | None = None
    strava_api_base: str = "https://www.strava.com/api/v3"
    strava_subscription_id: int | None = None

    # ── Google Gemini ─────────────────────────────────────
    gemini_api_key: str
    gemini_model_orchestrator: str = "gemini-3.1-flash-lite"
    gemini_model_analyst: str = "gemini-3.5-flash"
    gemini_model_conversation: str = "gemini-3.5-flash"
    gemini_daily_call_cap: int = Field(default=200, ge=1)

    # ── Storage & Queue ───────────────────────────────────
    database_url: str
    upstash_redis_rest_url: str
    upstash_redis_rest_token: str
    qstash_token: str
    qstash_current_signing_key: str
    qstash_next_signing_key: str

    # ── Application & Guardrails ──────────────────────────
    app_url: str
    encryption_key: str
    internal_api_secret: str
    session_ttl_seconds: int = Field(default=1800, ge=60)
    log_level: str = "INFO"
    strava_llm_analysis_enabled: bool = True
    strava_cache_ttl_days: int = Field(default=7, ge=1)
    briefing_min_duration_seconds: int = Field(default=0, ge=0)
    briefing_min_distance_meters: int = Field(default=0, ge=0)

    # ── Athlete Profile Defaults (overridable via /profile) ─
    max_hr: int | None = None
    resting_hr: int | None = None
    lthr: int | None = None
    bodyweight_kg: float | None = None
    weight_unit: Literal["kg", "lbs"] = "kg"
    distance_unit: Literal["km", "mi"] = "km"
    training_goal: str = "Hybrid — lifting + running, general fitness"

    @field_validator(
        "strava_athlete_id",
        "strava_subscription_id",
        "max_hr",
        "resting_hr",
        "lthr",
        "bodyweight_kg",
        mode="before",
    )
    @classmethod
    def _empty_to_none(cls, value: object) -> object:
        return None if value == "" else value

    @field_validator("app_url", "strava_api_base", "upstash_redis_rest_url")
    @classmethod
    def _strip_trailing_slash(cls, value: str) -> str:
        return value.strip().rstrip("/")

    @field_validator("encryption_key")
    @classmethod
    def _validate_fernet_key(cls, value: str) -> str:
        if len(value) != 44 or not value.endswith("="):
            raise ValueError(
                "ENCRYPTION_KEY must be a valid 44-character URL-safe base64 Fernet key. "
                'Generate with: python -c "from cryptography.fernet import Fernet; '
                'print(Fernet.generate_key().decode())"'
            )
        return value

    @field_validator("telegram_webhook_secret", "internal_api_secret")
    @classmethod
    def _validate_secret_length(cls, value: str) -> str:
        if len(value) < 16:
            raise ValueError("Secret value must be at least 16 characters long.")
        return value

    @field_validator("strava_verify_token")
    @classmethod
    def _validate_optional_strava_token(cls, value: str) -> str:
        if value and len(value) < 16:
            raise ValueError("STRAVA_VERIFY_TOKEN must be at least 16 characters when set.")
        return value

    @property
    def strava_enabled(self) -> bool:
        return bool(self.strava_client_id and self.strava_client_secret and self.strava_athlete_id is not None)

    @field_validator("log_level")
    @classmethod
    def _normalize_log_level(cls, value: str) -> str:
        upper = value.upper()
        if upper not in {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}:
            raise ValueError(f"Unsupported LOG_LEVEL: {value!r}")
        return upper


@lru_cache
def get_settings() -> Settings:
    """Return cached process-wide settings, raising loudly on invalid env config."""
    return Settings()  # type: ignore[call-arg]
