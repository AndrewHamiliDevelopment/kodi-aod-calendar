import test from 'node:test';
import assert from 'node:assert/strict';
import {
  calendarViewControls, monthControls, dayControls, halfHourOffsets, sampleFeeds, hasSamples, clockText, sampleMonthEvents, layoutColumns, timelineHours,
  SAMPLE_TIMED, MAX_PILLS,
} from '../resources/web/js/calendar_preview.js';
import { pillTextColor } from '../resources/web/js/calendar_model.js';
import { GRID } from '../resources/web/js/calendar_draw.js';

const NOW = { year: 2026, month: 11, day: 16, hour: 6, minute: 30, second: 5, ms: 0 };
const FEEDS = [{ color: '#4FC3F7', enabled: true }, { color: '#81C784', enabled: true }, { color: '#F06292', enabled: false }];
const CFG = { first_day: 'mon', week_numbers: true, mark_alarm_days: true, time_format: '24h', show_seconds: true, feeds: FEEDS };
const labels = (list) => list.filter((c) => c.kind === 'label');
const texts = (list) => labels(list).map((c) => c.text);
const rects = (list, color) => list.filter((c) => c.kind === 'rect' && c.color === color);

test('the view decides the layout, and day is the default', () => {
  assert.deepEqual(calendarViewControls({ ...CFG, view: 'month' }, NOW, [], null, null), monthControls(CFG, NOW, [], null, null));
  assert.deepEqual(calendarViewControls({ ...CFG, view: 'day' }, NOW, [], null, null), dayControls(CFG, NOW, null, null));
  assert.deepEqual(calendarViewControls(CFG, NOW, [], null, null), dayControls(CFG, NOW, null, null));
  assert.doesNotThrow(() => calendarViewControls(null, NOW, [], null, null));
  assert.notDeepEqual(calendarViewControls({ ...CFG, view: 'week' }, NOW, [], null, null), dayControls(CFG, NOW, null, null));
  assert.ok(texts(calendarViewControls({ ...CFG, view: 'week' }, NOW, [], null, null)).includes('16 \u2013 22 November'));
});

test('the dim level reaches the pill text colour of every view', () => {
  const cfg = { ...CFG, feeds: [{ color: '#BA68C8', enabled: true }] };
  const pillColors = (view, dim) => [...new Set(labels(calendarViewControls({ ...cfg, view }, NOW, [], null, null, dim)).filter((c) => /^(Sample|All-day)/.test(c.text)).map((c) => c.color))];
  for (const view of ['day', 'week', 'month']) {
    assert.deepEqual(pillColors(view, 0), ['#000000'], view);
    assert.deepEqual(pillColors(view, 0.4), ['#FFFFFF'], view);
    assert.deepEqual(pillColors(view, undefined), ['#000000'], view);
  }
});

test('only enabled feeds draw sample events, in their own colours', () => {
  assert.deepEqual(sampleFeeds(CFG).map((f) => f.color), ['#4FC3F7', '#81C784']);
  assert.equal(hasSamples(CFG), true);
  assert.equal(hasSamples({ feeds: [] }), false);
  assert.equal(hasSamples({ feeds: [{ color: '#4FC3F7', enabled: false }] }), false);
  assert.equal(hasSamples({}), false);
  assert.deepEqual(sampleFeeds({ feeds: [{ color: 'junk' }] }).map((f) => f.color), ['#4FC3F7']);     // an unusable colour falls back to the palette
});

test('clockText shows seconds only when asked, in both formats', () => {
  assert.equal(clockText(NOW, '24h', true), '06:30:05');
  assert.equal(clockText(NOW, '24h', false), '06:30');
  assert.equal(clockText({ hour: 0, minute: 5, second: 9 }, '12h', true), '12:05:09 AM');
  assert.equal(clockText({ hour: 13, minute: 5, second: 9 }, '12h', false), '1:05 PM');
});

test('month: header, weekday row, week numbers and a day number for every day', () => {
  const list = monthControls(CFG, NOW, [], { id: 'x', fire_at: '2026-11-20T07:00:00' }, null);
  const t = texts(list);
  assert.deepEqual(t.slice(0, 4), ['November 2026', '06:30:05', 'Monday, 16 November', 'Alarm Fri 07:00']);
  assert.deepEqual(labels(list).filter((c) => c.y === 175).map((c) => c.text), ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun']);
  for (let day = 1; day <= 30; day++) assert.ok(labels(list).some((c) => c.text === String(day) && c.x >= 90), `day ${day}`);
  assert.ok(!labels(list).some((c) => c.text === '31'));
  assert.deepEqual(labels(list).filter((c) => c.x === 10).map((c) => c.text), ['44', '45', '46', '47', '48', '49']);
});

test('month respects show_seconds, the first weekday, the week number rule and the 12-hour clock', () => {
  assert.equal(texts(monthControls({ ...CFG, show_seconds: false }, NOW, [], null, null))[1], '06:30');
  assert.equal(texts(monthControls({ ...CFG, show_seconds: false, time_format: '12h' }, NOW, [], null, null))[1], '6:30 AM');
  const sunday = monthControls({ ...CFG, first_day: 'sun' }, NOW, [], null, null);
  assert.deepEqual(labels(sunday).filter((c) => c.y === 175).map((c) => c.text), ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat']);
  assert.equal(labels(sunday).filter((c) => c.x === 10).length, 0);               // week numbers only for Monday-first
  assert.equal(labels(monthControls({ ...CFG, week_numbers: false }, NOW, [], null, null)).filter((c) => c.x === 10).length, 0);
});

test('month draws at most three sample pills per day with the feeds colours, and "+N" for the rest', () => {
  const list = monthControls(CFG, NOW, [], null, null);
  const pillTexts = labels(list).filter((c) => c.text === 'Sample');
  assert.ok(pillTexts.length > 0);
  const byDay = {};
  for (const c of pillTexts) (byDay[`${c.x}:${Math.floor((c.y - 230) / 136)}`] = byDay[`${c.x}:${Math.floor((c.y - 230) / 136)}`] || []).push(c);
  assert.ok(Object.values(byDay).every((pills) => pills.length <= MAX_PILLS));
  assert.deepEqual(labels(list).filter((c) => /^\+\d+$/.test(c.text)).map((c) => c.text), ['+2']);      // today has five samples
  const colors = new Set(rects(list, '#4FC3F7').concat(rects(list, '#81C784')).map((r) => r.color));
  assert.equal(colors.size, 2);
  assert.equal(rects(list, '#F06292').length, 0);                                    // a disabled feed draws nothing
  for (const pillText of pillTexts) assert.ok(['#000000', '#FFFFFF'].includes(pillText.color));
});

test('pill text uses the same black-or-white rule as the colour helper', () => {
  const list = dayControls({ ...CFG, feeds: [{ color: '#1A237E', enabled: true }] }, NOW, null, null);
  const allDay = labels(list).find((c) => c.text === 'Sample all-day event');
  assert.equal(allDay.color, pillTextColor('#1A237E'));
  assert.equal(allDay.color, '#FFFFFF');
});

test('month marks alarm days in amber only when asked, and never colours a feed amber', () => {
  const alarms = [{ enabled: true, days: [], one_shot_date: '2026-11-20' }];
  const marked = monthControls(CFG, NOW, alarms, null, null);
  assert.deepEqual(rects(marked, '#FFB000').map((r) => [r.x, r.y]), [[90 + 249 * 4 + 84, 230 + 136 * 3 + 17]]);
  assert.equal(rects(monthControls({ ...CFG, mark_alarm_days: false }, NOW, alarms, null, null), '#FFB000').length, 0);
});

test('month without feeds draws no sample pills; with no events at all there is still a grid', () => {
  const list = monthControls({ ...CFG, feeds: [] }, NOW, [], null, null);
  assert.equal(labels(list).filter((c) => c.text === 'Sample').length, 0);
  assert.ok(labels(list).some((c) => c.text === '16'));
});

test('sampleMonthEvents stays inside the month and gives today more than the limit', () => {
  const events = sampleMonthEvents(sampleFeeds(CFG), 2026, 11, 16, 30);
  assert.ok(Object.keys(events).every((day) => day >= 1 && day <= 30));
  assert.ok(events[16].length > MAX_PILLS);
  assert.deepEqual(sampleMonthEvents([], 2026, 11, 16, 30), {});
});

test('day: header, all-day pills, twelve hour labels from one hour before now, and a now line', () => {
  const list = dayControls(CFG, NOW, null, '2026-11-16T07:00:00');
  assert.deepEqual(texts(list).slice(0, 3), ['Monday, 16 November', '06:30:05', 'Snoozed until 07:00']);
  assert.equal(labels(list).filter((c) => c.text === 'Sample all-day event').length, 2);
  const hours = labels(list).filter((c) => /^\d\d:00$/.test(c.text)).map((c) => c.text);
  assert.deepEqual(hours, ['06:00', '07:00', '08:00', '09:00', '10:00', '11:00', '12:00', '13:00', '14:00', '15:00', '16:00', '17:00']);
  assert.equal(rects(list, '#FF5252').length, 2);                                    // the line and its dot
  const line = rects(list, '#FF5252').find((r) => r.h === 3);
  assert.equal(line.y, 240 + 65 - 1);                                                // now is always one hour from the top
});

test('day follows show_seconds and the 12-hour format, and has no samples without feeds', () => {
  assert.equal(texts(dayControls({ ...CFG, show_seconds: false, time_format: '12h' }, NOW, null, null))[1], '6:30 AM');
  assert.ok(texts(dayControls({ ...CFG, time_format: '12h' }, NOW, null, null)).includes('7 AM'));
  const bare = dayControls({ ...CFG, feeds: [] }, NOW, null, null);
  assert.equal(texts(bare).filter((t) => t.startsWith('Sample')).length, 0);
  assert.equal(rects(bare, '#FF5252').length, 2);
});

test('day draws a clear but dimmer line at :30 in the middle of every hour', () => {
  const list = dayControls(CFG, NOW, null, null);
  const lines = (opacity) => list.filter((c) => c.kind === 'rect' && c.color === '#FFFFFF' && c.opacity === opacity);
  const full = lines(GRID.hourLine);
  const half = lines(GRID.halfLine);
  assert.equal(full.length, 12);
  assert.equal(half.length, 12);
  assert.ok(GRID.halfLine < GRID.hourLine && GRID.halfLine > 0);
  full.forEach((line, i) => assert.ok(Math.abs(half[i].y - line.y - 32.5) < 1e-6, 'each fainter line is half an hour (32.5 px) below an hour line'));
});

test('day labels every half hour, dimmer than the hour labels, centred on the :30 lines', () => {
  const list = dayControls(CFG, NOW, null, null);                                                   // 06:30:05 now: the top is 05:30:05
  const halves = labels(list).filter((c) => /^\d\d:30$/.test(c.text));
  assert.deepEqual(halves.map((c) => c.text), ['06:30', '07:30', '08:30', '09:30', '10:30', '11:30', '12:30', '13:30', '14:30', '15:30', '16:30', '17:30']);
  const hour = labels(list).find((c) => c.text === '07:00');
  assert.equal(hour.opacity, GRID.hourLabel);
  assert.ok(halves.every((c) => c.opacity === GRID.halfLabel && c.opacity < hour.opacity));
  const lines = list.filter((c) => c.kind === 'rect' && c.color === '#FFFFFF' && c.opacity === GRID.halfLine);
  halves.forEach((c) => assert.ok(lines.some((line) => Math.abs(line.y - (c.y + c.h / 2)) < 1e-6)));
  const all = labels(list).filter((c) => /^\d\d:\d0$/.test(c.text)).sort((a, b) => a.y - b.y);
  for (let i = 1; i < all.length; i++) assert.ok(all[i].y + all[i].h / 2 - all[i - 1].y - all[i - 1].h / 2 >= 28, 'label centres are at least 28 px apart');
});

test('day half-hour labels follow the 12-hour format and the label before the first full hour', () => {
  const list = dayControls({ ...CFG, time_format: '12h' }, { ...NOW, minute: 15 }, null, null);       // top 05:15:05, first hour 06:00 at 0.75
  const t = texts(list);
  assert.ok(t.includes('5:30 AM') && t.includes('6:30 AM') && t.includes('11:30 AM') && t.includes('12:30 PM'));
  const late = dayControls({ ...CFG, time_format: '12h' }, { ...NOW, hour: 23, minute: 45 }, null, null);
  assert.ok(texts(late).includes('11:30 PM') && texts(late).includes('12:30 AM'));
});

test('halfHourOffsets: between the hour lines, plus one before the first when there is room, never past the end', () => {
  assert.deepEqual(halfHourOffsets([{ hour: 7, offset: 0.25 }, { hour: 8, offset: 1.25 }]), [0.75, 1.75]);
  assert.deepEqual(halfHourOffsets([{ hour: 7, offset: 0.75 }, { hour: 8, offset: 1.75 }]), [0.25, 1.25, 2.25]);
  assert.deepEqual(halfHourOffsets([{ hour: 7, offset: 11.75 }]), [11.25]);
  assert.deepEqual(halfHourOffsets([]), []);
});

test('timelineHours starts at the first full hour after now minus one hour and wraps past midnight', () => {
  assert.deepEqual(timelineHours({ hour: 6, minute: 30, second: 0 }).slice(0, 2), [{ hour: 6, offset: 0.5 }, { hour: 7, offset: 1.5 }]);
  assert.equal(timelineHours({ hour: 6, minute: 30, second: 0 }).length, 12);
  const late = timelineHours({ hour: 23, minute: 0, second: 0 });
  assert.deepEqual(late.slice(0, 3).map((h) => h.hour), [22, 23, 0]);
  assert.equal(timelineHours({ hour: 0, minute: 15, second: 0 })[0].hour, 0);
});

test('layoutColumns puts overlapping events side by side and leaves the others alone', () => {
  assert.deepEqual(layoutColumns(SAMPLE_TIMED).map((c) => [c.column, c.columns]), [[0, 1], [0, 1], [0, 2], [1, 2], [0, 1]]);
  assert.deepEqual(layoutColumns([{ from: 0, hours: 3 }, { from: 1, hours: 1 }, { from: 1.5, hours: 1 }]).map((c) => c.column), [0, 1, 2]);
  assert.deepEqual(layoutColumns([]), []);
});

test('every control has finite geometry inside the stage', () => {
  for (const view of ['month', 'week', 'day']) {
    for (const c of calendarViewControls({ ...CFG, view }, NOW, [], null, null)) {
      for (const key of ['x', 'y', 'w', 'h']) assert.ok(Number.isFinite(c[key]), `${view} ${c.text} ${key}`);
      assert.ok(c.x >= 0 && c.y >= 0 && c.x + c.w <= 1920 && c.y + c.h <= 1080, `${view} ${c.kind} ${c.text} ${c.x},${c.y},${c.w},${c.h}`);
    }
  }
});
