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
