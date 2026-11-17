// Keeps the TV's draft preview alive while the Display tab has unsaved edits, and clears it afterwards.
//
// Server contract (POST /api/aod/preview): a draft lapses after 120 s unless refreshed. So while editing:
//  - edits are debounced (300 ms) before they are posted;
//  - the latest draft is re-posted every 30 s;
//  - clear() posts {"aod": null} (Discard, Save, leaving the tab) and stops the refresh;
//  - clear({unload: true}) (pagehide, page hidden) does not queue behind earlier posts and uses keepalive.
// Posts are serialised so a clear can never overtake the post before it. Failures only raise a warning.

export const DEBOUNCE_MS = 300;
export const REFRESH_MS = 30000;

export function createPreviewSync({ send, onWarning = () => {}, debounceMs = DEBOUNCE_MS, refreshMs = REFRESH_MS,
  setTimeout: setT = globalThis.setTimeout.bind(globalThis), clearTimeout: clearT = globalThis.clearTimeout.bind(globalThis),
  setInterval: setI = globalThis.setInterval.bind(globalThis), clearInterval: clearI = globalThis.clearInterval.bind(globalThis) }) {
  let draft = null;
  let active = false;
  let debounce = null;
  let refresh = null;
  let queue = Promise.resolve();

  const post = (body, options) => {
    const run = () => Promise.resolve()
      .then(() => (options ? send(body, options) : send(body)))
      .then(() => onWarning(null), (err) => onWarning(err));
    queue = queue.then(run);
    return queue;
  };

  const stopTimers = () => {
    if (debounce !== null) clearT(debounce);
    if (refresh !== null) clearI(refresh);
    debounce = refresh = null;
  };

  return {
    get active() { return active; },

    edit(aod) {
      draft = aod;
      active = true;
      if (debounce !== null) clearT(debounce);
      debounce = setT(() => {
        debounce = null;
        post({ aod: draft });
      }, debounceMs);
      if (refresh === null) refresh = setI(() => post({ aod: draft }), refreshMs);
    },

    clear({ unload = false } = {}) {
      stopTimers();
      if (!active) return Promise.resolve();
      active = false;
      draft = null;
      if (unload) {
        // best effort: the page is going away, nothing may wait for an earlier post
        try {
          Promise.resolve(send({ aod: null }, { keepalive: true })).catch(() => {});
        } catch (err) {
          // ignored on purpose
        }
        return Promise.resolve();
      }
      return post({ aod: null }, { keepalive: true });
    },
  };
}
