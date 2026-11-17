import test from 'node:test';
import assert from 'node:assert/strict';
import { PLAYBACK_KEYS, OPTIONS, toBody, validatePlayback, readPlayback } from '../resources/web/js/playback_model.js';
import { BOUNDS } from '../resources/web/js/limits.js';

const saved = { resume_after_alarm: true, restore_volume: true, override_mute: true, yield_aod_to_playback: true, grace_minutes: 5 };

test('the five known keys, each with a plain-English explanation', () => {
  assert.deepEqual([...PLAYBACK_KEYS].sort(), Object.keys(saved).sort());
  for (const key of PLAYBACK_KEYS) {
    const option = OPTIONS.find((o) => o.key === key);
    assert.ok(option, key);
    assert.ok(option.label.length > 3 && option.hint.length > 20, key);
  }
});

test('toBody sends only the known keys, with grace as a number', () => {
  const body = toBody({ ...saved, grace_minutes: '12', extra: 1, version: 3 });
  assert.deepEqual(body, { ...saved, grace_minutes: 12 });
  assert.deepEqual(Object.keys(body).sort(), [...PLAYBACK_KEYS].sort());
});

test('readPlayback keeps only the known keys', () => {
  assert.deepEqual(readPlayback({ ...saved, junk: 1 }), saved);
  assert.deepEqual(readPlayback(null), null);
});

test('grace minutes use the server bounds', () => {
  assert.deepEqual(validatePlayback(saved), []);
  assert.deepEqual(validatePlayback({ ...saved, grace_minutes: '0' }), []);
  assert.deepEqual(validatePlayback({ ...saved, grace_minutes: String(BOUNDS.grace_minutes.max) }), []);
  for (const bad of ['', '-1', String(BOUNDS.grace_minutes.max + 1), '1.5', 'x']) {
    const errors = validatePlayback({ ...saved, grace_minutes: bad });
    assert.deepEqual(errors.map((e) => e.field), ['grace_minutes'], bad);
  }
  assert.match(validatePlayback({ ...saved, grace_minutes: '-1' })[0].message, /between 0 and 1440/);
});
