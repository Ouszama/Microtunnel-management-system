"""Who changed what, and when, and deletions that wait for an admin's approval."""
from __future__ import annotations

import json
from datetime import date, datetime, time as _time
from decimal import Decimal
from typing import Any

from sqlalchemy import text

from app.core.config import settings
from app.core.database import engine

DDL = [
    "CREATE TABLE IF NOT EXISTS audit_log (log_id BIGSERIAL PRIMARY KEY, at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP, "
    "username VARCHAR(120), full_name VARCHAR(200), action VARCHAR(30) NOT NULL, table_name VARCHAR(80), record_id BIGINT, "
    "summary TEXT, changes JSONB, path TEXT)",
    "CREATE INDEX IF NOT EXISTS audit_log_record ON audit_log (table_name, record_id)",
    "CREATE INDEX IF NOT EXISTS audit_log_at ON audit_log (at DESC)",
    "CREATE TABLE IF NOT EXISTS delete_requests (request_id BIGSERIAL PRIMARY KEY, at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP, "
    "username VARCHAR(120), full_name VARCHAR(200), path TEXT NOT NULL, table_name VARCHAR(80), record_id BIGINT, summary TEXT, "
    "status VARCHAR(20) NOT NULL DEFAULT 'pending', decided_by VARCHAR(120), decided_at TIMESTAMPTZ, result TEXT)",
]
_ready = False
# Functions called after each logged line, e.g. to write an activity feed. A hook must never break a save.
HOOKS: list = []
# Fields that hold the amount of a record, first one found is shown in the summary.
AMOUNT_COLS: tuple[str, ...] = ("amount", "contract_value", "invoiced_amount")

# the field that best names a record, per table
_NAME_COLS = ("name", "employee_name", "title", "item", "description", "supplier", "party", "problem", "file_name", "doc_type", "reference")


def ensure() -> None:
    global _ready
    if _ready:
        return
    with engine.begin() as conn:
        for stmt in DDL:
            conn.execute(text(stmt))
    _ready = True


def _plain(v: Any) -> Any:
    if isinstance(v, Decimal):
        return float(v)
    if isinstance(v, _time):
        return v.strftime("%H:%M")
    if isinstance(v, (date, datetime)):
        return v.isoformat()[:16].replace("T", " ")
    return v


def describe(row: dict[str, Any] | None) -> str:
    """A short human label for a record: its name / description, plus the amount if it has one."""
    if not row:
        return ""
    label = next((str(row[c]) for c in _NAME_COLS if row.get(c)), "")
    amount = next((row[c] for c in AMOUNT_COLS if row.get(c) is not None), None)
    return (label[:120] + (f" · {settings.currency} {float(amount):,.{settings.decimals}f}".replace("  ", " ") if amount is not None else "")).strip(" ·")


def who(request) -> tuple[str | None, str | None]:
    user = getattr(getattr(request, "state", None), "user", None) or {}
    return user.get("username"), user.get("full_name") or user.get("username")


def log(conn, request, action: str, table: str | None = None, record_id: int | None = None, summary: str | None = None,
        changes: dict[str, Any] | None = None, path: str | None = None) -> None:
    ensure()
    username, full_name = who(request)
    clean = {k: [_plain(a), _plain(b)] for k, (a, b) in (changes or {}).items()} or None
    stmt = text("INSERT INTO audit_log (username, full_name, action, table_name, record_id, summary, changes, path) "
                "VALUES (:u, :f, :a, :t, :r, :s, CAST(:c AS jsonb), :p) RETURNING log_id")
    params = {"u": username, "f": full_name, "a": action, "t": table, "r": record_id, "s": summary, "c": json.dumps(clean) if clean else None, "p": path}

    def _write(c) -> None:
        log_id = c.execute(stmt, params).scalar()
        for hook in HOOKS:
            try:
                with c.begin_nested():
                    hook(c, request, log_id, action, table, record_id, summary, changes)
            except Exception:  # noqa: BLE001 - a hook must never break the save
                pass

    if conn is None:
        with engine.begin() as c:
            _write(c)
    else:
        _write(conn)


def diff(before: dict[str, Any], after: dict[str, Any]) -> dict[str, list[Any]]:
    """Only the fields whose value really changed: {field: [old, new]}."""
    out = {}
    for k, new in after.items():
        old = before.get(k)
        if str(_plain(old) if old is not None else "") != str(_plain(new) if new is not None else ""):
            out[k] = [old, new]
    return out
