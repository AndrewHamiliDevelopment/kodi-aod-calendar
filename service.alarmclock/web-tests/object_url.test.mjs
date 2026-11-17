import test from 'node:test';
import assert from 'node:assert/strict';
import { createObjectUrlHolder } from '../resources/web/js/object_url.js';

function fakeUrl() {
  const api = { created: 0, revoked: [], live: new Set() };
  api.createObjectURL = (file) => { const u = `blob:${++api.created}`; api.live.add(u); return u; };
  api.revokeObjectURL = (u) => { api.revoked.push(u); api.live.delete(u); };
  return api;
}

test('every URL made is revoked: when replaced, released and never twice', () => {
  const api = fakeUrl();
  const holder = createObjectUrlHolder(api);
  assert.equal(holder.url(), null);
  const a = holder.set({});
  const b = holder.set({});
  assert.notEqual(a, b);
  assert.deepEqual(api.revoked, [a]);
  assert.equal(holder.url(), b);
  holder.release();
  holder.release();
  assert.deepEqual(api.revoked, [a, b]);
  assert.equal(api.live.size, 0);
  assert.equal(holder.url(), null);
});

test('set(null) only releases', () => {
  const api = fakeUrl();
  const holder = createObjectUrlHolder(api);
  holder.set({});
  assert.equal(holder.set(null), null);
  assert.equal(api.created, 1);
  assert.equal(api.live.size, 0);
});
