// The Sounds tab: upload (checked here first, previewed locally, with progress and Cancel), list, preview, rename, delete.
//
// Tab contract (see tabs.js): mount(container, ctx), unmount(), canLeave(). Sound names and file names are server or
// user text and only ever reach the page through h() (textContent). Object URLs of the local preview are always revoked.
import { h, clear } from './dom.js';
import { getJson, sendJson, putRawXhr } from './api.js';
import { describeError, isUnauthorized } from './errors.js';
import { SOUND_LIMITS, NAME_MAX, UPLOAD_TIMEOUT_MS, megabytes } from './limits.js';
import { checkUploadFile, formatBytes } from './upload.js';
import { createObjectUrlHolder } from './object_url.js';
import { affectedAlarms, deleteMessage, quotaText, quotaProblem, checkRename } from './sound_model.js';

let current = null;

export async function mount(container, ctx) {
  unmount();
  current = createSounds(container, ctx);
  await current.load();
}

export function unmount() {
  if (current) current.destroy();
  current = null;
}

export async function canLeave() {
  return current ? current.canLeave() : true;
}

const typeLabel = (sound) => (sound.type === 'audio/mpeg' ? 'MP3' : sound.type === 'audio/wav' ? 'WAV' : 'Audio');

function createSounds(container, ctx) {
  let sounds = [];
  let destroyed = false;
  let renaming = null;                   // id of the sound being renamed
  let renameError = '';
  let renameBusy = false;
  const deleting = new Set();
  const upload = { file: null, running: null, progress: 0, error: '' };
  const preview = createObjectUrlHolder();

  const listBox = h('div', {});
  const uploadBox = h('fieldset', { class: 'panel upload' });

  // only one preview plays at a time
  const onPlay = (event) => {
    for (const audio of container.querySelectorAll('audio')) if (audio !== event.target) audio.pause();
  };
  container.addEventListener('play', onPlay, true);

  // --- upload -------------------------------------------------------------------------------------------------------

  function choose(file) {
    preview.release();
    upload.file = null;
    upload.error = '';
    if (file) {
      const check = checkUploadFile(file);
      upload.error = check.ok ? quotaProblem(sounds, file) : check.message;
      if (!upload.error) {
        upload.file = file;
        preview.set(file);                               // a local preview before anything is sent (blob: is allowed for <audio>)
      }
    }
    renderUpload();
  }

  async function send() {
    const file = upload.file;
    if (!file || upload.running) return;
    const check = checkUploadFile(file);
    if (!check.ok) {
      upload.error = check.message;
      renderUpload();
      return;
    }
    upload.error = '';
    upload.progress = 0;
    const handle = putRawXhr(`/api/sounds/${encodeURIComponent(file.name)}`, file, check.contentType, {
      timeoutMs: UPLOAD_TIMEOUT_MS,
      onProgress: (loaded, total) => {
        upload.progress = total > 0 ? Math.min(100, Math.round((loaded / total) * 100)) : 0;
        updateProgress();
      },
    });
    upload.running = handle;
    renderUpload();
    try {
      await handle.promise;
      if (destroyed) return;
      ctx.toast('Sound uploaded.', 'ok');
      preview.release();
      upload.file = null;
      await reload();
    } catch (err) {
      if (destroyed || isUnauthorized(err)) return;
      upload.error = describeError(err);            // shown inline only (also for Cancel: no second message in a toast)
    } finally {
      upload.running = null;
      if (!destroyed) renderUpload();
    }
  }

  const progressEl = h('progress', { max: 100, value: 0, 'aria-label': 'Upload progress' });
  const progressText = h('span', { class: 'progress-text', role: 'status' });
  function updateProgress() {
    progressEl.value = upload.progress;
    progressText.textContent = `${upload.progress}%`;
  }

  function renderUpload() {
    clear(uploadBox);
    const running = Boolean(upload.running);
    const input = h('input', { type: 'file', id: 'sound-file', accept: '.mp3,.wav,audio/mpeg,audio/wav', disabled: running,
      onChange: (event) => { choose(event.target.files && event.target.files[0]); event.target.value = ''; } });
    uploadBox.append(h('legend', {}, 'Add a sound'),
      h('div', { class: 'field' }, h('label', { for: 'sound-file' }, 'Choose a .wav or .mp3 file'), input,
        h('p', { class: 'hint' }, `Up to ${megabytes(SOUND_LIMITS.maxBytes)} per file. ${quotaText(sounds)}.`)));
    if (upload.error) uploadBox.append(h('p', { class: 'field-error', role: 'alert' }, upload.error));
    if (upload.file) {
      const player = h('audio', { controls: true, preload: 'none', class: 'audio', 'aria-label': 'Preview of the chosen file' });
      player.setAttribute('src', preview.url());                // a blob: URL, which h() would (rightly) refuse for src
      uploadBox.append(h('p', { class: 'picked' }, h('strong', {}, upload.file.name), ` (${formatBytes(upload.file.size)})`), player);
      if (running) {
        updateProgress();
        uploadBox.append(h('div', { class: 'progress-row' }, progressEl, progressText),
          h('button', { type: 'button', class: 'btn', onClick: () => upload.running && upload.running.abort() }, 'Cancel upload'));
      } else {
        uploadBox.append(h('div', { class: 'upload-actions' },
          h('button', { type: 'button', class: 'btn btn-primary', onClick: () => send() }, 'Upload'),
          h('button', { type: 'button', class: 'btn', onClick: () => choose(null) }, 'Remove')));
      }
    }
  }

  // --- list -----------------------------------------------------------------------------------------------------------

  async function reload() {
    try {
      const list = await getJson('/api/sounds');
      if (destroyed) return;
      sounds = Array.isArray(list) ? list : [];
    } catch (err) {
      if (!isUnauthorized(err) && !destroyed) ctx.toast(describeError(err), 'error');
    }
    if (!destroyed) {
      renderList();
      renderUpload();
    }
  }

  async function saveRename(sound, text) {
    const check = checkRename(text);
    if (!check.ok) {
      renameError = check.message;
      renderList();
      return;
    }
    renameBusy = true;
    renderList();
    try {
      await sendJson('PATCH', `/api/sounds/${encodeURIComponent(sound.id)}`, { name: check.name });
      renaming = null;
      renameError = '';
      ctx.toast('Sound renamed.', 'ok');
    } catch (err) {
      if (!isUnauthorized(err)) {
        renameError = describeError(err);
        if (err && err.status === 404) renaming = null;
      }
    } finally {
      renameBusy = false;
    }
    await reload();
  }

  async function remove(sound) {
    if (deleting.has(sound.id)) return;
    deleting.add(sound.id);                              // before the first await: a double tap must give one dialog and one DELETE
    let deleted = false;
    try {
      let alarms = [];
      try {
        alarms = await getJson('/api/alarms');          // fresh, so the warning lists the alarms as they are now
      } catch (err) {
        if (!isUnauthorized(err)) ctx.toast(`Could not check which alarms use this sound. ${describeError(err)}`, 'error');
        return;
      }
      const yes = await ctx.confirm({ title: 'Delete this sound?', message: deleteMessage(sound.name, affectedAlarms(alarms, sound.id)), confirmLabel: 'Delete', cancelLabel: 'Keep it' });
      if (!yes || destroyed) return;
      deleted = true;
      await sendJson('DELETE', `/api/sounds/${encodeURIComponent(sound.id)}`);
      ctx.toast('Sound deleted.', 'ok');
    } catch (err) {
      if (!isUnauthorized(err)) ctx.toast(err && err.status === 404 ? 'That sound was already deleted. The list was refreshed.' : describeError(err), 'error');
    } finally {
      deleting.delete(sound.id);
    }
    if (deleted) await reload();
  }

  function renameForm(sound) {
    const input = h('input', { type: 'text', id: `rename-${sound.id}`, maxlength: NAME_MAX, autocomplete: 'off', value: sound.name, disabled: renameBusy,
      onKeydown: (event) => {
        if (event.key === 'Escape') { renaming = null; renameError = ''; renderList(); }
        else if (event.key === 'Enter') { event.preventDefault(); saveRename(sound, input.value); }
      } });
    queueMicrotask(() => { if (document.activeElement !== input && input.isConnected) { input.focus(); input.select(); } });
    return h('div', { class: 'rename' },
      h('label', { class: 'visually-hidden', for: `rename-${sound.id}` }, 'New name'), input,
      renameError ? h('p', { class: 'field-error', role: 'alert' }, renameError) : null,
      h('div', { class: 'upload-actions' },
        h('button', { type: 'button', class: 'btn btn-primary', disabled: renameBusy, onClick: () => saveRename(sound, input.value) }, 'Save name'),
        h('button', { type: 'button', class: 'btn', disabled: renameBusy, onClick: () => { renaming = null; renameError = ''; renderList(); } }, 'Cancel')));
  }

  function soundRow(sound) {
    const editing = renaming === sound.id;
    return h('li', { class: 'sound-row' },
      editing ? renameForm(sound) : h('div', { class: 'sound-head' },
        h('strong', { class: 'sound-name' }, sound.name),
        h('span', { class: 'hint' }, `${typeLabel(sound)}, ${formatBytes(sound.size)}${sound.builtin ? ', built in' : ''}`)),
      h('audio', { controls: true, preload: 'none', class: 'audio', 'aria-label': `Preview ${sound.name}`, src: `/api/sounds/${encodeURIComponent(sound.id)}/file` }),
      sound.builtin || editing ? null : h('div', { class: 'upload-actions' },
        h('button', { type: 'button', class: 'btn', onClick: () => { renaming = sound.id; renameError = ''; renderList(); } }, 'Rename'),
        h('button', { type: 'button', class: 'btn btn-danger', disabled: deleting.has(sound.id), onClick: () => remove(sound) }, 'Delete')));
  }

  function renderList() {
    for (const audio of listBox.querySelectorAll('audio')) { audio.pause(); audio.removeAttribute('src'); audio.load(); }
    clear(listBox).append(h('h2', {}, 'Your sounds'), sounds.length ? h('ul', { class: 'sound-list' }, ...sounds.map(soundRow)) : h('p', { class: 'empty' }, 'No sounds found.'));
    if (sounds.length <= 1) listBox.append(h('p', { class: 'hint' }, 'Only the built-in alarm sound is here. Add your own above.'));
  }

  async function load() {
    clear(container).append(h('p', { class: 'loading' }, 'Loading sounds...'));
    try {
      const list = await getJson('/api/sounds');
      if (destroyed) return;
      sounds = Array.isArray(list) ? list : [];
      clear(container).append(h('h2', {}, 'Sounds'), uploadBox, listBox);
      renderUpload();
      renderList();
    } catch (err) {
      if (destroyed) return;
      clear(container).append(
        h('p', { class: 'notice', role: 'alert' }, `Could not load the sounds. ${describeError(err)}`),
        h('button', { type: 'button', class: 'btn', onClick: () => load() }, 'Try again'));
    }
  }

  return {
    load,
    async canLeave() {
      if (!upload.running) return true;
      return ctx.confirm({ title: 'Upload in progress', message: 'A sound is still uploading. Leaving now cancels it.', confirmLabel: 'Leave and cancel', cancelLabel: 'Keep waiting' });
    },
    destroy() {
      destroyed = true;
      container.removeEventListener('play', onPlay, true);
      if (upload.running) upload.running.abort();
      preview.release();
      for (const audio of container.querySelectorAll('audio')) { audio.pause(); audio.removeAttribute('src'); audio.load(); }
    },
  };
}
