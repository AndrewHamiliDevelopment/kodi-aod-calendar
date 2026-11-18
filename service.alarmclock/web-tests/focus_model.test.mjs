import test from 'node:test';
import assert from 'node:assert/strict';
import { chooseFocus, shouldRestoreFocus } from '../resources/web/js/focus_model.js';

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

test('shouldRestoreFocus acts only when focus is nowhere, or still inside the list being rebuilt', () => {
  const body = { nodeName: 'BODY', isConnected: true };
  const inside = { nodeName: 'BUTTON', isConnected: true };
  const container = { contains: (el) => el === inside };
  const tabButton = { nodeName: 'BUTTON', isConnected: true };
  assert.equal(shouldRestoreFocus(body, container, body), true);
  assert.equal(shouldRestoreFocus(null, container, body), true);
  assert.equal(shouldRestoreFocus(undefined, container, body), true);
  assert.equal(shouldRestoreFocus({ nodeName: 'HTML', isConnected: true }, container, body), true);
  assert.equal(shouldRestoreFocus(inside, container, body), true);
  assert.equal(shouldRestoreFocus(tabButton, container, body), false);          // the user moved to a tab: leave it
  assert.equal(shouldRestoreFocus({ nodeName: 'BUTTON', isConnected: false }, container, body), true);   // the old, detached control
});
