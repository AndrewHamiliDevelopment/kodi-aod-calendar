import test from 'node:test';
import assert from 'node:assert/strict';
import {
  formToAlarm, alarmToForm, newAlarmForm, alarmForCreate, describeDays, describeWhen, formatDateText, todayLocalDate,
  needsTestConfirm, testConfirmNeeded, testAvailability, validateAlarmForm, warnAlarmForm, nextFireLabel, switchName,
} from '../resources/web/js/alarm_form.js';
import { BOUNDS, DEFAULT_ALARM, LABEL_MAX } from '../resources/web/js/limits.js';

const full = () => ({
  id: 'x', label: 'L', enabled: true, time: '06:30', days: [1, 2], one_shot_date: null, sound: { type: 'default' },
  volume: { start: 20, end: 80, ramp_seconds: 60 }, snooze_minutes: 9, max_snoozes: 3, auto_stop_minutes: 30,
});
const base = alarmToForm(full());

test('describeDays', () => {
  assert.equal(describeDays([1, 2, 3, 4, 5, 6, 7]), 'Every day');
  assert.equal(describeDays([1, 2, 3, 4, 5]), 'Weekdays');
  assert.equal(describeDays([6, 7]), 'Weekends');
  assert.equal(describeDays([1, 3]), 'Mon, Wed');
  assert.equal(describeDays([]), 'Once');
});

test('describeDays edge cases: unsorted, duplicates, out of range, single day, six days', () => {
  assert.equal(describeDays([5, 4, 3, 2, 1]), 'Weekdays');
  assert.equal(describeDays([7, 6]), 'Weekends');
  assert.equal(describeDays([3, 1, 3, 1]), 'Mon, Wed');
  assert.equal(describeDays([1, 1, 2, 2, 3, 3, 4, 4, 5, 5, 6, 6, 7, 7]), 'Every day');
  assert.equal(describeDays([0, 8, 2, -1, 99]), 'Tue');
  assert.equal(describeDays([0, 8]), 'Once');
  assert.equal(describeDays([4]), 'Thu');
  assert.equal(describeDays([1, 2, 3, 4, 5, 6]), 'Mon, Tue, Wed, Thu, Fri, Sat');
  assert.equal(describeDays([2, 3, 4, 5, 6, 7]), 'Tue, Wed, Thu, Fri, Sat, Sun');
  assert.equal(describeDays([1, 2, 3, 4, 5, 7]), 'Mon, Tue, Wed, Thu, Fri, Sun');
  assert.equal(describeDays(['1', '3']), 'Mon, Wed');
  assert.equal(describeDays(null), 'Once');
  assert.equal(describeDays(undefined), 'Once');
  assert.equal(describeDays([1.5, 'x', null]), 'Once');
});

test('form round trip', () => {
  assert.deepEqual(formToAlarm(alarmToForm(full())), full());
});

test('form round trip keeps a custom sound, a one-shot date and an empty label', () => {
  const a = { ...full(), days: [], one_shot_date: '2026-11-14', sound: { type: 'custom', id: 'abc123' }, label: '' };
  assert.deepEqual(formToAlarm(alarmToForm(a)), a);
  const off = { ...full(), enabled: false };
  assert.deepEqual(formToAlarm(alarmToForm(off)), off);
});

test('form coerces numeric inputs and sorts days', () => {
  assert.deepEqual(formToAlarm({ ...base, days: ['3', '1'], snooze_minutes: '9' }).days, [1, 3]);
  assert.strictEqual(formToAlarm({ ...base, snooze_minutes: '9' }).snooze_minutes, 9);
});

test('every numeric field is coerced from text', () => {
  const a = formToAlarm({
    ...base, volume_start: '10', volume_end: '90', ramp_seconds: '120', snooze_minutes: ' 5 ', max_snoozes: '0', auto_stop_minutes: '45',
  });
  assert.deepEqual(a.volume, { start: 10, end: 90, ramp_seconds: 120 });
  assert.strictEqual(a.snooze_minutes, 5);
  assert.strictEqual(a.max_snoozes, 0);
  assert.strictEqual(a.auto_stop_minutes, 45);
  for (const value of [a.volume.start, a.volume.end, a.volume.ramp_seconds]) assert.equal(typeof value, 'number');
});

test('text that is not a whole number becomes NaN (validateAlarmForm rejects it)', () => {
  for (const bad of ['', 'abc', '9.5', '1e2', '--3']) assert.ok(Number.isNaN(formToAlarm({ ...base, snooze_minutes: bad }).snooze_minutes), bad);
});

test('one-shot form clears days', () => {
  assert.deepEqual(formToAlarm({ ...base, one_shot_date: '2026-11-14' }).days, []);
});

test('one-shot keeps the plain date string', () => {
  const a = formToAlarm({ ...base, days: [1, 2], one_shot_date: '2026-11-14' });
  assert.equal(a.one_shot_date, '2026-11-14');
  assert.deepEqual(a.days, []);
  assert.equal(formToAlarm({ ...base, one_shot_date: '' }).one_shot_date, null);
});

test('the id is kept when editing and stripped for a create', () => {
  assert.equal(formToAlarm(base).id, 'x');
  assert.ok(!('id' in formToAlarm({ ...base, id: '' })));
  assert.ok(!('id' in formToAlarm({ ...base, id: undefined })));
  assert.ok(!('id' in alarmForCreate(base)));
  assert.equal(alarmForCreate(base).label, 'L');
});

test('formToAlarm sends exactly the fields the API knows', () => {
  assert.deepEqual(Object.keys(formToAlarm(base)).sort(),
    ['auto_stop_minutes', 'days', 'enabled', 'id', 'label', 'max_snoozes', 'one_shot_date', 'snooze_minutes', 'sound', 'time', 'volume'].sort());
  assert.deepEqual(Object.keys(formToAlarm(base).volume).sort(), ['end', 'ramp_seconds', 'start']);
});

test('sound: default has no id, custom needs one', () => {
  assert.deepEqual(formToAlarm({ ...base, sound_type: 'default', sound_id: 'zzz' }).sound, { type: 'default' });
  assert.deepEqual(formToAlarm({ ...base, sound_type: 'custom', sound_id: 'zzz' }).sound, { type: 'custom', id: 'zzz' });
});

test('newAlarmForm mirrors the server defaults and a create body has no id', () => {
  const form = newAlarmForm();
  assert.ok(!form.id);
  const a = alarmForCreate(form);
  assert.deepEqual(a, { ...DEFAULT_ALARM, sound: { type: 'default' } });
  assert.notEqual(newAlarmForm().days, newAlarmForm().days);
});

// --- validation ---------------------------------------------------------------------------------------------

const fields = (form, today = '2026-11-14') => validateAlarmForm(form, today).map((e) => e.field);

test('a valid form has no errors', () => {
  assert.deepEqual(validateAlarmForm(base, '2026-11-14'), []);
  assert.deepEqual(validateAlarmForm(newAlarmForm(), '2026-11-14'), []);
});

test('numbers outside the server bounds are rejected with a message naming the limit', () => {
  const cases = [
    ['snooze_minutes', 0], ['snooze_minutes', BOUNDS.snooze_minutes.max + 1], ['max_snoozes', -1], ['max_snoozes', BOUNDS.max_snoozes.max + 1],
    ['auto_stop_minutes', 0], ['auto_stop_minutes', BOUNDS.auto_stop_minutes.max + 1], ['ramp_seconds', -1], ['ramp_seconds', BOUNDS.ramp_seconds.max + 1],
    ['volume_start', -1], ['volume_start', 101], ['volume_end', -1], ['volume_end', 101],
  ];
  for (const [field, value] of cases) {
    const errors = validateAlarmForm({ ...base, [field]: String(value) }, '2026-11-14');
    assert.deepEqual(errors.map((e) => e.field), [field], `${field}=${value}`);
    assert.match(errors[0].message, /between \d+ and \d+/);
  }
  for (const [field, value] of [['snooze_minutes', BOUNDS.snooze_minutes.max], ['max_snoozes', 0], ['auto_stop_minutes', 1], ['ramp_seconds', 0], ['volume_start', 100], ['volume_end', 0]]) {
    assert.deepEqual(fields({ ...base, [field]: String(value) }), [], `${field}=${value}`);
  }
});

test('empty and fractional numbers are rejected', () => {
  assert.deepEqual(fields({ ...base, snooze_minutes: '' }), ['snooze_minutes']);
  assert.deepEqual(fields({ ...base, auto_stop_minutes: '2.5' }), ['auto_stop_minutes']);
  assert.match(validateAlarmForm({ ...base, max_snoozes: 'x' }, '2026-11-14')[0].message, /whole number/);
});

test('time must be HH:MM', () => {
  for (const bad of ['', '6:30', '24:00', '12:60', 'ab:cd', '12:30:00']) assert.deepEqual(fields({ ...base, time: bad }), ['time'], bad);
  for (const good of ['00:00', '23:59', '07:05']) assert.deepEqual(fields({ ...base, time: good }), [], good);
});

test('days: at least one, or a date', () => {
  assert.deepEqual(fields({ ...base, days: [] }), ['days']);
  assert.deepEqual(fields({ ...base, days: [], one_shot_date: '2026-11-20' }), []);
  assert.deepEqual(fields({ ...base, days: [], one_shot_date: 'tomorrow' }), ['one_shot_date']);
  assert.deepEqual(fields({ ...base, days: [], one_shot_date: '2026-02-30' }), ['one_shot_date']);
});

test('label length is limited to the server maximum', () => {
  assert.deepEqual(fields({ ...base, label: 'x'.repeat(LABEL_MAX) }), []);
  assert.deepEqual(fields({ ...base, label: 'x'.repeat(LABEL_MAX + 1) }), ['label']);
});

test('start above end is a warning, not an error', () => {
  const form = { ...base, volume_start: '90', volume_end: '30' };
  assert.deepEqual(validateAlarmForm(form, '2026-11-14'), []);
  const warnings = warnAlarmForm(form, '2026-11-14');
  assert.deepEqual(warnings.map((w) => w.field), ['volume_end']);
  assert.deepEqual(warnAlarmForm(base, '2026-11-14'), []);
});

test('a one-shot date in the past is a warning', () => {
  const form = { ...base, days: [], one_shot_date: '2026-11-13' };
  assert.deepEqual(validateAlarmForm(form, '2026-11-14'), []);
  assert.deepEqual(warnAlarmForm(form, '2026-11-14').map((w) => w.field), ['one_shot_date']);
  assert.deepEqual(warnAlarmForm({ ...form, one_shot_date: '2026-11-14' }, '2026-11-14'), []);
});

// --- dates ----------------------------------------------------------------------------------------------------

test('todayLocalDate uses the local date parts, never toISOString', () => {
  assert.equal(todayLocalDate(new Date(2026, 0, 5, 23, 59, 59)), '2026-01-05');
  assert.equal(todayLocalDate(new Date(2026, 11, 31, 0, 0, 1)), '2026-12-31');
});

test('formatDateText parses YYYY-MM-DD by hand', () => {
  assert.equal(formatDateText('2026-11-14'), 'Sat 14 Nov 2026');
  assert.equal(formatDateText('2026-01-01'), 'Thu 1 Jan 2026');
  assert.equal(formatDateText('2026-02-30'), '');
  assert.equal(formatDateText('x'), '');
  assert.equal(formatDateText(null), '');
});

test('describeWhen: days text, or Once with the date', () => {
  assert.equal(describeWhen({ days: [1, 2, 3, 4, 5], one_shot_date: null }), 'Weekdays');
  assert.equal(describeWhen({ days: [], one_shot_date: '2026-11-14' }), 'Once, Sat 14 Nov 2026');
  assert.equal(describeWhen({ days: [], one_shot_date: null }), 'Once');
});

// --- Test on TV --------------------------------------------------------------------------------------------------

test('test-on-TV confirms only while something is playing', () => {
  assert.equal(needsTestConfirm({ playing: true }), true);
  assert.equal(needsTestConfirm({ playing: false }), false);
  assert.equal(needsTestConfirm({}), false);
});

test('needsTestConfirm is strict: an unknown player state is not true', () => {
  assert.equal(needsTestConfirm({ playing: null }), false);
  assert.equal(needsTestConfirm(null), false);
  assert.equal(needsTestConfirm(undefined), false);
  assert.equal(needsTestConfirm({ playing: 'yes' }), false);
});

test('testConfirmNeeded also asks when the player state is unknown or the state is missing', () => {
  assert.equal(testConfirmNeeded({ playing: true }), true);
  assert.equal(testConfirmNeeded({ playing: null }), true);
  assert.equal(testConfirmNeeded(null), true);
  assert.equal(testConfirmNeeded(undefined), true);
  assert.equal(testConfirmNeeded({ playing: false }), false);
  assert.equal(testConfirmNeeded({}), false);
});

test('testAvailability blocks while an alarm rings or is snoozed', () => {
  assert.deepEqual(testAvailability(null), { ok: true, reason: '' });
  assert.deepEqual(testAvailability({ ringing: { state: 'idle' } }), { ok: true, reason: '' });
  const ringing = testAvailability({ ringing: { state: 'ringing', alarm_id: 'a' } });
  assert.equal(ringing.ok, false);
  assert.match(ringing.reason, /ringing/i);
  const snoozed = testAvailability({ ringing: { state: 'snoozed', alarm_id: 'a' } });
  assert.equal(snoozed.ok, false);
  assert.match(snoozed.reason, /snoozed/i);
});

// --- list text -----------------------------------------------------------------------------------------------------

const NOW = new Date(2026, 10, 16, 5, 0, 0);

test('nextFireLabel only claims what the server told us', () => {
  const alarm = { id: 'a', enabled: true };
  const state = { next_alarm: { id: 'a', fire_at: '2026-11-16T06:30:00' }, ringing: { state: 'idle' } };
  assert.equal(nextFireLabel(alarm, state, NOW), 'Next: today 06:30');
  assert.equal(nextFireLabel({ id: 'b', enabled: true }, state, NOW), '');
  assert.equal(nextFireLabel({ id: 'a', enabled: false }, state, NOW), 'Off');
  assert.equal(nextFireLabel(alarm, null, NOW), '');
  assert.equal(nextFireLabel(alarm, { next_alarm: { id: 'a', fire_at: 'garbage' } }, NOW), '');
  assert.equal(nextFireLabel(alarm, { ringing: { state: 'ringing', alarm_id: 'a' } }, NOW), 'Ringing now');
  assert.equal(nextFireLabel(alarm, { ringing: { state: 'snoozed', alarm_id: 'a', next_fire: '2026-11-16T05:09:00' } }, NOW), 'Snoozed until 05:09');
});

test('switchName is state neutral: role=switch and checked carry the state', () => {
  assert.equal(switchName({ label: 'Wake', time: '06:30' }), 'Alarm Wake at 06:30');
  assert.equal(switchName({ label: '', time: '06:30' }), 'Alarm at 06:30');
  assert.equal(switchName({ time: '06:30' }), 'Alarm at 06:30');
  for (const enabled of [true, false]) assert.ok(!/\bis (on|off)\b/i.test(switchName({ label: 'x', time: '06:30', enabled })));
  assert.equal(switchName({ label: '<img src=x>', time: '06:30' }), 'Alarm <img src=x> at 06:30');
});
