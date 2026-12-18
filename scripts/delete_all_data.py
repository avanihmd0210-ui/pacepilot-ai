#!/usr/bin/env python3
"""Irreversibly wipe all VayuFit data from Postgres and Redis sessions."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.config import get_settings
from app.storage.db import Database
from app.storage.redis import UpstashRedis

_TABLES = (
    "briefings",
    "personal_records",
    "metrics",
    "exercise_sets",
    "activities",
    "event_log",
    "oauth_tokens",
    "learned_exercise_muscles",
)


def main() -> None:
    confirm = input(
        "This permanently deletes ALL VayuFit data (Postgres + Redis sessions/cache). "
        "Type DELETE to continue: "
    )
    if confirm.strip() != "DELETE":
        print("Aborted.")
        return

    settings = get_settings()
    db = Database(settings.database_url)
    with db.connection() as conn:
        for table in _TABLES:
            conn.execute(f"TRUNCATE TABLE {table} CASCADE")

    redis = UpstashRedis(settings.upstash_redis_rest_url, settings.upstash_redis_rest_token)
    deleted = redis.scan_delete_prefix("session:") + redis.scan_delete_prefix("gemini:calls:")
    print(f"Deleted all table rows and {deleted} Redis key(s).")


if __name__ == "__main__":
    main()
