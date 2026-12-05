// Plain-English words for the poller's status (GET /api/claude-bridge `status`) and for the result of a bridge check
// (POST /api/claude-bridge/test). Pure: no DOM, no network. Everything shown comes from fixed sentences or from the
// server's own fixed `message`; counts and codes are placed as text only.
import { parseNaiveIso, MONTH_SHORT } from './preview.js';

export const COUNT_LABELS = Object.freeze([
  ['needs_you', 'Needs you', 'needs you'],
  ['failed', 'Failed', 'failed'],
  ['working', 'Working', 'working'],
  ['done', 'Done', 'done'],
  ['idle', 'Idle', 'idle'],
  ['stopped', 'Stopped', 'stopped'],
]);

const pad2 = (value) => String(value).padStart(2, '0');
const isObject = (value) => Boolean(value) && typeof value === 'object' && !Array.isArray(value);

/** "10:15:04 today", or "2 Dec 10:15:04" on another day (the stamp is the device's naive local time); '' when unreadable. */
export function formatStamp(iso, now = new Date()) {
  const at = parseNaiveIso(iso);
  if (!at) return '';
  const time = `${pad2(at.hour)}:${pad2(at.minute)}:${pad2(at.second)}`;
  const today = at.year === now.getFullYear() && at.month === now.getMonth() + 1 && at.day === now.getDate();
  return today ? `${time} today` : `${at.day} ${MONTH_SHORT[at.month - 1]} ${time}`;
}

/** [{key, label, value}] for the six counts in the order the TV shows them, or null when there are none. */
export function countList(counts) {
  if (!isObject(counts)) return null;
  return COUNT_LABELS.map(([key, label]) => ({ key, label, value: Number.isInteger(counts[key]) ? counts[key] : 0 }));
}

/** "1 needs you, 2 working" (only what is not zero), or "no agents" when everything is zero; '' without counts. */
export function countsSentence(counts) {
  if (!isObject(counts)) return '';
  const parts = COUNT_LABELS.filter(([key]) => Number.isInteger(counts[key]) && counts[key] > 0).map(([key, , word]) => `${counts[key]} ${word}`);
  return parts.length ? parts.join(', ') : 'no agents';
}

const SOURCE_WORDS = Object.freeze({
  ok: 'working',
  degraded: 'degraded: some agents may be missing',
  off: 'turned off on the bridge',
  error: 'reports an error',
  unknown: 'unknown',
});

export function sourceWords(source, code) {
  const words = Object.prototype.hasOwnProperty.call(SOURCE_WORDS, source) ? SOURCE_WORDS[source] : '';
  if (!words) return '';
  return code && (source === 'error' || source === 'degraded') ? `${words} (${code})` : words;
}

const SHOWS_WORDS = Object.freeze({
  ok: 'the agent counts',
  source: '"status unknown" (the bridge has no usable data)',
  offline: '"offline" with the reason',
});

export function showsWords(shows) {
  return Object.prototype.hasOwnProperty.call(SHOWS_WORDS, shows) ? SHOWS_WORDS[shows] : 'nothing';
}

function pollingWords(polling, pollSeconds) {
  if (polling === 'off') return 'Off. Turn it on above to show the Claude agents on the clock.';
  if (polling === 'needs_setup') return 'Needs setup: enter the address and the token of the bridge.';
  if (polling === 'waiting') return 'On, waiting for the clock to open on the TV. The bridge is only asked while the clock is shown.';
  if (polling === 'active') return `Asking the bridge every ${pollSeconds} ${pollSeconds === 1 ? 'second' : 'seconds'} while the clock is shown.`;
  return 'Unknown.';
}

function resultWords(status) {
  if (status.result === 'ok') return 'The last check worked.';
  if (status.result === 'source') return 'The bridge answered, but its own source has nothing usable.';
  if (status.result === 'error') return 'The last check failed.';
  return status.polling === 'off' || status.polling === 'needs_setup' ? '' : 'No answer from the bridge yet.';
}

/**
 * The words of the status block: {available, headline, tone, rows: [{label, value}], counts}. `headline` is the one sentence
 * that is announced to screen readers: it holds no times, so it only changes when the state does. `settings` is the saved
 * settings ({pollSeconds, staleSeconds}); `status` null means the service has no poller.
 */
export function describeStatus(status, settings, now = new Date()) {
  if (!isObject(status)) {
    return { available: false, tone: 'quiet', rows: [], counts: null,
      headline: 'The Claude status service is not running on this device, so there is no status to show. The settings can still be saved.' };
  }
  const rows = [];
  const headline = [pollingWords(status.polling, settings.pollSeconds), resultWords(status)].filter(Boolean).join(' ');
  const lastOk = formatStamp(status.last_ok, now);
  rows.push({ label: 'Last good answer', value: lastOk ? `${lastOk}${status.stale ? `, older than ${settings.staleSeconds} seconds` : ''}` : 'none yet' });
  const attempt = formatStamp(status.last_attempt, now);
  if (attempt) rows.push({ label: 'Last check', value: attempt });
  const source = sourceWords(status.source, status.source_code);
  if (source) rows.push({ label: 'The bridge\'s own source', value: source });
  if (status.result === 'error' || (status.polling !== 'off' && status.reason)) {
    const message = typeof status.message === 'string' && status.message ? status.message : 'The check failed.';
    rows.push({ label: 'Problem', value: message });
  }
  if (status.polling !== 'off') rows.push({ label: 'The TV shows', value: showsWords(status.shows) });
  if (status.fetching) rows.push({ label: 'Now', value: 'checking the bridge' });
  const tone = status.result === 'error' || status.stale ? 'error' : status.result === 'source' ? 'warn' : status.result === 'ok' ? 'ok' : 'quiet';
  return { available: true, headline, tone, rows, counts: countList(status.counts) };
}

const TLS_HINT = 'Plain http on a trusted home network is the supported way: use an address that starts with http, or give the bridge a certificate this device trusts.';

/** The words of a bridge check answer: {tone, headline, lines}. */
export function describeTest(result) {
  const r = isObject(result) ? result : {};
  if (r.ok !== true) {
    const lines = [typeof r.message === 'string' && r.message ? r.message : 'The check failed.'];
    if (r.reason === 'tls_error') lines.push(TLS_HINT);
    return { tone: 'error', headline: 'Could not connect.', lines };
  }
  const took = Number.isFinite(r.elapsed_ms) ? ` in ${Math.max(0, Math.round(r.elapsed_ms))} ms` : '';
  const code = r.source_code ? ` (${r.source_code})` : '';
  if (r.source === 'ok') return { tone: 'ok', headline: `Connected: the bridge answered${took}.`, lines: [`Agents: ${countsSentence(r.counts)}.`] };
  if (r.source === 'degraded') {
    return { tone: 'warn', headline: `Connected${took}, but the bridge's own source is degraded${code}.`, lines: [`Agents: ${countsSentence(r.counts)}. Some agents may be missing.`] };
  }
  const why = r.source === 'off' ? 'is turned off' : r.source === 'error' ? `reports an error${code}` : 'is unknown';
  return { tone: 'warn', headline: `Connected${took}, but the bridge's own source ${why}.`, lines: ['The TV would show "status unknown" until the bridge has usable data.'] };
}
