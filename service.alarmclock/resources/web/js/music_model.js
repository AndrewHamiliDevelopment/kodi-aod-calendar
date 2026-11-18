// Pure model of the Music playback section: three add-on settings edited through GET/PUT /api/music.
// The keys, their order and the defaults equal resources/lib/aod/music_settings.py (checked by tests/test_web_assets.py).
import { describeError } from './errors.js';

export const MUSIC_KEYS = Object.freeze(['aod_during_music', 'music_show_now_playing', 'music_show_cover_art']);

export const MUSIC_DEFAULTS = Object.freeze({ aod_during_music: false, music_show_now_playing: true, music_show_cover_art: false });

// Plain-English text for each option.
export const OPTIONS = Object.freeze([
  { key: 'aod_during_music', label: 'Show the clock while music is playing',
    hint: 'The clock stays on the TV, or opens by itself when the TV is idle, while music plays. A video still closes it. The screen saver is held off while the clock is shown.' },
  { key: 'music_show_now_playing', label: 'Show title and artist',
    hint: 'A small band at the bottom left of the clock shows the title and the artist of the track that is playing.' },
  { key: 'music_show_cover_art', label: 'Show cover art',
    hint: 'A small picture of the album cover is shown next to the title when the track has one.' },
]);

/** The three values of a server object. Missing or non-boolean values use their default and mark the result `partial`. */
export function fromServer(data) {
  const source = data && typeof data === 'object' && !Array.isArray(data) ? data : {};
  const out = {};
  let partial = false;
  for (const key of MUSIC_KEYS) {
    if (typeof source[key] === 'boolean') out[key] = source[key];
    else {
      out[key] = MUSIC_DEFAULTS[key];
      partial = true;
    }
  }
  out.partial = partial;
  return out;
}

export function isDirty(saved, draft) {
  if (!saved || !draft) return false;
  return MUSIC_KEYS.some((key) => saved[key] !== draft[key]);
}

/** The PUT body: exactly the three keys, real booleans (the server answers 422 for anything else). */
export function toBody(draft) {
  const source = draft && typeof draft === 'object' ? draft : {};
  const body = {};
  for (const key of MUSIC_KEYS) body[key] = source[key] === true;
  return body;
}

/** 503 `unavailable`: the add-on settings are not reachable from the web server (nothing to retry). */
export function isUnavailable(err) {
  return Boolean(err) && err.status === 503 && err.code === 'unavailable';
}

export function describeMusicError(err) {
  return describeError(err);
}

/** The error line of a failed save. Every failure (also a 503) keeps the draft and the controls on screen. */
export function saveFailureText(err) {
  return `Not saved. ${describeMusicError(err)}`;
}

/** Where focus goes when a save ends: 'status' / 'error' for a user who pressed Save, else null (leave focus alone). */
export function focusAfterSave(wasOnSave, ok) {
  if (!wasOnSave) return null;
  return ok ? 'status' : 'error';
}

/** The text of the unsaved-changes dialog of the Display tab for the display draft and the music draft. */
export function leaveMessage(displayDirty, musicDirty) {
  const what = displayDirty && musicDirty ? 'display and music playback' : musicDirty ? 'music playback' : 'display';
  return `You have ${what} changes that are not saved. Leave without saving them?`;
}
