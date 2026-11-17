import test from 'node:test';
import assert from 'node:assert/strict';
import { stateForConfirm } from '../resources/web/js/test_button.js';
import { testConfirmNeeded } from '../resources/web/js/alarm_form.js';

const never = () => new Promise(() => {});

test('a fresh state replaces a stale one: stale playing:false, fresh playing:true asks', async () => {
  let state = { playing: false };
  const status = { getState: () => state, refresh: async () => { state = { playing: true }; return state; } };
  const fresh = await stateForConfirm(status, 50);
  assert.equal(fresh.playing, true);
  assert.equal(testConfirmNeeded(fresh), true);
});

test('a fresh playing:false does not ask', async () => {
  const status = { getState: () => ({ playing: true }), refresh: async () => ({ playing: false }) };
  assert.equal(testConfirmNeeded(await stateForConfirm(status, 50)), false);
});

test('a refresh that does not answer in time is treated as unknown, so the confirm is shown', async () => {
  const status = { getState: () => ({ playing: false }), refresh: never };
  const started = Date.now();
  const result = await stateForConfirm(status, 30);
  assert.equal(result, null);
  assert.ok(Date.now() - started < 1000);
  assert.equal(testConfirmNeeded(result), true);
});

test('a refresh that fails (null answer or a throw) is unknown too', async () => {
  assert.equal(await stateForConfirm({ getState: () => ({ playing: false }), refresh: async () => null }, 50), null);
  assert.equal(await stateForConfirm({ getState: () => ({ playing: false }), refresh: async () => { throw new Error('x'); } }, 50), null);
  assert.equal(await stateForConfirm(null, 50), null);
});
