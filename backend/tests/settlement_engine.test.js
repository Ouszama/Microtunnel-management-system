// Node test for the settlement engine inside frontend/apps/settlement.html
// Run: node backend/tests/settlement_engine.test.js
const assert = require('assert');
const fs = require('fs');
const path = require('path');
const html = fs.readFileSync(path.join(__dirname, '..', '..', 'frontend', 'apps', 'settlement.html'), 'utf8');
const m = html.match(/\/\* ENGINE-START \*\/([\s\S]*?)\/\* ENGINE-END \*\//);
assert(m, 'engine block not found');
const E = new Function(m[1] + '\nreturn SettlementEngine;')();
let passed = 0;
const test = (name, fn) => { try { fn(); passed++; console.log('ok   ' + name); } catch (e) { console.log('FAIL ' + name + '\n     ' + e.message); process.exitCode = 1; } };
const near = (a, b, rel, msg) => assert(Math.abs(a - b) <= Math.abs(b) * rel + 1e-15, (msg || '') + ' got ' + a + ' expected ' + b);
const base = { D: 1.5, DN: 1.2, depthMode: 'axis', depth: 4, K: 0.3, VL: 1, cohesive: false, gw: 6 };
const g = () => E.analyse(base).g;

test('hand-worked numbers D=1.5 z0=4 K=0.3 VL=1', () => {
  const x = g();
  near(x.A, 1.767145868, 1e-6); near(x.Vs, 0.01767145868, 1e-6, 'Vs');
  near(x.i, 1.2, 1e-12); near(x.Smax, 0.005875, 2e-4, 'Smax');
  near(x.slopeMax, 2.97e-3, 3e-3, 'slope'); near(x.halfWidth, 3.6, 1e-12);
  near(x.tensionMax, 2 * 0.005875 / 4 * 0.22313016, 3e-4, 'tension');
  near(x.C, 3.25, 1e-12); near(x.cd, 3.25 / 1.5, 1e-12);
});
test('invert depth z0 = invert - DN/2', () => {
  const x = E.analyse({ ...base, depthMode: 'invert', depth: 4.6 }).g;
  near(x.z0, 4, 1e-12); near(x.C, 3.25, 1e-12);
});
test('integral of S equals Vs within 0.1 %', () => {
  const x = g(); const n = 20000, lim = 12 * x.i, h = 2 * lim / n; let sum = 0;
  for (let k = 0; k <= n; k++) { const y = -lim + k * h; sum += E.S(x, y) * (k === 0 || k === n ? 0.5 : 1) * h; }
  near(sum, x.Vs, 1e-3);
});
test('numeric derivative maximum equals max slope at y=i', () => {
  const x = g(); let best = 0, at = 0; const h = 1e-5;
  for (let y = 0; y <= 5 * x.i; y += 0.001) { const d = Math.abs((E.S(x, y + h) - E.S(x, y - h)) / (2 * h)); if (d > best) { best = d; at = y; } }
  near(best, x.slopeMax, 1e-4); near(at, x.i, 2e-3);
  near(E.slope(x, x.i), x.slopeMax, 1e-12);
});
test('strain: peak tension numerically at sqrt(3) i, compression at the centre', () => {
  const x = g(); const h = 1e-5; const ux = y => y / x.z0 * E.S(x, y);
  let min = 0, at = 0;
  for (let y = 0; y <= 6 * x.i; y += 0.001) { const e = (ux(y + h) - ux(y - h)) / (2 * h); assert(Math.abs(e - E.strain(x, y)) < 1e-9); if (-e > min) { min = -e; at = y; } }
  near(min, x.tensionMax, 1e-3); near(at, Math.sqrt(3) * x.i, 2e-3);
  assert(E.strain(x, 0) > 0, 'compression at centre');
});
test('range: straddling the centre line gives Smax', () => {
  const x = g(); const r = E.range(x, -2, 3);
  near(r.S, x.Smax, 1e-12); near(r.slope, x.slopeMax, 1e-12); near(r.diff, Math.abs(E.S(x, -2) - E.S(x, 3)), 1e-12); near(r.tilt, r.diff / 5, 1e-12);
});
test('range: one side, nearest end governs settlement, i inside gives max slope', () => {
  const x = g(); let r = E.range(x, 2, 6);
  near(r.S, E.S(x, 2), 1e-12); near(r.slope, E.slope(x, 2), 1e-12); // i = 1.2 is not inside 2..6, so an end governs
  r = E.range(x, 0.5, 6); near(r.slope, x.slopeMax, 1e-12);
  r = E.range(x, -6, -2); near(r.S, E.S(x, 2), 1e-12);
});
test('range: width 0 is a point, no tilt', () => {
  const x = g(); const r = E.range(x, 1.2, 1.2);
  near(r.S, E.S(x, 1.2), 1e-12); assert.strictEqual(r.diff, 0); assert.strictEqual(r.tilt, null); near(r.slope, x.slopeMax, 1e-12);
  assert.strictEqual(E.range(x, 0, 0).slope, 0);
});
test('tension in range: peak inside, compression only gives 0', () => {
  const x = g(); near(E.range(x, 1, 4).tension, x.tensionMax, 1e-12);
  assert.strictEqual(E.range(x, 0, 0.5).tension, 0);
});
test('Rankin boundaries (worse of slope and settlement)', () => {
  assert.strictEqual(E.rankin(0.001, 0.005), 1);
  assert.strictEqual(E.rankin(1 / 500, 0.001), 2); assert.strictEqual(E.rankin(0.0019, 0.010), 2);
  assert.strictEqual(E.rankin(1 / 200, 0.001), 2); assert.strictEqual(E.rankin(0.0051, 0.001), 3);
  assert.strictEqual(E.rankin(1 / 50, 0.001), 3); assert.strictEqual(E.rankin(0.0201, 0.001), 4);
  assert.strictEqual(E.rankin(0.0001, 0.050), 2); assert.strictEqual(E.rankin(0.0001, 0.0501), 3);
  assert.strictEqual(E.rankin(0.0001, 0.075), 3); assert.strictEqual(E.rankin(0.0001, 0.0751), 4);
  assert.strictEqual(E.rankin(0.0001, 0.0099), 1);
});
test('allowed VL round trip: running at that VL just meets the limit', () => {
  const a = { y1: 1, width: 4, z: 0, allowS: 10, slopeN: 500 };
  const r1 = E.checkAsset(g(), a); assert.strictEqual(r1.status, 'ok');
  const g2 = E.analyse({ ...base, VL: r1.maxVL }).g; const r2 = E.checkAsset(g2, a);
  assert(r2.ok, 'at max VL still ok');
  const ratio = Math.max(r2.S / 0.010, r2.slope / (1 / 500)); near(ratio, 1, 1e-9);
  const g3 = E.analyse({ ...base, VL: r1.maxVL * 1.01 }).g; assert(!E.checkAsset(g3, a).ok, 'above max VL is over');
  assert.strictEqual(r1.ok, E.checkAsset(g(), a).ok);
});
test('asset OK / OVER', () => {
  assert(E.checkAsset(g(), { y1: 0, width: 0, z: 0, allowS: 10, slopeN: 500 }).ok);
  assert(!E.checkAsset(g(), { y1: 0, width: 0, z: 0, allowS: 5, slopeN: 500 }).ok);
  const d = E.checkAsset(g(), { y1: 1.2, width: 0, z: 0 }); assert.strictEqual(d.allowS, 10); assert.strictEqual(d.slopeN, 500);
});
test('asset at or below the crown: error status, no number', () => {
  const r = E.checkAsset(g(), { y1: 0, width: 1, z: 3.25 }); assert.strictEqual(r.status, 'in tunnel zone'); assert.strictEqual(r.S, undefined);
  assert.strictEqual(E.checkAsset(g(), { y1: 0, width: 1, z: 5 }).status, 'in tunnel zone');
  assert.strictEqual(E.checkAsset(g(), { y1: 0, width: 1, z: 3.2 }).status, 'ok');
  assert.strictEqual(E.depthProfile(g(), 3.25).status, 'in tunnel zone');
});
test('clay vs sand at depth', () => {
  const x = g(); const sand = E.depthProfile(x, 2); near(sand.i, 0.3 * 2, 1e-12); near(sand.zref, 2, 1e-12);
  const c = E.analyse({ ...base, cohesive: true }).g; const clay = E.depthProfile(c, 2);
  near(clay.i, 0.3 * 4 * (0.35 + 0.65 * 0.5), 1e-12); assert(clay.i > sand.i);
  near(clay.Smax, x.Vs / (Math.sqrt(2 * Math.PI) * clay.i), 1e-12);
  near(E.depthProfile(c, 0).i, c.i, 1e-12); near(E.depthProfile(x, 0).i, x.i, 1e-12);
  // deeper asset settles more at the centre than the surface (smaller i)
  assert(sand.Smax > x.Smax);
  const a = E.checkAsset(x, { y1: 0, width: 0, z: 2 }); near(a.S, sand.Smax, 1e-12);
});
test('invalid input gives errors and no results', () => {
  const bad = [{}, { ...base, D: '' }, { ...base, D: 'abc' }, { ...base, D: -1 }, { ...base, depth: 0 }, { ...base, depth: 0.7 },
    { ...base, K: 0 }, { ...base, K: 1.5 }, { ...base, VL: 0 }, { ...base, VL: 101 }, { ...base, VL: NaN }, { ...base, VL: Infinity },
    { ...base, depthMode: 'invert', DN: null }, { ...base, depthMode: 'invert', depth: 0.5 }, { ...base, DN: 1.6 }, { ...base, gw: -2 }, { ...base, gw: 'x' }, { ...base, depthMode: 'x' }];
  bad.forEach((b, k) => { const r = E.analyse(b); assert.strictEqual(r.ok, false, 'case ' + k); assert(r.errors.length > 0); assert.strictEqual(r.g, undefined); assert(r.errors.every(e => e.field && e.text)); });
  assert.strictEqual(E.analyse({ ...base, gw: '' }).ok, true);
});
test('no NaN or Infinity in any result', () => {
  const x = g(); Object.values(x).forEach(v => { if (typeof v === 'number') assert(Number.isFinite(v)); });
  const r = E.checkAsset(x, { y1: 0, width: 0, z: 0 }); assert(Number.isFinite(r.maxVL));
  const bad = E.checkAsset(x, { y1: 'abc' }); assert.strictEqual(bad.status, 'invalid');
  assert.strictEqual(E.checkAsset(x, { y1: '' }).status, 'invalid');
  assert.strictEqual(E.checkAsset(x, { y1: 1, width: -1 }).status, 'invalid');
});
test('overcut guide', () => {
  near(E.overcut(1.325, 1.2).VLgap, (1.325 * 1.325 - 1.44) / (1.325 * 1.325) * 100, 1e-12);
  assert.strictEqual(E.overcut(1.2, 1.2).ok, false); assert.strictEqual(E.overcut(1.2, 1.3).code, 'dp_ge_d'); assert.strictEqual(E.overcut(1.2, '').ok, false);
});
test('warnings', () => {
  const codes = i => E.analyse(i).warnings.map(w => w.code);
  assert(codes({ ...base, depth: 1.8 }).includes('very_shallow'));      // C/D = 0.9/1.5... z0 1.8 -> C 1.05 -> 0.7
  assert(codes({ ...base, depth: 2.5 }).includes('shallow'));           // C 1.75 -> 1.17
  assert(!codes(base).some(c => c === 'shallow' || c === 'very_shallow'));
  assert(codes({ ...base, gw: '' }).includes('gw_unknown')); assert(!codes(base).includes('gw_unknown'));
  const w = E.analyse({ ...base, gw: 1 }).warnings.find(x => x.code === 'gw_above_invert');
  assert(w); near(w.v.headAxis, 3, 1e-12); near(w.v.headCrown, 2.25, 1e-12); near(w.v.kPaAxis, 29.43, 1e-9);
  assert(!codes({ ...base, gw: 9 }).includes('gw_above_invert'));
  assert(codes(base).includes('not_included'));
  assert(codes({ ...base, cutAssumed: true }).includes('cut_assumed'));
  assert(codes({ ...base, depthMode: 'invert', depth: 4.6, depthFromTender: true }).includes('depth_tender'));
});
test('ground classes and cut diameters', () => {
  assert.deepStrictEqual(Object.keys(E.GROUND), ['sand', 'loose', 'gatch', 'clay', 'rock']);
  assert.strictEqual(E.GROUND.clay.cohesive, true); assert.strictEqual(E.GROUND.sand.vlCare, 2.0); assert.strictEqual(E.GROUND.loose.vlCare, 4.0);
  assert.strictEqual(E.kStatus('sand', 0.3), 'in'); assert.strictEqual(E.kStatus('sand', 0.5), 'out'); assert.strictEqual(E.kStatus('clay', 0.4), 'in');
  const exp = { 400: 0.565, 800: 0.975, 1000: 1.325, 1500: 1.82, 2000: 2.475 };
  Object.keys(exp).forEach(k => { const c = E.cutDefault(+k); assert.strictEqual(c.m, exp[k]); assert.strictEqual(c.assumed, false); });
  const o = E.cutDefault(600); near(o.m, 0.75, 1e-12); assert.strictEqual(o.assumed, true);
  assert.strictEqual(E.cutDefault(null), null); assert.strictEqual(E.cutDefault(''), null);
});
test('nice scale', () => {
  assert.strictEqual(E.niceScale(0.3), 1); assert.strictEqual(E.niceScale(7), 5); assert.strictEqual(E.niceScale(130), 100);
  assert.strictEqual(E.niceScale(260), 200); assert.strictEqual(E.niceScale(NaN), 1);
});
test('an asset on the left runs away from the tunnel, like its mirror on the right', () => {
  const x = { D: 1.5, depthMode: 'axis', depth: 4, K: 0.3, VL: 1 }, gg = E.geometry(x);
  const l = E.checkAsset(gg, { y1: -2, width: 9, z: 0 }), r = E.checkAsset(gg, { y1: 2, width: 9, z: 0 });
  near(l.S, r.S, 1e-15); near(l.slope, r.slope, 1e-15); near(l.S, E.S(gg, 2), 1e-15); assert.strictEqual(E.farEdge(-2, 9), -11);
});
console.log(passed + ' passed' + (process.exitCode ? ', some FAILED' : ''));
