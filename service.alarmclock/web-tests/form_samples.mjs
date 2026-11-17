// Prints JSON for tests/test_web_assets.py: what formToAlarm builds for representative forms, and what the JS validator says.
// Not a test file (run-all.mjs only imports *.test.mjs).
import { newAlarmForm, formToAlarm, validateAlarmForm, alarmForCreate } from '../resources/web/js/alarm_form.js';
import { BOUNDS } from '../resources/web/js/limits.js';

const FIELDS = {
  volume_start: BOUNDS.volume, volume_end: BOUNDS.volume, ramp_seconds: BOUNDS.ramp_seconds,
  snooze_minutes: BOUNDS.snooze_minutes, max_snoozes: BOUNDS.max_snoozes, auto_stop_minutes: BOUNDS.auto_stop_minutes,
};
const sample = (name, form) => ({ name, alarm: alarmForCreate(form), jsErrors: validateAlarmForm(form, '2026-11-14').map((e) => e.field) });

const valid = [];
const invalid = [];
const base = newAlarmForm();
valid.push(sample('default', base));
valid.push(sample('one-shot', { ...base, days: [1, 2], one_shot_date: '2026-12-01' }));
valid.push(sample('weekdays', { ...base, days: ['5', '1', '3', '2', '4'] }));
valid.push(sample('empty label', { ...base, label: '' }));
valid.push(sample('custom sound', { ...base, sound_type: 'custom', sound_id: 'abc123' }));
valid.push(sample('midnight', { ...base, time: '00:00' }));
valid.push(sample('last minute', { ...base, time: '23:59' }));
valid.push(sample('long label', { ...base, label: 'x'.repeat(100) }));
for (const [field, b] of Object.entries(FIELDS)) {
  valid.push(sample(`${field} min`, { ...base, [field]: String(b.min) }));
  valid.push(sample(`${field} max`, { ...base, [field]: String(b.max) }));
  invalid.push(sample(`${field} below min`, { ...base, [field]: String(b.min - 1) }));
  invalid.push(sample(`${field} above max`, { ...base, [field]: String(b.max + 1) }));
}
invalid.push(sample('time 24:00', { ...base, time: '24:00' }));
invalid.push(sample('label too long', { ...base, label: 'x'.repeat(101) }));
invalid.push(sample('no days no date', { ...base, days: [] }));
invalid.push(sample('bad date', { ...base, one_shot_date: '2026-02-30' }));
console.log(JSON.stringify({ valid, invalid, withId: formToAlarm({ ...base, id: 'keep' }).id }));
