import test from 'node:test';
import assert from 'node:assert/strict';
import { actionButtons, focusTarget, formatFireAt, setText, summarize } from '../resources/web/js/status.js';

const NOW = new Date(2026, 10, 16, 5, 0, 0);   // Monday 16 November 2026, 05:00 local

test('formatFireAt reads a naive local ISO string without timezone maths', () => {
  assert.equal(formatFireAt('2026-11-16T06:30:00', NOW), 'today 06:30');
  assert.equal(formatFireAt('2026-11-17T06:30:00', NOW), 'tomorrow 06:30');
  assert.equal(formatFireAt('2026-11-20T07:05:00', NOW), 'Fri 07:05');
  assert.equal(formatFireAt('2026-12-25T07:05:00', NOW), 'Fri 25 Dec 07:05');
  assert.equal(formatFireAt('garbage', NOW), '');
});

const alarms = [{ id: 'a1', label: 'Weekday wake-up' }, { id: 'a2', label: '<b>x</b>' }];
const base = (extra) => ({ config: { alarms }, next_alarm: null, ringing: { state: 'idle', alarm_id: null, next_fire: null }, config_error: null, using_last_good: false, ...extra });

test('summarize: no alarm, idle', () => {
  const s = summarize(base(), NOW);
  assert.equal(s.nextText, 'No upcoming alarm');
  assert.equal(s.mode, 'idle');
  assert.equal(s.banner, null);
});

test('summarize: next alarm with its label', () => {
  const s = summarize(base({ next_alarm: { id: 'a1', fire_at: '2026-11-16T06:30:00' } }), NOW);
  assert.equal(s.nextText, 'Next: Weekday wake-up, today 06:30');
});

test('summarize: ringing shows the label and offers snooze and dismiss', () => {
  const s = summarize(base({ ringing: { state: 'ringing', alarm_id: 'a2', next_fire: null } }), NOW);
  assert.equal(s.mode, 'ringing');
  assert.equal(s.ringingText, 'Ringing: <b>x</b>');           // plain text, rendered with textContent later
});

test('summarize: snoozed shows the time from ringing.next_fire', () => {
  const s = summarize(base({ ringing: { state: 'snoozed', alarm_id: 'a1', next_fire: '2026-11-16T06:39:00' } }), NOW);
  assert.equal(s.mode, 'snoozed');
  assert.equal(s.ringingText, 'Snoozed until 06:39');
});

test('summarize: config problems say which copy is running', () => {
  const lastGood = summarize(base({ config_error: 'alarms[0].time: bad', using_last_good: true }), NOW);
  assert.match(lastGood.banner, /last good/i);
  assert.match(lastGood.banner, /alarms\[0\]\.time: bad/);
  const defaults = summarize(base({ config_error: 'broken', using_last_good: false }), NOW);
  assert.match(defaults.banner, /defaults/i);
});

test('summarize survives a malformed state', () => {
  for (const bad of [null, {}, { ringing: null }, { next_alarm: { id: 'zz', fire_at: 5 } }]) {
    const s = summarize(bad, NOW);
    assert.equal(typeof s.nextText, 'string');
    assert.equal(s.mode, 'idle');
  }
});

test('a snoozed alarm keeps its "Snoozed until" text and offers exactly one Cancel alarm button', () => {
  const s = summarize(base({ ringing: { state: 'snoozed', alarm_id: 'a1', next_fire: '2026-11-16T06:39:00' } }), NOW);
  assert.equal(s.ringingText, 'Snoozed until 06:39');
  assert.deepEqual(actionButtons(s.mode), { snooze: false, dismiss: false, cancel: true });
});

test('a ringing alarm keeps Snooze and Dismiss and shows no Cancel alarm button', () => {
  const s = summarize(base({ ringing: { state: 'ringing', alarm_id: 'a1', next_fire: null } }), NOW);
  assert.deepEqual(actionButtons(s.mode), { snooze: true, dismiss: true, cancel: false });
});

test('an idle or unknown state offers no buttons', () => {
  for (const state of [undefined, null, base(), base({ ringing: { state: 'weird' } })]) {
    const b = actionButtons(summarize(state, NOW).mode);
    assert.deepEqual(b, { snooze: false, dismiss: false, cancel: false });
  }
});

// --- keyboard focus after the header re-renders (R3-M1) and aria-live rewrites (R3-M10) -----------------------------

const MODES = ['idle', 'ringing', 'snoozed'];

test('focusTarget: nothing focused in the header means nothing to do', () => {
  for (const mode of MODES) {
    assert.equal(focusTarget(null, actionButtons(mode)), null);
    assert.equal(focusTarget(undefined, actionButtons(mode)), null);
    assert.equal(focusTarget('somewhere-else', actionButtons(mode)), null);
  }
});

test('focusTarget: a button that is still offered keeps focus', () => {
  assert.equal(focusTarget('snooze', actionButtons('ringing')), 'snooze');
  assert.equal(focusTarget('dismiss', actionButtons('ringing')), 'dismiss');
  assert.equal(focusTarget('cancel', actionButtons('snoozed')), 'cancel');
});

test('focusTarget: Snooze pressed by keyboard leaves Cancel alarm as the remaining action', () => {
  assert.equal(focusTarget('snooze', actionButtons('snoozed')), 'cancel');
  assert.equal(focusTarget('dismiss', actionButtons('snoozed')), 'cancel');
});

test('focusTarget: Dismiss or Cancel with no action left moves focus to the status text', () => {
  assert.equal(focusTarget('dismiss', actionButtons('idle')), 'text');
  assert.equal(focusTarget('cancel', actionButtons('idle')), 'text');
  assert.equal(focusTarget('snooze', actionButtons('idle')), 'text');
});

test('focusTarget: an alarm that starts ringing while Cancel alarm is focused offers Snooze first', () => {
  assert.equal(focusTarget('cancel', actionButtons('ringing')), 'snooze');
});

test('setText writes only when the text changes (an aria-live region is announced on every write)', () => {
  let writes = 0;
  let value = 'Next: Wake, today 06:30';
  const el = { get textContent() { return value; }, set textContent(v) { writes += 1; value = v; } };
  setText(el, 'Next: Wake, today 06:30');
  setText(el, 'Next: Wake, today 06:30');
  assert.equal(writes, 0);
  setText(el, 'No upcoming alarm');
  assert.equal(writes, 1);
  assert.equal(value, 'No upcoming alarm');
  setText(el, '');
  assert.equal(writes, 2);
  setText(el, '');
  assert.equal(writes, 2);
});
