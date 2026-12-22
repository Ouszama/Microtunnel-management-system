"""The year / month picked in the top bar, as a date range every workspace can filter on."""
from __future__ import annotations

from datetime import date, timedelta


def parse_range(date_from: str | None, date_to: str | None) -> tuple[date | None, date | None]:
    """(first day, day after the last day) or None for 'no limit'. The browser sends inclusive ISO dates."""
    try:
        a = date.fromisoformat(date_from) if date_from else None
        b = date.fromisoformat(date_to) + timedelta(days=1) if date_to else None
    except ValueError:
        return None, None
    return a, b


def months_in(a: date, b: date) -> list[date]:
    """First day of every month from a up to (not including) b."""
    out, cur = [], a.replace(day=1)
    while cur < b:
        out.append(cur)
        cur = (cur + timedelta(days=32)).replace(day=1)
    return out
