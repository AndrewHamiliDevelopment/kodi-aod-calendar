// Pure model of the alarm editor: form <-> alarm conversion, validation, day text and the Test-on-TV rules.
// No DOM and no network. Times are plain "HH:MM" strings and dates plain "YYYY-MM-DD" strings, never Date objects
// converted through UTC; the naive local ISO text of the server is parsed by hand (preview.js, status.js).
import { BOUNDS, DEFAULT_ALARM, LABEL_MAX } from './limits.js';
import { parseNaiveIso, WEEKDAY_SHORT, MONTH_SHORT } from './preview.js';
import { formatFireAt } from './status.js';

const pad2 = (n) => String(n).padStart(2, '0');
const ALL_DAYS = [1, 2, 3, 4, 5, 6, 7];

/** A sorted, de-duplicated list of the valid ISO weekday numbers (1 = Monday .. 7 = Sunday) found in `days`. */
export function normalizeDays(days) {
  if (!Array.isArray(days)) return [];
  const seen = new Set();
  for (const value of days) {
    const n = typeof value === 'string' && /^\d+$/.test(value.trim()) ? Number(value) : value;
    if (Number.isInteger(n) && n >= 1 && n <= 7) seen.add(n);
  }
  return [...seen].sort((a, b) => a - b);
}

/** "Every day", "Weekdays", "Weekends", "Mon, Wed", or "Once" for no day at all. */
export function describeDays(days) {
  const list = normalizeDays(days);
  const key = list.join('');
  if (key === '1234567') return 'Every day';
  if (key === '12345') return 'Weekdays';
  if (key === '67') return 'Weekends';
  if (list.length === 0) return 'Once';
  return list.map((d) => WEEKDAY_SHORT[d - 1]).join(', ');
}

function dateParts(text) {
  const m = typeof text === 'string' ? /^(\d{4})-(\d{2})-(\d{2})$/.exec(text) : null;
  if (!m) return null;
  const [year, month, day] = m.slice(1).map(Number);
  const check = new Date(Date.UTC(2000, month - 1, day));      // the year is set below, so 29 Feb is judged for the real year
  check.setUTCFullYear(year);
  if (check.getUTCFullYear() !== year || check.getUTCMonth() !== month - 1 || check.getUTCDate() !== day) return null;
  return { year, month, day, weekday: (check.getUTCDay() + 6) % 7 };
}

/** "Sat 14 Nov 2026" from "2026-11-14"; "" when it is not a real date. */
export function formatDateText(text) {
  const p = dateParts(text);
  return p ? `${WEEKDAY_SHORT[p.weekday]} ${p.day} ${MONTH_SHORT[p.month - 1]} ${p.year}` : '';
}

/** Today as YYYY-MM-DD from the browser's local date parts (never toISOString, which is UTC). */
export function todayLocalDate(now = new Date()) {
  return `${String(now.getFullYear()).padStart(4, '0')}-${pad2(now.getMonth() + 1)}-${pad2(now.getDate())}`;
}

/** "Weekdays", or "Once, Sat 14 Nov 2026" for a one-shot alarm. */
export function describeWhen(alarm) {
  if (alarm && alarm.one_shot_date) {
    const text = formatDateText(alarm.one_shot_date);
    return text ? `Once, ${text}` : 'Once';
  }
  return describeDays(alarm ? alarm.days : []);
}

// --- form <-> alarm ----------------------------------------------------------------------------------------------

/** A whole number from a number or from text of digits; NaN for anything else (so validation can refuse it). */
function toInt(value) {
  if (typeof value === 'number') return Number.isInteger(value) ? value : NaN;
  if (typeof value === 'string' && /^-?\d+$/.test(value.trim())) return Number(value.trim());
  return NaN;
}

/** The editor's flat form object for an alarm (all text-friendly values). */
export function alarmToForm(alarm) {
  const sound = alarm.sound && alarm.sound.type === 'custom' ? alarm.sound : { type: 'default' };
  const volume = alarm.volume || {};
  return {
    id: alarm.id || '',
    label: alarm.label ?? '',
    enabled: alarm.enabled !== false,
    time: alarm.time ?? '',
    days: normalizeDays(alarm.days),
    one_shot_date: alarm.one_shot_date || '',
    sound_type: sound.type,
    sound_id: sound.type === 'custom' ? String(sound.id ?? '') : '',
    volume_start: String(volume.start ?? ''),
    volume_end: String(volume.end ?? ''),
    ramp_seconds: String(volume.ramp_seconds ?? ''),
    snooze_minutes: String(alarm.snooze_minutes ?? ''),
    max_snoozes: String(alarm.max_snoozes ?? ''),
    auto_stop_minutes: String(alarm.auto_stop_minutes ?? ''),
  };
}

/** A fresh form for "Add alarm" (the defaults of config.new_alarm, without an id). */
export function newAlarmForm() {
  return alarmToForm({ ...DEFAULT_ALARM, days: [...DEFAULT_ALARM.days], id: '' });
}

/**
 * The alarm object for the API. The id is included only when the form has one (editing). A one-shot date empties the
 * days (the server wants a date OR days). Numbers are coerced; a value that is not a whole number becomes NaN.
 */
export function formToAlarm(form) {
  const oneShot = typeof form.one_shot_date === 'string' && form.one_shot_date.trim() ? form.one_shot_date.trim() : null;
  const custom = form.sound_type === 'custom' && form.sound_id;
  const alarm = {
    label: String(form.label ?? ''),
    enabled: form.enabled !== false,
    time: String(form.time ?? ''),
    days: oneShot ? [] : normalizeDays(form.days),
    one_shot_date: oneShot,
    sound: custom ? { type: 'custom', id: String(form.sound_id) } : { type: 'default' },
    volume: { start: toInt(form.volume_start), end: toInt(form.volume_end), ramp_seconds: toInt(form.ramp_seconds) },
    snooze_minutes: toInt(form.snooze_minutes),
    max_snoozes: toInt(form.max_snoozes),
    auto_stop_minutes: toInt(form.auto_stop_minutes),
  };
  if (typeof form.id === 'string' && form.id) alarm.id = form.id;
  return alarm;
}

/** The body of POST /api/alarms: the server generates the id and refuses one from the client. */
export function alarmForCreate(form) {
  const alarm = formToAlarm(form);
  delete alarm.id;
  return alarm;
}

// --- validation ---------------------------------------------------------------------------------------------------

const range = (b) => `between ${b.min} and ${b.max}`;

function checkNumber(errors, form, field, bounds, label) {
  const n = toInt(form[field]);
  if (Number.isNaN(n)) errors.push({ field, message: `${label} must be a whole number ${range(bounds)}.` });
  else if (n < bounds.min || n > bounds.max) errors.push({ field, message: `${label} must be ${range(bounds)}.` });
}

/** Errors that block Save: a list of {field, message} (empty when the form is fine). */
export function validateAlarmForm(form) {
  const errors = [];
  const time = /^(\d{2}):(\d{2})$/.exec(String(form.time ?? ''));
  if (!time || Number(time[1]) > 23 || Number(time[2]) > 59) errors.push({ field: 'time', message: 'Enter the time as HH:MM, for example 07:00.' });
  if (String(form.label ?? '').length > LABEL_MAX) errors.push({ field: 'label', message: `The name can be at most ${LABEL_MAX} characters.` });
  const date = typeof form.one_shot_date === 'string' ? form.one_shot_date.trim() : '';
  if (date) {
    if (!dateParts(date)) errors.push({ field: 'one_shot_date', message: 'Choose a real date.' });
  } else if (normalizeDays(form.days).length === 0) {
    errors.push({ field: 'days', message: 'Choose at least one day, or pick a date for a one-time alarm.' });
  }
  checkNumber(errors, form, 'volume_start', BOUNDS.volume, 'Starting volume');
  checkNumber(errors, form, 'volume_end', BOUNDS.volume, 'Final volume');
  checkNumber(errors, form, 'ramp_seconds', BOUNDS.ramp_seconds, 'Ramp time');
  checkNumber(errors, form, 'snooze_minutes', BOUNDS.snooze_minutes, 'Snooze length');
  checkNumber(errors, form, 'max_snoozes', BOUNDS.max_snoozes, 'Number of snoozes');
  checkNumber(errors, form, 'auto_stop_minutes', BOUNDS.auto_stop_minutes, 'Auto-stop');
  return errors;
}

/** Things worth a second look that the server accepts: shown next to the field, they do not block Save. */
export function warnAlarmForm(form, today) {
  const warnings = [];
  const start = toInt(form.volume_start);
  const end = toInt(form.volume_end);
  if (start > end) warnings.push({ field: 'volume_end', message: 'The volume starts louder than it ends, so the alarm gets quieter. Is that what you want?' });
  const date = typeof form.one_shot_date === 'string' ? form.one_shot_date.trim() : '';
  if (date && dateParts(date) && typeof today === 'string' && date < today) {
    warnings.push({ field: 'one_shot_date', message: 'That date has already passed, so this alarm will not ring.' });
  }
  return warnings;
}

// --- Test on TV -------------------------------------------------------------------------------------------------------

/** Per the plan: true only when the latest state says something is playing. */
export function needsTestConfirm(state) {
  return Boolean(state) && state.playing === true;
}

/**
 * What the UI asks: also true when the player could not be read (`playing: null`) or no state has arrived yet, because
 * a test alarm stops whatever is playing and an unknown state must not be treated as "nothing playing".
 */
export function testConfirmNeeded(state) {
  if (!state) return true;
  return state.playing === true || state.playing === null;
}

/** {ok, reason}: a test cannot start while an alarm rings or is snoozed (the engine answers 409 then). */
export function testAvailability(state) {
  const mode = state && state.ringing ? state.ringing.state : 'idle';
  if (mode === 'ringing') return { ok: false, reason: 'An alarm is ringing right now. Dismiss it first.' };
  if (mode === 'snoozed') return { ok: false, reason: 'An alarm is snoozed. Dismiss it first.' };
  return { ok: true, reason: '' };
}

/** The accessible name of a row's switch. State-neutral on purpose: role=switch and `checked` already say on or off. */
export function switchName(alarm) {
  const label = alarm && typeof alarm.label === 'string' ? alarm.label : '';
  return `Alarm${label ? ` ${label}` : ''} at ${alarm ? alarm.time : ''}`;
}

// --- list text ----------------------------------------------------------------------------------------------------------

/**
 * Next-fire text for a row, using only what the server said (the browser's clock may differ from the device's, so it
 * never works out a time itself): "Off", "Ringing now", "Snoozed until 06:39", "Next: tomorrow 06:30" or "".
 */
export function nextFireLabel(alarm, state, now) {
  if (!alarm || !state) return alarm && alarm.enabled === false ? 'Off' : '';
  const ring = state.ringing && typeof state.ringing === 'object' ? state.ringing : null;
  if (ring && ring.alarm_id === alarm.id) {
    if (ring.state === 'ringing') return 'Ringing now';
    if (ring.state === 'snoozed') {
      const until = parseNaiveIso(ring.next_fire);
      return until ? `Snoozed until ${pad2(until.hour)}:${pad2(until.minute)}` : 'Snoozed';
    }
  }
  if (alarm.enabled === false) return 'Off';
  const next = state.next_alarm;
  if (next && next.id === alarm.id) {
    const when = formatFireAt(next.fire_at, now);
    return when ? `Next: ${when}` : '';
  }
  return '';
}

export { ALL_DAYS };
