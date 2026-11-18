import test from 'node:test';
import assert from 'node:assert/strict';
import { singleFlight } from '../resources/web/js/single_flight.js';

test('calls share the one in flight, and the next call starts afresh once it settled', async () => {
  let runs = 0;
  let release;
  const run = singleFlight(() => { runs += 1; return new Promise((resolve) => { release = () => resolve(runs); }); });
  const a = run();
  const b = run();
  assert.equal(a, b);
  assert.equal(runs, 1);
  release();
  assert.equal(await a, 1);
  const c = run();
  assert.notEqual(c, a);
  release();
  assert.equal(await c, 2);
});

test('a failed run does not block the next one', async () => {
  let n = 0;
  const run = singleFlight(async () => { n += 1; if (n === 1) throw new Error('x'); return n; });
  await assert.rejects(run());
  assert.equal(await run(), 2);
});
