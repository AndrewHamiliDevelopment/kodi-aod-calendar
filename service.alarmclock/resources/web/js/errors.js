// Error codes of the REST API turned into plain English, in one table. Pure: no DOM, no network.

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
  payload_too_large: 'That is too large to send.',
  too_large: 'That file is too large.',
  quota_exceeded: 'There is no storage space left for that file.',
  invalid: (err) => `Not accepted: ${err.message || 'a value is invalid'}`,
  not_found: 'That no longer exists. Reload the page.',
  already_ringing: 'An alarm is already ringing.',
  not_ringing: 'No alarm is ringing right now.',
  busy: 'The alarm clock is busy. Try again shortly.',
  unsupported_media_type: 'That kind of file is not supported.',
  bad_json: 'The alarm clock could not read the request.',
  port_failed: 'The alarm clock could not reach the display on the TV.',
  offline: 'Cannot reach the alarm clock. Check that Kodi is running and that you are on the same network.',
};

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
