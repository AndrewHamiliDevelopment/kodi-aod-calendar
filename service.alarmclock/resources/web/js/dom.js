// Tiny DOM helpers. Server text is only ever placed with textContent / text nodes; there is no HTML-string API here.

const SVG_NS = 'http://www.w3.org/2000/svg';

/** A same-origin absolute path (never a URL with a scheme or host), or null. Use before putting data in href/src. */
export function safeLocalPath(value) {
  if (typeof value !== 'string' || !/^\/(?!\/)[^\\\s:?#]*(?:[?#][^\\\s]*)?$/.test(value)) return null;
  return value;
}

/** Assigns CSSOM properties (never the style attribute) and clears the ones a previous call set but this one omits. */
export function applyStyle(el, props) {
  const previous = el.__styleKeys || [];
  for (const key of previous) {
    if (!(key in props) || props[key] === undefined) el.style[key] = '';
  }
  const keys = [];
  for (const [key, value] of Object.entries(props)) {
    if (value === undefined) continue;
    el.style[key] = value;
    keys.push(key);
  }
  el.__styleKeys = keys;
}

function checkAttrs(attrs) {
  for (const [key, value] of Object.entries(attrs)) {
    if (/^on/i.test(key) && typeof value !== 'function') throw new TypeError(`event handler ${key} must be a function`);
    if (key === 'style' && (typeof value === 'string')) throw new TypeError('style must be an object of CSSOM properties');
  }
}

function setAttrs(el, attrs) {
  for (const [key, value] of Object.entries(attrs)) {
    if (value === undefined || value === null || value === false) continue;
    if (key === 'class') el.className = value;
    else if (key === 'style') applyStyle(el, value);
    else if (key === 'dataset') Object.assign(el.dataset, value);
    else if (/^on/i.test(key)) el.addEventListener(key.slice(2).toLowerCase(), value);
    else if (key === 'href' || key === 'src') {
      const safe = safeLocalPath(value);
      if (safe) el.setAttribute(key, safe);
    } else if (key === 'value' || key === 'checked' || key === 'disabled' || key === 'hidden' || key === 'selected') {
      el[key] = value;
      if (key === 'disabled' || key === 'hidden') el.toggleAttribute(key, Boolean(value));
    } else el.setAttribute(key, value === true ? '' : String(value));
  }
}

function addChildren(el, children) {
  for (const child of children.flat(Infinity)) {
    if (child === null || child === undefined || child === false) continue;
    el.append(child instanceof Node ? child : document.createTextNode(String(child)));
  }
}

/** h('button', {class: 'btn', onClick: fn}, 'Save') -> element. Strings become text nodes. */
export function h(tag, attrs = {}, ...children) {
  checkAttrs(attrs || {});
  const el = document.createElement(tag);
  setAttrs(el, attrs || {});
  addChildren(el, children);
  return el;
}

/** The same for SVG elements (thumbnails drawn from JS). */
export function svg(tag, attrs = {}, ...children) {
  checkAttrs(attrs || {});
  const el = document.createElementNS(SVG_NS, tag);
  for (const [key, value] of Object.entries(attrs || {})) {
    if (value !== undefined && value !== null) el.setAttribute(key, String(value));
  }
  addChildren(el, children);
  return el;
}

export function clear(el) {
  while (el.firstChild) el.removeChild(el.firstChild);
  return el;
}
