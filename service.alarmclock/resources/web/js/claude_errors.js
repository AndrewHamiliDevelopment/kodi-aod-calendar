// Errors of the Claude status routes in plain English. Pure. The server's 422 messages name the field and never echo a value
// (docs/SPEC.md 16.3); this still refuses to show a text that contains something the user typed as a secret.
import { describeError } from './errors.js';

const LABEL = Object.freeze({
  enabled: 'The on/off switch',
  url: 'The address',
  token: 'The token',
  poll_seconds: 'The check interval',
  stale_after_seconds: 'The "offline after" time',
  clear_token: 'Clearing the token',
});

export const GENERIC_REJECTED = 'The value was not accepted.';
const MIN_SECRET = 6;                      // a shorter "secret" would match ordinary words: the server's wording is trusted then

/** The text, or a fixed sentence when it contains one of the secrets (never expected: a safety net). */
export function scrub(text, secrets = []) {
  const value = String(text ?? '');
  return secrets.some((secret) => typeof secret === 'string' && secret.length >= MIN_SECRET && value.includes(secret)) ? GENERIC_REJECTED : value;
}

const KNOWN = [
  [/send the token again when the url changes/i, () => 'The address changed, so enter the token again. The saved token is never sent to a new address.'],
  [/send the token too when you check a url/i, () => 'To check a new address, enter the token as well. The saved token is never sent to a new address.'],
  [/set the url and the token first/i, () => 'Enter the address and the token before turning this on.'],
  [/send a new token, omit it/i, () => 'Enter a new token, or leave the field empty to keep the saved one.'],
  [/cannot be sent together with clear_token/i, () => 'Enter a new token or clear the saved one, not both.'],
];

function friendly(field, rest) {
  for (const [pattern, text] of KNOWN) if (pattern.test(rest)) return text();
  const label = LABEL[field] || 'This value';
  const tail = rest.trim().replace(/\.$/, '');
  return /^(?:must|can|cannot|needs)\b/i.test(tail) ? `${label} ${tail}.` : `${tail.charAt(0).toUpperCase()}${tail.slice(1)}.`;
}

/** {field, text} of a refused request (422 `claude_bridge.url: ...`); field is 'form' when the message names no field of the form. */
export function mapInvalid(err, secrets = []) {
  const found = /^(?:claude_bridge\.)?([a-z_]+):\s*(.+)$/i.exec(String(err && err.message ? err.message : ''));
  const field = found && Object.prototype.hasOwnProperty.call(LABEL, found[1]) ? found[1] : null;
  if (!field) return { field: 'form', text: 'Not saved. A value was not accepted.' };
  const rest = scrub(found[2], secrets);                  // before the wording is changed: a capital letter must not hide a secret
  const text = rest === GENERIC_REJECTED ? rest : scrub(friendly(field, rest), secrets);
  return { field: field === 'clear_token' ? 'form' : field, text: field === 'clear_token' ? `Not saved. ${text}` : text };
}

/** {field, text} for a failed PUT: a 422 lands on its field, anything else is a sentence for the form. */
export function mapSaveError(err, secrets = []) {
  if (err && err.status === 422) return mapInvalid(err, secrets);
  return { field: 'form', text: `Not saved. ${scrub(describeError(err), secrets)}` };
}

/** What a failed bridge check says: {kind, text, field?, retryAfter?}. kind: busy, rate_limited, unavailable, invalid or other. */
export function describeTestError(err, secrets = []) {
  if (err && err.status === 409) return { kind: 'busy', text: 'A check is already running. Wait for it to finish, then try again.' };
  if (err && err.status === 429) {
    const wait = Math.max(1, Math.ceil(Number(err.retryAfter) || 2));
    return { kind: 'rate_limited', retryAfter: wait, text: `A check just ended. Wait ${wait} ${wait === 1 ? 'second' : 'seconds'} and try again.` };
  }
  if (err && err.status === 503) {
    return { kind: 'unavailable', text: 'The Claude status service is not running on this device, so the bridge cannot be checked here. Restart Kodi or the add-on, then try again.' };
  }
  if (err && err.status === 422) {
    const mapped = mapInvalid(err, secrets);
    return { kind: 'invalid', field: mapped.field, text: mapped.field === 'form' ? 'The values in the form were not accepted.' : mapped.text };
  }
  return { kind: 'other', text: scrub(describeError(err), secrets) };
}
