import test from 'node:test';
import assert from 'node:assert/strict';
import {
  PALETTE, RESERVED_COLOR, POLL, MAX_FEEDS, withCalendarDefaults, nextPaletteColor, newFeed, luminance, pillTextColor, sharedColorWith,
  checkFeed, countProblems, parsePoll, tvDraft, mapSaveError, describeCalendarError, agoText, nextCheckText, statusLine, canRefresh,
  statusById, anyFetching, VIEWS,
} from '../resources/web/js/calendar_model.js';

const good = { id: 'a1', name: 'Work', url: 'https://calendar.example.com/work.ics', color: '#4FC3F7', enabled: true, poll_minutes: 30 };
const NOW = new Date(2026, 10, 26, 10, 0, 0);

function contrast(a, b) {
  const [hi, lo] = [luminance(a), luminance(b)].sort((x, y) => y - x);
  return (hi + 0.05) / (lo + 0.05);
}

test('the palette is the server palette, none of it is the reserved amber', () => {
  assert.deepEqual([...PALETTE], ['#4FC3F7', '#81C784', '#F06292', '#BA68C8', '#FF8A65', '#DCE775', '#4DB6AC', '#9FA8DA']);
  assert.ok(!PALETTE.includes(RESERVED_COLOR));
  assert.equal(RESERVED_COLOR, '#FFB000');
  assert.deepEqual({ ...POLL }, { min: 15, max: 1440, default: 30 });
  assert.equal(MAX_FEEDS, 8);
});

test('withCalendarDefaults fills view, show_seconds and feeds and keeps what is there', () => {
  assert.deepEqual(withCalendarDefaults({ mode: 'calendar' }).calendar, { view: 'day', show_seconds: true, feeds: [] });
  const kept = withCalendarDefaults({ calendar: { view: 'month', show_seconds: false, feeds: [good], first_day: 'sun' } }).calendar;
  assert.deepEqual(kept, { view: 'month', show_seconds: false, feeds: [good], first_day: 'sun' });
  assert.equal(withCalendarDefaults({ calendar: { view: 'year', feeds: 'x' } }).calendar.view, 'day');
  assert.equal(withCalendarDefaults({ calendar: { view: 'week', feeds: 'x' } }).calendar.view, 'week');
  assert.deepEqual(withCalendarDefaults({ calendar: { feeds: [null, good, 3] } }).calendar.feeds, [good]);
  assert.equal(withCalendarDefaults(null).calendar.view, 'day');
});

test('nextPaletteColor takes the first unused colour, ignoring case, and the least used one when all are taken', () => {
  assert.equal(nextPaletteColor([]), PALETTE[0]);
  assert.equal(nextPaletteColor([{ color: '#4fc3f7' }, { color: '#81C784' }]), PALETTE[2]);
  assert.equal(nextPaletteColor([{ color: '#ffb000' }]), PALETTE[0]);
  const all = PALETTE.map((color) => ({ color }));
  assert.equal(nextPaletteColor(all), PALETTE[0]);
  assert.equal(nextPaletteColor([...all, { color: PALETTE[0] }]), PALETTE[1]);
});

test('newFeed has no id, the defaults, and the next free colour', () => {
  assert.deepEqual(newFeed([good]), { name: '', url: '', color: '#81C784', enabled: true, poll_minutes: 30 });
});

test('pillTextColor picks black or white by contrast, and agrees with the best of the two', () => {
  assert.equal(pillTextColor('#4FC3F7'), '#000000');
  assert.equal(pillTextColor('#000000'), '#FFFFFF');
  assert.equal(pillTextColor('#ffffff'), '#000000');
  assert.equal(pillTextColor('#1A237E'), '#FFFFFF');
  assert.equal(pillTextColor('nonsense'), '#FFFFFF');
  for (const color of [...PALETTE, '#808080', '#777777', '#767676', '#FF0000', '#0000FF', '#00FF00']) {
    const chosen = pillTextColor(color);
    const other = chosen === '#000000' ? '#FFFFFF' : '#000000';
    assert.ok(contrast(chosen, color) >= contrast(other, color), color);
  }
  assert.ok(luminance('#FFFFFF') > 0.99 && luminance('#000000') === 0);
});

// Reference for the dim rule: the black overlay of alpha `dim` scales the fill and a white text by (1 - dim); black stays black.
function dimmedContrast(textHex, fillHex, dim) {
  const scale = (hex) => '#' + [1, 3, 5].map((i) => Math.round(parseInt(hex.slice(i, i + 2), 16) * (1 - dim)).toString(16).padStart(2, '0')).join('');
  const text = textHex === '#FFFFFF' ? scale('#FFFFFF') : '#000000';
  return contrast(text, scale(fillHex));
}

test('pillTextColor with dim equals the better of black and dimmed white against the dimmed fill', () => {
  for (const color of [...PALETTE, '#808080', '#FF0000', '#0000FF', '#00FF00', '#FFFFFF', '#000000']) {
    for (const dim of [0, 0.1, 0.25, 0.4, 0.5, 0.6, 0.75, 0.9]) {
      const chosen = pillTextColor(color, dim);
      const other = chosen === '#000000' ? '#FFFFFF' : '#000000';
      assert.ok(dimmedContrast(chosen, color, dim) >= dimmedContrast(other, color, dim) - 0.1, `${color} @ ${dim}`);
    }
  }
});

test('pillTextColor with dim: known values (computed, not guessed)', () => {
  assert.equal(pillTextColor('#4FC3F7', 0), '#000000');
  assert.equal(pillTextColor('#4FC3F7', 0.6), '#000000');            // a bright blue stays black even when dimmed: white dims as well
  assert.equal(pillTextColor('#BA68C8', 0), '#000000');
  assert.equal(pillTextColor('#BA68C8', 0.2), '#000000');
  assert.equal(pillTextColor('#BA68C8', 0.4), '#FFFFFF');            // a mid purple flips to white once dimmed
  assert.equal(pillTextColor('#F06292', 0.4), '#000000');
  assert.equal(pillTextColor('#F06292', 0.6), '#FFFFFF');
  assert.equal(pillTextColor('#1A237E', 0.5), '#FFFFFF');
});

test('pillTextColor without a usable dim is the plain rule, and clamps a dim outside 0 to 1', () => {
  for (const color of [...PALETTE, '#1A237E', '#808080']) {
    assert.equal(pillTextColor(color, undefined), pillTextColor(color), color);
    assert.equal(pillTextColor(color, null), pillTextColor(color), color);
    assert.equal(pillTextColor(color, 'x'), pillTextColor(color), color);
    assert.equal(pillTextColor(color, NaN), pillTextColor(color), color);
    assert.equal(pillTextColor(color, -1), pillTextColor(color, 0), color);
    assert.equal(pillTextColor(color, 7), pillTextColor(color, 1), color);
  }
  assert.equal(pillTextColor('#1A237E', 1), '#000000');             // fully dark: everything is black, the tie goes to black
  assert.equal(pillTextColor('nonsense', 0.5), '#FFFFFF');
});

test('VIEWS lists day, week and month, in that order', () => {
  assert.deepEqual([...VIEWS].map((v) => v[0]), ['day', 'week', 'month']);
  assert.ok(VIEWS.some(([value]) => value === 'week'));
  assert.equal(withCalendarDefaults({ calendar: { view: 'week' } }).calendar.view, 'week');
});

test('every palette colour is readable with its pill text (at least 4.5:1)', () => {
  for (const color of PALETTE) assert.ok(contrast(pillTextColor(color), color) >= 4.5, color);
});

test('sharedColorWith finds the other feeds of the same colour, case-insensitively', () => {
  const feeds = [{ color: '#4FC3F7' }, { color: '#4fc3f7' }, { color: '#81C784' }];
  assert.deepEqual(sharedColorWith(feeds, 0), [1]);
  assert.deepEqual(sharedColorWith(feeds, 2), []);
  assert.deepEqual(sharedColorWith([{ color: 'x' }, { color: 'x' }], 0), []);
});

test('checkFeed accepts a good feed and every scheme the server accepts', () => {
  assert.deepEqual(checkFeed(good), {});
  for (const url of ['http://h/a.ics', 'HTTPS://h/a.ics', 'webcal://h/a.ics']) assert.deepEqual(checkFeed({ ...good, url }), {}, url);
});

test('checkFeed: required fields are "required", wrong values are "invalid"', () => {
  const empty = checkFeed({ ...good, name: '  ', url: '' });
  assert.equal(empty.name.kind, 'required');
  assert.equal(empty.url.kind, 'required');
  assert.equal(checkFeed({ ...good, name: 'x'.repeat(61) }).name.kind, 'invalid');
  assert.deepEqual(checkFeed({ ...good, name: 'x'.repeat(60) }), {});
  assert.equal(checkFeed({ ...good, url: 'ftp://h/a.ics' }).url.kind, 'invalid');
  assert.equal(checkFeed({ ...good, url: 'https://h/a b.ics' }).url.kind, 'invalid');
  assert.equal(checkFeed({ ...good, url: 'https://h/é.ics' }).url.kind, 'invalid');
  assert.equal(checkFeed({ ...good, url: `https://h/${'a'.repeat(2048)}` }).url.kind, 'invalid');
  assert.equal(checkFeed({ ...good, color: 'red' }).color.kind, 'invalid');
});

test('checkFeed blocks the reserved amber in any case, with a clear message', () => {
  for (const color of ['#FFB000', '#ffb000']) {
    const problem = checkFeed({ ...good, color }).color;
    assert.equal(problem.kind, 'invalid');
    assert.match(problem.text, /alarm/);
  }
});

test('checkFeed polling: 15 to 1440 whole minutes', () => {
  for (const minutes of [15, 30, 1440]) assert.deepEqual(checkFeed({ ...good, poll_minutes: minutes }), {});
  for (const minutes of [14, 0, -5, 1441, 30.5, '30', '', NaN, null, undefined]) {
    assert.equal(checkFeed({ ...good, poll_minutes: minutes }).poll_minutes.kind, 'invalid', String(minutes));
  }
  assert.match(checkFeed({ ...good, poll_minutes: 5 }).poll_minutes.text, /At least 15/);
});

test('checkFeed is total: junk gives problems, not a throw', () => {
  for (const junk of [null, undefined, 5, 'x', [], {}]) assert.doesNotThrow(() => checkFeed(junk));
  assert.ok(checkFeed(null).name);
  assert.ok(checkFeed({ ...good, id: 'bad id!' }).id);
});

test('countProblems counts rows and finds the first', () => {
  assert.deepEqual(countProblems([good, { ...good, name: '' }, { ...good, poll_minutes: 1 }]), { count: 2, first: 1 });
  assert.deepEqual(countProblems([good]), { count: 0, first: -1 });
  assert.deepEqual(countProblems(undefined), { count: 0, first: -1 });
});

test('parsePoll gives a number for whole numbers and keeps other text so that it is flagged', () => {
  assert.equal(parsePoll('30'), 30);
  assert.equal(parsePoll(' 45 '), 45);
  assert.equal(parsePoll('030'), 30);
  assert.equal(parsePoll(''), '');
  assert.equal(parsePoll('1.5'), '1.5');
  assert.equal(parsePoll('-5'), '-5');
  assert.equal(parsePoll('1e3'), '1e3');
});

test('tvDraft leaves invalid and incomplete feeds out and does not touch the draft', () => {
  const draft = { mode: 'calendar', calendar: { feeds: [good, { ...good, id: undefined, name: '', url: '' }, { ...good, color: '#ffb000' }] } };
  const sent = tvDraft(draft);
  assert.deepEqual(sent.calendar.feeds, [good]);
  assert.equal(draft.calendar.feeds.length, 3);
  assert.deepEqual(tvDraft({ mode: 'digital' }), { mode: 'digital' });
});

test('mapSaveError finds the row and the field of a 422', () => {
  const err = (message, status = 422) => ({ status, code: 'invalid', message });
  assert.deepEqual(mapSaveError(err('aod.calendar.feeds[1].poll_minutes: must be between 15 and 1440')), { index: 1, field: 'poll_minutes', text: 'Must be between 15 and 1440.' });
  assert.deepEqual(mapSaveError(err('aod.calendar.feeds[0].color: must not be #FFB000 (reserved for the alarm markers)')),
    { index: 0, field: 'color', text: 'Must not be #FFB000 (reserved for the alarm markers).' });
  assert.deepEqual(mapSaveError(err('aod.calendar.feeds: at most 8 feeds are allowed')), { index: null, field: 'feeds', text: 'At most 8 feeds are allowed.' });
  assert.deepEqual(mapSaveError(err('aod.calendar.view: must be one of day, month')), { index: null, field: 'view', text: 'Must be one of day, month.' });
  assert.equal(mapSaveError(err('aod.common.dim_level: must be between 0 and 1')), null);
  assert.equal(mapSaveError(err('aod.calendar.feeds[1].name: is required', 500)), null);
  assert.equal(mapSaveError(null), null);
  assert.equal(mapSaveError({ status: 422 }), null);
});

test('describeCalendarError words a 503 and a disabled feed for the calendar, and falls back otherwise', () => {
  const describe = () => 'fallback';
  assert.match(describeCalendarError({ status: 503, code: 'unavailable' }, describe), /Calendar updates are not available/);
  assert.match(describeCalendarError({ status: 409, code: 'feed_disabled' }, describe), /turned off/);
  assert.equal(describeCalendarError({ status: 500 }, describe), 'fallback');
});

test('agoText and nextCheckText read the naive device time against the browser clock', () => {
  assert.equal(agoText('2026-11-26T09:55:00', NOW), 'Last updated 5 min ago');
  assert.equal(agoText('2026-11-26T09:59:40', NOW), 'Last updated just now');
  assert.equal(agoText('2026-11-26T11:00:00', NOW), 'Last updated just now');         // a stamp in the "future" never goes negative
  assert.equal(agoText('2026-11-26T07:00:00', NOW), 'Last updated 3 h ago');
  assert.equal(agoText('2026-11-23T10:00:00', NOW), 'Last updated 3 days ago');
  assert.equal(agoText('nonsense', NOW), null);
  assert.equal(nextCheckText('2026-11-26T10:12:30', NOW), 'Next check in 12 min');
  assert.equal(nextCheckText('2026-11-26T10:00:20', NOW), 'Next check in less than a minute');
  assert.equal(nextCheckText('2026-11-26T11:30:00', NOW), 'Next check in 1 h 30 min');
  assert.equal(nextCheckText(null, NOW), null);
});

test('statusLine: ok, error, checking, off, never fetched, unsaved and unknown', () => {
  const entry = { id: 'a1', enabled: true, last_ok: '2026-11-26T09:55:00', last_error: null, event_count: 12, next_poll: '2026-11-26T10:12:30', fetching: false };
  assert.deepEqual(statusLine(entry, NOW), { text: 'Last updated 5 min ago · 12 events · Next check in 12 min', tone: 'ok' });
  assert.equal(statusLine({ ...entry, event_count: 1 }, NOW).text, 'Last updated 5 min ago · 1 event · Next check in 12 min');
  assert.deepEqual(statusLine({ ...entry, fetching: true }, NOW), { text: 'Checking…', tone: 'busy' });
  assert.equal(statusLine({ ...entry, enabled: false }, NOW).tone, 'quiet');
  const failed = statusLine({ ...entry, last_error: 'HTTP 404' }, NOW);
  assert.equal(failed.tone, 'error');
  assert.match(failed.text, /^Problem: HTTP 404 · last good update 5 min ago \(still shown\) · next try in 12 min$/);
  assert.equal(statusLine({ ...entry, last_ok: null, last_error: 'timed out', next_poll: null }, NOW).text, 'Problem: timed out');
  assert.equal(statusLine({ ...entry, last_ok: null, event_count: 0 }, NOW).text, 'Waiting for the first check · Next check in 12 min');
  assert.equal(statusLine(undefined, NOW, { saved: false }).tone, 'quiet');
  assert.match(statusLine(undefined, NOW).text, /No status/);
  assert.ok(statusLine({ ...entry, last_error: 'x'.repeat(500) }, NOW).text.length < 200);
});

test('canRefresh needs a saved feed that is on in both copies and has the saved address', () => {
  assert.equal(canRefresh(good, good), true);
  assert.equal(canRefresh(good, null), false);
  assert.equal(canRefresh({ ...good, id: undefined }, good), false);
  assert.equal(canRefresh({ ...good, enabled: false }, good), false);
  assert.equal(canRefresh(good, { ...good, enabled: false }), false);
  assert.equal(canRefresh({ ...good, url: 'https://other/x.ics' }, good), false);
});

test('statusById and anyFetching read the status answer', () => {
  const map = statusById({ feeds: [{ id: 'a', fetching: false }, { id: 'b', fetching: true }, null, { fetching: true }] });
  assert.deepEqual([...map.keys()], ['a', 'b']);
  assert.equal(anyFetching(map), true);
  assert.equal(anyFetching(statusById({ feeds: [{ id: 'a' }] })), false);
  assert.equal(statusById(null).size, 0);
  assert.equal(statusById({ feeds: 'x' }).size, 0);
});
