import test from 'node:test';
import assert from 'node:assert/strict';
import { signOut } from '../resources/web/js/signout.js';
import { actionButtons } from '../resources/web/js/status.js';
import { describeError, describeLoginError, ApiError } from '../resources/web/js/errors.js';

test('sign-out clears the TV preview before it ends the session', async () => {
  const order = [];
  let release;
  const gate = new Promise((resolve) => { release = resolve; });
  const done = signOut({
    flushTab: () => { order.push('flush:start'); return gate.then(() => order.push('flush:done')); },
    logout: async () => { order.push('logout'); },
  });
  await Promise.resolve();
  assert.deepEqual(order, ['flush:start']);       // logout waits for the clear
  release();
  await done;
  assert.deepEqual(order, ['flush:start', 'flush:done', 'logout']);
});

test('a stuck flush is given up after the timeout and sign-out still happens', async () => {
  const order = [];
  const timers = [];
  const done = signOut({
    flushTab: () => new Promise(() => {}),
    logout: async () => { order.push('logout'); },
    timeoutMs: 2000,
    setTimeout: (fn, ms) => { timers.push({ fn, ms }); return timers.length; },
    clearTimeout: () => {},
  });
  await Promise.resolve();
  assert.equal(timers[0].ms, 2000);
  assert.deepEqual(order, []);
  timers[0].fn();
  await done;
  assert.deepEqual(order, ['logout']);
});

test('failures in the flush or the logout never stop the sign-out', async () => {
  const order = [];
  await signOut({ flushTab: () => { throw new Error('x'); }, logout: async () => { order.push('logout'); throw new Error('gone'); } });
  assert.deepEqual(order, ['logout']);
  await signOut({ flushTab: undefined, logout: async () => { order.push('again'); } });
  assert.deepEqual(order, ['logout', 'again']);
});

test('a 401 on login is a wrong password, a 401 elsewhere is an ended session', () => {
  const unauthorized = new ApiError(401, 'unauthorized', 'Wrong password');
  assert.equal(describeLoginError(unauthorized), 'Wrong password. Try again.');
  assert.match(describeError(unauthorized), /session has ended/i);
  assert.match(describeLoginError(new ApiError(429, 'rate_limited', 'x', 30)), /30 seconds/);
  assert.match(describeLoginError(new ApiError(0, 'offline', 'x')), /reach/i);
});

test('a ringing alarm offers Snooze and Dismiss, a snoozed one only Cancel alarm, an idle one nothing', () => {
  assert.deepEqual(actionButtons('ringing'), { snooze: true, dismiss: true, cancel: false });
  assert.deepEqual(actionButtons('snoozed'), { snooze: false, dismiss: false, cancel: true });
  assert.deepEqual(actionButtons('idle'), { snooze: false, dismiss: false, cancel: false });
  assert.deepEqual(actionButtons(undefined), { snooze: false, dismiss: false, cancel: false });
});
