// The Display tab: mode picker, per-mode settings, live preview, Save / Discard.
//
// Tab contract (see tabs.js): mount(container, ctx), unmount(), and optionally canLeave() -> Promise<boolean>.
// ctx = {status, toast(text, kind), confirm({title, message, confirmLabel, cancelLabel}) -> Promise<boolean>}.
//
// The form edits a private draft of GET /api/aod. While the draft differs from the saved config it is previewed on
// the TV (POST /api/aod/preview, debounced and refreshed, see preview_sync.js) and cleared again on Discard, Save,
// leaving the tab and when the page is hidden or closed.
import { h, svg, clear } from './dom.js';
import { getJson, sendJson } from './api.js';
import { describeError, isUnauthorized } from './errors.js';
import { createPreviewSync } from './preview_sync.js';
import { createPreviewView } from './preview_view.js';
import {
  MODES, FIELD_OPTIONS, cloneJson, isDirty, getPath, setPath, friendlyLabel, paramValue, setParam, switchTemplate,
  normalizeHex, percent,
} from './display_model.js';

let current = null;

export async function mount(container, ctx) {
  unmount();
  current = createDisplay(container, ctx);
  await current.load();
}

export function unmount() {
  if (current) current.destroy();
  current = null;
}

export function flush() {
  return current ? current.flush() : Promise.resolve();
}

export async function canLeave() {
  return current ? current.canLeave() : true;
}

// --- thumbnails (inline SVG made here, so no image files are needed) --------------------------------------------

const INK = '#e8ecf1';
const BACK = '#12161b';

function thumbnail(mode) {
  const parts = [svg('rect', { x: 0, y: 0, width: 160, height: 90, fill: BACK })];
  if (mode === 'digital') {
    parts.push(
      svg('text', { x: 80, y: 54, 'text-anchor': 'middle', 'font-size': 34, 'font-family': 'monospace', 'font-weight': 'bold', fill: INK }, '12:30'),
      svg('rect', { x: 52, y: 62, width: 56, height: 4, rx: 2, fill: INK, opacity: 0.5 }),
    );
  } else if (mode === 'analog') {
    parts.push(
      svg('circle', { cx: 80, cy: 45, r: 36, fill: 'none', stroke: INK, 'stroke-width': 3 }),
      svg('line', { x1: 80, y1: 45, x2: 80, y2: 18, stroke: INK, 'stroke-width': 3, 'stroke-linecap': 'round' }),
      svg('line', { x1: 80, y1: 45, x2: 98, y2: 54, stroke: INK, 'stroke-width': 4, 'stroke-linecap': 'round' }),
      svg('line', { x1: 80, y1: 45, x2: 64, y2: 60, stroke: '#ffb000', 'stroke-width': 1.5, 'stroke-linecap': 'round' }),
    );
  } else if (mode === 'calendar') {
    for (let row = 0; row < 4; row++) {
      for (let col = 0; col < 7; col++) {
        const today = row === 1 && col === 3;
        parts.push(svg('rect', { x: 14 + col * 19, y: 14 + row * 16, width: 15, height: 11, rx: 2, fill: today ? '#ffb000' : INK, opacity: today ? 1 : 0.35 }));
      }
    }
    parts.push(svg('rect', { x: 14, y: 80, width: 40, height: 4, rx: 2, fill: INK, opacity: 0.5 }));
  } else {
    parts.push(
      svg('rect', { x: 10, y: 10, width: 62, height: 70, rx: 3, fill: INK, opacity: 0.3 }),
      svg('rect', { x: 84, y: 30, width: 62, height: 14, rx: 3, fill: INK }),
      svg('rect', { x: 84, y: 52, width: 40, height: 6, rx: 3, fill: INK, opacity: 0.5 }),
    );
  }
  return svg('svg', { viewBox: '0 0 160 90', class: 'thumb', 'aria-hidden': 'true', focusable: 'false' }, ...parts);
}

// --- the tab --------------------------------------------------------------------------------------------------

function createDisplay(container, ctx) {
  let saved = null;
  let draft = null;
  let templates = [];
  let mediaList = [];
  let destroyed = false;
  let saving = false;
  let rendered = null;                      // the template the custom panel was last built for
  const refreshers = [];
  const paramRefreshers = [];
  const memory = { solid: '#000000', image: '' };
  const idOf = (path) => `f-${path.replace(/\./g, '-')}`;

  const state = () => ctx.status.getState();
  const alarms = () => {
    const st = state();
    return st && st.config && Array.isArray(st.config.alarms) ? st.config.alarms : [];
  };

  const viewNote = h('p', { class: 'notice', role: 'status', hidden: true });
  const tvNote = h('p', { class: 'notice', role: 'status', hidden: true });
  const showNote = (el, text) => {
    el.hidden = !text;
    el.textContent = text || '';
  };

  const view = createPreviewView({
    fetchControls: (body) => sendJson('POST', '/api/aod/controls', body),
    getAlarms: alarms,
    getNextAlarm: () => (state() ? state().next_alarm : null),
    getSnoozeUntil: () => {
      const ring = state() && state().ringing;
      return ring && ring.state === 'snoozed' ? ring.next_fire : null;
    },
    onProblem: (err) => {
      if (isUnauthorized(err)) return;
      showNote(viewNote, err ? `Preview paused: ${describeError(err)}` : null);
    },
  });

  const sync = createPreviewSync({
    send: (body, options) => sendJson('POST', '/api/aod/preview', body, options),
    onWarning: (err) => {
      if (isUnauthorized(err)) return;
      showNote(tvNote, err ? `The TV preview could not be updated: ${describeError(err)}` : null);
    },
  });

  // --- editing -----------------------------------------------------------------------------------------------

  const dirty = () => Boolean(saved && draft) && isDirty(saved, draft);

  function refreshAll() {
    for (const refresh of refreshers) refresh();
    updateBar();
  }

  function afterEdit() {
    if (destroyed) return;
    refreshAll();
    view.setDraft(cloneJson(draft));
    if (dirty()) sync.edit(cloneJson(draft));
    else sync.clear();
  }

  function edit(path, value) {
    if (saving) return;                       // the form is locked while a Save is in flight
    setPath(draft, path, value);
    afterEdit();
  }

  // --- field builders -----------------------------------------------------------------------------------------

  function field(id, label, control, hint) {
    return h('div', { class: 'field' }, h('label', { for: id }, label), control, hint ? h('p', { class: 'hint', id: `${id}-hint` }, hint) : null);
  }

  function selectField(path, label, options, hint) {
    const id = idOf(path);
    const select = h('select', { id, onChange: (event) => edit(path, event.target.value) },
      ...options.map(([value, text]) => h('option', { value }, text)));
    refreshers.push(() => {
      const value = String(getPath(draft, path));
      if (select.value !== value) select.value = value;
    });
    return field(id, label, select, hint);
  }

  function checkField(path, label, hint, enabledWhen) {
    const id = idOf(path);
    const input = h('input', { type: 'checkbox', id, onChange: (event) => edit(path, event.target.checked) });
    refreshers.push(() => {
      input.checked = Boolean(getPath(draft, path));
      if (enabledWhen) input.disabled = !enabledWhen();
    });
    return h('div', { class: 'field field-check' }, h('label', { class: 'check', for: id }, input, h('span', {}, label)),
      hint ? h('p', { class: 'hint' }, hint) : null);
  }

  function colorControl(id, path) {
    const readout = h('code', { class: 'color-readout' });
    const input = h('input', { type: 'color', id, onInput: (event) => edit(path, normalizeHex(event.target.value) || '#FFFFFF') });
    refreshers.push(() => {
      const value = normalizeHex(getPath(draft, path)) || '#000000';
      if (input.value !== value.toLowerCase()) input.value = value.toLowerCase();
      readout.textContent = value;
    });
    return h('span', { class: 'color-wrap' }, input, readout);
  }

  const colorField = (path, label) => field(idOf(path), label, colorControl(idOf(path), path));

  function textField(path, label, hint, enabledWhen) {
    const id = idOf(path);
    const input = h('input', { type: 'text', id, maxlength: 60, autocomplete: 'off', spellcheck: 'false', onInput: (event) => edit(path, event.target.value) });
    refreshers.push(() => {
      const value = String(getPath(draft, path) ?? '');
      if (input.value !== value) input.value = value;
      if (enabledWhen) input.disabled = !enabledWhen();
    });
    return field(id, label, input, hint);
  }

  function rangeControl(id, getValue, setValue, { min, max, step, format }) {
    const out = h('output', { class: 'range-out', for: id });
    const input = h('input', { type: 'range', id, min, max, step, onInput: (event) => setValue(Number(event.target.value)) });
    const update = () => {
      const value = Number(getValue());
      if (Number(input.value) !== value) input.value = String(value);
      out.textContent = format(value);
    };
    return { el: h('span', { class: 'range-wrap' }, input, out), update };
  }

  function rangeField(path, label, options, hint) {
    const id = idOf(path);
    const range = rangeControl(id, () => getPath(draft, path), (value) => edit(path, value), options);
    refreshers.push(range.update);
    return field(id, label, range.el, hint);
  }

  // --- panels -------------------------------------------------------------------------------------------------

  function modePicker() {
    const cards = MODES.map((mode) => {
      const id = `mode-${mode.id}`;
      const input = h('input', { type: 'radio', name: 'aod-mode', id, value: mode.id, class: 'visually-hidden', onChange: () => edit('mode', mode.id) });
      refreshers.push(() => { input.checked = draft.mode === mode.id; });
      return h('label', { class: 'mode', for: id }, input, h('span', { class: 'mode-body' }, thumbnail(mode.id), h('span', { class: 'mode-name' }, mode.label)));
    });
    return h('fieldset', { class: 'panel' }, h('legend', {}, 'Display mode'), h('div', { class: 'modes' }, ...cards));
  }

  function modePanel(mode, title, ...children) {
    const panel = h('fieldset', { class: 'panel', id: `panel-${mode}` }, h('legend', {}, title), ...children);
    refreshers.push(() => { panel.hidden = draft.mode !== mode; });
    return panel;
  }

  function backgroundField() {
    const typeId = 'f-common-background-type';
    const typeSelect = h('select', { id: typeId, onChange: (event) => {
      if (event.target.value === 'image') edit('common.background', { type: 'image', value: memory.image || (mediaList[0] ? mediaList[0].id : '') });
      else edit('common.background', { type: 'solid', value: memory.solid });
    } }, ...FIELD_OPTIONS.background_type.map(([value, text]) => h('option', { value }, text)));
    const colorRow = field('f-common-background-value-solid', 'Background colour', colorControl('f-common-background-value-solid', 'common.background.value'));
    const imageSelect = h('select', { id: 'f-common-background-value-image', onChange: (event) => edit('common.background.value', event.target.value) });
    const imageRow = field('f-common-background-value-image', 'Background image', imageSelect, 'Upload images under Custom; they appear here.');
    refreshers.push(() => {
      const bg = draft.common.background;
      if (bg.type === 'image') memory.image = bg.value; else memory.solid = normalizeHex(bg.value) || memory.solid;
      if (typeSelect.value !== bg.type) typeSelect.value = bg.type;
      typeSelect.querySelector('option[value="image"]').disabled = mediaList.length === 0 && bg.type !== 'image';
      colorRow.hidden = bg.type !== 'solid';
      imageRow.hidden = bg.type !== 'image';
      const wanted = ['', ...mediaList.map((item) => item.id)];
      if (bg.type === 'image' && !wanted.includes(bg.value)) wanted.push(bg.value);
      if (imageSelect.options.length !== wanted.length || [...imageSelect.options].some((option, i) => option.value !== wanted[i])) {
        clear(imageSelect);
        for (const value of wanted) {
          const known = mediaList.find((item) => item.id === value);
          imageSelect.append(h('option', { value }, value === '' ? 'Choose an image' : known ? known.name : `Unknown image (${value})`));
        }
      }
      if (imageSelect.value !== bg.value) imageSelect.value = bg.value;
    });
    return h('div', {}, field(typeId, 'Background', typeSelect), colorRow, imageRow);
  }

  function commonPanel() {
    return h('fieldset', { class: 'panel' }, h('legend', {}, 'All modes'),
      backgroundField(),
      rangeField('common.dim_level', 'Dimming', { min: 0, max: 1, step: 0.05, format: percent }, 'How much the display is darkened. 0% is full brightness.'),
      checkField('common.burn_in_shift', 'Move the clock slowly to protect the screen', 'Shifts the picture a few pixels now and then.'),
      checkField('common.show_next_alarm', 'Show the next alarm'));
  }

  function digitalPanel() {
    return modePanel('digital', 'Digital clock',
      selectField('digital.time_format', 'Time format', FIELD_OPTIONS.time_format),
      checkField('digital.show_seconds', 'Show seconds'),
      checkField('digital.show_date', 'Show the date'),
      textField('digital.date_format', 'Date format', 'Tokens: dddd ddd dd d, MMMM MMM MM M, yyyy yy. Put plain text in single quotes.', () => draft.digital.show_date),
      selectField('digital.style', 'Digit style', FIELD_OPTIONS.style),
      selectField('digital.size', 'Size', FIELD_OPTIONS.size),
      colorField('digital.color', 'Colour'));
  }

  function analogPanel() {
    return modePanel('analog', 'Analog clock',
      selectField('analog.face', 'Clock face', FIELD_OPTIONS.face),
      checkField('analog.show_seconds', 'Show the second hand'),
      checkField('analog.smooth_seconds', 'Move the second hand smoothly', null, () => draft.analog.show_seconds),
      colorField('analog.hand_color', 'Hand colour'),
      checkField('analog.show_date', 'Show the date'));
  }

  function calendarPanel() {
    return modePanel('calendar', 'Calendar',
      selectField('calendar.first_day', 'Week starts on', FIELD_OPTIONS.first_day),
      checkField('calendar.week_numbers', 'Show week numbers', 'Week numbers are shown when the week starts on Monday.'),
      checkField('calendar.mark_alarm_days', 'Mark days that have an alarm'),
      selectField('calendar.time_format', 'Time format', FIELD_OPTIONS.time_format));
  }

  // custom mode: template picker, parameters generated from GET /api/aod/templates, and a note for freeform
  function customPanel() {
    const body = h('div', { class: 'custom-body' });
    const rebuild = () => {
      clear(body);
      paramRefreshers.length = 0;
      const custom = draft.custom;
      rendered = custom.template;
      const options = [...templates.map((t) => [t.name, t.label]), ['freeform', 'Freeform layers']];
      if (!options.some(([value]) => value === custom.template)) options.push([custom.template, friendlyLabel(custom.template)]);
      const templateSelect = h('select', { id: 'f-custom-template', onChange: (event) => {
        draft.custom = switchTemplate(draft.custom, event.target.value);
        afterEdit();
      } }, ...options.map(([value, text]) => h('option', { value }, text)));
      paramRefreshers.push(() => { if (templateSelect.value !== draft.custom.template) templateSelect.value = draft.custom.template; });
      body.append(field('f-custom-template', 'Layout', templateSelect));
      if (custom.template === 'freeform') {
        const count = Array.isArray(custom.layers) ? custom.layers.length : 0;
        body.append(h('p', { class: 'hint' }, `This is a freeform layout with ${count} ${count === 1 ? 'layer' : 'layers'}. Editing freeform layers is not available on this page yet; the preview shows what the TV draws.`));
      } else {
        const info = templates.find((t) => t.name === custom.template);
        for (const spec of info ? info.params : []) {
          const control = paramField(spec);
          if (control) body.append(control);
        }
      }
      for (const refresh of paramRefreshers) refresh();
    };
    refreshers.push(() => {
      if (rendered !== draft.custom.template) rebuild();
      else for (const refresh of paramRefreshers) refresh();
    });
    return modePanel('custom', 'Custom layout', body);
  }

  function paramField(spec) {
    const id = `f-custom-param-${spec.key}`;
    const read = () => paramValue(draft.custom.params, spec);
    const write = (value) => {
      setParam(draft.custom, spec.key, value);
      afterEdit();
    };
    if (spec.type === 'select') {
      const select = h('select', { id, onChange: (event) => write(event.target.value) }, ...spec.options.map((value) => h('option', { value }, friendlyLabel(value))));
      paramRefreshers.push(() => { if (select.value !== String(read())) select.value = String(read()); });
      return field(id, spec.label, select);
    }
    if (spec.type === 'color') {
      const readout = h('code', { class: 'color-readout' });
      const input = h('input', { type: 'color', id, onInput: (event) => write(normalizeHex(event.target.value) || '#FFFFFF') });
      paramRefreshers.push(() => {
        const value = normalizeHex(read()) || '#FFFFFF';
        if (input.value !== value.toLowerCase()) input.value = value.toLowerCase();
        readout.textContent = value;
      });
      return field(id, spec.label, h('span', { class: 'color-wrap' }, input, readout));
    }
    if (spec.type === 'media') {
      const select = h('select', { id, onChange: (event) => write(event.target.value) });
      paramRefreshers.push(() => {
        const value = String(read() ?? '');
        const wanted = ['', ...mediaList.map((item) => item.id)];
        if (!wanted.includes(value)) wanted.push(value);
        if (select.options.length !== wanted.length || [...select.options].some((option, i) => option.value !== wanted[i])) {
          clear(select);
          for (const item of wanted) {
            const known = mediaList.find((entry) => entry.id === item);
            select.append(h('option', { value: item }, item === '' ? 'None' : known ? known.name : `Unknown image (${item})`));
          }
        }
        if (select.value !== value) select.value = value;
      });
      return field(id, spec.label, select, mediaList.length === 0 ? 'No images uploaded yet.' : null);
    }
    if (spec.type === 'number') {
      const range = rangeControl(id, read, write, { min: spec.min, max: spec.max, step: spec.step || 0.1, format: (v) => (spec.max <= 1 ? percent(v) : String(v)) });
      paramRefreshers.push(range.update);
      return field(id, spec.label, range.el);
    }
    return null;
  }

  // --- action bar ---------------------------------------------------------------------------------------------

  // one outer fieldset: disabling it disables every control inside, so edits cannot slip in while a Save is in flight
  const lock = h('fieldset', { class: 'lock' });
  const stateText = h('span', { class: 'bar-state', role: 'status' });
  const discardBtn = h('button', { type: 'button', class: 'btn', onClick: () => discard() }, 'Discard');
  const saveBtn = h('button', { type: 'button', class: 'btn btn-primary', onClick: () => save() }, 'Save');
  const bar = h('div', { class: 'action-bar' }, stateText, h('span', { class: 'bar-buttons' }, discardBtn, saveBtn));

  function updateBar() {
    const changed = dirty();
    stateText.textContent = changed ? 'Unsaved changes (shown on the TV)' : 'No unsaved changes';
    stateText.classList.toggle('is-dirty', changed);
    discardBtn.disabled = !changed || saving;
    saveBtn.disabled = !changed || saving;
  }

  function adopt(aod) {
    saved = cloneJson(aod);
    draft = cloneJson(aod);
    rendered = null;
    refreshAll();
    view.setDraft(cloneJson(draft));
  }

  function discard() {
    adopt(saved);
    sync.clear();
  }

  async function save() {
    if (!dirty() || saving) return;
    saving = true;
    lock.disabled = true;
    updateBar();
    try {
      const response = await sendJson('PUT', '/api/aod', draft);
      let fresh = response;
      try {
        fresh = await getJson('/api/aod');
      } catch (err) {
        // the PUT answer is the saved config as well
      }
      if (destroyed) return;
      adopt(fresh);
      sync.clear();
      ctx.toast('Display settings saved.', 'ok');
    } catch (err) {
      if (!isUnauthorized(err)) ctx.toast(describeError(err), 'error');
    } finally {
      saving = false;
      lock.disabled = false;
      if (!destroyed) updateBar();
    }
  }

  // --- page lifecycle -----------------------------------------------------------------------------------------

  const onPageHide = () => { sync.clear({ unload: true }); };
  const onVisibility = () => {
    if (document.hidden) sync.clear({ unload: true });
    else if (dirty()) sync.edit(cloneJson(draft));
  };
  const onPageShow = (event) => { if (event.persisted && dirty()) sync.edit(cloneJson(draft)); };
  window.addEventListener('pagehide', onPageHide);
  window.addEventListener('pageshow', onPageShow);
  document.addEventListener('visibilitychange', onVisibility);

  // --- public ------------------------------------------------------------------------------------------------

  function build() {
    clear(container);
    lock.append(modePicker(), digitalPanel(), analogPanel(), calendarPanel(), customPanel(), commonPanel());
    const layout = h('div', { class: 'display' },
      h('div', { class: 'display-preview' }, view.el, viewNote, tvNote),
      h('form', { class: 'display-form', onSubmit: (event) => event.preventDefault() },
        lock),
      bar);
    container.append(layout);
    refreshAll();
    view.start();
    view.setDraft(cloneJson(draft));
  }

  async function load() {
    clear(container).append(h('p', { class: 'loading' }, 'Loading display settings...'));
    try {
      const [aod, tpl, media] = await Promise.all([
        getJson('/api/aod'),
        getJson('/api/aod/templates').catch(() => []),
        getJson('/api/media').catch(() => []),
      ]);
      if (!state()) await ctx.status.refresh();
      if (destroyed) return;
      saved = cloneJson(aod);
      draft = cloneJson(aod);
      templates = Array.isArray(tpl) ? tpl : [];
      mediaList = Array.isArray(media) ? media.filter((item) => item && typeof item.id === 'string') : [];
      build();
    } catch (err) {
      if (destroyed) return;
      clear(container).append(
        h('p', { class: 'notice', role: 'alert' }, `Could not load the display settings. ${describeError(err)}`),
        h('button', { type: 'button', class: 'btn', onClick: () => load() }, 'Try again'));
    }
  }

  return {
    load,
    async canLeave() {
      if (!dirty()) return true;
      return ctx.confirm({ title: 'Unsaved changes', message: 'You have display changes that are not saved. Leave without saving them?', confirmLabel: 'Leave and discard', cancelLabel: 'Keep editing' });
    },
    flush: () => sync.clear(),
    destroy() {
      destroyed = true;
      window.removeEventListener('pagehide', onPageHide);
      window.removeEventListener('pageshow', onPageShow);
      document.removeEventListener('visibilitychange', onVisibility);
      view.stop();
      sync.clear();
    },
  };
}
