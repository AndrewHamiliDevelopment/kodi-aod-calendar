// Error codes of the REST API turned into plain English, in one table. Pure: no DOM, no network.
import { SOUND_LIMITS, IMAGE_LIMITS, megabytes } from './limits.js';

export class ApiError extends Error {
  constructor(status, code, message, retryAfter = null) {
    super(message || code || 'Request failed');
    this.name = 'ApiError';
    this.status = status;
    this.code = code;
    this.retryAfter = retryAfter;
  }
}

/** Fixed text per code; a function gets the error (for Retry-After and the server message). */
export const ERROR_TEXT = {
  unauthorized: 'Your session has ended. Please sign in again.',
  forbidden: 'This device is not on the local network, so the alarm clock refuses it.',
  bad_origin: 'The request was blocked because the page address does not match. Reload the page and try again.',
  rate_limited: (err) => {
    const wait = Number(err.retryAfter);
    if (!Number.isFinite(wait) || wait < 1) return 'Too many attempts. Try again a little later.';
    const seconds = Math.ceil(wait);
    return `Too many attempts. Try again in ${seconds} ${seconds === 1 ? 'second' : 'seconds'}.`;
  },
  payload_too_large: `That file is too large. Sounds can be at most ${megabytes(SOUND_LIMITS.maxBytes)} and images at most ${megabytes(IMAGE_LIMITS.maxBytes)}.`,
  too_large: `That file is too large. Sounds can be at most ${megabytes(SOUND_LIMITS.maxBytes)} and images at most ${megabytes(IMAGE_LIMITS.maxBytes)}.`,
  quota_exceeded: 'There is no storage space left for that file. Delete something you no longer need and try again.',
  bad_magic: 'The file does not look like the type its extension says (a renamed file, perhaps). Use a genuine file of that type.',
  incomplete: 'The upload was interrupted or too slow. Try again.',
  too_small: 'That file is too small to be valid.',
  bad_audio: 'That is not a supported audio file. Use a standard .wav or .mp3 file.',
  bad_image: 'That is not a supported image. Use a standard .png, .jpg or .webp file.',
  too_many_pixels: `That image is too large. Images can be at most ${IMAGE_LIMITS.maxSide} pixels on each side and 16 million pixels in total.`,
  bad_extension: 'That kind of file is not supported. Use .wav or .mp3 for sounds and .png, .jpg or .webp for images.',
  bad_length: 'The file was empty.',
  bad_name: 'The name cannot be empty.',
  length_required: 'The upload could not be sent because its size is unknown. Reload the page and try again.',
  builtin: 'The built-in sound cannot be renamed or deleted.',
  aborted: 'The upload was cancelled.',
  timeout: 'The upload was interrupted. Check the connection and try again.',
  upload_interrupted: 'The upload was interrupted. Check the connection and try again.',
  invalid: (err) => `Not accepted: ${err.message || 'a value is invalid'}`,
  not_found: 'That no longer exists. Reload the page.',
  already_ringing: 'An alarm is already ringing.',
  not_ringing: 'No alarm is ringing or snoozed right now.',
  busy: 'The alarm clock is busy. Try again shortly.',
  unsupported_media_type: 'That kind of file or request is not supported.',
  bad_json: 'The alarm clock could not read the request.',
  bad_request: 'The alarm clock could not understand the request. Reload the page and try again.',
  method_not_allowed: 'The alarm clock does not support that action. Reload the page and try again.',
  request_timeout: 'The request took too long to arrive. Check the connection and try again.',
  service_unavailable: 'The alarm clock is busy. Try again in a moment.',
  storage_full: 'The storage for pictures and sounds is full. Delete something and try again.',
  bad_host: 'This address is not allowed. Add the name you use under the add-on setting "Extra host names".',
  unavailable: 'Music options are not available on this device',
  port_failed: 'The alarm clock could not reach the display on the TV.',
  offline: 'Cannot reach the alarm clock. Check that Kodi is running and that you are on the same network.',
};

/** The note on the login screen after a 401: only a session that was signed in and ended says so; the first visit stays quiet. */
export function unauthorizedNotice(wasSignedIn) {
  return wasSignedIn ? 'Please sign in.' : '';
}

/** The text for a failed sign-in: a 401 there means a wrong password, not an ended session. */
export function describeLoginError(err) {
  if (err && err.status === 401) return 'Wrong password. Try again.';
  return describeError(err);
}

export function isOffline(err) {
  return Boolean(err) && err.code === 'offline';
}

export function isUnauthorized(err) {
  return Boolean(err) && err.status === 401;
}

/** One sentence for any error, safe to show with textContent. */
export function describeError(err) {
  if (!err || typeof err !== 'object') return 'Something went wrong.';
  const entry = Object.prototype.hasOwnProperty.call(ERROR_TEXT, err.code) ? ERROR_TEXT[err.code] : null;
  if (typeof entry === 'function') return entry(err);
  if (typeof entry === 'string') return entry;
  if (err.status === 0 || err.status === undefined) return err.message ? String(err.message) : 'Something went wrong.';
  if (err.status >= 500) return `The alarm clock had an internal error (${err.status}).`;
  return err.message ? String(err.message) : `The request failed (${err.status}).`;
}
