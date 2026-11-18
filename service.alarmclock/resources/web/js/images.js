// Picking a photo for the display: checked and shrunk in the browser before it is uploaded.
//
// What happens to a chosen file (prepareImage):
//  1. its first bytes decide the type (png, jpeg, webp; a gif, an animated png or webp, or anything else is refused with a
//     plain message), not the name or the declared type;
//  2. it is decoded with createImageBitmap(file, {imageOrientation: 'from-image'}), so a phone photo taken sideways is
//     turned upright (the EXIF flag is applied, then dropped: the metadata, GPS position included, is not uploaded);
//  3. it is drawn at fitWithin(w, h, 1920, 1080): never upscaled, aspect ratio kept, so it always satisfies the server's
//     limits (4096 pixels per side, 16 million pixels);
//  4. it is encoded again in the same type: PNG as PNG; JPEG at quality 0.92, then 0.8, 0.7, 0.6 until it is at most 5 MB;
//     WebP likewise, or as PNG when this browser cannot encode WebP (toBlob answers null or another type).
// The server checks everything again; these checks only spare a slow upload and give clearer messages.
import { IMAGE_LIMITS, IMAGE_TARGET, megabytes } from './limits.js';

export const TARGET_MAX = IMAGE_TARGET;
export const QUALITIES = Object.freeze([0.92, 0.8, 0.7, 0.6]);
export const MAX_SOURCE_BYTES = 64 * 1024 * 1024;   // a bigger file is not even read: decoding it could exhaust memory
const HEAD_BYTES = 64 * 1024;                        // enough to walk the PNG chunks / WebP chunks that tell if it is animated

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

async function decode(file, env) {
  let bitmap = null;
  try {
    bitmap = await env.createImageBitmap(file, { imageOrientation: 'from-image' });
  } catch (err) {
    try {
      bitmap = await env.createImageBitmap(file);           // a browser that does not know the options
    } catch (err2) {
      bitmap = null;
    }
  }
  if (!bitmap || !isSize(bitmap.width) || !isSize(bitmap.height)) {
    if (bitmap && typeof bitmap.close === 'function') bitmap.close();
    throw new ImageError('decode_failed', 'That picture could not be read. Is it damaged?');
  }
  return bitmap;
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
  const sniffed = sniffImage(await readHead(file));
  if (sniffed.kind === 'gif') throw new ImageError('animated', 'GIF pictures are not supported (they may be animated). Use a PNG, JPG or WebP picture.');
  if (sniffed.kind === null) throw new ImageError('not_image', 'That file is not a PNG, JPG or WebP picture.');
  if (sniffed.animated) throw new ImageError('animated', 'Animated pictures are not supported. Use a still PNG, JPG or WebP picture.');

  const bitmap = await decode(file, env);
  try {
    const original = { w: bitmap.width, h: bitmap.height };
    const size = fitWithin(original.w, original.h, TARGET_MAX.w, TARGET_MAX.h);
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
