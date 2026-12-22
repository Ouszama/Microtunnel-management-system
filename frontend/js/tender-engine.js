/* Estimate calculation engine (same method as backend/app/engine/tender_engine.py).
 * Pure functions, no DOM. Used by the browser app and by the tests.
 *
 * Method:
 *   Duration D (months) = CEILING(length / (crews x progress per crew), 1)   unless overridden
 *   Drives R, mobilisations J = R - 1, length L (m)
 *   Item total = rate x qty x per,  where "per" is an expression in L, R, J, D, P, W, S
 *     P = this line's share of the project months (staff counted once per project), W = months the machine crews work
 *   Per-machine items scale with machines = CEILING(crews / 2) against the template crews
 *   settings.charge = 'schedule': people, machines and fuel are charged by the hour, the day or the month for the exact days of the programme
 *   "%" items = ROUND(sum of section B items above them x pct / 100, 2)
 *   Line cost = A manpower + B direct equipment/materials + C indirect MTBM
 *   Commercial: contingency on direct cost, overheads on (direct + contingency),
 *   price = cost / (1 - margin)   (margin on selling price)
 *
 * No rate, production figure or mark-up is fixed here. DEFAULTS holds neutral fall-back values for
 * empty inputs; a company add-on replaces them (Object.assign(Engine.DEFAULTS, {...})).
 */
(function (root) {
  'use strict';

  const DEFAULTS = { crews: 2, progress: 100, marginPct: 0, hoursPerDay: 10, daysPerMonth: 26 };
  const round = (x, d) => { const f = Math.pow(10, d); return Math.round((x + Number.EPSILON) * f) / f; };
  const num = (v, dflt) => { const n = parseFloat(v); return Number.isFinite(n) ? n : (dflt === undefined ? 0 : dflt); };

  // Safe evaluator for "per" expressions: only numbers, L R J D P W, + - * / ( ) and ceil/floor/max/min.
  const EXPR_OK = /^[\sLRJDPWS0-9.+\-*/(),]*$/;
  const cache = {};
  function evalPer(expr, v) {
    const e = String(expr === undefined || expr === null || expr === '' ? '1' : expr);
    const stripped = e.replace(/\b(ceil|floor|max|min)\b/g, '');
    if (!EXPR_OK.test(stripped)) throw new Error('Formula not allowed: ' + e);
    if (!cache[e]) {
      // eslint-disable-next-line no-new-func
      cache[e] = new Function('L', 'R', 'J', 'D', 'P', 'W', 'S', 'ceil', 'floor', 'max', 'min', 'return (' + e + ');');
    }
    const out = cache[e](v.L, v.R, v.J, v.D, v.P, v.W, v.S, Math.ceil, Math.floor, Math.max, Math.min);
    if (!Number.isFinite(out)) throw new Error('Formula gives no number: ' + e);
    return out;
  }

  function lineVars(line) {
    const L = num(line.length);
    const R = Math.max(0, Math.round(num(line.drives)));
    const J = Math.max(0, R - 1);
    const crews = Math.max(1, num(line.crews, DEFAULTS.crews));
    const prog = Math.max(1, num(line.progress, DEFAULTS.progress));
    const calcD = L > 0 ? Math.ceil(L / (crews * prog)) : 0;
    const D = num(line.durationOverride) > 0 ? num(line.durationOverride) : calcD;
    const P = line.staffMonths !== undefined && line.staffMonths !== null && line.staffMonths !== '' ? num(line.staffMonths) : D;
    const W = num(line.crewMonths) > 0 ? Math.min(num(line.crewMonths), D) : D;
    const machines = Math.ceil(crews / 2);
    const tplMachines = Math.ceil(Math.max(1, num(line.templateCrews, 2)) / 2);
    const S = line.setShare !== undefined && line.setShare !== null && line.setShare !== '' ? num(line.setShare) : machines;   // one machine set that does three pipe sizes is one set
    return { L, R, J, D, P, W, S, calcD, crews, prog, machines, factor: machines / tplMachines, sched: line.sched };
  }

  // ---------- charged by the hour, the day or the month (same code in tender_engine.py) ----------
  const BASES = ['hour', 'day', 'month'];
  // the working days each line is charged for: D = on site, W = its machine crews work, P = its part of the project days (staff)
  function shareDays(lines, settings) {
    if ((settings || {}).charge !== 'schedule') { lines.forEach(l => { delete l.sched; }); return; }
    const hd = Math.max(0.01, num(settings.hoursPerDay, DEFAULTS.hoursPerDay)), dm = Math.max(0.01, num(settings.daysPerMonth, DEFAULTS.daysPerMonth));
    const vs = lines.map(lineVars);
    const days = lines.map((l, i) => (num(l.workDays) > 0 ? num(l.workDays) : vs[i].D * dm));
    const on = lines.map((l, i) => i).filter(i => num(lines[i].length) > 0);
    const wholeM = Math.max(0, ...on.map(i => vs[i].D)), wholeD = Math.max(0, ...on.map(i => days[i]));
    lines.forEach((l, i) => {
      const w = num(l.crewDays) > 0 ? num(l.crewDays) : vs[i].W * dm;
      l.sched = { D: days[i], W: Math.min(w, days[i]), P: wholeM ? vs[i].P / wholeM * wholeD : 0, hd, dm, shifts: hd > 12 ? 2 : 1 };
    });
  }
  const isTime = (it) => it.kind !== 'pct' && /[DPW]/.test(String(it.per || '1'));
  // the one rate that was entered (rateUnit), in another unit: a person works one shift a day, a machine the working hours of the site
  function rateIn(it, basis, s) {
    const day = (it.cat || 'B') === 'A' ? s.hd / s.shifts : s.hd;
    const per = { hour: s.dm * day, day: s.dm, month: 1 };
    const unit = BASES.includes(it.rateUnit) ? it.rateUnit : 'month';
    return unit === basis ? num(it.rate) : num(it.rate) * per[unit] / per[basis];
  }
  function itemCalc(it, v) {
    const qty = num(it.qty) * (it.perMachine ? v.factor : 1), s = v.sched;
    if (!s || !isTime(it)) { const mult = evalPer(it.per, v); return { rate: num(it.rate), qty, mult, basis: null, total: it.off ? 0 : num(it.rate) * qty * mult }; }
    const basis = BASES.includes(it.basis) ? it.basis : 'month';
    const shift = (it.cat || 'B') === 'A' ? s.hd / s.shifts : s.hd;
    const days = num(it.days) > 0 ? num(it.days) : evalPer(it.per, Object.assign({}, v, { D: s.D / s.dm, P: s.P / s.dm, W: s.W / s.dm })) * s.dm;
    const hours = num(it.hours) > 0 ? num(it.hours) : shift;
    const mult = basis === 'hour' ? days * hours : basis === 'day' ? days : days / s.dm;
    const rate = rateIn(it, basis, s);
    return { rate, qty, mult, basis, days, hours, total: it.off ? 0 : rate * qty * mult };
  }

  // names of the one-off items counted once per tender when settings.sharedFixed is on (first line keeps them).
  // Empty here: they belong to each company's own cost library, and an add-on fills them in (Engine.SHARED_ONCE.push(...)).
  const SHARED_ONCE = [];

  function computeLine(line, settings, sharedSkip) {
    settings = settings || {};
    const v = lineVars(line);
    const hoursPerMonth = num(settings.hoursPerDay, DEFAULTS.hoursPerDay) * num(settings.daysPerMonth, DEFAULTS.daysPerMonth);
    const out = { id: line.id, vars: v, items: [], errors: [], sums: { A: 0, B: 0, C: 0 } };
    let bBeforePct = 0;
    (line.items || []).forEach((it, idx) => {
      const r = { idx, name: it.name, cat: it.cat || 'B', unit: it.unit, kind: it.kind || 'std', total: 0, qtyEff: 0, perVal: 0, rate: num(it.rate), off: it.off || null, per: it.per };
      try {
        if (r.kind === 'pct') {
          r.qtyEff = 1; r.perVal = 1;
          r.base = bBeforePct;
          r.total = it.off ? 0 : round(bBeforePct * num(it.rate) / 100, 2);
        } else if (sharedSkip && SHARED_ONCE.indexOf(it.name) >= 0 && String(it.per === undefined || it.per === null || it.per === '' ? '1' : it.per) === '1') {
          r.shared = true; r.total = 0;
        } else {
          const c = itemCalc(it, v);
          r.perVal = c.mult; r.qtyEff = c.qty; r.rate = c.rate; r.basis = c.basis; r.days = c.days; r.hours = c.hours;
          r.total = c.total;
          if (r.cat === 'B') bBeforePct += r.total;
        }
      } catch (e) {
        r.error = e.message; out.errors.push(it.name + ': ' + e.message);
      }
      out.sums[r.cat] = (out.sums[r.cat] || 0) + r.total;
      out.items.push(r);
    });
    out.manpower = out.sums.A; out.direct = out.sums.B; out.indirect = out.sums.C;
    out.total = out.manpower + out.direct + out.indirect;
    // second, independent addition of every item (house rule: add totals twice)
    out.checkTotal = out.items.reduce((s, r) => s + r.total, 0);
    out.hours = v.sched ? v.sched.D * v.sched.hd : v.D * hoursPerMonth;
    out.costPerM = v.L > 0 ? out.total / v.L : 0;
    out.costPerHr = out.hours > 0 ? out.total / out.hours : 0;
    return out;
  }

  // lines run side by side: the project lasts as long as its longest line, and every line carries a part of those months,
  // by the months its own crew works (not the months it waits for its turn)
  function shareStaff(lines) {
    const vs = lines.map(l => (num(l.length) > 0 ? lineVars(l) : { D: 0, W: 0 })), ds = vs.map(v => v.W);
    const whole = Math.max(0, ...vs.map(v => v.D)), add = ds.reduce((a, b) => a + b, 0);
    lines.forEach((l, i) => { l.staffMonths = add ? whole * ds[i] / add : 0; });
  }

  // mark-up, finance, indirect, refurbishment, shipping, sponsor fees and insurance are switches. Off = not counted, and the price follows everywhere.
  const OFF_KEYS = ['margin', 'finance', 'indirect', 'refurb', 'shipping', 'sponsor', 'insurance'];
  function switches(s) { const o = (s || {}).off || {}; const out = {}; OFF_KEYS.forEach(k => { out[k] = !!o[k]; }); return out; }
  function offReason(it, off) {
    const name = String(it.name || '');
    for (const key of ['shipping', 'sponsor', 'insurance']) if (off[key] && new RegExp(key, 'i').test(name)) return key;
    if (it.kind === 'pct') return null;
    if (off.refurb && /refurb/i.test(name)) return 'refurb';
    if (off.finance && /financ/i.test(name)) return 'finance';
    if (off.indirect && (it.cat || 'B') === 'C' && !/refurb|financ/i.test(name)) return 'indirect';   // depreciation only
    return null;
  }
  // written on the items themselves, so every page that adds items up (cash plan, Excel, cost report) follows
  function applyOff(t) {
    const off = switches(t.settings);
    (t.lines || []).forEach(l => (l.items || []).forEach(it => { const r = offReason(it, off); if (r) it.off = r; else delete it.off; }));
  }

  function computeTender(t) {
    shareStaff(t.lines || []);
    const s = t.settings || {};
    shareDays(t.lines || [], s);
    applyOff(t);
    const contPct = num(s.contingencyPct) / 100;
    const ohPct = num(s.overheadPct) / 100;
    const marginOff = switches(s).margin;
    const marginDefault = marginOff ? 0 : num(s.marginPct, DEFAULTS.marginPct) / 100;
    const uplift = (m) => (1 + contPct) * (1 + ohPct) / (1 - m);

    const lines = (t.lines || []).map((l, i) => {
      const c = computeLine(l, s, !!s.sharedFixed && i > 0);
      const m = !marginOff && l.marginPct !== undefined && l.marginPct !== '' && l.marginPct !== null ? num(l.marginPct) / 100 : marginDefault;
      c.marginPct = m * 100; c.m = m;
      c.costWithOh = c.total * (1 + contPct) * (1 + ohPct);
      c.quotePerM = c.vars.L > 0 ? c.costPerM * uplift(m) : 0;
      c.quoteRate = round(c.quotePerM, 3);          // rate shown in the bill of quantities
      c.quoteAmount = round(c.quoteRate * c.vars.L, 3);
      c.exactPrice = c.total * uplift(m);
      return c;
    });

    const other = (t.otherWorks || []).map(o => {
      const qty = num(o.qty), rate = num(o.rate);
      const cost = qty * rate;
      const m = !marginOff && o.marginPct !== undefined && o.marginPct !== '' && o.marginPct !== null ? num(o.marginPct) / 100 : marginDefault;
      const quoteRate = round(rate * uplift(m), 3);
      return { id: o.id, cost, qty, rate, marginPct: m * 100, quoteRate, quoteAmount: round(quoteRate * qty, 3), exactPrice: cost * uplift(m), m, desc: o.desc, group: o.group, ref: o.ref };
    });

    const tunnelling = lines.reduce((a, c) => a + c.total, 0);
    const otherCost = other.reduce((a, o) => a + o.cost, 0);
    const direct = tunnelling + otherCost;
    const contingency = direct * contPct;
    const overhead = (direct + contingency) * ohPct;
    const totalCost = direct + contingency + overhead;
    const detailTotal = lines.reduce((a, c) => a + c.quoteAmount, 0) + other.reduce((a, o) => a + o.quoteAmount, 0);
    // all-in rate per metre run: the quotation shows only the pipe diameter, the metres and one rate that includes everything.
    // An other-works item that names pipe sizes ("DN 300 + DN 500 launch shaft") goes to those lines in equal parts; the rest is spread by value.
    const src = t.lines || [];
    const live = lines.map((c, i) => i).filter(i => lines[i].vars.L > 0);
    const isLive = lines.map((c, i) => live.indexOf(i) >= 0);
    const exactL = lines.map((c) => c.total * uplift(c.m));
    const named = lines.map(() => 0), namedCost = lines.map(() => 0);
    let pool = 0, poolCost = 0;
    other.forEach((oc, k) => {
      const ex = oc.cost * uplift(oc.m);
      const said = (String((t.otherWorks[k] || {}).desc || '').match(/DN\s*(\d+)/g) || []).map(x => parseInt(x.replace(/\D+/g, ''), 10));
      const hit = live.filter(i => said.indexOf(Math.trunc(num(src[i].dia))) >= 0);
      oc.alloc = lines.map(() => 0); oc.allocCost = lines.map(() => 0); oc.named = hit.length > 0;
      if (hit.length) hit.forEach(i => { named[i] += ex / hit.length; namedCost[i] += oc.cost / hit.length; oc.alloc[i] = ex / hit.length; oc.allocCost[i] = oc.cost / hit.length; });
      else { pool += ex; poolCost += oc.cost; }
    });
    let base = lines.map((c, i) => (isLive[i] ? exactL[i] + named[i] : 0));
    let whole = base.reduce((a, x) => a + x, 0);
    if (whole <= 0) { base = lines.map((c, i) => (isLive[i] ? c.vars.L : 0)); whole = base.reduce((a, x) => a + x, 0); }
    let allInTotal = 0;
    lines.forEach((c, i) => {
      const part = whole > 0 ? base[i] / whole : 0;
      c.allInPart = part;
      c.allInOther = namedCost[i] + poolCost * part;
      c.allInExact = isLive[i] ? exactL[i] + named[i] + pool * part : 0;
      c.allInRate = isLive[i] ? round(c.allInExact / c.vars.L, 3) : 0;
      c.allInAmount = round(c.allInRate * c.vars.L, 3);
      allInTotal += c.allInAmount;
    });
    other.forEach(oc => { if (!oc.named) { oc.alloc = lines.map(c => oc.exactPrice * c.allInPart); oc.allocCost = lines.map(c => oc.cost * c.allInPart); } });
    const allIn = s.quoteMode === 'allin' && live.length > 0;
    const quoteTotal = allIn ? allInTotal : detailTotal;
    const exactPrice = lines.reduce((a, c) => a + c.exactPrice, 0) + other.reduce((a, o) => a + o.exactPrice, 0);
    // independent cross-checks
    const checkDirect = lines.reduce((a, c) => a + c.checkTotal, 0) + other.reduce((a, o) => a + o.qty * o.rate, 0);
    const byCat = lines.reduce((a, c) => { a.A += c.manpower; a.B += c.direct; a.C += c.indirect; return a; }, { A: 0, B: 0, C: 0 });
    const checks = [];
    if (Math.abs(checkDirect - direct) > 0.001) checks.push('Direct cost does not re-add: ' + direct + ' vs ' + checkDirect);
    if (Math.abs(byCat.A + byCat.B + byCat.C + otherCost - direct) > 0.001) checks.push('Category totals do not match direct cost');
    const roundingDiff = quoteTotal - exactPrice;
    // BOQ rates are rounded to 3 decimals, so the priced total may move by up to 0.0005 x quantity.
    const roundingLimit = 0.0005 * (lines.reduce((a, c) => a + c.vars.L, 0) + other.reduce((a, o) => a + Math.abs(o.qty), 0)) + 0.001;
    if (Math.abs(roundingDiff) > roundingLimit) checks.push('BOQ total differs from exact price by ' + roundingDiff.toFixed(3) + ' (more than rate rounding explains)');
    const profit = quoteTotal - totalCost;
    const totalLength = lines.reduce((a, c) => a + c.vars.L, 0);
    const maxDuration = lines.reduce((a, c) => Math.max(a, c.vars.D), 0);
    const warnings = [];
    const target = num((t.project || {}).targetMonths);
    lines.forEach((c, i) => {
      const l = t.lines[i];
      if (target > 0 && c.vars.D > target) warnings.push((l.label || 'Line ' + (i + 1)) + ': ' + c.vars.D + ' months is longer than the tender period of ' + target + ' months.');
      if (c.vars.L > 0 && c.vars.R === 0) warnings.push((l.label || 'Line ' + (i + 1)) + ': no drives entered.');
      if (c.errors.length) warnings.push((l.label || 'Line ' + (i + 1)) + ': ' + c.errors.join('; '));
    });
    other.forEach((o, i) => { if (o.qty > 0 && o.rate === 0) warnings.push('Other works item ' + ((t.otherWorks[i] || {}).ref || i + 1) + ' has no rate.'); });
    return { lines, other, tunnelling, otherCost, direct, byCat, contingency, overhead, totalCost, quoteTotal, exactPrice, detailTotal, allInTotal, allIn, off: switches(s),
      roundingDiff, profit, profitPct: quoteTotal > 0 ? profit / quoteTotal * 100 : 0, totalLength, maxDuration, checks, warnings };
  }

  // Pick the template class for a diameter: smallest class at or above it, same single/double type.
  function pickClass(lib, dia, double) {
    const pool = lib.classes.filter(c => !!c.double === !!double);
    const list = (pool.length ? pool : lib.classes).slice().sort((a, b) => a.dia - b.dia);
    return list.find(c => c.dia >= dia) || list[list.length - 1];
  }

  function newLineFromClass(cls, data) {
    data = data || {};
    return {
      id: data.id || ('L' + Date.now().toString(36) + Math.random().toString(36).slice(2, 6)),
      label: data.label || ('DN ' + (data.dia || cls.dia) + (cls.double ? ' (double)' : '')),
      dia: data.dia || cls.dia,
      double: !!cls.double,
      classId: cls.id,
      className: cls.name,
      length: data.length || 0,
      drives: data.drives || 0,
      crews: data.crews || cls.templateCrews || DEFAULTS.crews,
      progress: data.progress || cls.progress || DEFAULTS.progress,
      templateCrews: cls.templateCrews || 2,
      durationOverride: '',
      marginPct: '',
      items: JSON.parse(JSON.stringify(cls.items))
    };
  }

  const api = { DEFAULTS, SHARED_ONCE, switches, applyOff, computeLine, computeTender, pickClass, newLineFromClass, evalPer, lineVars, isTime, rateIn, itemCalc, shareDays, round };
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
  else root.Engine = api;
})(typeof window !== 'undefined' ? window : globalThis);
