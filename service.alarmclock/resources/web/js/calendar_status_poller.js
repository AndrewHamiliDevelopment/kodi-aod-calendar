// Reads GET /api/calendar/status for the feed rows: once when started, then every 30 s while the page is visible and the
// calendar settings are on screen, one request at a time. While a feed is being fetched (and for a few looks after the
// user asked for a refresh) it looks again after 3 s, so "Checking..." turns into the result without a click.
// A failed read keeps the last good answer and reports the error; the next tick tries again.
import { singleFlight } from './single_flight.js';
import { statusById, anyFetching, STATUS_POLL_MS, STATUS_FOLLOW_UP_MS, STATUS_FOLLOW_UPS } from './calendar_model.js';

export function createStatusPoller({
  fetchStatus, onChange = () => {}, isActive = () => true, isHidden = () => Boolean(globalThis.document && globalThis.document.hidden),
  intervalMs = STATUS_POLL_MS, followMs = STATUS_FOLLOW_UP_MS, maxFollowUps = STATUS_FOLLOW_UPS,
  setTimeout: setT = globalThis.setTimeout.bind(globalThis), clearTimeout: clearT = globalThis.clearTimeout.bind(globalThis),
}) {
  let statuses = new Map();
  let loaded = false;
  let problem = null;
  let running = false;
  let timer = null;
  let followUps = 0;
  let forced = 0;

  const load = singleFlight(async () => {
    try {
      statuses = statusById(await fetchStatus());
      problem = null;
      loaded = true;
    } catch (err) {
      problem = err;
    }
    if (running) onChange();
  });

  const stopTimer = () => {
    if (timer !== null) clearT(timer);
    timer = null;
  };

  function schedule() {
    stopTimer();
    if (!running) return;
    const busy = anyFetching(statuses) && followUps < maxFollowUps;
    const soon = busy || forced > 0;
    if (busy) followUps += 1;
    else if (!anyFetching(statuses)) followUps = 0;
    if (forced > 0) forced -= 1;
    timer = setT(cycle, soon ? followMs : intervalMs);
  }

  async function cycle() {
    timer = null;
    if (!running) return;
    if (isActive() && !isHidden()) await load();
    schedule();
  }

  return {
    get statuses() { return statuses; },
    get loaded() { return loaded; },
    get problem() { return problem; },
    start() {
      if (running) return;
      running = true;
      cycle();
    },
    stop() {
      running = false;
      stopTimer();
    },
    /** Read now (after a Save, a refresh, or coming back to the page); `follow` more quick looks are made afterwards. */
    pollNow({ follow = 0 } = {}) {
      if (!running) return Promise.resolve();
      followUps = 0;
      forced = Math.max(0, follow);
      stopTimer();
      return cycle();
    },
  };
}
