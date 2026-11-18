// Pure choice of where keyboard focus goes after the alarm list is rebuilt.

/**
 * newIds: alarm ids now in the list; want: {id, control} of the control that had focus (or {add: true}); oldIds: the ids
 * before the rebuild. Returns {id, control} (same row, or when that row is gone the next, else the previous one),
 * {add: true} (the Add button), or null when there is nothing to restore.
 */
export function chooseFocus(newIds, want, oldIds) {
  if (!want) return null;
  if (want.add || !want.id) return { add: true };
  if (newIds.includes(want.id)) return { id: want.id, control: want.control };
  const at = oldIds.indexOf(want.id);
  if (at >= 0) {
    for (let i = at + 1; i < oldIds.length; i++) if (newIds.includes(oldIds[i])) return { id: oldIds[i], control: want.control };
    for (let i = at - 1; i >= 0; i--) if (newIds.includes(oldIds[i])) return { id: oldIds[i], control: want.control };
  }
  return { add: true };
}

/**
 * Whether the rebuilt list may take focus: only when focus is nowhere (body, nothing, the old control that was just
 * detached) or still inside the list. If the user has moved to something else meanwhile (a tab button), leave it alone.
 */
export function shouldRestoreFocus(activeElement, container, documentBody) {
  if (!activeElement || activeElement === documentBody) return true;
  if (activeElement.nodeName === 'HTML' || activeElement.isConnected === false) return true;
  return Boolean(container) && container.contains(activeElement);
}
