// The status header: next alarm, ringing / snoozed state with Snooze and Dismiss (Cancel alarm while snoozed), config problems, connection.
import { h, clear } from './dom.js';
import { getJsonTimeout, sendJson } from './api.js';
import { singleFlight } from './single_flight.js';
import { describeError, isOffline, isUnauthorized } from './errors.js';
import { parseNaiveIso, WEEKDAY_SHORT, MONTH_SHORT } from './preview.js';

export const POLL_MS = 5000;
const POLL_TIMEOUT_MS = 10000;
const pad2 = (n) => String(n).padStart(2, '0');

function weekdayOf(parts) {
  const t = new Date(0);
  t.setUTCFullYear(parts.year, parts.month - 1, parts.day);
  return (t.getUTCDay() + 6) % 7;
}

function dayNumber(year, month, day) {
  const t = new Date(0);
  t.setUTCFullYear(year, month - 1, day);
  return Math.round(t.getTime() / 86400000);
}

// `now` is the browser's clock on purpose: "today" and "tomorrow" are relative to the viewer's local day, while the
// server's fire_at is naive local time of the device (parsed by hand, never converted between zones).
/** "today 06:30", "tomorrow 06:30", "Fri 07:05" or "Fri 25 Dec 07:05" from the server's naive local ISO text. */
export function formatFireAt(iso, now) {
  const at = parseNaiveIso(iso);
  if (!at) return '';
  const time = `${pad2(at.hour)}:${pad2(at.minute)}`;
  const ahead = dayNumber(at.year, at.month, at.day) - dayNumber(now.getFullYear(), now.getMonth() + 1, now.getDate());
  if (ahead === 0) return `today ${time}`;
  if (ahead === 1) return `tomorrow ${time}`;
  const weekday = WEEKDAY_SHORT[weekdayOf(at)];
  if (ahead > 1 && ahead < 7) return `${weekday} ${time}`;
  return `${weekday} ${at.day} ${MONTH_SHORT[at.month - 1]} ${time}`;
}

function labelOf(state, id) {
  const alarms = state && state.config && Array.isArray(state.config.alarms) ? state.config.alarms : [];
  const found = alarms.find((alarm) => alarm && alarm.id === id);
  return found && typeof found.label === 'string' && found.label ? found.label : 'Alarm';
}

/** Plain-text summary of GET /api/state for the header (every string goes in with textContent later). */
export function summarize(state, now) {
  const st = state && typeof state === 'object' ? state : {};
  const next = st.next_alarm && typeof st.next_alarm === 'object' ? st.next_alarm : null;
  const when = next ? formatFireAt(next.fire_at, now) : '';
  const ring = st.ringing && typeof st.ringing === 'object' ? st.ringing : {};
  const mode = ring.state === 'ringing' || ring.state === 'snoozed' ? ring.state : 'idle';
  let ringingText = '';
  if (mode === 'ringing') ringingText = `Ringing: ${labelOf(st, ring.alarm_id)}`;
  if (mode === 'snoozed') {
    const until = parseNaiveIso(ring.next_fire);
    ringingText = until ? `Snoozed until ${pad2(until.hour)}:${pad2(until.minute)}` : 'Snoozed';
  }
  let banner = null;
  if (st.config_error) {
    const copy = st.using_last_good ? 'Running on the last good copy until the file is fixed.' : 'Running on defaults until the file is fixed.';
    banner = `The saved configuration is invalid (${String(st.config_error)}). ${copy}`;
  }
  return {
    nextText: next && when ? `Next: ${labelOf(st, next.id)}, ${when}` : 'No upcoming alarm',
    mode,
    ringingText,
    banner,
  };
}

/**
 * Which buttons the header offers: Snooze and Dismiss while an alarm rings; one Cancel alarm button while it is snoozed
 * (POST /api/alarm/dismiss ends a snoozed alarm too); nothing when idle (the engine answers 409 then).
 */
export function actionButtons(mode) {
  const ringing = mode === 'ringing';
  return { snooze: ringing, dismiss: ringing, cancel: mode === 'snoozed' };
}

/** Assigns `text` only when it differs: the header sits in an aria-live region, so a rewrite with the same text would be announced again. */
export function setText(el, text) {
  if (el.textContent !== text) el.textContent = text;
}

const ACTION_ORDER = ['snooze', 'dismiss', 'cancel'];

/**
 * Where keyboard focus belongs after the header re-rendered. `previous` is the action button that had focus ('snooze',
 * 'dismiss' or 'cancel', else null), `buttons` the actionButtons() result now. Returns null (nothing was focused), the
 * same key while that button is still offered, the first button still offered, or 'text' (the status text, which takes
 * focus when no button is left, so a keyboard user is not dropped on the page body).
 */
export function focusTarget(previous, buttons) {
  if (!ACTION_ORDER.includes(previous)) return null;
  if (buttons[previous]) return previous;
  return ACTION_ORDER.find((key) => buttons[key]) || 'text';
}

/**
 * Mounts the header into `container` and polls GET /api/state every 5 s (paused while the page is hidden).
 * `ctx.toast(text, kind)` shows action errors. Returns {start, stop, refresh, getState, onState}.
 */
export function createStatus(container, ctx) {
  let state = null;
  let online = true;
  let timer = null;
  let running = false;
  const listeners = new Set();

  const conn = h('span', { class: 'conn conn-online', role: 'status' }, 'Online');
  const nextEl = h('p', { class: 'status-next', tabindex: '-1' }, 'Loading...');
  const ringEl = h('span', { class: 'status-ring-text' });
  const snoozeBtn = h('button', { type: 'button', class: 'btn', onClick: () => act('snooze') }, 'Snooze');
  const dismissBtn = h('button', { type: 'button', class: 'btn btn-primary', onClick: () => act('dismiss') }, 'Dismiss');
  const cancelBtn = h('button', { type: 'button', class: 'btn', onClick: () => act('dismiss') }, 'Cancel alarm');
  const actions = h('span', { class: 'status-actions' }, snoozeBtn, dismissBtn, cancelBtn);
  const ringBox = h('div', { class: 'status-ring', hidden: true }, ringEl, actions);
  const banner = h('p', { class: 'banner', role: 'alert', hidden: true });
  clear(container).append(h('div', { class: 'status-row' }, h('strong', { class: 'status-title' }, 'Alarm Clock'), conn), nextEl, ringBox, banner);

  const byKey = { snooze: snoozeBtn, dismiss: dismissBtn, cancel: cancelBtn };
  let buttonsNow = actionButtons('idle');

  function focusedKey() {
    const active = document.activeElement;
    return ACTION_ORDER.find((key) => byKey[key] === active) || null;
  }

  /** Puts focus where focusTarget() says, unless it is there already or the user has moved on to something else. */
  function settleFocus(previous) {
    const target = focusTarget(previous, buttonsNow);
    const el = target === 'text' ? nextEl : target ? byKey[target] : null;
    const active = document.activeElement;
    const lost = !active || active === document.body || ACTION_ORDER.some((key) => byKey[key] === active);
    if (el && lost && active !== el) el.focus();
  }

  function render() {
    const focused = focusedKey();
    const view = summarize(state, new Date());
    setText(nextEl, state ? view.nextText : 'Loading...');
    const showRing = view.mode !== 'idle';
    ringBox.hidden = !showRing;
    ringBox.classList.toggle('is-ringing', view.mode === 'ringing');
    setText(ringEl, view.ringingText);
    const buttons = actionButtons(view.mode);
    buttonsNow = buttons;
    snoozeBtn.hidden = !buttons.snooze;
    dismissBtn.hidden = !buttons.dismiss;
    cancelBtn.hidden = !buttons.cancel;
    actions.hidden = !(buttons.snooze || buttons.dismiss || buttons.cancel);
    banner.hidden = !view.banner;
    setText(banner, view.banner || '');
    setText(conn, online ? 'Online' : 'Offline');
    conn.classList.toggle('conn-online', online);
    conn.classList.toggle('conn-offline', !online);
    settleFocus(focused);
  }

  /** Reads GET /api/state once (a call while one is running shares it); resolves to the new state, or null when it failed. */
  const poll = singleFlight(() => doPoll());

  async function doPoll() {
    try {
      const next = await getJsonTimeout('/api/state', POLL_TIMEOUT_MS);     // a request that never answers must not block the polls after it
      if (!running) return null;
      state = next;
      online = true;
      render();
      for (const cb of listeners) cb(state);
      return state;
    } catch (err) {
      if (!running) return null;
      if (isUnauthorized(err)) return null;      // the shell shows the login screen
      online = !isOffline(err);                  // any answer from the server, even an error, means it is reachable
      render();
      return null;
    }
  }

  function schedule() {
    if (timer !== null) clearTimeout(timer);
    timer = null;
    if (!running || document.hidden) return;
    timer = setTimeout(async () => {
      timer = null;
      await poll();
      schedule();
    }, POLL_MS);
  }

  async function act(which) {
    const focused = focusedKey();            // a disabled button may lose focus in some browsers: restore it after the poll
    snoozeBtn.disabled = dismissBtn.disabled = cancelBtn.disabled = true;
    try {
      await sendJson('POST', `/api/alarm/${which}`, {});
    } catch (err) {
      if (!isUnauthorized(err)) ctx.toast(describeError(err), 'error');
    } finally {
      snoozeBtn.disabled = dismissBtn.disabled = cancelBtn.disabled = false;
    }
    await poll();
    settleFocus(focused);
  }

  const onVisibility = () => {
    if (!running) return;
    if (document.hidden) {
      if (timer !== null) clearTimeout(timer);
      timer = null;
    } else {
      poll().then(schedule);
    }
  };
  document.addEventListener('visibilitychange', onVisibility);

  return {
    start() {
      if (running) return;
      running = true;
      poll().then(schedule);
    },
    stop() {
      running = false;
      if (timer !== null) clearTimeout(timer);
      timer = null;
    },
    /** Polls now; resolves to the fresh state, or null when the request failed. */
    async refresh() {
      const fresh = await poll();
      schedule();
      return fresh;
    },
    getState: () => state,
    isOnline: () => online,
    onState(cb) {
      listeners.add(cb);
      return () => listeners.delete(cb);
    },
    destroy() {
      this.stop();
      document.removeEventListener('visibilitychange', onVisibility);
    },
  };
}
