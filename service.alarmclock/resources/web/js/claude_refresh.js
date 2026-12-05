// Reads GET /api/claude-bridge for the status block: once when started, then every 10 s, one request at a time, and only while
// the page is visible (a hidden page asks for nothing and keeps no timer; now() makes the first look when it is back). While the
// service reports a fetch in flight, or for a few looks after a Save, it looks again after 2 s so "checking" turns into the
// result without a click. A failed read keeps the last good answer and reports the error; the next tick tries again.
// stop() ends everything: the panel calls it when the Display tab is left.
import { singleFlight } from './single_flight.js';

export const REFRESH_MS = 10000;
export const FOLLOW_MS = 2000;
export const FOLLOW_LOOKS = 5;

export function createRefresher({
  fetchStatus, onData = () => {}, onError = () => {},
  isHidden = () => Boolean(globalThis.document && globalThis.document.hidden),
  intervalMs = REFRESH_MS, followMs = FOLLOW_MS, maxFollow = FOLLOW_LOOKS,
  setTimeout: setT = globalThis.setTimeout.bind(globalThis), clearTimeout: clearT = globalThis.clearTimeout.bind(globalThis),
}) {
  let running = false;
  let timer = null;
  let fetching = false;
  let followUps = 0;
  let forced = 0;

  const load = singleFlight(async () => {
    try {
      const data = await fetchStatus();
      if (!running) return;
      fetching = Boolean(data && data.status && data.status.fetching);
      onData(data);
    } catch (err) {
      if (running) onError(err);
    }
  });

  const stopTimer = () => {
    if (timer !== null) clearT(timer);
    timer = null;
  };

  function schedule() {
    stopTimer();
    if (!running) return;
    const busy = fetching && followUps < maxFollow;
    if (busy) followUps += 1;
    else if (!fetching) followUps = 0;
    const soon = busy || forced > 0;
    if (forced > 0) forced -= 1;
    timer = setT(cycle, soon ? followMs : intervalMs);
  }

  async function cycle() {
    timer = null;
    if (!running) return;
    if (isHidden()) return;                       // paused: no timer runs while the page is hidden, now() starts it again
    await load();
    schedule();
  }

  return {
    /** Reads now, or with `seed` (an answer the caller already has) waits one interval before the first read. */
    start({ seed = null } = {}) {
      if (running) return;
      running = true;
      if (!seed) {
        cycle();
        return;
      }
      fetching = Boolean(seed.status && seed.status.fetching);
      schedule();
    },
    stop() {
      running = false;
      stopTimer();
    },
    /** The page was hidden: no timer until now() is called. */
    pause() {
      stopTimer();
    },
    /** Read now (after a Save, a retry, or coming back to the page); `follow` more quick looks are made afterwards. */
    now({ follow = 0 } = {}) {
      if (!running) return Promise.resolve();
      followUps = 0;
      forced = Math.max(0, follow);
      stopTimer();
      return cycle();
    },
    get running() { return running; },
  };
}
