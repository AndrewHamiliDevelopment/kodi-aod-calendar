// The "Create ASCII art" view of the picture picker: a monospace textarea, colour and size, a live canvas preview drawn
// with the same grid that is uploaded (ascii.js), and Save, which uploads the PNG. The typed text only ever goes to
// canvas.fillText (never into markup). The text is not stored on the server for template parameters (only the picture
// is), so the help text says that changing the art later means making a new one.
import { h } from './dom.js';
import { describeError, isUnauthorized } from './errors.js';
import { IMAGE_LIMITS, megabytes } from './limits.js';
import {
  asciiLayout, measureGlyphWidth, renderAscii, canvasToBlob, makeEnv, FONT_SIZES, DEFAULT_FONT_PX, MAX_CHARS, normalizeColor,
} from './ascii.js';
import { asciiUploadName } from './media_model.js';

export const PREVIEW_DELAY_MS = 150;

const SIZE_LABELS = { 16: '16 px small', 24: '24 px', 32: '32 px', 48: '48 px sharp' };

/**
 * props: {draft: {text, color, fontPx} (kept by the caller, edited in place), beginUpload(blob, filename, onProgress) ->
 * {promise, abort}, onSaved(entry), onBack(), env? (canvas factory for tests)}. Returns {el, focus(), destroy(), isBusy()}.
 */
export function createAsciiEditor({ draft, beginUpload, onSaved, onBack, env }) {
  const canvasEnv = makeEnv(env);
  let timer = null;
  let running = null;
  let saving = false;
  let destroyed = false;
  let leaving = false;

  const textarea = h('textarea', {
    id: 'ascii-text', class: 'ascii-text', rows: 8, wrap: 'off', spellcheck: 'false', autocomplete: 'off', autocapitalize: 'off',
    autocorrect: 'off', maxlength: MAX_CHARS, 'aria-describedby': 'ascii-help ascii-readout',
    onInput: () => { draft.text = textarea.value; schedule(); },
  });
  textarea.value = draft.text || '';
  const colorInput = h('input', { type: 'color', id: 'ascii-color', onInput: () => { draft.color = normalizeColor(colorInput.value); schedule(); } });
  colorInput.value = normalizeColor(draft.color).toLowerCase();
  const sizeSelect = h('select', { id: 'ascii-size', onChange: () => { draft.fontPx = Number(sizeSelect.value); schedule(); } },
    ...FONT_SIZES.map((px) => h('option', { value: px }, SIZE_LABELS[px] || `${px} px`)));
  sizeSelect.value = String(FONT_SIZES.includes(draft.fontPx) ? draft.fontPx : DEFAULT_FONT_PX);

  const readout = h('p', { id: 'ascii-readout', class: 'ascii-readout', role: 'status' });
  const problem = h('p', { class: 'field-error', role: 'alert', hidden: true });
  const stage = h('div', { class: 'ascii-stage', tabindex: '0', role: 'group', 'aria-label': 'Preview of the art (scrolls if it is large)' });
  const saveError = h('p', { class: 'field-error', role: 'alert', hidden: true });
  const progress = h('progress', { max: 100, value: 0, 'aria-label': 'Upload progress', hidden: true });
  const saveBtn = h('button', { type: 'button', class: 'btn btn-primary', onClick: () => save() }, 'Save and use');
  const backBtn = h('button', { type: 'button', class: 'btn', onClick: () => { leaving = true; if (running) running.abort(); else onBack(); } }, 'Back');

  const fontPx = () => (FONT_SIZES.includes(draft.fontPx) ? draft.fontPx : DEFAULT_FONT_PX);

  function layout() {
    return asciiLayout(draft.text, fontPx(), measureGlyphWidth(fontPx(), canvasEnv));
  }

  function renderPreview() {
    timer = null;
    if (destroyed) return;
    const info = layout();
    readout.textContent = info.cols && info.rows ? `${info.cols} x ${info.rows} characters, picture ${info.width} x ${info.height} pixels` : '0 x 0 characters';
    problem.hidden = info.ok || !(draft.text || '').trim();
    problem.textContent = info.ok ? '' : info.problem;
    saveBtn.disabled = !info.ok || saving;
    if (!info.ok) {
      stage.replaceChildren(h('p', { class: 'ascii-empty' }, 'The picture appears here.'));
      return;
    }
    const canvas = renderAscii(draft.text, { fontPx: fontPx(), color: draft.color }, canvasEnv);
    canvas.classList.add('ascii-canvas');
    canvas.setAttribute('role', 'img');
    canvas.setAttribute('aria-label', 'ASCII art preview');
    stage.replaceChildren(canvas);
  }

  function schedule() {
    saveError.hidden = true;
    if (timer !== null) clearTimeout(timer);
    timer = setTimeout(renderPreview, PREVIEW_DELAY_MS);
  }

  async function save() {
    if (saving) return;
    const info = layout();
    if (!info.ok) return;
    saving = true;
    saveBtn.disabled = true;
    saveError.hidden = true;
    try {
      const blob = await canvasToBlob(renderAscii(draft.text, { fontPx: fontPx(), color: draft.color }, canvasEnv));
      if (blob.size > IMAGE_LIMITS.maxBytes) throw new Error(`The picture is bigger than ${megabytes(IMAGE_LIMITS.maxBytes)}. Use fewer characters or a smaller text size.`);
      progress.hidden = false;
      progress.value = 0;
      running = beginUpload(blob, asciiUploadName(draft.text), (loaded, total) => { progress.value = total > 0 ? Math.round((loaded / total) * 100) : 0; });
      const entry = await running.promise;
      if (!destroyed) onSaved(entry);
    } catch (err) {
      if (!destroyed && !leaving && !isUnauthorized(err)) {
        saveError.textContent = describeError(err);
        saveError.hidden = false;
      }
    } finally {
      running = null;
      saving = false;
      if (!destroyed) {
        progress.hidden = true;
        renderPreview();
        if (leaving) onBack();
      }
    }
  }

  const el = h('div', { class: 'ascii-editor' },
    h('h2', { id: 'picker-title' }, 'Create ASCII art'),
    h('p', { id: 'ascii-help', class: 'hint' },
      'Paste or type your art. Every character takes one square of a fixed grid and is drawn in the colour you choose on a see-through background. '
      + 'The text itself is not kept, only the picture, so to change the art later make a new one.'),
    h('div', { class: 'field' }, h('label', { for: 'ascii-text' }, 'Your art'), textarea),
    h('div', { class: 'ascii-options' },
      h('div', { class: 'field' }, h('label', { for: 'ascii-color' }, 'Colour'), colorInput),
      h('div', { class: 'field' }, h('label', { for: 'ascii-size' }, 'Character size'), sizeSelect, h('p', { class: 'hint' }, 'Bigger characters give a sharper picture.'))),
    readout, problem, stage, saveError, progress,
    h('div', { class: 'dialog-actions' }, backBtn, saveBtn));

  renderPreview();

  return {
    el,
    focus: () => textarea.focus(),
    isBusy: () => saving,
    destroy() {
      destroyed = true;
      if (timer !== null) clearTimeout(timer);
      timer = null;
      if (running) running.abort();
    },
  };
}
