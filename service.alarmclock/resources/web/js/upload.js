// Pure client-side checks for a chosen sound file, run before any request is made. The server checks everything again.
import { SOUND_LIMITS, megabytes } from './limits.js';

const KB = 1024;
const MB = KB * KB;

/** ".wav" for "Alarm.WAV"; "" when there is no dot. */
export function extensionOf(name) {
  const text = String(name ?? '');
  const dot = text.lastIndexOf('.');
  return dot >= 0 ? text.slice(dot).toLowerCase() : '';
}

/** The Content-Type to send: file.type when it is one the server accepts, else the one for the extension; null when neither. */
export function contentTypeFor(file) {
  const declared = String(file && file.type ? file.type : '').split(';')[0].trim().toLowerCase();
  if (declared && SOUND_LIMITS.acceptedTypes.includes(declared) && SOUND_LIMITS.extensions.includes(extensionOf(file.name))) return declared;
  return Object.prototype.hasOwnProperty.call(SOUND_LIMITS.typeByExtension, extensionOf(file && file.name)) ? SOUND_LIMITS.typeByExtension[extensionOf(file.name)] : null;
}

export function formatBytes(bytes) {
  const n = Number(bytes);
  if (!Number.isFinite(n) || n <= 0) return '0 B';
  if (n < KB) return `${Math.round(n)} B`;
  if (n < MB) return n < 100 * KB ? `${(n / KB).toFixed(1)} KB` : `${Math.round(n / KB)} KB`;
  return `${(n / MB).toFixed(1)} MB`;
}

/** {ok: true, contentType} or {ok: false, message}. */
export function checkUploadFile(file) {
  if (!file || typeof file !== 'object') return { ok: false, message: 'Choose a sound file first.' };
  const type = contentTypeFor(file);
  if (type === null) return { ok: false, message: 'Only .wav and .mp3 sound files can be used.' };
  if (!(file.size > 0)) return { ok: false, message: 'That file is empty.' };
  if (file.size < SOUND_LIMITS.minBytes) return { ok: false, message: 'That file is too small to be a sound.' };
  if (file.size > SOUND_LIMITS.maxBytes) {
    return { ok: false, message: `That file is ${formatBytes(file.size)}. Sounds can be at most ${megabytes(SOUND_LIMITS.maxBytes)}.` };
  }
  return { ok: true, contentType: type };
}
