// Pure model of the calendar feeds in the Display tab (aod.calendar.view / show_seconds / feeds): defaults, the palette,
// client-side checks, server error mapping and the status text of a feed. No DOM, no network.
// The rules mirror resources/lib/config.py (SPEC section 15.1); the server stays the authority and answers 422.
import { parseNaiveIso } from './preview.js';

export const MAX_FEEDS = 8;
export const NAME_MAX = 60;
export const URL_MAX = 2048;
export const POLL = Object.freeze({ min: 15, max: 1440, default: 30 });
export const DEFAULT_VIEW = 'day';
export const VIEWS = Object.freeze([['day', 'Day'], ['week', 'Week'], ['month', 'Month']]);
// "#FFB000" marks alarm days on the TV (and in the preview), so no feed may use it.
export const RESERVED_COLOR = '#FFB000';
export const PALETTE = Object.freeze(['#4FC3F7', '#81C784', '#F06292', '#BA68C8', '#FF8A65', '#DCE775', '#4DB6AC', '#9FA8DA']);
export const STATUS_POLL_MS = 30000;
export const STATUS_FOLLOW_UP_MS = 3000;         // while a feed is being fetched, look again soon
export const STATUS_FOLLOW_UPS = 10;

const HEX = /^#[0-9a-fA-F]{6}$/;
const URL_SCHEME = /^(?:https?|webcal):\/\/./i;
const ID = /^[A-Za-z0-9_-]{1,64}$/;

export const normColor = (value) => (typeof value === 'string' && HEX.test(value) ? value.toUpperCase() : null);

// --- draft defaults ------------------------------------------------------------------------------------------

/** The calendar section with `view`, `show_seconds` and `feeds` filled in when the server did not send them. */
export function withCalendarDefaults(aod) {
  const source = aod && typeof aod === 'object' ? aod : {};
  const calendar = source.calendar && typeof source.calendar === 'object' ? { ...source.calendar } : {};
  if (!VIEWS.some(([value]) => value === calendar.view)) calendar.view = DEFAULT_VIEW;
  if (typeof calendar.show_seconds !== 'boolean') calendar.show_seconds = true;
  calendar.feeds = Array.isArray(calendar.feeds) ? calendar.feeds.filter((feed) => feed && typeof feed === 'object') : [];
  return { ...source, calendar };
}

/** The first palette colour no feed uses (the least used one when all are taken), upper case. */
export function nextPaletteColor(feeds) {
  const count = new Map();
  for (const feed of Array.isArray(feeds) ? feeds : []) {
    const color = normColor(feed && feed.color);
    if (color) count.set(color, (count.get(color) || 0) + 1);
  }
  let best = PALETTE[0];
  let fewest = Infinity;
  for (const color of PALETTE) {
    const used = count.get(color) || 0;
    if (used === 0) return color;
    if (used < fewest) {
      best = color;
      fewest = used;
    }
  }
  return best;
}

/** A new row (no id: the server assigns one when the feed is saved). */
export function newFeed(feeds) {
  return { name: '', url: '', color: nextPaletteColor(feeds), enabled: true, poll_minutes: POLL.default };
}

// --- colours -------------------------------------------------------------------------------------------------

function channel(value) {
  const c = value / 255;
  return c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4;
}

const luminanceOf = (r, g, b) => 0.2126 * channel(r) + 0.7152 * channel(g) + 0.0722 * channel(b);

/** WCAG relative luminance of "#RRGGBB" (0 for anything else). */
export function luminance(hex) {
  const color = normColor(hex);
  if (!color) return 0;
  const n = parseInt(color.slice(1), 16);
  return luminanceOf(n >> 16, (n >> 8) & 255, n & 255);
}

/**
 * The text colour for a pill of that colour: "#000000" or "#FFFFFF", whichever has the higher WCAG contrast ratio.
 * The TV dims everything with a black overlay of alpha `dim` (aod.common.dim_level), so the contrast is taken against
 * what the viewer sees: the fill and a white text are both scaled by (1 - dim), black stays black. With dim 0 this is
 * the plain rule (black wins when the luminance is above about 0.179). The TV draws its pills with the same rule.
 */
export function pillTextColor(hex, dim = 0) {
  const color = normColor(hex);
  const level = typeof dim === 'number' && Number.isFinite(dim) ? Math.min(1, Math.max(0, dim)) : 0;
  const keep = 1 - level;
  const n = color ? parseInt(color.slice(1), 16) : 0;
  const fill = luminanceOf(((n >> 16) & 255) * keep, ((n >> 8) & 255) * keep, (n & 255) * keep);
  const white = luminanceOf(255 * keep, 255 * keep, 255 * keep);
  const onBlack = (fill + 0.05) / 0.05;
  const onWhite = (white + 0.05) / (fill + 0.05);
  return onBlack >= onWhite ? '#000000' : '#FFFFFF';
}

/** Other feeds that share the colour of feed `index` (their indexes). Colours compare case-insensitively. */
export function sharedColorWith(feeds, index) {
  const mine = normColor(feeds[index] && feeds[index].color);
  if (!mine) return [];
  const others = [];
  feeds.forEach((feed, i) => {
    if (i !== index && normColor(feed && feed.color) === mine) others.push(i);
  });
  return others;
}

// --- checks --------------------------------------------------------------------------------------------------

/**
 * Problems of one feed: {field: {kind, text}}. `kind` is "required" (an empty field: shown once the user left it or
 * pressed Save) or "invalid" (a value that is wrong: shown at once). Fields: name, url, color, poll_minutes.
 */
export function checkFeed(feed) {
  const f = feed && typeof feed === 'object' ? feed : {};
  const problems = {};
  const name = typeof f.name === 'string' ? f.name.trim() : '';
  if (!name) problems.name = { kind: 'required', text: 'Enter a name.' };
  else if (name.length > NAME_MAX) problems.name = { kind: 'invalid', text: `The name can be at most ${NAME_MAX} characters.` };

  const url = typeof f.url === 'string' ? f.url.trim() : '';
  if (!url) problems.url = { kind: 'required', text: 'Enter the calendar address.' };
  else if (url.length > URL_MAX) problems.url = { kind: 'invalid', text: `The address can be at most ${URL_MAX} characters.` };
  else if (!URL_SCHEME.test(url)) problems.url = { kind: 'invalid', text: 'The address must start with http, https or webcal.' };
  else if (/[^\x21-\x7e]/.test(url)) problems.url = { kind: 'invalid', text: 'The address has a character that is not allowed (spaces and non-ASCII text).' };

  const color = normColor(f.color);
  if (!color) problems.color = { kind: 'invalid', text: 'Pick a colour.' };
  else if (color === RESERVED_COLOR) problems.color = { kind: 'invalid', text: 'This amber marks alarm days on the TV. Pick another colour.' };

  const minutes = f.poll_minutes;
  if (typeof minutes !== 'number' || !Number.isInteger(minutes)) {
    problems.poll_minutes = { kind: 'invalid', text: `Enter a whole number of minutes, ${POLL.min} to ${POLL.max}.` };
  } else if (minutes < POLL.min) {
    problems.poll_minutes = { kind: 'invalid', text: `At least ${POLL.min} minutes: checking more often would load the calendar server.` };
  } else if (minutes > POLL.max) {
    problems.poll_minutes = { kind: 'invalid', text: `At most ${POLL.max} minutes (one day).` };
  }

  if (typeof f.id === 'string' && f.id !== '' && !ID.test(f.id)) problems.id = { kind: 'invalid', text: 'The calendar id is not valid. Reload the page.' };
  return problems;
}

/** Number of feeds with at least one problem, and the index of the first one (-1 when none). */
export function countProblems(feeds) {
  let count = 0;
  let first = -1;
  (Array.isArray(feeds) ? feeds : []).forEach((feed, index) => {
    if (Object.keys(checkFeed(feed)).length) {
      count += 1;
      if (first < 0) first = index;
    }
  });
  return { count, first };
}

/** The text of a poll-minutes input as the draft value: a number for a whole number, else the text itself (so it is flagged). */
export function parsePoll(text) {
  const clean = String(text ?? '').trim();
  return /^\d{1,6}$/.test(clean) ? Number(clean) : clean;
}

/** A copy of the draft for the TV preview: feeds that are incomplete or invalid are left out (the TV would refuse them). */
export function tvDraft(draft) {
  const copy = JSON.parse(JSON.stringify(draft));
  if (copy && copy.calendar && Array.isArray(copy.calendar.feeds)) {
    copy.calendar.feeds = copy.calendar.feeds.filter((feed) => Object.keys(checkFeed(feed)).length === 0);
  }
  return copy;
}

// --- server errors -------------------------------------------------------------------------------------------

const FEED_ERROR = /^aod\.calendar\.feeds\[(\d+)\]\.([a-z_]+):\s*(.*)$/s;
const SECTION_ERROR = /^aod\.calendar\.(feeds|view|show_seconds):\s*(.*)$/s;

const sentence = (text) => {
  const clean = String(text || '').trim();
  if (!clean) return 'The value is not accepted.';
  const upper = clean.charAt(0).toUpperCase() + clean.slice(1);
  return /[.!?]$/.test(upper) ? upper : `${upper}.`;
};

/**
 * A 422 from PUT /api/aod about the calendar section -> {index, field, text}, or null when it is about something else.
 * `index` is the feed's position in the list that was sent (null for the section itself); `field` is name, url, color,
 * enabled, poll_minutes, id, view, show_seconds or feeds. The message holds no URL (the server never puts one in).
 */
export function mapSaveError(err) {
  if (!err || err.status !== 422 || typeof err.message !== 'string') return null;
  const feed = FEED_ERROR.exec(err.message);
  if (feed) return { index: Number(feed[1]), field: feed[2], text: sentence(feed[3]) };
  const section = SECTION_ERROR.exec(err.message);
  if (section) return { index: null, field: section[1], text: sentence(section[2]) };
  return null;
}

/** Plain text of a failed status or refresh request (the shared table talks about music for 503). */
export function describeCalendarError(err, describe) {
  if (err && err.status === 503) return 'Calendar updates are not available on this device right now.';
  if (err && err.code === 'feed_disabled') return 'That calendar is turned off, so it cannot be refreshed.';
  return describe(err);
}

// --- status text ---------------------------------------------------------------------------------------------

const MINUTE_MS = 60000;

// The server's stamps are naive device-local times (like next_alarm.fire_at); they are read against the browser's own
// clock, which shows the same wall time when the browser is in the Kodi device's time zone. Never negative.
function minutesBetween(iso, now, direction) {
  const at = parseNaiveIso(iso);
  if (!at) return null;
  const stamp = Date.UTC(at.year, at.month - 1, at.day, at.hour, at.minute, at.second);
  const here = Date.UTC(now.getFullYear(), now.getMonth(), now.getDate(), now.getHours(), now.getMinutes(), now.getSeconds());
  return Math.max(0, Math.floor(((stamp - here) * direction) / MINUTE_MS));
}

function span(minutes) {
  if (minutes < 1) return 'less than a minute';
  if (minutes < 60) return `${minutes} min`;
  if (minutes < 48 * 60) {
    const h = Math.floor(minutes / 60);
    const m = minutes % 60;
    return m && h < 6 ? `${h} h ${m} min` : `${h} h`;
  }
  return `${Math.floor(minutes / 1440)} days`;
}

/** "Last updated 5 min ago" (or "just now"), or null when the stamp is unreadable. */
export function agoText(iso, now) {
  const minutes = minutesBetween(iso, now, -1);
  if (minutes === null) return null;
  return minutes < 1 ? 'Last updated just now' : `Last updated ${span(minutes)} ago`;
}

/** "Next check in 12 min", or null. */
export function nextCheckText(iso, now) {
  const minutes = minutesBetween(iso, now, 1);
  if (minutes === null) return null;
  return minutes < 1 ? 'Next check in less than a minute' : `Next check in ${span(minutes)}`;
}

const eventsText = (count) => (typeof count === 'number' && count >= 0 ? `${count} ${count === 1 ? 'event' : 'events'}` : null);

/**
 * The status line of one row. `entry` is the feed's answer from GET /api/calendar/status (undefined when the server does
 * not know the feed). Returns {text, tone} with tone "ok" | "error" | "busy" | "quiet".
 */
export function statusLine(entry, now, { saved = true } = {}) {
  if (!saved) return { text: 'Not saved yet. Save to start checking this calendar.', tone: 'quiet' };
  if (!entry || typeof entry !== 'object') return { text: 'No status yet.', tone: 'quiet' };
  if (entry.enabled === false) return { text: 'Turned off. Its events are not shown.', tone: 'quiet' };
  if (entry.fetching) return { text: 'Checking…', tone: 'busy' };
  const ago = typeof entry.last_ok === 'string' ? agoText(entry.last_ok, now) : null;
  const next = typeof entry.next_poll === 'string' ? nextCheckText(entry.next_poll, now) : null;
  if (typeof entry.last_error === 'string' && entry.last_error) {
    const reason = entry.last_error.length > 120 ? `${entry.last_error.slice(0, 117)}...` : entry.last_error;
    const parts = [`Problem: ${reason}`];
    if (ago) parts.push(`${ago.replace('Last updated', 'last good update')} (still shown)`);
    if (next) parts.push(next.replace('Next check', 'next try'));
    return { text: parts.join(' · '), tone: 'error' };
  }
  const parts = [];
  if (ago) parts.push(ago);
  const events = ago ? eventsText(entry.event_count) : null;
  if (events) parts.push(events);
  if (!ago) parts.push('Waiting for the first check');
  if (next) parts.push(next);
  return { text: parts.join(' · '), tone: 'ok' };
}

/** True when this feed can be refreshed on the server now: saved, and on in both the saved and the draft copy. */
export function canRefresh(draftFeed, savedFeed) {
  return Boolean(draftFeed && savedFeed && typeof savedFeed.id === 'string' && draftFeed.id === savedFeed.id
    && savedFeed.enabled === true && draftFeed.enabled === true && draftFeed.url === savedFeed.url);
}

/** Status entries by feed id. */
export function statusById(body) {
  const map = new Map();
  const list = body && typeof body === 'object' && Array.isArray(body.feeds) ? body.feeds : [];
  for (const entry of list) {
    if (entry && typeof entry === 'object' && typeof entry.id === 'string') map.set(entry.id, entry);
  }
  return map;
}

export const anyFetching = (map) => [...map.values()].some((entry) => entry.fetching === true);
