// Pure helpers behind the picture picker: ascii vs photo, which kind a template parameter needs, the picker list,
// upload file names, and where a picture is still in use. No DOM, no network.
//
// Naming convention: the server stores a picture under a generated id and keeps the upload's file name stem as its display
// name; it does not say what kind of picture it is. ASCII art made on this page is uploaded as `ascii-<slug>.png`, so
// a display name starting with `ascii-` means "art", anything else is a photo. Both lists are always shown.
import { ASCII_PREFIX, IMAGE_LIMITS, NAME_MAX, megabytes } from './limits.js';
import { extensionForType } from './images.js';
import { formatBytes } from './upload.js';

export const SLUG_MAX = 24;

export function isAsciiName(name) {
  return typeof name === 'string' && name.toLowerCase().startsWith(ASCII_PREFIX);
}

const usable = (item) => item && typeof item === 'object' && typeof item.id === 'string';

/** {ascii, photos}: the media entries split by the name convention, in the server's order. */
export function splitMedia(list) {
  const out = { ascii: [], photos: [] };
  for (const item of Array.isArray(list) ? list : []) {
    if (!usable(item)) continue;
    (isAsciiName(item.name) ? out.ascii : out.photos).push(item);
  }
  return out;
}

// the media parameters of the templates (templates.py): which of them hold ASCII art
const ASCII_PARAMS = { ascii_clock: ['art'] };
const MEDIA_PARAMS = { image_clock: ['image'], corner: ['image'], ascii_clock: ['art'], split: ['media'] };

/** 'ascii' or 'image': what a media parameter should hold. `split` decides by its sibling `kind`. */
export function mediaKindForParam(templateName, paramKey, params) {
  if (templateName === 'split' && paramKey === 'media') {
    return params && typeof params === 'object' && params.kind === 'ascii' ? 'ascii' : 'image';
  }
  const own = Object.prototype.hasOwnProperty;
  return own.call(ASCII_PARAMS, templateName) && ASCII_PARAMS[templateName].includes(paramKey) ? 'ascii' : 'image';
}

export const isMediaParam = (templateName, paramKey) => Object.prototype.hasOwnProperty.call(MEDIA_PARAMS, templateName) && MEDIA_PARAMS[templateName].includes(paramKey);

/**
 * What the picker lists: two sections (the wanted kind first), each item marked when it is the current choice; `missing`
 * is the current id when it names a picture that no longer exists; `noneSelected` when nothing is chosen (or it is gone).
 */
export function pickerSections(list, kind, currentId) {
  const { ascii, photos } = splitMedia(list);
  const current = typeof currentId === 'string' ? currentId : '';
  const mark = (items) => items.map((item) => ({ ...item, selected: item.id === current }));
  const art = { id: 'ascii', title: 'ASCII art', items: mark(ascii) };
  const pics = { id: 'photos', title: 'Photos and images', items: mark(photos) };
  const known = [...ascii, ...photos].some((item) => item.id === current);
  return {
    sections: kind === 'ascii' ? [art, pics] : [pics, art],
    missing: current && !known ? current : null,
    noneSelected: current === '' || !known,              // a chosen picture that is gone counts as None (and a notice says so)
  };
}

/** The text on the picker button: {state: none|known|missing, text, id}. */
export function choiceLabel(list, id) {
  const current = typeof id === 'string' ? id : '';
  if (current === '') return { state: 'none', text: 'None', id: '' };
  const found = (Array.isArray(list) ? list : []).find((item) => usable(item) && item.id === current);
  if (!found) return { state: 'missing', text: 'Missing image (it was deleted)', id: current };
  return { state: 'known', text: typeof found.name === 'string' && found.name ? found.name : 'Unnamed image', id: current };
}

/** "my-cat" from the first non-empty line: ASCII letters and digits, other runs become one hyphen; at most 24; else "art". */
export function slugForArt(text) {
  const first = String(text ?? '').split(/\r\n?|\n/).find((line) => line.trim() !== '') || '';
  const slug = first.toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-+/, '').slice(0, SLUG_MAX).replace(/-+$/, '');
  return slug || 'art';
}

export const asciiUploadName = (text) => `${ASCII_PREFIX}${slugForArt(text)}.png`;

/** The file name to upload under: the picked file's stem (cleaned, at most NAME_MAX) plus the extension of the encoded type. */
export function uploadName(originalName, type, { ascii = false } = {}) {
  const extension = extensionForType(type);
  if (!extension) return null;
  const base = String(originalName ?? '').replace(/[\\/]+/g, '-');
  const dot = base.lastIndexOf('.');
  let stem = (dot > 0 ? base.slice(0, dot) : dot === 0 ? '' : base)
    .replace(/[\u0000-\u001f\u007f​-‏‪-‮⁦-⁩]/g, '').replace(/\s+/g, ' ').trim();
  if (!stem) stem = 'image';
  if (ascii && !isAsciiName(stem)) stem = `${ASCII_PREFIX}${stem}`;
  return `${stem.slice(0, NAME_MAX).trim()}${extension}`;
}

function mediaKeys(aodConfig, templates) {
  const custom = aodConfig && aodConfig.custom;
  if (!custom || typeof custom !== 'object') return [];
  const info = (Array.isArray(templates) ? templates : []).find((t) => t && t.name === custom.template);
  return info ? info.params.filter((p) => p.type === 'media').map((p) => p.key) : [];
}

/** Whether the config (saved or draft) shows picture `id`: image background, a media parameter, a freeform image/ascii layer. */
export function referencesMedia(aodConfig, id, templates) {
  if (!aodConfig || typeof aodConfig !== 'object' || typeof id !== 'string' || id === '') return false;
  const background = aodConfig.common && aodConfig.common.background;
  if (background && background.type === 'image' && background.value === id) return true;
  const custom = aodConfig.custom;
  if (custom && custom.params && typeof custom.params === 'object') {
    if (mediaKeys(aodConfig, templates).some((key) => custom.params[key] === id)) return true;
  }
  if (custom && Array.isArray(custom.layers)) {
    return custom.layers.some((layer) => layer && (layer.type === 'image' || layer.type === 'ascii') && layer.src === id);
  }
  return false;
}

/**
 * Edits the DRAFT (in place) after picture `id` is deleted: media parameters that held it become empty, an image background
 * becomes plain black. Freeform layers are never touched. Returns whether anything changed.
 */
export function clearMediaRefs(draft, id, templates) {
  let changed = false;
  if (!draft || typeof draft !== 'object' || typeof id !== 'string' || id === '') return false;
  const background = draft.common && draft.common.background;
  if (background && background.type === 'image' && background.value === id) {
    draft.common.background = { type: 'solid', value: '#000000' };
    changed = true;
  }
  const custom = draft.custom;
  if (custom && custom.params && typeof custom.params === 'object') {
    for (const key of mediaKeys(draft, templates)) {
      if (custom.params[key] === id) {
        custom.params[key] = '';
        changed = true;
      }
    }
  }
  return changed;
}

export function deleteMessage(name, inUse) {
  const label = typeof name === 'string' && name ? `"${name}"` : 'this picture';
  return inUse ? `${label} will be deleted for good. The display will stop showing it.` : `${label} will be deleted for good.`;
}

export function usedBytes(list) {
  return (Array.isArray(list) ? list : []).reduce((sum, item) => sum + (item && Number.isFinite(item.size) && item.size > 0 ? item.size : 0), 0);
}

export const quotaLine = (list) => `Using ${formatBytes(usedBytes(list))} of ${megabytes(IMAGE_LIMITS.totalBytes)}.`;

/** A message when `size` more bytes would not fit in the picture storage, else ''. */
export function quotaProblem(list, size) {
  const left = IMAGE_LIMITS.totalBytes - usedBytes(list);
  if (size <= left) return '';
  return `There is not enough picture storage left for that (${formatBytes(size)} needed, ${formatBytes(Math.max(0, left))} free). Delete a picture you no longer use and try again.`;
}

/** The list with `entry` (a PUT /api/media answer) added, or replaced when its id is already there. Never mutates `list`. */
export function withEntry(list, entry) {
  const rest = (Array.isArray(list) ? list : []).filter((item) => usable(item) && item.id !== (entry && entry.id));
  return usable(entry) ? [...rest, { id: entry.id, name: entry.name, size: entry.size, type: entry.type }] : rest;
}

/** Whether two media lists show the same pictures (id, name, size, in order): then a redraw would change nothing. */
export function sameList(a, b) {
  const key = (list) => JSON.stringify((Array.isArray(list) ? list : []).filter(usable).map((item) => [item.id, item.name, item.size]));
  return key(a) === key(b);
}
