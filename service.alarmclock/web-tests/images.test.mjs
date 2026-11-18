import test from 'node:test';
import assert from 'node:assert/strict';
import {
  fitWithin, sniffImage, downscaleImage, prepareImage, extensionForType, ImageError, TARGET_MAX, probeImageSize, MAX_SOURCE_PIXELS,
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

// --- probing the header without decoding -------------------------------------------------------------------------

const pngWith = (w, h, ...more) => bytes(PNG_SIG, pngChunk('IHDR', [...u32be(w), ...u32be(h), 8, 2, 0, 0, 0]), ...more, pngChunk('IDAT', [1]));
const u16be = (n) => [(n >> 8) & 255, n & 255];
const u16le = (n) => [n & 255, (n >> 8) & 255];
function jpegWith(w, h, { orientation = null, big = false, exifBroken = false, order = 'II' } = {}) {
  const le = order === 'II';
  const u16 = le ? u16le : u16be;
  const u32 = le ? u32le : u32be;
  const tag = [...order].map((c) => c.charCodeAt(0));
  const parts = [[0xff, 0xd8]];
  if (orientation !== null || exifBroken) {
    const tiff = exifBroken ? [...tag, ...u16(42), ...u32(8), ...u16(5)] : [...tag, ...u16(42), ...u32(8), ...u16(1), ...u16(0x0112), ...u16(3), ...u32(1), ...u16(orientation), 0, 0, ...u32(0)];
    const body = bytes('Exif', [0, 0], tiff);
    parts.push([0xff, 0xe1], u16be(body.length + 2), [...body]);
  }
  parts.push([0xff, 0xe0], u16be(16), 'JFIF\0', [1, 1, 0, 0, 1, 0, 1, 0, 0].slice(0, 9));
  const sof = [8, ...u16be(h), ...u16be(w), 3, 1, 0x22, 0, 2, 0x11, 1, 3, 0x11, 1];
  parts.push([0xff, big ? 0xc2 : 0xc0], u16be(sof.length + 2), sof);
  return bytes(...parts.map((p) => (typeof p === 'string' ? p : p)));
}

test('probeImageSize reads the stored size of a PNG, JPEG and WebP without decoding', () => {
  assert.deepEqual(probeImageSize(pngWith(16000, 9000)), { w: 16000, h: 9000, orientation: 1 });
  assert.deepEqual(probeImageSize(jpegWith(4000, 3000)), { w: 4000, h: 3000, orientation: 1 });
  assert.deepEqual(probeImageSize(jpegWith(4000, 3000, { big: true })), { w: 4000, h: 3000, orientation: 1 });
  const lossy = bytes('RIFF', u32le(30), 'WEBP', 'VP8 ', u32le(10), [0, 0, 0], [0x9d, 0x01, 0x2a], u16le(640), u16le(480), new Array(12).fill(0));
  assert.deepEqual(probeImageSize(lossy), { w: 640, h: 480, orientation: 1 });
  const bits = (800 - 1) | ((600 - 1) << 14);
  const lossless = bytes('RIFF', u32le(30), 'WEBP', 'VP8L', u32le(10), [0x2f], u32le(bits >>> 0), new Array(12).fill(0));
  assert.deepEqual(probeImageSize(lossless), { w: 800, h: 600, orientation: 1 });
  const u24 = (n) => [n & 255, (n >> 8) & 255, (n >> 16) & 255];
  const vp8x = (flags) => bytes('RIFF', u32le(40), 'WEBP', 'VP8X', u32le(10), [flags, 0, 0, 0], u24(2000 - 1), u24(1000 - 1), 'VP8L', u32le(6), new Array(8).fill(0));
  assert.deepEqual(probeImageSize(vp8x(0)), { w: 2000, h: 1000, orientation: 1 });
  assert.equal(probeImageSize(vp8x(0x08)).orientation, null);                       // an EXIF chunk: orientation unknown here
});

test('probeImageSize reads the EXIF orientation of a JPEG (both byte orders)', () => {
  for (const order of ['II', 'MM']) {
    for (const o of [1, 3, 6, 8]) assert.equal(probeImageSize(jpegWith(600, 400, { orientation: o, order })).orientation, o, `${order} ${o}`);
  }
  assert.equal(probeImageSize(jpegWith(600, 400, { orientation: 9 })).orientation, null);
  assert.equal(probeImageSize(jpegWith(600, 400, { exifBroken: true })).orientation, null);
  assert.deepEqual(probeImageSize(jpegWith(600, 400, { orientation: 6 })), { w: 600, h: 400, orientation: 6 });
  const exifPng = pngWith(100, 100, pngChunk('eXIf', [0x4d, 0x4d, 0, 42]));
  assert.equal(probeImageSize(exifPng).orientation, null);
});

test('probeImageSize gives null for unusable headers', () => {
  for (const data of [new Uint8Array(0), bytes('plain text, not an image'), pngWith(0, 10), pngWith(10, 0), bytes(PNG_SIG), bytes(PNG_SIG, pngChunk('IDAT', [1])),
    bytes([0xff, 0xd8, 0xff, 0xe0, 0, 2]), bytes([0xff, 0xd8, 0xff, 0xda, 0, 4, 0, 0]), jpegWith(600, 400).slice(0, 12), bytes('RIFF', u32le(4), 'WEBP'),
    bytes('GIF89a', [1, 0, 1, 0, 0, 0, 0]), null]) {
    assert.equal(probeImageSize(data), null);
  }
});

// --- decoding at the target size -----------------------------------------------------------------------------------

// like fakeEnv above, but createImageBitmap honours resizeWidth/resizeHeight like a browser (the bitmap is the upright size)
function resizingEnv({ width, height, orientation = 1, resizeUnsupported = false } = {}) {
  const log = { options: [], canvases: [], draws: [] };
  const upright = orientation >= 5 ? { width: height, height: width } : { width, height };
  const env = {
    async createImageBitmap(file, options) {
      log.options.push(options);
      if (options && 'resizeWidth' in options && resizeUnsupported) throw new TypeError('resize not supported');
      if (options && 'resizeWidth' in options) return { width: options.resizeWidth, height: options.resizeHeight, close() {} };
      return { ...upright, close() {} };
    },
    createCanvas(w, h) {
      const ctx = { drawImage: (...a) => log.draws.push(a), fillRect() {}, fillStyle: '', imageSmoothingQuality: '' };
      const canvas = { width: w, height: h, getContext: () => ctx, toBlob: (cb, type) => cb({ type, size: 1000 }) };
      log.canvases.push(canvas);
      return canvas;
    },
  };
  return { env, log };
}

test('a big picture is decoded at the target size: the resize options are passed, never a full decode', async () => {
  const { env, log } = resizingEnv({ width: 16000, height: 9000 });
  const result = await prepareImage(fakeFile('huge.png', pngWith(16000, 9000)), env);
  assert.deepEqual(log.options, [{ imageOrientation: 'from-image', resizeWidth: 1920, resizeHeight: 1080, resizeQuality: 'high' }]);
  assert.deepEqual([result.width, result.height, result.originalWidth, result.originalHeight, result.resized], [1920, 1080, 16000, 9000, true]);
  assert.deepEqual([log.canvases[0].width, log.canvases[0].height], [1920, 1080]);
});

test('the target keeps the aspect ratio of a portrait or odd shape', async () => {
  const { env, log } = resizingEnv({ width: 3000, height: 9000 });
  await prepareImage(fakeFile('tall.png', pngWith(3000, 9000)), env);
  assert.deepEqual([log.options[0].resizeWidth, log.options[0].resizeHeight], [360, 1080]);
});

test('a picture already inside the target is decoded without resize options', async () => {
  const { env, log } = resizingEnv({ width: 640, height: 480 });
  const result = await prepareImage(fakeFile('small.png', pngWith(640, 480)), env);
  assert.deepEqual(log.options, [{ imageOrientation: 'from-image' }]);
  assert.equal(result.resized, false);
  const exact = resizingEnv({ width: 1920, height: 1080 });
  await prepareImage(fakeFile('exact.png', pngWith(1920, 1080)), exact.env);
  assert.deepEqual(exact.log.options, [{ imageOrientation: 'from-image' }]);
});

test('a rotated JPEG (EXIF 5-8) has its stored width and height swapped before the target is worked out', async () => {
  // stored 6000 x 4000 landscape, rotated: it displays 4000 x 6000, so the target is 720 x 1080 (not 1620 x 1080)
  const rotated = resizingEnv({ width: 6000, height: 4000, orientation: 6 });
  const result = await prepareImage(fakeFile('phone.jpg', jpegWith(6000, 4000, { orientation: 6 })), rotated.env);
  assert.deepEqual([rotated.log.options[0].resizeWidth, rotated.log.options[0].resizeHeight], [720, 1080]);
  assert.deepEqual([result.originalWidth, result.originalHeight, result.width, result.height], [4000, 6000, 720, 1080]);
  const upright = resizingEnv({ width: 6000, height: 4000, orientation: 1 });
  await prepareImage(fakeFile('cam.jpg', jpegWith(6000, 4000, { orientation: 1 })), upright.env);
  assert.deepEqual([upright.log.options[0].resizeWidth, upright.log.options[0].resizeHeight], [1620, 1080]);
  for (const o of [5, 6, 7, 8]) {
    const e = resizingEnv({ width: 3000, height: 2000, orientation: o });
    await prepareImage(fakeFile('x.jpg', jpegWith(3000, 2000, { orientation: o })), e.env);
    assert.deepEqual([e.log.options[0].resizeWidth, e.log.options[0].resizeHeight], [720, 1080], `orientation ${o}`);
  }
  for (const o of [2, 3, 4]) {
    const e = resizingEnv({ width: 3000, height: 2000, orientation: o });
    await prepareImage(fakeFile('x.jpg', jpegWith(3000, 2000, { orientation: o })), e.env);
    assert.deepEqual([e.log.options[0].resizeWidth, e.log.options[0].resizeHeight], [1620, 1080], `orientation ${o}`);
  }
});

test('an unknown EXIF orientation is never resized by guesswork: it decodes in the oriented path', async () => {
  const { env, log } = resizingEnv({ width: 4000, height: 3000 });
  await prepareImage(fakeFile('odd.jpg', jpegWith(4000, 3000, { exifBroken: true })), env);
  assert.deepEqual(log.options, [{ imageOrientation: 'from-image' }]);
});

test('without resize support a picture is decoded in full, up to the pixel cap', async () => {
  const { env, log } = resizingEnv({ width: 8000, height: 6000, resizeUnsupported: true });     // 48 MP
  const result = await prepareImage(fakeFile('big.png', pngWith(8000, 6000)), env);
  assert.equal(log.options.length, 2);
  assert.deepEqual(log.options[1], { imageOrientation: 'from-image' });
  assert.deepEqual([result.width, result.height, result.originalWidth, result.originalHeight, result.resized], [1440, 1080, 8000, 6000, true]);
});

test('a source above the pixel cap is refused instead of decoded when it cannot be resized while decoding', async () => {
  assert.equal(MAX_SOURCE_PIXELS, 64000000);
  const { env, log } = resizingEnv({ width: 16000, height: 16000, resizeUnsupported: true });   // 256 MP
  await assert.rejects(prepareImage(fakeFile('flat.png', pngWith(16000, 16000)), env),
    (err) => err instanceof ImageError && err.code === 'source_too_big' && /16000 x 16000/.test(err.message) && /64 million/.test(err.message));
  assert.equal(log.options.length, 1);                                  // only the resize attempt was made
  // an unknown orientation on a huge picture cannot take the resize path either, so it is refused too
  const odd = resizingEnv({ width: 9000, height: 9000 });
  await assert.rejects(prepareImage(fakeFile('odd.jpg', jpegWith(9000, 9000, { exifBroken: true })), odd.env), (err) => err.code === 'source_too_big');
  assert.equal(odd.log.options.length, 0);
});

test('a header that cannot be probed falls back to the plain decode path', async () => {
  const { env, log } = fakeEnv({ width: 3000, height: 2000 });
  const corrupt = bytes([0xff, 0xd8, 0xff, 0xe0, 0, 2]);                // JPEG magic, no frame header
  const result = await prepareImage(fakeFile('corrupt.jpg', corrupt), env);
  assert.deepEqual(log.bitmaps, [{ imageOrientation: 'from-image' }]);
  assert.deepEqual([result.width, result.height], [1620, 1080]);
});

test('exactly at the pixel cap is still decodable in full', async () => {
  const { env } = resizingEnv({ width: 8000, height: 8000, resizeUnsupported: true });            // 64 MP exactly
  const result = await prepareImage(fakeFile('cap.png', pngWith(8000, 8000)), env);
  assert.equal(result.width, 1080);
});
