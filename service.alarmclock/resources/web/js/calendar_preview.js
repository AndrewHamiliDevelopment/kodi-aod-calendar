// Pure layout of the calendar mode in the Display preview: the Month view and the Day view (the Week view is in
// calendar_week.js), in 1920x1080 stage pixels (the same controls {kind: label|rect, x, y, w, h, ...} the other preview
// modes use, see preview.js). It is a sketch of the TV, not a copy: the preview has no real events, so it draws clearly
// marked SAMPLE events in the colours of the enabled feeds (the caption under the preview says so). No DOM, no network.
import {
  monthGrid, weekdayOrder, weekNumbers, alarmDays, formatLongDate, formatMonthTitle, nextAlarmText, WEEKDAY_SHORT,
} from './preview.js';
import {
  SAMPLE_CAPTION, FIRST_DAYS, alpha, WHITE, NOW_LINE, ALARM, label, rect, pill, sampleFeeds, hasSamples, clockText, layoutColumns, hourLabel, halfHourLabel,
  halfLabelsFit, gridLine, gridLabel, sampleStamp,
} from './calendar_draw.js';
import { weekControls } from './calendar_week.js';

export { SAMPLE_CAPTION, sampleFeeds, hasSamples, clockText, layoutColumns };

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

export function monthControls(cfg, now, alarms, nextAlarm, snoozeUntilIso, dim = 0) {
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
      list.push(...pill(x + MONTH.pillInset, y + MONTH.pillTop + slot * MONTH.pillPitch, MONTH.cellW - 2 * MONTH.pillInset, MONTH.pillH, color, 'Sample', 20, dim));
    });
    if (colors.length > MAX_PILLS) list.push(label(x + MONTH.cellW - 96, y + 4, 84, 40, `+${colors.length - MAX_PILLS}`, 26, 'right', alpha('CC')));
  });
  list.push(...sampleStamp(cfg));
  return list;
}

// --- day ----------------------------------------------------------------------------------------------------

const DAY = Object.freeze({ left: 80, right: 1840, allDayTop: 170, allDayH: 44, timeTop: 240, hourH: 65, hours: 12, labelW: 130, gridLeft: 230, lead: 1 });
export const SAMPLE_TIMED = Object.freeze([
  { from: -0.5, hours: 1.25 }, { from: 1.5, hours: 1 }, { from: 3, hours: 1.5 }, { from: 3.5, hours: 1 }, { from: 6, hours: 2 },
]);

/** The hour labels of the 12-hour timeline: [{hour, offset}] with `offset` in hours from the top (start = now - 1 h). */
export function timelineHours(now) {
  const nowH = now.hour + now.minute / 60 + (now.second || 0) / 3600;
  const start = nowH - DAY.lead;
  const out = [];
  for (let hour = Math.ceil(start); hour < start + DAY.hours; hour++) out.push({ hour: ((hour % 24) + 24) % 24, offset: hour - start });
  return out;
}

/** Offsets (hours from the top) of the fainter lines at :30: the middle of each hour, and before the first full hour. */
export function halfHourOffsets(hours) {
  const out = hours.map((h) => h.offset + 0.5).filter((offset) => offset < DAY.hours);
  if (hours.length && hours[0].offset >= 0.5) out.unshift(hours[0].offset - 0.5);
  return out;
}

export function dayControls(cfg, now, nextAlarm, snoozeUntilIso, dim = 0) {
  const feeds = sampleFeeds(cfg);
  const list = [
    label(80, 40, 800, 100, formatLongDate(now.year, now.month, now.day), 52, 'left'),
    label(880, 40, 540, 100, clockText(now, cfg.time_format, cfg.show_seconds !== false), 60, 'center'),
    label(1430, 40, 410, 100, nextAlarmText(nextAlarm, snoozeUntilIso), 34, 'right', alpha('CC')),
  ];
  const width = DAY.right - DAY.left;
  const allDay = feeds.slice(0, 3);
  const slot = allDay.length ? Math.floor((width - 16 * (allDay.length - 1)) / allDay.length) : 0;
  allDay.forEach((feed, i) => list.push(...pill(DAY.left + i * (slot + 16), DAY.allDayTop, slot, DAY.allDayH, feed.color, 'Sample all-day event', 26, dim)));

  const y = (offset) => DAY.timeTop + offset * DAY.hourH;
  const hours = timelineHours(now);
  const lineW = DAY.right - DAY.gridLeft;
  for (const { hour, offset } of hours) {
    list.push(gridLabel(DAY.left, y(offset), DAY.labelW, hourLabel(hour, cfg.time_format), 26, false));
    list.push(gridLine(DAY.gridLeft, y(offset), lineW, false));
  }
  const startH = now.hour + now.minute / 60 + (now.second || 0) / 3600 - DAY.lead;
  const halfLabels = halfLabelsFit(1);
  for (const offset of halfHourOffsets(hours)) {
    list.push(gridLine(DAY.gridLeft, y(offset), lineW, true));
    if (halfLabels) {
      const hour = ((Math.floor(Math.round((startH + offset) * 2) / 2) % 24) + 24) % 24;
      list.push(gridLabel(DAY.left, y(offset), DAY.labelW, halfHourLabel(hour, cfg.time_format), 26, true));
    }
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
      list.push(...pill(DAY.gridLeft + 6 + column * (colW + 8), y(top) + 3, colW, Math.max(30, (end - top) * DAY.hourH - 6), feed.color, 'Sample event', 28, dim));
    });
  }
  const nowY = y(DAY.lead);
  list.push(rect(DAY.gridLeft - 8, nowY - 1, DAY.right - DAY.gridLeft + 8, 3, NOW_LINE, 1, 0));
  list.push(rect(DAY.gridLeft - 14, nowY - 7, 14, 14, NOW_LINE, 1, 7));
  list.push(...sampleStamp(cfg));
  return list;
}

/** The controls of the calendar mode for the section's `view` ("day" is the default, as on the server). */
export function calendarViewControls(section, now, alarms, nextAlarm, snoozeUntilIso, dim = 0) {
  const cfg = section && typeof section === 'object' ? section : {};
  if (cfg.view === 'month') return monthControls(cfg, now, alarms, nextAlarm, snoozeUntilIso, dim);
  if (cfg.view === 'week') return weekControls(cfg, now, alarms, nextAlarm, snoozeUntilIso, dim);
  return dayControls(cfg, now, nextAlarm, snoozeUntilIso, dim);
}
