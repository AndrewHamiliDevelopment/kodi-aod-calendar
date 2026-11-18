// Picking a photo for the display: checked and shrunk in the browser before it is uploaded.
//
// What happens to a chosen file (prepareImage):
//  1. its first bytes decide the type (png, jpeg, webp; a gif, an animated png or webp, or anything else is refused with a
//     plain message), not the name or the declared type;
//  2. its header is probed (probeImageSize: width, height, EXIF orientation) WITHOUT decoding; it is then decoded with
//     createImageBitmap(file, {imageOrientation: 'from-image', resizeWidth, resizeHeight, resizeQuality: 'high'}) so a huge
//     picture is decoded at the target size and never in full (a flat 16000 x 16000 PNG is about 1 GB decoded). The EXIF
//     flag is applied, then dropped (the metadata, GPS position included, is not uploaded). If the header cannot be probed,
//     or the resize options are not supported, the picture is decoded without them, but never above MAX_SOURCE_PIXELS;
//  3. it is drawn at fitWithin(w, h, 1920, 1080): never upscaled, aspect ratio kept, so it always satisfies the server's
//     limits (4096 pixels per side, 16 million pixels);
//  4. it is encoded again in the same type: PNG as PNG; JPEG at quality 0.92, then 0.8, 0.7, 0.6 until it is at most 5 MB;
//     WebP likewise, or as PNG when this browser cannot encode WebP (toBlob answers null or another type).
// The server checks everything again; these checks only spare a slow upload and give clearer messages.
import { IMAGE_LIMITS, IMAGE_TARGET, megabytes } from './limits.js';

export const TARGET_MAX = IMAGE_TARGET;
export const QUALITIES = Object.freeze([0.92, 0.8, 0.7, 0.6]);
export const MAX_SOURCE_BYTES = 64 * 1024 * 1024;   // a bigger file is not even read: decoding it could exhaust memory
export const MAX_SOURCE_PIXELS = 64 * 1000 * 1000;  // decoded in full only up to this size (when the resize option cannot be used)
const HEAD_BYTES = 256 * 1024;                       // the header walks (PNG/WebP chunks, JPEG segments) look at this much, like the server

export class ImageError extends Error {
  constructor(code, message) {
    super(message);
    this.name = 'ImageError';
    this.code = code;
  }
}

const isSize = (n) => typeof n === 'number' && Number.isFinite(n) && n > 0;

/** The size that fits `w` x `h` inside `maxW` x `maxH`: never larger than the original, aspect kept; 0 x 0 for bad input. */
export function fitWithin(w, h, maxW, maxH) {
  if (![w, h, maxW, maxH].every(isSize)) return { w: 0, h: 0 };
  const scale = Math.min(1, maxW / w, maxH / h);
  if (scale === 1) return { w: Math.round(w), h: Math.round(h) };
  return {
    w: Math.min(maxW, Math.max(1, Math.round(w * scale))),
    h: Math.min(maxH, Math.max(1, Math.round(h * scale))),
  };
}

const ascii = (bytes, at, text) => text.length + at <= bytes.length && [...text].every((c, i) => bytes[at + i] === c.charCodeAt(0));
const u32be = (b, at) => ((b[at] << 24) | (b[at + 1] << 16) | (b[at + 2] << 8) | b[at + 3]) >>> 0;
const u32le = (b, at) => (b[at] | (b[at + 1] << 8) | (b[at + 2] << 16) | (b[at + 3] << 24)) >>> 0;

function pngAnimated(bytes) {
  let pos = 8;
  while (pos + 8 <= bytes.length) {
    const length = u32be(bytes, pos);
    if (ascii(bytes, pos + 4, 'acTL')) return true;
    if (ascii(bytes, pos + 4, 'IDAT') || ascii(bytes, pos + 4, 'IEND')) return false;
    pos += 12 + length;
  }
  return false;
}

function webpAnimated(bytes) {
  if (!ascii(bytes, 12, 'VP8X')) return false;
  if (bytes.length > 20 && (bytes[20] & 0x02)) return true;
  let pos = 12 + 8 + u32le(bytes, 16);
  while (pos + 8 <= bytes.length) {
    if (ascii(bytes, pos, 'ANIM') || ascii(bytes, pos, 'ANMF')) return true;
    if (ascii(bytes, pos, 'VP8 ') || ascii(bytes, pos, 'VP8L')) return false;
    pos += 8 + u32le(bytes, pos + 4) + (u32le(bytes, pos + 4) & 1);
  }
  return false;
}

/** {kind: 'png'|'jpeg'|'webp'|'gif'|null, animated} from the first bytes of a file. */
export function sniffImage(bytes) {
  if (!bytes || typeof bytes.length !== 'number') return { kind: null, animated: false };
  if (bytes.length >= 8 && [0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a].every((v, i) => bytes[i] === v)) return { kind: 'png', animated: pngAnimated(bytes) };
  if (bytes.length >= 3 && bytes[0] === 0xff && bytes[1] === 0xd8 && bytes[2] === 0xff) return { kind: 'jpeg', animated: false };
  if (ascii(bytes, 0, 'RIFF') && ascii(bytes, 8, 'WEBP')) return { kind: 'webp', animated: webpAnimated(bytes) };
  if (ascii(bytes, 0, 'GIF87a') || ascii(bytes, 0, 'GIF89a')) return { kind: 'gif', animated: false };
  return { kind: null, animated: false };
}

const u16be = (b, at) => (b[at] << 8) | b[at + 1];
const u16le = (b, at) => b[at] | (b[at + 1] << 8);
const u24le = (b, at) => b[at] | (b[at + 1] << 8) | (b[at + 2] << 16);

function pngHasExif(bytes) {
  let pos = 8;
  while (pos + 8 <= bytes.length) {
    if (ascii(bytes, pos + 4, 'eXIf')) return true;
    if (ascii(bytes, pos + 4, 'IDAT') || ascii(bytes, pos + 4, 'IEND')) return false;
    pos += 12 + u32be(bytes, pos);
  }
  return false;
}

// the orientation (1-8) from an EXIF APP1 segment whose "Exif" text starts at `at`; null when it cannot be read
function exifOrientation(bytes, at, end) {
  const tiff = at + 6;
  if (tiff + 8 > end) return null;
  const little = bytes[tiff] === 0x49 && bytes[tiff + 1] === 0x49;
  if (!little && !(bytes[tiff] === 0x4d && bytes[tiff + 1] === 0x4d)) return null;
  const u16 = (i) => (little ? u16le(bytes, i) : u16be(bytes, i));
  const u32 = (i) => (little ? u32le(bytes, i) : u32be(bytes, i));
  if (u16(tiff + 2) !== 42) return null;
  const ifd = tiff + u32(tiff + 4);
  if (ifd + 2 > end) return null;
  const count = u16(ifd);
  for (let i = 0; i < count; i++) {
    const entry = ifd + 2 + i * 12;
    if (entry + 12 > end) return null;
    if (u16(entry) === 0x0112) {
      const value = u16(entry + 8);
      return value >= 1 && value <= 8 ? value : null;
    }
  }
  return 1;
}

function probeJpeg(bytes) {
  const end = Math.min(bytes.length, HEAD_BYTES);
  let orientation = 1;
  let pos = 2;
  while (pos + 4 <= end) {
    if (bytes[pos] !== 0xff) return null;
    const marker = bytes[pos + 1];
    if (marker === 0xff) { pos += 1; continue; }
    if (marker === 0x01 || (marker >= 0xd0 && marker <= 0xd8)) { pos += 2; continue; }
    if (marker === 0xd9 || marker === 0xda || marker === 0x00) return null;
    const length = u16be(bytes, pos + 2);
    if (length < 2) return null;
    if (marker === 0xe1 && ascii(bytes, pos + 4, 'Exif') && bytes[pos + 8] === 0 && bytes[pos + 9] === 0) {
      orientation = exifOrientation(bytes, pos + 4, Math.min(end, pos + 2 + length));
    }
    if (marker >= 0xc0 && marker <= 0xcf && marker !== 0xc4 && marker !== 0xc8 && marker !== 0xcc) {
      if (length < 8 || pos + 9 > end) return null;
      return { w: u16be(bytes, pos + 7), h: u16be(bytes, pos + 5), orientation };
    }
    pos += 2 + length;
  }
  return null;
}

function probeWebp(bytes) {
  const kind = bytes.length >= 30 ? String.fromCharCode(bytes[12], bytes[13], bytes[14], bytes[15]) : '';
  if (kind === 'VP8 ') {
    if (bytes[23] !== 0x9d || bytes[24] !== 0x01 || bytes[25] !== 0x2a) return null;
    return { w: u16le(bytes, 26) & 0x3fff, h: u16le(bytes, 28) & 0x3fff, orientation: 1 };
  }
  if (kind === 'VP8L') {
    if (bytes[20] !== 0x2f) return null;
    const bits = u32le(bytes, 21);
    return { w: (bits & 0x3fff) + 1, h: ((bits >>> 14) & 0x3fff) + 1, orientation: 1 };
  }
  if (kind === 'VP8X') return { w: u24le(bytes, 24) + 1, h: u24le(bytes, 27) + 1, orientation: (bytes[20] & 0x08) ? null : 1 };
  return null;
}

/**
 * {w, h, orientation} from the first bytes of a PNG, JPEG or WebP, without decoding: the size as stored (before any EXIF
 * rotation) and the EXIF orientation 1-8, or null when there may be one this cannot read. null when the header is unusable.
 */
export function probeImageSize(bytes) {
  const { kind } = sniffImage(bytes);
  let probed = null;
  try {
    if (kind === 'png' && bytes.length >= 24 && ascii(bytes, 12, 'IHDR')) probed = { w: u32be(bytes, 16), h: u32be(bytes, 20), orientation: pngHasExif(bytes) ? null : 1 };
    else if (kind === 'jpeg') probed = probeJpeg(bytes);
    else if (kind === 'webp') probed = probeWebp(bytes);
  } catch (err) {
    probed = null;
  }
  return probed && probed.w >= 1 && probed.h >= 1 ? probed : null;
}

const TYPES = { png: 'image/png', jpeg: 'image/jpeg', webp: 'image/webp' };
const EXTENSIONS = { 'image/png': '.png', 'image/jpeg': '.jpg', 'image/webp': '.webp' };

export const extensionForType = (type) => (Object.prototype.hasOwnProperty.call(EXTENSIONS, type) ? EXTENSIONS[type] : '');

const defaultEnv = () => ({
  createImageBitmap: (file, options) => (options ? globalThis.createImageBitmap(file, options) : globalThis.createImageBitmap(file)),
  createCanvas: (w, h) => {
    const canvas = document.createElement('canvas');
    canvas.width = w;
    canvas.height = h;
    return canvas;
  },
});

const encode = (canvas, type, quality) => new Promise((resolve) => {
  try {
    canvas.toBlob((blob) => resolve(blob || null), type, quality);
  } catch (err) {
    resolve(null);
  }
});

async function readHead(file) {
  try {
    return new Uint8Array(await file.slice(0, HEAD_BYTES).arrayBuffer());
  } catch (err) {
    throw new ImageError('decode_failed', 'That file could not be read.');
  }
}

const tooManyPixels = (w, h) => new ImageError('source_too_big',
  `That picture is too large to prepare (${w} x ${h} pixels; the limit is ${MAX_SOURCE_PIXELS / 1000000} million). Make it smaller on your device first.`);

/**
 * The decoded bitmap, resized to the target while it is decoded when the header says it is larger (the resize options
 * take the orientation into account: for EXIF orientations 5-8 the stored width and height are swapped first). Falls back to
 * decoding without them, but refuses a probed size above MAX_SOURCE_PIXELS. Resolves {bitmap, original}; `original` is the
 * upright size from the header (null when it was not probed).
 */
async function decode(file, env, probe) {
  const attempts = [];
  let original = null;
  let oversized = false;
  if (probe) {
    oversized = probe.w * probe.h > MAX_SOURCE_PIXELS;
    if (probe.orientation !== null) {
      const turned = probe.orientation >= 5;
      original = { w: turned ? probe.h : probe.w, h: turned ? probe.w : probe.h };
      const size = fitWithin(original.w, original.h, TARGET_MAX.w, TARGET_MAX.h);
      if (size.w < original.w || size.h < original.h) {
        attempts.push({ options: { imageOrientation: 'from-image', resizeWidth: size.w, resizeHeight: size.h, resizeQuality: 'high' }, shrunk: true });
      }
    }
  }
  attempts.push({ options: { imageOrientation: 'from-image' } }, { options: undefined });
  let bitmap = null;
  let shrunk = false;
  for (const attempt of attempts) {
    if (!attempt.shrunk && oversized) throw tooManyPixels(probe.w, probe.h);   // never decode a huge picture in full
    try {
      bitmap = await env.createImageBitmap(file, attempt.options);
    } catch (err) {
      bitmap = null;
    }
    if (bitmap) {
      shrunk = Boolean(attempt.shrunk);
      break;
    }
  }
  if (!bitmap || !isSize(bitmap.width) || !isSize(bitmap.height)) {
    if (bitmap && typeof bitmap.close === 'function') bitmap.close();
    throw new ImageError('decode_failed', 'That picture could not be read. Is it damaged?');
  }
  return { bitmap, original: shrunk ? original : null };
}

const tooBig = () => new ImageError('image_too_big',
  `The picture is still bigger than ${megabytes(IMAGE_LIMITS.maxBytes)} after it was made smaller. Try a JPG, or a simpler picture.`);

/**
 * Checks, decodes, shrinks and encodes a chosen file. Resolves {blob, width, height, originalWidth, originalHeight,
 * resized, fallback}; rejects with an ImageError whose message is fit for the page (code: not_image, animated,
 * source_too_big, decode_failed, image_too_big). `env` is {createImageBitmap, createCanvas(w, h)} (the browser's by default).
 */
export async function prepareImage(file, env = defaultEnv()) {
  if (!file || !(file.size > 0)) throw new ImageError('not_image', 'That file is empty.');
  if (file.size > MAX_SOURCE_BYTES) throw new ImageError('source_too_big', `That file is too big to prepare (over ${megabytes(MAX_SOURCE_BYTES)}).`);
  const head = await readHead(file);
  const sniffed = sniffImage(head);
  if (sniffed.kind === 'gif') throw new ImageError('animated', 'GIF pictures are not supported (they may be animated). Use a PNG, JPG or WebP picture.');
  if (sniffed.kind === null) throw new ImageError('not_image', 'That file is not a PNG, JPG or WebP picture.');
  if (sniffed.animated) throw new ImageError('animated', 'Animated pictures are not supported. Use a still PNG, JPG or WebP picture.');

  const decoded = await decode(file, env, probeImageSize(head));
  const bitmap = decoded.bitmap;
  try {
    const original = decoded.original || { w: bitmap.width, h: bitmap.height };
    const size = fitWithin(bitmap.width, bitmap.height, TARGET_MAX.w, TARGET_MAX.h);
    if (!size.w || size.w > IMAGE_LIMITS.maxSide || size.h > IMAGE_LIMITS.maxSide || size.w * size.h > IMAGE_LIMITS.maxPixels) {
      throw new ImageError('decode_failed', 'That picture could not be prepared.');
    }
    const canvas = env.createCanvas(size.w, size.h);
    const ctx = canvas.getContext('2d');
    if (sniffed.kind === 'jpeg') {                          // JPEG has no transparency: lay the picture on white
      ctx.fillStyle = '#FFFFFF';
      ctx.fillRect(0, 0, size.w, size.h);
    }
    ctx.imageSmoothingQuality = 'high';
    ctx.drawImage(bitmap, 0, 0, size.w, size.h);

    let type = TYPES[sniffed.kind];
    let fallback = false;
    let blob = null;
    if (type !== 'image/png') {
      for (const quality of QUALITIES) {
        blob = await encode(canvas, type, quality);
        if (!blob || blob.type !== type) {                  // no encoder for it here (WebP in some browsers): PNG instead
          blob = null;
          break;
        }
        if (blob.size <= IMAGE_LIMITS.maxBytes) break;
      }
      if (!blob) {
        fallback = true;
        type = 'image/png';
      }
    }
    if (type === 'image/png') {
      blob = await encode(canvas, type);
      if (!blob) throw new ImageError('decode_failed', 'The browser could not prepare that picture.');
    }
    if (blob.size > IMAGE_LIMITS.maxBytes) throw tooBig();
    return {
      blob, width: size.w, height: size.h, originalWidth: original.w, originalHeight: original.h,
      resized: size.w !== original.w || size.h !== original.h, fallback,
    };
  } finally {
    if (typeof bitmap.close === 'function') bitmap.close();
  }
}

/** The picture ready for upload (a Blob of type image/png, image/jpeg or image/webp). */
export async function downscaleImage(file, env) {
  return (await prepareImage(file, env)).blob;
}
