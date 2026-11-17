import test from 'node:test';
import assert from 'node:assert/strict';
import { applyStyle, safeLocalPath, h } from '../resources/web/js/dom.js';

test('applyStyle sets props and clears the ones that disappeared', () => {
  const el = { style: {} };
  applyStyle(el, { left: '1px', maskImage: 'url("/builtin/x.png")' });
  assert.equal(el.style.left, '1px');
  applyStyle(el, { left: '2px' });
  assert.equal(el.style.left, '2px');
  assert.equal(el.style.maskImage, '');
});

test('applyStyle skips undefined values', () => {
  const el = { style: {} };
  applyStyle(el, { left: undefined, top: '3px' });
  assert.equal('left' in el.style, false);
  assert.equal(el.style.top, '3px');
});

test('safeLocalPath only lets same-origin absolute paths through', () => {
  assert.equal(safeLocalPath('/api/media/abc'), '/api/media/abc');
  assert.equal(safeLocalPath('/builtin/a.png'), '/builtin/a.png');
  for (const bad of ['//evil.example/x', 'http://evil.example/x', 'javascript:alert(1)', 'data:text/html,x', '', null, undefined, 5, '/a\\b', '/a\nb', 'x/y']) {
    assert.equal(safeLocalPath(bad), null, String(bad));
  }
});

test('h refuses event handler and style attributes passed as strings', () => {
  assert.throws(() => h.call(null, 'div', { onclick: 'alert(1)' }), /handler/i);
  assert.throws(() => h.call(null, 'div', { style: 'color:red' }), /style/i);
});
