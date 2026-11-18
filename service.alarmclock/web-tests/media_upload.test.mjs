import test from 'node:test';
import assert from 'node:assert/strict';
import { createUploader } from '../resources/web/js/media_upload.js';

const deferred = () => {
  let resolve; let reject;
  const promise = new Promise((res, rej) => { resolve = res; reject = rej; });
  return { promise, resolve, reject };
};

function rig() {
  const prepares = new Map();         // file name -> deferred
  const begun = [];                   // {file, handle}
  const uploader = createUploader({
    prepare: (file) => { const d = deferred(); prepares.set(file.name, d); return d.promise; },
    begin: (prepared, file, onProgress) => {
      const sent = deferred();
      const handle = { aborted: false, promise: sent.promise, abort() { this.aborted = true; sent.reject(Object.assign(new Error('Cancelled'), { code: 'aborted' })); }, finish: (entry) => sent.resolve(entry), onProgress };
      begun.push({ file: file.name, handle, prepared });
      return handle;
    },
  });
  return { uploader, prepares, begun };
}
const tick = () => new Promise((resolve) => setImmediate(resolve));

test('a normal attempt prepares, uploads, resolves the entry and clears current', async () => {
  const { uploader, prepares, begun } = rig();
  const attempt = uploader.start({ name: 'a.png' });
  assert.equal(uploader.current, attempt);
  assert.equal(attempt.phase, 'preparing');
  prepares.get('a.png').resolve({ blob: 'A' });
  await tick();
  assert.equal(attempt.phase, 'uploading');
  assert.equal(begun.length, 1);
  begun[0].handle.finish({ id: 'x1' });
  assert.deepEqual((await attempt.promise).entry, { id: 'x1' });
  assert.equal(uploader.current, null);
});

test('cancel during prepare, then a second file: only the second uploads and it stays cancellable', async () => {
  const { uploader, prepares, begun } = rig();
  const a = uploader.start({ name: 'a.png' });
  a.cancel();
  const b = uploader.start({ name: 'b.png' });
  assert.equal(uploader.current, b);
  prepares.get('a.png').resolve({ blob: 'A' });                       // A finishes preparing late
  assert.deepEqual(await a.promise, { cancelled: true });
  assert.equal(begun.length, 0);                                       // A never uploads
  assert.equal(uploader.current, b);                                   // and A's cleanup did not clear B
  prepares.get('b.png').resolve({ blob: 'B' });
  await tick();
  assert.deepEqual(begun.map((x) => x.file), ['b.png']);
  b.cancel();                                                          // B is still cancellable
  assert.equal(begun[0].handle.aborted, true);
  await assert.rejects(b.promise, (err) => err.code === 'aborted');
  assert.equal(uploader.current, null);
});

test('cancel while uploading aborts that attempt only', async () => {
  const { uploader, prepares, begun } = rig();
  const a = uploader.start({ name: 'a.png' });
  prepares.get('a.png').resolve({});
  await tick();
  a.cancel();
  assert.equal(begun[0].handle.aborted, true);
  await assert.rejects(a.promise, (err) => err.code === 'aborted');
  const b = uploader.start({ name: 'b.png' });
  prepares.get('b.png').resolve({});
  await tick();
  assert.equal(begun[1].handle.aborted, false);
  begun[1].handle.finish({ id: 'b' });
  assert.equal((await b.promise).entry.id, 'b');
});

test('a failed prepare rejects and clears current; a late finish of an older attempt does not clear a newer one', async () => {
  const { uploader, prepares } = rig();
  const a = uploader.start({ name: 'a.png' });
  prepares.get('a.png').reject(new Error('not an image'));
  await assert.rejects(a.promise, /not an image/);
  assert.equal(uploader.current, null);
  const b = uploader.start({ name: 'b.png' });
  const c = uploader.start({ name: 'c.png' });
  prepares.get('b.png').reject(new Error('late'));
  await assert.rejects(b.promise, /late/);
  assert.equal(uploader.current, c);
});

test('progress goes to the hook of its own attempt', async () => {
  const { uploader, prepares, begun } = rig();
  const seen = [];
  uploader.start({ name: 'a.png' }, { onProgress: (l, t) => seen.push([l, t]) });
  prepares.get('a.png').resolve({});
  await tick();
  begun[0].handle.onProgress(5, 10);
  assert.deepEqual(seen, [[5, 10]]);
});
