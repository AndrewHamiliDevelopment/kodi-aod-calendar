import test from 'node:test';
import assert from 'node:assert/strict';
import { errorFromParts, putRawXhr } from '../resources/web/js/api.js';
import { describeError } from '../resources/web/js/errors.js';

test('errorFromParts builds the ApiError the fetch path builds', () => {
  const err = errorFromParts(429, JSON.stringify({ error: { code: 'busy', message: 'Too many uploads' } }), '2');
  assert.equal(err.status, 429);
  assert.equal(err.code, 'busy');
  assert.equal(err.retryAfter, 2);
  assert.match(describeError(err), /shortly|busy/i);
  const plain = errorFromParts(502, '<html>bad gateway</html>', null);
  assert.equal(plain.code, 'http_502');
  assert.equal(plain.retryAfter, null);
  assert.equal(errorFromParts(422, JSON.stringify({ error: { code: 'bad_audio', message: 'x' } }), null).code, 'bad_audio');
  assert.equal(errorFromParts(400, '', null).code, 'http_400');
});

test('putRawXhr refuses a path that is not same-origin before touching the network', () => {
  const { promise } = putRawXhr('https://evil.example/x', { size: 1 }, 'audio/wav');
  return assert.rejects(promise, (err) => err.code === 'bad_path');
});
