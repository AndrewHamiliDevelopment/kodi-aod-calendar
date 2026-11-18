import test from 'node:test';
import assert from 'node:assert/strict';
import {
  fitWithin, sniffImage, downscaleImage, prepareImage, extensionForType, ImageError, TARGET_MAX,
} from '../resources/web/js/images.js';
import { IMAGE_LIMITS, IMAGE_TARGET } from '../resources/web/js/limits.js';

test('fitWithin never upscales and keeps the aspect ratio', () => {
  assert.deepEqual(fitWithin(3840, 2160, 1920, 1080), { w: 1920, h: 1080 });
  assert.deepEqual(fitWithin(1000, 500, 1920, 1080), { w: 1000, h: 500 });
  assert.deepEqual(fitWithin(1000, 4000, 1920, 1080), { w: 270, h: 1080 });
});

test('fitWithin: exact fit, landscape, portrait, tiny and extreme shapes', () => {
  assert.deepEqual(fitWithin(1920, 1080, 1920, 1080), { w: 1920, h: 1080 });
  assert.deepEqual(fitWithin(1921, 1080, 1920, 1080), { w: 1920, h: 1079 });
  assert.deepEqual(fitWithin(3000, 2000, 1920, 1080), { w: 1620, h: 1080 });
  assert.deepEqual(fitWithin(2000, 3000, 1920, 1080), { w: 720, h: 1080 });
  assert.deepEqual(fitWithin(1, 1, 1920, 1080), { w: 1, h: 1 });
  assert.deepEqual(fitWithin(10000, 1, 1920, 1080), { w: 1920, h: 1 });
  assert.deepEqual(fitWithin(1, 10000, 1920, 1080), { w: 1, h: 1080 });
  assert.deepEqual(fitWithin(8000, 6000, 1920, 1080), { w: 1440, h: 1080 });
});

test('fitWithin returns the same size for anything already inside the box', () => {
  for (const [w, h] of [[1, 1], [640, 480], [1919, 1079], [1920, 1], [1, 1080]]) {
    assert.deepEqual(fitWithin(w, h, 1920, 1080), { w, h });
  }
});

test('fitWithin never exceeds the box (rounding)', () => {
  for (let w = 1900; w < 4100; w += 37) {
    for (let h = 700; h < 4100; h += 53) {
      const r = fitWithin(w, h, 1920, 1080);
      assert.ok(r.w >= 1 && r.h >= 1 && r.w <= 1920 && r.h <= 1080, `${w}x${h} -> ${r.w}x${r.h}`);
    }
  }
});

test('fitWithin with zero, negative, NaN, infinite or non-numeric input gives 0 x 0', () => {
  const zero = { w: 0, h: 0 };
  for (const [w, h, mw, mh] of [[0, 10, 5, 5], [10, 0, 5, 5], [-1, 10, 5, 5], [10, -1, 5, 5], [NaN, 10, 5, 5], [10, NaN, 5, 5],
    [Infinity, 10, 5, 5], [10, 10, 0, 5], [10, 10, 5, -2], [10, 10, NaN, 5], ['10', 10, 5, 5], [null, 10, 5, 5], [undefined, 10, 5, 5]]) {
    assert.deepEqual(fitWithin(w, h, mw, mh), zero, JSON.stringify([w, h, mw, mh]));
  }
});

test('the downscale target is inside the server limits', () => {
  assert.deepEqual(TARGET_MAX, { w: 1920, h: 1080 });
  assert.deepEqual(IMAGE_TARGET, TARGET_MAX);
  assert.ok(IMAGE_TARGET.w <= IMAGE_LIMITS.maxSide && IMAGE_TARGET.h <= IMAGE_LIMITS.maxSide);
  assert.ok(IMAGE_TARGET.w * IMAGE_TARGET.h <= IMAGE_LIMITS.maxPixels);
});

// --- sniffing ----------------------------------------------------------------------------------------------

const bytes = (...parts) => Uint8Array.from(parts.flatMap((p) => (typeof p === 'string' ? [...p].map((c) => c.charCodeAt(0)) : [...p])));
const u32be = (n) => [(n >>> 24) & 255, (n >>> 16) & 255, (n >>> 8) & 255, n & 255];
const u32le = (n) => [n & 255, (n >>> 8) & 255, (n >>> 16) & 255, (n >>> 24) & 255];
const PNG_SIG = [0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a];
const pngChunk = (type, data = []) => bytes(u32be(data.length), type, data, [0, 0, 0, 0]);

test('sniffImage recognises png, jpeg, webp and gif by their first bytes', () => {
  assert.deepEqual(sniffImage(bytes(PNG_SIG, pngChunk('IHDR', new Array(13).fill(0)), pngChunk('IDAT', [1]))), { kind: 'png', animated: false });
  assert.deepEqual(sniffImage(bytes([0xff, 0xd8, 0xff, 0xe0, 0, 0])), { kind: 'jpeg', animated: false });
  assert.deepEqual(sniffImage(bytes('RIFF', u32le(30), 'WEBP', 'VP8 ', u32le(10), new Array(20).fill(0))), { kind: 'webp', animated: false });
  assert.equal(sniffImage(bytes('GIF89a', [1, 0, 1, 0])).kind, 'gif');
  assert.equal(sniffImage(bytes('GIF87a', [1, 0, 1, 0])).kind, 'gif');
});

test('sniffImage flags animated PNG (acTL before IDAT) and animated WebP (VP8X flag or ANIM chunk)', () => {
  const apng = bytes(PNG_SIG, pngChunk('IHDR', new Array(13).fill(0)), pngChunk('acTL', [0, 0, 0, 2, 0, 0, 0, 0]), pngChunk('IDAT', [1]));
  assert.deepEqual(sniffImage(apng), { kind: 'png', animated: true });
  const vp8xAnim = bytes('RIFF', u32le(40), 'WEBP', 'VP8X', u32le(10), [0x02, 0, 0, 0], new Array(6).fill(0), 'ANIM', u32le(6), new Array(6).fill(0));
  assert.deepEqual(sniffImage(vp8xAnim), { kind: 'webp', animated: true });
  const vp8xStill = bytes('RIFF', u32le(40), 'WEBP', 'VP8X', u32le(10), [0x00, 0, 0, 0], new Array(6).fill(0), 'VP8L', u32le(6), new Array(6).fill(0));
  assert.deepEqual(sniffImage(vp8xStill), { kind: 'webp', animated: false });
});

test('sniffImage gives null for anything else, including short and empty input', () => {
  for (const data of [new Uint8Array(0), bytes('hello world, this is text'), bytes('<svg xmlns=...>'), bytes([0x89, 0x50]), bytes('RIFF', u32le(4), 'WAVE'), bytes('%PDF-1.4')]) {
    assert.deepEqual(sniffImage(data), { kind: null, animated: false });
  }
  assert.deepEqual(sniffImage(null), { kind: null, animated: false });
});

test('extensionForType', () => {
  assert.equal(extensionForType('image/png'), '.png');
  assert.equal(extensionForType('image/jpeg'), '.jpg');
  assert.equal(extensionForType('image/webp'), '.webp');
  assert.equal(extensionForType('text/plain'), '');
});

// --- downscaleImage with a fake browser ----------------------------------------------------------------------

function fakeFile(name, head, size = 1000, type = '') {
  return { name, type, size, slice: () => ({ arrayBuffer: async () => head.buffer.slice(head.byteOffset, head.byteOffset + head.byteLength) }) };
}
const PNG_HEAD = bytes(PNG_SIG, pngChunk('IHDR', new Array(13).fill(0)), pngChunk('IDAT', [1]));
const JPG_HEAD = bytes([0xff, 0xd8, 0xff, 0xe0, 0, 0]);
const WEBP_HEAD = bytes('RIFF', u32le(30), 'WEBP', 'VP8 ', u32le(10), new Array(20).fill(0));
const GIF_HEAD = bytes('GIF89a', [1, 0, 1, 0, 0, 0, 0]);

// sizes: what toBlob returns for (type, quality). webpSupported false: webp yields null like a browser without an encoder.
function fakeEnv({ width = 3000, height = 2000, sizes = {}, webpSupported = true, decodeFails = 0, rejectOptions = false } = {}) {
  const log = { bitmaps: [], draws: [], encodes: [], canvases: [], closed: 0, fills: [] };
  const env = {
    async createImageBitmap(file, options) {
      log.bitmaps.push(options);
      if (rejectOptions && options) throw new TypeError('options not supported');
      if (decodeFails > 0 && log.bitmaps.length <= decodeFails) throw new Error('cannot decode');
      return { width, height, close() { log.closed += 1; } };
    },
    createCanvas(w, h) {
      const ctx = {
        drawImage: (...args) => log.draws.push(args), imageSmoothingQuality: '', fillStyle: '',
        fillRect: (...args) => log.fills.push(args),
      };
      const canvas = {
        width: w, height: h, getContext: () => ctx,
        toBlob(cb, type, quality) {
          log.encodes.push([type, quality]);
          if (type === 'image/webp' && !webpSupported) return cb(null);
          const size = (sizes[`${type}@${quality}`] ?? sizes[type] ?? 1000);
          return cb({ type, size });
        },
      };
      log.canvases.push(canvas);
      return canvas;
    },
  };
  return { env, log };
}

test('a large PNG is resized to fit 1920x1080 and stays a PNG', async () => {
  const { env, log } = fakeEnv({ width: 3000, height: 2000 });
  const result = await prepareImage(fakeFile('big.png', PNG_HEAD), env);
  assert.equal(result.blob.type, 'image/png');
  assert.deepEqual([result.width, result.height], [1620, 1080]);
  assert.deepEqual([result.originalWidth, result.originalHeight], [3000, 2000]);
  assert.equal(result.resized, true);
  assert.deepEqual([log.canvases[0].width, log.canvases[0].height], [1620, 1080]);
  assert.deepEqual(log.bitmaps[0], { imageOrientation: 'from-image' });
  assert.equal(log.closed, 1);
  assert.equal((await downscaleImage(fakeFile('big.png', PNG_HEAD), fakeEnv().env)).type, 'image/png');
});

test('a small image is never upscaled', async () => {
  const { env, log } = fakeEnv({ width: 640, height: 480 });
  const result = await prepareImage(fakeFile('small.png', PNG_HEAD), env);
  assert.deepEqual([result.width, result.height], [640, 480]);
  assert.equal(result.resized, false);
  assert.deepEqual(log.draws[0].slice(1), [0, 0, 640, 480]);
});

test('a JPEG keeps its type; it is re-encoded with falling quality until it is under 5 MB', async () => {
  const MB = 1024 * 1024;
  const { env, log } = fakeEnv({ sizes: { 'image/jpeg@0.92': 6 * MB, 'image/jpeg@0.8': 5.5 * MB, 'image/jpeg@0.7': 4 * MB } });
  const result = await prepareImage(fakeFile('photo.jpg', JPG_HEAD), env);
  assert.equal(result.blob.type, 'image/jpeg');
  assert.deepEqual(log.encodes.map((e) => e[1]), [0.92, 0.8, 0.7]);
  assert.equal(log.fills.length, 1);                          // white under the picture: JPEG has no transparency
});

test('a JPEG that never gets small enough is refused with a clear message', async () => {
  const MB = 1024 * 1024;
  const { env, log } = fakeEnv({ sizes: { 'image/jpeg': 9 * MB } });
  await assert.rejects(prepareImage(fakeFile('photo.jpg', JPG_HEAD), env), (err) => err instanceof ImageError && /5 MB/.test(err.message) && err.code === 'image_too_big');
  assert.deepEqual(log.encodes.map((e) => e[1]), [0.92, 0.8, 0.7, 0.6]);
});

test('a PNG over 5 MB cannot be shrunk by quality: refused with a hint', async () => {
  const { env, log } = fakeEnv({ sizes: { 'image/png': 6 * 1024 * 1024 } });
  await assert.rejects(prepareImage(fakeFile('shot.png', PNG_HEAD), env), /5 MB/);
  assert.equal(log.encodes.length, 1);
});

test('WebP stays WebP when the browser can encode it', async () => {
  const { env } = fakeEnv({ webpSupported: true });
  const result = await prepareImage(fakeFile('pic.webp', WEBP_HEAD), env);
  assert.equal(result.blob.type, 'image/webp');
});

test('WebP falls back to PNG when the browser has no WebP encoder', async () => {
  const { env, log } = fakeEnv({ webpSupported: false });
  const result = await prepareImage(fakeFile('pic.webp', WEBP_HEAD), env);
  assert.equal(result.blob.type, 'image/png');
  assert.equal(result.fallback, true);
  assert.equal(log.encodes[0][0], 'image/webp');
  assert.equal(log.encodes[log.encodes.length - 1][0], 'image/png');
});

test('the type comes from the file content, not the name or declared type', async () => {
  const { env } = fakeEnv();
  const result = await prepareImage(fakeFile('holiday.png', JPG_HEAD, 1000, 'image/png'), env);
  assert.equal(result.blob.type, 'image/jpeg');
});

test('non-images are refused before any decoding', async () => {
  const { env, log } = fakeEnv();
  const text = bytes('this is not a picture at all, just text');
  await assert.rejects(prepareImage(fakeFile('fake.png', text, 40, 'image/png'), env), (err) => err instanceof ImageError && /PNG, JPG or WebP/.test(err.message) && err.code === 'not_image');
  assert.equal(log.bitmaps.length, 0);
  await assert.rejects(prepareImage(fakeFile('empty.png', new Uint8Array(0), 0), env), /empty/i);
});

test('GIFs and animated PNG or WebP are refused with a clear message', async () => {
  const { env, log } = fakeEnv();
  await assert.rejects(prepareImage(fakeFile('anim.gif', GIF_HEAD), env), (err) => err.code === 'animated' && /GIF/.test(err.message));
  const apng = bytes(PNG_SIG, pngChunk('IHDR', new Array(13).fill(0)), pngChunk('acTL', [0, 0, 0, 2, 0, 0, 0, 0]), pngChunk('IDAT', [1]));
  await assert.rejects(prepareImage(fakeFile('anim.png', apng), env), (err) => err.code === 'animated');
  const awebp = bytes('RIFF', u32le(40), 'WEBP', 'VP8X', u32le(10), [0x02, 0, 0, 0], new Array(6).fill(0), 'ANIM', u32le(6), new Array(6).fill(0));
  await assert.rejects(prepareImage(fakeFile('anim.webp', awebp), env), (err) => err.code === 'animated' && /animated/i.test(err.message));
  assert.equal(log.bitmaps.length, 0);
});

test('a source file that is absurdly large is refused without reading it', async () => {
  const { env, log } = fakeEnv();
  await assert.rejects(prepareImage(fakeFile('huge.jpg', JPG_HEAD, 200 * 1024 * 1024), env), (err) => err.code === 'source_too_big');
  assert.equal(log.bitmaps.length, 0);
});

test('createImageBitmap without orientation options is the fallback; a real decode failure is a clear error', async () => {
  const first = fakeEnv({ rejectOptions: true });
  const result = await prepareImage(fakeFile('a.jpg', JPG_HEAD), first.env);
  assert.equal(result.blob.type, 'image/jpeg');
  assert.deepEqual(first.log.bitmaps, [{ imageOrientation: 'from-image' }, undefined]);
  const broken = fakeEnv({ decodeFails: 5 });
  await assert.rejects(prepareImage(fakeFile('b.jpg', JPG_HEAD), broken.env), (err) => err.code === 'decode_failed' && /could not be read/i.test(err.message));
});

test('a result is always inside the server limits', async () => {
  for (const [w, h] of [[10000, 10000], [30000, 100], [100, 30000], [4097, 4097], [1, 1]]) {
    const { env, log } = fakeEnv({ width: w, height: h });
    await prepareImage(fakeFile('x.png', PNG_HEAD), env);
    const c = log.canvases[0];
    assert.ok(c.width <= IMAGE_LIMITS.maxSide && c.height <= IMAGE_LIMITS.maxSide && c.width * c.height <= IMAGE_LIMITS.maxPixels, `${w}x${h}`);
    assert.ok(c.width >= 1 && c.height >= 1);
  }
});

test('an image with zero size is refused', async () => {
  const { env } = fakeEnv({ width: 0, height: 0 });
  await assert.rejects(prepareImage(fakeFile('x.png', PNG_HEAD), env), (err) => err.code === 'decode_failed');
});
