// The "Claude status" section of the Display tab: the settings of the Claude agent bridge (GET/PUT /api/claude-bridge), a
// connection check (POST /api/claude-bridge/test) and the poller's status, with its own Save and Discard like the music card.
//
// createClaudePanel({ctx, onSample, api, timers, now}) -> {el, load(), dirty(), destroy()}.
//  - The PUT is a merge: the body holds only what changed (claude_model.buildPutBody), `token` only when one was typed, and
//    never has_token or status. Changing the address asks for the token again (the server refuses it otherwise); clearing the
//    token of a bridge that is on is one request with enabled:false.
//  - The token is read from the password field when a request is made and the field is emptied after a Save: nothing here keeps
//    it, and no text shown to the user can contain it (claude_errors.scrub).
//  - onSample(id|null) tells the preview which sample strip to draw (null while the switch is off).
//  - `api` ({getJson, sendJson}) and `timers` ({setTimeout, clearTimeout}) can be replaced by tests.
import { h, clear } from './dom.js';
import { getJson, sendJson } from './api.js';
import { describeError, isUnauthorized } from './errors.js';
import { createTokenField } from './claude_token.js';
import { createClaudeForm } from './claude_form.js';
import { createStatusView } from './claude_status_view.js';
import { createConnectionTest } from './claude_test.js';
import { createRefresher } from './claude_refresh.js';
import { STRIP_SAMPLES, DEFAULT_SAMPLE } from './claude_strip_text.js';
import { mapSaveError } from './claude_errors.js';
import { panelContent } from './claude_layout.js';
import {
  fromServer, draftFrom, isDirty, checkDraft, checkToken, firstProblemField, buildPutBody, planCheck, clearTokenBody, needsTokenAgain,
} from './claude_model.js';

const PATH = '/api/claude-bridge';
const KEYS = { poll: 'poll_seconds', stale: 'stale_after_seconds' };

export function createClaudePanel({ ctx, onSample = () => {}, api = {}, timers = {}, now = () => new Date() } = {}) {
  const get = api.getJson || getJson;
  const send = api.sendJson || sendJson;
  let saved = null;
  let draft = null;
  let mode = 'loading';                       // loading | ready | failed
  let saving = false;
  let destroyed = false;
  let ticket = 0;
  let replacing = false;                      // the user chose "Replace token"
  let submitted = false;                      // a Save was tried: client-side problems show for every field
  let server = {};                            // field -> text of a refused request, until that field is edited
  let formError = '';
  let savedText = '';
  let statusProblem = '';
  let sample = DEFAULT_SAMPLE;

  const body = h('div', { class: 'claude-body' });
  const el = h('section', { class: 'claude-card', 'aria-labelledby': 'claude-title' }, h('h2', { id: 'claude-title' }, 'Claude status'), body);
  const form = createClaudeForm({ onEdit: (key, value) => edit(key, value) });
  const token = createTokenField({
    onChange: () => touch('token'),
    onReplace: () => { replacing = true; refresh(); token.focusEntry(); },
    onCancel: () => { replacing = false; touch('token'); token.focusSaved(); },
    onClear: () => clearToken(),
  });
  const statusView = createStatusView({ onRetry: () => refresher.now() });
  const refresher = createRefresher({
    fetchStatus: () => get(PATH),
    onData: (data) => { if (saving || destroyed) return; statusProblem = ''; saved.status = fromServer(data).status; paintStatus(); },
    onError: (err) => { if (destroyed || isUnauthorized(err)) return; statusProblem = describeError(err); paintStatus(); },
    ...timers,
  });
  const checker = createConnectionTest({
    prepare: () => planCheck(saved, draft, token.take()),
    send: (request) => send('POST', `${PATH}/test`, request),
    onInvalid: (field, text) => { server[field] = text; refresh(); form.focus(field); if (field === 'token') token.focusEntry(); },
    isLocked: () => saving,
    ...timers,
  });

  const lock = h('fieldset', { class: 'lock' });
  const formErrorEl = h('p', { class: 'notice notice-error', role: 'alert', tabindex: '-1', hidden: true });
  const stateText = h('span', { class: 'bar-state', role: 'status', tabindex: '-1' });
  const discardBtn = h('button', { type: 'button', class: 'btn', onClick: () => discard() }, 'Discard');
  const saveBtn = h('button', { type: 'submit', class: 'btn btn-primary' }, 'Save');
  const sampleSelect = h('select', { id: 'claude-sample', onChange: (event) => { sample = event.target.value; report(); } },
    ...STRIP_SAMPLES.map((entry) => h('option', { value: entry.id }, entry.label)));

  const dirty = () => !destroyed && mode === 'ready' && isDirty(saved, draft, token.filled());
  const report = () => onSample(mode === 'ready' && draft.enabled ? sample : null);
  const tokenMode = () => (!saved.hasToken || replacing || needsTokenAgain(saved, draft) ? 'entry' : 'saved');

  function clientProblems() {
    const found = checkDraft(saved, draft, token.filled());
    const format = checkToken(token.take());
    if (format) found.token = format;
    return found;
  }

  function refresh() {
    if (destroyed || mode !== 'ready') return;
    const problems = { ...(submitted ? clientProblems() : {}), ...server };
    form.paint(problems);
    const again = needsTokenAgain(saved, draft);
    token.paint({
      mode: tokenMode(), forced: !saved.hasToken || again, busy: saving, error: problems.token || '',
      note: again && !token.filled() && !problems.token ? 'The address changed, so enter the token again. The saved token is never sent to a new address.' : '',
    });
    formErrorEl.hidden = !formError;
    formErrorEl.textContent = formError;
    const changed = dirty();
    stateText.textContent = changed ? 'Unsaved changes. Save to apply them.' : savedText || 'No unsaved changes';
    stateText.classList.toggle('is-dirty', changed);
    stateText.classList.toggle('is-saved', !changed && Boolean(savedText));
    discardBtn.disabled = !changed || saving;
    saveBtn.disabled = !changed || saving;
    checker.update();
  }

  function paintStatus() {
    statusView.set({ status: saved ? saved.status : null, settings: saved || { pollSeconds: 5, staleSeconds: 30 }, problem: statusProblem, now: now() });
  }

  function touch(field) {                       // the user changed `field`: its refused-request message no longer applies
    delete server[field];
    formError = '';
    savedText = '';
    refresh();
    report();
  }

  function edit(key, value) {
    if (saving || mode !== 'ready') return;
    draft[key] = value;
    touch(KEYS[key] || key);
  }

  function focusProblem(field) {
    if (field === 'token') token.focusEntry();
    else if (field === 'form') formErrorEl.focus();
    else form.focus(field);
  }

  function discard() {
    if (saving || !dirty()) return;
    draft = draftFrom(saved);
    token.wipe();
    replacing = false;
    submitted = false;
    server = {};
    formError = '';
    savedText = '';
    form.sync(draft);
    refresh();
    report();
  }

  // --- requests -----------------------------------------------------------------------------------------------

  async function submit(request, secrets, kind) {
    const fromSave = Boolean(globalThis.document) && globalThis.document.activeElement === saveBtn;
    let ok = false;
    saving = true;
    lock.disabled = true;
    formError = '';
    savedText = '';
    server = {};
    refresh();
    try {
      const answer = await send('PUT', PATH, request);
      if (destroyed) return;
      const wasEnabled = saved.enabled;
      saved = fromServer(answer);
      if (kind !== 'clear') draft = draftFrom(saved);
      else if (wasEnabled) draft.enabled = false;               // the request turned it off with the token
      token.wipe();
      replacing = false;
      submitted = false;
      savedText = kind === 'clear' ? `Token cleared.${wasEnabled ? ' Claude status is off until you turn it on again with a new token.' : ''}` : 'Saved.';
      form.sync(draft);
      statusProblem = '';
      paintStatus();
      refresher.now({ follow: 4 });
      ok = true;
    } catch (err) {
      if (destroyed || isUnauthorized(err)) return;
      const found = mapSaveError(err, secrets);
      if (found.field === 'form') formError = found.text;
      else server[found.field] = found.text;
      submitted = true;
    } finally {
      saving = false;
      lock.disabled = false;
      if (!destroyed) {
        refresh();
        report();
        if (ok && kind === 'clear') token.focusEntry();
        else if (ok && fromSave) stateText.focus();
        else if (!ok) focusProblem(formError ? 'form' : firstProblemField(server) || 'form');
      }
    }
  }

  async function save() {
    if (!dirty() || saving) return;
    submitted = true;
    const first = firstProblemField(clientProblems());
    if (first) {
      refresh();
      focusProblem(first);
      return;
    }
    const typed = token.take();
    await submit(buildPutBody(saved, draft, typed), [typed], 'save');
  }

  async function clearToken() {
    if (saving || mode !== 'ready') return;
    const message = saved.enabled ? 'The saved token is removed and Claude status is turned off, because it cannot run without a token. You can enter a token again later.' : 'The saved token is removed.';
    const yes = await ctx.confirm({ title: 'Clear the saved token?', message, confirmLabel: 'Clear token', cancelLabel: 'Keep it' });
    if (yes && !destroyed) await submit(clearTokenBody(saved), [], 'clear');
  }

  // --- views and loading --------------------------------------------------------------------------------------

  function showReady(answer) {
    mode = 'ready';
    const { enabled, url, poll_seconds: poll, stale_after_seconds: stale } = form.fields;
    clear(lock).append(enabled, url, token.el, poll, stale, checker.el);
    const actions = h('div', { class: 'music-actions claude-actions' }, stateText, h('span', { class: 'bar-buttons' }, discardBtn, saveBtn));
    clear(body).append(...panelContent({
      form: h('form', { id: 'claude-form', novalidate: true, onSubmit: (event) => { event.preventDefault(); save(); } }, lock, formErrorEl, actions),
      status: statusView.el,
      sampleSelect,
    }));
    form.sync(draft);
    refresh();
    paintStatus();
    report();
    refresher.start({ seed: answer });                           // the load just read the status: the next look is an interval away
  }

  async function load() {
    const mine = ++ticket;
    mode = 'loading';
    refresher.stop();
    clear(body).append(h('p', { class: 'loading' }, 'Loading Claude status...'));
    report();
    try {
      const data = await get(PATH);
      if (destroyed || mine !== ticket) return;
      saved = fromServer(data);
      draft = draftFrom(saved);
      replacing = false;
      submitted = false;
      server = {};
      showReady(data);
    } catch (err) {
      if (destroyed || mine !== ticket) return;
      mode = 'failed';
      clear(body).append(
        h('p', { class: 'notice notice-error', role: 'alert' }, `Could not load the Claude status settings. ${describeError(err)}`),
        h('button', { type: 'button', class: 'btn', onClick: () => load() }, 'Retry'));
      report();
    }
  }

  const onVisibility = () => {
    if (mode !== 'ready') return;
    if (globalThis.document.hidden) refresher.pause();
    else refresher.now();
  };
  if (globalThis.document) globalThis.document.addEventListener('visibilitychange', onVisibility);

  return {
    el,
    load,
    dirty,
    destroy() {
      destroyed = true;
      ticket += 1;
      refresher.stop();
      checker.destroy();
      token.wipe();
      if (globalThis.document) globalThis.document.removeEventListener('visibilitychange', onVisibility);
    },
  };
}
