// The only module that talks to the server. Same-origin requests only, the session lives in the HttpOnly cookie.
// The password is passed to login() once, sent in the request body and not kept anywhere.
import { ApiError } from './errors.js';
import { safeLocalPath } from './dom.js';

let unauthorizedHandler = null;

/** Called (without arguments) whenever a request other than login answers 401. */
export function setUnauthorizedHandler(fn) {
  unauthorizedHandler = typeof fn === 'function' ? fn : null;
}

async function parseError(response) {
  let code = null;
  let message = '';
  try {
    const body = await response.json();
    if (body && body.error) {
      code = typeof body.error.code === 'string' ? body.error.code : null;
      message = typeof body.error.message === 'string' ? body.error.message : '';
    }
  } catch (err) {
    // not JSON (a proxy page, say): the status alone has to do
  }
  const retry = Number(response.headers.get('Retry-After'));
  return new ApiError(response.status, code || `http_${response.status}`, message, Number.isFinite(retry) && retry > 0 ? retry : null);
}

async function request(method, path, { body, headers = {}, keepalive = false, auth = true, signal } = {}) {
  const url = safeLocalPath(path);
  if (!url) throw new ApiError(0, 'bad_path', 'Only same-origin paths can be requested');
  let response;
  try {
    response = await fetch(url, { method, headers, body, keepalive, signal, credentials: 'same-origin', cache: 'no-store', redirect: 'error' });
  } catch (err) {
    throw new ApiError(0, 'offline', err && err.message ? err.message : 'Network error');
  }
  if (!response.ok) {
    const error = await parseError(response);
    if (response.status === 401 && auth && unauthorizedHandler) unauthorizedHandler();
    throw error;
  }
  if (response.status === 204) return null;
  const type = response.headers.get('Content-Type') || '';
  if (!type.startsWith('application/json')) return null;
  try {
    return await response.json();
  } catch (err) {
    throw new ApiError(response.status, 'bad_response', 'The server answered with something unreadable');
  }
}

export function login(password) {
  return request('POST', '/api/login', { body: JSON.stringify({ password: String(password) }), headers: { 'Content-Type': 'application/json' }, auth: false });
}

export function logout() {
  return request('POST', '/api/logout', { body: '{}', headers: { 'Content-Type': 'application/json' }, auth: false });
}

export function getJson(path) {
  return request('GET', path);
}

/** JSON request with a body: sendJson('PUT', '/api/aod', obj). `options.keepalive` lets it finish while the page unloads; `options.signal` is an AbortSignal. */
export function sendJson(method, path, body, options = {}) {
  return request(method, path, { body: JSON.stringify(body === undefined ? {} : body), headers: { 'Content-Type': 'application/json' }, keepalive: Boolean(options.keepalive), signal: options.signal });
}

/** Raw body upload (sounds and images): putRaw('/api/sounds/alarm.wav', file, 'audio/wav'). */
export function putRaw(path, blob, contentType) {
  return request('PUT', path, { body: blob, headers: { 'Content-Type': contentType } });
}
