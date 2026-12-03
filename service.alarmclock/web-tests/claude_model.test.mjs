import test from 'node:test';
import assert from 'node:assert/strict';
import {
  LIMITS, DEFAULTS, FIELD_ORDER, fromServer, draftFrom, normalizeUrl, urlChanged, needsTokenAgain, parseWhole, isDirty, checkDraft, checkToken,
  firstProblemField, buildPutBody, clearTokenBody, buildTestBody, planCheck, leaveMessageAll,
} from '../resources/web/js/claude_model.js';

const SERVER = { enabled: true, url: 'http://192.168.1.20:8787', has_token: true, poll_seconds: 5, stale_after_seconds: 30, status: { polling: 'active' } };
const saved = (over = {}) => ({ ...fromServer(SERVER), ...over });
const draftOf = (over = {}, base = saved()) => ({ ...draftFrom(base), ...over });

test('the ranges are the ones of the contract', () => {
  assert.deepEqual({ ...LIMITS.poll }, { min: 2, max: 60 });
  assert.deepEqual({ ...LIMITS.stale }, { min: 10, max: 300 });
  assert.equal(LIMITS.urlMax, 200);
  assert.equal(LIMITS.tokenMax, 512);
  assert.deepEqual(DEFAULTS, { enabled: false, url: '', pollSeconds: 5, staleSeconds: 30 });
  assert.deepEqual([...FIELD_ORDER], ['enabled', 'url', 'token', 'poll_seconds', 'stale_after_seconds']);
});

test('fromServer reads the settings and the status, and never looks for a token', () => {
  assert.deepEqual(fromServer(SERVER), { enabled: true, url: 'http://192.168.1.20:8787', hasToken: true, pollSeconds: 5, staleSeconds: 30, status: { polling: 'active' } });
  assert.equal('token' in fromServer({ ...SERVER, token: 'leaked' }), false);
  assert.equal(fromServer({ ...SERVER, status: null }).status, null);
});

test('fromServer gives the defaults for junk', () => {
  for (const junk of [null, undefined, 'x', 7, [], {}]) {
    assert.deepEqual(fromServer(junk), { enabled: false, url: '', hasToken: false, pollSeconds: 5, staleSeconds: 30, status: null });
  }
  assert.equal(fromServer({ enabled: 'yes', has_token: 1, poll_seconds: '5', url: 4 }).enabled, false);
});

test('the draft holds the numbers as text so they can be typed', () => {
  assert.deepEqual(draftFrom(saved()), { enabled: true, url: 'http://192.168.1.20:8787', poll: '5', stale: '30' });
});

test('an address is compared the way the server stores it: trimmed, lower case, one closing slash dropped', () => {
  assert.equal(normalizeUrl('  HTTP://Bridge.Local:8787/ '), 'http://bridge.local:8787');
  assert.equal(urlChanged(saved(), draftOf({ url: 'HTTP://192.168.1.20:8787/' })), false);
  assert.equal(urlChanged(saved(), draftOf({ url: 'http://192.168.1.21:8787' })), true);
  assert.equal(urlChanged(saved(), draftOf({ url: '' })), true);
});

test('a changed address asks for the token again only when a token is saved and the new address is not empty', () => {
  assert.equal(needsTokenAgain(saved(), draftOf({ url: 'http://192.168.1.21:8787' })), true);
  assert.equal(needsTokenAgain(saved(), draftOf({ url: 'HTTP://192.168.1.20:8787/' })), false);   // the same address written differently
  assert.equal(needsTokenAgain(saved(), draftOf({ url: '' })), false);                              // clearing the address needs nothing
  assert.equal(needsTokenAgain(saved({ hasToken: false }), draftOf({ url: 'http://x.local' })), false);
});

test('parseWhole accepts whole numbers only', () => {
  assert.equal(parseWhole('5'), 5);
  assert.equal(parseWhole(' 12 '), 12);
  for (const bad of ['', ' ', '5.5', '-3', '1e2', 'abc', '5s', null, undefined]) assert.equal(parseWhole(bad), null, String(bad));
});

test('isDirty looks at every field, the address as the server would store it, and the token field', () => {
  assert.equal(isDirty(saved(), draftOf(), false), false);
  assert.equal(isDirty(saved(), draftOf({ url: 'HTTP://192.168.1.20:8787' }), false), false);
  assert.equal(isDirty(saved(), draftOf({ enabled: false }), false), true);
  assert.equal(isDirty(saved(), draftOf({ url: 'http://other.local' }), false), true);
  assert.equal(isDirty(saved(), draftOf({ poll: '6' }), false), true);
  assert.equal(isDirty(saved(), draftOf({ stale: '31' }), false), true);
  assert.equal(isDirty(saved(), draftOf(), true), true);
  assert.equal(isDirty(null, null, true), false);
});

test('checkDraft: a saved, valid draft has no problems', () => {
  assert.deepEqual(checkDraft(saved(), draftOf(), false), {});
});

test('checkDraft: the address', () => {
  const bad = (url) => checkDraft(saved(), draftOf({ url }), true).url;
  for (const url of ['192.168.1.20:8787', 'ftp://x.local', 'http://x.local/path', 'http://x.local?a=1', 'http://user@x.local', 'http://x .local', 'http://']) {
    assert.match(bad(url), /Write the address like http:\/\/192\.168\.1\.20:8787/, url);
  }
  for (const url of ['http://192.168.1.20:8787', 'https://bridge.example.com', 'HTTP://Bridge.Local', 'http://[fd00::1]:8787', 'http://x.local/']) assert.equal(bad(url), undefined, url);
  assert.match(bad(`http://${'a'.repeat(200)}.example`), /at most 200 characters/);
  assert.match(bad(''), /Enter the address of the bridge, or turn Claude status off/);
  assert.equal(checkDraft(saved({ enabled: false, hasToken: false }), draftOf({ enabled: false, url: '' }), false).url, undefined);   // off: an empty address is fine
});

test('checkDraft: the token is needed when none is saved and the switch is on, or when the address changed', () => {
  assert.match(checkDraft(saved({ hasToken: false }), draftOf(), false).token, /Enter the token of the bridge/);
  assert.equal(checkDraft(saved({ hasToken: false }), draftOf(), true).token, undefined);
  assert.equal(checkDraft(saved({ hasToken: false, enabled: false }), draftOf({ enabled: false }), false).token, undefined);
  assert.match(checkDraft(saved(), draftOf({ url: 'http://other.local' }), false).token, /address changed, so enter the token again/);
  assert.equal(checkDraft(saved(), draftOf({ url: 'http://other.local' }), true).token, undefined);
  assert.equal(checkDraft(saved(), draftOf(), false).token, undefined);                       // the saved token is kept
});

test('checkDraft: the interval and the offline time have their ranges', () => {
  const found = (poll, stale) => checkDraft(saved(), draftOf({ poll, stale }), false);
  assert.equal(found('2', '30').poll_seconds, undefined);
  assert.equal(found('60', '300').poll_seconds, undefined);
  for (const poll of ['1', '61', '', 'x', '2.5']) assert.match(found(poll, '30').poll_seconds, /whole number from 2 to 60/, poll);
  assert.equal(found('5', '10').stale_after_seconds, undefined);
  assert.equal(found('5', '300').stale_after_seconds, undefined);
  for (const stale of ['9', '301', '', 'x']) assert.match(found('5', stale).stale_after_seconds, /whole number from 10 to 300/, stale);
});

test('checkDraft: the offline time must be at least twice the interval', () => {
  const found = (poll, stale) => checkDraft(saved(), draftOf({ poll, stale }), false);
  assert.equal(found('15', '30').stale_after_seconds, undefined);
  assert.match(found('16', '30').stale_after_seconds, /at least twice the check interval, so at least 32 seconds/);
  assert.match(found('60', '100').stale_after_seconds, /at least 120 seconds/);
  assert.equal(found('60', '120').stale_after_seconds, undefined);
  assert.equal(found('x', '30').stale_after_seconds, undefined);                              // the interval's own message is enough
});

test('checkToken: printable ASCII, no spaces, at most 512 characters; the text is only looked at', () => {
  assert.equal(checkToken(''), '');
  assert.equal(checkToken('   '), '');
  assert.equal(checkToken(' abc-DEF_123.~ '), '');
  assert.equal(checkToken('a'.repeat(512)), '');
  assert.match(checkToken('a'.repeat(513)), /at most 512/);
  assert.match(checkToken('has space'), /no spaces/);
  assert.match(checkToken('café'), /no spaces or accented/);
  assert.match(checkToken('tab\there'), /no spaces/);
});

test('firstProblemField follows the order of the form', () => {
  assert.equal(firstProblemField({ stale_after_seconds: 'x', url: 'y' }), 'url');
  assert.equal(firstProblemField({ token: 'x', poll_seconds: 'y' }), 'token');
  assert.equal(firstProblemField({}), null);
});

test('the PUT body holds only what changed (the server merges)', () => {
  assert.deepEqual(buildPutBody(saved(), draftOf()), {});
  assert.deepEqual(buildPutBody(saved(), draftOf({ enabled: false })), { enabled: false });
  assert.deepEqual(buildPutBody(saved(), draftOf({ poll: '10', stale: '60' })), { poll_seconds: 10, stale_after_seconds: 60 });
  assert.deepEqual(buildPutBody(saved({ enabled: false }), draftOf({ enabled: true }, saved({ enabled: false }))), { enabled: true });
});

test('the PUT body omits the token unless one was typed, and trims it', () => {
  assert.equal('token' in buildPutBody(saved(), draftOf({ poll: '6' })), false);
  assert.equal('token' in buildPutBody(saved(), draftOf({ poll: '6' }), ''), false);
  assert.equal('token' in buildPutBody(saved(), draftOf({ poll: '6' }), '   '), false);
  assert.deepEqual(buildPutBody(saved(), draftOf(), '  new-token-1  '), { token: 'new-token-1' });
});

test('the PUT body sends the address only when it changed, with the token the server asks for', () => {
  assert.deepEqual(buildPutBody(saved(), draftOf({ url: 'HTTP://192.168.1.20:8787/' })), {});
  assert.deepEqual(buildPutBody(saved(), draftOf({ url: ' http://192.168.1.21:8787 ' }), 'tok-123'), { url: 'http://192.168.1.21:8787', token: 'tok-123' });
  assert.deepEqual(buildPutBody(saved(), draftOf({ enabled: false, url: '' })), { enabled: false, url: '' });
});

test('the PUT body never carries has_token, status or clear_token', () => {
  const body = buildPutBody(saved(), draftOf({ enabled: false, url: 'http://x.local', poll: '9', stale: '99' }), 'tok-123');
  assert.deepEqual(Object.keys(body).sort(), ['enabled', 'poll_seconds', 'stale_after_seconds', 'token', 'url']);
  for (const key of ['has_token', 'status', 'clear_token']) assert.equal(key in body, false);
});

test('clearing the token of a bridge that is on turns it off in the same request', () => {
  assert.deepEqual(clearTokenBody(saved()), { clear_token: true, enabled: false });
  assert.deepEqual(clearTokenBody(saved({ enabled: false })), { clear_token: true });
  assert.equal('token' in clearTokenBody(saved()), false);
});

test('the check body holds a changed address and a typed token, nothing else', () => {
  assert.deepEqual(buildTestBody(saved(), draftOf(), ''), {});
  assert.deepEqual(buildTestBody(saved(), draftOf({ poll: '9' }), ''), {});
  assert.deepEqual(buildTestBody(saved(), draftOf(), ' tok-123 '), { token: 'tok-123' });
  assert.deepEqual(buildTestBody(saved(), draftOf({ url: 'http://other.local' }), 'tok-123'), { url: 'http://other.local', token: 'tok-123' });
});

test('planCheck: the saved address and token are enough, so the body is empty', () => {
  assert.deepEqual(planCheck(saved(), draftOf(), ''), { ok: true, body: {}, secrets: [''] });
});

test('planCheck: it needs an address, a well-formed one, and a token where the server wants one', () => {
  assert.deepEqual(planCheck(saved(), draftOf({ url: '' }), 'tok-123'), { ok: false, field: 'url', text: 'Enter the address of the bridge first.' });
  assert.equal(planCheck(saved(), draftOf({ url: 'bridge' }), 'tok-123').field, 'url');
  assert.deepEqual(planCheck(saved({ hasToken: false }), draftOf(), ''), { ok: false, field: 'token', text: 'Enter the token of the bridge first.' });
  assert.deepEqual(planCheck(saved(), draftOf({ url: 'http://other.local' }), ''), { ok: false, field: 'token', text: 'To check a new address, enter the token as well.' });
  assert.equal(planCheck(saved(), draftOf(), 'has space').field, 'token');
  assert.deepEqual(planCheck(saved(), draftOf({ url: 'http://other.local' }), 'tok-123').body, { url: 'http://other.local', token: 'tok-123' });
  assert.deepEqual(planCheck(saved({ hasToken: false }), draftOf(), 'tok-123').body, { token: 'tok-123' });
});

test('leaveMessageAll names what is unsaved and keeps the old wording for display and music', () => {
  assert.equal(leaveMessageAll(true, false, false), 'You have display changes that are not saved. Leave without saving them?');
  assert.equal(leaveMessageAll(false, true, false), 'You have music playback changes that are not saved. Leave without saving them?');
  assert.equal(leaveMessageAll(true, true, false), 'You have display and music playback changes that are not saved. Leave without saving them?');
  assert.equal(leaveMessageAll(false, false, true), 'You have Claude status changes that are not saved. Leave without saving them?');
  assert.equal(leaveMessageAll(true, true, true), 'You have display, music playback and Claude status changes that are not saved. Leave without saving them?');
});
