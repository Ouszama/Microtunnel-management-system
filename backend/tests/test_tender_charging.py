"""Charging by the hour, the day or the month, on invented figures."""
from __future__ import annotations

import pytest

from app.engine import tender_charging as tch
from app.engine import tender_engine as te


@pytest.fixture
def rules(monkeypatch):
    """A company's own charging rules, as an add-on would set them (invented names)."""
    monkeypatch.setitem(tch.RULES, "hourly", ("Machine driver", "Machine fuel"))
    monkeypatch.setitem(tch.RULES, "daily", ("Mobile crane",))
    monkeypatch.setitem(tch.RULES, "fuel", "Machine fuel")


def tender() -> dict:
    return {"settings": {"charge": "schedule", "daysPerMonth": 25, "currency": "XXX"},
            "lines": [{"length": 100, "items": [
                {"name": "Machine driver", "rate": 1000, "qty": 1, "per": "D"},
                {"name": "Mobile crane", "rate": 2500, "qty": 1, "per": "W"},
                {"name": "Site Engineer", "rate": 1500, "qty": 1, "per": "P"},
                {"name": "Machine fuel", "rate": 720, "qty": 1, "per": "W", "desc": "Diesel"},
                {"name": "Jacking pipe", "rate": 50, "qty": 1, "per": "L"}]}]}


def test_usual_basis_per_item_and_fuel_by_the_hour(rules):
    t = tender()
    tch.apply(t, {"working": {"hoursPerDay": {"value": 24}, "daysPerMonth": {"value": 30}}})
    items = {it["name"]: it for it in t["lines"][0]["items"]}
    assert items["Machine driver"]["basis"] == "hour"
    assert items["Mobile crane"]["basis"] == "day"
    assert items["Site Engineer"]["basis"] == "month"
    assert "basis" not in items["Jacking pipe"]                       # not charged for time
    fuel = items["Machine fuel"]
    assert (fuel["rate"], fuel["rateUnit"], fuel["basis"]) == (1.0, "hour", "hour")      # 720 a month / (24 h x 30 days)
    assert fuel["desc"] == "Diesel - XXX 720 a month of 720 operating hours"
    before = [dict(it) for it in t["lines"][0]["items"]]
    tch.apply(t, {})
    assert before == t["lines"][0]["items"]                           # a second pass changes nothing


def test_without_rules_every_time_item_is_charged_by_the_month():
    t = tender()
    tch.apply(t, {})
    assert [it.get("basis") for it in t["lines"][0]["items"]] == ["month", "month", "month", "month", None]
    assert t["lines"][0]["items"][3]["rate"] == 720                   # the fuel figure is left as entered


def test_nothing_changes_when_schedule_charging_is_off():
    t = tender()
    t["settings"].pop("charge")
    before = [dict(it) for it in t["lines"][0]["items"]]
    tch.apply(t, {})
    assert before == t["lines"][0]["items"] and not tch.on(t)


def test_days_from_the_programme():
    s = {"charge": "schedule", "daysPerMonth": 25}
    line = {}
    tch.set_days(line, {"end": 60.88, "crew_days": 30.44}, s)         # two programme months on site, one for the crews
    assert (line["workDays"], line["crewDays"]) == (50.0, 25.0)
    by_hand = {"daysByHand": True, "workDays": 30}
    tch.set_days(by_hand, {"end": 60.88, "crew_days": 30.44}, s)
    assert by_hand["crewDays"] == 30 and by_hand["durationOverride"] == 2          # ceil(30 / 25)


def test_words():
    it = {"name": "Machine driver", "cat": "A", "rate": 10, "rateUnit": "hour", "qty": 1, "per": "D", "basis": "hour"}
    v = {**te.line_vars({"length": 100}), "sched": {"D": 20, "W": 20, "P": 20, "hd": 10, "dm": 25, "shifts": 1}}
    c = te.item_calc(it, v)
    assert c["total"] == 2000                                         # 20 days x 10 h x 10
    assert tch.words(c) == "20.00 days x 10 h = 200.0 hours"
