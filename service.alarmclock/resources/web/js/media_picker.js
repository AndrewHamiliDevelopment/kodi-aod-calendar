// The picture picker: an in-page <dialog> that lists the uploaded pictures (ASCII art and photos in two sections), lets
// the user choose one (or None), upload a new one (shrunk first, see images.js, with progress and Cancel), delete one, or
// open the ASCII art editor. Picture names are user text: they only ever reach the page through h() (textContent).
//
// openMediaPicker(options) -> {close()}. options:
//   ctx            {toast, confirm}
//   kind           'image' | 'ascii' (which list comes first, and whether uploads are named as art)
//   currentId      the id now chosen ('' for none)
//   getList()/setList(list)   the shared media list (GET /api/media)
//   getTemplates() the describe() list (to find where a picture is used)
//   getDraft()     the current draft of GET /api/aod (a picture used by it makes the delete warning stronger)
//   onChoose(id)   '' for None; called once, just before the dialog closes
//   onDeleted(id)  called after the server deleted a picture (the caller clears it from its draft)
//   onClosed()     called once when the dialog is gone (however it closed)
//   opener         the button that opened it: focus goes back there when the dialog closes
import { h, clear } from './dom.js';
import { getJson, sendJson, putRawXhr } from './api.js';
import { describeError, isUnauthorized } from './errors.js';
import { IMAGE_LIMITS, UPLOAD_TIMEOUT_MS, megabytes } from './limits.js';
import { prepareImage } from './images.js';
import { createAsciiEditor } from './ascii_editor.js';
import { newAsciiDraft } from './ascii.js';
import { chooseFocus } from './focus_model.js';
import { pickerSections, uploadName, referencesMedia, deleteMessage, quotaLine, quotaProblem, withEntry, sameList } from './media_model.js';
import { createUploader } from './media_upload.js';
import { formatBytes } from './upload.js';

const ACCEPT = 'image/png,image/jpeg,image/webp';

export function openMediaPicker({ ctx, kind, currentId, getList, setList, getTemplates, getDraft, onChoose, onDeleted, onClosed, opener }) {
  const dialog = h('dialog', { class: 'dialog picker', 'aria-labelledby': 'picker-title' });
  const deleting = new Set();
  const asciiDraft = newAsciiDraft();
  const up = { attempt: null, progress: 0, error: '' };       // attempt: the upload attempt the page is showing (see media_upload.js)
  let editor = null;
  let closed = false;
  let finishing = false;
  let focusAfter = null;

  const progressEl = h('progress', { max: 100, value: 0, 'aria-label': 'Upload progress' });
  const progressText = h('span', { class: 'progress-text', role: 'status' });

  // --- network -----------------------------------------------------------------------------------------------

  function beginUpload(blob, filename, onProgress) {
    const problem = quotaProblem(getList(), blob.size);
    if (problem) {
      const error = new Error(problem);
      return { promise: Promise.reject(error), abort() {} };
    }
    return putRawXhr(`/api/media/${encodeURIComponent(filename)}`, blob, blob.type, { timeoutMs: UPLOAD_TIMEOUT_MS, onProgress });
  }

  // true when the list was refreshed; on a failure the cached list stays and up.error says why
  async function reload() {
    try {
      const list = await getJson('/api/media');
      if (closed) return false;
      setList(Array.isArray(list) ? list.filter((item) => item && typeof item.id === 'string') : []);
      return true;
    } catch (err) {
      if (!isUnauthorized(err) && !closed) up.error = `Could not refresh the list. ${describeError(err)}`;
      return false;
    }
  }

  // shown at once from the cached list; the fresh list replaces it (focus stays where it was) only when it differs
  async function refreshOnOpen() {
    const shown = getList();
    const ok = await reload();
    if (closed || editor) return;                           // never rebuild under the ASCII editor
    if (!ok || !sameList(shown, getList())) rerender();
  }

  // an uploaded picture is chosen even if the refresh after it fails: its own answer goes into the local list first
  async function chooseUploaded(entry) {
    setList(withEntry(getList(), entry));
    if (!(await reload()) && !closed) ctx.toast('The picture was uploaded, but the list could not be refreshed.', 'info');
    choose(entry.id);
  }

  function choose(id) {
    if (closed || finishing) return;
    finishing = true;
    onChoose(id);
    close();
  }

  const uploader = createUploader({
    prepare: (file) => prepareImage(file),
    begin: (prepared, file, onProgress) => {
      const handle = beginUpload(prepared.blob, uploadName(file.name, prepared.blob.type, { ascii: kind === 'ascii' }), onProgress);
      Promise.resolve().then(() => { if (!closed && up.attempt) renderList(); });   // preparing -> uploading: show the progress bar
      return handle;
    },
  });

  async function uploadPicked(file) {
    if (!file || up.attempt) return;
    up.error = '';
    up.progress = 0;
    const attempt = uploader.start(file, {
      onProgress: (loaded, total) => {
        if (up.attempt !== attempt) return;
        up.progress = total > 0 ? Math.min(100, Math.round((loaded / total) * 100)) : 0;
        updateProgress();
      },
    });
    up.attempt = attempt;
    renderList();
    let result = null;
    try {
      result = await attempt.promise;
    } catch (err) {
      if (up.attempt === attempt && !closed && !isUnauthorized(err)) up.error = describeError(err);
    }
    if (up.attempt !== attempt) return;                     // cancelled meanwhile: the page already moved on (maybe to a newer attempt)
    up.attempt = null;
    if (closed) return;
    if (!result || !result.entry || typeof result.entry.id !== 'string') {
      renderList();
      return;
    }
    const { prepared } = result;
    if (prepared.resized) ctx.toast(`The picture was made smaller (${prepared.originalWidth} x ${prepared.originalHeight} to ${prepared.width} x ${prepared.height}).`, 'info');
    await chooseUploaded(result.entry);
  }

  async function remove(item) {
    if (deleting.has(item.id)) return;
    deleting.add(item.id);                                  // before the first await: a double tap gives one dialog and one DELETE
    let deleted = false;
    const before = pickerSections(getList(), kind, '').sections.flatMap((s) => s.items.map((i) => i.id));
    try {
      let saved = null;
      try {
        saved = await getJson('/api/aod');                  // fresh, so the warning reflects what the TV is set to now
      } catch (err) {
        if (!isUnauthorized(err)) up.error = `Could not check where this picture is used. ${describeError(err)}`;
        return;
      }
      const inUse = referencesMedia(saved, item.id, getTemplates()) || referencesMedia(getDraft(), item.id, getTemplates());
      const yes = await ctx.confirm({ title: 'Delete this picture?', message: deleteMessage(item.name, inUse), confirmLabel: 'Delete', cancelLabel: 'Keep it' });
      if (!yes || closed) return;
      await sendJson('DELETE', `/api/media/${encodeURIComponent(item.id)}`);
      deleted = true;
      if (item.id === currentId) currentId = '';            // the None marker moves here, no "was deleted" notice
      onDeleted(item.id);
      ctx.toast('Picture deleted.', 'ok');
    } catch (err) {
      if (!isUnauthorized(err)) {
        if (err && err.status === 404) deleted = true;      // already gone: refresh the list
        up.error = err && err.status === 404 ? 'That picture was already deleted. The list was refreshed.' : describeError(err);
      }
    } finally {
      deleting.delete(item.id);
    }
    if (closed) return;
    if (deleted) await reload();
    focusAfter = { want: { id: item.id, control: 'use' }, before };
    renderList();
  }

  // --- list view ---------------------------------------------------------------------------------------------

  function updateProgress() {
    progressEl.value = up.progress;
    progressText.textContent = `${up.progress}%`;
  }

  const thumb = (id) => h('img', { class: 'picker-thumb', src: `/api/media/${encodeURIComponent(id)}`, alt: '', width: 64, height: 36, loading: 'lazy' });

  function itemRow(item) {
    const detail = `${formatBytes(item.size)}`;
    return h('li', { class: 'picker-item' },
      h('button', { type: 'button', class: 'picker-use', 'data-media-id': item.id, 'data-control': 'use', 'aria-current': item.selected ? 'true' : null, onClick: () => choose(item.id) },
        thumb(item.id),
        h('span', { class: 'picker-text' }, h('span', { class: 'picker-name' }, item.name || 'Unnamed image'), h('span', { class: 'hint' }, `${detail}${item.selected ? ', chosen now' : ''}`))),
      h('button', { type: 'button', class: 'btn btn-small btn-danger', 'data-control': 'delete', 'data-media-id': item.id, 'aria-label': `Delete ${item.name || 'this picture'}`, disabled: deleting.has(item.id), onClick: () => remove(item) }, 'Delete'));
  }

  function uploadBox() {
    const phase = up.attempt ? up.attempt.phase : null;
    const busy = phase === 'preparing' || phase === 'uploading';
    const input = h('input', { type: 'file', id: 'picker-file', accept: ACCEPT, disabled: busy,
      onChange: (event) => { const file = event.target.files && event.target.files[0]; event.target.value = ''; uploadPicked(file); } });
    const box = h('div', { class: 'picker-upload' },
      h('div', { class: 'field' }, h('label', { for: 'picker-file' }, 'Add a picture from this device'), input,
        h('p', { class: 'hint' }, `PNG, JPG or WebP. Big pictures are made smaller here first (at most 1920 x 1080), up to ${megabytes(IMAGE_LIMITS.maxBytes)} each.`)));
    if (phase === 'preparing') {
      box.append(h('p', { class: 'hint', role: 'status' }, 'Preparing the picture...'),
        h('button', { type: 'button', class: 'btn', onClick: () => { const attempt = up.attempt; up.attempt = null; attempt.cancel(); renderList(); } }, 'Cancel'));   // free for a new pick at once
    }
    if (phase === 'uploading') {
      updateProgress();
      box.append(h('div', { class: 'progress-row' }, progressEl, progressText),
        h('button', { type: 'button', class: 'btn', onClick: () => up.attempt && up.attempt.cancel() }, 'Cancel upload'));
    }
    if (up.error) box.append(h('p', { class: 'field-error', role: 'alert' }, up.error));
    return box;
  }

  function renderList() {
    if (closed) return;
    if (editor) { editor.destroy(); editor = null; }
    const info = pickerSections(getList(), kind, currentId);
    const sections = info.sections.map((section) => h('section', { class: 'picker-section', 'aria-labelledby': `picker-${section.id}` },
      h('h3', { id: `picker-${section.id}` }, section.title),
      section.items.length ? h('ul', { class: 'picker-list' }, ...section.items.map(itemRow)) : h('p', { class: 'hint' }, section.id === 'ascii' ? 'No ASCII art yet.' : 'No photos yet.')));
    const none = h('button', { type: 'button', class: 'picker-use picker-none', 'data-control': 'use', 'aria-current': info.noneSelected ? 'true' : null, onClick: () => choose('') },
      h('span', { class: 'picker-text' }, h('span', { class: 'picker-name' }, 'None'), h('span', { class: 'hint' }, 'Show no picture')));
    const parts = [
      h('h2', { id: 'picker-title' }, kind === 'ascii' ? 'Choose ASCII art' : 'Choose a picture'),
      info.missing ? h('p', { class: 'notice' }, 'The picture chosen before was deleted. Pick another, or None.') : null,
      none, ...sections, uploadBox(),
      kind === 'ascii' ? h('button', { type: 'button', class: 'btn btn-primary picker-create', id: 'picker-create', onClick: () => showEditor() }, 'Create ASCII art') : null,
      h('p', { class: 'hint' }, quotaLine(getList())),
      h('div', { class: 'dialog-actions' }, h('button', { type: 'button', class: 'btn', id: 'picker-close', onClick: () => close() }, 'Close')),
    ];
    clear(dialog).append(...parts.filter(Boolean));          // native append() would print a null as the text "null"
    restoreFocus();
  }

  // a redraw that keeps keyboard focus on the same control (by id or media id) when it still exists
  function rerender() {
    const active = dialog.contains(document.activeElement) ? document.activeElement : null;
    const want = active ? { id: active.dataset.mediaId || '', control: active.dataset.control || '', elId: active.id, none: active.classList.contains('picker-none') } : null;
    renderList();
    if (!want) return;
    let selector = null;
    if (want.elId) selector = `#${CSS.escape(want.elId)}`;
    else if (want.none) selector = '.picker-none';
    else if (want.id) selector = `[data-control="${want.control}"][data-media-id="${CSS.escape(want.id)}"]`;
    const el = selector && dialog.querySelector(selector);
    if (el) el.focus();
  }

  function restoreFocus() {
    if (!focusAfter) return;
    const { want, before } = focusAfter;
    focusAfter = null;
    const after = [...dialog.querySelectorAll('.picker-use[data-media-id]')].map((el) => el.dataset.mediaId);
    const target = chooseFocus(after, want, before);
    const button = target && target.id ? dialog.querySelector(`.picker-use[data-media-id="${CSS.escape(target.id)}"]`) : null;
    (button || dialog.querySelector('#picker-file') || dialog.querySelector('#picker-close')).focus();
  }

  // --- ASCII editor view ---------------------------------------------------------------------------------------

  function showEditor() {
    editor = createAsciiEditor({
      draft: asciiDraft,
      beginUpload,
      onSaved: (entry) => chooseUploaded(entry),
      onBack: () => { renderList(); const create = dialog.querySelector('#picker-create'); if (create) create.focus(); },
    });
    clear(dialog).append(editor.el);
    editor.focus();
  }

  // --- dialog lifecycle ----------------------------------------------------------------------------------------

  function close() {
    if (closed) return;
    if (dialog.open) dialog.close(); else cleanup();
  }

  function cleanup() {
    if (closed) return;
    closed = true;
    if (up.attempt) up.attempt.cancel();
    if (editor) editor.destroy();
    editor = null;
    dialog.remove();
    if (onClosed) onClosed();
    if (opener && opener.isConnected) opener.focus();
  }

  dialog.addEventListener('close', cleanup);
  // Escape in the editor goes back to the list first (the text is kept). keydown is handled as well as `cancel`: a browser only
  // lets `cancel` be prevented after a user gesture, but preventing the Escape keydown always stops the close.
  const backToList = () => {
    if (editor.isBusy()) return;
    renderList();
    const create = dialog.querySelector('#picker-create');
    if (create) create.focus();
  };
  dialog.addEventListener('keydown', (event) => {
    if (event.key === 'Escape' && editor) {
      event.preventDefault();
      backToList();
    }
  });
  dialog.addEventListener('cancel', (event) => {
    if (editor) event.preventDefault();
  });
  document.body.append(dialog);
  renderList();
  dialog.showModal();
  const current = dialog.querySelector('.picker-use[aria-current="true"]') || dialog.querySelector('.picker-use');
  if (current) current.focus();
  refreshOnOpen();
  return { close };
}
