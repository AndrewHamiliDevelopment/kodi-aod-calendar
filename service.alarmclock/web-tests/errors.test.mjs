import test from 'node:test';
import assert from 'node:assert/strict';
import { ApiError, ERROR_TEXT, describeError, isOffline, isUnauthorized } from '../resources/web/js/errors.js';

const REQUIRED = ['unauthorized', 'forbidden', 'bad_origin', 'rate_limited', 'payload_too_large', 'invalid', 'not_found', 'already_ringing', 'not_ringing', 'busy', 'offline'];

test('the table covers every code the UI must explain', () => {
  for (const code of REQUIRED) assert.ok(code in ERROR_TEXT, code);
});

test('describeError uses one table entry per code', () => {
  assert.match(describeError(new ApiError(401, 'unauthorized', 'Authentication required')), /sign in/i);
  assert.match(describeError(new ApiError(403, 'forbidden', 'Only LAN clients are allowed')), /local network|LAN/i);
  assert.match(describeError(new ApiError(403, 'bad_origin', 'Origin does not match Host')), /reload/i);
  assert.match(describeError(new ApiError(404, 'not_found', 'No such alarm')), /no longer exists|not found/i);
  assert.match(describeError(new ApiError(409, 'already_ringing', 'x')), /already/i);
  assert.match(describeError(new ApiError(409, 'not_ringing', 'x')), /no alarm is ringing/i);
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
