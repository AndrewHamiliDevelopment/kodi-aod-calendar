// Contrast of the colour tokens of css/app.css, computed from the custom properties (WCAG 2.x relative luminance).
// Form field edges need 3:1 against the surface they sit on (WCAG 1.4.11), text 4.5:1 (1.4.3).
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';

const CSS = readFileSync(fileURLToPath(new URL('../resources/web/css/app.css', import.meta.url)), 'utf8');

function tokens(block) {
  const out = {};
  for (const m of block.matchAll(/--([a-z0-9-]+):\s*(#[0-9a-fA-F]{6})\b/g)) out[m[1]] = m[2];
  return out;
}

// the first `:root { ... }` is the light theme; the `:root { ... }` inside @media (prefers-color-scheme: dark) the dark one
const lightBlock = CSS.match(/:root\s*\{([^}]*)\}/)[1];
const darkBlock = CSS.match(/@media \(prefers-color-scheme: dark\)\s*\{\s*:root\s*\{([^}]*)\}/)[1];
export const THEMES = { light: tokens(lightBlock), dark: { ...tokens(lightBlock), ...tokens(darkBlock) } };

const channel = (v) => {
  const c = v / 255;
  return c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4;
};
export function luminance(hex) {
  const n = parseInt(hex.slice(1), 16);
  return 0.2126 * channel(n >> 16) + 0.7152 * channel((n >> 8) & 255) + 0.0722 * channel(n & 255);
}
export function contrast(a, b) {
  const [hi, lo] = [luminance(a), luminance(b)].sort((x, y) => y - x);
  return (hi + 0.05) / (lo + 0.05);
}

test('the contrast function matches known values', () => {
  assert.equal(contrast('#000000', '#ffffff').toFixed(2), '21.00');
  assert.equal(contrast('#ffffff', '#ffffff').toFixed(2), '1.00');
  assert.equal(contrast('#c5ced7', '#ffffff').toFixed(2), '1.59');     // the old light input border (R3-M8)
  assert.equal(contrast('#3b444f', '#1a1f25').toFixed(2), '1.68');     // the old dark one
});

test('both themes define the tokens the checks need', () => {
  for (const [name, t] of Object.entries(THEMES)) {
    for (const key of ['bg', 'surface', 'surface-2', 'text', 'muted', 'border-input']) assert.ok(t[key], `${name}: --${key}`);
  }
});

test('the input and select border reaches 3:1 against the surface and the page background in both themes', () => {
  for (const [name, t] of Object.entries(THEMES)) {
    assert.ok(contrast(t['border-input'], t.surface) >= 3, `${name} vs surface: ${contrast(t['border-input'], t.surface).toFixed(2)}`);
    assert.ok(contrast(t['border-input'], t.bg) >= 3, `${name} vs bg: ${contrast(t['border-input'], t.bg).toFixed(2)}`);
  }
});

test('text and muted text reach 4.5:1 on every background in both themes', () => {
  for (const [name, t] of Object.entries(THEMES)) {
    for (const fg of ['text', 'muted']) {
      for (const bg of ['bg', 'surface', 'surface-2']) {
        assert.ok(contrast(t[fg], t[bg]) >= 4.5, `${name}: ${fg} on ${bg}: ${contrast(t[fg], t[bg]).toFixed(2)}`);
      }
    }
  }
});

test('inputs, selects and the colour picker use --border-input, not the decorative --border', () => {
  const rule = (selector) => CSS.match(new RegExp(`${selector.replace(/[[\]().*+?^$|\\]/g, '\\$&')}[^{]*\\{([^}]*)\\}`))[1];
  assert.match(rule('input[type="text"], input[type="password"]'), /border:\s*1px solid var\(--border-input\)/);
  assert.match(rule('input[type="color"]'), /border:\s*1px solid var\(--border-input\)/);
});
