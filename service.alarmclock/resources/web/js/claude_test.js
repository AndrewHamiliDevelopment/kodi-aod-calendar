// "Check connection": one real check of the bridge with what is in the form (POST /api/claude-bridge/test), saved or not.
// The button is off while a check runs (the server allows one at a time: 409) and for 2 s after one ends (one per 2 s: 429),
// longer when the server says so (Retry-After, with a countdown). The answer is announced in a polite live region.
// createConnectionTest({prepare, send, onInvalid, isLocked}) -> {el, button, update(), destroy()}.
//   prepare() -> {ok: true, body, secrets} | {ok: false, field, text}: reads the form at the click. `secrets` holds the typed
//   token for the length of the request only (it is used to keep it out of error text, then dropped).
//   send(body) -> Promise<answer>; onInvalid(field, text): a problem that belongs to a field of the form.
import { h, clear } from './dom.js';
import { describeTest } from './claude_status_text.js';
import { describeTestError } from './claude_errors.js';
import { isUnauthorized } from './errors.js';

export const GAP_SECONDS = 2;

export function createConnectionTest({
  prepare, send, onInvalid = () => {}, isLocked = () => false,
  setTimeout: setT = globalThis.setTimeout.bind(globalThis), clearTimeout: clearT = globalThis.clearTimeout.bind(globalThis),
}) {
  let busy = false;
  let cooling = 0;                           // seconds left before the next check may start
  let showCount = false;                     // the countdown is written on the button (a 429), not only a short silent pause
  let timer = null;
  let destroyed = false;

  const button = h('button', { type: 'button', class: 'btn', 'aria-describedby': 'claude-test-result', onClick: () => run() }, 'Check connection');
  const result = h('div', { class: 'claude-test-result', id: 'claude-test-result', role: 'status' });
  const el = h('div', { class: 'claude-test' }, button, result);

  function show(tone, headline, lines = []) {
    clear(result);
    if (!headline) return;
    result.append(h('p', { class: `claude-test-headline claude-tone-${tone}` }, headline), ...lines.map((line) => h('p', { class: 'hint' }, line)));
  }

  function update() {
    if (destroyed) return;
    button.disabled = busy || cooling > 0 || isLocked();
    button.textContent = busy ? 'Checking...' : showCount && cooling > 0 ? `Check connection (${cooling})` : 'Check connection';
  }

  function cool(seconds, visible) {
    cooling = Math.max(cooling, seconds);
    showCount = showCount || visible;
    if (timer === null) timer = setT(tick, 1000);
  }

  function tick() {
    timer = null;
    cooling -= 1;
    if (cooling > 0) timer = setT(tick, 1000);
    else showCount = false;
    update();
  }

  async function run() {
    if (busy || cooling > 0 || isLocked()) return;
    const plan = prepare();
    if (!plan.ok) {
      show('error', plan.text);
      onInvalid(plan.field, plan.text);
      return;
    }
    busy = true;
    update();
    show('quiet', 'Checking the bridge...');
    try {
      const words = describeTest(await send(plan.body));
      if (!destroyed) show(words.tone, words.headline, words.lines);
    } catch (err) {
      if (destroyed) return;
      if (isUnauthorized(err)) {
        show('quiet', '');
        return;
      }
      const found = describeTestError(err, plan.secrets);
      show('error', found.text);
      if (found.kind === 'invalid' && found.field !== 'form') onInvalid(found.field, found.text);
      if (found.kind === 'rate_limited') cool(found.retryAfter, true);
    } finally {
      busy = false;
      if (!destroyed) {
        cool(GAP_SECONDS, false);
        update();
      }
    }
  }

  update();
  return {
    el,
    button,
    update,
    destroy() {
      destroyed = true;
      if (timer !== null) clearT(timer);
      timer = null;
    },
  };
}
