// Pure layout of the calendar mode in the Display preview: the Month view and the Day view, in 1920x1080 stage pixels
// (the same controls {kind: label|rect, x, y, w, h, ...} the other preview modes use, see preview.js).
// It is a sketch of the TV, not a copy: the preview has no real events, so it draws clearly marked SAMPLE events in the
// colours of the enabled feeds (the caption under the preview says so). No DOM, no network.
import {
  monthGrid, weekdayOrder, weekNumbers, alarmDays, formatLongDate, formatMonthTitle, nextAlarmText, WEEKDAY_SHORT,
} from './preview.js';
import { normColor, pillTextColor, PALETTE } from './calendar_model.js';

export const SAMPLE_CAPTION = 'The coloured events in the preview are samples: the TV shows the real events of your calendars.';

const FIRST_DAYS = ['mon', 'sun', 'sat'];
const pad2 = (value) => String(value).padStart(2, '0');
const alpha = (hex) => Math.round((parseInt(hex, 16) / 255) * 100) / 100;

const WHITE = '#FFFFFF';
const NOW_LINE = '#FF5252';
const ALARM = '#FFB000';

const label = (x, y, w, h, text, size, align, opacity = 1, color = WHITE) => ({ kind: 'label', x, y, w, h, text, size, color, align, opacity });
const rect = (x, y, w, h, color, opacity = 1, radius = 0) => ({ kind: 'rect', x, y, w, h, color, opacity, radius });

/** The feeds that would show events: enabled ones with a usable colour, as [{color}] (at most 8, as saved). */
export function sampleFeeds(cfg) {
  const feeds = cfg && Array.isArray(cfg.feeds) ? cfg.feeds : [];
  return feeds
    .filter((feed) => feed && typeof feed === 'object' && feed.enabled !== false)
    .map((feed, index) => ({ color: normColor(feed.color) || PALETTE[index % PALETTE.length] }));
}

/** True when the preview draws sample events for this calendar section (it has an enabled feed). */
export const hasSamples = (cfg) => sampleFeeds(cfg).length > 0;

/** "06:30:05", "6:30 AM": the clock text, with seconds when asked. */
export function clockText(now, timeFormat, showSeconds) {
  const seconds = showSeconds ? `:${pad2(now.second || 0)}` : '';
  if (timeFormat === '12h') return `${now.hour % 12 || 12}:${pad2(now.minute)}${seconds} ${now.hour < 12 ? 'AM' : 'PM'}`;
  return `${pad2(now.hour)}:${pad2(now.minute)}${seconds}`;
}

function pill(x, y, w, h, color, text, size) {
  const textColor = pillTextColor(color);
  return [rect(x, y, w, h, color, 1, Math.min(8, h / 2)), label(x + 10, y, w - 20, h, text, size, 'left', 1, textColor)];
}

// --- month --------------------------------------------------------------------------------------------------

const MONTH = Object.freeze({
  left: 90, cellW: 249, top: 230, cellH: 136, headerTop: 175, headerH: 46,
  pillTop: 46, pillH: 26, pillPitch: 29, pillInset: 8,
});
export const MAX_PILLS = 3;

/**
 * Sample events per day of the month: {day: [colour, ...]}. Each enabled feed gets a few days of its own, and today gets
 * enough events to show the "+N" overflow (more than MAX_PILLS).
 */
export function sampleMonthEvents(feeds, year, month, today, daysInMonth) {
  const byDay = {};
  if (!feeds.length) return byDay;
  const add = (day, color) => {
    if (day >= 1 && day <= daysInMonth) (byDay[day] = byDay[day] || []).push(color);
  };
  feeds.forEach((feed, index) => {
    for (let day = 1 + index; day <= daysInMonth; day += 4 + (index % 3)) add(day, feed.color);
  });
  for (let i = 0; i < MAX_PILLS + 2; i++) add(today, feeds[i % feeds.length].color);
  return byDay;
}

function monthHeader(cfg, now, nextAlarm, snoozeUntilIso) {
  return [
    label(80, 50, 520, 90, formatMonthTitle(now.year, now.month), 60, 'left'),
    label(620, 50, 460, 90, clockText(now, cfg.time_format, cfg.show_seconds !== false), 60, 'center'),
    label(1090, 50, 400, 90, formatLongDate(now.year, now.month, now.day), 34, 'center', alpha('CC')),
    label(1500, 50, 340, 90, nextAlarmText(nextAlarm, snoozeUntilIso), 34, 'right', alpha('CC')),
  ];
}

export function monthControls(cfg, now, alarms, nextAlarm, snoozeUntilIso) {
  const firstDay = FIRST_DAYS.includes(cfg.first_day) ? cfg.first_day : 'mon';
  const cells = monthGrid(now.year, now.month, firstDay);
  const daysInMonth = Math.max(...cells.filter((c) => c !== null));
  const feeds = sampleFeeds(cfg);
  const events = sampleMonthEvents(feeds, now.year, now.month, now.day, daysInMonth);
  const cellX = (col) => MONTH.left + MONTH.cellW * col;
  const cellY = (row) => MONTH.top + MONTH.cellH * row;
  const list = monthHeader(cfg, now, nextAlarm, snoozeUntilIso);
  weekdayOrder(firstDay).forEach((weekday, col) => {
    list.push(label(cellX(col), MONTH.headerTop, MONTH.cellW, MONTH.headerH, WEEKDAY_SHORT[weekday], 30, 'center', alpha('CC')));
  });
  if (cfg.week_numbers && firstDay === 'mon') {
    const weeks = weekNumbers(now.year, now.month);
    for (let row = 0; row < 6; row++) {
      if (cells.slice(row * 7, row * 7 + 7).some((c) => c !== null)) list.push(label(10, cellY(row) + 8, 74, 40, String(weeks[row]), 26, 'right', alpha('88')));
    }
  }
  const marked = cfg.mark_alarm_days ? alarmDays(alarms, now.year, now.month) : new Set();
  cells.forEach((value, index) => {
    if (value === null) return;
    const x = cellX(index % 7);
    const y = cellY(Math.floor(index / 7));
    list.push(rect(x + 3, y + 2, MONTH.cellW - 6, MONTH.cellH - 6, WHITE, value === now.day ? alpha('40') : alpha('12'), 6));
    list.push(label(x + 12, y + 4, 70, 40, String(value), 32, 'left'));
    if (marked.has(value)) list.push(rect(x + 84, y + 17, 14, 14, ALARM, 1, 7));
    const colors = events[value] || [];
    colors.slice(0, MAX_PILLS).forEach((color, slot) => {
      list.push(...pill(x + MONTH.pillInset, y + MONTH.pillTop + slot * MONTH.pillPitch, MONTH.cellW - 2 * MONTH.pillInset, MONTH.pillH, color, 'Sample', 20));
    });
    if (colors.length > MAX_PILLS) list.push(label(x + MONTH.cellW - 96, y + 4, 84, 40, `+${colors.length - MAX_PILLS}`, 26, 'right', alpha('CC')));
  });
  return list;
}

// --- day ----------------------------------------------------------------------------------------------------

const DAY = Object.freeze({ left: 80, right: 1840, allDayTop: 170, allDayH: 44, timeTop: 240, hourH: 65, hours: 12, labelW: 130, gridLeft: 230, lead: 1 });
export const SAMPLE_TIMED = Object.freeze([
  { from: -0.5, hours: 1.25 }, { from: 1.5, hours: 1 }, { from: 3, hours: 1.5 }, { from: 3.5, hours: 1 }, { from: 6, hours: 2 },
]);

/**
 * Side-by-side columns for events that overlap in time: [{column, columns}] in the order given (greedy, first free column;
 * `columns` is the widest overlap group the event belongs to).
 */
export function layoutColumns(events) {
  const placed = events.map((event, index) => ({ index, start: event.from, end: event.from + event.hours, column: 0, columns: 1 }));
  const order = [...placed].sort((a, b) => a.start - b.start || a.end - b.end);
  const groupEnds = [];
  let group = [];
  let groupEnd = -Infinity;
  const closeGroup = () => {
    const width = Math.max(1, ...group.map((p) => p.column + 1));
    for (const p of group) p.columns = width;
    group = [];
    groupEnds.length = 0;
  };
  for (const p of order) {
    if (group.length && p.start >= groupEnd) closeGroup();
    let column = 0;
    while (groupEnds[column] !== undefined && groupEnds[column] > p.start) column += 1;
    p.column = column;
    groupEnds[column] = p.end;
    groupEnd = group.length ? Math.max(groupEnd, p.end) : p.end;
    group.push(p);
  }
  closeGroup();
  return placed.map(({ column, columns }) => ({ column, columns }));
}

/** The hour labels of the 12-hour timeline: [{hour, offset}] with `offset` in hours from the top (start = now - 1 h). */
export function timelineHours(now) {
  const nowH = now.hour + now.minute / 60 + (now.second || 0) / 3600;
  const start = nowH - DAY.lead;
  const out = [];
  for (let hour = Math.ceil(start); hour < start + DAY.hours; hour++) out.push({ hour: ((hour % 24) + 24) % 24, offset: hour - start });
  return out;
}

function hourLabel(hour, timeFormat) {
  if (timeFormat === '12h') return `${hour % 12 || 12} ${hour < 12 ? 'AM' : 'PM'}`;
  return `${pad2(hour)}:00`;
}

export function dayControls(cfg, now, nextAlarm, snoozeUntilIso) {
  const feeds = sampleFeeds(cfg);
  const list = [
    label(80, 40, 800, 100, formatLongDate(now.year, now.month, now.day), 52, 'left'),
    label(880, 40, 540, 100, clockText(now, cfg.time_format, cfg.show_seconds !== false), 60, 'center'),
    label(1430, 40, 410, 100, nextAlarmText(nextAlarm, snoozeUntilIso), 34, 'right', alpha('CC')),
  ];
  const width = DAY.right - DAY.left;
  const allDay = feeds.slice(0, 3);
  const slot = allDay.length ? Math.floor((width - 16 * (allDay.length - 1)) / allDay.length) : 0;
  allDay.forEach((feed, i) => list.push(...pill(DAY.left + i * (slot + 16), DAY.allDayTop, slot, DAY.allDayH, feed.color, 'Sample all-day event', 26)));

  const y = (offset) => DAY.timeTop + offset * DAY.hourH;
  for (const { hour, offset } of timelineHours(now)) {
    list.push(label(DAY.left, y(offset) - 20, DAY.labelW, 40, hourLabel(hour, cfg.time_format), 26, 'right', alpha('99')));
    list.push(rect(DAY.gridLeft, y(offset), DAY.right - DAY.gridLeft, 2, WHITE, alpha('30')));
  }
  if (feeds.length) {
    const layout = layoutColumns(SAMPLE_TIMED);
    const gridW = DAY.right - DAY.gridLeft - 10;
    SAMPLE_TIMED.forEach((event, i) => {
      const top = Math.max(0, event.from + DAY.lead);
      const end = Math.min(DAY.hours, event.from + DAY.lead + event.hours);
      if (end <= top) return;
      const { column, columns } = layout[i];
      const colW = Math.floor((gridW - 8 * (columns - 1)) / columns);
      const feed = feeds[i % feeds.length];
      list.push(...pill(DAY.gridLeft + 6 + column * (colW + 8), y(top) + 3, colW, Math.max(30, (end - top) * DAY.hourH - 6), feed.color, 'Sample event', 28));
    });
  }
  const nowY = y(DAY.lead);
  list.push(rect(DAY.gridLeft - 8, nowY - 1, DAY.right - DAY.gridLeft + 8, 3, NOW_LINE, 1, 0));
  list.push(rect(DAY.gridLeft - 14, nowY - 7, 14, 14, NOW_LINE, 1, 7));
  return list;
}

/** The controls of the calendar mode for the section's `view` ("day" is the default, as on the server). */
export function calendarViewControls(section, now, alarms, nextAlarm, snoozeUntilIso) {
  const cfg = section && typeof section === 'object' ? section : {};
  return cfg.view === 'month'
    ? monthControls(cfg, now, alarms, nextAlarm, snoozeUntilIso)
    : dayControls(cfg, now, nextAlarm, snoozeUntilIso);
}
