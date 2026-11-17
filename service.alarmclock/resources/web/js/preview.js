// Pure preview maths: no DOM, no network. Everything here mirrors the Python side (aod/modes_analog.py,
// aod/modes_calendar.py, aod/formats.py) and is checked against tests/fixtures/{angles,grids,weeks}.json.
// All geometry is in the 1920x1080 skin space; `scale` turns it into CSS pixels of the preview box.

export const STAGE = Object.freeze({ w: 1920, h: 1080 });

const DAY_MS = 86400000;

// Estuary skin fonts used by the device (formats.font_for_px): the pixel size the browser draws them at.
export const FONT_PX = Object.freeze({ font37: 37, font45: 45, font52_title: 52, font60: 60, font_clock: 70 });

export const WEEKDAY_LONG = ['Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday', 'Sunday'];
export const WEEKDAY_SHORT = WEEKDAY_LONG.map((name) => name.slice(0, 3));
export const MONTH_LONG = ['January', 'February', 'March', 'April', 'May', 'June', 'July', 'August', 'September', 'October', 'November', 'December'];
export const MONTH_SHORT = MONTH_LONG.map((name) => name.slice(0, 3));

export const FACES = Object.freeze(['classic', 'minimal', 'bold']);
export const DEFAULT_FACE = 'classic';

const num = (value, fallback = 0) => (typeof value === 'number' && Number.isFinite(value) ? value : fallback);
const clamp01 = (value) => Math.min(1, Math.max(0, value));
const pad2 = (value) => String(value).padStart(2, '0');
const round2 = (value) => Math.round(value * 100) / 100;
const px = (value) => `${round2(value)}px`;

/** "#abc123" -> "#ABC123"; anything else -> null. */
export function normColor(value) {
  return typeof value === 'string' && /^#[0-9a-fA-F]{6}$/.test(value) ? value.toUpperCase() : null;
}

// --- scaling and CSS --------------------------------------------------------------------------------------

export function scaleFor(boxWidth) {
  return typeof boxWidth === 'number' && Number.isFinite(boxWidth) && boxWidth > 0 ? boxWidth / STAGE.w : 0;
}

export function fontPx(name) {
  return Object.prototype.hasOwnProperty.call(FONT_PX, name) ? FONT_PX[name] : FONT_PX.font37;
}

const MEDIA_PATH = /^\/(?:builtin|api\/media)\/[A-Za-z0-9_\-./]+$/;

/** A same-origin media path as a CSS url(), or null. Server data never reaches CSS any other way. */
export function cssUrl(path) {
  if (typeof path !== 'string' || !MEDIA_PATH.test(path) || path.includes('..') || path.includes('//')) return null;
  return `url("${path}")`;
}

/** The browser URL of a layer / background media id (mirrors api._browser_media), or null when unsafe. */
export function mediaUrl(mediaId) {
  if (typeof mediaId !== 'string') return null;
  if (mediaId.startsWith('builtin:')) {
    const name = mediaId.slice('builtin:'.length);
    if (!name || !/^[A-Za-z0-9_\-./]+$/.test(name) || name.includes('..')) return null;
    if (name.split('/').some((part) => part === '' || part === '.')) return null;
    return `/builtin/${name}.png`;
  }
  return /^[A-Za-z0-9_-]{1,64}$/.test(mediaId) ? `/api/media/${mediaId}` : null;
}

const ALIGN = { left: 'left', center: 'center', right: 'right' };
const FIT_SIZE = { fill: 'cover', fit: 'contain' };

/**
 * CSS (camelCase style properties) for one planned control: {kind: image|label|rect, x, y, w, h, texture, font,
 * color, align, opacity, rotate}. Total: missing or junk fields give harmless defaults and it never throws.
 *
 * Tint: on the device white glyph sprites are tinted with setColorDiffuse. Here the sprite is used as a mask
 * (mask-image) over an element filled with the tint colour, so the colour takes the glyph's shape. The sprite is
 * also the background image, multiplied onto the colour, which paints the same pixels.
 */
export function controlToCss(control, scale) {
  const c = control && typeof control === 'object' ? control : {};
  const s = typeof scale === 'number' && Number.isFinite(scale) && scale > 0 ? scale : 0;
  const css = {
    position: 'absolute',
    left: px(num(c.x) * s),
    top: px(num(c.y) * s),
    width: px(num(c.w) * s),
    height: px(num(c.h) * s),
    opacity: clamp01(num(c.opacity, 1)),
  };
  const kind = c.kind;
  if (kind === 'label') {
    css.fontSize = px(fontPx(c.font) * s);
    css.color = normColor(c.color) || '#FFFFFF';
    css.textAlign = ALIGN[c.align] || 'left';
    css.lineHeight = px(num(c.h) * s);
    css.whiteSpace = 'nowrap';
    css.overflow = 'hidden';
  } else if (kind === 'rect') {
    css.backgroundColor = normColor(c.color) || '#FFFFFF';
  } else if (kind === 'image') {
    const url = cssUrl(c.texture);
    if (url) {
      const size = FIT_SIZE[c.align] || '100% 100%';
      css.backgroundImage = url;
      css.backgroundRepeat = 'no-repeat';
      css.backgroundPosition = 'center';
      css.backgroundSize = size;
      const tint = normColor(c.color);
      if (tint) {
        css.backgroundColor = tint;
        css.backgroundBlendMode = 'multiply';
        css.maskImage = url;
        css.webkitMaskImage = url;
        css.maskSize = size;
        css.webkitMaskSize = size;
        css.maskRepeat = 'no-repeat';
        css.webkitMaskRepeat = 'no-repeat';
        css.maskPosition = 'center';
        css.webkitMaskPosition = 'center';
      }
    }
  }
  if (typeof c.rotate === 'number' && Number.isFinite(c.rotate)) css.transform = `rotate(${round2(c.rotate)}deg)`;
  return css;
}

// --- dates (naive local wall clock; UTC arithmetic keeps DST out of the way) ---------------------------------

function utcDate(year, month, day) {
  const t = new Date(0);
  t.setUTCFullYear(year, month - 1, day);
  return t;
}

function checkMonth(year, month) {
  if (!Number.isInteger(year) || !Number.isInteger(month) || month < 1 || month > 12) {
    throw new RangeError(`bad year or month: ${year}-${month}`);
  }
}

/** 0 = Monday .. 6 = Sunday. */
function weekdayMon0(year, month, day) {
  return (utcDate(year, month, day).getUTCDay() + 6) % 7;
}

function daysInMonth(year, month) {
  return utcDate(year, month + 1, 0).getUTCDate();
}

export function localNaiveIso(date) {
  const d = date instanceof Date ? date : new Date();
  return `${String(d.getFullYear()).padStart(4, '0')}-${pad2(d.getMonth() + 1)}-${pad2(d.getDate())}T${pad2(d.getHours())}:${pad2(d.getMinutes())}:${pad2(d.getSeconds())}`;
}

/** Parses the server's naive local ISO text by hand (no Date, so no zone conversion); null when malformed. */
export function parseNaiveIso(text) {
  if (typeof text !== 'string') return null;
  const m = /^(\d{4})-(\d{2})-(\d{2})[T ](\d{2}):(\d{2})(?::(\d{2}))?(?:\.\d+)?$/.exec(text.trim());
  if (!m) return null;
  const [year, month, day, hour, minute] = m.slice(1, 6).map(Number);
  const second = m[6] === undefined ? 0 : Number(m[6]);
  if (month < 1 || month > 12 || day < 1 || day > daysInMonth(year, month) || hour > 23 || minute > 59 || second > 59) return null;
  return { year, month, day, hour, minute, second };
}

/** A Date's local parts as the `now` object the controls builders take. */
export function nowParts(date) {
  return { year: date.getFullYear(), month: date.getMonth() + 1, day: date.getDate(), hour: date.getHours(), minute: date.getMinutes(), second: date.getSeconds(), ms: date.getMilliseconds() };
}

export function formatClock(hour, minute, timeFormat) {
  if (timeFormat === '12h') return `${hour % 12 || 12}:${pad2(minute)} ${hour < 12 ? 'AM' : 'PM'}`;
  return `${pad2(hour)}:${pad2(minute)}`;
}

export function formatLongDate(year, month, day) {
  return `${WEEKDAY_LONG[weekdayMon0(year, month, day)]}, ${day} ${MONTH_LONG[month - 1]}`;
}

export function formatMonthTitle(year, month) {
  return `${MONTH_LONG[month - 1]} ${String(year).padStart(4, '0')}`;
}

/** "Alarm Mon 06:30", or "Snoozed until 06:39" while snoozed, or "" (formats.format_next_alarm / format_snooze). */
export function nextAlarmText(nextAlarm, snoozeUntilIso) {
  const snooze = parseNaiveIso(snoozeUntilIso);
  if (snooze) return `Snoozed until ${pad2(snooze.hour)}:${pad2(snooze.minute)}`;
  const at = nextAlarm && typeof nextAlarm === 'object' ? parseNaiveIso(nextAlarm.fire_at) : null;
  if (!at) return '';
  return `Alarm ${WEEKDAY_SHORT[weekdayMon0(at.year, at.month, at.day)]} ${pad2(at.hour)}:${pad2(at.minute)}`;
}

// --- analog -------------------------------------------------------------------------------------------------

/** [hour, minute, second] hand angles in degrees clockwise from 12 (modes_analog.hand_angles); seconds are floored unless smooth. */
export function handAngles(hour, minute, second, smooth) {
  const sec = smooth ? second : Math.floor(second);
  return [(((hour % 12) + 12) % 12) * 30 + minute * 0.5 + sec / 120, minute * 6 + sec * 0.1, sec * 6];
}

const ANALOG_BOX = Object.freeze({ x: 420, y: 0, w: 1080, h: 1080 });
const ANALOG_DATE = Object.freeze({ x: 560, y: 650, w: 800, h: 70 });

/** The controls of the analog face (z-order as in aod.xml); hands carry `rotate` in clockwise degrees. */
export function analogControls(cfg, now) {
  const c = cfg && typeof cfg === 'object' ? cfg : {};
  const face = FACES.includes(c.face) ? c.face : DEFAULT_FACE;
  const tint = normColor(c.hand_color) || '#FFFFFF';
  const smooth = Boolean(c.smooth_seconds);
  const showSeconds = Boolean(c.show_seconds);
  const [hourDeg, minuteDeg, secondDeg] = handAngles(now.hour, now.minute, now.second + (smooth ? (now.ms || 0) / 1000 : 0), smooth);
  const layer = (id, color, rotate) => {
    const control = { id, kind: 'image', ...ANALOG_BOX, texture: `/builtin/analog/${face}/${id}.png`, color, align: 'fit', opacity: 1 };
    if (rotate !== undefined) control.rotate = rotate;
    return control;
  };
  const list = [layer('dial', null), layer('hour', tint, hourDeg), layer('minute', tint, minuteDeg)];
  if (showSeconds) list.push(layer('second', tint, secondDeg), layer('cap', tint));
  if (c.show_date) {
    list.push({ kind: 'label', ...ANALOG_DATE, text: formatLongDate(now.year, now.month, now.day), font: 'font45', color: '#FFFFFF', align: 'center', opacity: 1 });
  }
  return list;
}

// --- calendar -----------------------------------------------------------------------------------------------

const LEAD_SHIFT = { mon: 0, sun: 1, sat: 2 };
const CELLS = 42;
const COLUMNS = 7;
const ROWS = 6;
const GRID = Object.freeze({ left: 170, cellW: 140, top: 270, rowPitch: 110, cellH: 80, headerTop: 200, headerH: 60, todayInset: 10, todayW: 120, markerDx: 64, markerDy: 82, markerSize: 12 });

function shiftFor(firstDay) {
  if (!Object.prototype.hasOwnProperty.call(LEAD_SHIFT, firstDay)) throw new RangeError(`unknown first_day: ${firstDay}`);
  return LEAD_SHIFT[firstDay];
}

/** Weekday indexes (0 = Monday) of the header row, left to right. */
export function weekdayOrder(firstDay) {
  const shift = shiftFor(firstDay);
  return Array.from({ length: 7 }, (_, i) => (((i - shift) % 7) + 7) % 7);
}

/** 42 cells: the day number, or null for the padding before and after the month (modes_calendar.month_grid). */
export function monthGrid(year, month, firstDay) {
  checkMonth(year, month);
  const lead = (weekdayMon0(year, month, 1) + shiftFor(firstDay)) % 7;
  const cells = Array(lead).fill(null);
  for (let day = 1; day <= daysInMonth(year, month); day++) cells.push(day);
  while (cells.length < CELLS) cells.push(null);
  return cells;
}

function isoWeek(date) {
  const dow = (date.getUTCDay() + 6) % 7;
  const thursday = new Date(date.getTime() + (3 - dow) * DAY_MS);
  const jan1 = utcDate(thursday.getUTCFullYear(), 1, 1);
  return Math.floor((thursday.getTime() - jan1.getTime()) / DAY_MS / 7) + 1;
}

/** The 6 ISO week numbers of a Monday-first grid: the week of the first day of each row (modes_calendar.week_numbers). */
export function weekNumbers(year, month) {
  checkMonth(year, month);
  const start = utcDate(year, month, 1).getTime() - weekdayMon0(year, month, 1) * DAY_MS;
  return Array.from({ length: ROWS }, (_, row) => isoWeek(new Date(start + 7 * row * DAY_MS)));
}

/** True when the alarm is scheduled on that calendar day (scheduler.fires_on; the enabled flag is not considered). */
export function firesOn(alarm, year, month, day) {
  if (!alarm || typeof alarm !== 'object') return false;
  const one = alarm.one_shot_date;
  if (typeof one === 'string' && one) return one === `${String(year).padStart(4, '0')}-${pad2(month)}-${pad2(day)}`;
  return Array.isArray(alarm.days) && alarm.days.includes(weekdayMon0(year, month, day) + 1);
}

/** Days of the month on which an enabled alarm fires; malformed alarms are skipped (modes_calendar.alarm_days). */
export function alarmDays(alarms, year, month) {
  const marked = new Set();
  if (!Array.isArray(alarms)) return marked;
  const days = daysInMonth(year, month);
  for (const alarm of alarms) {
    if (!alarm || typeof alarm !== 'object') continue;
    if ('enabled' in alarm && !alarm.enabled) continue;
    for (let day = 1; day <= days; day++) {
      if (!marked.has(day) && firesOn(alarm, year, month, day)) marked.add(day);
    }
  }
  return marked;
}

const label = (x, y, w, h, text, font, align, opacity = 1) => ({ kind: 'label', x, y, w, h, text, font, color: '#FFFFFF', align, opacity });
const alpha = (hex) => round2(parseInt(hex, 16) / 255);

/** The controls of the calendar mode (same geometry as aod.xml group 9200). */
export function calendarControls(cfg, now, alarms, nextAlarm, snoozeUntilIso) {
  const c = cfg && typeof cfg === 'object' ? cfg : {};
  const firstDay = Object.prototype.hasOwnProperty.call(LEAD_SHIFT, c.first_day) ? c.first_day : 'mon';
  const { year, month, day } = now;
  const cells = monthGrid(year, month, firstDay);
  const cellLeft = (col) => GRID.left + GRID.cellW * col;
  const cellTop = (row) => GRID.top + GRID.rowPitch * row;
  const list = [label(170, 110, 980, 80, formatMonthTitle(year, month), 'font60', 'left')];
  weekdayOrder(firstDay).forEach((weekday, col) => {
    list.push(label(cellLeft(col), GRID.headerTop, GRID.cellW, GRID.headerH, WEEKDAY_SHORT[weekday], 'font37', 'center', alpha('CC')));
  });
  cells.forEach((value, index) => {
    if (value !== null) list.push(label(cellLeft(index % COLUMNS), cellTop(Math.floor(index / COLUMNS)), GRID.cellW, GRID.cellH, String(value), 'font45', 'center'));
  });
  if (c.week_numbers && firstDay === 'mon') {
    const weeks = weekNumbers(year, month);
    for (let row = 0; row < ROWS; row++) {
      if (cells.slice(row * COLUMNS, (row + 1) * COLUMNS).some((v) => v !== null)) {
        list.push(label(96, cellTop(row), 70, GRID.cellH, String(weeks[row]), 'font37', 'right', alpha('88')));
      }
    }
  }
  const todayIndex = cells.indexOf(day);
  if (todayIndex >= 0) {
    list.push({ kind: 'rect', x: cellLeft(todayIndex % COLUMNS) + GRID.todayInset, y: cellTop(Math.floor(todayIndex / COLUMNS)), w: GRID.todayW, h: GRID.cellH, color: '#FFFFFF', opacity: alpha('40') });
  }
  if (c.mark_alarm_days) {
    const marked = alarmDays(alarms, year, month);
    cells.forEach((value, index) => {
      if (value !== null && marked.has(value)) {
        list.push({ kind: 'rect', x: cellLeft(index % COLUMNS) + GRID.markerDx, y: cellTop(Math.floor(index / COLUMNS)) + GRID.markerDy, w: GRID.markerSize, h: GRID.markerSize, color: '#FFB000', opacity: 1 });
      }
    });
  }
  list.push(label(1260, 340, 564, 110, formatClock(now.hour, now.minute, c.time_format), 'font_clock', 'center'));
  list.push(label(1260, 470, 564, 70, formatLongDate(year, month, day), 'font45', 'center'));
  list.push(label(1260, 560, 564, 60, nextAlarmText(nextAlarm, snoozeUntilIso), 'font37', 'center', alpha('CC')));
  return list;
}
