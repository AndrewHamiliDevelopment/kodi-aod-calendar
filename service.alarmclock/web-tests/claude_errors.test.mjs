import test from 'node:test';
import assert from 'node:assert/strict';
import { scrub, mapInvalid, mapSaveError, describeTestError, GENERIC_REJECTED } from '../resources/web/js/claude_errors.js';
import { ApiError } from '../resources/web/js/errors.js';

const invalid = (message) => new ApiError(422, 'invalid', message);

test('a 422 lands on the field it names', () => {
  assert.deepEqual(mapInvalid(invalid('claude_bridge.url: must start with http:// or https://')),
    { field: 'url', text: 'The address must start with http:// or https://.' });
  assert.deepEqual(mapInvalid(invalid('claude_bridge.poll_seconds: must be an integer from 2 to 60')),
    { field: 'poll_seconds', text: 'The check interval must be an integer from 2 to 60.' });
  assert.equal(mapInvalid(invalid('claude_bridge.stale_after_seconds: must be at least twice poll_seconds (20)')).field, 'stale_after_seconds');
  assert.equal(mapInvalid(invalid('claude_bridge.token: must be at most 512 characters')).field, 'token');
});

test('the rules of the API have their own sentences', () => {
  assert.deepEqual(mapInvalid(invalid('token: send the token again when the url changes (the saved token is never sent to a new address)')),
    { field: 'token', text: 'The address changed, so enter the token again. The saved token is never sent to a new address.' });
  assert.deepEqual(mapInvalid(invalid('enabled: set the url and the token first')), { field: 'enabled', text: 'Enter the address and the token before turning this on.' });
  assert.deepEqual(mapInvalid(invalid('token: send a new token, omit it to keep the saved one, or use clear_token to remove it')),
    { field: 'token', text: 'Enter a new token, or leave the field empty to keep the saved one.' });
  assert.equal(mapInvalid(invalid('token: send the token too when you check a url that is not the saved one')).field, 'token');
});

test('a message that names no field of the form goes to the form', () => {
  assert.deepEqual(mapInvalid(invalid('something odd')), { field: 'form', text: 'Not saved. A value was not accepted.' });
  assert.equal(mapInvalid(invalid('clear_token: must be true or false')).field, 'form');
  assert.equal(mapInvalid(invalid('unknown field: has_token')).field, 'form');
  assert.equal(mapInvalid(new ApiError(422, 'invalid', '')).field, 'form');
});

test('mapSaveError: a 422 is field text, everything else is a sentence for the form that starts with Not saved', () => {
  assert.equal(mapSaveError(invalid('claude_bridge.url: must include a host name')).field, 'url');
  const offline = mapSaveError(new ApiError(0, 'offline', 'Failed to fetch'));
  assert.equal(offline.field, 'form');
  assert.match(offline.text, /^Not saved\. Cannot reach the alarm clock/);
  assert.match(mapSaveError(new ApiError(500, 'http_500', '')).text, /^Not saved\. The alarm clock had an internal error \(500\)/);
  assert.match(mapSaveError(new ApiError(429, 'rate_limited', '', 3)).text, /^Not saved\. Too many attempts\. Try again in 3 seconds/);
  assert.match(mapSaveError(new ApiError(403, 'forbidden', '')).text, /not on the local network/);
});

test('scrub refuses a text that holds a secret and leaves ordinary text alone', () => {
  assert.equal(scrub('bad value s3cret-token-9 here', ['s3cret-token-9']), GENERIC_REJECTED);
  assert.equal(scrub('fine text', ['s3cret-token-9']), 'fine text');
  assert.equal(scrub('contains ab', ['ab']), 'contains ab');           // a short value would match ordinary words: trusted to the server
  assert.equal(scrub('x', [null, undefined, 7, '']), 'x');
  assert.equal(scrub(undefined, []), '');
});

test('a server message that echoed the token would not be shown', () => {
  const token = 'tok-ABCDEF123456';
  assert.deepEqual(mapInvalid(invalid(`claude_bridge.token: ${token} is not valid`), [token]), { field: 'token', text: GENERIC_REJECTED });
  assert.equal(mapSaveError(new ApiError(500, 'http_500', `boom ${token}`), [token]).text.includes(token), false);
  assert.equal(mapSaveError(new ApiError(418, 'teapot', `short ${token}`), [token]).text.includes(token), false);
  assert.equal(describeTestError(new ApiError(418, 'teapot', `short ${token}`), [token]).text.includes(token), false);
});

test('a check that is already running (409) says to wait', () => {
  const found = describeTestError(new ApiError(409, 'busy', 'A bridge check is already running'));
  assert.equal(found.kind, 'busy');
  assert.match(found.text, /already running/);
});

test('a check that is too soon (429) says how long to wait, from Retry-After', () => {
  const found = describeTestError(new ApiError(429, 'rate_limited', 'x', 2));
  assert.deepEqual({ kind: found.kind, retryAfter: found.retryAfter }, { kind: 'rate_limited', retryAfter: 2 });
  assert.match(found.text, /Wait 2 seconds and try again/);
  assert.match(describeTestError(new ApiError(429, 'rate_limited', 'x', 1)).text, /Wait 1 second and try again/);
  assert.equal(describeTestError(new ApiError(429, 'rate_limited', 'x', null)).retryAfter, 2);            // no header: the 2 s gap of the server
  assert.equal(describeTestError(new ApiError(429, 'rate_limited', 'x', 0.2)).retryAfter, 1);
  assert.equal(describeTestError(new ApiError(429, 'rate_limited', 'x', 4.2)).retryAfter, 5);
});

test('no poller (503) says the service is not running, not the music wording', () => {
  const found = describeTestError(new ApiError(503, 'unavailable', 'The Claude status is not available'));
  assert.equal(found.kind, 'unavailable');
  assert.match(found.text, /service is not running on this device/);
  assert.doesNotMatch(found.text, /[Mm]usic/);
});

test('a refused check (422) names the field when it can', () => {
  const found = describeTestError(invalid('claude_bridge.url: must start with http:// or https://'));
  assert.deepEqual({ kind: found.kind, field: found.field }, { kind: 'invalid', field: 'url' });
  const other = describeTestError(invalid('odd'));
  assert.deepEqual({ kind: other.kind, field: other.field }, { kind: 'invalid', field: 'form' });
});

test('a lost connection and other failures use the shared sentences', () => {
  const found = describeTestError(new ApiError(0, 'offline', 'Failed to fetch'));
  assert.equal(found.kind, 'other');
  assert.match(found.text, /Cannot reach the alarm clock/);
  assert.match(describeTestError(new ApiError(500, 'http_500', '')).text, /internal error \(500\)/);
  assert.equal(describeTestError(null).kind, 'other');
});
