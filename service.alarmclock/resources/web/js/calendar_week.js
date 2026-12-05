// Pure layout of the Week view in the Display preview, in 1920x1080 stage pixels (controls as in calendar_preview.js).
// A sketch of the TV: a header (date range, "Week N", clock, next alarm), seven day columns starting on `first_day`
// with today highlighted, an all-day row, and a time grid whose range is fitted to the SAMPLE events. No DOM.
import { nextAlarmText, firesOn, isoWeek, WEEKDAY_SHORT, MONTH_LONG } from './preview.js';
import {
  FIRST_DAYS, alpha, WHITE, NOW_LINE, ALARM, label, rect, pill, sampleFeeds, clockText, layoutColumns, hourLabel, halfHourLabel,
  halfLabelsFit, gridLine, gridLabel, sampleStamp, GRID,
} from './calendar_draw.js';

const DAY_MS = 86400000;
export const WEEK = Object.freeze({
  left: 80, right: 1840, gridLeft: 200, headTop: 150, headH: 46, allDayTop: 202, allDayH: 36, gridTop: 252, gridBottom: 1050,
});
export const RANGE = Object.freeze({ minHours: 8, defaultStart: 8, defaultEnd: 18, step: 0.5 });
export const MAX_SIDE_BY_SIDE = 2;
const COL_W = Math.floor((WEEK.right - WEEK.gridLeft) / 7);

/** The 7 dates of the week that holds `now`, starting on `firstDay`: [{year, month, day, weekday (0 = Monday), today}]. */
export function weekDates(now, firstDay) {
  const shift = { mon: 0, sun: 1, sat: 2 }[FIRST_DAYS.includes(firstDay) ? firstDay : 'mon'];
  const today = Date.UTC(now.year, now.month - 1, now.day);
  const back = (((new Date(today).getUTCDay() + 6) % 7) + shift) % 7;
  return Array.from({ length: 7 }, (_, i) => {
    const date = new Date(today + (i - back) * DAY_MS);
    return {
      year: date.getUTCFullYear(), month: date.getUTCMonth() + 1, day: date.getUTCDate(),
      weekday: (date.getUTCDay() + 6) % 7, today: i === back,
    };
  });
}

/** "23 – 29 November", or "30 November – 6 December" when the week spans two months. */
export function rangeText(dates) {
  const first = dates[0];
  const last = dates[dates.length - 1];
  if (first.month === last.month) return `${first.day} – ${last.day} ${MONTH_LONG[last.month - 1]}`;
  return `${first.day} ${MONTH_LONG[first.month - 1]} – ${last.day} ${MONTH_LONG[last.month - 1]}`;
}

/** ISO week number of the week, or null (the TV shows it only when the week starts on Monday and numbers are on). */
export function weekLabel(dates, cfg) {
  if (!cfg.week_numbers || cfg.first_day !== 'mon') return null;
  return `Week ${isoWeek(new Date(Date.UTC(dates[0].year, dates[0].month - 1, dates[0].day)))}`;
}

/**
 * The hours the grid shows: [start, end] fitted to `events` ({from, hours} in hours of the day), rounded outwards to 30
 * minutes, at least 8 hours, at most 24, and 08:00 to 18:00 when there are none.
 */
export function weekRange(events) {
  const list = Array.isArray(events) ? events.filter((e) => e && e.hours > 0) : [];
  if (!list.length) return { start: RANGE.defaultStart, end: RANGE.defaultEnd };
  let start = Math.max(0, Math.floor(Math.min(...list.map((e) => e.from)) / RANGE.step) * RANGE.step);
  let end = Math.min(24, Math.ceil(Math.max(...list.map((e) => e.from + e.hours)) / RANGE.step) * RANGE.step);
  if (end - start < RANGE.minHours) {
    const middle = (start + end) / 2;
    start = Math.min(24 - RANGE.minHours, Math.max(0, Math.round((middle - RANGE.minHours / 2) / RANGE.step) * RANGE.step));
    end = start + RANGE.minHours;
  }
  return { start, end };
}

// Sample events, relative to "now rounded down to 30 minutes" so that the preview always has something around the now
// line: {col: column in the week (null = today's), from: hours after the anchor, hours, feed: index into the feeds}.
const SAMPLE_PATTERN = Object.freeze([
  { col: 0, from: -1, hours: 1.5, feed: 0 }, { col: 1, from: 0.5, hours: 1.5, feed: 1 }, { col: 1, from: 1, hours: 1, feed: 0 },
  { col: 2, from: -0.5, hours: 2, feed: 1 }, { col: 3, from: 1, hours: 1, feed: 0 }, { col: 3, from: 1.5, hours: 1.5, feed: 1 },
  { col: 4, from: -1, hours: 1, feed: 0 }, { col: 4, from: 2, hours: 2, feed: 1 }, { col: 5, from: 0, hours: 3, feed: 0 },
  { col: 6, from: 1, hours: 1, feed: 1 }, { col: 6, from: 4, hours: 1.5, feed: 0 },
  { col: null, from: -1, hours: 1.5, feed: 0 }, { col: null, from: 0, hours: 1, feed: 1 }, { col: null, from: 0.5, hours: 1.5, feed: 0 },
  { col: null, from: 0.5, hours: 1, feed: 1 }, { col: null, from: 3, hours: 1, feed: 1 },
]);

/** Sample events as {col, from, hours, feed} in hours of the day (clipped to 0 to 24; those outside are dropped). */
export function sampleWeekEvents(now, todayCol, feedCount) {
  if (!feedCount) return [];
  const anchor = Math.floor((now.hour + now.minute / 60) / RANGE.step) * RANGE.step;
  const out = [];
  for (const e of SAMPLE_PATTERN) {
    const from = Math.max(0, anchor + e.from);
    const end = Math.min(24, anchor + e.from + e.hours);
    if (end > from) out.push({ col: e.col === null ? todayCol : e.col, from, hours: end - from, feed: e.feed % feedCount });
  }
  return out;
}

// Sample all-day events per day: one pill, and three on today (so the row shows "+2").
const allDayCount = (today) => (today ? 3 : 1);

function header(cfg, now, dates, nextAlarm, snoozeUntilIso) {
  const list = [
    label(80, 24, 780, 70, rangeText(dates), 48, 'left'),
    label(880, 30, 540, 90, clockText(now, cfg.time_format, cfg.show_seconds !== false), 60, 'center'),
    label(1430, 30, 410, 90, nextAlarmText(nextAlarm, snoozeUntilIso), 34, 'right', alpha('CC')),
  ];
  const week = weekLabel(dates, cfg);
  if (week) list.push(label(80, 90, 400, 44, week, 30, 'left', alpha('CC')));
  return list;
}

function fires(alarms, date) {
  return Array.isArray(alarms) && alarms.some((a) => a && typeof a === 'object' && (!('enabled' in a) || a.enabled) && firesOn(a, date.year, date.month, date.day));
}

function columns(cfg, dates, alarms) {
  const list = [];
  const marked = cfg.mark_alarm_days;
  dates.forEach((date, col) => {
    const x = WEEK.gridLeft + col * COL_W;
    if (date.today) list.push(rect(x + 2, WEEK.headTop, COL_W - 4, WEEK.gridBottom - WEEK.headTop, WHITE, alpha('28'), 6));
    list.push(label(x, WEEK.headTop, COL_W, WEEK.headH, `${WEEKDAY_SHORT[date.weekday]} ${date.day}`, 30, 'center', date.today ? 1 : alpha('CC')));
    if (marked && fires(alarms, date)) list.push(rect(x + COL_W - 26, WEEK.headTop + 16, 14, 14, ALARM, 1, 7));
    if (col > 0) list.push(rect(x, WEEK.headTop, 2, WEEK.gridBottom - WEEK.headTop, WHITE, alpha('14')));
  });
  return list;
}

function allDayRow(feeds, dates, dim) {
  const list = [label(WEEK.left, WEEK.allDayTop, WEEK.gridLeft - WEEK.left - 10, WEEK.allDayH, 'all-day', 22, 'right', alpha('99'))];
  if (!feeds.length) return list;
  dates.forEach((date, col) => {
    const x = WEEK.gridLeft + col * COL_W;
    const count = allDayCount(date.today);
    const more = count - 1;
    list.push(...pill(x + 4, WEEK.allDayTop, COL_W - 8 - (more ? 50 : 0), WEEK.allDayH, feeds[col % feeds.length].color, 'All-day', 20, dim));
    if (more) list.push(label(x + COL_W - 56, WEEK.allDayTop, 50, WEEK.allDayH, `+${more}`, 22, 'right', alpha('CC')));
  });
  return list;
}

export function timeGrid(cfg, range, y) {
  const list = [];
  const hourH = (WEEK.gridBottom - WEEK.gridTop) / (range.end - range.start);
  const every = Math.max(1, Math.ceil(40 / hourH));
  const width = WEEK.right - WEEK.gridLeft;
  const labelW = WEEK.gridLeft - WEEK.left - 10;
  const halfLabels = every === 1 && halfLabelsFit(GRID.tvGridH / ((range.end - range.start) * 60));
  for (let t = range.start; t <= range.end; t += RANGE.step) {
    const whole = Number.isInteger(t);
    list.push(gridLine(WEEK.gridLeft, y(t), width, !whole));
    if (whole && t % every === 0) list.push(gridLabel(WEEK.left, y(t), labelW, hourLabel(t % 24, cfg.time_format), 22, false));
    if (!whole && halfLabels) list.push(gridLabel(WEEK.left, y(t), labelW, halfHourLabel(Math.floor(t) % 24, cfg.time_format), 22, true));
  }
  return list;
}

function timedEvents(feeds, events, y, hourH, dim) {
  const list = [];
  const byCol = new Map();
  events.forEach((e) => byCol.set(e.col, [...(byCol.get(e.col) || []), e]));
  for (const [col, day] of byCol) {
    const x = WEEK.gridLeft + col * COL_W;
    const layout = layoutColumns(day);
    let hidden = 0;
    let hiddenY = 0;
    day.forEach((e, i) => {
      const { column, columns: wide } = layout[i];
      if (column >= MAX_SIDE_BY_SIDE) {
        if (!hidden) hiddenY = y(e.from);
        hidden += 1;
        return;
      }
      const across = Math.min(wide, MAX_SIDE_BY_SIDE);
      const w = Math.floor((COL_W - 8 - 4 * (across - 1)) / across);
      list.push(...pill(x + 4 + column * (w + 4), y(e.from) + 1, w, Math.max(24, e.hours * hourH - 3), feeds[e.feed].color, 'Sample', 20, dim));
    });
    if (hidden) {
      list.push(rect(x + COL_W - 52, hiddenY + 2, 46, 28, '#000000', alpha('B0'), 6));
      list.push(label(x + COL_W - 52, hiddenY + 2, 46, 28, `+${hidden}`, 22, 'center'));
    }
  }
  return list;
}

export function weekControls(cfg, now, alarms, nextAlarm, snoozeUntilIso, dim = 0) {
  const dates = weekDates(now, cfg.first_day);
  const todayCol = dates.findIndex((d) => d.today);
  const feeds = sampleFeeds(cfg);
  const events = sampleWeekEvents(now, todayCol, feeds.length);
  const range = weekRange(events);
  const hourH = (WEEK.gridBottom - WEEK.gridTop) / (range.end - range.start);
  const y = (hours) => WEEK.gridTop + (hours - range.start) * hourH;
  const list = [
    ...header(cfg, now, dates, nextAlarm, snoozeUntilIso),
    ...columns(cfg, dates, alarms),
    ...allDayRow(feeds, dates, dim),
    ...timeGrid(cfg, range, y),
    ...timedEvents(feeds, events, y, hourH, dim),
  ];
  const nowH = now.hour + now.minute / 60 + (now.second || 0) / 3600;
  if (nowH >= range.start && nowH <= range.end) {
    const x = WEEK.gridLeft + todayCol * COL_W;
    list.push(rect(x, y(nowH) - 1, COL_W, 3, NOW_LINE, 1, 0));
    list.push(rect(x - 6, y(nowH) - 7, 14, 14, NOW_LINE, 1, 7));
  }
  list.push(...sampleStamp(cfg));
  return list;
}
