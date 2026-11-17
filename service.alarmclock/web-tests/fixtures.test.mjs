import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { handAngles, monthGrid, weekNumbers } from '../resources/web/js/preview.js';

const load = (name) => JSON.parse(readFileSync(fileURLToPath(new URL(`../tests/fixtures/${name}`, import.meta.url)), 'utf8'));
const angles = load('angles.json');
const grids = load('grids.json');
const weeks = load('weeks.json');
const round2 = (v) => Math.round(v * 100) / 100;

test('fixtures are not empty', () => {
  assert.ok(angles.length >= 5 && grids.length >= 5 && weeks.length >= 5);
});

test('handAngles matches Python fixtures', () => {
  for (const c of angles) {
    assert.deepEqual(handAngles(c.h, c.m, c.s, c.smooth).map(round2), c.expect.map(round2), JSON.stringify(c));
  }
});

test('monthGrid matches Python fixtures', () => {
  for (const c of grids) assert.deepEqual(monthGrid(c.year, c.month, c.first), c.expect, JSON.stringify([c.year, c.month, c.first]));
});

test('weekNumbers matches Python fixtures', () => {
  for (const c of weeks) assert.deepEqual(weekNumbers(c.year, c.month), c.expect, JSON.stringify([c.year, c.month]));
});
