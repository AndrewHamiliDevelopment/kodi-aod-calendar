import test from 'node:test';
import assert from 'node:assert/strict';
import { createConfirm } from '../resources/web/js/confirm.js';

function fakeEls() {
  const listeners = { dialog: {}, yes: {}, no: {} };
  const mk = (name, extra = {}) => ({
    textContent: '',
    addEventListener(type, fn) { listeners[name][type] = fn; },
    removeEventListener(type, fn) { if (listeners[name][type] === fn) delete listeners[name][type]; },
    focus() {},
    ...extra,
  });
  const dialog = mk('dialog', {
    open: false,
    showModal() { this.open = true; },
    close() { this.open = false; if (listeners.dialog.close) listeners.dialog.close(); },
  });
  return { els: { dialog, title: mk('title'), message: mk('message'), yes: mk('yes'), no: mk('no') }, listeners, dialog };
}

test('answers true on OK and false on Cancel, filling the text with textContent', async () => {
  const { els, listeners } = fakeEls();
  const confirm = createConfirm(() => els);
  const p = confirm({ title: 'T', message: '<b>m</b>', confirmLabel: 'Yes', cancelLabel: 'No' });
  assert.equal(els.message.textContent, '<b>m</b>');
  assert.equal(els.yes.textContent, 'Yes');
  listeners.yes.click();
  assert.equal(await p, true);
  const q = confirm({});
  listeners.no.click();
  assert.equal(await q, false);
});

test('a second open while one is showing is refused (one confirm for a double tap)', async () => {
  const { els, listeners } = fakeEls();
  const confirm = createConfirm(() => els);
  const first = confirm({ title: 'one' });
  const second = confirm({ title: 'two' });
  assert.equal(await second, false);
  assert.equal(els.title.textContent, 'one');
  listeners.yes.click();
  assert.equal(await first, true);
  const third = confirm({ title: 'three' });          // usable again afterwards
  listeners.no.click();
  assert.equal(await third, false);
});

test('closing the dialog another way (Escape) answers false', async () => {
  const { els, dialog } = fakeEls();
  const p = createConfirm(() => els)({});
  dialog.close();
  assert.equal(await p, false);
});

test('a showModal that throws answers false, cleans up and releases the guard', async () => {
  const { els, listeners, dialog } = fakeEls();
  let fail = true;
  const original = dialog.showModal;
  dialog.showModal = function () { if (fail) throw new Error('InvalidStateError'); original.call(this); };
  const confirm = createConfirm(() => els);
  assert.equal(await confirm({ title: 'x' }), false);
  assert.deepEqual(Object.keys(listeners.yes), []);
  assert.deepEqual(Object.keys(listeners.no), []);
  assert.deepEqual(Object.keys(listeners.dialog), []);
  fail = false;
  const p = confirm({ title: 'again' });                 // usable again
  listeners.yes.click();
  assert.equal(await p, true);
});
