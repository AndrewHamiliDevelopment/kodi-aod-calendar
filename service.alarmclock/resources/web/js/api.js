// The only module that talks to the server. Same-origin requests only, the session lives in the HttpOnly cookie.
// The password is passed to login() once, sent in the request body and not kept anywhere.
import { ApiError } from './errors.js';
import { safeLocalPath } from './dom.js';

let unauthorizedHandler = null;

/** Called (without arguments) whenever a request other than login answers 401. */
export function setUnauthorizedHandler(fn) {
  unauthorizedHandler = typeof fn === 'function' ? fn : null;
}

/** An ApiError from the parts of a failed response (shared by the fetch path and the XHR upload path). */
export function errorFromParts(status, text, retryAfterHeader) {
  let code = null;
  let message = '';
  try {
    const body = JSON.parse(text);
    if (body && body.error) {
      code = typeof body.error.code === 'string' ? body.error.code : null;
      message = typeof body.error.message === 'string' ? body.error.message : '';
    }
  } catch (err) {
    // not JSON (a proxy page, say): the status alone has to do
  }
  const retry = Number(retryAfterHeader);
  return new ApiError(status, code || `http_${status}`, message, Number.isFinite(retry) && retry > 0 ? retry : null);
}

async function parseError(response) {
  let text = '';
  try {
    text = await response.text();
  } catch (err) {
    // an unreadable body: the status alone has to do
  }
  return errorFromParts(response.status, text, response.headers.get('Retry-After'));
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

/** GET that gives up after `timeoutMs` (fetch has no timeout of its own): the request is aborted and fails like a lost connection. */
export async function getJsonTimeout(path, timeoutMs = 10000) {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeoutMs);
  try {
    return await request('GET', path, { signal: controller.signal });
  } finally {
    clearTimeout(timer);
  }
}

/** JSON request with a body: sendJson('PUT', '/api/aod', obj). `options.keepalive` lets it finish while the page unloads; `options.signal` is an AbortSignal. */
export function sendJson(method, path, body, options = {}) {
  return request(method, path, { body: JSON.stringify(body === undefined ? {} : body), headers: { 'Content-Type': 'application/json' }, keepalive: Boolean(options.keepalive), signal: options.signal });
}

/** Raw body upload (sounds and images): putRaw('/api/sounds/alarm.wav', file, 'audio/wav'). */
export function putRaw(path, blob, contentType) {
  return request('PUT', path, { body: blob, headers: { 'Content-Type': contentType } });
}

/**
 * Raw body upload with progress, for large files (fetch cannot report upload progress): returns {promise, abort}.
 * onProgress(loaded, total) is called while the body is sent; abort() rejects with code 'aborted'.
 * A 401 reaches the login screen exactly like any other request.
 */
export function putRawXhr(path, blob, contentType, { onProgress, timeoutMs = 300000 } = {}) {
  const url = safeLocalPath(path);
  if (!url) return { promise: Promise.reject(new ApiError(0, 'bad_path', 'Only same-origin paths can be requested')), abort() {} };
  const xhr = new XMLHttpRequest();
  const promise = new Promise((resolve, reject) => {
    xhr.open('PUT', url);
    xhr.timeout = timeoutMs;
    xhr.setRequestHeader('Content-Type', contentType);
    if (typeof onProgress === 'function') {
      xhr.upload.addEventListener('progress', (event) => {
        if (event.lengthComputable) onProgress(event.loaded, event.total);
      });
    }
    xhr.addEventListener('load', () => {
      if (xhr.status >= 200 && xhr.status < 300) {
        try {
          resolve(xhr.responseText ? JSON.parse(xhr.responseText) : null);
        } catch (err) {
          reject(new ApiError(xhr.status, 'bad_response', 'The server answered with something unreadable'));
        }
        return;
      }
      const error = errorFromParts(xhr.status, xhr.responseText || '', xhr.getResponseHeader('Retry-After'));
      if (xhr.status === 401 && unauthorizedHandler) unauthorizedHandler();
      reject(error);
    });
    xhr.addEventListener('error', () => reject(new ApiError(0, 'upload_interrupted', 'The connection was lost during the upload')));
    xhr.addEventListener('timeout', () => reject(new ApiError(0, 'timeout', 'The upload took too long')));
    xhr.addEventListener('abort', () => reject(new ApiError(0, 'aborted', 'Cancelled')));
    xhr.send(blob);
  });
  return { promise, abort: () => xhr.abort() };
}
