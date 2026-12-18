"""Lightweight PostgreSQL wrapper (one connection per serverless call)."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import psycopg


class Database:
    def __init__(self, dsn: str) -> None:
        self._dsn = dsn

    @contextmanager
    def connection(self) -> Iterator[psycopg.Connection]:
        conn = psycopg.connect(self._dsn)
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def apply_migrations(self, migrations_dir: Path) -> list[str]:
        """Apply all idempotent SQL files in `migrations_dir` in lexical order."""
        applied: list[str] = []
        for sql_path in sorted(migrations_dir.glob("*.sql")):
            sql = sql_path.read_text(encoding="utf-8")
            with self.connection() as conn:
                conn.execute(sql)
            applied.append(sql_path.name)
        return applied
