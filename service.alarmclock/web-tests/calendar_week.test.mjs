import test from 'node:test';
import assert from 'node:assert/strict';
import {
  weekControls, weekDates, rangeText, weekLabel, weekRange, sampleWeekEvents, timeGrid, WEEK, MAX_SIDE_BY_SIDE,
} from '../resources/web/js/calendar_week.js';
import { GRID } from '../resources/web/js/calendar_draw.js';

// Wednesday 25 November 2026, 06:30:05. Its week is 23 - 29 November (ISO week 48) when it starts on Monday.
const NOW = { year: 2026, month: 11, day: 25, hour: 6, minute: 30, second: 5, ms: 0 };
const FEEDS = [{ color: '#4FC3F7', enabled: true }, { color: '#81C784', enabled: true }, { color: '#F06292', enabled: false }];
const CFG = { first_day: 'mon', week_numbers: true, mark_alarm_days: true, time_format: '24h', show_seconds: true, view: 'week', feeds: FEEDS };
const labels = (list) => list.filter((c) => c.kind === 'label');
const texts = (list) => labels(list).map((c) => c.text);
const rects = (list, color) => list.filter((c) => c.kind === 'rect' && c.color === color);
const COL_W = 234;
const colX = (col) => WEEK.gridLeft + col * COL_W;

test('weekDates: the seven days around today, starting on the chosen weekday', () => {
  const mon = weekDates(NOW, 'mon');
  assert.deepEqual(mon.map((d) => d.day), [23, 24, 25, 26, 27, 28, 29]);
  assert.deepEqual(mon.map((d) => d.weekday), [0, 1, 2, 3, 4, 5, 6]);
  assert.deepEqual(mon.map((d) => d.today), [false, false, true, false, false, false, false]);
  const sun = weekDates(NOW, 'sun');
  assert.deepEqual(sun.map((d) => d.day), [22, 23, 24, 25, 26, 27, 28]);
  assert.deepEqual(sun.map((d) => d.weekday), [6, 0, 1, 2, 3, 4, 5]);
  assert.equal(sun.findIndex((d) => d.today), 3);
  const sat = weekDates(NOW, 'sat');
  assert.deepEqual(sat.map((d) => d.day), [21, 22, 23, 24, 25, 26, 27]);
  assert.equal(sat.findIndex((d) => d.today), 4);
  assert.deepEqual(weekDates(NOW, 'nonsense').map((d) => d.day), [23, 24, 25, 26, 27, 28, 29]);   // unknown: Monday, like the server default
});

test('weekDates crosses month and year ends, and a Monday or Sunday today sits at the edge', () => {
  const dec = weekDates({ year: 2026, month: 12, day: 31, hour: 1, minute: 0, second: 0 }, 'mon');     // Thursday
  assert.deepEqual(dec.map((d) => [d.year, d.month, d.day]), [[2026, 12, 28], [2026, 12, 29], [2026, 12, 30], [2026, 12, 31], [2027, 1, 1], [2027, 1, 2], [2027, 1, 3]]);
  assert.equal(rangeText(dec), '28 December – 3 January');
  const monday = weekDates({ year: 2026, month: 11, day: 16, hour: 1, minute: 0, second: 0 }, 'mon');
  assert.equal(monday[0].today, true);
  const sunday = weekDates({ year: 2026, month: 11, day: 29, hour: 1, minute: 0, second: 0 }, 'mon');
  assert.equal(sunday[6].today, true);
  assert.equal(weekDates({ year: 2026, month: 11, day: 29, hour: 1, minute: 0, second: 0 }, 'sun')[0].today, true);
});

test('the header: date range, "Week 48" only with week numbers on and Monday first, clock and next alarm', () => {
  const list = weekControls(CFG, NOW, [], { id: 'x', fire_at: '2026-11-26T07:00:00' }, null);
  assert.deepEqual(texts(list).slice(0, 4), ['23 – 29 November', '06:30:05', 'Alarm Thu 07:00', 'Week 48']);
  assert.equal(weekLabel(weekDates(NOW, 'mon'), CFG), 'Week 48');
  assert.equal(weekLabel(weekDates(NOW, 'sun'), { ...CFG, first_day: 'sun' }), null);
  assert.equal(weekLabel(weekDates(NOW, 'mon'), { ...CFG, week_numbers: false }), null);
  assert.ok(!texts(weekControls({ ...CFG, first_day: 'sun' }, NOW, [], null, null)).some((t) => t.startsWith('Week ')));
  assert.ok(!texts(weekControls({ ...CFG, week_numbers: false }, NOW, [], null, null)).some((t) => t.startsWith('Week ')));
  assert.equal(texts(weekControls(CFG, NOW, [], null, '2026-11-25T07:00:00'))[2], 'Snoozed until 07:00');
});

test('the clock respects show_seconds and the 12-hour format', () => {
  assert.equal(texts(weekControls({ ...CFG, show_seconds: false }, NOW, [], null, null))[1], '06:30');
  assert.equal(texts(weekControls({ ...CFG, show_seconds: false, time_format: '12h' }, NOW, [], null, null))[1], '6:30 AM');
  assert.equal(texts(weekControls({ ...CFG, time_format: '12h' }, NOW, [], null, null))[1], '6:30:05 AM');
  assert.ok(texts(weekControls({ ...CFG, time_format: '12h' }, NOW, [], null, null)).includes('8 AM'));
});

test('seven day headings in the order of first_day, today highlighted by a wider backdrop in its own column', () => {
  const heads = (cfg) => labels(weekControls(cfg, NOW, [], null, null)).filter((c) => c.y === WEEK.headTop).map((c) => c.text);
  assert.deepEqual(heads(CFG), ['Mon 23', 'Tue 24', 'Wed 25', 'Thu 26', 'Fri 27', 'Sat 28', 'Sun 29']);
  assert.deepEqual(heads({ ...CFG, first_day: 'sun' }), ['Sun 22', 'Mon 23', 'Tue 24', 'Wed 25', 'Thu 26', 'Fri 27', 'Sat 28']);
  const list = weekControls(CFG, NOW, [], null, null);
  const today = list.filter((c) => c.kind === 'rect' && c.color === '#FFFFFF' && c.h > 800 && c.w > 100);
  assert.equal(today.length, 1);
  assert.ok(today[0].x >= colX(2) && today[0].x + today[0].w <= colX(3));
  const head = labels(list).filter((c) => c.y === WEEK.headTop);
  assert.ok(head.find((c) => c.text === 'Wed 25').opacity > head.find((c) => c.text === 'Tue 24').opacity);
});

test('amber alarm dots appear only on days with an enabled alarm, and only when asked', () => {
  const alarms = [
    { enabled: true, days: [], one_shot_date: '2026-11-27' },          // Friday
    { enabled: true, days: [1], one_shot_date: null },                 // Mondays
    { enabled: false, days: [3], one_shot_date: null },                // a disabled alarm marks nothing
  ];
  const dots = (cfg) => rects(weekControls(cfg, NOW, alarms, null, null), '#FFB000').map((r) => Math.floor((r.x - WEEK.gridLeft) / COL_W));
  assert.deepEqual(dots(CFG), [0, 4]);
  assert.deepEqual(dots({ ...CFG, mark_alarm_days: false }), []);
  assert.deepEqual(rects(weekControls(CFG, NOW, null, null, null), '#FFB000'), []);
  assert.deepEqual(rects(weekControls(CFG, NOW, [null, 5, {}], null, null), '#FFB000'), []);
  assert.equal(rects(weekControls({ ...CFG, feeds: [{ color: '#4FC3F7', enabled: true }] }, NOW, alarms, null, null), '#FFB000').length, 2);
});

test('the all-day row has one pill per day in the feeds colours, and "+N" on today', () => {
  const list = weekControls(CFG, NOW, [], null, null);
  const pills = labels(list).filter((c) => c.text === 'All-day');
  assert.equal(pills.length, 7);
  const bars = list.filter((c) => c.kind === 'rect' && c.y === WEEK.allDayTop);
  assert.deepEqual([...new Set(bars.map((b) => b.color))].sort(), ['#4FC3F7', '#81C784']);       // the disabled feed is not drawn
  assert.deepEqual(labels(list).filter((c) => /^\+\d+$/.test(c.text) && c.y === WEEK.allDayTop).map((c) => [c.text, c.x > colX(2) && c.x < colX(3)]), [['+2', true]]);
  assert.ok(texts(list).includes('all-day'));
});

test('weekRange: fitted to the events, rounded outwards to 30 minutes, at least 8 hours, at most 24, default 08:00-18:00', () => {
  assert.deepEqual(weekRange([]), { start: 8, end: 18 });
  assert.deepEqual(weekRange(null), { start: 8, end: 18 });
  assert.deepEqual(weekRange([{ from: 7.2, hours: 4.9 }, { from: 9, hours: 2 }]), { start: 6, end: 14 });             // 07:00 - 12:30 is too short: widened
  assert.deepEqual(weekRange([{ from: 6, hours: 10 }]), { start: 6, end: 16 });
  assert.deepEqual(weekRange([{ from: 6.2, hours: 10.1 }]), { start: 6, end: 16.5 });
  assert.deepEqual(weekRange([{ from: 0, hours: 24 }]), { start: 0, end: 24 });
  assert.deepEqual(weekRange([{ from: 9, hours: 1 }]), { start: 5.5, end: 13.5 });                     // short: widened to 8 h around the middle
  assert.deepEqual(weekRange([{ from: 0, hours: 1 }]), { start: 0, end: 8 });                       // never before midnight
  assert.deepEqual(weekRange([{ from: 23, hours: 1 }]), { start: 16, end: 24 });                    // never after it
  assert.deepEqual(weekRange([{ from: -3, hours: 40 }]), { start: 0, end: 24 });
  for (const events of [[{ from: 3, hours: 2 }], [{ from: 20.5, hours: 3.5 }], [{ from: 5.1, hours: 0.2 }]]) {
    const { start, end } = weekRange(events);
    assert.ok(end - start >= 8 && end - start <= 24 && start >= 0 && end <= 24, JSON.stringify(events));
    assert.equal(start * 2, Math.round(start * 2));
    assert.equal(end * 2, Math.round(end * 2));
  }
});

test('the grid labels each hour of the fitted range, with hour lines and dimmer but clear half-hour lines', () => {
  const list = weekControls(CFG, NOW, [], null, null);                                              // events around 06:30: 05:00 - 13:00
  assert.deepEqual(texts(list).filter((t) => /^\d\d:00$/.test(t)), ['05:00', '06:00', '07:00', '08:00', '09:00', '10:00', '11:00', '12:00', '13:00']);
  const lines = (opacity) => list.filter((c) => c.kind === 'rect' && c.color === '#FFFFFF' && c.h === 2 && c.w === 1640 && c.opacity === opacity);
  const hour = lines(GRID.hourLine);
  const half = lines(GRID.halfLine);
  assert.equal(hour.length, 9);
  assert.equal(half.length, 8);                                                                     // :30 between the nine hours
  assert.ok(half[0].opacity < hour[0].opacity);
  const step = (hour[1].y - hour[0].y) / 2;
  half.forEach((line, i) => assert.ok(Math.abs(line.y - hour[i].y - step) < 1e-6));
  assert.equal(hour[0].y, WEEK.gridTop);
  assert.ok(Math.abs(hour[8].y - WEEK.gridBottom) < 1e-6);
});

const LINE = (c) => c.kind === 'rect' && c.color === '#FFFFFF' && c.h === 2 && c.w === 1640;
const rangeGrid = (range, cfg = CFG) => {
  const hourH = (WEEK.gridBottom - WEEK.gridTop) / (range.end - range.start);
  return timeGrid(cfg, range, (t) => WEEK.gridTop + (t - range.start) * hourH);
};

test('an 8 to 10 hour range labels every half hour too, dimmer than the hour labels, on the half-hour lines', () => {
  const list = weekControls(CFG, NOW, [], null, null);                                              // 05:00 - 13:00
  const halves = labels(list).filter((c) => /^\d\d:30$/.test(c.text));
  assert.deepEqual(halves.map((c) => c.text), ['05:30', '06:30', '07:30', '08:30', '09:30', '10:30', '11:30', '12:30']);
  const hour = labels(list).find((c) => c.text === '06:00');
  assert.ok(halves[0].opacity === GRID.halfLabel && hour.opacity === GRID.hourLabel && halves[0].opacity < hour.opacity);
  const half = list.filter(LINE).filter((c) => c.opacity === GRID.halfLine);
  halves.forEach((c, i) => assert.ok(Math.abs(c.y + c.h / 2 - half[i].y) < 1e-6, 'the label is centred on its line'));
  const all = labels(list).filter((c) => /^\d\d:\d0$/.test(c.text)).sort((a, b) => a.y - b.y);
  for (let i = 1; i < all.length; i++) assert.ok(all[i].y + all[i].h / 2 - all[i - 1].y - all[i - 1].h / 2 >= 28, 'label centres are at least 28 px apart');
  const ten = rangeGrid({ start: 8, end: 18 });
  assert.equal(ten.filter((c) => c.kind === 'label' && /:30$/.test(c.text)).length, 10);
});

test('the half-hour labels follow the 12-hour format', () => {
  const list = rangeGrid({ start: 8, end: 16 }, { ...CFG, time_format: '12h' });
  const texts12 = texts(list);
  assert.ok(texts12.includes('11 AM') && texts12.includes('11:30 AM') && texts12.includes('12:30 PM') && texts12.includes('1:30 PM'));
});

test('a 24 hour range drops the :30 labels but keeps the :30 lines', () => {
  const list = rangeGrid({ start: 0, end: 24 });                                                   // 33 px per hour: 16 px between :30 labels
  assert.equal(list.filter((c) => c.kind === 'label' && /:30$/.test(c.text)).length, 0);
  assert.equal(list.filter(LINE).filter((c) => c.opacity === GRID.halfLine).length, 24);
  assert.equal(list.filter(LINE).filter((c) => c.opacity === GRID.hourLine).length, 25);
  assert.ok(list.some((c) => c.kind === 'label' && c.text === '02:00'));                           // hour labels thin out as before
});

test('the :30 labels are dropped below 28 px apart and kept from there on', () => {
  const at = (hours) => rangeGrid({ start: 0, end: hours }).filter((c) => c.kind === 'label' && /:30$/.test(c.text)).length;
  assert.equal(at(14), 14);                                                                         // 57 px per hour: 28.5 between :30 labels
  assert.equal(at(15), 0);                                                                          // 53 px per hour: 26.6
});

test('line brightness: hour line brighter than the half-hour line, which is brighter than nothing', () => {
  assert.ok(GRID.hourLine > GRID.halfLine && GRID.halfLine > 0);
  assert.ok(GRID.hourLabel > GRID.halfLabel && GRID.halfLabel > 0);
  const list = weekControls(CFG, NOW, [], null, null).filter(LINE);
  assert.deepEqual([...new Set(list.map((c) => c.opacity))].sort((a, b) => b - a), [GRID.hourLine, GRID.halfLine]);
});

test('without feeds the range is 08:00 - 18:00 with no events, but the lines and now line stay', () => {
  const list = weekControls({ ...CFG, feeds: [] }, { ...NOW, hour: 9, minute: 15 }, [], null, null);
  assert.deepEqual(texts(list).filter((t) => /^\d\d:00$/.test(t)), ['08:00', '09:00', '10:00', '11:00', '12:00', '13:00', '14:00', '15:00', '16:00', '17:00', '18:00']);
  assert.equal(texts(list).filter((t) => t === 'Sample' || t === 'All-day').length, 0);
  assert.equal(rects(list, '#FF5252').length, 2);
  assert.deepEqual(sampleWeekEvents(NOW, 2, 0), []);
});

test('hour labels never touch each other', () => {
  const list = weekControls(CFG, { ...NOW, hour: 12, minute: 0 }, [], null, null);
  const hours = texts(list).filter((t) => /^\d\d:00$/.test(t));
  assert.ok(hours.length >= 4);
  const ys = labels(list).filter((c) => /^\d\d:00$/.test(c.text)).map((c) => c.y).sort((a, b) => a - b);
  for (let i = 1; i < ys.length; i++) assert.ok(ys[i] - ys[i - 1] >= 36, 'labels are at least their height apart');
});

test('the now line is drawn in today\'s column only, at the current time', () => {
  const list = weekControls(CFG, NOW, [], null, null);
  const line = rects(list, '#FF5252').find((r) => r.h === 3);
  assert.equal(rects(list, '#FF5252').length, 2);
  assert.equal(line.x, colX(2));
  assert.equal(line.w, COL_W);
  const hourH = (WEEK.gridBottom - WEEK.gridTop) / 8;                                               // 05:00 - 13:00
  assert.ok(Math.abs(line.y - (WEEK.gridTop + (6 + 30 / 60 + 5 / 3600 - 5) * hourH - 1)) < 1e-6);
  const sunday = weekControls({ ...CFG, first_day: 'sun' }, NOW, [], null, null);
  assert.equal(rects(sunday, '#FF5252').find((r) => r.h === 3).x, colX(3));
});

test('the now line is left out when the time is outside the fitted range', () => {
  const list = weekControls({ ...CFG, feeds: [] }, { ...NOW, hour: 3, minute: 0 }, [], null, null);   // default 08:00 - 18:00
  assert.equal(rects(list, '#FF5252').length, 0);
});

test('sample events: in the enabled feeds colours, at most two side by side, "+N" for the rest', () => {
  const list = weekControls(CFG, NOW, [], null, null);
  const events = list.filter((c) => c.kind === 'rect' && c.y > WEEK.allDayTop + WEEK.allDayH && c.radius > 0 && (c.color === '#4FC3F7' || c.color === '#81C784'));
  assert.ok(events.length >= 10);
  assert.equal(rects(list, '#F06292').length, 0);                                                   // a disabled feed draws nothing
  const byColumn = new Map();
  for (const e of events) {
    const col = Math.floor((e.x - WEEK.gridLeft) / COL_W);
    assert.ok(col >= 0 && col < 7);
    assert.ok(e.x + e.w <= colX(col + 1), 'an event stays inside its column');
    byColumn.set(col, [...(byColumn.get(col) || []), e]);
  }
  for (const [col, list2] of byColumn) {
    for (const a of list2) {
      const overlapping = list2.filter((b) => b.y < a.y + a.h && a.y < b.y + b.h && b.x < a.x + a.w && a.x < b.x + b.w);
      assert.ok(overlapping.length <= MAX_SIDE_BY_SIDE, `column ${col}: pills never cover each other`);
    }
  }
  const more = labels(list).filter((c) => /^\+\d+$/.test(c.text) && c.y > WEEK.gridTop);
  assert.equal(more.length, 1);                                                                     // only today has three overlapping events
  assert.equal(more[0].text, '+2');
  assert.ok(more[0].x >= colX(2) && more[0].x < colX(3));
});

test('sampleWeekEvents: clipped to the day, kept on the enabled feeds, with today overlapping three-fold', () => {
  const events = sampleWeekEvents(NOW, 2, 2);
  assert.ok(events.length > 10);
  assert.ok(events.every((e) => e.from >= 0 && e.from + e.hours <= 24 && e.hours > 0 && e.feed >= 0 && e.feed < 2 && e.col >= 0 && e.col <= 6));
  assert.equal(events.filter((e) => e.col === 2).length, 6);
  const late = sampleWeekEvents({ ...NOW, hour: 23, minute: 40 }, 2, 2);
  assert.ok(late.every((e) => e.from + e.hours <= 24));
  assert.ok(late.length < events.length);                                                           // those after midnight are dropped
  const night = sampleWeekEvents({ ...NOW, hour: 0, minute: 10 }, 2, 1);
  assert.ok(night.every((e) => e.from >= 0 && e.feed === 0));
});

test('the pill text colour follows the dimmed fill', () => {
  const cfg = { ...CFG, feeds: [{ color: '#BA68C8', enabled: true }] };
  const pillText = (dim) => [...new Set(labels(weekControls(cfg, NOW, [], null, null, dim)).filter((c) => c.text === 'Sample' || c.text === 'All-day').map((c) => c.color))];
  assert.deepEqual(pillText(0), ['#000000']);
  assert.deepEqual(pillText(), ['#000000']);
  assert.deepEqual(pillText(0.4), ['#FFFFFF']);
});

test('every control is finite and inside the stage, for every first day, hour and with or without feeds', () => {
  for (const first_day of ['mon', 'sun', 'sat']) {
    for (const hour of [0, 3, 6, 12, 18, 23]) {
      for (const feeds of [FEEDS, []]) {
        for (const c of weekControls({ ...CFG, first_day, feeds, time_format: hour % 2 ? '12h' : '24h' }, { ...NOW, hour, minute: 45 }, [], null, null)) {
          const where = `${first_day} ${hour} ${c.kind} ${c.text} ${c.x},${c.y},${c.w},${c.h}`;
          for (const key of ['x', 'y', 'w', 'h']) assert.ok(Number.isFinite(c[key]), where);
          assert.ok(c.x >= 0 && c.y >= 0 && c.x + c.w <= 1920 && c.y + c.h <= 1080, where);
        }
      }
    }
  }
});
