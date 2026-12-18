#!/usr/bin/env python3
"""Apply all idempotent SQL migrations in `migrations/` to DATABASE_URL."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.config import get_settings
from app.storage.db import Database


def main() -> None:
    settings = get_settings()
    db = Database(settings.database_url)
    applied = db.apply_migrations(Path(__file__).resolve().parent.parent / "migrations")
    print(f"Applied {len(applied)} migration(s): {', '.join(applied)}")


if __name__ == "__main__":
    main()
