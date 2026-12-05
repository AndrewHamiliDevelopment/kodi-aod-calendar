import test from 'node:test';
import assert from 'node:assert/strict';
import {
  COUNT_LABELS, formatStamp, countList, countsSentence, sourceWords, showsWords, describeStatus, describeTest,
} from '../resources/web/js/claude_status_text.js';

const NOW = new Date(2026, 11, 2, 10, 20, 0);                      // 2 Dec 2026, local time
const SETTINGS = { pollSeconds: 5, staleSeconds: 30 };
const COUNTS = { working: 2, needs_you: 1, idle: 3, done: 0, failed: 0, stopped: 0 };
const OK = {
  polling: 'active', display_open: true, fetching: false, result: 'ok', reason: null, message: null, http_status: 200,
  last_ok: '2026-12-02T10:15:04', last_attempt: '2026-12-02T10:15:04', stale: false, source: 'ok', source_code: null, counts: COUNTS, shows: 'ok',
};
const row = (words, label) => (words.rows.find((r) => r.label === label) || {}).value;

test('stamps are read as the device local time and say "today" only for today', () => {
  assert.equal(formatStamp('2026-12-02T10:15:04', NOW), '10:15:04 today');
  assert.equal(formatStamp('2026-12-01T23:59:59', NOW), '1 Dec 23:59:59');
  assert.equal(formatStamp('2025-12-02T10:15:04', NOW), '2 Dec 10:15:04');
  for (const junk of [null, undefined, '', 'not a time', 5]) assert.equal(formatStamp(junk, NOW), '');
});

test('the counts come in the order the TV shows them, with zeros kept', () => {
  assert.deepEqual(COUNT_LABELS.map(([key]) => key), ['needs_you', 'failed', 'working', 'done', 'idle', 'stopped']);
  assert.deepEqual(countList(COUNTS).map((c) => [c.key, c.value]),
    [['needs_you', 1], ['failed', 0], ['working', 2], ['done', 0], ['idle', 3], ['stopped', 0]]);
  assert.equal(countList(COUNTS)[0].label, 'Needs you');
  assert.equal(countList(null), null);
  assert.equal(countList([1, 2]), null);
  assert.equal(countList({ working: 'x' })[2].value, 0);
});

test('the counts sentence names only what is not zero, and says "no agents" for none', () => {
  assert.equal(countsSentence(COUNTS), '1 needs you, 2 working, 3 idle');
  assert.equal(countsSentence({ working: 0, needs_you: 0 }), 'no agents');
  assert.equal(countsSentence(null), '');
});

test('source and shows have plain words', () => {
  assert.equal(sourceWords('ok'), 'working');
  assert.equal(sourceWords('degraded', null), 'degraded: some agents may be missing');
  assert.equal(sourceWords('error', 'command_timeout'), 'reports an error (command_timeout)');
  assert.equal(sourceWords('off'), 'turned off on the bridge');
  assert.equal(sourceWords('unknown'), 'unknown');
  assert.equal(sourceWords(null), '');
  assert.equal(sourceWords('nonsense'), '');
  assert.match(showsWords('source'), /status unknown/);
  assert.match(showsWords('offline'), /offline/);
  assert.equal(showsWords('ok'), 'the agent counts');
  assert.equal(showsWords(null), 'nothing');
});

test('no poller: the headline says there is no status and the settings can still be saved', () => {
  const words = describeStatus(null, SETTINGS, NOW);
  assert.equal(words.available, false);
  assert.match(words.headline, /service is not running on this device/);
  assert.match(words.headline, /settings can still be saved/);
  assert.deepEqual(words.rows, []);
  assert.equal(words.counts, null);
});

test('off: nothing to ask, no "TV shows" row', () => {
  const words = describeStatus({ ...OK, polling: 'off', result: null, last_ok: null, last_attempt: null, source: 'unknown', counts: null, shows: null }, SETTINGS, NOW);
  assert.match(words.headline, /^Off\./);
  assert.doesNotMatch(words.headline, /No answer/);
  assert.equal(row(words, 'The TV shows'), undefined);
  assert.equal(row(words, 'Last good answer'), 'none yet');
  assert.equal(words.counts, null);
  assert.equal(words.tone, 'quiet');
});

test('needs setup: says so and shows the fixed sentence of the problem', () => {
  const words = describeStatus({ ...OK, polling: 'needs_setup', result: null, reason: 'invalid_config', message: 'Enter the bridge URL and the token first.', last_ok: null, last_attempt: null, counts: null, shows: null }, SETTINGS, NOW);
  assert.match(words.headline, /^Needs setup: enter the address and the token/);
  assert.equal(row(words, 'Problem'), 'Enter the bridge URL and the token first.');
});

test('waiting: the clock is not open, so the bridge is not asked', () => {
  const words = describeStatus({ ...OK, polling: 'waiting', display_open: false, result: null, last_ok: null, last_attempt: null, counts: null, shows: null }, SETTINGS, NOW);
  assert.match(words.headline, /^On, waiting for the clock to open on the TV/);
  assert.match(words.headline, /No answer from the bridge yet\.$/);
});

test('active and ok: the interval, the good answer, the counts and what the TV shows', () => {
  const words = describeStatus(OK, SETTINGS, NOW);
  assert.equal(words.headline, 'Asking the bridge every 5 seconds while the clock is shown. The last check worked.');
  assert.equal(words.tone, 'ok');
  assert.equal(row(words, 'Last good answer'), '10:15:04 today');
  assert.equal(row(words, 'Last check'), '10:15:04 today');
  assert.equal(row(words, "The bridge's own source"), 'working');
  assert.equal(row(words, 'The TV shows'), 'the agent counts');
  assert.equal(row(words, 'Problem'), undefined);
  assert.equal(words.counts.length, 6);
  assert.equal(words.counts[0].value, 1);
});

test('the headline holds no times, so a refresh that changes nothing announces nothing', () => {
  const later = describeStatus({ ...OK, last_ok: '2026-12-02T10:19:59', last_attempt: '2026-12-02T10:19:59' }, SETTINGS, new Date(2026, 11, 2, 10, 20, 0));
  assert.equal(later.headline, describeStatus(OK, SETTINGS, NOW).headline);
  assert.doesNotMatch(later.headline, /\d\d:\d\d/);
});

test('one second is "1 second"', () => {
  assert.match(describeStatus(OK, { pollSeconds: 1, staleSeconds: 30 }, NOW).headline, /every 1 second while/);
});

test('source: the bridge answered but its own source is down, and the TV shows "status unknown"', () => {
  const words = describeStatus({ ...OK, result: 'source', source: 'error', source_code: 'command_timeout', counts: { working: 0, needs_you: 0, idle: 0, done: 0, failed: 0, stopped: 0 }, shows: 'source' }, SETTINGS, NOW);
  assert.match(words.headline, /The bridge answered, but its own source has nothing usable\.$/);
  assert.equal(words.tone, 'warn');
  assert.equal(row(words, "The bridge's own source"), 'reports an error (command_timeout)');
  assert.match(row(words, 'The TV shows'), /status unknown/);
});

test('error: the fixed sentence of the problem, the last good answer and what the TV shows', () => {
  const words = describeStatus({ ...OK, result: 'error', reason: 'unauthorized', message: 'The bridge rejected the token (HTTP 401). Check the token.', http_status: 401, last_attempt: '2026-12-02T10:19:00', shows: 'offline' }, SETTINGS, NOW);
  assert.match(words.headline, /The last check failed\.$/);
  assert.equal(words.tone, 'error');
  assert.equal(row(words, 'Problem'), 'The bridge rejected the token (HTTP 401). Check the token.');
  assert.equal(row(words, 'Last good answer'), '10:15:04 today');
  assert.equal(row(words, 'Last check'), '10:19:00 today');
  assert.match(row(words, 'The TV shows'), /offline/);
});

test('error without a message still says something', () => {
  const words = describeStatus({ ...OK, result: 'error', reason: 'timeout', message: null }, SETTINGS, NOW);
  assert.equal(row(words, 'Problem'), 'The check failed.');
});

test('stale: the old answer is called old, and the tone is an error', () => {
  const words = describeStatus({ ...OK, stale: true, result: 'error', reason: 'timeout', message: 'The bridge did not answer in time.', shows: 'offline' }, SETTINGS, NOW);
  assert.equal(row(words, 'Last good answer'), '10:15:04 today, older than 30 seconds');
  assert.equal(words.tone, 'error');
});

test('a check in flight is shown', () => {
  assert.equal(row(describeStatus({ ...OK, fetching: true }, SETTINGS, NOW), 'Now'), 'checking the bridge');
  assert.equal(row(describeStatus(OK, SETTINGS, NOW), 'Now'), undefined);
});

test('the status never holds a token or an address: only the fields it is given are used', () => {
  const words = describeStatus({ ...OK, token: 'tok-SECRET-123', url: 'http://10.0.0.5:8787' }, SETTINGS, NOW);
  const all = JSON.stringify(words);
  assert.equal(all.includes('tok-SECRET-123'), false);
  assert.equal(all.includes('10.0.0.5'), false);
});

test('a check that worked shows the time taken and the counts', () => {
  const words = describeTest({ ok: true, reason: null, message: null, http_status: 200, source: 'ok', source_code: null, counts: COUNTS, elapsed_ms: 38 });
  assert.deepEqual(words, { tone: 'ok', headline: 'Connected: the bridge answered in 38 ms.', lines: ['Agents: 1 needs you, 2 working, 3 idle.'] });
});

test('a check that worked with no agents says so', () => {
  const words = describeTest({ ok: true, source: 'ok', counts: { working: 0, needs_you: 0, idle: 0, done: 0, failed: 0, stopped: 0 }, elapsed_ms: 12.4 });
  assert.equal(words.headline, 'Connected: the bridge answered in 12 ms.');
  assert.deepEqual(words.lines, ['Agents: no agents.']);
});

test('a check that worked but the bridge source is degraded, off, in error or unknown is a warning', () => {
  const degraded = describeTest({ ok: true, source: 'degraded', source_code: 'slow', counts: COUNTS, elapsed_ms: 20 });
  assert.equal(degraded.tone, 'warn');
  assert.match(degraded.headline, /own source is degraded \(slow\)/);
  assert.match(degraded.lines[0], /Some agents may be missing/);
  for (const [source, words] of [['off', /is turned off/], ['error', /reports an error \(command_timeout\)/], ['unknown', /is unknown/]]) {
    const found = describeTest({ ok: true, source, source_code: source === 'error' ? 'command_timeout' : null, counts: null, elapsed_ms: 5 });
    assert.equal(found.tone, 'warn', source);
    assert.match(found.headline, words, source);
    assert.match(found.lines[0], /status unknown/, source);
  }
});

test('a check that failed shows the fixed sentence of the reason', () => {
  const words = describeTest({ ok: false, reason: 'unauthorized', message: 'The bridge rejected the token (HTTP 401). Check the token.', http_status: 401, source: null, counts: null, elapsed_ms: 31 });
  assert.deepEqual(words, { tone: 'error', headline: 'Could not connect.', lines: ['The bridge rejected the token (HTTP 401). Check the token.'] });
});

test('a 421 shows the host and port that were sent, so the bridge can list them', () => {
  const message = "The bridge refused the Host header (HTTP 421). The bridge's allowedHosts must list exactly this host:port: 192.168.1.20:8787";
  const words = describeTest({ ok: false, reason: 'misdirected_host', message, http_status: 421 });
  assert.equal(words.lines[0], message);
  assert.match(words.lines[0], /192\.168\.1\.20:8787/);
});

test('a TLS error says plain http on a trusted LAN is the supported mode', () => {
  const words = describeTest({ ok: false, reason: 'tls_error', message: 'The secure connection failed (the certificate is not trusted or does not match the host).' });
  assert.equal(words.lines.length, 2);
  assert.match(words.lines[1], /Plain http on a trusted home network is the supported way/);
  assert.match(words.lines[1], /certificate this device trusts/);
});

test('nothing to check (invalid_config) and junk answers fail politely', () => {
  assert.equal(describeTest({ ok: false, reason: 'invalid_config', message: 'Enter the bridge URL and the token first.' }).lines[0], 'Enter the bridge URL and the token first.');
  assert.deepEqual(describeTest(null).lines, ['The check failed.']);
  assert.equal(describeTest({ ok: false }).lines[0], 'The check failed.');
});
