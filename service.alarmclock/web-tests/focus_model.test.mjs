import test from 'node:test';
import assert from 'node:assert/strict';
import { chooseFocus } from '../resources/web/js/focus_model.js';

test('the same control of the same row when the row is still there', () => {
  assert.deepEqual(chooseFocus(['a', 'b', 'c'], { id: 'b', control: 'switch' }, ['a', 'b', 'c']), { id: 'b', control: 'switch' });
  assert.deepEqual(chooseFocus(['c', 'b'], { id: 'b', control: 'delete' }, ['a', 'b', 'c']), { id: 'b', control: 'delete' });
});

test('a deleted row moves focus to the next row, then the previous one, then Add', () => {
  assert.deepEqual(chooseFocus(['a', 'c'], { id: 'b', control: 'delete' }, ['a', 'b', 'c']), { id: 'c', control: 'delete' });
  assert.deepEqual(chooseFocus(['a', 'b'], { id: 'c', control: 'delete' }, ['a', 'b', 'c']), { id: 'b', control: 'delete' });
  assert.deepEqual(chooseFocus(['c'], { id: 'a', control: 'edit' }, ['a', 'b', 'c']), { id: 'c', control: 'edit' });
  assert.deepEqual(chooseFocus([], { id: 'a', control: 'delete' }, ['a']), { add: true });
});

test('a row that was never known, or a new alarm, focuses Add', () => {
  assert.deepEqual(chooseFocus(['a'], { id: 'zzz', control: 'edit' }, ['a']), { add: true });
  assert.deepEqual(chooseFocus(['a'], { id: null, control: 'edit' }, ['a']), { add: true });
  assert.deepEqual(chooseFocus(['a'], { add: true }, ['a']), { add: true });
});

test('nothing to restore when nothing was focused', () => {
  assert.equal(chooseFocus(['a'], null, ['a']), null);
  assert.equal(chooseFocus(['a'], undefined, ['a']), null);
});
