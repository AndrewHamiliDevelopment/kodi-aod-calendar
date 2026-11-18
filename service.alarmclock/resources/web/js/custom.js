// The Custom panel of the Display tab: template picker, the parameter form generated from GET /api/aod/templates,
// "Reset to defaults", the picture picker for media parameters, and a read-only list of the layers the template produces.
//
// display.js owns the draft and the preview; this panel only reads the draft (getDraft) and changes it through commit(mutate),
// which applies the change, redraws the form and the preview, and marks the draft unsaved (never persisted until Save).
// A freeform layout is shown read-only: it cannot be converted to or from a template here, and its layers are never touched.
import { h, clear } from './dom.js';
import { sendJson } from './api.js';
import { describeError, isUnauthorized } from './errors.js';
import { switchTemplate } from './display_model.js';
import { buildControl } from './custom_form.js';
import { openMediaPicker } from './media_picker.js';
import { mediaKindForParam, clearMediaRefs } from './media_model.js';
import { formModel, pickParams, staleKeys, paramsAreDefault, templateChoices, findTemplate, describeLayer } from './custom_model.js';

export const EXPAND_DELAY_MS = 300;

/** ctx; getDraft(); getTemplates(); getMedia()/setMedia(list); commit(mutate(draft)). Returns {el, refresh(), destroy()}. */
export function createCustomPanel({ ctx, getDraft, getTemplates, getMedia, setMedia, commit }) {
  const body = h('div', { class: 'custom-body' });
  let rendered = null;            // the template the form was built for
  let controls = [];              // [{key, ctl}]
  let picker = null;
  let expandTimer = null;
  let expandKey = '';
  let expandVersion = 0;
  let expandOpen = false;         // the "what this draws" list stays open when the template changes
  let destroyed = false;
  const parts = {};               // elements that refresh() updates

  const custom = () => getDraft().custom;
  const info = () => findTemplate(getTemplates(), custom().template);

  // --- editing -------------------------------------------------------------------------------------------------

  function writeParam(key, value) {
    commit((draft) => {
      const params = pickParams(draft.custom.params, findTemplate(getTemplates(), draft.custom.template));   // stale keys never survive an edit
      params[key] = value;
      draft.custom.params = params;
    });
  }

  function openPicker(control, opener) {
    if (picker) return;
    const model = formModel(info(), custom().params).find((entry) => entry.key === control.key);
    const kind = mediaKindForParam(custom().template, control.key, custom().params);
    picker = openMediaPicker({
      ctx, kind, currentId: typeof model.value === 'string' ? model.value : '', getList: getMedia, setList: setMedia, getTemplates, getDraft, opener,
      onChoose: (id) => writeParam(control.key, id),
      onDeleted: (id) => commit((draft) => { clearMediaRefs(draft, id, getTemplates()); }),
      onClosed: () => { picker = null; },
    });
  }

  // --- the read-only list of layers (POST /api/aod/expand) ------------------------------------------------------------

  function scheduleExpand() {
    if (destroyed || !parts.details || !parts.details.open) return;
    const current = custom();
    const key = JSON.stringify([current.template, current.params]);
    if (key === expandKey) return;
    if (expandTimer !== null) clearTimeout(expandTimer);
    expandTimer = setTimeout(() => { expandTimer = null; runExpand(key); }, EXPAND_DELAY_MS);
  }

  async function runExpand(key) {
    const current = custom();
    const known = info();
    if (!known) return;
    const version = ++expandVersion;
    try {
      const answer = await sendJson('POST', '/api/aod/expand', { template: current.template, params: pickParams(current.params, known) });
      if (destroyed || version !== expandVersion) return;
      expandKey = key;
      const layers = Array.isArray(answer && answer.layers) ? answer.layers : [];
      clear(parts.layerList).append(...(layers.length ? layers.map((layer) => h('li', {}, describeLayer(layer))) : [h('li', {}, 'Nothing is drawn.')]));
      parts.expandError.hidden = true;
    } catch (err) {
      if (destroyed || version !== expandVersion || isUnauthorized(err)) return;
      expandKey = '';                                       // keep the previous good list; say what the server said
      parts.expandError.textContent = describeError(err);
      parts.expandError.hidden = false;
    }
  }

  // --- building and refreshing -----------------------------------------------------------------------------------

  function rebuild() {
    clear(body);
    controls = [];
    expandKey = '';
    const current = custom();
    rendered = current.template;
    const choices = templateChoices(getTemplates(), current.template);
    const select = h('select', { id: 'f-custom-template', disabled: choices.locked,
      onChange: (event) => commit((draft) => { draft.custom = switchTemplate(draft.custom, event.target.value); }) },
    ...choices.options.map((option) => h('option', { value: option.value }, option.label)));
    select.value = current.template;
    body.append(h('div', { class: 'field' }, h('label', { for: 'f-custom-template' }, 'Template'), select));
    parts.details = null;
    if (choices.locked) {
      const count = Array.isArray(current.layers) ? current.layers.length : 0;
      body.append(h('p', { class: 'hint' }, `This is a freeform layout with ${count} ${count === 1 ? 'layer' : 'layers'}. Freeform layouts cannot be edited or changed on this page yet; they are kept as they are, and the preview shows what the TV draws.`));
      return;
    }
    const known = info();
    parts.stale = h('p', { class: 'notice', role: 'status', hidden: true });
    body.append(parts.stale);
    for (const model of formModel(known, current.params)) {
      const ctl = buildControl(model, {
        id: `f-custom-param-${model.key}`,
        write: (value) => writeParam(model.key, value),
        getMedia,
        openPicker: (opener) => openPicker(model, opener),
      });
      if (!ctl) continue;
      controls.push({ key: model.key, ctl });
      body.append(ctl.el);
    }
    parts.reset = h('button', { type: 'button', class: 'btn', id: 'f-custom-reset', onClick: () => commit((draft) => { draft.custom.params = {}; }) }, 'Reset to defaults');
    body.append(h('div', { class: 'field' }, parts.reset));
    parts.layerList = h('ul', { class: 'layer-list' });
    parts.expandError = h('p', { class: 'field-error', role: 'alert', hidden: true });
    parts.details = h('details', { class: 'expand', open: expandOpen, onToggle: () => { expandOpen = parts.details.open; if (expandOpen) scheduleExpand(); } },
      h('summary', {}, 'What this layout draws'),
      h('p', { class: 'hint' }, 'The layers the chosen layout produces, as the TV draws them. Read only.'),
      parts.expandError, parts.layerList);
    body.append(parts.details);
  }

  function refresh() {
    if (destroyed) return;
    if (rendered !== custom().template) rebuild();
    if (!controls.length && !parts.details) return;       // freeform (or no template data): nothing to update
    const current = custom();
    const known = info();
    const models = new Map(formModel(known, current.params).map((model) => [model.key, model]));
    for (const { key, ctl } of controls) if (models.has(key)) ctl.update(models.get(key));
    const stale = staleKeys(current.params, known);
    parts.stale.hidden = stale.length === 0;
    parts.stale.textContent = stale.length ? `Some saved settings (${stale.join(', ')}) do not belong to this layout, so the preview cannot be drawn. "Reset to defaults" removes them.` : '';
    parts.reset.disabled = paramsAreDefault(current.params, known);
    scheduleExpand();
  }

  return {
    el: body,
    refresh,
    destroy() {
      destroyed = true;
      if (expandTimer !== null) clearTimeout(expandTimer);
      expandTimer = null;
      if (picker) picker.close();
      picker = null;
    },
  };
}
