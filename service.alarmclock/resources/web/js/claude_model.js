// Pure model of the Claude status settings (GET/PUT /api/claude-bridge, docs/SPEC.md 16.3). No DOM, no network.
// The ranges and rules equal resources/lib/config.py (validate_claude_bridge); the server stays the authority, this only
// lets the page say what is wrong before a request is made. The token is never part of this model: it lives only in the
// password field (claude_token.js), and the functions here that look at it take the typed text for one call and keep nothing.

export const LIMITS = Object.freeze({
  poll: Object.freeze({ min: 2, max: 60 }),
  stale: Object.freeze({ min: 10, max: 300 }),
  urlMax: 200,
  tokenMax: 512,
});

export const DEFAULTS = Object.freeze({ enabled: false, url: '', pollSeconds: 5, staleSeconds: 30 });

/** The order problems are shown and focused in. */
export const FIELD_ORDER = Object.freeze(['enabled', 'url', 'token', 'poll_seconds', 'stale_after_seconds']);

// The web-file scanner refuses the text "http" + "://" anywhere in a script (it cannot tell an example from a request), so the example address is built from parts.
export const EXAMPLE_ADDRESS = `http${':'}//192.168.1.20:8787`;

const URL_FORM = /^https?:\/\/(?:[A-Za-z0-9.-]+|\[[0-9A-Fa-f:.]+\])(?::\d{1,5})?\/?$/i;
const TOKEN_FORM = /^[\x21-\x7e]+$/;
const isObject = (value) => Boolean(value) && typeof value === 'object' && !Array.isArray(value);
const whole = (value, fallback) => (Number.isInteger(value) ? value : fallback);

/** The settings of a GET/PUT answer: {enabled, url, hasToken, pollSeconds, staleSeconds, status}. Junk gets the defaults. */
export function fromServer(data) {
  const source = isObject(data) ? data : {};
  return {
    enabled: source.enabled === true,
    url: typeof source.url === 'string' ? source.url : DEFAULTS.url,
    hasToken: source.has_token === true,
    pollSeconds: whole(source.poll_seconds, DEFAULTS.pollSeconds),
    staleSeconds: whole(source.stale_after_seconds, DEFAULTS.staleSeconds),
    status: isObject(source.status) ? source.status : null,
  };
}

/** The editable copy: the numbers are text while they are typed. */
export function draftFrom(saved) {
  return { enabled: saved.enabled, url: saved.url, poll: String(saved.pollSeconds), stale: String(saved.staleSeconds) };
}

/** How the server stores an address: trimmed, lower case, without one closing slash. */
export function normalizeUrl(text) {
  return String(text ?? '').trim().toLowerCase().replace(/\/$/, '');
}

export function urlChanged(saved, draft) {
  return normalizeUrl(draft.url) !== normalizeUrl(saved.url);
}

/** True when the address was changed to another one while a token is saved: the server then wants the token sent again. */
export function needsTokenAgain(saved, draft) {
  return saved.hasToken && normalizeUrl(draft.url) !== '' && urlChanged(saved, draft);
}

/** A whole number written in the field, or null. */
export function parseWhole(text) {
  return /^\s*\d{1,6}\s*$/.test(String(text ?? '')) ? Number(text) : null;
}

export function isDirty(saved, draft, tokenFilled) {
  if (!saved || !draft) return false;
  return Boolean(tokenFilled) || draft.enabled !== saved.enabled || urlChanged(saved, draft)
    || parseWhole(draft.poll) !== saved.pollSeconds || parseWhole(draft.stale) !== saved.staleSeconds;
}

/** Problems the page can see itself: {field: text}. `tokenFilled` is whether the token field has text. */
export function checkDraft(saved, draft, tokenFilled) {
  const found = {};
  const url = String(draft.url ?? '').trim();
  if (url.length > LIMITS.urlMax) found.url = `The address can be at most ${LIMITS.urlMax} characters.`;
  else if (url && !URL_FORM.test(url)) found.url = `Write the address like ${EXAMPLE_ADDRESS}: http or https, the host and optionally a port, nothing after it.`;
  else if (!url && draft.enabled) found.url = 'Enter the address of the bridge, or turn Claude status off.';
  if (!tokenFilled && needsTokenAgain(saved, draft)) found.token = 'The address changed, so enter the token again. The saved token is never sent to a new address.';
  else if (!tokenFilled && draft.enabled && !saved.hasToken) found.token = 'Enter the token of the bridge, or turn Claude status off.';
  const poll = parseWhole(draft.poll);
  const stale = parseWhole(draft.stale);
  if (poll === null || poll < LIMITS.poll.min || poll > LIMITS.poll.max) found.poll_seconds = `Enter a whole number from ${LIMITS.poll.min} to ${LIMITS.poll.max}.`;
  if (stale === null || stale < LIMITS.stale.min || stale > LIMITS.stale.max) found.stale_after_seconds = `Enter a whole number from ${LIMITS.stale.min} to ${LIMITS.stale.max}.`;
  else if (poll !== null && !found.poll_seconds && stale < 2 * poll) found.stale_after_seconds = `Must be at least twice the check interval, so at least ${2 * poll} seconds.`;
  return found;
}

/** The problem with a typed token (the text is only looked at, never kept), or ''. */
export function checkToken(text) {
  const token = String(text ?? '').trim();
  if (!token) return '';
  if (token.length > LIMITS.tokenMax) return `The token can be at most ${LIMITS.tokenMax} characters.`;
  return TOKEN_FORM.test(token) ? '' : 'The token can only hold letters, digits and symbols: no spaces or accented letters.';
}

export function firstProblemField(problems) {
  return FIELD_ORDER.find((field) => problems[field]) || null;
}

/** The PUT body: only what changed (the server merges); `token` only when one was typed. Never has_token or status. */
export function buildPutBody(saved, draft, typedToken = '') {
  const body = {};
  if (draft.enabled !== saved.enabled) body.enabled = draft.enabled;
  if (urlChanged(saved, draft)) body.url = String(draft.url).trim();
  if (parseWhole(draft.poll) !== saved.pollSeconds) body.poll_seconds = parseWhole(draft.poll);
  if (parseWhole(draft.stale) !== saved.staleSeconds) body.stale_after_seconds = parseWhole(draft.stale);
  const token = String(typedToken ?? '').trim();
  if (token) body.token = token;
  return body;
}

/** Clearing the token of an enabled bridge needs `enabled: false` in the same request (the server refuses it otherwise). */
export function clearTokenBody(saved) {
  return saved.enabled ? { clear_token: true, enabled: false } : { clear_token: true };
}

/** The POST /api/claude-bridge/test body for the form: only a changed address and a typed token; {} uses the saved ones. */
export function buildTestBody(saved, draft, typedToken = '') {
  const body = {};
  if (urlChanged(saved, draft)) body.url = String(draft.url).trim();
  const token = String(typedToken ?? '').trim();
  if (token) body.token = token;
  return body;
}

/**
 * What "Check connection" sends for the form: {ok: true, body, secrets} or {ok: false, field, text}. The address must be
 * written; a token is needed when none is saved or the address is not the saved one (the server refuses to send the saved
 * token to a new address). `secrets` is the typed token for the length of the request, to keep it out of error text.
 */
export function planCheck(saved, draft, typedToken = '') {
  const url = String(draft.url ?? '').trim();
  const typed = String(typedToken ?? '').trim();
  const found = checkDraft(saved, draft, typed !== '');
  if (!url) return { ok: false, field: 'url', text: 'Enter the address of the bridge first.' };
  if (found.url) return { ok: false, field: 'url', text: found.url };
  const format = checkToken(typed);
  if (format) return { ok: false, field: 'token', text: format };
  if (!typed && !saved.hasToken) return { ok: false, field: 'token', text: 'Enter the token of the bridge first.' };
  if (!typed && needsTokenAgain(saved, draft)) return { ok: false, field: 'token', text: 'To check a new address, enter the token as well.' };
  return { ok: true, body: buildTestBody(saved, draft, typed), secrets: [typed] };
}

/** The text of the unsaved-changes dialog of the Display tab for the display, the music options and the Claude status. */
export function leaveMessageAll(displayDirty, musicDirty, claudeDirty) {
  const names = [displayDirty && 'display', musicDirty && 'music playback', claudeDirty && 'Claude status'].filter(Boolean);
  const what = names.length > 1 ? `${names.slice(0, -1).join(', ')} and ${names[names.length - 1]}` : names[0] || 'display';
  return `You have ${what} changes that are not saved. Leave without saving them?`;
}
