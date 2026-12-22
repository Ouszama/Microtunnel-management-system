"""Tender estimate calculation, server side.

Same method as frontend/js/tender-engine.js. The browser works out the estimate as you type;
on save the server works it out again with this code and refuses the save if the two totals
differ (every total is added twice).

  Duration D = CEILING(L / (crews x progress)), unless fixed by hand
  Item total = rate x qty x per   (per: expression in L metres, R drives, J = R-1 moves, D months,
  P = share of the project months of this line (staff counted once per project), W = months the crews of its machines work,
  S = share of the machine sets: one set that does three pipe sizes is one set)
  Per-machine items scale with CEILING(crews/2) against the template crews
  Settings charge = "schedule": people, machines and fuel are charged by the hour, the working day or the month for the exact days of
  the programme (item_calc); a month is only a price unit then, never a minimum. Without it an estimate calculates as it always did.
  "%" items = ROUND(sum of section B above x pct / 100, 2)
  Price = cost x (1 + contingency) x (1 + overheads) / (1 - margin)

No rate, production figure or mark-up is fixed in this file. DEFAULTS below holds neutral
fall-back values for inputs that were left empty; a company add-on replaces them with its own
(DEFAULTS.update(...)) when the application starts.
"""
from __future__ import annotations

import ast
import math
import re
import operator
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

# Fall-back values for empty inputs. Neutral on purpose: set your own in the settings or from an add-on.
DEFAULTS: dict[str, float] = {"crews": 2, "progress": 100, "marginPct": 0, "hoursPerDay": 10, "daysPerMonth": 26}

# Names of the items counted once per tender when "shared fixed costs" is on (not per diameter line).
# Empty here: they belong to each company's own cost library, and an add-on fills them in (SHARED_ONCE.update(...)).
SHARED_ONCE: set[str] = set()

_OPS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv,
        ast.USub: operator.neg, ast.UAdd: operator.pos}
_FUNCS = {"ceil": math.ceil, "floor": math.floor, "max": max, "min": min}


def eval_per(expr: Any, v: dict[str, float]) -> float:
    """Evaluate a multiplier like 'J+R*2-0.5' or 'ceil(L/2000)'. Only numbers, L R J D P W S, + - * / and ceil/floor/max/min."""
    src = "1" if expr in (None, "") else str(expr)

    def ev(node: ast.AST) -> float:
        if isinstance(node, ast.Expression):
            return ev(node.body)
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
            return float(node.value)
        if isinstance(node, ast.Name) and node.id in ("L", "R", "J", "D", "P", "W", "S"):
            return float(v[node.id])
        if isinstance(node, ast.BinOp) and type(node.op) in _OPS:
            return _OPS[type(node.op)](ev(node.left), ev(node.right))
        if isinstance(node, ast.UnaryOp) and type(node.op) in _OPS:
            return _OPS[type(node.op)](ev(node.operand))
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in _FUNCS and not node.keywords:
            return float(_FUNCS[node.func.id](*[ev(a) for a in node.args]))
        raise ValueError(f"Formula not allowed: {src}")

    return ev(ast.parse(src, mode="eval"))


def _num(x: Any, default: float = 0.0) -> float:
    try:
        f = float(x)
        return f if math.isfinite(f) else default
    except (TypeError, ValueError):
        return default


def _round(x: float, d: int) -> float:
    """Excel-style ROUND (half away from zero)."""
    return float(Decimal(repr(x)).quantize(Decimal(1).scaleb(-d), rounding=ROUND_HALF_UP))


def line_vars(line: dict[str, Any]) -> dict[str, float]:
    L = _num(line.get("length"))
    R = max(0, round(_num(line.get("drives"))))
    crews = max(1.0, _num(line.get("crews"), DEFAULTS["crews"]))
    prog = max(1.0, _num(line.get("progress"), DEFAULTS["progress"]))
    calc_d = math.ceil(L / (crews * prog)) if L > 0 else 0
    D = _num(line.get("durationOverride")) if _num(line.get("durationOverride")) > 0 else calc_d
    P = _num(line.get("staffMonths")) if line.get("staffMonths") not in (None, "") else D
    W = min(_num(line.get("crewMonths")), D) if _num(line.get("crewMonths")) > 0 else D
    machines = math.ceil(crews / 2)
    tpl = math.ceil(max(1.0, _num(line.get("templateCrews"), 2)) / 2)
    S = _num(line.get("setShare")) if line.get("setShare") not in (None, "") else machines
    return {"L": L, "R": R, "J": max(0, R - 1), "D": D, "P": P, "W": W, "S": S, "calcD": calc_d, "crews": crews, "prog": prog,
            "machines": machines, "factor": machines / tpl, "sched": line.get("sched")}


# ------------------------------------------------------------------ charged by the hour, the day or the month (same code in tender-engine.js)
BASES = ("hour", "day", "month")


def share_days(lines: list[dict[str, Any]], settings: dict[str, Any]) -> None:
    """The working days each line is charged for: D = on site, W = its machine crews work, P = its part of the project days (staff).
    They come from the programme (workDays, crewDays) or are typed (workDays); a line with months only counts its months as days."""
    if settings.get("charge") != "schedule":
        for line in lines:
            line.pop("sched", None)
        return
    hd, dm = max(0.01, _num(settings.get("hoursPerDay"), DEFAULTS["hoursPerDay"])), max(0.01, _num(settings.get("daysPerMonth"), DEFAULTS["daysPerMonth"]))
    vs = [line_vars(line) for line in lines]
    days = [_num(line.get("workDays")) if _num(line.get("workDays")) > 0 else v["D"] * dm for line, v in zip(lines, vs)]
    on = [i for i, line in enumerate(lines) if _num(line.get("length")) > 0]
    whole_m, whole_d = max([vs[i]["D"] for i in on] or [0]), max([days[i] for i in on] or [0])
    for line, v, d in zip(lines, vs, days):
        w = _num(line.get("crewDays")) if _num(line.get("crewDays")) > 0 else v["W"] * dm
        line["sched"] = {"D": d, "W": min(w, d), "P": v["P"] / whole_m * whole_d if whole_m else 0, "hd": hd, "dm": dm, "shifts": 2 if hd > 12 else 1}


def is_time(it: dict[str, Any]) -> bool:
    return it.get("kind") != "pct" and any(x in str(it.get("per") or "1") for x in "DPW")


def rate_in(it: dict[str, Any], basis: str, s: dict[str, Any]) -> float:
    """The one rate that was entered (rateUnit), in another unit: a person works one shift a day, a machine the working hours of the site."""
    day = s["hd"] / s["shifts"] if it.get("cat") == "A" else s["hd"]
    per = {"hour": s["dm"] * day, "day": s["dm"], "month": 1}
    unit = it.get("rateUnit") if it.get("rateUnit") in BASES else "month"
    rate = _num(it.get("rate"))
    return rate if unit == basis else rate * per[unit] / per[basis]


def item_calc(it: dict[str, Any], v: dict[str, Any]) -> dict[str, Any]:
    """One item (not a "%" item): rate x qty x mult = total. mult is hours, days or months when the item is charged for time."""
    qty = _num(it.get("qty")) * (v["factor"] if it.get("perMachine") else 1)
    s = v.get("sched")
    if not s or not is_time(it):
        mult = eval_per(it.get("per"), v)
        return {"rate": _num(it.get("rate")), "qty": qty, "mult": mult, "basis": None, "total": 0.0 if it.get("off") else _num(it.get("rate")) * qty * mult}
    basis = it.get("basis") if it.get("basis") in BASES else "month"
    shift = s["hd"] / s["shifts"] if it.get("cat") == "A" else s["hd"]
    own = _num(it.get("days"))
    days = own if own > 0 else eval_per(it.get("per"), {**v, "D": s["D"] / s["dm"], "P": s["P"] / s["dm"], "W": s["W"] / s["dm"]}) * s["dm"]
    hours = _num(it.get("hours")) if _num(it.get("hours")) > 0 else shift
    mult = days * hours if basis == "hour" else days if basis == "day" else days / s["dm"]
    rate = rate_in(it, basis, s)
    return {"rate": rate, "qty": qty, "mult": mult, "basis": basis, "days": days, "hours": hours, "total": 0.0 if it.get("off") else rate * qty * mult}


def share_staff(lines: list[dict[str, Any]]) -> None:
    """The lines run side by side, so the project lasts as long as its longest line. Each line carries a part of those months
    (by the months its own crew works, not the months it waits for its turn), and the parts add up to the project months: a manager on three lines is still one manager."""
    vs = [line_vars(line) if _num(line.get("length")) > 0 else {"D": 0, "W": 0} for line in lines]
    whole, ds = max([v["D"] for v in vs] or [0]), [v["W"] for v in vs]
    add = sum(ds)
    for line, d in zip(lines, ds):
        line["staffMonths"] = whole * d / add if add else 0


def compute_line(line: dict[str, Any], shared_skip: bool = False) -> dict[str, Any]:
    v = line_vars(line)
    sums = {"A": 0.0, "B": 0.0, "C": 0.0}
    b_before = 0.0
    errors = []
    for it in line.get("items") or []:
        cat = it.get("cat") or "B"
        total = 0.0
        try:
            if it.get("kind") == "pct":
                total = 0.0 if it.get("off") else _round(b_before * _num(it.get("rate")) / 100, 2)
            elif shared_skip and it.get("name") in SHARED_ONCE and str(it.get("per") or "1") == "1":
                total = 0.0
            else:
                total = item_calc(it, v)["total"]
                if cat == "B":
                    b_before += total
        except (ValueError, SyntaxError, ZeroDivisionError) as exc:
            errors.append(f"{it.get('name')}: {exc}")
        sums[cat] = sums.get(cat, 0.0) + total
    total = sums["A"] + sums["B"] + sums["C"]
    return {"id": line.get("id"), "vars": v, "manpower": sums["A"], "direct": sums["B"], "indirect": sums["C"],
            "total": total, "costPerM": total / v["L"] if v["L"] else 0.0, "errors": errors}


OFF_KEYS = ("margin", "finance", "indirect", "refurb", "shipping", "sponsor", "insurance")


def switches(s: dict[str, Any] | None) -> dict[str, bool]:
    """Mark-up, finance, indirect, refurbishment, shipping, sponsor fees and insurance are switches. Off = not counted, and the price follows everywhere."""
    o = (s or {}).get("off") or {}
    return {k: bool(o.get(k)) for k in OFF_KEYS}


def off_reason(it: dict[str, Any], off: dict[str, bool]) -> str | None:
    name = str(it.get("name") or "")
    for key in ("shipping", "sponsor", "insurance"):
        if off[key] and re.search(key, name, re.I):
            return key
    if it.get("kind") == "pct":
        return None
    if off["refurb"] and re.search("refurb", name, re.I):
        return "refurb"
    if off["finance"] and re.search("financ", name, re.I):
        return "finance"
    if off["indirect"] and (it.get("cat") or "B") == "C" and not re.search("refurb|financ", name, re.I):
        return "indirect"      # three separate switches; this one is the machine depreciation only
    return None


def apply_off(t: dict[str, Any]) -> None:
    """Writes the switches on the items themselves (item["off"]), so every page that adds items up (cash plan, Excel, cost report) follows."""
    off = switches(t.get("settings"))
    for line in t.get("lines") or []:
        for it in line.get("items") or []:
            r = off_reason(it, off)
            if r:
                it["off"] = r
            else:
                it.pop("off", None)


def margin_pct(s: dict[str, Any] | None, x: dict[str, Any]) -> float:
    """Mark-up of a line or an other-works item, in %: its own, else the tender's; 0 when the mark-up is switched off."""
    s = s or {}
    if switches(s)["margin"]:
        return 0.0
    return _num(x.get("marginPct")) if x.get("marginPct") not in (None, "") else _num(s.get("marginPct"), DEFAULTS["marginPct"])


def compute_tender(t: dict[str, Any]) -> dict[str, Any]:
    s = t.get("settings") or {}
    cont, oh = _num(s.get("contingencyPct")) / 100, _num(s.get("overheadPct")) / 100
    shared = bool(s.get("sharedFixed"))
    apply_off(t)

    def margin(x: dict[str, Any]) -> float:
        return margin_pct(s, x) / 100

    def uplift(m: float) -> float:
        return (1 + cont) * (1 + oh) / (1 - m)

    lines = []
    share_staff(t.get("lines") or [])
    share_days(t.get("lines") or [], s)
    for i, line in enumerate(t.get("lines") or []):
        c = compute_line(line, shared_skip=shared and i > 0)
        m = margin(line)
        c["marginPct"] = m * 100
        c["quoteRate"] = _round(c["costPerM"] * uplift(m), 3) if c["vars"]["L"] else 0.0
        c["quoteAmount"] = _round(c["quoteRate"] * c["vars"]["L"], 3)
        lines.append(c)
    other = []
    for o in t.get("otherWorks") or []:
        qty, rate = _num(o.get("qty")), _num(o.get("rate"))
        qr = _round(rate * uplift(margin(o)), 3)
        other.append({"id": o.get("id"), "qty": qty, "rate": rate, "cost": qty * rate, "quoteRate": qr, "quoteAmount": _round(qr * qty, 3)})
    tunnelling = sum(c["total"] for c in lines)
    other_cost = sum(o["cost"] for o in other)
    direct = tunnelling + other_cost
    total_cost = direct * (1 + cont) * (1 + oh)
    detail = sum(c["quoteAmount"] for c in lines) + sum(o["quoteAmount"] for o in other)
    # all-in rate per metre run (the quotation shows only the pipe diameter, the metres and one rate that includes everything).
    # An other-works item that names pipe sizes ("DN 300 + DN 500 launch shaft") goes to those lines in equal parts; the rest is spread by value.
    src = t.get("lines") or []
    live = [i for i, c in enumerate(lines) if c["vars"]["L"] > 0]
    exact = [c["total"] * uplift(margin(line)) for line, c in zip(src, lines)]
    named, named_cost, pool, pool_cost = [0.0] * len(lines), [0.0] * len(lines), 0.0, 0.0
    for o, oc in zip(t.get("otherWorks") or [], other):
        ex = oc["cost"] * uplift(margin(o))
        said = {int(x) for x in re.findall(r"DN\s*(\d+)", str(o.get("desc") or ""))}
        hit = [i for i in live if int(_num(src[i].get("dia"))) in said]
        if hit:
            for i in hit:
                named[i] += ex / len(hit)
                named_cost[i] += oc["cost"] / len(hit)
        else:
            pool += ex
            pool_cost += oc["cost"]
    base = [exact[i] + named[i] if i in live else 0.0 for i in range(len(lines))]
    whole = sum(base)
    if whole <= 0:
        base = [lines[i]["vars"]["L"] if i in live else 0.0 for i in range(len(lines))]
        whole = sum(base)
    all_in = 0.0
    for i, c in enumerate(lines):
        part = base[i] / whole if whole > 0 else 0.0
        c["allInOther"] = named_cost[i] + pool_cost * part
        c["allInExact"] = exact[i] + named[i] + pool * part if i in live else 0.0
        c["allInRate"] = _round(c["allInExact"] / c["vars"]["L"], 3) if i in live else 0.0
        c["allInAmount"] = _round(c["allInRate"] * c["vars"]["L"], 3)
        all_in += c["allInAmount"]
    mode = s.get("quoteMode") == "allin" and bool(live)
    price = all_in if mode else detail
    return {"lines": lines, "other": other, "tunnelling": tunnelling, "otherCost": other_cost, "direct": direct, "priceDetail": detail, "priceAllIn": all_in, "allIn": mode,
            "totalCost": total_cost, "price": price, "profit": price - total_cost,
            "maxDuration": max([c["vars"]["D"] for c in lines] or [0]),
            "totalLength": sum(c["vars"]["L"] for c in lines),
            "errors": [e for c in lines for e in c["errors"]]}
