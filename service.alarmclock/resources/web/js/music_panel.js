// The "Music playback" section of the Display tab: three add-on settings with their own Save and Discard.
//
// createMusicPanel({onChange}) -> {el, load(), dirty(), destroy()}. GET/PUT /api/music; the PUT body holds exactly the three
// keys. It has its own draft, dirty state and error text, and it never touches the display draft or the TV preview of
// the display (those live in display.js). `onChange(options|null)` reports the draft to the preview, which draws the
// sample band from it (null: nothing to show). A 503 `unavailable` on load hides the controls; any failed save (422, 500, 503) keeps the draft and the controls.
import { h, clear } from './dom.js';
import { getJson, sendJson } from './api.js';
import { isUnauthorized } from './errors.js';
import { OPTIONS, MUSIC_KEYS, fromServer, isDirty, toBody, isUnavailable, describeMusicError, saveFailureText, focusAfterSave } from './music_model.js';

const SUB_KEYS = ['music_show_now_playing', 'music_show_cover_art'];
const BAND_HELP = 'In Custom mode a picture that covers the bottom-left corner hides the band.';
const SUB_NOTE = 'These two options only apply while the clock is shown during music. Turn on “Show the clock while music is playing” to change them. Your choices are kept.';

export function createMusicPanel({ onChange = () => {} } = {}) {
  let saved = null;
  let draft = null;
  let mode = 'loading';                       // loading | ready | unavailable | failed
  let saving = false;
  let destroyed = false;
  let savedNote = false;
  let formError = '';
  let ticket = 0;
  const refreshers = [];

  const title = h('h2', { id: 'music-title' }, 'Music playback');
  const body = h('div', { class: 'music-body' });
  const el = h('section', { class: 'music-card', 'aria-labelledby': 'music-title' }, title, body);

  const options = () => (draft ? Object.fromEntries(MUSIC_KEYS.map((key) => [key, draft[key]])) : null);
  const dirty = () => !destroyed && mode === 'ready' && isDirty(saved, draft);
  const report = () => onChange(mode === 'ready' ? options() : null);

  function edit(key, value) {
    if (saving || mode !== 'ready') return;
    draft[key] = value;
    savedNote = false;
    formError = '';
    refresh();
    report();
  }

  // --- the ready view -----------------------------------------------------------------------------------------

  const lock = h('fieldset', { class: 'lock' });
  const formErrorEl = h('p', { class: 'notice notice-error', role: 'alert', tabindex: '-1', hidden: true });
  const partialEl = h('p', { class: 'hint', hidden: true }, 'Some values could not be read and show their defaults.');
  const subNote = h('p', { class: 'hint music-sub-note', id: 'music-sub-note' }, SUB_NOTE);
  const bandHelp = h('p', { class: 'hint music-band-help' }, BAND_HELP);
  const stateText = h('span', { class: 'bar-state', role: 'status', tabindex: '-1' });
  const discardBtn = h('button', { type: 'button', class: 'btn', onClick: () => discard() }, 'Discard');
  const saveBtn = h('button', { type: 'submit', class: 'btn btn-primary' }, 'Save');
  const actions = h('div', { class: 'music-actions' }, stateText, h('span', { class: 'bar-buttons' }, discardBtn, saveBtn));

  function toggle(option) {
    const id = `music-${option.key}`;
    const sub = SUB_KEYS.includes(option.key);
    const input = h('input', { type: 'checkbox', role: 'switch', id, 'aria-describedby': sub ? `${id}-hint music-sub-note` : `${id}-hint`,
      onChange: (event) => edit(option.key, event.target.checked) });
    refreshers.push(() => {
      input.checked = Boolean(draft[option.key]);
      input.disabled = sub && !draft.aod_during_music;
    });
    return h('div', { class: 'field field-check' }, h('label', { class: 'check', for: id }, input, h('span', {}, option.label)),
      h('p', { class: 'hint', id: `${id}-hint` }, option.hint));
  }

  function refresh() {
    if (destroyed || mode !== 'ready') return;
    for (const run of refreshers) run();
    subNote.hidden = Boolean(draft.aod_during_music);
    partialEl.hidden = !saved.partial;
    formErrorEl.hidden = !formError;
    formErrorEl.textContent = formError;
    const changed = dirty();
    stateText.textContent = changed ? 'Unsaved changes. Save to apply them on the TV.' : savedNote ? 'Saved. The TV picks the change up within a few seconds.' : 'No unsaved changes';
    stateText.classList.toggle('is-dirty', changed);
    stateText.classList.toggle('is-saved', !changed && savedNote);
    discardBtn.disabled = !changed || saving;
    saveBtn.disabled = !changed || saving;
  }

  function adopt(data) {
    saved = fromServer(data);
    draft = { ...saved };
  }

  function showReady() {
    mode = 'ready';
    refreshers.length = 0;
    clear(lock).append(...OPTIONS.map(toggle), subNote, bandHelp);
    // the error sits right above the buttons the user just pressed, so it is in view when a Save fails
    clear(body).append(partialEl,
      h('form', { id: 'music-form', novalidate: true, onSubmit: (event) => { event.preventDefault(); save(); } }, lock, formErrorEl, actions));
    refresh();
    report();
  }

  function discard() {
    if (saving || !dirty()) return;
    draft = { ...saved };
    formError = '';
    savedNote = false;
    refresh();
    report();
  }

  function showUnavailable(err) {
    mode = 'unavailable';
    clear(body).append(h('p', { class: 'notice', role: 'status' }, describeMusicError(err)));
    report();
  }

  async function save() {
    if (!dirty() || saving) return;
    const fromSave = document.activeElement === saveBtn;   // a keyboard user pressed Save: focus must not fall to <body>
    let ok = false;
    saving = true;
    lock.disabled = true;
    formError = '';
    savedNote = false;
    refresh();
    const sent = toBody(draft);
    try {
      const response = await sendJson('PUT', '/api/music', sent);
      if (destroyed) return;
      const answer = fromServer(response);
      adopt(answer.partial ? sent : response);
      savedNote = true;
      ok = true;
    } catch (err) {
      if (destroyed || isUnauthorized(err)) return;
      formError = saveFailureText(err);          // any failure, a 503 too: the draft and the controls stay as they are
    } finally {
      saving = false;
      lock.disabled = false;
      if (!destroyed) {
        refresh();
        report();
        const where = focusAfterSave(fromSave, ok);
        if (where === 'status') stateText.focus();
        else if (where === 'error') formErrorEl.focus();
      }
    }
  }

  // --- loading ------------------------------------------------------------------------------------------------

  async function load() {
    const mine = ++ticket;
    mode = 'loading';
    clear(body).append(h('p', { class: 'loading' }, 'Loading music options...'));
    report();
    try {
      const data = await getJson('/api/music');
      if (destroyed || mine !== ticket) return;
      savedNote = false;
      formError = '';
      adopt(data);
      showReady();
    } catch (err) {
      if (destroyed || mine !== ticket) return;
      if (isUnavailable(err)) {
        showUnavailable(err);
        return;
      }
      mode = 'failed';
      clear(body).append(
        h('p', { class: 'notice notice-error', role: 'alert' }, `Could not load the music options. ${describeMusicError(err)}`),
        h('button', { type: 'button', class: 'btn', onClick: () => load() }, 'Retry'));
      report();
    }
  }

  return {
    el,
    load,
    dirty,
    destroy() {
      destroyed = true;
      ticket += 1;
    },
  };
}
