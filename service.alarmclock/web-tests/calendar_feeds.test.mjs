// Drives the real Calendars section with the minimal fake DOM and a stubbed fetch: a crash while building rows, validating,
// removing or refreshing fails here instead of in the browser.
import test from 'node:test';
import assert from 'node:assert/strict';
import { installFakeDom } from './fake_dom.mjs';

const settle = async () => { for (let i = 0; i < 20; i++) await Promise.resolve(); };

const feed = (n, extra = {}) => ({ id: `f${n}`, name: `Calendar ${n}`, url: `https://cal.example.com/${n}.ics`, color: ['#4FC3F7', '#81C784', '#F06292', '#BA68C8', '#FF8A65', '#DCE775', '#4DB6AC', '#9FA8DA'][n - 1], enabled: true, poll_minutes: 30, ...extra });

const find = (el, pred, out = []) => {
  if (pred(el)) out.push(el);
  for (const child of el.childNodes || []) find(child, pred, out);
  return out;
};
const byClass = (el, name) => find(el, (n) => (n.className || '').split(/\s+/).includes(name));
const button = (el, text) => find(el, (n) => n.tagName === 'BUTTON' && n.textContent === text)[0];
const fire = (node, type, event = {}) => node.listeners[type][0](event);
const visible = (nodes) => nodes.filter((n) => !n.hidden);

async function rig({ feeds = [feed(1)], saved = null, dim = undefined, confirm = async () => true, fetchAnswer = () => ({ status: 202, body: { ok: true, queued: 1 } }) } = {}) {
  const restore = installFakeDom();
  const calls = [];
  const before = globalThis.fetch;
  globalThis.fetch = async (url, options) => {
    calls.push({ url, method: options.method, body: options.body });
    const { status, body } = fetchAnswer(url);
    return { ok: status < 400, status, headers: { get: (name) => (name === 'Content-Type' ? 'application/json' : null) }, json: async () => body, text: async () => JSON.stringify(body) };
  };
  const { createFeedsSection } = await import('../resources/web/js/calendar_feeds.js');
  const draft = { mode: 'calendar', calendar: { view: 'day', show_seconds: true, feeds: JSON.parse(JSON.stringify(feeds)) }, ...(dim === undefined ? {} : { common: { dim_level: dim } }) };
  const savedCopy = { mode: 'calendar', calendar: { view: 'day', show_seconds: true, feeds: JSON.parse(JSON.stringify(saved || feeds)) } };
  let section = null;
  const edits = [];
  section = createFeedsSection({
    ctx: { confirm: (...args) => confirm(...args) },
    getDraft: () => draft,
    getSaved: () => savedCopy,
    commit: (mutate) => { mutate(draft); edits.push(JSON.parse(JSON.stringify(draft.calendar.feeds))); section.refresh(); },
  });
  section.refresh();
  return { section, draft, calls, edits, el: section.el, rows: () => byClass(section.el, 'feed-row'), done() { section.destroy(); globalThis.fetch = before; restore(); } };
}

test('one row per feed, with the status of a saved feed waiting for its first read', async () => {
  const r = await rig({ feeds: [feed(1), feed(2)] });
  try {
    assert.equal(r.rows().length, 2);
    assert.deepEqual(byClass(r.el, 'feed-status').map((n) => n.textContent), ['Loading status…', 'Loading status…']);
    assert.equal(byClass(r.el, 'empty')[0].hidden, true);
    assert.equal(byClass(r.el, 'hint').find((n) => n.attrs && n.attrs.id === 'feeds-count').textContent, '2 of 8 calendars.');
  } finally { r.done(); }
});

test('no feeds: the empty state shows and Refresh all is off', async () => {
  const r = await rig({ feeds: [] });
  try {
    assert.equal(r.rows().length, 0);
    assert.equal(byClass(r.el, 'empty')[0].hidden, false);
    assert.equal(button(r.el, 'Refresh all').disabled, true);
  } finally { r.done(); }
});

test('Add takes the next free palette colour, focuses the new name and stops at eight', async () => {
  const r = await rig({ feeds: [feed(1)] });
  try {
    fire(button(r.el, 'Add calendar'), 'click');
    assert.equal(r.draft.calendar.feeds.length, 2);
    assert.deepEqual(r.draft.calendar.feeds[1], { name: '', url: '', color: '#81C784', enabled: true, poll_minutes: 30 });
    assert.equal(r.rows().length, 2);
    assert.equal(find(r.rows()[1], (n) => n.attrs && n.attrs.id === 'feed-1-name')[0].focused, true);
    assert.match(byClass(r.rows()[1], 'feed-status')[0].textContent, /Not saved yet/);
    for (let i = 0; i < 6; i++) fire(button(r.el, 'Add calendar'), 'click');
    assert.equal(r.draft.calendar.feeds.length, 8);
    assert.equal(button(r.el, 'Add calendar').disabled, true);
    assert.match(byClass(r.el, 'hint').find((n) => n.attrs && n.attrs.id === 'feeds-count').textContent, /^8 of 8/);
    fire(button(r.el, 'Add calendar'), 'click');
    assert.equal(r.draft.calendar.feeds.length, 8);
  } finally { r.done(); }
});

test('typing edits the draft; a poll below 15 is flagged at once, a good value clears it', async () => {
  const r = await rig();
  try {
    const poll = find(r.el, (n) => n.attrs && n.attrs.id === 'feed-0-poll_minutes')[0];
    const error = find(r.el, (n) => n.attrs && n.attrs.id === 'feed-0-poll_minutes-error')[0];
    fire(poll, 'input', { target: { value: '5' } });
    assert.equal(r.draft.calendar.feeds[0].poll_minutes, 5);
    assert.equal(error.hidden, false);
    assert.match(error.textContent, /At least 15/);
    assert.equal(poll.attrs['aria-invalid'], 'true');
    fire(poll, 'input', { target: { value: '45' } });
    assert.equal(r.draft.calendar.feeds[0].poll_minutes, 45);
    assert.equal(error.hidden, true);
    assert.equal(poll.attrs['aria-invalid'], 'false');
    fire(poll, 'input', { target: { value: 'abc' } });
    assert.equal(r.draft.calendar.feeds[0].poll_minutes, 'abc');
    assert.equal(error.hidden, false);
    const name = find(r.el, (n) => n.attrs && n.attrs.id === 'feed-0-name')[0];
    fire(name, 'input', { target: { value: 'Home' } });
    assert.equal(r.draft.calendar.feeds[0].name, 'Home');
    assert.equal(byClass(r.rows()[0], 'feed-title')[0].textContent, 'Home');
  } finally { r.done(); }
});

test('an empty name is only flagged after the field was left or Save was tried', async () => {
  const r = await rig();
  try {
    const name = find(r.el, (n) => n.attrs && n.attrs.id === 'feed-0-name')[0];
    const error = find(r.el, (n) => n.attrs && n.attrs.id === 'feed-0-name-error')[0];
    fire(name, 'input', { target: { value: '' } });
    assert.equal(error.hidden, true);
    fire(name, 'blur');
    assert.equal(error.hidden, false);
    assert.equal(error.textContent, 'Enter a name.');
  } finally { r.done(); }
});

test('validate refuses incomplete rows, announces it, and focuses the first field with a problem', async () => {
  const r = await rig({ feeds: [feed(1)] });
  try {
    fire(button(r.el, 'Add calendar'), 'click');
    assert.equal(r.section.validate(), false);
    const summary = byClass(r.el, 'notice-error').find((n) => n.attrs.role === 'alert');
    assert.equal(summary.hidden, false);
    assert.match(summary.textContent, /One calendar needs fixing/);
    assert.deepEqual(visible(byClass(r.rows()[1], 'field-error')).map((n) => n.textContent), ['Enter a name.', 'Enter the calendar address.']);
    r.section.focusProblem();
    assert.equal(find(r.rows()[1], (n) => n.attrs && n.attrs.id === 'feed-1-name')[0].focused, true);
    fire(find(r.el, (n) => n.attrs && n.attrs.id === 'feed-1-name')[0], 'input', { target: { value: 'New' } });
    fire(find(r.el, (n) => n.attrs && n.attrs.id === 'feed-1-url')[0], 'input', { target: { value: 'webcal://cal.example.com/new.ics' } });
    assert.equal(r.section.validate(), true);
    assert.equal(summary.hidden, true);
  } finally { r.done(); }
});

test('the reserved amber is refused with a clear message and a shared colour only warns', async () => {
  const r = await rig({ feeds: [feed(1), feed(2)] });
  try {
    const warn = (i) => find(r.el, (n) => n.attrs && n.attrs.id === `feed-${i}-color-warn`)[0];
    const error = (i) => find(r.el, (n) => n.attrs && n.attrs.id === `feed-${i}-color-error`)[0];
    fire(find(r.el, (n) => n.attrs && n.attrs.id === 'feed-1-color')[0], 'input', { target: { value: '#4fc3f7' } });
    assert.equal(r.draft.calendar.feeds[1].color, '#4FC3F7');
    assert.equal(warn(0).hidden, false);
    assert.match(warn(0).textContent, /Same colour as Calendar 2/);
    assert.equal(warn(1).hidden, false);
    assert.equal(error(1).hidden, true);                              // a warning, not an error: Save stays possible
    assert.equal(r.section.validate(), true);
    fire(find(r.el, (n) => n.attrs && n.attrs.id === 'feed-1-color')[0], 'input', { target: { value: '#ffb000' } });
    assert.equal(error(1).hidden, false);
    assert.match(error(1).textContent, /alarm/);
    assert.equal(warn(1).hidden, true);
    assert.equal(r.section.validate(), false);
  } finally { r.done(); }
});

test('the sample pill takes the chosen colour and a readable text colour', async () => {
  const r = await rig({ feeds: [feed(1, { color: '#1A237E' })] });
  try {
    const pill = byClass(r.rows()[0], 'feed-pill')[0];
    assert.equal(pill.style.backgroundColor, '#1A237E');
    assert.equal(pill.style.color, '#FFFFFF');
    fire(find(r.el, (n) => n.attrs && n.attrs.id === 'feed-0-color')[0], 'input', { target: { value: '#dce775' } });
    assert.equal(pill.style.backgroundColor, '#DCE775');
    assert.equal(pill.style.color, '#000000');
  } finally { r.done(); }
});

test('the sample pill text follows the dimmed colour (common.dim_level of the draft)', async () => {
  const plain = await rig({ feeds: [feed(4)] });                    // #BA68C8
  try { assert.equal(byClass(plain.rows()[0], 'feed-pill')[0].style.color, '#000000'); } finally { plain.done(); }
  const dimmed = await rig({ feeds: [feed(4)], dim: 0.4 });
  try { assert.equal(byClass(dimmed.rows()[0], 'feed-pill')[0].style.color, '#FFFFFF'); } finally { dimmed.done(); }
});

test('Remove asks first; keeping it changes nothing, removing it takes the row out and says to save', async () => {
  let answer = false;
  const asked = [];
  const r = await rig({ feeds: [feed(1), feed(2)], confirm: async (options) => { asked.push(options); return answer; } });
  try {
    const remove = (i) => button(r.rows()[i], 'Remove');
    fire(remove(0), 'click');
    await settle();
    assert.equal(r.draft.calendar.feeds.length, 2);
    assert.match(asked[0].message, /Calendar 1/);
    answer = true;
    fire(remove(0), 'click');
    await settle();
    assert.deepEqual(r.draft.calendar.feeds.map((f) => f.id), ['f2']);
    assert.equal(r.rows().length, 1);
    assert.match(byClass(r.el, 'notice').find((n) => n.attrs.role === 'status' && !n.hidden).textContent, /Save to apply/);
  } finally { r.done(); }
});

test('Refresh now is only on for saved feeds that are on in both copies', async () => {
  const r = await rig({ feeds: [feed(1), feed(2, { enabled: false }), feed(3, { id: undefined })], saved: [feed(1), feed(2, { enabled: false })] });
  try {
    assert.deepEqual(r.rows().map((row) => button(row, 'Refresh now').disabled), [false, true, true]);
    assert.equal(button(r.el, 'Refresh all').disabled, false);
  } finally { r.done(); }
});

test('Refresh now posts to the feed route and says so; a 404 and a 409 are explained, not thrown', async () => {
  let status = 202;
  const r = await rig({ fetchAnswer: () => ({ status, body: status === 404 ? { error: { code: 'not_found', message: 'x' } } : status === 409 ? { error: { code: 'feed_disabled', message: 'x' } } : { ok: true, queued: 1 } }) });
  try {
    const note = () => byClass(r.el, 'notice').find((n) => n.attrs.role === 'status' && !n.hidden);
    fire(button(r.rows()[0], 'Refresh now'), 'click');
    await settle();
    assert.deepEqual(r.calls.map((c) => [c.method, c.url]), [['POST', '/api/calendar/feeds/f1/refresh']]);
    assert.match(note().textContent, /Checking Calendar 1 now/);
    status = 404;
    fire(button(r.rows()[0], 'Refresh now'), 'click');
    await settle();
    assert.match(note().textContent, /not on the TV any more/);
    status = 409;
    fire(button(r.rows()[0], 'Refresh now'), 'click');
    await settle();
    assert.match(note().textContent, /turned off/);
    assert.equal(note().classList.contains('notice-error'), true);
    assert.equal(button(r.rows()[0], 'Refresh now').disabled, false);              // the button is usable again
  } finally { r.done(); }
});

test('Refresh all posts once and reports how many are queued', async () => {
  const r = await rig({ feeds: [feed(1), feed(2)], fetchAnswer: () => ({ status: 202, body: { ok: true, queued: 2 } }) });
  try {
    fire(button(r.el, 'Refresh all'), 'click');
    await settle();
    assert.deepEqual(r.calls.map((c) => [c.method, c.url]), [['POST', '/api/calendar/refresh']]);
    assert.match(byClass(r.el, 'notice').find((n) => n.attrs.role === 'status' && !n.hidden).textContent, /Checking 2 calendars now/);
  } finally { r.done(); }
});

test('a refused Save is shown on its row, focused, and returned as text for the toast', async () => {
  const r = await rig({ feeds: [feed(1), feed(2)] });
  try {
    const text = r.section.handleSaveError({ status: 422, code: 'invalid', message: 'aod.calendar.feeds[1].poll_minutes: must be between 15 and 1440' });
    assert.equal(text, 'Not saved. Calendar 2: Must be between 15 and 1440.');
    const error = find(r.el, (n) => n.attrs && n.attrs.id === 'feed-1-poll_minutes-error')[0];
    assert.equal(error.hidden, false);
    assert.equal(error.textContent, 'Must be between 15 and 1440.');
    r.section.focusProblem();
    assert.equal(find(r.el, (n) => n.attrs && n.attrs.id === 'feed-1-poll_minutes')[0].focused, true);
    fire(find(r.el, (n) => n.attrs && n.attrs.id === 'feed-1-poll_minutes')[0], 'input', { target: { value: '60' } });
    assert.equal(error.hidden, true);                                                // editing the field clears the server message
    assert.equal(r.section.handleSaveError({ status: 422, code: 'invalid', message: 'aod.common.dim_level: must be between 0 and 1' }), '');
    assert.equal(r.section.handleSaveError({ status: 500, code: 'x', message: 'boom' }), '');
  } finally { r.done(); }
});

test('the addresses never reach the console', async () => {
  const seen = [];
  const keep = { log: console.log, warn: console.warn, error: console.error, info: console.info, debug: console.debug };
  for (const name of Object.keys(keep)) console[name] = (...args) => seen.push(args.join(' '));
  const r = await rig({ feeds: [feed(1)] });
  try {
    fire(button(r.rows()[0], 'Refresh now'), 'click');
    await settle();
    r.section.validate();
    r.section.handleSaveError({ status: 422, code: 'invalid', message: 'aod.calendar.feeds[0].url: must be http, https or webcal' });
  } finally {
    r.done();
    Object.assign(console, keep);
  }
  assert.deepEqual(seen.filter((line) => line.includes('cal.example.com')), []);
});
