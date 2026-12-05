// The "Updated 09:29" stamp of the calendar preview: same place, colour and alignment in Month, Day and Week, in the
// preview's clock format, never red. The TV's rect is read from calendar_geometry.py so the two cannot drift apart.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { calendarViewControls } from '../resources/web/js/calendar_preview.js';
import { STAMP, stampText, sampleStamp } from '../resources/web/js/calendar_draw.js';

const NOW = { year: 2026, month: 11, day: 16, hour: 6, minute: 30, second: 5, ms: 0 };
const FEEDS = [{ color: '#4FC3F7', enabled: true }, { color: '#81C784', enabled: true }];
const CFG = { first_day: 'mon', week_numbers: true, mark_alarm_days: true, time_format: '24h', show_seconds: true, feeds: FEEDS };
const VIEWS = ['month', 'day', 'week'];
const isStamp = (c) => c.kind === 'label' && /^Updated /.test(c.text);
const draw = (view, cfg = {}) => calendarViewControls({ ...CFG, view, ...cfg }, NOW, [], null, null);
const stamps = (view, cfg) => draw(view, cfg).filter(isStamp);

const GEOMETRY = readFileSync(fileURLToPath(new URL('../resources/lib/aod/calendar_geometry.py', import.meta.url)), 'utf8');
const pyInt = (name) => Number(new RegExp(`^${name}\\s*=\\s*(\\d+)`, 'm').exec(GEOMETRY)[1]);
const [KEY_TOP, KEY_HEIGHT] = /^KEY_TOP,\s*KEY_HEIGHT\s*=\s*(\d+),\s*(\d+)/m.exec(GEOMETRY).slice(1).map(Number);

test('the stamp text follows the preview clock: 24h or 12h, no seconds, no weekday', () => {
  assert.equal(stampText('24h'), 'Updated 09:29');
  assert.equal(stampText('12h'), 'Updated 9:29 AM');
  assert.equal(stampText(undefined), 'Updated 09:29');
  for (const view of VIEWS) {
    assert.deepEqual(stamps(view).map((c) => c.text), ['Updated 09:29'], view);
    assert.deepEqual(stamps(view, { time_format: '12h' }).map((c) => c.text), ['Updated 9:29 AM'], view);
    assert.deepEqual(stamps(view, { show_seconds: false }).map((c) => c.text), ['Updated 09:29'], view);
  }
});

test('the stamp sits at the TV rect on the colour key row, right-aligned and dim, in all three views', () => {
  for (const view of VIEWS) {
    const [stamp] = stamps(view);
    assert.deepEqual([stamp.x, stamp.y, stamp.w, stamp.h], [1284, 890, 540, 30], view);
    assert.equal(stamp.align, 'right', view);
    assert.equal(stamp.color, '#FFFFFF', view);
    assert.equal(stamp.opacity, 0.8, view);                                 // SOFT = CCFFFFFF
    assert.equal(stamp.size, STAMP.size, view);
  }
});

test('the stamp is the last control, so it is drawn over the sketch, and has no red part', () => {
  for (const view of VIEWS) {
    const list = draw(view);
    assert.equal(list.findIndex(isStamp), list.length - 1, view);
    assert.ok(!list.some((c) => /not updating/.test(c.text || '') || String(c.color).toUpperCase() === '#FF4D4D'), view);
  }
});

test('without sample calendars there is no stamp, as the TV shows none before a first poll', () => {
  for (const view of VIEWS) {
    assert.equal(stamps(view, { feeds: [] }).length, 0, view);
    assert.equal(stamps(view, { feeds: [{ color: '#4FC3F7', enabled: false }] }).length, 0, view);
  }
  assert.deepEqual(sampleStamp({}), []);
});

test('the stamp rect and the colour key width are those of the TV (calendar_geometry.py)', () => {
  const keyLeft = pyInt('KEY_LEFT');
  const gap = pyInt('STAMP_GAP');
  const rect = /^STAMP_RECT\s*=\s*Rect\((\d+),\s*KEY_TOP,\s*(\d+),\s*KEY_HEIGHT\)/m.exec(GEOMETRY);
  assert.deepEqual([STAMP.x, STAMP.y, STAMP.w, STAMP.h], [Number(rect[1]), KEY_TOP, Number(rect[2]), KEY_HEIGHT]);
  assert.equal(STAMP.x - gap - keyLeft, 1172);                              // KEY_WIDTH: the key ends 16 px before the stamp
  assert.ok(STAMP.x + STAMP.w <= 1840);                                     // inside the preview's right margin
});
