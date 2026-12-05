import test from 'node:test';
import assert from 'node:assert/strict';
import { createRefresher, REFRESH_MS, FOLLOW_MS, FOLLOW_LOOKS } from '../resources/web/js/claude_refresh.js';

const settle = async () => { for (let i = 0; i < 20; i++) await Promise.resolve(); };

// fake timers: fire() runs the one pending timer and reports its delay
function rig(options = {}) {
  const timers = [];
  let fetches = 0;
  let answer = { status: { fetching: false } };
  let failWith = null;
  let hidden = false;
  const seen = [];
  const problems = [];
  const refresher = createRefresher({
    fetchStatus: async () => {
      fetches += 1;
      if (failWith) throw failWith;
      return answer;
    },
    onData: (data) => seen.push(data),
    onError: (err) => problems.push(err),
    isHidden: () => hidden,
    setTimeout: (fn, ms) => { const t = { fn, ms, cleared: false }; timers.push(t); return t; },
    clearTimeout: (t) => { t.cleared = true; },
    ...options,
  });
  const pending = () => timers.filter((t) => !t.cleared && !t.fired);
  return {
    refresher, seen, problems, pending,
    get fetches() { return fetches; },
    set answer(value) { answer = value; },
    set failWith(value) { failWith = value; },
    set hidden(value) { hidden = value; },
    async fire() {
      const [t] = pending();
      t.fired = true;
      t.fn();
      await settle();
      return t.ms;
    },
  };
}

test('the constants are a modest interval, a quick follow-up and a few looks', () => {
  assert.equal(REFRESH_MS, 10000);
  assert.equal(FOLLOW_MS, 2000);
  assert.equal(FOLLOW_LOOKS, 5);
});

test('start reads at once and then every 10 seconds', async () => {
  const r = rig();
  r.refresher.start();
  await settle();
  assert.equal(r.fetches, 1);
  assert.equal(r.seen.length, 1);
  assert.equal(r.pending().length, 1);
  assert.equal(await r.fire(), 10000);
  assert.equal(r.fetches, 2);
  assert.equal(await r.fire(), 10000);
  assert.equal(r.fetches, 3);
});

test('start with a seed (the answer the caller just read) waits one interval before the first read', async () => {
  const r = rig();
  r.refresher.start({ seed: { status: { fetching: false } } });
  await settle();
  assert.equal(r.fetches, 0);
  assert.equal(r.pending().length, 1);
  assert.equal(await r.fire(), 10000);
  assert.equal(r.fetches, 1);
});

test('a seed that says a fetch is in flight is looked at again after 2 seconds', async () => {
  const r = rig();
  r.refresher.start({ seed: { status: { fetching: true } } });
  assert.equal(r.pending()[0].ms, 2000);
});

test('stop ends the timer and a late answer is dropped', async () => {
  let release;
  const r = rig({ fetchStatus: () => new Promise((resolve) => { release = () => resolve({ status: null }); }) });
  r.refresher.start();
  await settle();
  r.refresher.stop();
  release();
  await settle();
  assert.equal(r.seen.length, 0);
  assert.equal(r.pending().length, 0);
  assert.equal(r.refresher.running, false);
});

test('start twice reads once', async () => {
  const r = rig();
  r.refresher.start();
  r.refresher.start();
  await settle();
  assert.equal(r.fetches, 1);
  assert.equal(r.pending().length, 1);
});

test('a hidden page asks for nothing and keeps no timer; now() reads again when it is back', async () => {
  const r = rig();
  r.refresher.start();
  await settle();
  r.hidden = true;
  r.refresher.pause();
  assert.equal(r.pending().length, 0);
  assert.equal(r.fetches, 1);
  await r.refresher.now();
  assert.equal(r.fetches, 1);                       // still hidden: nothing is asked
  assert.equal(r.pending().length, 0);
  r.hidden = false;
  await r.refresher.now();
  assert.equal(r.fetches, 2);
  assert.equal(r.pending().length, 1);
});

test('a timer that fires while the page is hidden reads nothing and does not start another', async () => {
  const r = rig();
  r.refresher.start();
  await settle();
  r.hidden = true;
  await r.fire();
  assert.equal(r.fetches, 1);
  assert.equal(r.pending().length, 0);
});

test('while the service is fetching it looks again after 2 seconds, a few times, then falls back to the interval', async () => {
  const r = rig();
  r.answer = { status: { fetching: true } };
  r.refresher.start();
  await settle();
  const delays = [];
  for (let i = 0; i < FOLLOW_LOOKS + 2; i++) delays.push(await r.fire());
  assert.deepEqual(delays, [2000, 2000, 2000, 2000, 2000, 10000, 10000]);
  r.answer = { status: { fetching: false } };
  await r.fire();
  assert.equal(r.pending()[0].ms, 10000);
});

test('now({follow}) makes quick looks after a Save even when nothing is in flight', async () => {
  const r = rig();
  r.refresher.start();
  await settle();
  await r.refresher.now({ follow: 2 });
  assert.equal(r.fetches, 2);
  assert.equal(r.pending()[0].ms, 2000);
  assert.equal(await r.fire(), 2000);
  assert.equal(r.pending()[0].ms, 2000);
  assert.equal(await r.fire(), 2000);
  assert.equal(r.pending()[0].ms, 10000);
});

test('now() before start does nothing', async () => {
  const r = rig();
  await r.refresher.now();
  assert.equal(r.fetches, 0);
});

test('one request at a time', async () => {
  let release;
  let calls = 0;
  const r = rig({ fetchStatus: () => { calls += 1; return new Promise((resolve) => { release = () => resolve({ status: null }); }); } });
  r.refresher.start();
  await settle();
  r.refresher.now();
  r.refresher.now();
  await settle();
  assert.equal(calls, 1);
  release();
  await settle();
  assert.equal(r.seen.length, 1);
});

test('a failed read reports the error, keeps going and recovers', async () => {
  const r = rig();
  r.failWith = new Error('offline');
  r.refresher.start();
  await settle();
  assert.equal(r.problems.length, 1);
  assert.equal(r.seen.length, 0);
  assert.equal(r.pending().length, 1);
  r.failWith = null;
  assert.equal(await r.fire(), 10000);
  assert.equal(r.seen.length, 1);
});
