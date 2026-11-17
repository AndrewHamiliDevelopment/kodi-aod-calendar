import test from 'node:test';
import assert from 'node:assert/strict';
import { affectedAlarms, deleteMessage, usedBytes, quotaText, quotaProblem, checkRename } from '../resources/web/js/sound_model.js';

const alarms = [
  { id: '1', label: 'Wake', time: '06:30', sound: { type: 'custom', id: 's1' } },
  { id: '2', label: '', time: '07:00', sound: { type: 'custom', id: 's1' } },
  { id: '3', label: 'Other', time: '08:00', sound: { type: 'custom', id: 's2' } },
  { id: '4', label: 'Default', time: '09:00', sound: { type: 'default' } },
  null,
  { id: '5', label: 'No sound', time: '10:00' },
];

test('affectedAlarms finds the alarms using a custom sound', () => {
  assert.deepEqual(affectedAlarms(alarms, 's1').map((a) => a.id), ['1', '2']);
  assert.deepEqual(affectedAlarms(alarms, 's3'), []);
  assert.deepEqual(affectedAlarms(alarms, 'default'), []);
  assert.deepEqual(affectedAlarms(null, 's1'), []);
});

test('deleteMessage names the alarms as plain text, including hostile labels', () => {
  const none = deleteMessage('Bell', []);
  assert.match(none, /No alarm uses this sound/);
  const some = deleteMessage('Bell', affectedAlarms(alarms, 's1'));
  assert.match(some, /Wake \(06:30\), Alarm \(07:00\)/);
  assert.match(some, /default sound/);
  assert.match(deleteMessage('Bell', [alarms[0]]), /This alarm uses it/);
  const hostile = deleteMessage('<b>x</b>', [{ label: '<img src=x onerror=alert(1)>', time: '06:00' }]);
  assert.ok(hostile.includes('<img src=x onerror=alert(1)>'));
  const many = deleteMessage('Bell', Array.from({ length: 12 }, (_, i) => ({ label: `A${i}`, time: '06:00' })));
  assert.match(many, /and 4 more/);
});

test('usedBytes ignores the built-in sound and bad sizes', () => {
  const list = [{ id: 'default', builtin: true, size: 450000 }, { id: 'a', size: 1000 }, { id: 'b', size: 2000 }, { id: 'c', size: 'x' }];
  assert.equal(usedBytes(list), 3000);
  assert.equal(usedBytes(null), 0);
  assert.equal(quotaText(list), 'Used 2.9 KB of 100 MB');
});

test('quotaProblem only when the file does not fit', () => {
  const big = [{ id: 'a', size: 95 * 1024 * 1024 }];
  assert.equal(quotaProblem(big, { size: 1024 }), '');
  assert.match(quotaProblem(big, { size: 10 * 1024 * 1024 }), /Delete a sound/);
  assert.equal(quotaProblem([], { size: 20 * 1024 * 1024 }), '');
});

test('checkRename trims, collapses and limits the name', () => {
  assert.deepEqual(checkRename('  My   song '), { ok: true, name: 'My song' });
  assert.equal(checkRename('   ').ok, false);
  assert.equal(checkRename('').ok, false);
  assert.equal(checkRename('x'.repeat(100)).ok, true);
  assert.match(checkRename('x'.repeat(101)).message, /100 characters/);
});
