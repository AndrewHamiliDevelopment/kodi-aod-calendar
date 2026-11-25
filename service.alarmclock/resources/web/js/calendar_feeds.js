// The "Calendars" section of the calendar panel in the Display tab: the list of feed rows, Add / Remove, the status of each
// feed (GET /api/calendar/status) and the refresh buttons (POST /api/calendar/refresh and /feeds/{id}/refresh).
//
// createFeedsSection({ctx, getDraft, getSaved, commit, isSaving, isActive}) -> {el, refresh, start, stop, validate,
// handleSaveError, focusProblem, reset, afterSave}. The feeds live in the Display draft (aod.calendar.feeds), so they take
// part in the same unsaved-changes / Save / Discard flow; all edits go through commit(mutate), which display.js applies to
// the draft and then calls refresh() again. The server stays the authority: its 422 answers are shown on the right row.
import { h, clear } from './dom.js';
import { getJsonTimeout, sendJson } from './api.js';
import { describeError, isUnauthorized } from './errors.js';
import { createFeedRow } from './calendar_feed_row.js';
import { createStatusPoller } from './calendar_status_poller.js';
import {
  MAX_FEEDS, RESERVED_COLOR, newFeed, checkFeed, countProblems, parsePoll, sharedColorWith, statusLine, canRefresh, mapSaveError,
  describeCalendarError,
} from './calendar_model.js';

const ROW_FIELDS = ['name', 'url', 'color', 'poll_minutes'];

export function createFeedsSection({ ctx, getDraft, getSaved, commit, isSaving = () => false, isActive = () => true }) {
  let rows = [];
  let renderedKey = null;
  let rowStates = [];                       // per row: {touched: Set, server: {field: text}}
  let submitted = false;                    // Save was pressed: empty fields show their messages too
  let summary = '';
  let pendingFocus = null;                  // {index, field}: where focus goes after a refused Save
  let destroyed = false;
  const busy = new Set();                   // feed ids with a refresh request in flight
  let refreshingAll = false;
  let wasActive = false;                    // the calendar settings were on screen at the last paint

  const feedsOf = (aod) => (aod && aod.calendar && Array.isArray(aod.calendar.feeds) ? aod.calendar.feeds : []);
  const feeds = () => feedsOf(getDraft());
  const dimLevel = (aod) => (aod && aod.common && typeof aod.common.dim_level === 'number' ? aod.common.dim_level : 0);
  const savedFeed = (id) => feedsOf(getSaved()).find((feed) => feed && typeof feed.id === 'string' && feed.id === id) || null;
  const freshState = () => ({ touched: new Set(), server: {} });

  const poller = createStatusPoller({
    fetchStatus: () => getJsonTimeout('/api/calendar/status'),
    onChange: () => paint(),
    isActive: () => !destroyed && isActive() && feedsOf(getSaved()).length > 0,
  });

  // --- the frame ----------------------------------------------------------------------------------------------

  const heading = h('h3', { id: 'feeds-title', tabindex: '-1' }, 'Calendars');
  const intro = h('p', { class: 'hint' }, 'Show the events of iCal calendars on the clock: a Google or Outlook calendar link, Nextcloud, or any .ics address.');
  const list = h('ul', { class: 'feed-list', 'aria-labelledby': 'feeds-title' });
  const empty = h('p', { class: 'empty' }, 'No calendars yet. Add one to show its events on the clock.');
  const summaryEl = h('p', { class: 'notice notice-error', role: 'alert', tabindex: '-1', hidden: true });
  const note = h('p', { class: 'notice', role: 'status', hidden: true });
  const problemEl = h('p', { class: 'notice', role: 'status', hidden: true });
  const retryBtn = h('button', { type: 'button', class: 'btn btn-small', onClick: () => poller.pollNow() }, 'Check the status again');
  const count = h('p', { class: 'hint', id: 'feeds-count' });
  const addBtn = h('button', { type: 'button', class: 'btn btn-small', 'aria-describedby': 'feeds-count', onClick: () => addFeed() }, 'Add calendar');
  const refreshAllBtn = h('button', { type: 'button', class: 'btn btn-small', onClick: () => refreshAll() }, 'Refresh all');
  const el = h('div', { class: 'feeds' }, h('div', { class: 'list-head' }, heading, refreshAllBtn), intro, summaryEl, note,
    h('div', { class: 'feed-status-problem' }, problemEl, retryBtn), empty, list, h('div', { class: 'feed-add' }, addBtn, count));

  const say = (text, error = false) => {
    note.textContent = text;
    note.hidden = !text;
    note.classList.toggle('notice-error', Boolean(text) && error);
  };

  // --- painting -----------------------------------------------------------------------------------------------

  function rebuild(key) {
    renderedKey = key;
    const handlers = { onEdit: edit, onBlur: leave, onRemove: removeFeed, onRefresh: refreshOne };
    rows = feeds().map((_, index) => createFeedRow(index, handlers));
    clear(list).append(...rows.map((row) => row.el));
    while (rowStates.length < rows.length) rowStates.push(freshState());
    rowStates.length = rows.length;
  }

  function rowProblems(index, feed) {
    const state = rowStates[index] || freshState();
    const found = checkFeed(feed);
    const shown = {};
    for (const field of ROW_FIELDS) {
      const problem = found[field];
      if (problem && (problem.kind === 'invalid' || submitted || state.touched.has(field))) shown[field] = problem.text;
      else if (state.server[field]) shown[field] = state.server[field];
    }
    const other = Object.keys(state.server).find((field) => !ROW_FIELDS.includes(field));
    return { shown, rowProblem: other ? state.server[other] : found.id ? found.id.text : '' };
  }

  function warningFor(index, all) {
    const feed = all[index];
    if (feed && String(feed.color).toUpperCase() === RESERVED_COLOR) return '';        // the error already says so
    const others = sharedColorWith(all, index);
    if (!others.length) return '';
    const names = others.map((i) => (typeof all[i].name === 'string' && all[i].name.trim()) || `calendar ${i + 1}`);
    return `Same colour as ${names.join(', ')}. Events are easier to tell apart in different colours.`;
  }

  function paint() {
    if (destroyed) return;
    const active = isActive();
    if (active && !wasActive) poller.pollNow();            // the Calendar mode was just chosen: read the status now
    wasActive = active;
    const all = feeds();
    const key = all.map((feed) => feed.id || '*').join('|');
    if (key !== renderedKey || rows.length !== all.length) rebuild(key);
    const now = new Date();
    const dim = dimLevel(getDraft());
    all.forEach((feed, index) => {
      const saved = savedFeed(feed.id);
      const { shown, rowProblem } = rowProblems(index, feed);
      const entry = poller.statuses.get(feed.id);
      let status = statusLine(entry, now, { saved: Boolean(saved) });
      if (saved && !entry && !poller.loaded) status = { text: poller.problem ? 'Status not available.' : 'Loading status…', tone: 'quiet' };
      if (saved && saved.enabled && feed.enabled === false) status = { text: 'Turned off (not saved yet). Save to apply.', tone: 'quiet' };
      rows[index].paint({ number: index + 1, feed, problems: shown, rowProblem, warning: warningFor(index, all), status,
        canRefresh: canRefresh(feed, saved), busy: busy.has(feed.id), dim });
    });
    empty.hidden = all.length > 0;
    count.textContent = all.length >= MAX_FEEDS ? `${all.length} of ${MAX_FEEDS}: that is the most calendars you can add.` : `${all.length} of ${MAX_FEEDS} calendars.`;
    addBtn.disabled = all.length >= MAX_FEEDS;
    refreshAllBtn.disabled = refreshingAll || !feedsOf(getSaved()).some((feed) => feed && feed.enabled === true);
    const problem = poller.problem && !isUnauthorized(poller.problem) ? describeCalendarError(poller.problem, describeError) : '';
    problemEl.textContent = problem ? `Could not read the calendar status. ${problem}` : '';
    problemEl.hidden = !problem;
    retryBtn.hidden = !problem;
    if (summary && countProblems(all).count === 0 && !rowStates.some((s) => Object.keys(s.server).length)) summary = '';
    summaryEl.textContent = summary;
    summaryEl.hidden = !summary;
  }

  // --- editing ------------------------------------------------------------------------------------------------

  function edit(index, field, raw) {
    const value = field === 'poll_minutes' ? parsePoll(raw) : raw;
    if (rowStates[index]) delete rowStates[index].server[field];
    commit((draft) => {
      const feed = feedsOf(draft)[index];
      if (feed) feed[field] = value;
    });
  }

  function leave(index, field) {
    if (!rowStates[index]) return;
    rowStates[index].touched.add(field);
    paint();
  }

  function addFeed() {
    if (feeds().length >= MAX_FEEDS) return;
    rowStates.push(freshState());
    say('');
    commit((draft) => draft.calendar.feeds.push(newFeed(draft.calendar.feeds)));
    const last = rows[rows.length - 1];
    if (last) last.focusField('name');
  }

  async function removeFeed(index) {
    const feed = feeds()[index];
    if (!feed) return;
    const name = (typeof feed.name === 'string' && feed.name.trim()) || `New calendar ${index + 1}`;
    const yes = await ctx.confirm({ title: 'Remove this calendar?', message: `"${name}" stops showing on the clock once you save.`, confirmLabel: 'Remove', cancelLabel: 'Keep it' });
    const current = feeds()[index];
    if (!yes || destroyed || isSaving() || !current || current.id !== feed.id || current.name !== feed.name) return;
    rowStates.splice(index, 1);
    commit((draft) => draft.calendar.feeds.splice(index, 1));
    say(`Removed "${name}". Save to apply.`);
    (addBtn.disabled ? heading : addBtn).focus();
  }

  // --- refreshing ---------------------------------------------------------------------------------------------

  async function refreshOne(index) {
    const feed = feeds()[index];
    if (!feed || !canRefresh(feed, savedFeed(feed.id)) || busy.has(feed.id)) return;
    const name = (typeof feed.name === 'string' && feed.name.trim()) || 'the calendar';
    busy.add(feed.id);
    say('');
    paint();
    try {
      await sendJson('POST', `/api/calendar/feeds/${encodeURIComponent(feed.id)}/refresh`, {});
      say(`Checking ${name} now.`);
      poller.pollNow({ follow: 3 });
    } catch (err) {
      if (isUnauthorized(err)) return;
      if (err.status === 404) say(`${name} is not on the TV any more. Reload the page.`, true);
      else if (err.code === 'feed_disabled') say(`${name} is turned off, so it cannot be refreshed. Save the change that turns it on first.`, true);
      else say(describeCalendarError(err, describeError), true);
      poller.pollNow();
    } finally {
      busy.delete(feed.id);
      paint();
    }
  }

  async function refreshAll() {
    if (refreshingAll) return;
    refreshingAll = true;
    say('');
    paint();
    try {
      const answer = await sendJson('POST', '/api/calendar/refresh', {});
      const queued = answer && Number.isInteger(answer.queued) ? answer.queued : null;
      say(queued === 0 ? 'No calendar is turned on, so there is nothing to refresh.' : queued === 1 ? 'Checking 1 calendar now.' : queued ? `Checking ${queued} calendars now.` : 'Checking the calendars now.');
      poller.pollNow({ follow: 3 });
    } catch (err) {
      if (!isUnauthorized(err)) say(describeCalendarError(err, describeError), true);
    } finally {
      refreshingAll = false;
      paint();
    }
  }

  // --- saving ---------------------------------------------------------------------------------------------------

  /** Before a Save: shows every client-side problem and focuses the first one. False when the Save must not be sent. */
  function validate() {
    submitted = true;
    const { count: bad, first } = countProblems(feeds());
    if (!bad) {
      paint();
      return true;
    }
    summary = bad === 1 ? 'One calendar needs fixing before it can be saved.' : `${bad} calendars need fixing before they can be saved.`;
    const problems = checkFeed(feeds()[first]);
    pendingFocus = { index: first, field: ROW_FIELDS.find((field) => problems[field]) || 'name' };
    paint();
    return false;
  }

  /** A refused Save (422): puts the message on its row. Returns the text for a toast, or '' when it is not about calendars. */
  function handleSaveError(err) {
    const found = mapSaveError(err);
    if (!found) return '';
    if (found.index !== null && rowStates[found.index]) {
      rowStates[found.index].server[found.field] = found.text;
      summary = `Not saved. Calendar ${found.index + 1}: ${found.text}`;
      pendingFocus = { index: found.index, field: found.field };
    } else {
      summary = `Not saved. ${found.field === 'feeds' ? 'Calendars' : found.field === 'view' ? 'View' : found.field === 'show_seconds' ? 'Show seconds' : 'Calendar'}: ${found.text}`;
      pendingFocus = { index: null, field: found.field };
    }
    paint();
    return summary;
  }

  /** Moves focus to what validate() or handleSaveError() pointed at (the summary when it has no field of its own). */
  function focusProblem() {
    const target = pendingFocus;
    pendingFocus = null;
    if (!target) return;
    if (target.index !== null && rows[target.index]) rows[target.index].focusField(target.field);
    else if (target.field === 'view' || target.field === 'show_seconds') {
      const control = document.getElementById(`f-calendar-${target.field}`);
      if (control) control.focus();
    } else summaryEl.focus();
  }

  return {
    el,
    refresh: paint,
    start() {
      poller.start();
    },
    stop() {
      poller.stop();
    },
    validate,
    handleSaveError,
    focusProblem,
    /** The draft was replaced (Discard, a loaded copy): forget touched fields and server messages. */
    reset() {
      rowStates = feeds().map(freshState);
      submitted = false;
      summary = '';
      pendingFocus = null;
      say('');
    },
    /** A Save went through: read the status now, and a few more times while the new feeds are fetched. */
    afterSave() {
      submitted = false;
      summary = '';
      rowStates = feeds().map(freshState);
      poller.pollNow({ follow: 3 });
    },
    /** The tab came back into view. */
    wake() {
      poller.pollNow();
    },
    destroy() {
      destroyed = true;
      poller.stop();
    },
  };
}
