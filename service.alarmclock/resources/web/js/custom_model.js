// Pure helpers behind the Custom panel: the parameter form model built from GET /api/aod/templates (describe()),
// stale-parameter handling, and plain-English descriptions of the layers a template produces. No DOM, no network.
import { friendlyLabel, paramValue } from './display_model.js';
import { mediaKindForParam } from './media_model.js';

const FORM_TYPES = ['select', 'color', 'media', 'number'];
const own = (object, key) => Object.prototype.hasOwnProperty.call(object, key);

export const findTemplate = (templates, name) => (Array.isArray(templates) ? templates.find((t) => t && t.name === name) : null) || null;
export const isFreeform = (custom) => Boolean(custom) && custom.template === 'freeform';

const plain = (params) => (params && typeof params === 'object' ? params : {});

/** The default value of every parameter of a template: {key: default}. */
export function defaultsOf(info) {
  const out = {};
  for (const spec of info && Array.isArray(info.params) ? info.params : []) out[spec.key] = spec.default;
  return out;
}

/**
 * One entry per control, in the template's order: {key, label, type, value, isDefault, options?, min?, max?, step?, format?,
 * mediaKind?}. `value` is the stored one or the template default. Parameters of an unknown type are left out.
 */
export function formModel(info, params) {
  if (!info || !Array.isArray(info.params)) return [];
  const stored = plain(params);
  const out = [];
  for (const spec of info.params) {
    if (!spec || !FORM_TYPES.includes(spec.type)) continue;
    const value = paramValue(stored, spec);
    const control = { key: spec.key, label: spec.label, type: spec.type, value, isDefault: !own(stored, spec.key) || stored[spec.key] === spec.default };
    if (spec.type === 'select') control.options = spec.options.map((option) => ({ value: option, label: friendlyLabel(option) }));
    if (spec.type === 'number') {
      Object.assign(control, { min: spec.min, max: spec.max, step: spec.step || 0.1, format: spec.max <= 1 ? 'percent' : 'number' });
    }
    if (spec.type === 'media') control.mediaKind = mediaKindForParam(info.name, spec.key, stored);
    out.push(control);
  }
  return out;
}

/** The parameters the template knows (a copy); everything else is dropped, so the server never sees a stale key. */
export function pickParams(params, info) {
  const out = {};
  const stored = plain(params);
  for (const spec of info && Array.isArray(info.params) ? info.params : []) {
    if (own(stored, spec.key)) out[spec.key] = stored[spec.key];
  }
  return out;
}

/** Keys in `params` that the template does not have. */
export function staleKeys(params, info) {
  const known = new Set((info && Array.isArray(info.params) ? info.params : []).map((spec) => spec.key));
  return Object.keys(plain(params)).filter((key) => !known.has(key));
}

/** True when nothing differs from the template defaults (a stale key counts as a difference: Reset removes it). */
export function paramsAreDefault(params, info) {
  const stored = plain(params);
  if (staleKeys(stored, info).length) return false;
  const defaults = defaultsOf(info);
  return Object.keys(stored).every((key) => {
    const a = stored[key];
    const b = defaults[key];
    return typeof a === 'number' && typeof b === 'number' ? Math.abs(a - b) < 1e-6 : a === b;
  });
}

/** The template menu: the six templates (plus an unknown saved name); a freeform config is shown, but locked. */
export function templateChoices(templates, current) {
  if (current === 'freeform') return { options: [{ value: 'freeform', label: 'Freeform layers' }], locked: true };
  const options = (Array.isArray(templates) ? templates : []).map((t) => ({ value: t.name, label: t.label }));
  if (!options.some((option) => option.value === current)) options.push({ value: current, label: friendlyLabel(current) });
  return { options, locked: false };
}

// --- what a template produces (POST /api/aod/expand) ---------------------------------------------------------------

const SCREEN = { w: 1920, h: 1080 };
const TYPE_TEXT = { time: 'clock', date: 'date', text: 'text', next_alarm: 'next alarm', image: 'picture', ascii: 'ASCII art' };
const finite = (n) => typeof n === 'number' && Number.isFinite(n);

/** Where a layer sits, roughly: "whole screen", "left half", "right half", or a cell of a 3 x 3 grid ("top left", "centre"). */
export function roughPosition(layer) {
  if (!layer || ![layer.x, layer.y, layer.w, layer.h].every(finite)) return 'unknown position';
  const tall = layer.h >= SCREEN.h * 0.85;
  if (tall && layer.w >= SCREEN.w * 0.9) return 'whole screen';
  const cx = layer.x + layer.w / 2;
  const cy = layer.y + layer.h / 2;
  if (tall && layer.w >= SCREEN.w * 0.4 && layer.w <= SCREEN.w * 0.55) return cx < SCREEN.w / 2 ? 'left half' : 'right half';
  const col = cx < SCREEN.w / 3 ? 'l' : cx < (SCREEN.w * 2) / 3 ? 'c' : 'r';
  const row = cy < SCREEN.h / 3 ? 't' : cy < (SCREEN.h * 2) / 3 ? 'm' : 'b';
  if (row === 'm' && col === 'c') return 'centre';
  return friendlyLabel(`${row}${col}`).toLowerCase();
}

/** "time: clock, centre": id, what it is and where, as plain text. */
export function describeLayer(layer) {
  if (!layer || typeof layer !== 'object') return 'unknown layer';
  const type = typeof layer.type === 'string' ? layer.type : 'layer';
  const kind = own(TYPE_TEXT, type) ? TYPE_TEXT[type] : type;
  return `${String(layer.id)}: ${kind}, ${roughPosition(layer)}`;
}
