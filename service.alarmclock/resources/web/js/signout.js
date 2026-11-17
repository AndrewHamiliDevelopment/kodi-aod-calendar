// Sign-out order: the TV preview must be cleared BEFORE the session is ended, because the clear is an
// authenticated request and would answer 401 afterwards, leaving the draft on the TV for up to 120 s.
// (When the session has already expired mid-session there is nothing more to do: the server refuses every request
// and the preview lapses on its own after the TTL.)

export const FLUSH_TIMEOUT_MS = 2000;

/**
 * flushTab(): promise of the tab's cleanup (clears the preview); waited for at most timeoutMs.
 * logout(): ends the session; its failure is ignored (the cookie may already be gone).
 */
export async function signOut({ flushTab, logout, timeoutMs = FLUSH_TIMEOUT_MS, setTimeout: setT = globalThis.setTimeout.bind(globalThis), clearTimeout: clearT = globalThis.clearTimeout.bind(globalThis) }) {
  let timer = null;
  try {
    const limit = new Promise((resolve) => { timer = setT(resolve, timeoutMs); });
    await Promise.race([Promise.resolve().then(flushTab).catch(() => {}), limit]);
  } finally {
    if (timer !== null) clearT(timer);
  }
  try {
    await logout();
  } catch (err) {
    // the cookie may already be gone
  }
}
