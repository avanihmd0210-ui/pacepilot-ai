"""Single-use CSRF state tokens stored in Redis for Strava OAuth callbacks."""

from __future__ import annotations

import secrets

from app.storage.redis import UpstashRedis

OAUTH_STATE_PREFIX = "oauth:state:"
DEFAULT_STATE_TTL_SECONDS = 600


def create_oauth_state(redis: UpstashRedis, ttl_seconds: int = DEFAULT_STATE_TTL_SECONDS) -> str:
    state = secrets.token_urlsafe(32)
    redis.set(f"{OAUTH_STATE_PREFIX}{state}", "1", ex=ttl_seconds)
    return state


def consume_oauth_state(redis: UpstashRedis, state: str) -> bool:
    """Validate and immediately delete an OAuth CSRF state token."""
    if not state or len(state) < 16:
        return False
    key = f"{OAUTH_STATE_PREFIX}{state}"
    exists = redis.get(key)
    if not exists:
        return False
    redis.delete(key)
    return True
