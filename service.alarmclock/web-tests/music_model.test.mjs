import test from 'node:test';
import assert from 'node:assert/strict';
import {
  MUSIC_KEYS, MUSIC_DEFAULTS, OPTIONS, fromServer, isDirty, toBody, isUnavailable, describeMusicError, leaveMessage, saveFailureText, focusAfterSave,
} from '../resources/web/js/music_model.js';
import { ApiError, ERROR_TEXT } from '../resources/web/js/errors.js';

const ON = { aod_during_music: true, music_show_now_playing: true, music_show_cover_art: true };

test('the three keys, in the server order, with the server defaults', () => {
  assert.deepEqual([...MUSIC_KEYS], ['aod_during_music', 'music_show_now_playing', 'music_show_cover_art']);
  assert.deepEqual(MUSIC_DEFAULTS, { aod_during_music: false, music_show_now_playing: true, music_show_cover_art: false });
  assert.ok(Object.isFrozen(MUSIC_DEFAULTS) && Object.isFrozen(MUSIC_KEYS));
});

test('every option has a label and plain-English help', () => {
  assert.deepEqual(OPTIONS.map((o) => o.key), [...MUSIC_KEYS]);
  for (const option of OPTIONS) assert.ok(option.label.length > 5 && option.hint.length > 20, option.key);
  assert.equal(OPTIONS[0].label, 'Show the clock while music is playing');
  assert.equal(OPTIONS[1].label, 'Show title and artist');
  assert.equal(OPTIONS[2].label, 'Show cover art');
  assert.match(OPTIONS[0].hint, /video/i);
  assert.match(OPTIONS[0].hint, /screen ?saver/i);
});

test('fromServer keeps valid booleans and is not partial', () => {
  assert.deepEqual(fromServer(ON), { ...ON, partial: false });
  assert.deepEqual(fromServer({ aod_during_music: false, music_show_now_playing: false, music_show_cover_art: false }),
    { aod_during_music: false, music_show_now_playing: false, music_show_cover_art: false, partial: false });
});

test('fromServer falls back to the defaults for missing or invalid keys and marks the result partial', () => {
  assert.deepEqual(fromServer({}), { ...MUSIC_DEFAULTS, partial: true });
  assert.deepEqual(fromServer({ aod_during_music: true }), { aod_during_music: true, music_show_now_playing: true, music_show_cover_art: false, partial: true });
  assert.deepEqual(fromServer({ ...ON, music_show_cover_art: 'yes' }), { ...ON, music_show_cover_art: false, partial: true });
  for (const junk of [null, undefined, 5, 'x', [], true]) assert.deepEqual(fromServer(junk), { ...MUSIC_DEFAULTS, partial: true });
  assert.equal('extra' in fromServer({ ...ON, extra: 1 }), false);
});

test('isDirty compares the three keys only', () => {
  assert.equal(isDirty(ON, { ...ON }), false);
  assert.equal(isDirty(ON, { ...ON, partial: true, junk: 1 }), false);
  for (const key of MUSIC_KEYS) assert.equal(isDirty(ON, { ...ON, [key]: false }), true, key);
  assert.equal(isDirty(null, ON), false);
  assert.equal(isDirty(ON, null), false);
});

test('toBody sends exactly the three keys as booleans', () => {
  const body = toBody({ ...ON, partial: true, junk: 1, music_show_cover_art: 1 });
  assert.deepEqual(body, { aod_during_music: true, music_show_now_playing: true, music_show_cover_art: false });
  assert.deepEqual(Object.keys(body), [...MUSIC_KEYS]);
  assert.deepEqual(toBody({}), { aod_during_music: false, music_show_now_playing: false, music_show_cover_art: false });
  for (const value of Object.values(toBody(ON))) assert.equal(typeof value, 'boolean');
});

test('the 503 unavailable code is in the error table and explained plainly', () => {
  assert.ok('unavailable' in ERROR_TEXT);
  const err = new ApiError(503, 'unavailable', 'The add-on settings are not available');
  assert.equal(isUnavailable(err), true);
  assert.equal(describeMusicError(err), 'Music options are not available on this device');
  assert.equal(isUnavailable(new ApiError(500, 'internal', 'x')), false);
  assert.equal(isUnavailable(new ApiError(503, 'busy', 'x')), false);
  assert.equal(isUnavailable(null), false);
});

test('describeMusicError uses the shared table for the other failures', () => {
  assert.match(describeMusicError(new ApiError(422, 'invalid', 'music_show_cover_art: must be true or false')), /music_show_cover_art/);
  assert.match(describeMusicError(new ApiError(500, 'internal', 'boom')), /internal error \(500\)/);
  assert.match(describeMusicError(new ApiError(0, 'offline', 'x')), /Cannot reach/);
  assert.equal(describeMusicError(null), 'Something went wrong.');
});

test('leaveMessage names what is unsaved', () => {
  assert.match(leaveMessage(true, false), /display/i);
  assert.doesNotMatch(leaveMessage(true, false), /music/i);
  assert.match(leaveMessage(false, true), /music/i);
  assert.doesNotMatch(leaveMessage(false, true), /display/i);
  const both = leaveMessage(true, true);
  assert.match(both, /display/i);
  assert.match(both, /music/i);
  assert.match(both, /Leave without saving/);
});

test('a failed save explains itself, also for a 503 (the draft is kept, nothing is hidden)', () => {
  assert.equal(saveFailureText(new ApiError(503, 'unavailable', 'x')), 'Not saved. Music options are not available on this device');
  assert.match(saveFailureText(new ApiError(422, 'invalid', 'music_show_cover_art: must be true or false')), /^Not saved\. Not accepted: music_show_cover_art/);
  assert.match(saveFailureText(new ApiError(500, 'internal', 'boom')), /^Not saved\. .*internal error \(500\)/);
});

test('focus after a save follows the keyboard user and leaves everyone else alone', () => {
  assert.equal(focusAfterSave(true, true), 'status');
  assert.equal(focusAfterSave(true, false), 'error');
  assert.equal(focusAfterSave(false, true), null);
  assert.equal(focusAfterSave(false, false), null);
});
