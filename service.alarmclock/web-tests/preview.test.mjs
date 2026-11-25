import test from 'node:test';
import assert from 'node:assert/strict';
import {
  STAGE, scaleFor, controlToCss, cssUrl, mediaUrl, fontPx, handAngles, monthGrid, weekNumbers, firesOn, alarmDays,
  weekdayOrder, localNaiveIso, parseNaiveIso, formatClock, formatLongDate, nextAlarmText, analogControls,
} from '../resources/web/js/preview.js';

const round2 = (list) => list.map((v) => Math.round(v * 100) / 100);

test('STAGE is the 1920x1080 skin space', () => {
  assert.deepEqual(STAGE, { w: 1920, h: 1080 });
});

test('scaleFor maps 1920 stage to box width', () => {
  assert.equal(scaleFor(960), 0.5);
  assert.equal(scaleFor(1920), 1);
});

test('scaleFor is total: junk widths give 0', () => {
  for (const bad of [0, -5, NaN, Infinity, undefined, null, '960', {}]) assert.equal(scaleFor(bad), 0);
});

test('controlToCss scales geometry', () => {
  const css = controlToCss({ kind: 'image', x: 192, y: 108, w: 960, h: 200, texture: '/builtin/digits/thin/0.png', opacity: 0.5, color: '#FFAA00' }, 0.5);
  assert.deepEqual([css.left, css.top, css.width, css.height, css.opacity], ['96px', '54px', '480px', '100px', 0.5]);
  assert.match(css.backgroundImage, /digits\/thin\/0\.png/);
});

test('controlToCss tints glyph sprites with a mask filled with the colour', () => {
  const css = controlToCss({ kind: 'image', x: 0, y: 0, w: 10, h: 10, texture: '/builtin/digits/thin/0.png', color: '#ffaa00', align: null, opacity: 1 }, 1);
  assert.equal(css.backgroundColor, '#FFAA00');
  assert.match(css.maskImage, /digits\/thin\/0\.png/);
  assert.equal(css.maskImage, css.webkitMaskImage);
  assert.equal(css.backgroundSize, '100% 100%');
  assert.equal(css.maskSize, '100% 100%');
  assert.equal(css.backgroundBlendMode, 'multiply');
});

test('controlToCss draws untinted images without a mask and honours fit and fill', () => {
  const base = { kind: 'image', x: 0, y: 0, w: 192, h: 108, texture: '/api/media/abc123', color: null, opacity: 1 };
  const fit = controlToCss({ ...base, align: 'fit' }, 1);
  const fill = controlToCss({ ...base, align: 'fill' }, 1);
  assert.equal(fit.backgroundSize, 'contain');
  assert.equal(fill.backgroundSize, 'cover');
  assert.equal(fit.maskImage, undefined);
  assert.equal(fit.backgroundColor, undefined);
  assert.match(fit.backgroundImage, /\/api\/media\/abc123/);
});

test('controlToCss refuses texture paths that are not same-origin media', () => {
  for (const texture of ['http://evil.example/x.png', '//evil.example/x.png', 'javascript:alert(1)', '/builtin/../etc/passwd', '/api/state', 'data:image/png;base64,AAAA', '/builtin/a"b.png', '']) {
    const css = controlToCss({ kind: 'image', x: 0, y: 0, w: 1, h: 1, texture, color: '#FFFFFF', opacity: 1 }, 1);
    assert.equal(css.backgroundImage, undefined, texture);
    assert.equal(css.maskImage, undefined, texture);
  }
});

test('controlToCss scales label fonts', () => {
  const css = controlToCss({ kind: 'label', x: 0, y: 0, w: 400, h: 60, text: 'hi', font: 'font45', color: '#FFFFFF', align: 'center', opacity: 1 }, 0.5);
  assert.equal(css.fontSize, '22.5px');
  assert.equal(css.textAlign, 'center');
  assert.equal(css.lineHeight, '30px');
  assert.equal(css.color, '#FFFFFF');
});

test('fontPx maps the Estuary font names', () => {
  assert.deepEqual(['font37', 'font45', 'font52_title', 'font60', 'font_clock'].map(fontPx), [37, 45, 52, 60, 70]);
  assert.equal(fontPx('nope'), 37);
  assert.equal(fontPx(undefined), 37);
});

test('controlToCss is total: missing fields never throw', () => {
  for (const control of [{}, null, undefined, 5, 'x', { kind: 'label' }, { kind: 'image' }, { kind: 'rect' }, { kind: 'label', x: 'a', w: NaN, opacity: 'z' }]) {
    const css = controlToCss(control, 0.5);
    assert.equal(typeof css, 'object');
    assert.ok(css.left.endsWith('px'));
  }
  const css = controlToCss({ kind: 'label', x: 10, y: 10, w: 10, h: 10, font: 'font37' }, 0);
  assert.equal(css.width, '0px');
  assert.equal(css.fontSize, '0px');
  assert.equal(css.opacity, 1);
  assert.equal(css.textAlign, 'left');
});

test('controlToCss clamps opacity and rotates', () => {
  assert.equal(controlToCss({ kind: 'rect', opacity: 7 }, 1).opacity, 1);
  assert.equal(controlToCss({ kind: 'rect', opacity: -1 }, 1).opacity, 0);
  assert.equal(controlToCss({ kind: 'rect', color: '#00FF00', rotate: 90 }, 1).transform, 'rotate(90deg)');
  assert.equal(controlToCss({ kind: 'rect', color: '#00FF00' }, 1).backgroundColor, '#00FF00');
});

test('cssUrl and mediaUrl only accept same-origin media paths', () => {
  assert.equal(cssUrl('/builtin/digits/thin/0.png'), 'url("/builtin/digits/thin/0.png")');
  assert.equal(cssUrl('/builtin/x.png?a=b'), null);
  assert.equal(mediaUrl('builtin:black'), '/builtin/black.png');
  assert.equal(mediaUrl('builtin:../x'), null);
  assert.equal(mediaUrl('abc_DEF-12'), '/api/media/abc_DEF-12');
  assert.equal(mediaUrl('a/b'), null);
  assert.equal(mediaUrl(''), null);
  assert.equal(mediaUrl(7), null);
});

test('handAngles smooth flag keeps fractional seconds, otherwise floors', () => {
  assert.deepEqual(round2(handAngles(6, 15, 30.5, true)), round2([187.75416666666667, 93.05, 183]));
  assert.deepEqual(round2(handAngles(6, 15, 30.5, false)), [187.75, 93, 180]);
  assert.deepEqual(handAngles(15, 0, 0, false), [90, 0, 0]);
});

test('localNaiveIso builds local parts without a zone suffix', () => {
  assert.equal(localNaiveIso(new Date(2026, 10, 16, 6, 30, 5)), '2026-11-16T06:30:05');
  assert.equal(localNaiveIso(new Date(2026, 0, 2, 0, 0, 0)), '2026-01-02T00:00:00');
  assert.ok(!/Z|\+/.test(localNaiveIso(new Date())));
});

test('parseNaiveIso reads naive local ISO text and rejects the rest', () => {
  assert.deepEqual(parseNaiveIso('2026-11-16T06:30:05'), { year: 2026, month: 11, day: 16, hour: 6, minute: 30, second: 5 });
  assert.deepEqual(parseNaiveIso('2026-11-16T06:30:00.123456'), { year: 2026, month: 11, day: 16, hour: 6, minute: 30, second: 0 });
  for (const bad of ['', null, undefined, 'x', '2026-13-01T00:00:00', '2026-11-16', '2026-11-16T25:00:00', 5]) assert.equal(parseNaiveIso(bad), null, String(bad));
});

test('formatClock and formatLongDate follow the device formats', () => {
  assert.equal(formatClock(6, 5, '24h'), '06:05');
  assert.equal(formatClock(0, 5, '12h'), '12:05 AM');
  assert.equal(formatClock(18, 30, '12h'), '6:30 PM');
  assert.equal(formatLongDate(2026, 11, 16), 'Monday, 16 November');
});

test('nextAlarmText mirrors formats.format_next_alarm and format_snooze', () => {
  assert.equal(nextAlarmText({ id: 'a', fire_at: '2026-11-16T06:30:00' }, null), 'Alarm Mon 06:30');
  assert.equal(nextAlarmText(null, null), '');
  assert.equal(nextAlarmText({ id: 'a', fire_at: '2026-11-16T06:30:00' }, '2026-11-16T06:39:00'), 'Snoozed until 06:39');
});

test('weekdayOrder lists weekday indexes for the header', () => {
  assert.deepEqual(weekdayOrder('mon'), [0, 1, 2, 3, 4, 5, 6]);
  assert.deepEqual(weekdayOrder('sun'), [6, 0, 1, 2, 3, 4, 5]);
  assert.deepEqual(weekdayOrder('sat'), [5, 6, 0, 1, 2, 3, 4]);
});

test('monthGrid always has 42 cells and rejects an unknown first day', () => {
  assert.equal(monthGrid(2026, 2, 'mon').length, 42);
  assert.throws(() => monthGrid(2026, 2, 'tue'), RangeError);
  assert.throws(() => monthGrid(2026, 13, 'mon'), RangeError);
});

test('firesOn mirrors scheduler.fires_on', () => {
  const weekdays = { days: [1, 2, 3, 4, 5], one_shot_date: null };
  assert.equal(firesOn(weekdays, 2026, 11, 16), true);   // Monday
  assert.equal(firesOn(weekdays, 2026, 11, 15), false);  // Sunday
  const once = { days: [1, 2, 3, 4, 5, 6, 7], one_shot_date: '2026-11-20' };
  assert.equal(firesOn(once, 2026, 11, 20), true);
  assert.equal(firesOn(once, 2026, 11, 21), false);      // a one-shot date wins over days
});

test('alarmDays marks enabled alarms only and skips malformed ones', () => {
  const alarms = [
    { enabled: true, days: [7], one_shot_date: null },                 // Sundays
    { enabled: false, days: [1], one_shot_date: null },                // disabled
    { days: [], one_shot_date: '2026-11-03' },                         // enabled defaults to true
    null, 'x', { days: 'bad' },
  ];
  assert.deepEqual([...alarmDays(alarms, 2026, 11)].sort((a, b) => a - b), [1, 3, 8, 15, 22, 29]);
  assert.deepEqual([...alarmDays([], 2026, 11)], []);
  assert.deepEqual([...alarmDays(null, 2026, 11)], []);
});

test('weekNumbers returns six ISO weeks', () => {
  assert.deepEqual(weekNumbers(2026, 11), [44, 45, 46, 47, 48, 49]);
});

test('analogControls follows the device layout (hands tinted, dial not, seconds optional)', () => {
  const cfg = { face: 'bold', show_seconds: true, smooth_seconds: false, hand_color: '#ff0000', show_date: true };
  const list = analogControls(cfg, { year: 2026, month: 11, day: 16, hour: 3, minute: 0, second: 0, ms: 0 });
  const by = Object.fromEntries(list.filter((c) => c.id).map((c) => [c.id, c]));
  assert.deepEqual(Object.keys(by), ['dial', 'hour', 'minute', 'second', 'cap']);
  assert.equal(by.dial.texture, '/builtin/analog/bold/dial.png');
  assert.equal(by.dial.color, null);
  assert.equal(by.hour.color, '#FF0000');
  assert.equal(by.hour.rotate, 90);
  assert.equal(by.minute.rotate, 0);
  assert.deepEqual([by.dial.x, by.dial.y, by.dial.w, by.dial.h], [420, 0, 1080, 1080]);
  const label = list.find((c) => c.kind === 'label');
  assert.equal(label.text, 'Monday, 16 November');
  assert.deepEqual([label.x, label.y, label.w, label.h, label.font], [560, 650, 800, 70, 'font45']);
  const quiet = analogControls({ ...cfg, show_seconds: false, show_date: false }, { year: 2026, month: 11, day: 16, hour: 3, minute: 0, second: 0, ms: 0 });
  assert.deepEqual(quiet.map((c) => c.id), ['dial', 'hour', 'minute']);
});

test('analogControls uses fractional seconds only when smooth', () => {
  const cfg = { face: 'classic', show_seconds: true, smooth_seconds: true, hand_color: '#FFFFFF', show_date: false };
  const at = { year: 2026, month: 1, day: 1, hour: 0, minute: 0, second: 10, ms: 500 };
  const smooth = analogControls(cfg, at).find((c) => c.id === 'second');
  const stepped = analogControls({ ...cfg, smooth_seconds: false }, at).find((c) => c.id === 'second');
  assert.equal(smooth.rotate, 63);
  assert.equal(stepped.rotate, 60);
});

test('analogControls falls back to the classic face for an unknown face', () => {
  const list = analogControls({ face: '../../x', hand_color: 'red' }, { year: 2026, month: 1, day: 1, hour: 0, minute: 0, second: 0, ms: 0 });
  assert.equal(list[0].texture, '/builtin/analog/classic/dial.png');
  assert.equal(list[1].color, '#FFFFFF');
});

test('controlToCss takes a label size in stage pixels and a rect radius, and ignores junk for both', () => {
  const label = controlToCss({ kind: 'label', x: 0, y: 0, w: 100, h: 40, text: 'x', font: 'font37', size: 20, color: '#000000', align: 'left' }, 0.5);
  assert.equal(label.fontSize, '10px');
  assert.equal(label.color, '#000000');
  assert.equal(controlToCss({ kind: 'label', x: 0, y: 0, w: 1, h: 1, font: 'font45', size: -3 }, 1).fontSize, '45px');
  assert.equal(controlToCss({ kind: 'label', x: 0, y: 0, w: 1, h: 1, font: 'font45', size: 'big' }, 1).fontSize, '45px');
  assert.equal(controlToCss({ kind: 'rect', x: 0, y: 0, w: 10, h: 10, color: '#112233', radius: 8 }, 0.5).borderRadius, '4px');
  assert.equal(controlToCss({ kind: 'rect', x: 0, y: 0, w: 10, h: 10, color: '#112233' }, 0.5).borderRadius, undefined);
  assert.equal(controlToCss({ kind: 'rect', x: 0, y: 0, w: 10, h: 10, color: '#112233', radius: NaN }, 0.5).borderRadius, undefined);
});
