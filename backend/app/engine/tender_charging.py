"""Costs from the schedule: everything that works for a time is charged by the hour, the working day or the month, for the
days the programme gives it. Nothing is charged for a whole month because a month was started. One rate is entered; the other two follow from it.

The arithmetic is in tender_engine.item_calc (and tender-engine.js). Here: which way each item is charged unless the estimator picks another,
the days that come from the programme, and the words for the reports.

Which items are charged by the hour or by the day is each company's own rule, tied to the names in its cost library. RULES below is
empty, so every item is charged by the month until the settings or an add-on say otherwise (RULES.update(...))."""
from __future__ import annotations

import math
from typing import Any

from .tender_engine import DEFAULTS, is_time

MONTH = 30.44      # calendar days in a programme month
BASIS_TEXT = {"hour": "hours", "day": "days", "month": "months"}
# hourly, daily: item names charged that way by default. fuel: name of the fuel item whose monthly figure is turned into an hourly one.
# fuelHoursPerDay, fuelDaysPerMonth: the running time that monthly fuel figure stands for, when the standard does not give it.
RULES: dict[str, Any] = {"hourly": (), "daily": (), "fuel": None, "fuelHoursPerDay": 24, "fuelDaysPerMonth": 30}


def on(data: dict[str, Any]) -> bool:
    return (data.get("settings") or {}).get("charge") == "schedule"


def set_days(line: dict[str, Any], plan: dict[str, Any], settings: dict[str, Any], again: bool = False) -> None:
    """Exact working days of a line from its programme: on site to the end of dismantling, and the days its machine crews work.
    Calendar days x working days a month / 30.44. Days typed by hand stay, for the crews too (again = a trial at another speed)."""
    if settings.get("charge") != "schedule":
        return
    dm = float(settings.get("daysPerMonth") or DEFAULTS["daysPerMonth"])
    if line.get("daysByHand") and float(line.get("workDays") or 0) > 0 and not again:
        line["crewDays"] = line["workDays"]
        line["durationOverride"] = math.ceil(float(line["workDays"]) / dm - 1e-9)
        return
    if line.get("monthsByHand") and float(line.get("durationOverride") or 0) > 0 and not again:
        line["workDays"] = round(float(line["durationOverride"]) * dm, 2)
    else:
        line["workDays"] = round(plan["end"] / MONTH * dm, 2)
    line["crewDays"] = round(min(plan["crew_days"] / MONTH * dm, line["workDays"]), 2)


def apply(data: dict[str, Any], std: dict[str, Any]) -> None:
    """The usual way to charge each item, once: a choice made on the page stays."""
    if not on(data):
        return
    w = std.get("working") or {}
    full = float((w.get("hoursPerDay") or {}).get("value") or RULES["fuelHoursPerDay"]) * float((w.get("daysPerMonth") or {}).get("value") or RULES["fuelDaysPerMonth"])
    for line in data.get("lines") or []:
        for it in line.get("items") or []:
            if not is_time(it):
                continue
            if RULES["fuel"] and it.get("name") == RULES["fuel"] and not it.get("rateUnit"):      # fuel is burnt by the hour: the monthly figure becomes an hourly one
                q = float(it.get("qty") or 0)
                if it.get("qtyAuto") is not None and abs(float(it["qtyAuto"]) - q) < 1e-9 and float(it.get("qtyPart") or 0):
                    it["qty"] = it.get("qty24", q / float(it["qtyPart"]))
                for k in ("qtyAuto", "qty24", "qtyPart"):
                    it.pop(k, None)
                was = float(it.get("rate") or 0)
                it["rate"], it["rateUnit"] = round(was / full, 4), "hour"
                cur = str((data.get("settings") or {}).get("currency") or "").strip()
                it["desc"] = f"{it.get('desc') or ''} - {cur} {was:g} a month of {full:g} operating hours".replace("  ", " ").strip(" -")
            if not it.get("basis"):
                it["basis"] = "hour" if it.get("name") in RULES["hourly"] else "day" if it.get("name") in RULES["daily"] else "month"


def words(c: dict[str, Any]) -> str:
    """How the time of one item was counted: '20 days x 10 h = 200 hours'."""
    if not c.get("basis"):
        return ""
    if c["basis"] == "hour":
        return f"{c['days']:,.2f} days x {c['hours']:g} h = {c['mult']:,.1f} hours"
    if c["basis"] == "day":
        return f"{c['mult']:,.2f} working days"
    return f"{c['days']:,.2f} days = {c['mult']:,.3f} months"
