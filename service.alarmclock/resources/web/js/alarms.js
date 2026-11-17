// The Alarms tab: the list (enable switch, next fire, Edit, Test on TV, Delete) and the editor (alarm_editor.js).
//
// Tab contract (see tabs.js): mount(container, ctx), unmount(), canLeave(). Every change goes to the server first and the list
// is read back afterwards; PUT replaces a whole alarm, so the switch re-reads the alarm and sends it complete with `enabled` flipped.
import { h, clear } from './dom.js';
import { getJson, sendJson } from './api.js';
import { describeError, isUnauthorized } from './errors.js';
import { describeWhen, nextFireLabel } from './alarm_form.js';
import { MAX_ALARMS } from './limits.js';
import { createEditor } from './alarm_editor.js';
import { createTestButton } from './test_button.js';

let current = null;

export async function mount(container, ctx) {
  unmount();
  current = createAlarms(container, ctx);
  await current.load();
}

export function unmount() {
  if (current) current.destroy();
  current = null;
}

export async function canLeave() {
  return current ? current.canLeave() : true;
}

const DEFAULT_SOUNDS = [{ id: 'default', name: 'Default alarm', builtin: true }];

function createAlarms(container, ctx) {
  let alarms = [];
  let sounds = DEFAULT_SOUNDS;
  let destroyed = false;
  let editor = null;
  let rows = [];                                   // {alarm, nextEl, testButton}
  let unsubscribe = null;
  const busy = new Set();                          // alarm ids with a request in flight

  const state = () => (ctx.status ? ctx.status.getState() : null);
  const refreshStatus = () => (ctx.status ? ctx.status.refresh() : undefined);
  const soundName = (alarm) => {
    if (!alarm.sound || alarm.sound.type !== 'custom') return (sounds.find((s) => s.id === 'default') || DEFAULT_SOUNDS[0]).name;
    const found = sounds.find((s) => s.id === alarm.sound.id);
    return found ? found.name : 'Missing sound (default plays)';
  };

  async function fetchAll() {
    const [list, soundList] = await Promise.all([getJson('/api/alarms'), getJson('/api/sounds').catch(() => null)]);
    alarms = Array.isArray(list) ? list : [];
    if (Array.isArray(soundList) && soundList.length) sounds = soundList;
  }

  // --- list ---------------------------------------------------------------------------------------------------------

  function updateLive() {
    const now = new Date();
    for (const row of rows) {
      const text = nextFireLabel(row.alarm, state(), now);
      row.nextEl.textContent = text;
      row.nextEl.hidden = !text;
      row.testButton.update();
    }
    if (editor) editor.refreshLive();
  }

  async function toggle(alarm, input) {
    if (busy.has(alarm.id)) return;
    busy.add(alarm.id);
    input.disabled = true;
    const wanted = input.checked;
    try {
      const fresh = (await getJson('/api/alarms')).find((a) => a.id === alarm.id);
      if (!fresh) throw Object.assign(new Error('gone'), { status: 404, code: 'not_found' });
      await sendJson('PUT', `/api/alarms/${encodeURIComponent(alarm.id)}`, { ...fresh, enabled: wanted });
      ctx.toast(wanted ? 'Alarm turned on.' : 'Alarm turned off.', 'ok');
    } catch (err) {
      input.checked = !wanted;
      if (!isUnauthorized(err)) {
        ctx.toast(err && err.status === 404 ? 'That alarm no longer exists. The list was refreshed.' : describeError(err), 'error');
      }
    } finally {
      busy.delete(alarm.id);
      await reloadList();
      refreshStatus();
    }
  }

  async function remove(alarm) {
    if (busy.has(alarm.id)) return;
    const name = alarm.label || 'Alarm';
    const yes = await ctx.confirm({ title: 'Delete this alarm?', message: `Delete "${name}" at ${alarm.time}? This cannot be undone.`, confirmLabel: 'Delete', cancelLabel: 'Keep it' });
    if (!yes || destroyed) return;
    busy.add(alarm.id);
    try {
      await sendJson('DELETE', `/api/alarms/${encodeURIComponent(alarm.id)}`);
      ctx.toast('Alarm deleted.', 'ok');
    } catch (err) {
      if (!isUnauthorized(err)) ctx.toast(err && err.status === 404 ? 'That alarm was already deleted. The list was refreshed.' : describeError(err), 'error');
    } finally {
      busy.delete(alarm.id);
      await reloadList();
      refreshStatus();
    }
  }

  function row(alarm) {
    const label = alarm.label || 'Alarm';
    const input = h('input', { type: 'checkbox', role: 'switch', checked: alarm.enabled !== false, onChange: () => toggle(alarm, input) });
    const nextEl = h('span', { class: 'alarm-next', hidden: true });
    const testButton = createTestButton({ ctx, getAlarmId: () => alarm.id, onGone: () => reloadList() });
    rows.push({ alarm, nextEl, testButton });
    return h('li', { class: `alarm-row${alarm.enabled === false ? ' is-off' : ''}` },
      h('div', { class: 'alarm-main' },
        h('span', { class: 'alarm-time' }, alarm.time),
        h('div', { class: 'alarm-info' },
          h('strong', { class: 'alarm-label' }, label),
          h('span', { class: 'alarm-when' }, describeWhen(alarm)),
          h('span', { class: 'alarm-sound' }, `Sound: ${soundName(alarm)}`),
          nextEl),
        h('label', { class: 'switch' }, input, h('span', { class: 'visually-hidden' }, `Alarm ${label} at ${alarm.time} is on`))),
      h('div', { class: 'alarm-actions' },
        h('button', { type: 'button', class: 'btn', onClick: () => openEditor(alarm) }, 'Edit'),
        testButton.el,
        h('button', { type: 'button', class: 'btn btn-danger', onClick: () => remove(alarm) }, 'Delete')));
  }

  function renderList() {
    for (const r of rows) r.testButton.destroy();
    rows = [];
    editor = null;
    clear(container);
    const full = alarms.length >= MAX_ALARMS;
    const add = h('button', { type: 'button', class: 'btn btn-primary', disabled: full, onClick: () => openEditor(null) }, 'Add alarm');
    container.append(h('div', {},
      h('div', { class: 'list-head' }, h('h2', {}, 'Alarms'), add),
      full ? h('p', { class: 'hint' }, `The limit of ${MAX_ALARMS} alarms is reached. Delete one to add another.`) : null,
      alarms.length
        ? h('ul', { class: 'alarm-list' }, ...alarms.map(row))
        : h('p', { class: 'empty' }, 'No alarms yet. Add one to wake up to music on the TV.')));
    updateLive();
  }

  async function reloadList() {
    if (destroyed) return;
    try {
      await fetchAll();
    } catch (err) {
      if (!isUnauthorized(err) && !destroyed) ctx.toast(describeError(err), 'error');
    }
    if (!editor && !destroyed) renderList();
  }

  // --- editor ---------------------------------------------------------------------------------------------------------

  function closeEditor() {
    if (editor) editor.destroy();
    editor = null;
  }

  async function openEditor(alarm) {
    // read the alarm and the sounds again, so the editor starts from what the server has now
    try {
      await fetchAll();
    } catch (err) {
      if (!isUnauthorized(err)) ctx.toast(describeError(err), 'error');
      return;
    }
    if (destroyed) return;
    let target = null;
    if (alarm) {
      target = alarms.find((a) => a.id === alarm.id) || null;
      if (!target) {
        ctx.toast('That alarm no longer exists. The list was refreshed.', 'error');
        renderList();
        return;
      }
    }
    for (const r of rows) r.testButton.destroy();
    rows = [];
    closeEditor();
    clear(container);
    editor = createEditor({
      ctx, alarm: target, sounds,
      onSaved: async () => { closeEditor(); await reloadList(); refreshStatus(); },
      onCancel: async () => { closeEditor(); await reloadList(); },
      onGone: (options) => { if (!options || !options.keepEditor) { closeEditor(); renderList(); } refreshStatus(); },
    });
    container.append(editor.el, editor.bar);
    editor.focus();
    window.scrollTo(0, 0);
  }

  // --- lifecycle ------------------------------------------------------------------------------------------------------

  async function load() {
    clear(container).append(h('p', { class: 'loading' }, 'Loading alarms...'));
    try {
      await fetchAll();
      if (!state() && ctx.status) await ctx.status.refresh();
      if (destroyed) return;
      renderList();
      if (ctx.status && ctx.status.onState) unsubscribe = ctx.status.onState(updateLive);
    } catch (err) {
      if (destroyed) return;
      clear(container).append(
        h('p', { class: 'notice', role: 'alert' }, `Could not load the alarms. ${describeError(err)}`),
        h('button', { type: 'button', class: 'btn', onClick: () => load() }, 'Try again'));
    }
  }

  return {
    load,
    async canLeave() {
      if (!editor || !editor.isDirty()) return true;
      return ctx.confirm({ title: 'Unsaved changes', message: 'You have changes to this alarm that are not saved. Leave without saving them?', confirmLabel: 'Leave and discard', cancelLabel: 'Keep editing' });
    },
    destroy() {
      destroyed = true;
      if (unsubscribe) unsubscribe();
      for (const r of rows) r.testButton.destroy();
      closeEditor();
    },
  };
}
