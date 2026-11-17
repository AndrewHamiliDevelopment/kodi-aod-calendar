// The Playback tab: the five playback options of the config with an explicit Save (draft, dirty tracking, saved note).
//
// Tab contract (see tabs.js): mount(container, ctx), unmount(), canLeave(). GET/PUT /api/playback; the PUT body holds
// exactly the five known keys. A 422 shows the server message and keeps the draft.
import { h, clear } from './dom.js';
import { getJson, sendJson } from './api.js';
import { describeError, isUnauthorized } from './errors.js';
import { BOUNDS } from './limits.js';
import { cloneJson, isDirty } from './display_model.js';
import { OPTIONS, readPlayback, toBody, validatePlayback } from './playback_model.js';

let current = null;

export async function mount(container, ctx) {
  unmount();
  current = createPlayback(container, ctx);
  await current.load();
}

export function unmount() {
  if (current) current.destroy();
  current = null;
}

export async function canLeave() {
  return current ? current.canLeave() : true;
}

function createPlayback(container, ctx) {
  let saved = null;
  let draft = null;
  let saving = false;
  let destroyed = false;
  let touched = false;
  let formError = '';
  let savedNote = false;
  const refreshers = [];

  const dirty = () => Boolean(saved && draft) && isDirty(saved, draft);

  function edit(key, value) {
    if (saving) return;
    draft[key] = value;
    formError = '';
    savedNote = false;
    refresh();
  }

  function checkOption(option) {
    const id = `pb-${option.key}`;
    const input = h('input', { type: 'checkbox', id, 'aria-describedby': `${id}-hint`, onChange: (event) => edit(option.key, event.target.checked) });
    refreshers.push(() => { input.checked = Boolean(draft[option.key]); });
    return h('div', { class: 'field field-check' }, h('label', { class: 'check', for: id }, input, h('span', {}, option.label)),
      h('p', { class: 'hint', id: `${id}-hint` }, option.hint));
  }

  function numberOption(option) {
    const id = `pb-${option.key}`;
    const input = h('input', { type: 'number', id, inputmode: 'numeric', min: BOUNDS.grace_minutes.min, max: BOUNDS.grace_minutes.max, step: 1,
      'aria-describedby': `${id}-hint ${id}-error`, onInput: (event) => { touched = true; edit(option.key, event.target.value); }, onBlur: () => { touched = true; refresh(); } });
    const error = h('p', { class: 'field-error', id: `${id}-error`, role: 'alert', hidden: true });
    refreshers.push(() => {
      if (input.value !== String(draft[option.key])) input.value = String(draft[option.key]);
      const problem = validatePlayback(draft)[0];
      error.hidden = !(touched && problem);
      error.textContent = touched && problem ? problem.message : '';
      if (touched && problem) input.setAttribute('aria-invalid', 'true'); else input.removeAttribute('aria-invalid');
    });
    return h('div', { class: 'field' }, h('label', { for: id }, option.label), input,
      h('p', { class: 'hint', id: `${id}-hint` }, `${option.hint} Allowed: ${BOUNDS.grace_minutes.min} to ${BOUNDS.grace_minutes.max}.`), error);
  }

  const lock = h('fieldset', { class: 'lock' });
  const formErrorEl = h('p', { class: 'notice notice-error', role: 'alert', hidden: true });
  const stateText = h('span', { class: 'bar-state', role: 'status' });
  const discardBtn = h('button', { type: 'button', class: 'btn', onClick: () => discard() }, 'Discard');
  const saveBtn = h('button', { type: 'submit', class: 'btn btn-primary', form: 'playback-form' }, 'Save');
  const bar = h('div', { class: 'action-bar' }, stateText, h('span', { class: 'bar-buttons' }, discardBtn, saveBtn));

  function refresh() {
    if (destroyed) return;
    for (const run of refreshers) run();
    formErrorEl.hidden = !formError;
    formErrorEl.textContent = formError;
    const changed = dirty();
    stateText.textContent = changed ? 'Unsaved changes' : savedNote ? 'Saved' : 'No unsaved changes';
    stateText.classList.toggle('is-dirty', changed);
    stateText.classList.toggle('is-saved', !changed && savedNote);
    discardBtn.disabled = !changed || saving;
    saveBtn.disabled = !changed || saving;
  }

  function adopt(data) {
    saved = cloneJson(readPlayback(data));
    draft = cloneJson(saved);
    draft.grace_minutes = String(draft.grace_minutes);
    saved.grace_minutes = String(saved.grace_minutes);
  }

  function discard() {
    if (saving) return;
    draft = cloneJson(saved);
    touched = false;
    formError = '';
    refresh();
  }

  async function save() {
    if (!dirty() || saving) return;
    touched = true;
    if (validatePlayback(draft).length) {
      formError = 'Fix the problem marked below, then save again.';
      refresh();
      const field = container.querySelector('#pb-grace_minutes');
      if (field) field.focus();
      return;
    }
    saving = true;
    lock.disabled = true;
    formError = '';
    refresh();
    try {
      const response = await sendJson('PUT', '/api/playback', toBody(draft));
      if (destroyed) return;
      adopt(response);
      touched = false;
      savedNote = true;
      ctx.toast('Playback options saved.', 'ok');
    } catch (err) {
      if (!isUnauthorized(err) && !destroyed) formError = describeError(err);   // the draft stays as typed
    } finally {
      saving = false;
      lock.disabled = false;
      if (!destroyed) refresh();
    }
  }

  function build() {
    clear(container);
    lock.append(...OPTIONS.map((option) => (option.type === 'number' ? numberOption(option) : checkOption(option))));
    container.append(h('div', { class: 'playback' }, h('h2', {}, 'Playback options'),
      h('p', { class: 'hint' }, 'An alarm always takes over the TV: it stops what is playing and plays on its own. These options control what happens around it.'),
      formErrorEl,
      h('form', { id: 'playback-form', novalidate: true, onSubmit: (event) => { event.preventDefault(); save(); } }, h('fieldset', { class: 'panel' }, h('legend', {}, 'Around an alarm'), lock))),
      bar);
    refresh();
  }

  async function load() {
    clear(container).append(h('p', { class: 'loading' }, 'Loading playback options...'));
    try {
      const data = await getJson('/api/playback');
      if (destroyed) return;
      adopt(data);
      build();
    } catch (err) {
      if (destroyed) return;
      clear(container).append(
        h('p', { class: 'notice', role: 'alert' }, `Could not load the playback options. ${describeError(err)}`),
        h('button', { type: 'button', class: 'btn', onClick: () => load() }, 'Try again'));
    }
  }

  return {
    load,
    async canLeave() {
      if (!dirty()) return true;
      return ctx.confirm({ title: 'Unsaved changes', message: 'You have playback changes that are not saved. Leave without saving them?', confirmLabel: 'Leave and discard', cancelLabel: 'Keep editing' });
    },
    destroy() { destroyed = true; },
  };
}
