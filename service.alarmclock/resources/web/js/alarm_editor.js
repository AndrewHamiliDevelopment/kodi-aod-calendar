// The alarm editor (a view inside the Alarms tab): one private draft form, inline validation, Save / Cancel.
// createEditor({ctx, alarm, sounds, onSaved, onCancel, onGone}) -> {el, bar, isDirty(), requestCancel(), refreshLive(), destroy()}
// `alarm` is the saved alarm to edit, or null for a new one. Every server string goes in with textContent (h()).
import { h } from './dom.js';
import { getJson, sendJson } from './api.js';
import { describeError, isUnauthorized } from './errors.js';
import { BOUNDS, LABEL_MAX } from './limits.js';
import {
  alarmToForm, newAlarmForm, formToAlarm, alarmForCreate, validateAlarmForm, warnAlarmForm, describeDays, normalizeDays,
  todayLocalDate,
} from './alarm_form.js';
import { createTestButton } from './test_button.js';
import { soundOptionLabels, chosenSoundMissing } from './sound_model.js';

const DAY_NAMES = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'];
const DAY_LONG = ['Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday', 'Sunday'];
const PRESETS = [['Every day', [1, 2, 3, 4, 5, 6, 7]], ['Weekdays', [1, 2, 3, 4, 5]], ['Weekends', [6, 7]]];
const MISSING = 'Missing sound (the default plays instead)';
const GONE = 'This alarm no longer exists; it was deleted from another device. Cancel to go back to the list.';
const SOUND_GONE = 'That sound was deleted. Pick another.';

export function createEditor({ ctx, alarm, sounds: initialSounds, onSaved, onCancel, onGone }) {
  let sounds = initialSounds.slice();
  const form = alarm ? alarmToForm(alarm) : newAlarmForm();
  let initial = JSON.stringify(form);
  let saving = false;
  let destroyed = false;
  let formError = '';
  let extraErrors = [];                            // errors found by Save that the form alone cannot know (a deleted sound)
  const touched = new Set();
  const refreshers = [];
  const today = todayLocalDate();
  const id = (name) => `ae-${name}`;
  const editing = Boolean(alarm);

  const dirty = () => JSON.stringify(form) !== initial;

  function edit(field, value) {
    if (saving) return;
    form[field] = value;
    formError = '';
    refresh();
  }

  function touch(field) {
    touched.add(field);
    refresh();
  }

  // --- field helpers ---------------------------------------------------------------------------------------------

  function field(name, label, control, hint) {
    const error = h('p', { class: 'field-error', id: `${id(name)}-error`, role: 'alert', hidden: true });
    const warn = h('p', { class: 'field-warn', id: `${id(name)}-warn`, hidden: true });
    const box = h('div', { class: 'field' }, h('label', { for: id(name) }, label), control, hint ? h('p', { class: 'hint', id: `${id(name)}-hint` }, hint) : null, error, warn);
    refreshers.push((errors, warnings) => {
      const e = errors.find((x) => x.field === name && touched.has(name));
      const w = warnings.find((x) => x.field === name);
      error.hidden = !e;
      error.textContent = e ? e.message : '';
      warn.hidden = Boolean(e) || !w;
      warn.textContent = !e && w ? w.message : '';
      const input = box.querySelector('input, select');
      if (input) {
        if (e) input.setAttribute('aria-invalid', 'true'); else input.removeAttribute('aria-invalid');
        const describedBy = [hint ? `${id(name)}-hint` : '', e ? `${id(name)}-error` : '', !e && w ? `${id(name)}-warn` : ''].filter(Boolean).join(' ');
        if (describedBy) input.setAttribute('aria-describedby', describedBy); else input.removeAttribute('aria-describedby');
      }
    });
    return box;
  }

  function textInput(name, attrs) {
    const input = h('input', { type: 'text', id: id(name), autocomplete: 'off', onInput: (event) => edit(name, event.target.value), onBlur: () => touch(name), ...attrs });
    refreshers.push(() => { if (input.value !== form[name]) input.value = form[name]; });
    return input;
  }

  function numberInput(name, bounds) {
    const input = h('input', {
      type: 'number', id: id(name), inputmode: 'numeric', min: bounds.min, max: bounds.max, step: 1,
      onInput: (event) => edit(name, event.target.value), onBlur: () => touch(name),
    });
    refreshers.push(() => { if (input.value !== String(form[name])) input.value = String(form[name]); });
    return input;
  }

  function rangeInput(name, label) {
    const out = h('output', { class: 'range-out', for: id(name) });
    const input = h('input', { type: 'range', id: id(name), min: BOUNDS.volume.min, max: BOUNDS.volume.max, step: 1, onInput: (event) => edit(name, event.target.value) });
    refreshers.push(() => {
      if (input.value !== String(form[name])) input.value = String(form[name]);
      out.textContent = `${input.value}%`;
    });
    return field(name, label, h('span', { class: 'range-wrap' }, input, out));
  }

  // --- sections ---------------------------------------------------------------------------------------------------

  function timeControl() {
    const input = h('input', { type: 'time', id: id('time'), required: true, step: 60, pattern: '[0-9]{2}:[0-9]{2}', onInput: (event) => edit('time', event.target.value), onBlur: () => touch('time') });
    refreshers.push(() => { if (input.value !== form.time) input.value = form.time; });
    return input;
  }

  function daysSection() {
    const chips = DAY_NAMES.map((name, index) => {
      const day = index + 1;
      const chip = h('button', {
        type: 'button', class: 'chip', 'aria-pressed': 'false', 'aria-label': DAY_LONG[index],
        onClick: () => {
          const set = new Set(normalizeDays(form.days));
          if (set.has(day)) set.delete(day); else set.add(day);
          touched.add('days');
          edit('days', [...set].sort((a, b) => a - b));
        },
      }, name);
      refreshers.push(() => {
        chip.setAttribute('aria-pressed', normalizeDays(form.days).includes(day) && !form.one_shot_date ? 'true' : 'false');
        chip.disabled = saving || Boolean(form.one_shot_date);
      });
      return chip;
    });
    const presets = PRESETS.map(([label, days]) => {
      const button = h('button', { type: 'button', class: 'btn btn-small', onClick: () => { touched.add('days'); edit('days', [...days]); } }, label);
      refreshers.push(() => { button.disabled = saving || Boolean(form.one_shot_date); });
      return button;
    });
    const summary = h('p', { class: 'hint', 'aria-live': 'polite' });
    const error = h('p', { class: 'field-error', id: id('days-error'), role: 'alert', hidden: true });
    refreshers.push((errors) => {
      summary.textContent = form.one_shot_date ? 'Once' : describeDays(form.days);
      const e = errors.find((x) => x.field === 'days' && touched.has('days'));
      error.hidden = !e;
      error.textContent = e ? e.message : '';
    });
    return h('fieldset', { class: 'panel' }, h('legend', {}, 'Repeat on'),
      h('div', { class: 'chips', role: 'group', 'aria-label': 'Days of the week' }, ...chips),
      h('div', { class: 'presets' }, ...presets), summary, error);
  }

  function dateSection() {
    const input = h('input', { type: 'date', id: id('one_shot_date'), min: today, onInput: (event) => edit('one_shot_date', event.target.value), onBlur: () => touch('one_shot_date') });
    const clearBtn = h('button', { type: 'button', class: 'btn btn-small', onClick: () => edit('one_shot_date', '') }, 'Clear date');
    refreshers.push(() => {
      if (input.value !== form.one_shot_date) input.value = form.one_shot_date;
      clearBtn.hidden = !form.one_shot_date;
      clearBtn.disabled = saving;
    });
    return field('one_shot_date', 'Or ring once on a date', h('span', { class: 'date-row' }, input, clearBtn),
      'Leave empty to repeat on the days above. A one-time alarm turns itself off after it rings.');
  }

  function soundSection() {
    const select = h('select', { id: id('sound'), onChange: (event) => {
      if (saving) return;
      const value = event.target.value;
      form.sound_type = value === 'default' ? 'default' : 'custom';
      form.sound_id = value === 'default' ? '' : value;
      formError = '';
      extraErrors = [];
      refresh();
    } });
    const audio = h('audio', { controls: true, preload: 'none', class: 'audio' });
    let shown = null;
    refreshers.push(() => {
      const value = form.sound_type === 'custom' ? form.sound_id : 'default';
      const known = sounds.some((s) => s.id === value);
      const wanted = soundOptionLabels(sounds);
      if (!known) wanted.push([value, MISSING]);
      if (select.options.length !== wanted.length || [...select.options].some((o, i) => o.value !== wanted[i][0] || o.textContent !== wanted[i][1])) {
        select.replaceChildren(...wanted.map(([v, t]) => h('option', { value: v }, t)));
      }
      if (select.value !== value) select.value = value;
      if (shown !== value) {
        shown = value;
        audio.pause();
        if (known) {
          audio.setAttribute('src', `/api/sounds/${encodeURIComponent(value)}/file`);
          audio.hidden = false;
          audio.load();
        } else {
          audio.removeAttribute('src');
          audio.hidden = true;
        }
      }
    });
    return field('sound', 'Sound', h('div', {}, select, audio), 'Upload more sounds on the Sounds tab.');
  }

  function volumeSection() {
    return h('fieldset', { class: 'panel' }, h('legend', {}, 'Volume'),
      h('p', { class: 'hint' }, 'The alarm starts quietly and gets louder over the ramp time.'),
      rangeInput('volume_start', 'Starting volume'),
      rangeInput('volume_end', 'Final volume'),
      field('ramp_seconds', 'Ramp time (seconds)', numberInput('ramp_seconds', BOUNDS.ramp_seconds),
        `0 to ${BOUNDS.ramp_seconds.max}. With 0 the alarm plays at the final volume straight away.`));
  }

  function limitsSection() {
    return h('fieldset', { class: 'panel' }, h('legend', {}, 'Snooze and stop'),
      field('snooze_minutes', 'Snooze length (minutes)', numberInput('snooze_minutes', BOUNDS.snooze_minutes), `${BOUNDS.snooze_minutes.min} to ${BOUNDS.snooze_minutes.max}.`),
      field('max_snoozes', 'Number of snoozes allowed', numberInput('max_snoozes', BOUNDS.max_snoozes), `${BOUNDS.max_snoozes.min} to ${BOUNDS.max_snoozes.max}. 0 turns snooze off.`),
      field('auto_stop_minutes', 'Stop by itself after (minutes)', numberInput('auto_stop_minutes', BOUNDS.auto_stop_minutes), `${BOUNDS.auto_stop_minutes.min} to ${BOUNDS.auto_stop_minutes.max}. The alarm stops if nobody dismisses it.`));
  }

  function enabledSwitch() {
    const input = h('input', { type: 'checkbox', role: 'switch', id: id('enabled'), onChange: (event) => edit('enabled', event.target.checked) });
    refreshers.push(() => { input.checked = form.enabled; });
    return h('div', { class: 'field field-check' }, h('label', { class: 'check', for: id('enabled') }, input, h('span', {}, 'Alarm is on')));
  }

  // --- assembly --------------------------------------------------------------------------------------------------

  const formErrorEl = h('p', { class: 'notice notice-error', role: 'alert', hidden: true });
  const lock = h('fieldset', { class: 'lock' });
  const title = h('h2', { class: 'editor-title', tabindex: '-1' }, editing ? `Edit alarm: ${alarm.label || 'Alarm'}` : 'New alarm');
  const testButton = createTestButton({ ctx, getAlarmId: () => (editing ? alarm.id : ''), onGone: () => { formError = GONE; refresh(); if (onGone) onGone({ keepEditor: true }); } });
  const stateText = h('span', { class: 'bar-state', role: 'status' });
  const cancelBtn = h('button', { type: 'button', class: 'btn', onClick: () => requestCancel() }, 'Cancel');
  const saveBtn = h('button', { type: 'submit', class: 'btn btn-primary', form: 'alarm-form' }, editing ? 'Save changes' : 'Add alarm');
  const bar = h('div', { class: 'action-bar' }, stateText, h('span', { class: 'bar-buttons' }, cancelBtn, saveBtn));

  lock.append(
    field('time', 'Time', timeControl()), daysSection(), dateSection(),
    field('label', 'Name', textInput('label', { maxlength: LABEL_MAX, placeholder: 'Alarm' }), `Optional, up to ${LABEL_MAX} characters.`),
    soundSection(), volumeSection(), limitsSection(), enabledSwitch());

  const el = h('div', { class: 'editor' }, title, formErrorEl,
    h('form', { id: 'alarm-form', class: 'alarm-form', novalidate: true, onSubmit: (event) => { event.preventDefault(); save(); } }, lock),
    editing ? h('div', { class: 'editor-test' }, testButton.el, h('p', { class: 'hint' }, 'Rings the saved version of this alarm on the TV now.')) : null);

  function refresh() {
    if (destroyed) return;
    const errors = validateAlarmForm(form, today).concat(extraErrors);
    const warnings = warnAlarmForm(form, today);
    for (const run of refreshers) run(errors, warnings);
    formErrorEl.hidden = !formError;
    formErrorEl.textContent = formError;
    const changed = dirty();
    stateText.textContent = changed ? 'Unsaved changes' : editing ? 'No unsaved changes' : 'Not saved yet';
    stateText.classList.toggle('is-dirty', changed);
    saveBtn.disabled = saving || (editing && !changed);
    cancelBtn.disabled = saving;
    testButton.update();
  }

  function focusFirstInvalid(errors) {
    const first = errors[0];
    if (!first) return;
    const target = first.field === 'days' ? el.querySelector('.chip') : el.querySelector(`#${id(first.field)}`);
    if (target && typeof target.focus === 'function') target.focus();
  }

  async function save() {
    if (saving) return;
    const errors = validateAlarmForm(form, today);
    if (errors.length) {
      for (const e of errors) touched.add(e.field);
      formError = `Fix ${errors.length === 1 ? 'the problem' : 'the problems'} marked below, then save again.`;
      refresh();
      focusFirstInvalid(errors);
      return;
    }
    saving = true;
    lock.disabled = true;
    formError = '';
    refresh();
    try {
      if (form.sound_type === 'custom') {
        // the picker may be stale: a sound deleted meanwhile would silently fall back to the default
        let fresh = null;
        try {
          fresh = await getJson('/api/sounds');
        } catch (err) {
          if (isUnauthorized(err)) return;
        }
        if (destroyed) return;
        if (Array.isArray(fresh) && chosenSoundMissing(form, fresh)) {
          sounds = fresh;
          extraErrors = [{ field: 'sound', message: SOUND_GONE }];
          touched.add('sound');
          formError = 'Fix the problem marked below, then save again.';
          queueMicrotask(() => { const pick = el.querySelector('#ae-sound'); if (pick) pick.focus(); });
          return;
        }
      }
      const body = editing ? formToAlarm(form) : alarmForCreate(form);
      const saved = editing
        ? await sendJson('PUT', `/api/alarms/${encodeURIComponent(alarm.id)}`, body)
        : await sendJson('POST', '/api/alarms', body);
      if (destroyed) return;
      initial = JSON.stringify(form);
      ctx.toast(editing ? 'Alarm saved.' : 'Alarm added.', 'ok');
      onSaved(saved);
    } catch (err) {
      if (isUnauthorized(err) || destroyed) return;
      formError = err && err.status === 404 ? GONE : describeError(err);
      if (err && err.status === 404 && onGone) onGone({ keepEditor: true });
    } finally {
      saving = false;
      lock.disabled = false;
      if (!destroyed) refresh();
    }
  }

  async function requestCancel() {
    if (saving) return;
    if (dirty()) {
      const leave = await ctx.confirm({ title: 'Unsaved changes', message: 'You have changes to this alarm that are not saved. Leave without saving them?', confirmLabel: 'Leave and discard', cancelLabel: 'Keep editing' });
      if (!leave || destroyed) return;
    }
    onCancel();
  }

  refresh();
  return {
    el,
    bar,
    isDirty: dirty,
    requestCancel,
    refreshLive: () => testButton.update(),
    focus: () => title.focus(),
    destroy() {
      destroyed = true;
      testButton.destroy();
      const audio = el.querySelector('audio');
      if (audio) {
        audio.pause();
        audio.removeAttribute('src');
        audio.load();
      }
    },
  };
}
