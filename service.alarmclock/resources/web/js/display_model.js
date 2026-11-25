// Pure helpers behind the Display tab: draft/dirty bookkeeping, dotted paths, option labels, template params.
import { VIEWS } from './calendar_model.js';

export const MODES = [
  { id: 'digital', label: 'Digital' },
  { id: 'analog', label: 'Analog' },
  { id: 'calendar', label: 'Calendar' },
  { id: 'custom', label: 'Custom' },
];

// [value, label] pairs; the values are exactly what config.py accepts.
export const FIELD_OPTIONS = {
  time_format: [['24h', '24-hour'], ['12h', '12-hour (AM/PM)']],
  style: [['thin', 'Thin'], ['regular', 'Regular'], ['bold', 'Bold']],
  size: [['s', 'Small'], ['m', 'Medium'], ['l', 'Large'], ['xl', 'Extra large']],
  face: [['classic', 'Classic'], ['minimal', 'Minimal'], ['bold', 'Bold']],
  first_day: [['mon', 'Monday'], ['sun', 'Sunday'], ['sat', 'Saturday']],
  background_type: [['solid', 'Solid colour'], ['image', 'Image']],
  view: VIEWS.map(([value, text]) => [value, text]),
};

const WORDS = {
  tl: 'Top left', tc: 'Top centre', tr: 'Top right', ml: 'Middle left', mc: 'Centre', mr: 'Middle right',
  bl: 'Bottom left', bc: 'Bottom centre', br: 'Bottom right',
  s: 'Small', m: 'Medium', l: 'Large', xl: 'Extra large',
};

export function friendlyLabel(value) {
  const text = String(value ?? '');
  if (Object.prototype.hasOwnProperty.call(WORDS, text)) return WORDS[text];
  const words = text.replace(/_/g, ' ');
  return words.charAt(0).toUpperCase() + words.slice(1);
}

export const cloneJson = (value) => JSON.parse(JSON.stringify(value));

export function stableStringify(value) {
  if (Array.isArray(value)) return `[${value.map(stableStringify).join(',')}]`;
  if (value && typeof value === 'object') {
    return `{${Object.keys(value).sort().map((key) => `${JSON.stringify(key)}:${stableStringify(value[key])}`).join(',')}}`;
  }
  return JSON.stringify(value) ?? 'null';
}

export const isDirty = (saved, draft) => stableStringify(saved) !== stableStringify(draft);

const FORBIDDEN_KEYS = new Set(['__proto__', 'constructor', 'prototype']);

export function getPath(object, path) {
  let node = object;
  for (const key of path.split('.')) {
    if (node === null || typeof node !== 'object' || !Object.prototype.hasOwnProperty.call(node, key)) return undefined;
    node = node[key];
  }
  return node;
}

export function setPath(object, path, value) {
  const keys = path.split('.');
  if (keys.some((key) => FORBIDDEN_KEYS.has(key))) throw new TypeError(`refusing to touch ${path}`);
  let node = object;
  for (const key of keys.slice(0, -1)) {
    if (node[key] === null || typeof node[key] !== 'object') node[key] = {};
    node = node[key];
  }
  node[keys[keys.length - 1]] = value;
}

export function normalizeHex(value) {
  return typeof value === 'string' && /^#[0-9a-fA-F]{6}$/.test(value) ? value.toUpperCase() : null;
}

export const percent = (value) => `${Math.round((Number(value) || 0) * 100)}%`;

/** The value a template parameter shows: the saved one, else the template default. */
export function paramValue(params, spec) {
  return params && Object.prototype.hasOwnProperty.call(params, spec.key) ? params[spec.key] : spec.default;
}

export function setParam(custom, key, value) {
  if (FORBIDDEN_KEYS.has(key)) throw new TypeError(`refusing to touch ${key}`);
  if (!custom.params || typeof custom.params !== 'object') custom.params = {};
  custom.params[key] = value;
}

/** Another template starts from its own defaults (the server refuses parameters a template does not have). */
export function switchTemplate(custom, name) {
  return { ...custom, template: name, params: {} };
}
