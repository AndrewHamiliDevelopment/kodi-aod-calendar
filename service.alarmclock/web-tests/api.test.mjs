import test from 'node:test';
import assert from 'node:assert/strict';
import { errorFromParts, putRawXhr, setUnauthorizedHandler, getJsonTimeout } from '../resources/web/js/api.js';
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

// --- XHR upload path with a fake XMLHttpRequest ---------------------------------------------------------------------

class FakeXhr {
  constructor() { FakeXhr.last = this; this.l = {}; this.upload = { addEventListener: (t, f) => { this.up = f; } }; this.status = 0; this.responseText = ''; this.headers = {}; }
  open(method, url) { this.method = method; this.url = url; }
  setRequestHeader(k, v) { this.headers[k] = v; }
  addEventListener(t, f) { this.l[t] = f; }
  getResponseHeader(name) { return this.headers2 ? this.headers2[name] : null; }
  send(body) { this.body = body; }
  abort() { this.l.abort(); }
}

async function withFakeXhr(fn) {
  const before = globalThis.XMLHttpRequest;
  globalThis.XMLHttpRequest = FakeXhr;
  try { return await fn(); } finally { globalThis.XMLHttpRequest = before; }
}

test('putRawXhr: progress, success, and the request it makes', () => withFakeXhr(async () => {
  const seen = [];
  const { promise } = putRawXhr('/api/sounds/a%20b.wav', { size: 10 }, 'audio/wav', { onProgress: (a, b) => seen.push([a, b]) });
  const x = FakeXhr.last;
  assert.equal(x.method, 'PUT');
  assert.equal(x.url, '/api/sounds/a%20b.wav');
  assert.equal(x.headers['Content-Type'], 'audio/wav');
  x.up({ lengthComputable: true, loaded: 5, total: 10 });
  x.up({ lengthComputable: false, loaded: 1, total: 0 });
  assert.deepEqual(seen, [[5, 10]]);
  x.status = 201; x.responseText = '{"id":"z"}';
  x.l.load();
  assert.deepEqual(await promise, { id: 'z' });
}));

test('putRawXhr: a connection error or a timeout reads as an interrupted upload, not as offline', () => withFakeXhr(async () => {
  const a = putRawXhr('/api/sounds/a.wav', { size: 1 }, 'audio/wav');
  FakeXhr.last.l.error();
  await assert.rejects(a.promise, (e) => e.code === 'upload_interrupted' && /interrupted/i.test(describeError(e)));
  const b = putRawXhr('/api/sounds/a.wav', { size: 1 }, 'audio/wav');
  FakeXhr.last.l.timeout();
  await assert.rejects(b.promise, (e) => e.code === 'timeout' && /interrupted/i.test(describeError(e)));
}));

test('putRawXhr: abort rejects with aborted; a server error keeps its code; a 401 reaches the login handler', () => withFakeXhr(async () => {
  const a = putRawXhr('/api/sounds/a.wav', { size: 1 }, 'audio/wav');
  a.abort();
  await assert.rejects(a.promise, (e) => e.code === 'aborted');
  const b = putRawXhr('/api/sounds/a.wav', { size: 1 }, 'audio/wav');
  FakeXhr.last.status = 422; FakeXhr.last.responseText = '{"error":{"code":"bad_audio","message":"x"}}';
  FakeXhr.last.l.load();
  await assert.rejects(b.promise, (e) => e.code === 'bad_audio');
  let called = 0;
  setUnauthorizedHandler(() => { called += 1; });
  const c = putRawXhr('/api/sounds/a.wav', { size: 1 }, 'audio/wav');
  FakeXhr.last.status = 401; FakeXhr.last.responseText = '{"error":{"code":"unauthorized","message":"x"}}';
  FakeXhr.last.l.load();
  await assert.rejects(c.promise, (e) => e.status === 401);
  assert.equal(called, 1);
  setUnauthorizedHandler(null);
}));

// --- state poll timeout --------------------------------------------------------------------------------------------

function fakeFetch(handler) {
  const before = globalThis.fetch;
  globalThis.fetch = handler;
  return () => { globalThis.fetch = before; };
}

test('getJsonTimeout aborts a request that never settles and reports it as a failed (offline) request', async () => {
  let signalSeen = null;
  const restore = fakeFetch((url, options) => new Promise((resolve, reject) => {
    signalSeen = options.signal;
    options.signal.addEventListener('abort', () => reject(Object.assign(new Error('aborted'), { name: 'AbortError' })));
  }));
  try {
    const started = Date.now();
    await assert.rejects(getJsonTimeout('/api/state', 30), (e) => e.code === 'offline');
    assert.ok(Date.now() - started < 2000);
    assert.equal(signalSeen.aborted, true);
  } finally {
    restore();
  }
});

test('getJsonTimeout returns the answer and leaves no timer behind', async () => {
  const restore = fakeFetch(async () => new Response(JSON.stringify({ ok: 1 }), { status: 200, headers: { 'Content-Type': 'application/json' } }));
  try {
    assert.deepEqual(await getJsonTimeout('/api/state', 60000), { ok: 1 });   // a leaked 60 s timer would keep the test process alive
  } finally {
    restore();
  }
});
