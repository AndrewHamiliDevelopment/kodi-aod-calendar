import test from 'node:test';
import assert from 'node:assert/strict';
import { keepFocusAfterSave } from '../resources/web/js/save_focus.js';

function fakes(activeIs) {
  const save = { name: 'save' };
  const other = { name: 'other' };
  const status = { focused: 0, focus() { this.focused += 1; } };
  const active = { value: activeIs === 'save' ? save : activeIs === 'other' ? other : null };
  return { save, status, active, restore: keepFocusAfterSave(save, status, () => active.value) };
}

test('after a keyboard save (focus was on Save) focus moves to the status text', () => {
  const f = fakes('save');
  f.active.value = null;               // the Save button was disabled and dropped focus to <body>
  f.restore();
  assert.equal(f.status.focused, 1);
});

test('a mouse or programmatic save (focus elsewhere or nowhere) leaves focus alone', () => {
  for (const where of ['other', 'body']) {
    const f = fakes(where);
    f.restore();
    assert.equal(f.status.focused, 0, where);
  }
});

test('whether Save had focus is decided when the save starts, not when it ends', () => {
  const f = fakes('other');
  f.active.value = f.save;             // focus arrives on Save only afterwards: not a keyboard-initiated save
  f.restore();
  assert.equal(f.status.focused, 0);
});
