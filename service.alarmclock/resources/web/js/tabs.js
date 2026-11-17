// The tab registry. Adding a tab = adding one entry here.
//
// load(): a function that returns the tab module (a dynamic import); the module exports
//   mount(container, ctx)   fill `container`; may be async
//   unmount()               stop timers, listeners and requests (also called when the session ends)
//   flush()                 optional, returns a promise: finish server-side cleanup (the Display tab clears its TV
//                           preview) while the session is still valid; awaited (2 s at most) before signing out
//   canLeave()              optional, () => Promise<boolean>|boolean; false keeps the tab (unsaved edits)
// ctx = {status, toast(text, kind), confirm({title, message, confirmLabel, cancelLabel}) -> Promise<boolean>}
// A tab whose load is null shows a "coming soon" panel (none left now; kept for the loader in app.js).
// ctx.status also offers refresh() (poll /api/state now), getState() and onState(cb) -> unsubscribe.

export const TABS = [
  { id: 'alarms', label: 'Alarms', load: () => import('./alarms.js') },
  { id: 'sounds', label: 'Sounds', load: () => import('./sounds.js') },
  { id: 'playback', label: 'Playback', load: () => import('./playback_options.js') },
  { id: 'display', label: 'Display', load: () => import('./display.js') },
];
