// Keyboard focus after a Save of the Display tab: a user who pressed Save with the keyboard keeps a place to be.
// The Save button is disabled when the save ends (nothing is unsaved any more), and a disabled control drops focus to <body>.
import { focusAfterSave } from './music_model.js';

/**
 * Call when a save starts: remembers whether the Save button had focus. The returned function, called when the save has
 * ended and the bar is up to date, moves focus to the status text (which has tabindex -1) for that keyboard user only.
 */
export function keepFocusAfterSave(saveButton, statusEl, activeElement = () => document.activeElement) {
  const wasOnSave = activeElement() === saveButton;
  return function restore() {
    if (focusAfterSave(wasOnSave, true) !== null) statusEl.focus();
  };
}
