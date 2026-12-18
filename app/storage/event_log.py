"""Race-safe webhook event idempotency log backed by PostgreSQL UNIQUE constraint."""

from __future__ import annotations

import json

from app.storage.db import Database


class EventLog:
    def __init__(self, db: Database) -> None:
        self._db = db

    def try_claim(self, *, provider: str, event_hash: str, payload: dict) -> bool:
        """Atomically claim `event_hash`; return False if already claimed."""
        with self._db.connection() as conn:
            row = conn.execute(
                """
                INSERT INTO event_log (provider, event_hash, payload, status)
                VALUES (%s, %s, %s, 'processing')
                ON CONFLICT (event_hash) DO NOTHING
                RETURNING id
                """,
                (provider, event_hash, json.dumps(payload)),
            ).fetchone()
        return row is not None

    def release_claim(self, event_hash: str) -> None:
        """Delete a claim when enqueueing fails so retries can succeed cleanly."""
        with self._db.connection() as conn:
            conn.execute(
                "DELETE FROM event_log WHERE event_hash = %s AND status = 'processing'",
                (event_hash,),
            )

    def mark_done(self, event_hash: str) -> None:
        with self._db.connection() as conn:
            conn.execute(
                "UPDATE event_log SET status = 'done', processed_at = now() WHERE event_hash = %s",
                (event_hash,),
            )

    def mark_failed(self, event_hash: str) -> None:
        with self._db.connection() as conn:
            conn.execute(
                "UPDATE event_log SET status = 'failed', processed_at = now() WHERE event_hash = %s",
                (event_hash,),
            )

    def recent(self, limit: int = 10) -> list[tuple[str, str, str, str]]:
        """Return recent (provider, status, event_hash_prefix, received_at_iso) rows for /debug."""
        with self._db.connection() as conn:
            rows = conn.execute(
                """
                SELECT provider, status, left(event_hash, 12), received_at::text
                FROM event_log
                ORDER BY received_at DESC
                LIMIT %s
                """,
                (limit,),
            ).fetchall()
        return [(str(p), str(s), str(h), str(r)) for p, s, h, r in rows]
