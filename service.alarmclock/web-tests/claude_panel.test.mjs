// Drives the real createClaudePanel with the minimal fake DOM, a fake server and fake timers: the panel per status, the token
// rules, the request bodies, the check button and the refresh. Nothing here needs a browser or the network.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readdirSync, readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { installFakeDom, FakeElement } from './fake_dom.mjs';
import { ApiError } from '../resources/web/js/errors.js';

const settle = async () => { for (let i = 0; i < 40; i++) await Promise.resolve(); };
const TOKEN = 'tok-SECRET-0123456789';
const COUNTS = { working: 2, needs_you: 1, idle: 3, done: 0, failed: 0, stopped: 0 };
const OK_STATUS = {
  polling: 'active', display_open: true, fetching: false, result: 'ok', reason: null, message: null, http_status: 200,
  last_ok: '2026-12-02T10:15:04', last_attempt: '2026-12-02T10:15:04', stale: false, source: 'ok', source_code: null, counts: COUNTS, shows: 'ok',
};
const ON = { enabled: true, url: 'http://192.168.1.20:8787', has_token: true, poll_seconds: 5, stale_after_seconds: 30, status: OK_STATUS };
const NEW = { enabled: false, url: '', has_token: false, poll_seconds: 5, stale_after_seconds: 30, status: { ...OK_STATUS, polling: 'off', result: null, last_ok: null, last_attempt: null, counts: null, shows: null, source: 'unknown' } };

// --- helpers on the fake DOM -----------------------------------------------------------------------------------

function* walk(node) {
  if (!(node instanceof FakeElement)) return;
  yield node;
  for (const child of node.childNodes) yield* walk(child);
}
const find = (root, test_) => [...walk(root)].find(test_) || null;
const byId = (root, id) => find(root, (n) => n.attrs.id === id);
const byClass = (root, cls) => find(root, (n) => n.className.split(/\s+/).includes(cls));
const allByClass = (root, cls) => [...walk(root)].filter((n) => n.className.split(/\s+/).includes(cls));
const byText = (root, tag, text) => find(root, (n) => n.tagName === tag.toUpperCase() && n.textContent === text);
const fire = (el, type, extra = {}) => (el.listeners[type] || []).forEach((fn) => fn({ target: el, preventDefault() {}, ...extra }));
const click = (el) => fire(el, 'click');
const type = (el, value) => { el.value = value; fire(el, 'input'); };
const toggle = (el, checked) => { el.checked = checked; fire(el, 'change'); };
const visible = (el) => { for (let n = el; n; n = n.parentNode) if (n.hidden) return false; return true; };

/** Everything a person could read or a script could pick up from the tree: tags, classes, attributes, text and values. */
function dump(root) {
  return JSON.stringify([...walk(root)].map((n) => [n.tagName, n.className, n.attrs, n.dataset, n.textContent, n.value ?? null]));
}

/** A fake bridge-settings server: PUT merges like the real one, so the panel sees realistic answers. */
function makeServer(initial) {
  const state = { ...initial };
  const calls = [];
  const handlers = {};
  const merge = (body) => {
    for (const key of ['enabled', 'url', 'poll_seconds', 'stale_after_seconds']) if (key in body) state[key] = body[key];
    if (body.token) state.has_token = true;
    if (body.clear_token) state.has_token = false;
    return JSON.parse(JSON.stringify(state));
  };
  return {
    state, calls, handlers,
    api: {
      getJson: async (path) => {
        calls.push({ method: 'GET', path });
        return handlers.GET ? handlers.GET() : JSON.parse(JSON.stringify(state));
      },
      sendJson: async (method, path, body) => {
        calls.push({ method, path, body: JSON.parse(JSON.stringify(body)) });
        const handler = handlers[method];
        if (handler) return handler(body);
        if (method === 'PUT') return merge(body);
        return { ok: true, reason: null, message: null, http_status: 200, source: 'ok', source_code: null, counts: COUNTS, elapsed_ms: 38 };
      },
    },
    puts: () => calls.filter((c) => c.method === 'PUT'),
    gets: () => calls.filter((c) => c.method === 'GET'),
    posts: () => calls.filter((c) => c.method === 'POST'),
  };
}

function fakeTimers() {
  const timers = [];
  const pending = () => timers.filter((t) => !t.cleared && !t.fired);
  return {
    setTimeout: (fn, ms) => { const t = { fn, ms, cleared: false }; timers.push(t); return t; },
    clearTimeout: (t) => { t.cleared = true; },
    pending,
    async fire(ms) {
      const t = pending().find((entry) => entry.ms === ms);
      assert.ok(t, `no pending timer of ${ms} ms (have ${pending().map((e) => e.ms)})`);
      t.fired = true;
      t.fn();
      await settle();
    },
  };
}

async function rig(initial = ON, { confirm = async () => true } = {}) {
  const restore = installFakeDom();
  const handlers = {};
  const realAdd = globalThis.document.addEventListener;
  const realRemove = globalThis.document.removeEventListener;
  globalThis.document.addEventListener = (t, fn) => { (handlers[t] = handlers[t] || []).push(fn); realAdd(t, fn); };
  globalThis.document.removeEventListener = (t, fn) => { handlers[t] = (handlers[t] || []).filter((f) => f !== fn); realRemove(t, fn); };
  const { createClaudePanel } = await import('../resources/web/js/claude_panel.js');
  const server = makeServer(initial);
  const timers = fakeTimers();
  const samples = [];
  const toasts = [];
  const confirms = [];
  const ctx = {
    toast: (text, kind) => toasts.push([text, kind]),
    confirm: async (options) => { confirms.push(options); return confirm(options); },
  };
  const panel = createClaudePanel({ ctx, onSample: (id) => samples.push(id), api: server.api, timers: { setTimeout: timers.setTimeout, clearTimeout: timers.clearTimeout }, now: () => new Date(2026, 11, 2, 10, 20, 0) });
  await panel.load();
  await settle();
  const root = panel.el;
  const q = {
    root, panel, server, timers, samples, toasts, confirms, handlers,
    enabled: byId(root, 'claude-enabled'), url: byId(root, 'claude-url'), token: byId(root, 'claude-token'),
    poll: byId(root, 'claude-poll_seconds'), stale: byId(root, 'claude-stale_after_seconds'), sample: byId(root, 'claude-sample'),
    form: byId(root, 'claude-form'),
    headline: byClass(root, 'claude-status-headline'),
    tokenSaved: byClass(root, 'claude-token-saved-row'), tokenEntry: byClass(root, 'claude-token-entry'),
    save: find(root, (n) => n.tagName === 'BUTTON' && n.textContent === 'Save'),
    discard: find(root, (n) => n.tagName === 'BUTTON' && n.textContent === 'Discard'),
    check: find(root, (n) => n.tagName === 'BUTTON' && /^(Check connection|Checking\.\.\.)/.test(n.textContent)),
    result: byId(root, 'claude-test-result'),
    err: (name) => byId(root, `claude-${name}-error`),
    stateText: find(root, (n) => n.className.split(/\s+/).includes('bar-state')),
    submit: () => fire(q.form, 'submit'),
    restore,
  };
  return q;
}

// --- the panel per status ---------------------------------------------------------------------------------------

const cases = [
  ['no poller', { ...ON, status: null }, /service is not running on this device/],
  ['off', { ...NEW }, /^Off\./],
  ['needs setup', { ...NEW, enabled: true, status: { ...NEW.status, polling: 'needs_setup', reason: 'invalid_config', message: 'Enter the bridge URL and the token first.' } }, /^Needs setup/],
  ['waiting', { ...ON, status: { ...OK_STATUS, polling: 'waiting', display_open: false, result: null, counts: null, last_ok: null, last_attempt: null, shows: null } }, /^On, waiting for the clock to open/],
  ['active and ok', ON, /^Asking the bridge every 5 seconds while the clock is shown\. The last check worked\.$/],
  ['the bridge source is down', { ...ON, status: { ...OK_STATUS, result: 'source', source: 'error', source_code: 'command_timeout', shows: 'source', counts: { ...COUNTS, working: 0, needs_you: 0, idle: 0 } } }, /own source has nothing usable/],
  ['a failed check', { ...ON, status: { ...OK_STATUS, result: 'error', reason: 'unauthorized', message: 'The bridge rejected the token (HTTP 401). Check the token.', shows: 'offline', http_status: 401 } }, /The last check failed\./],
];

for (const [name, payload, headline] of cases) {
  test(`the status block for: ${name}`, async () => {
    const r = await rig(payload);
    try {
      assert.match(r.headline.textContent, headline);
      assert.equal(r.headline.getAttribute('role'), 'status');
      assert.equal(visible(r.headline), true);
    } finally { r.panel.destroy(); r.restore(); }
  });
}

test('the status block shows the counts, the last good time, the problem sentence and what the TV shows', async () => {
  const r = await rig({ ...ON, status: { ...OK_STATUS, result: 'error', reason: 'misdirected_host', message: "The bridge refused the Host header (HTTP 421). The bridge's allowedHosts must list exactly this host:port: 192.168.1.20:8787", shows: 'offline' } });
  try {
    const rows = Object.fromEntries(allByClass(r.root, 'claude-status-row').map((row) => [row.children[0].textContent, row.children[1].textContent]));
    assert.equal(rows['Last good answer'], '10:15:04 today');
    assert.match(rows.Problem, /allowedHosts must list exactly this host:port: 192\.168\.1\.20:8787/);
    assert.match(rows['The TV shows'], /offline/);
    const counts = allByClass(r.root, 'claude-counts')[0].children.map((li) => li.textContent);
    assert.deepEqual(counts, ['Needs you1', 'Failed0', 'Working2', 'Done0', 'Idle3', 'Stopped0']);
  } finally { r.panel.destroy(); r.restore(); }
});

test('the panel has a heading, the help (aliases live on the bridge, plain http on the LAN, counts and aliases only) and the preview sample menu', async () => {
  const r = await rig();
  try {
    assert.equal(byClass(r.root, 'claude-body') !== null, true);
    assert.equal(find(r.root, (n) => n.tagName === 'H2').textContent, 'Claude status');
    const text = [...walk(r.root)].map((n) => n.textContent).join(' ');
    assert.match(text, /Project aliases are set up on the bridge itself, not here/);
    assert.match(text, /Plain http on your home network is the supported way, and nothing here is exposed to the internet/);
    assert.match(text, /only counts and short project names \(aliases\)/);
    assert.deepEqual(r.sample.children.map((o) => o.value), ['needs_you', 'failed', 'working', 'idle', 'unknown', 'offline']);
  } finally { r.panel.destroy(); r.restore(); }
});

test('every field has a visible label bound to it, and a hint or error tied with aria-describedby', async () => {
  const r = await rig();
  try {
    for (const input of [r.enabled, r.url, r.token, r.poll, r.stale, r.sample]) {
      const id = input.attrs.id;
      assert.ok(find(r.root, (n) => n.tagName === 'LABEL' && n.attrs.for === id && n.textContent.length > 3), `label for ${id}`);
    }
    for (const input of [r.enabled, r.url, r.token, r.poll, r.stale]) {
      for (const ref of input.attrs['aria-describedby'].split(' ')) assert.ok(byId(r.root, ref), `${input.attrs.id} -> ${ref}`);
    }
    assert.equal(r.token.attrs.type, 'password');
    assert.equal(r.token.attrs.autocomplete, 'new-password');
  } finally { r.panel.destroy(); r.restore(); }
});

// --- the token never comes back ---------------------------------------------------------------------------------

test('a saved token is never put in the field: it says a token is saved, with Replace and Clear', async () => {
  const r = await rig({ ...ON, token: TOKEN });                   // even a server that leaked the token would not get it into the page
  try {
    assert.equal(r.token.value, '');
    assert.equal(visible(r.tokenSaved), true);
    assert.equal(visible(r.tokenEntry), false);
    assert.match(r.tokenSaved.textContent, /A token is saved\. It is never shown again\./);
    assert.ok(byText(r.root, 'button', 'Replace token'));
    assert.ok(byText(r.root, 'button', 'Clear token'));
    assert.equal(dump(r.root).includes(TOKEN), false);
  } finally { r.panel.destroy(); r.restore(); }
});

test('with no token saved the field is shown, empty, with no way to keep a saved token', async () => {
  const r = await rig(NEW);
  try {
    assert.equal(visible(r.tokenEntry), true);
    assert.equal(visible(r.tokenSaved), false);
    assert.equal(r.token.value, '');
    assert.equal(visible(byText(r.root, 'button', 'Keep the saved token')), false);
  } finally { r.panel.destroy(); r.restore(); }
});

test('after a Save the token is nowhere: not in the field, the tree, the toasts, the samples or later requests', async () => {
  const r = await rig(NEW);
  try {
    toggle(r.enabled, true);
    type(r.url, 'http://192.168.1.20:8787');
    type(r.token, TOKEN);
    assert.equal(r.token.value, TOKEN);
    r.submit();
    await settle();
    assert.deepEqual(r.server.puts().map((c) => c.body), [{ enabled: true, url: 'http://192.168.1.20:8787', token: TOKEN }]);
    assert.equal(r.token.value, '');
    assert.equal(visible(r.tokenSaved), true);
    const everything = [dump(r.root), JSON.stringify(r.toasts), JSON.stringify(r.samples), JSON.stringify(r.confirms)].join('\n');
    assert.equal(everything.includes(TOKEN), false);
    const later = r.server.calls.slice(r.server.calls.indexOf(r.server.puts()[0]) + 1);
    assert.equal(JSON.stringify(later).includes(TOKEN), false);
  } finally { r.panel.destroy(); r.restore(); }
});

test('no Claude module touches storage, cookies, the address bar or the console (the token and the address stay out of them)', () => {
  const dir = fileURLToPath(new URL('../resources/web/js/', import.meta.url));
  const names = readdirSync(dir).filter((name) => /^claude_.*\.js$/.test(name));
  assert.ok(names.length >= 10, names.join(','));
  for (const name of names) {
    const text = readFileSync(dir + name, 'utf8');
    for (const [what, pattern] of [['web storage', /(?:local|session)Storage|indexedDB/], ['cookies', /document\.cookie/], ['the address bar', /\blocation\b|history\.(?:push|replace)State/],
      ['the console', /\bconsole\./], ['a data attribute', /\bdataset\b/], ['a token in a value attribute', /setAttribute\(\s*['"]value['"]/]]) {
      assert.equal(pattern.test(text), false, `${name} uses ${what}`);
    }
  }
});

test('a refused Save keeps what the user typed, token included, and the error text has no token', async () => {
  const r = await rig(NEW);
  try {
    r.server.handlers.PUT = async () => { throw new ApiError(422, 'invalid', 'claude_bridge.url: must include a host name'); };
    toggle(r.enabled, true);
    type(r.url, 'http://x');
    type(r.token, TOKEN);
    r.submit();
    await settle();
    assert.equal(r.token.value, TOKEN);                           // kept so it need not be typed again
    assert.equal(r.url.value, 'http://x');
    assert.equal(r.enabled.checked, true);
    assert.equal(r.err('url').textContent, 'The address must include a host name.');
    assert.equal(visible(r.err('url')), true);
    assert.equal(r.url.getAttribute('aria-invalid'), 'true');
    assert.equal(r.url.focused, true);
    const texts = [...walk(r.root)].map((n) => n.textContent).join('\n');
    assert.equal(texts.includes(TOKEN), false);
  } finally { r.panel.destroy(); r.restore(); }
});

// --- request bodies: merge semantics ----------------------------------------------------------------------------

test('changing only a number sends only that number: the saved token is kept by omitting it', async () => {
  const r = await rig();
  try {
    type(r.poll, '10');
    assert.equal(r.save.disabled, false);
    r.submit();
    await settle();
    assert.deepEqual(r.server.puts().map((c) => c.body), [{ poll_seconds: 10 }]);
    assert.equal('token' in r.server.puts()[0].body, false);
    assert.deepEqual(r.server.puts()[0].path, '/api/claude-bridge');
  } finally { r.panel.destroy(); r.restore(); }
});

test('the PUT body never carries has_token, status or clear_token', async () => {
  const r = await rig();
  try {
    toggle(r.enabled, false);
    type(r.poll, '9');
    type(r.stale, '90');
    r.submit();
    await settle();
    const body = r.server.puts()[0].body;
    assert.deepEqual(body, { enabled: false, poll_seconds: 9, stale_after_seconds: 90 });
    for (const key of ['has_token', 'status', 'clear_token', 'token', 'url']) assert.equal(key in body, false, key);
  } finally { r.panel.destroy(); r.restore(); }
});

test('turning it off and clearing the address is one request', async () => {
  const r = await rig();
  try {
    toggle(r.enabled, false);
    type(r.url, '');
    r.submit();
    await settle();
    assert.deepEqual(r.server.puts().map((c) => c.body), [{ enabled: false, url: '' }]);
    assert.equal(r.err('url').hidden, true);
  } finally { r.panel.destroy(); r.restore(); }
});

test('clearing the address of a bridge that is still on is refused before any request, with a way out', async () => {
  const r = await rig();
  try {
    type(r.url, '');
    r.submit();
    await settle();
    assert.equal(r.server.puts().length, 0);
    assert.match(r.err('url').textContent, /Enter the address of the bridge, or turn Claude status off/);
    assert.equal(r.url.focused, true);
  } finally { r.panel.destroy(); r.restore(); }
});

// --- the address and the token go together ----------------------------------------------------------------------

test('changing the address asks for the token again, and Save is refused without it', async () => {
  const r = await rig();
  try {
    assert.equal(visible(r.tokenEntry), false);
    type(r.url, 'http://192.168.1.21:8787');
    assert.equal(visible(r.tokenEntry), true);
    assert.equal(visible(byText(r.root, 'button', 'Keep the saved token')), false);        // no way to keep a token that cannot be used
    const note = byId(r.root, 'claude-token-note');
    assert.equal(visible(note), true);
    assert.match(note.textContent, /address changed, so enter the token again/);
    r.token.focused = false;
    r.submit();
    await settle();
    assert.equal(r.server.puts().length, 0);
    assert.match(r.err('token').textContent, /enter the token again/);
    assert.equal(r.token.focused, true);
    type(r.token, TOKEN);
    r.submit();
    await settle();
    assert.deepEqual(r.server.puts().map((c) => c.body), [{ url: 'http://192.168.1.21:8787', token: TOKEN }]);
    assert.equal(r.token.value, '');
    assert.equal(visible(r.tokenSaved), true);
  } finally { r.panel.destroy(); r.restore(); }
});

test('putting the old address back puts the token field away again and drops what was typed', async () => {
  const r = await rig();
  try {
    type(r.url, 'http://192.168.1.21:8787');
    type(r.token, TOKEN);
    type(r.url, 'HTTP://192.168.1.20:8787/');                        // the same address, written differently
    assert.equal(visible(r.tokenEntry), false);
    assert.equal(r.token.value, '');
    assert.equal(r.save.disabled, true);
  } finally { r.panel.destroy(); r.restore(); }
});

test('the server asking for the token again (422) lands on the token field', async () => {
  const r = await rig();
  try {
    r.server.handlers.PUT = async () => { throw new ApiError(422, 'invalid', 'token: send the token again when the url changes (the saved token is never sent to a new address)'); };
    type(r.url, 'http://192.168.1.21:8787');
    type(r.token, TOKEN);
    r.submit();
    await settle();
    assert.equal(r.err('url').textContent, '');
    assert.match(byId(r.root, 'claude-token-error').textContent, /enter the token again/);
  } finally { r.panel.destroy(); r.restore(); }
});

test('Replace token shows the field with a Cancel; the typed token is sent alone', async () => {
  const r = await rig();
  try {
    click(byText(r.root, 'button', 'Replace token'));
    assert.equal(visible(r.tokenEntry), true);
    assert.equal(r.token.focused, true);
    assert.equal(visible(byText(r.root, 'button', 'Keep the saved token')), true);
    type(r.token, TOKEN);
    assert.equal(r.save.disabled, false);
    r.submit();
    await settle();
    assert.deepEqual(r.server.puts().map((c) => c.body), [{ token: TOKEN }]);
    assert.equal(visible(r.tokenSaved), true);
  } finally { r.panel.destroy(); r.restore(); }
});

test('Keep the saved token puts the field away and drops what was typed', async () => {
  const r = await rig();
  try {
    click(byText(r.root, 'button', 'Replace token'));
    type(r.token, TOKEN);
    click(byText(r.root, 'button', 'Keep the saved token'));
    assert.equal(r.token.value, '');
    assert.equal(visible(r.tokenSaved), true);
    assert.equal(r.save.disabled, true);
  } finally { r.panel.destroy(); r.restore(); }
});

test('a token with a space is refused on the page, and nothing is sent', async () => {
  const r = await rig(NEW);
  try {
    toggle(r.enabled, true);
    type(r.url, 'http://192.168.1.20:8787');
    type(r.token, 'has space');
    r.submit();
    await settle();
    assert.equal(r.server.puts().length, 0);
    assert.match(byId(r.root, 'claude-token-error').textContent, /no spaces/);
  } finally { r.panel.destroy(); r.restore(); }
});

// --- clear token ------------------------------------------------------------------------------------------------

test('Clear token asks first, then turns the bridge off and removes the token in one request', async () => {
  const r = await rig();
  try {
    click(byText(r.root, 'button', 'Clear token'));
    await settle();
    assert.equal(r.confirms.length, 1);
    assert.match(r.confirms[0].message, /Claude status is turned off/);
    assert.deepEqual(r.server.puts().map((c) => c.body), [{ clear_token: true, enabled: false }]);
    assert.equal(r.enabled.checked, false);
    assert.equal(visible(r.tokenEntry), true);                       // a new token can be entered
    assert.equal(r.token.focused, true);
    assert.match(r.stateText.textContent, /^Token cleared\. Claude status is off until you turn it on again with a new token\./);
    assert.equal(r.samples[r.samples.length - 1], null);              // the preview line goes with it
  } finally { r.panel.destroy(); r.restore(); }
});

test('Clear token on a bridge that is already off sends only clear_token', async () => {
  const r = await rig({ ...ON, enabled: false });
  try {
    click(byText(r.root, 'button', 'Clear token'));
    await settle();
    assert.deepEqual(r.server.puts().map((c) => c.body), [{ clear_token: true }]);
    assert.doesNotMatch(r.confirms[0].message, /turned off/);
  } finally { r.panel.destroy(); r.restore(); }
});

test('Clear token does nothing when the question is answered No', async () => {
  const r = await rig(ON, { confirm: async () => false });
  try {
    click(byText(r.root, 'button', 'Clear token'));
    await settle();
    assert.equal(r.server.puts().length, 0);
    assert.equal(visible(r.tokenSaved), true);
  } finally { r.panel.destroy(); r.restore(); }
});

test('turning it on after the token was cleared needs a new token, said on the page', async () => {
  const r = await rig();
  try {
    click(byText(r.root, 'button', 'Clear token'));
    await settle();
    toggle(r.enabled, true);
    r.submit();
    await settle();
    assert.equal(r.server.puts().length, 1);                          // only the clear: the second Save was refused here
    assert.match(byId(r.root, 'claude-token-error').textContent, /Enter the token of the bridge/);
  } finally { r.panel.destroy(); r.restore(); }
});

// --- limits ----------------------------------------------------------------------------------------------------

test('the number fields show their ranges and the offline limit must be twice the interval', async () => {
  const r = await rig();
  try {
    assert.match(byId(r.root, 'claude-poll_seconds-hint').textContent, /^2 to 60\./);
    assert.match(byId(r.root, 'claude-stale_after_seconds-hint').textContent, /^10 to 300, and at least twice the interval above\./);
    assert.equal(r.poll.attrs.min, '2');
    assert.equal(r.poll.attrs.max, '60');
    assert.equal(r.stale.attrs.min, '10');
    assert.equal(r.stale.attrs.max, '300');
    type(r.poll, '20');
    r.submit();
    await settle();
    assert.equal(r.server.puts().length, 0);
    assert.match(r.err('stale_after_seconds').textContent, /at least twice the check interval, so at least 40 seconds/);
    assert.equal(r.stale.focused, true);
    type(r.stale, '40');
    assert.equal(r.err('stale_after_seconds').hidden, true);
    r.submit();
    await settle();
    assert.deepEqual(r.server.puts().map((c) => c.body), [{ poll_seconds: 20, stale_after_seconds: 40 }]);
  } finally { r.panel.destroy(); r.restore(); }
});

test('out-of-range numbers are named on their own field', async () => {
  const r = await rig();
  try {
    type(r.poll, '1');
    type(r.stale, '301');
    r.submit();
    await settle();
    assert.match(r.err('poll_seconds').textContent, /whole number from 2 to 60/);
    assert.match(r.err('stale_after_seconds').textContent, /whole number from 10 to 300/);
    assert.equal(r.poll.focused, true);
    assert.equal(r.server.puts().length, 0);
  } finally { r.panel.destroy(); r.restore(); }
});

// --- saving: states, errors, focus ---------------------------------------------------------------------------------

test('Save and Discard follow the unsaved state, and Discard puts everything back', async () => {
  const r = await rig();
  try {
    assert.equal(r.save.disabled, true);
    assert.equal(r.discard.disabled, true);
    assert.equal(r.panel.dirty(), false);
    assert.equal(r.stateText.textContent, 'No unsaved changes');
    type(r.url, 'http://192.168.1.99:8787');
    type(r.token, TOKEN);
    type(r.poll, '12');
    assert.equal(r.panel.dirty(), true);
    assert.equal(r.stateText.textContent, 'Unsaved changes. Save to apply them.');
    click(r.discard);
    assert.equal(r.url.value, 'http://192.168.1.20:8787');
    assert.equal(r.poll.value, '5');
    assert.equal(r.token.value, '');
    assert.equal(r.panel.dirty(), false);
    assert.equal(r.save.disabled, true);
  } finally { r.panel.destroy(); r.restore(); }
});

test('typing a token alone makes the panel dirty (the Display tab asks before leaving)', async () => {
  const r = await rig();
  try {
    click(byText(r.root, 'button', 'Replace token'));
    assert.equal(r.panel.dirty(), false);
    type(r.token, 'x');
    assert.equal(r.panel.dirty(), true);
  } finally { r.panel.destroy(); r.restore(); }
});

test('a Save in flight locks the form and a second Save is ignored; then the saved note is shown', async () => {
  const r = await rig();
  let release;
  r.server.handlers.PUT = (body) => new Promise((resolve) => { release = () => resolve({ ...ON, poll_seconds: body.poll_seconds, stale_after_seconds: 30 }); });
  try {
    type(r.poll, '9');
    r.submit();
    await settle();
    r.submit();
    await settle();
    assert.equal(r.server.puts().length, 1);
    assert.equal(find(r.root, (n) => n.tagName === 'FIELDSET' && n.className === 'lock').disabled, true);
    assert.equal(r.save.disabled, true);
    release();
    await settle();
    assert.equal(r.stateText.textContent, 'Saved.');
    assert.equal(r.poll.value, '9');
    assert.equal(find(r.root, (n) => n.tagName === 'FIELDSET' && n.className === 'lock').disabled, false);
  } finally { r.panel.destroy(); r.restore(); }
});

test('a lost connection keeps the form and says so above the buttons, with focus there', async () => {
  const r = await rig();
  try {
    r.server.handlers.PUT = async () => { throw new ApiError(0, 'offline', 'Failed to fetch'); };
    type(r.poll, '9');
    r.submit();
    await settle();
    const box = byClass(r.root, 'notice-error');
    assert.equal(visible(box), true);
    assert.match(box.textContent, /^Not saved\. Cannot reach the alarm clock/);
    assert.equal(box.getAttribute('role'), 'alert');
    assert.equal(box.focused, true);
    assert.equal(r.poll.value, '9');
    assert.equal(r.panel.dirty(), true);
  } finally { r.panel.destroy(); r.restore(); }
});

test('a 422 for the switch lands under the switch', async () => {
  const r = await rig(NEW);
  try {
    r.server.handlers.PUT = async () => { throw new ApiError(422, 'invalid', 'enabled: set the url and the token first'); };
    toggle(r.enabled, true);
    type(r.url, 'http://192.168.1.20:8787');
    type(r.token, TOKEN);
    r.submit();
    await settle();
    assert.equal(r.err('enabled').textContent, 'Enter the address and the token before turning this on.');
    assert.equal(r.enabled.focused, true);
  } finally { r.panel.destroy(); r.restore(); }
});

test('an edit clears the refused-request message of that field only', async () => {
  const r = await rig();
  try {
    r.server.handlers.PUT = async () => { throw new ApiError(422, 'invalid', 'claude_bridge.poll_seconds: must be an integer from 2 to 60'); };
    type(r.poll, '9');
    r.submit();
    await settle();
    assert.equal(visible(r.err('poll_seconds')), true);
    type(r.stale, '60');
    assert.equal(visible(r.err('poll_seconds')), true);
    type(r.poll, '10');
    assert.equal(visible(r.err('poll_seconds')), false);
  } finally { r.panel.destroy(); r.restore(); }
});

test('loading: a failed load shows an error with Retry, and Retry loads the panel', async () => {
  const restore = installFakeDom();
  try {
    const { createClaudePanel } = await import('../resources/web/js/claude_panel.js');
    let fail = true;
    const api = { getJson: async () => { if (fail) throw new ApiError(0, 'offline', 'x'); return ON; }, sendJson: async () => ({}) };
    const timers = fakeTimers();
    const panel = createClaudePanel({ ctx: {}, api, timers: { setTimeout: timers.setTimeout, clearTimeout: timers.clearTimeout } });
    const first = panel.load();
    assert.match(panel.el.textContent, /Loading Claude status/);
    await first;
    const alert = byClass(panel.el, 'notice-error');
    assert.equal(alert.getAttribute('role'), 'alert');
    assert.match(alert.textContent, /^Could not load the Claude status settings\. Cannot reach the alarm clock/);
    fail = false;
    click(byText(panel.el, 'button', 'Retry'));
    await settle();
    assert.ok(byId(panel.el, 'claude-url'));
    assert.equal(byId(panel.el, 'claude-url').value, 'http://192.168.1.20:8787');
    panel.destroy();
  } finally { restore(); }
});

// --- the preview sample -----------------------------------------------------------------------------------------

test('the preview sample follows the switch and the menu', async () => {
  const r = await rig(NEW);
  try {
    assert.equal(r.samples[r.samples.length - 1], null);             // off: no line in the preview
    toggle(r.enabled, true);
    assert.equal(r.samples[r.samples.length - 1], 'needs_you');
    r.sample.value = 'offline';
    fire(r.sample, 'change');
    assert.equal(r.samples[r.samples.length - 1], 'offline');
    toggle(r.enabled, false);
    assert.equal(r.samples[r.samples.length - 1], null);
    click(r.discard);
    assert.equal(r.samples[r.samples.length - 1], null);
  } finally { r.panel.destroy(); r.restore(); }
});

test('a saved, enabled bridge shows the sample line from the start', async () => {
  const r = await rig();
  try {
    assert.equal(r.samples[r.samples.length - 1], 'needs_you');
  } finally { r.panel.destroy(); r.restore(); }
});

// --- Check connection --------------------------------------------------------------------------------------------

test('Check connection with nothing changed posts an empty body and shows the answer in a polite live region', async () => {
  const r = await rig();
  try {
    assert.equal(r.result.getAttribute('role'), 'status');
    click(r.check);
    await settle();
    assert.deepEqual(r.server.posts().map((c) => [c.path, c.body]), [['/api/claude-bridge/test', {}]]);
    assert.equal(byClass(r.result, 'claude-test-headline').textContent, 'Connected: the bridge answered in 38 ms.');
    assert.equal(r.result.textContent.includes('1 needs you, 2 working, 3 idle'), true);
  } finally { r.panel.destroy(); r.restore(); }
});

test('the button is off while the check runs, then rests for 2 seconds', async () => {
  const r = await rig();
  let release;
  r.server.handlers.POST = () => new Promise((resolve) => { release = () => resolve({ ok: true, source: 'ok', counts: COUNTS, elapsed_ms: 10 }); });
  try {
    click(r.check);
    await settle();
    assert.equal(r.check.disabled, true);
    assert.equal(r.check.textContent, 'Checking...');
    assert.equal(r.result.textContent, 'Checking the bridge...');
    click(r.check);
    await settle();
    assert.equal(r.server.posts().length, 1);
    release();
    await settle();
    assert.equal(r.check.disabled, true);                           // the server allows one check per 2 s
    assert.equal(r.check.textContent, 'Check connection');
    await r.timers.fire(1000);
    assert.equal(r.check.disabled, true);
    await r.timers.fire(1000);
    assert.equal(r.check.disabled, false);
  } finally { r.panel.destroy(); r.restore(); }
});

test('Check connection sends the form: a new address with the typed token, nothing saved', async () => {
  const r = await rig();
  try {
    type(r.url, 'http://192.168.1.21:8787');
    type(r.token, TOKEN);
    click(r.check);
    await settle();
    assert.deepEqual(r.server.posts().map((c) => c.body), [{ url: 'http://192.168.1.21:8787', token: TOKEN }]);
    assert.equal(r.server.puts().length, 0);
    assert.equal(r.token.value, TOKEN);                              // still the user's, still not stored
    assert.equal(dump(r.result).includes(TOKEN), false);
  } finally { r.panel.destroy(); r.restore(); }
});

test('Check connection for a new address without the token is explained on the token field and sends nothing', async () => {
  const r = await rig();
  try {
    type(r.url, 'http://192.168.1.21:8787');
    click(r.check);
    await settle();
    assert.equal(r.server.posts().length, 0);
    assert.equal(r.token.focused, true);
    assert.match(byId(r.root, 'claude-token-error').textContent, /To check a new address, enter the token as well/);
    assert.match(r.result.textContent, /To check a new address, enter the token as well/);
  } finally { r.panel.destroy(); r.restore(); }
});

test('Check connection with a malformed address says so on the address field', async () => {
  const r = await rig();
  try {
    type(r.url, 'bridge.local');
    click(r.check);
    await settle();
    assert.equal(r.server.posts().length, 0);
    assert.match(r.err('url').textContent, /Write the address like http:\/\/192\.168\.1\.20:8787/);
    assert.equal(r.url.focused, true);
  } finally { r.panel.destroy(); r.restore(); }
});

test('a failed check shows the reason and the fixed sentence; a 421 names the host and port to list', async () => {
  const r = await rig();
  try {
    const message = "The bridge refused the Host header (HTTP 421). The bridge's allowedHosts must list exactly this host:port: 192.168.1.20:8787";
    r.server.handlers.POST = async () => ({ ok: false, reason: 'misdirected_host', message, http_status: 421, source: null, source_code: null, counts: null, elapsed_ms: 20 });
    click(r.check);
    await settle();
    assert.equal(byClass(r.result, 'claude-test-headline').textContent, 'Could not connect.');
    assert.match(r.result.textContent, /allowedHosts must list exactly this host:port: 192\.168\.1\.20:8787/);
    assert.equal(byClass(r.result, 'claude-test-headline').className.includes('claude-tone-error'), true);
  } finally { r.panel.destroy(); r.restore(); }
});

test('a TLS error says plain http on a trusted LAN is the supported mode', async () => {
  const r = await rig();
  try {
    r.server.handlers.POST = async () => ({ ok: false, reason: 'tls_error', message: 'The secure connection failed (the certificate is not trusted or does not match the host).', http_status: null });
    click(r.check);
    await settle();
    assert.match(r.result.textContent, /Plain http on a trusted home network is the supported way/);
  } finally { r.panel.destroy(); r.restore(); }
});

test('a working check of a bridge whose own source is down is a warning, not a success', async () => {
  const r = await rig();
  try {
    r.server.handlers.POST = async () => ({ ok: true, source: 'error', source_code: 'command_timeout', counts: null, elapsed_ms: 14 });
    click(r.check);
    await settle();
    assert.equal(byClass(r.result, 'claude-test-headline').className.includes('claude-tone-warn'), true);
    assert.match(r.result.textContent, /reports an error \(command_timeout\)/);
    assert.match(r.result.textContent, /status unknown/);
  } finally { r.panel.destroy(); r.restore(); }
});

test('409: another check is running; the answer is friendly and the button comes back', async () => {
  const r = await rig();
  try {
    r.server.handlers.POST = async () => { throw new ApiError(409, 'busy', 'A bridge check is already running'); };
    click(r.check);
    await settle();
    assert.match(r.result.textContent, /A check is already running\. Wait for it to finish, then try again\./);
    await r.timers.fire(1000);
    await r.timers.fire(1000);
    assert.equal(r.check.disabled, false);
  } finally { r.panel.destroy(); r.restore(); }
});

test('429: it says how long to wait and counts down on the button', async () => {
  const r = await rig();
  try {
    r.server.handlers.POST = async () => { throw new ApiError(429, 'rate_limited', 'wait', 3); };
    click(r.check);
    await settle();
    assert.match(r.result.textContent, /Wait 3 seconds and try again/);
    assert.equal(r.check.disabled, true);
    assert.equal(r.check.textContent, 'Check connection (3)');
    await r.timers.fire(1000);
    assert.equal(r.check.textContent, 'Check connection (2)');
    await r.timers.fire(1000);
    await r.timers.fire(1000);
    assert.equal(r.check.disabled, false);
    assert.equal(r.check.textContent, 'Check connection');
  } finally { r.panel.destroy(); r.restore(); }
});

test('503: no poller on this device is explained, not shown as a bridge failure', async () => {
  const r = await rig({ ...ON, status: null });
  try {
    r.server.handlers.POST = async () => { throw new ApiError(503, 'unavailable', 'The Claude status is not available'); };
    click(r.check);
    await settle();
    assert.match(r.result.textContent, /service is not running on this device/);
    assert.doesNotMatch(r.result.textContent, /Could not connect/);
  } finally { r.panel.destroy(); r.restore(); }
});

test('a lost connection during a check is a plain sentence', async () => {
  const r = await rig();
  try {
    r.server.handlers.POST = async () => { throw new ApiError(0, 'offline', 'Failed to fetch'); };
    click(r.check);
    await settle();
    assert.match(r.result.textContent, /Cannot reach the alarm clock/);
  } finally { r.panel.destroy(); r.restore(); }
});

test('a 422 for the check names the field', async () => {
  const r = await rig();
  try {
    r.server.handlers.POST = async () => { throw new ApiError(422, 'invalid', 'url: must start with http:// or https://'); };
    click(r.check);
    await settle();
    assert.equal(r.err('url').textContent, 'The address must start with http:// or https://.');
    assert.equal(r.url.focused, true);
  } finally { r.panel.destroy(); r.restore(); }
});

test('the check button is off while a Save is in flight', async () => {
  const r = await rig();
  let release;
  r.server.handlers.PUT = () => new Promise((resolve) => { release = () => resolve(ON); });
  try {
    type(r.poll, '9');
    r.submit();
    await settle();
    assert.equal(r.check.disabled, true);
    click(r.check);
    await settle();
    assert.equal(r.server.posts().length, 0);
    release();
    await settle();
    assert.equal(r.check.disabled, false);
  } finally { r.panel.destroy(); r.restore(); }
});

// --- refreshing the status -------------------------------------------------------------------------------------------

test('opening the panel reads the settings once; the status is read again every 10 seconds', async () => {
  const r = await rig();
  try {
    assert.equal(r.server.gets().length, 1);
    assert.deepEqual(r.timers.pending().map((t) => t.ms), [10000]);
    r.server.handlers.GET = async () => ({ ...ON, status: { ...OK_STATUS, counts: { ...COUNTS, working: 7 } } });
    await r.timers.fire(10000);
    assert.equal(r.server.gets().length, 2);
    const working = allByClass(r.root, 'claude-counts')[0].children[2].textContent;
    assert.equal(working, 'Working7');
  } finally { r.panel.destroy(); r.restore(); }
});

test('a refresh changes the status block only: what the user is typing stays', async () => {
  const r = await rig();
  try {
    type(r.url, 'http://typing.local');
    type(r.poll, '12');
    r.server.handlers.GET = async () => ({ ...ON, url: 'http://changed-elsewhere:1', poll_seconds: 7, status: { ...OK_STATUS, polling: 'waiting' } });
    await r.timers.fire(10000);
    assert.equal(r.url.value, 'http://typing.local');
    assert.equal(r.poll.value, '12');
    assert.match(r.headline.textContent, /^On, waiting/);
  } finally { r.panel.destroy(); r.restore(); }
});

test('a failed read keeps the last status, says so with a retry, and recovers', async () => {
  const r = await rig();
  try {
    r.server.handlers.GET = async () => { throw new ApiError(0, 'offline', 'x'); };
    await r.timers.fire(10000);
    const problem = find(byClass(r.root, 'claude-status-problem'), (n) => n.tagName === 'P');
    assert.match(problem.textContent, /^Could not read the status\. Cannot reach the alarm clock/);
    assert.equal(visible(problem), true);
    assert.match(r.headline.textContent, /The last check worked\./);       // the last good status is still there
    r.server.handlers.GET = async () => ({ ...ON });
    click(byText(r.root, 'button', 'Check the status again'));
    await settle();
    assert.equal(visible(problem), false);
  } finally { r.panel.destroy(); r.restore(); }
});

test('a Save reads the status again at once, and quickly a few times', async () => {
  const r = await rig();
  try {
    type(r.poll, '9');
    r.submit();
    await settle();
    assert.equal(r.server.gets().length, 2);
    assert.deepEqual(r.timers.pending().map((t) => t.ms), [2000]);
  } finally { r.panel.destroy(); r.restore(); }
});

test('refresh stops when the page is hidden and starts again when it is back', async () => {
  const r = await rig();
  try {
    globalThis.document.hidden = true;
    r.handlers.visibilitychange.forEach((fn) => fn());
    assert.equal(r.timers.pending().length, 0);
    const reads = r.server.gets().length;
    globalThis.document.hidden = false;
    r.handlers.visibilitychange.forEach((fn) => fn());
    await settle();
    assert.equal(r.server.gets().length, reads + 1);
    assert.equal(r.timers.pending().length, 1);
  } finally { globalThis.document.hidden = false; r.panel.destroy(); r.restore(); }
});

test('destroy stops the refresh, the timers and the visibility listener, and drops the field', async () => {
  const r = await rig();
  try {
    type(r.token, TOKEN);
    r.panel.destroy();
    assert.equal(r.timers.pending().length, 0);
    assert.equal((r.handlers.visibilitychange || []).length, 0);
    assert.equal(r.token.value, '');
    const reads = r.server.gets().length;
    r.handlers.visibilitychange = [];
    await settle();
    assert.equal(r.server.gets().length, reads);
  } finally { r.restore(); }
});

test('a status read that comes back during a Save is ignored', async () => {
  const r = await rig();
  let release;
  r.server.handlers.PUT = () => new Promise((resolve) => { release = () => resolve({ ...ON, poll_seconds: 9 }); });
  try {
    type(r.poll, '9');
    r.submit();
    await settle();
    r.server.handlers.GET = async () => ({ ...ON, status: { ...OK_STATUS, polling: 'waiting' } });
    await r.timers.fire(10000);
    assert.match(r.headline.textContent, /^Asking the bridge/);
    release();
    await settle();
  } finally { r.panel.destroy(); r.restore(); }
});
