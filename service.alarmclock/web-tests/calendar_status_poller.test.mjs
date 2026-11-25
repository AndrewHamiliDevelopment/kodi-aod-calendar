import test from 'node:test';
import assert from 'node:assert/strict';
import { createStatusPoller } from '../resources/web/js/calendar_status_poller.js';

const settle = async () => { for (let i = 0; i < 20; i++) await Promise.resolve(); };

// fake timers: run() fires the one pending timer and reports its delay
function rig(options = {}) {
  const timers = [];
  let fetches = 0;
  let answer = { feeds: [{ id: 'a', fetching: false }] };
  let failWith = null;
  let hidden = false;
  let active = true;
  const changes = [];
  const poller = createStatusPoller({
    fetchStatus: async () => {
      fetches += 1;
      if (failWith) throw failWith;
      return answer;
    },
    onChange: () => changes.push(poller.problem ? 'problem' : 'ok'),
    isActive: () => active,
    isHidden: () => hidden,
    setTimeout: (fn, ms) => { const t = { fn, ms, cleared: false }; timers.push(t); return t; },
    clearTimeout: (t) => { t.cleared = true; },
    ...options,
  });
  const pending = () => timers.filter((t) => !t.cleared && !t.fired);
  return {
    poller, changes, pending,
    get fetches() { return fetches; },
    set answer(value) { answer = value; },
    set failWith(value) { failWith = value; },
    set hidden(value) { hidden = value; },
    set active(value) { active = value; },
    async fire() {
      const [t] = pending();
      t.fired = true;
      t.fn();
      await settle();
      return t.ms;
    },
  };
}

test('start reads at once and then every 30 seconds', async () => {
  const r = rig();
  r.poller.start();
  await settle();
  assert.equal(r.fetches, 1);
  assert.equal(r.poller.loaded, true);
  assert.equal(r.poller.statuses.get('a').fetching, false);
  assert.equal(r.pending().length, 1);
  assert.equal(await r.fire(), 30000);
  assert.equal(r.fetches, 2);
  r.poller.stop();
  assert.equal(r.pending().length, 0);
});

test('while a feed is fetching it looks again after 3 seconds, at most ten times, then back to 30', async () => {
  const r = rig();
  r.answer = { feeds: [{ id: 'a', fetching: true }] };
  r.poller.start();
  await settle();
  const delays = [];
  for (let i = 0; i < 12; i++) delays.push(await r.fire());
  assert.deepEqual(delays.slice(0, 10), Array(10).fill(3000));
  assert.equal(delays[10], 30000);
  r.poller.stop();
});

test('pollNow reads at once and makes the asked number of quick follow-up looks', async () => {
  const r = rig();
  r.poller.start();
  await settle();
  await r.poller.pollNow({ follow: 2 });
  assert.equal(r.fetches, 2);
  assert.deepEqual([await r.fire(), await r.fire(), await r.fire()], [3000, 3000, 30000]);
  r.poller.stop();
});

test('it does not read while the page is hidden or the calendar settings are off screen, and picks up again', async () => {
  const r = rig();
  r.poller.start();
  await settle();
  r.hidden = true;
  await r.fire();
  assert.equal(r.fetches, 1);
  r.hidden = false;
  r.active = false;
  await r.fire();
  assert.equal(r.fetches, 1);
  r.active = true;
  await r.fire();
  assert.equal(r.fetches, 2);
  r.poller.stop();
});

test('a failed read keeps the last good answer, reports the problem, and the next read clears it', async () => {
  const r = rig();
  r.poller.start();
  await settle();
  r.failWith = Object.assign(new Error('x'), { status: 503, code: 'unavailable' });
  await r.fire();
  assert.equal(r.poller.problem.status, 503);
  assert.equal(r.poller.statuses.get('a').fetching, false);
  assert.equal(r.changes.at(-1), 'problem');
  r.failWith = null;
  await r.fire();
  assert.equal(r.poller.problem, null);
  assert.equal(r.changes.at(-1), 'ok');
  r.poller.stop();
});

test('reads never overlap: a pollNow during a read shares it', async () => {
  let release;
  let fetches = 0;
  const poller = createStatusPoller({
    fetchStatus: () => { fetches += 1; return new Promise((resolve) => { release = () => resolve({ feeds: [] }); }); },
    setTimeout: () => ({}), clearTimeout: () => {}, isHidden: () => false,
  });
  poller.start();
  const second = poller.pollNow();
  assert.equal(fetches, 1);
  release();
  await second;
  await settle();
  assert.equal(poller.loaded, true);
  poller.stop();
});

test('after stop nothing is reported and pollNow does nothing', async () => {
  const r = rig();
  r.poller.start();
  await settle();
  r.poller.stop();
  const before = r.changes.length;
  await r.poller.pollNow();
  assert.equal(r.fetches, 1);
  assert.equal(r.changes.length, before);
});
