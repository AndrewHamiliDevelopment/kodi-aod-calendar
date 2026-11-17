import test from 'node:test';
import assert from 'node:assert/strict';
import { createPreviewSync } from '../resources/web/js/preview_sync.js';

function rig(overrides = {}) {
  const timers = [];
  let nextId = 1;
  let clock = 0;
  const sent = [];
  const warnings = [];
  const deferred = [];
  const send = overrides.send || ((body, opts) => {
    sent.push({ body, opts });
    return Promise.resolve();
  });
  const sync = createPreviewSync({
    send,
    onWarning: (w) => warnings.push(w),
    setTimeout: (fn, ms) => { const id = nextId++; timers.push({ id, fn, at: clock + ms, every: null }); return id; },
    clearTimeout: (id) => { const i = timers.findIndex((t) => t.id === id); if (i >= 0) timers.splice(i, 1); },
    setInterval: (fn, ms) => { const id = nextId++; timers.push({ id, fn, at: clock + ms, every: ms }); return id; },
    clearInterval: (id) => { const i = timers.findIndex((t) => t.id === id); if (i >= 0) timers.splice(i, 1); },
  });
  const advance = async (ms) => {
    const end = clock + ms;
    for (;;) {
      const due = timers.filter((t) => t.at <= end).sort((a, b) => a.at - b.at)[0];
      if (!due) break;
      clock = due.at;
      if (due.every) due.at += due.every; else timers.splice(timers.indexOf(due), 1);
      due.fn();
      await settle();
    }
    clock = end;
    await settle();
  };
  return { sync, sent, warnings, timers, advance, deferred };
}

const settle = async () => { for (let i = 0; i < 30; i++) await Promise.resolve(); };

test('edits are debounced by 300 ms and only the last draft is posted', async () => {
  const r = rig();
  r.sync.edit({ n: 1 });
  await r.advance(200);
  r.sync.edit({ n: 2 });
  await r.advance(299);
  assert.equal(r.sent.length, 0);
  await r.advance(1);
  assert.deepEqual(r.sent.map((s) => s.body), [{ aod: { n: 2 } }]);
});

test('the draft is re-posted every 30 s while edits are active, and never later than that', async () => {
  const r = rig();
  r.sync.edit({ n: 1 });
  await r.advance(300);
  assert.equal(r.sent.length, 1);
  await r.advance(30000);
  assert.equal(r.sent.length, 2);
  await r.advance(30000);
  assert.equal(r.sent.length, 3);
  assert.deepEqual(r.sent[2].body, { aod: { n: 1 } });
});

test('clear sends {"aod": null} with keepalive and stops the refresh', async () => {
  const r = rig();
  r.sync.edit({ n: 1 });
  await r.advance(300);
  r.sync.clear();
  await r.advance(0);
  assert.deepEqual(r.sent.at(-1).body, { aod: null });
  assert.equal(r.sent.at(-1).opts.keepalive, true);
  const count = r.sent.length;
  await r.advance(120000);
  assert.equal(r.sent.length, count);
  assert.equal(r.timers.length, 0);
});

test('clear cancels a pending debounced post and still clears the device', async () => {
  const r = rig();
  r.sync.edit({ n: 1 });
  r.sync.clear();
  await r.advance(1000);
  assert.deepEqual(r.sent.map((s) => s.body), [{ aod: null }]);
});

test('clear without any edit sends nothing', async () => {
  const r = rig();
  r.sync.clear();
  await r.advance(1000);
  assert.equal(r.sent.length, 0);
});

test('clear is ordered after a post that is still in flight', async () => {
  const order = [];
  let release;
  const gate = new Promise((resolve) => { release = resolve; });
  const r = rig({
    send: (body) => {
      order.push(JSON.stringify(body));
      return body.aod ? gate : Promise.resolve();
    },
  });
  r.sync.edit({ n: 1 });
  await r.advance(300);
  r.sync.clear();
  await settle();
  assert.deepEqual(order, ['{"aod":{"n":1}}']);
  release();
  await settle();
  assert.deepEqual(order, ['{"aod":{"n":1}}', '{"aod":null}']);
});

test('clear on unload does not wait: it is sent at once with keepalive', async () => {
  const order = [];
  const r = rig({ send: (body, opts) => { order.push([body, opts]); return new Promise(() => {}); } });
  r.sync.edit({ n: 1 });
  await r.advance(300);
  r.sync.clear({ unload: true });
  assert.deepEqual(order.at(-1), [{ aod: null }, { keepalive: true }]);
});

test('failures raise a warning and the next success clears it; editing is never blocked', async () => {
  let fail = true;
  const r = rig({ send: () => (fail ? Promise.reject(new Error('down')) : Promise.resolve()) });
  r.sync.edit({ n: 1 });
  await r.advance(300);
  assert.equal(r.warnings.length, 1);
  assert.ok(r.warnings[0] instanceof Error);
  fail = false;
  r.sync.edit({ n: 2 });
  await r.advance(300);
  assert.equal(r.warnings.at(-1), null);
});

test('active reports whether a draft is lit on the device', async () => {
  const r = rig();
  assert.equal(r.sync.active, false);
  r.sync.edit({});
  assert.equal(r.sync.active, true);
  r.sync.clear();
  assert.equal(r.sync.active, false);
});

test('a stalled post is aborted after 10 s, warns, and does not block the queue', async () => {
  const seen = [];
  const r = rig({
    send: (body, opts) => {
      seen.push({ body, opts });
      return seen.length === 1 ? new Promise(() => {}) : Promise.resolve();   // the first request never answers
    },
  });
  r.sync.edit({ n: 1 });
  await r.advance(300);
  assert.equal(seen.length, 1);
  assert.equal(seen[0].opts.signal.aborted, false);
  await r.advance(9999);
  assert.equal(seen[0].opts.signal.aborted, false);
  await r.advance(1);
  assert.equal(seen[0].opts.signal.aborted, true);
  assert.match(String(r.warnings.at(-1)), /timed out/);
  r.sync.clear();                       // would hang forever behind the stalled post without the timeout
  await r.advance(0);
  assert.deepEqual(seen.at(-1).body, { aod: null });
  assert.equal(r.warnings.at(-1), null);
});

test('the next refresh retries after a timeout', async () => {
  let calls = 0;
  const r = rig({ send: () => (++calls === 1 ? new Promise(() => {}) : Promise.resolve()) });
  r.sync.edit({ n: 1 });
  await r.advance(300 + 10000);
  assert.equal(calls, 1);
  await r.advance(20000);               // the 30 s refresh
  assert.equal(calls, 2);
  assert.equal(r.warnings.at(-1), null);
});
