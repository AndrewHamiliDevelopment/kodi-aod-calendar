// Every browser module must at least load in Node (no DOM access at import time) so syntax errors fail fast here.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readdirSync } from 'node:fs';
import { fileURLToPath } from 'node:url';

const JS = fileURLToPath(new URL('../resources/web/js/', import.meta.url));

test('every module in js/ imports cleanly without a DOM', async () => {
  const names = readdirSync(JS).filter((n) => n.endsWith('.js')).sort();
  assert.ok(names.length >= 20, names.join(','));
  for (const name of names) await import(`../resources/web/js/${name}`);
});

test('the tab modules follow the mount/unmount contract', async () => {
  for (const name of ['display', 'alarms', 'sounds', 'playback_options']) {
    const tab = await import(`../resources/web/js/${name}.js`);
    assert.equal(typeof tab.mount, 'function', name);
    assert.equal(typeof tab.unmount, 'function', name);
    assert.equal(typeof tab.canLeave, 'function', name);
  }
  const { TABS } = await import('../resources/web/js/tabs.js');
  assert.deepEqual(TABS.map((t) => t.id), ['alarms', 'sounds', 'playback', 'display']);
  for (const tab of TABS) {
    assert.equal(typeof tab.label, 'string');
    assert.ok(tab.load === null || typeof tab.load === 'function');
  }
});

test('api.js exports the interface of the plan', async () => {
  const api = await import('../resources/web/js/api.js');
  for (const name of ['login', 'logout', 'getJson', 'sendJson', 'putRaw', 'setUnauthorizedHandler']) assert.equal(typeof api[name], 'function', name);
});
