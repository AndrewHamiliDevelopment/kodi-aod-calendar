// Shared pieces of the calendar sketches in the Display preview (Month, Week, Day): the control builders, the sample feeds,
// the clock text and the side-by-side layout of overlapping events. Pure; coordinates are 1920x1080 stage pixels.
import { normColor, pillTextColor, PALETTE } from './calendar_model.js';

export const SAMPLE_CAPTION = 'The coloured events in the preview are samples: the TV shows the real events of your calendars.';

export const FIRST_DAYS = ['mon', 'sun', 'sat'];
export const pad2 = (value) => String(value).padStart(2, '0');
export const alpha = (hex) => Math.round((parseInt(hex, 16) / 255) * 100) / 100;

export const WHITE = '#FFFFFF';
export const NOW_LINE = '#FF5252';
export const ALARM = '#FFB000';

export const label = (x, y, w, h, text, size, align, opacity = 1, color = WHITE) => ({ kind: 'label', x, y, w, h, text, size, color, align, opacity });
export const rect = (x, y, w, h, color, opacity = 1, radius = 0) => ({ kind: 'rect', x, y, w, h, color, opacity, radius });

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

// The "Updated 09:29" stamp, where the TV puts it (calendar_geometry.STAMP_RECT): right-aligned on the colour key row, small
// and dim like the other secondary labels (FONT_SMALL, SOFT = white at CC). The preview has no real poll: it shows a sample
// time and never the red "calendar not updating" part, because sample calendars do not fail.
export const STAMP = Object.freeze({ x: 1284, y: 890, w: 540, h: 30, size: 22, opacity: alpha('CC'), sample: Object.freeze({ hour: 9, minute: 29 }) });

/** "Updated 09:29", or "Updated 9:29 AM": the sample stamp in the preview's clock format (no seconds, as on the TV). */
export const stampText = (timeFormat) => `Updated ${clockText(STAMP.sample, timeFormat, false)}`;

/** The stamp as a list of controls (to spread into a view): one label while the section has sample calendars, else none (the TV hides it before the first poll). */
export const sampleStamp = (cfg) => (hasSamples(cfg) ? [label(STAMP.x, STAMP.y, STAMP.w, STAMP.h, stampText(cfg.time_format), STAMP.size, 'right', STAMP.opacity)] : []);

export function pill(x, y, w, h, color, text, size, dim = 0) {
  const textColor = pillTextColor(color, dim);
  return [rect(x, y, w, h, color, 1, Math.min(8, h / 2)), label(x + 10, y, w - 20, h, text, size, 'left', 1, textColor)];
}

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

export function hourLabel(hour, timeFormat) {
  if (timeFormat === '12h') return `${hour % 12 || 12}${hour < 12 ? 'am' : 'pm'}`;
  return `${pad2(hour)}:00`;
}

/** "09:30", "9:30am": the label of a half hour, in the same format as `hourLabel`. */
export function halfHourLabel(hour, timeFormat) {
  if (timeFormat === '12h') return `${hour % 12 || 12}:30${hour < 12 ? 'am' : 'pm'}`;
  return `${pad2(hour)}:30`;
}

// The time grid of the Week and Day views ("label + clear line"). Opacities of white; keep in step with the TV skin's tints.
export const GRID = Object.freeze({
  hourLine: 0.314,      // :00 line
  halfLine: 0.188,      // :30 line: clearly visible, but below the hour line
  hourLabel: 0.8,       // :00 label
  halfLabel: 0.627,     // :30 label: a little dimmer than the hour label
  minHalfLabelPx: 28,   // TV px a half hour must span for its :30 label; below this only the labels go, the lines stay
  tvGridH: 692,         // the TV week grid's height in px: ranges are judged at this scale, not the sketch's stage scale
});

/** True when the :30 labels fit, as on the TV: `pxPerMinute` (TV pixels) x 30 >= 28. Week: 692 / range minutes (12 h yes, 12.5 h no); day: 1. */
export const halfLabelsFit = (pxPerMinute) => pxPerMinute * 30 >= GRID.minHalfLabelPx - 1e-9;

/** A grid line across the time grid: the hour line, or the dimmer half-hour line. */
export const gridLine = (x, y, w, half) => rect(x, y, w, 2, WHITE, half ? GRID.halfLine : GRID.hourLine);

/** A right-aligned label of the time grid, centred on `y`; `half` picks the dimmer, smaller :30 label. */
export function gridLabel(x, y, w, text, size, half) {
  return half
    ? label(x, y - 15, w, 30, text, size - 4, 'right', GRID.halfLabel)
    : label(x, y - (size + 14) / 2, w, size + 14, text, size, 'right', GRID.hourLabel);
}
