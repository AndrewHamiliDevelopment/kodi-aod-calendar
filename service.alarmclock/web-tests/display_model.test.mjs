import test from 'node:test';
import assert from 'node:assert/strict';
import { cloneJson, stableStringify, isDirty, getPath, setPath, friendlyLabel, paramValue, setParam, switchTemplate, normalizeHex, percent, MODES, FIELD_OPTIONS } from '../resources/web/js/display_model.js';

test('stableStringify ignores key order, isDirty compares by value', () => {
  assert.equal(stableStringify({ b: 1, a: { d: [1, { y: 1, x: 2 }], c: null } }), stableStringify({ a: { c: null, d: [1, { x: 2, y: 1 }] }, b: 1 }));
  assert.equal(isDirty({ a: 1, b: { c: 2 } }, { b: { c: 2 }, a: 1 }), false);
  assert.equal(isDirty({ a: 1 }, { a: 2 }), true);
  assert.equal(isDirty({ a: [1, 2] }, { a: [2, 1] }), true);
});

test('cloneJson is a deep copy', () => {
  const a = { x: { y: [1] } };
  const b = cloneJson(a);
  b.x.y.push(2);
  assert.deepEqual(a, { x: { y: [1] } });
});

test('getPath and setPath use dotted paths and refuse prototype keys', () => {
  const o = { a: { b: 1 } };
  assert.equal(getPath(o, 'a.b'), 1);
  assert.equal(getPath(o, 'a.x.y'), undefined);
  setPath(o, 'a.c.d', 5);
  assert.deepEqual(o, { a: { b: 1, c: { d: 5 } } });
  assert.throws(() => setPath(o, '__proto__.x', 1));
  assert.throws(() => setPath(o, 'a.constructor.x', 1));
  assert.equal({}.x, undefined);
});

test('the mode list and enum options match the config validator', () => {
  assert.deepEqual(MODES.map((m) => m.id), ['digital', 'analog', 'calendar', 'custom']);
  assert.deepEqual(FIELD_OPTIONS.size.map((o) => o[0]), ['s', 'm', 'l', 'xl']);
  assert.deepEqual(FIELD_OPTIONS.style.map((o) => o[0]), ['thin', 'regular', 'bold']);
  assert.deepEqual(FIELD_OPTIONS.face.map((o) => o[0]), ['classic', 'minimal', 'bold']);
  assert.deepEqual(FIELD_OPTIONS.first_day.map((o) => o[0]), ['mon', 'sun', 'sat']);
  assert.deepEqual(FIELD_OPTIONS.time_format.map((o) => o[0]), ['24h', '12h']);
  assert.deepEqual(FIELD_OPTIONS.view, [['day', 'Day'], ['week', 'Week'], ['month', 'Month']]);
});

test('friendlyLabel names positions and falls back to readable words', () => {
  assert.equal(friendlyLabel('tl'), 'Top left');
  assert.equal(friendlyLabel('mc'), 'Centre');
  assert.equal(friendlyLabel('clock_date'), 'Clock date');
  assert.equal(friendlyLabel('xl'), 'Extra large');
  assert.equal(friendlyLabel(''), '');
});

test('template params: defaults show until edited, switching resets them', () => {
  const spec = { key: 'size', type: 'select', options: ['s', 'm'], default: 'm' };
  assert.equal(paramValue({}, spec), 'm');
  assert.equal(paramValue({ size: 's' }, spec), 's');
  const custom = { template: 'clock', params: { size: 's' }, layers: [1] };
  setParam(custom, 'color', '#112233');
  assert.deepEqual(custom.params, { size: 's', color: '#112233' });
  assert.deepEqual(switchTemplate(custom, 'split'), { template: 'split', params: {}, layers: [1] });
  assert.equal(custom.template, 'clock');
});

test('normalizeHex and percent', () => {
  assert.equal(normalizeHex('#aabbcc'), '#AABBCC');
  assert.equal(normalizeHex('abc'), null);
  assert.equal(normalizeHex(5), null);
  assert.equal(percent(0.6), '60%');
  assert.equal(percent(0), '0%');
  assert.equal(percent(1), '100%');
});
