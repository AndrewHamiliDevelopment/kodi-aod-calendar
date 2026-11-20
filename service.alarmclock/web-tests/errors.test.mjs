import test from 'node:test';
import assert from 'node:assert/strict';
import { ApiError, ERROR_TEXT, describeError, describeLoginError, isOffline, isUnauthorized, unauthorizedNotice } from '../resources/web/js/errors.js';

const REQUIRED = ['unauthorized', 'forbidden', 'bad_origin', 'rate_limited', 'payload_too_large', 'invalid', 'not_found', 'already_ringing', 'not_ringing', 'busy', 'offline', 'unavailable'];

test('the table covers every code the UI must explain', () => {
  for (const code of REQUIRED) assert.ok(code in ERROR_TEXT, code);
});

test('describeError uses one table entry per code', () => {
  assert.match(describeError(new ApiError(401, 'unauthorized', 'Authentication required')), /sign in/i);
  assert.match(describeError(new ApiError(403, 'forbidden', 'Only LAN clients are allowed')), /local network|LAN/i);
  assert.match(describeError(new ApiError(403, 'bad_origin', 'Origin does not match Host')), /reload/i);
  assert.match(describeError(new ApiError(404, 'not_found', 'No such alarm')), /no longer exists|not found/i);
  assert.match(describeError(new ApiError(409, 'already_ringing', 'x')), /already/i);
  assert.equal(describeError(new ApiError(409, 'not_ringing', 'x')), 'No alarm is ringing or snoozed right now.');
  assert.match(describeError(new ApiError(413, 'payload_too_large', 'x')), /too large/i);
  assert.match(describeError(new ApiError(429, 'busy', 'x', 2)), /busy|shortly/i);
});

test('rate_limited shows Retry-After', () => {
  assert.match(describeError(new ApiError(429, 'rate_limited', 'x', 42)), /42 seconds/);
  assert.match(describeError(new ApiError(429, 'rate_limited', 'x', 1)), /1 second\b/);
  assert.match(describeError(new ApiError(429, 'rate_limited', 'x', null)), /later/);
});

test('invalid shows the server message with its field path', () => {
  const text = describeError(new ApiError(422, 'invalid', 'aod.digital.color: must be a #RRGGBB color'));
  assert.match(text, /aod\.digital\.color: must be a #RRGGBB color/);
});

test('network failures read as offline', () => {
  const err = new ApiError(0, 'offline', 'Failed to fetch');
  assert.equal(isOffline(err), true);
  assert.match(describeError(err), /reach|offline/i);
  assert.equal(isOffline(new ApiError(500, 'internal', 'x')), false);
  assert.equal(isUnauthorized(new ApiError(401, 'unauthorized', 'x')), true);
});

test('unknown codes fall back to the status, and non-ApiErrors never throw', () => {
  assert.match(describeError(new ApiError(500, 'internal', 'boom')), /500/);
  assert.match(describeError(new ApiError(418, 'teapot', 'short and stout')), /short and stout/);
  assert.equal(typeof describeError(new Error('x')), 'string');
  assert.equal(typeof describeError(null), 'string');
  assert.equal(typeof describeError(undefined), 'string');
});

// --- upload and sound codes (Task 23) -----------------------------------------------------------------------------

const UPLOAD_CODES = [
  'bad_magic', 'incomplete', 'too_small', 'bad_audio', 'bad_image', 'too_many_pixels', 'too_large', 'payload_too_large',
  'quota_exceeded', 'busy', 'length_required', 'unsupported_media_type', 'bad_extension', 'bad_length', 'bad_name', 'builtin',
  'offline', 'aborted', 'timeout', 'upload_interrupted', 'invalid', 'rate_limited', 'already_ringing', 'not_found',
];

test('every upload code has friendly text and none says undefined', () => {
  for (const code of UPLOAD_CODES) {
    assert.ok(code in ERROR_TEXT, code);
    for (const err of [new ApiError(422, code, 'server words', 3), new ApiError(0, code, '')]) {
      const text = describeError(err);
      assert.equal(typeof text, 'string', code);
      assert.ok(text.length > 8, code);
      assert.ok(!/undefined|null|\[object/i.test(text), `${code}: ${text}`);
    }
  }
});

test('upload error texts say what to do', () => {
  assert.match(describeError(new ApiError(422, 'bad_magic', 'x')), /does not look like|extension/i);
  assert.match(describeError(new ApiError(400, 'incomplete', 'x')), /interrupted|try again/i);
  assert.match(describeError(new ApiError(422, 'too_small', 'x')), /too small|short/i);
  assert.match(describeError(new ApiError(422, 'bad_audio', 'x')), /supported audio/i);
  assert.match(describeError(new ApiError(422, 'bad_image', 'x')), /image/i);
  assert.match(describeError(new ApiError(422, 'too_many_pixels', 'x')), /4096/);
  assert.match(describeError(new ApiError(422, 'too_many_pixels', 'x')), /16 million/);
  assert.match(describeError(new ApiError(413, 'too_large', 'x')), /20 MB/);
  assert.match(describeError(new ApiError(413, 'too_large', 'x')), /5 MB/);
  assert.match(describeError(new ApiError(413, 'payload_too_large', 'x')), /20 MB/);
  assert.match(describeError(new ApiError(413, 'quota_exceeded', 'x')), /delete|space/i);
  assert.match(describeError(new ApiError(429, 'busy', 'x', 2)), /shortly|busy/i);
  assert.match(describeError(new ApiError(411, 'length_required', 'x')), /size|reload/i);
  assert.match(describeError(new ApiError(415, 'unsupported_media_type', 'x')), /not supported|unsupported/i);
  assert.match(describeError(new ApiError(409, 'builtin', 'x')), /built-in/i);
  assert.match(describeError(new ApiError(0, 'aborted', '')), /cancel/i);
  assert.match(describeError(new ApiError(0, 'timeout', '')), /interrupted.*connection/i);
  assert.match(describeError(new ApiError(0, 'upload_interrupted', '')), /interrupted.*connection/i);
});

test('a 422 with a generic invalid code shows the server message', () => {
  assert.match(describeError(new ApiError(422, 'invalid', 'snooze_minutes: must be between 1 and 180')), /snooze_minutes: must be between 1 and 180/);
});

// --- server-side codes of the network and upload layers (R3-M6) --------------------------------------------------------

test('503, 400, 405, 415, 507, 421 and 502 have friendly texts', () => {
  assert.equal(describeError(new ApiError(503, 'service_unavailable', 'x')), 'The alarm clock is busy. Try again in a moment.');
  assert.match(describeError(new ApiError(400, 'bad_request', 'Invalid Host header')), /could not understand|reload/i);
  assert.match(describeError(new ApiError(405, 'method_not_allowed', 'x')), /does not support|reload/i);
  assert.match(describeError(new ApiError(415, 'unsupported_media_type', 'x')), /not supported/i);
  assert.equal(describeError(new ApiError(507, 'storage_full', 'The storage of this device is full')),
    'The storage for pictures and sounds is full. Delete something and try again.');
  assert.equal(describeError(new ApiError(421, 'bad_host', 'x')),
    'This address is not allowed. Add the name you use under the add-on setting "Extra host names".');
  assert.match(describeError(new ApiError(502, 'port_failed', 'x')), /display/i);
});

test('a 408 reads as a slow connection', () => {
  assert.match(describeError(new ApiError(408, 'request_timeout', 'x')), /too long|connection/i);
});

test('none of the new texts leaks the server message or says undefined', () => {
  for (const code of ['service_unavailable', 'bad_request', 'method_not_allowed', 'unsupported_media_type', 'storage_full', 'bad_host', 'port_failed']) {
    const text = describeError(new ApiError(500, code, 'SECRET server words'));
    assert.ok(text.length > 20, code);
    assert.ok(!/SECRET|undefined|null|\[object/.test(text), `${code}: ${text}`);
  }
});

test('the login screen says "Please sign in." only after a session that was signed in ended', () => {
  assert.equal(unauthorizedNotice(true), 'Please sign in.');
  assert.equal(unauthorizedNotice(false), '');
  assert.equal(unauthorizedNotice(undefined), '');
  assert.equal(describeLoginError(new ApiError(401, 'unauthorized', 'x')), 'Wrong password. Try again.');
});
