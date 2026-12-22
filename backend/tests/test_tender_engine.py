"""Estimate engine on invented sample data. Every expected figure is worked by hand in the comments."""
from __future__ import annotations

import copy
import json
import shutil
import subprocess
from pathlib import Path

import pytest

from app.engine import tender_engine as te

ROOT = Path(__file__).resolve().parents[2]
SAMPLE = json.loads((ROOT / "backend/app/data/sample/sample_tender.json").read_text(encoding="utf-8"))


def one_line() -> dict:
    return {"settings": {"contingencyPct": 5, "overheadPct": 10, "marginPct": 20},
            "lines": [{"id": "A", "dia": 600, "length": 300, "drives": 3, "crews": 2, "progress": 100, "items": [
                {"name": "Operator", "cat": "A", "rate": 1000, "qty": 2, "per": "D"},
                {"name": "Pipe", "cat": "B", "rate": 50, "qty": 1, "per": "L"},
                {"name": "Site move", "cat": "B", "rate": 2000, "qty": 1, "per": "J"},
                {"name": "Consumables", "cat": "B", "kind": "pct", "rate": 10},
                {"name": "Depreciation", "cat": "C", "rate": 3000, "qty": 1, "per": "D"}]}]}


def test_hand_worked_line():
    r = te.compute_tender(one_line())
    c = r["lines"][0]
    assert c["vars"]["D"] == 2                      # ceil(300 / (2 x 100))
    assert c["vars"]["J"] == 2                      # 3 drives - 1
    assert c["manpower"] == 4000                    # 1000 x 2 x 2 months
    assert c["direct"] == 20900                     # 300 x 50 + 2 x 2000 = 19000, + 10 % = 1900
    assert c["indirect"] == 6000                    # 3000 x 2 months
    assert c["total"] == 30900 and c["costPerM"] == 103
    assert c["quoteRate"] == 148.706                # 103 x 1.05 x 1.10 / (1 - 0.20) = 148.70625
    assert c["quoteAmount"] == 44611.8              # 148.706 x 300
    assert r["totalCost"] == pytest.approx(30900 * 1.05 * 1.10)
    assert r["price"] == 44611.8 and r["profit"] == pytest.approx(44611.8 - 35689.5)
    assert r["errors"] == []


def test_duration_by_hand_and_empty_inputs_use_defaults():
    t = one_line()
    t["lines"][0]["durationOverride"] = 5
    assert te.compute_tender(t)["lines"][0]["vars"]["D"] == 5
    t = one_line()
    del t["lines"][0]["progress"], t["lines"][0]["crews"], t["settings"]["marginPct"]
    c = te.compute_tender(t)["lines"][0]
    assert c["vars"]["prog"] == te.DEFAULTS["progress"] and c["vars"]["crews"] == te.DEFAULTS["crews"]
    assert c["marginPct"] == te.DEFAULTS["marginPct"]


def test_formula_is_safe():
    v = {"L": 10, "R": 2, "J": 1, "D": 3, "P": 3, "W": 3, "S": 1}
    assert te.eval_per("J+R*2-0.5", v) == 4.5
    assert te.eval_per("ceil(L/4)", v) == 3
    assert te.eval_per("", v) == 1
    for bad in ("__import__('os')", "L.real", "open('x')", "X+1", "lambda: 1"):
        with pytest.raises((ValueError, SyntaxError)):
            te.eval_per(bad, v)
    t = one_line()
    t["lines"][0]["items"][0]["per"] = "X*2"
    assert te.compute_tender(t)["errors"] and te.compute_tender(t)["lines"][0]["manpower"] == 0


def test_switches_remove_their_items_and_the_mark_up():
    t = copy.deepcopy(SAMPLE)
    full = te.compute_tender(copy.deepcopy(t))
    t["settings"]["off"] = {"refurb": True, "finance": True, "insurance": True, "margin": True}
    r = te.compute_tender(t)
    off = {it["name"]: it.get("off") for line in t["lines"] for it in line["items"] if it.get("off")}
    assert off == {"TBM refurbishment": "refurb", "Finance cost": "finance", "Insurance": "insurance"}
    # line 1: refurbishment 5 x 300 = 1500 and finance 400 x 2 = 800 leave the indirect cost; line 2: insurance 900 x ceil(450/400) = 1800
    assert full["lines"][0]["indirect"] - r["lines"][0]["indirect"] == pytest.approx(2300)
    assert full["lines"][1]["direct"] - r["lines"][1]["direct"] == pytest.approx(1800)
    assert all(c["marginPct"] == 0 for c in r["lines"])
    t["settings"]["off"] = {"indirect": True}
    r = te.compute_tender(t)
    assert r["lines"][0]["indirect"] == pytest.approx(2300)          # only the depreciation is switched off


def test_staff_months_are_shared_and_fixed_costs_counted_once(monkeypatch):
    monkeypatch.setattr(te, "SHARED_ONCE", {"Site cabin"})          # as an add-on would set it
    t = copy.deepcopy(SAMPLE)
    r = te.compute_tender(t)
    d1, d2 = r["lines"][0]["vars"]["D"], r["lines"][1]["vars"]["D"]
    assert (d1, d2) == (2, 3)                       # ceil(300/200), ceil(450/180)
    assert sum(line["staffMonths"] for line in t["lines"]) == pytest.approx(max(d1, d2))
    t2 = copy.deepcopy(SAMPLE)
    t2["settings"]["sharedFixed"] = True
    r2 = te.compute_tender(t2)
    assert r["lines"][1]["direct"] - r2["lines"][1]["direct"] == pytest.approx(800)   # "Site cabin" only on the first line


def test_all_in_rate_carries_other_works():
    t = copy.deepcopy(SAMPLE)
    t["settings"]["quoteMode"] = "allin"
    r = te.compute_tender(t)
    assert r["allIn"] and r["price"] == r["priceAllIn"]
    # the shaft that names DN 600 goes to line 1 only; the unnamed item is spread by value
    assert r["lines"][0]["allInOther"] > 14000 and r["lines"][1]["allInOther"] < 5000
    assert r["lines"][0]["allInOther"] + r["lines"][1]["allInOther"] == pytest.approx(r["otherCost"])
    exact = sum(c["allInExact"] for c in r["lines"])
    assert abs(r["priceAllIn"] - exact) <= 0.0005 * r["totalLength"] + 0.001      # only the rounding of the rates


def test_charged_by_hour_day_month():
    s = {"hd": 20, "dm": 25, "shifts": 2}
    person = {"cat": "A", "rate": 2500, "rateUnit": "month"}
    machine = {"cat": "B", "rate": 5000, "rateUnit": "month"}
    assert te.rate_in(person, "day", s) == 100      # 2500 / 25 days
    assert te.rate_in(person, "hour", s) == 10      # a person works one shift: 25 days x 10 h
    assert te.rate_in(machine, "hour", s) == 10     # a machine works the site hours: 25 days x 20 h
    assert te.rate_in({"cat": "B", "rate": 10, "rateUnit": "hour"}, "month", s) == 5000
    t = one_line()
    t["settings"].update(charge="schedule", hoursPerDay=20, daysPerMonth=25)
    t["lines"][0]["workDays"] = 40                  # 40 working days on site instead of 2 whole months (50 days)
    t["lines"][0]["items"][0].update(basis="day")
    r = te.compute_tender(t)
    assert r["lines"][0]["manpower"] == pytest.approx(1000 / 25 * 2 * 40)     # 3200, not 4000


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
@pytest.mark.parametrize("mode", ["detail", "allin", "schedule"])
def test_browser_engine_gives_the_same_totals(mode):
    t = copy.deepcopy(SAMPLE)
    if mode == "allin":
        t["settings"]["quoteMode"] = "allin"
    if mode == "schedule":
        t["settings"].update(charge="schedule", hoursPerDay=20, daysPerMonth=25)
    js = ("const E=require(process.argv[1]);const r=E.computeTender(JSON.parse(process.argv[2]));"
          "console.log(JSON.stringify({direct:r.direct,totalCost:r.totalCost,price:r.quoteTotal,lines:r.lines.map(c=>c.total),checks:r.checks}))")
    out = subprocess.run(["node", "-e", js, str(ROOT / "frontend/js/tender-engine.js"), json.dumps(t)], capture_output=True, text=True, check=True)
    b = json.loads(out.stdout)
    p = te.compute_tender(t)
    assert b["checks"] == []
    assert b["direct"] == pytest.approx(p["direct"], abs=1e-6)
    assert b["totalCost"] == pytest.approx(p["totalCost"], abs=1e-6)
    assert b["price"] == pytest.approx(p["price"], abs=1e-6)
    assert b["lines"] == pytest.approx([c["total"] for c in p["lines"]], abs=1e-6)
