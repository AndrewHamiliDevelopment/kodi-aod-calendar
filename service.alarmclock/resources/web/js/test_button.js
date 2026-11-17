// "Test on TV" button: asks before stopping what is playing, copes with 409 / 429 and shows the rate-limit countdown.
//
// POST /api/alarms/{id}/test answers 202 once the engine has entered the ringing state (the sound may not have started
// yet), 404 for an unknown id, 409 while another alarm is active and 429 with Retry-After within 5 s of the last test.
import { h } from './dom.js';
import { sendJson } from './api.js';
import { describeError, isUnauthorized } from './errors.js';
import { testAvailability, testConfirmNeeded } from './alarm_form.js';
import { TEST_RETRY_DEFAULT_S } from './limits.js';

let nextNoteId = 0;
const FRESH_STATE_MS = 1500;
const cooldowns = new Map();           // alarm id -> Date.now() value when the button may be used again (shared by every button)

function remainingSeconds(id) {
  const until = cooldowns.get(id);
  if (until === undefined) return 0;
  const left = Math.ceil((until - Date.now()) / 1000);
  if (left <= 0) cooldowns.delete(id);
  return Math.max(0, left);
}

/**
 * The state to decide the confirm with: GET /api/state read now, or null (= unknown, so the confirm is shown) when that
 * read fails or does not answer within `timeoutMs`. The cached state may be 5 s old and the TV may have started playing since.
 */
export async function stateForConfirm(status, timeoutMs = FRESH_STATE_MS) {
  if (!status || typeof status.refresh !== 'function') return null;
  let timer = null;
  const timeout = new Promise((resolve) => { timer = setTimeout(() => resolve(null), timeoutMs); });
  try {
    const fresh = await Promise.race([Promise.resolve(status.refresh()).catch(() => null), timeout]);
    return fresh && typeof fresh === 'object' ? fresh : null;
  } finally {
    clearTimeout(timer);
  }
}

/**
 * createTestButton({ctx, getAlarmId, label, onGone}) -> {el, update(), destroy()}.
 * getAlarmId() returns the saved alarm's id, or '' for an alarm that does not exist yet (the button is disabled then).
 * onGone() is called when the server says the alarm no longer exists.
 */
export function createTestButton({ ctx, getAlarmId, label = 'Test on TV', onGone }) {
  let busy = false;
  let timer = null;
  let destroyed = false;
  const button = h('button', { type: 'button', class: 'btn', onClick: () => run() }, label);
  const note = h('span', { class: 'hint test-note', id: `test-note-${nextNoteId++}`, hidden: true });
  const el = h('span', { class: 'test-wrap' }, button, note);

  function update() {
    if (destroyed) return;
    const id = getAlarmId();
    const state = ctx.status ? ctx.status.getState() : null;
    const available = testAvailability(state);
    const wait = id ? remainingSeconds(id) : 0;
    let reason = '';
    if (!id) reason = 'Save the alarm to test it.';
    else if (!available.ok) reason = available.reason;
    else if (wait > 0) reason = `Wait ${wait} ${wait === 1 ? 'second' : 'seconds'} before testing again.`;
    button.disabled = busy || Boolean(reason);
    button.textContent = wait > 0 && id ? `${label} (${wait})` : label;
    note.textContent = reason;
    note.hidden = !reason;
    if (reason) button.setAttribute('aria-describedby', note.id);
    else button.removeAttribute('aria-describedby');
    if (wait > 0 && timer === null) timer = setInterval(update, 1000);
    if (wait === 0 && timer !== null) {
      clearInterval(timer);
      timer = null;
    }
  }

  async function run() {
    const id = getAlarmId();
    if (!id || busy) return;
    busy = true;                                   // one test flow at a time, from the first tap to the answer
    update();
    try {
      const state = await stateForConfirm(ctx.status);
      if (destroyed) return;
      if (testConfirmNeeded(state)) {
        const yes = await ctx.confirm({ title: 'Test on the TV?', message: 'This will stop whatever is playing on the TV.', confirmLabel: 'Stop it and test', cancelLabel: 'Cancel' });
        if (!yes || destroyed) return;
      }
      await sendJson('POST', `/api/alarms/${encodeURIComponent(id)}/test`, {});
      cooldowns.set(id, Date.now() + TEST_RETRY_DEFAULT_S * 1000);   // the server refuses a second test for 5 s
      ctx.toast('Test alarm started on the TV.', 'ok');
    } catch (err) {
      if (!isUnauthorized(err)) {
        if (err && err.code === 'rate_limited') {
          const seconds = Math.ceil(err.retryAfter || TEST_RETRY_DEFAULT_S);
          cooldowns.set(id, Date.now() + seconds * 1000);
          ctx.toast(`A test alarm was just started. Try again in ${seconds} ${seconds === 1 ? 'second' : 'seconds'}.`, 'error');
        } else {
          ctx.toast(describeError(err), 'error');
        }
        if (err && err.status === 404 && typeof onGone === 'function') onGone();
      }
    } finally {
      busy = false;
      update();
      if (ctx.status && !destroyed) ctx.status.refresh();
    }
  }

  update();
  return {
    el,
    button,
    update,
    destroy() {
      destroyed = true;
      if (timer !== null) clearInterval(timer);
      timer = null;
    },
  };
}
