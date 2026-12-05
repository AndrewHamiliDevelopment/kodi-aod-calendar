// The token field of the Claude status panel. The token is write-only: the server never sends it back, so the field is never
// filled in, and this module keeps nothing of it. The text lives only in the password input; take() reads it at the moment
// of a request and wipe() empties the input. Nothing here writes it to an attribute, storage, the URL or a log.
//
// createTokenField({onChange, onReplace, onCancel, onClear}) -> {el, input, filled(), take(), wipe(), paint(state), focusEntry(), focusSaved()}.
// paint({mode, forced, note, error, busy}): mode 'saved' shows "A token is saved" with Replace and Clear; mode 'entry' shows the
// field (forced: the address changed, so a new token must be typed and there is no Cancel).
import { h } from './dom.js';

const ID = 'claude-token';

export function createTokenField({ onChange = () => {}, onReplace = () => {}, onCancel = () => {}, onClear = () => {} } = {}) {
  const input = h('input', {
    type: 'password', id: ID, name: ID, value: '', autocomplete: 'new-password', autocapitalize: 'off', spellcheck: 'false', maxlength: 600,
    'aria-describedby': `${ID}-hint ${ID}-note ${ID}-error`, onInput: () => onChange(),
  });
  const entryLabel = h('label', { for: ID }, 'Token');
  const savedLabel = h('span', { class: 'field-title', id: `${ID}-saved-title` }, 'Token');
  const savedText = h('p', { class: 'claude-token-saved', id: `${ID}-saved` }, 'A token is saved. It is never shown again.');
  const replaceBtn = h('button', { type: 'button', class: 'btn btn-small', 'aria-describedby': `${ID}-saved`, onClick: () => onReplace() }, 'Replace token');
  const clearBtn = h('button', { type: 'button', class: 'btn btn-small btn-danger', 'aria-describedby': `${ID}-saved`, onClick: () => onClear() }, 'Clear token');
  const cancelBtn = h('button', { type: 'button', class: 'btn btn-small', onClick: () => onCancel() }, 'Keep the saved token');
  const hint = h('p', { class: 'hint', id: `${ID}-hint` }, 'The token of the bridge (up to 512 characters, no spaces). It is sent to the bridge only, and it is never shown again.');
  const note = h('p', { class: 'field-warn', id: `${ID}-note`, hidden: true });
  const error = h('p', { class: 'field-error', id: `${ID}-error`, hidden: true });
  const saved = h('div', { class: 'claude-token-saved-row' }, savedLabel, savedText, h('div', { class: 'claude-token-actions' }, replaceBtn, clearBtn));
  const entry = h('div', { class: 'claude-token-entry' }, entryLabel, input, hint, h('div', { class: 'claude-token-actions' }, cancelBtn));
  const el = h('div', { class: 'field claude-token' }, saved, entry, note, error);

  return {
    el,
    input,
    /** Whether the field holds text (read from the input, not remembered). */
    filled: () => input.value.trim() !== '',
    /** The typed token, for one request. The caller must not keep it. */
    take: () => input.value.trim(),
    wipe() {
      input.value = '';
    },
    focusEntry: () => input.focus(),
    focusSaved: () => replaceBtn.focus(),
    paint({ mode, forced = false, note: hintText = '', error: text = '', busy = false }) {
      const showEntry = mode === 'entry';
      saved.hidden = showEntry;
      entry.hidden = !showEntry;
      cancelBtn.hidden = forced;
      if (!showEntry) input.value = '';                    // a token typed before the field was put away is not kept
      input.disabled = busy;
      replaceBtn.disabled = busy;
      clearBtn.disabled = busy;
      cancelBtn.disabled = busy;
      note.textContent = hintText;
      note.hidden = !hintText;
      error.textContent = text;
      error.hidden = !text;
      input.setAttribute('aria-invalid', text ? 'true' : 'false');
    },
  };
}
