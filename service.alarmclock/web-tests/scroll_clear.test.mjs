import test from 'node:test';
import assert from 'node:assert/strict';
import { clearance, GAP } from '../resources/web/js/scroll_clear.js';

// 390 x 844 phone, Display tab: a sticky 16:9 preview (about 230 px with its notes) and a fixed action bar (about 60 px).
const phone = { previewHeight: 230, previewTop: 0, previewSticky: true, previewWidth: 358, panelWidth: 390, barHeight: 60, barFixed: true };

test('a full-width sticky preview and a fixed bar each get their height plus a gap', () => {
  assert.deepEqual(clearance(phone), { top: 230 + GAP, bottom: 60 + GAP });
});

test('the sticky offset of the preview is added and fractions round up', () => {
  assert.deepEqual(clearance({ ...phone, previewTop: 8, previewHeight: 230.2, barHeight: 59.1 }), { top: 239 + GAP, bottom: 60 + GAP });
});

test('side by side with the form (wide layout) the preview hides nothing, the bar still does', () => {
  assert.deepEqual(clearance({ ...phone, previewWidth: 450, panelWidth: 980 }), { top: 0, bottom: 60 + GAP });
});

test('a preview that is not sticky (short landscape screens) needs no top padding', () => {
  assert.deepEqual(clearance({ ...phone, previewSticky: false }), { top: 0, bottom: 60 + GAP });
});

test('a bar that is not fixed needs no bottom padding', () => {
  assert.deepEqual(clearance({ ...phone, barFixed: false }), { top: 230 + GAP, bottom: 0 });
});

test('tabs without bars, and junk measurements, give zero padding', () => {
  assert.deepEqual(clearance({}), { top: 0, bottom: 0 });
  assert.deepEqual(clearance(), { top: 0, bottom: 0 });
  assert.deepEqual(clearance({ ...phone, previewHeight: NaN, barHeight: -4 }), { top: 0, bottom: 0 });
  assert.deepEqual(clearance({ ...phone, previewHeight: 'x', barHeight: null }), { top: 0, bottom: 0 });
});
