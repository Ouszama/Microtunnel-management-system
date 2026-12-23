"""Versioned SQL migrations: each file in backend/migrations runs once, in name order, inside one transaction."""
from __future__ import annotations

import logging
from pathlib import Path

from sqlalchemy import text

from app.core.database import engine

log = logging.getLogger(__name__)
FOLDER = Path(__file__).resolve().parents[2] / "migrations"


def run() -> list[str]:
    done = []
    with engine.begin() as conn:
        conn.execute(text("CREATE TABLE IF NOT EXISTS schema_migrations (version VARCHAR(200) PRIMARY KEY, applied_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP)"))
        applied = {r[0] for r in conn.execute(text("SELECT version FROM schema_migrations"))}
    for path in sorted(FOLDER.glob("*.sql")):
        if path.name in applied:
            continue
        with engine.begin() as conn:  # all of the file or none of it
            conn.exec_driver_sql(path.read_text(encoding="utf-8").replace("%", "%%"))  # a % in the file is SQL, not a placeholder
            conn.execute(text("INSERT INTO schema_migrations (version) VALUES (:v)"), {"v": path.name})
        log.info("migration applied: %s", path.name)
        done.append(path.name)
    return done
