// Pure helpers behind the Sounds tab: which alarms use a sound, the delete warning, storage used, rename checks.
import { NAME_MAX, SOUND_LIMITS, megabytes } from './limits.js';
import { formatBytes } from './upload.js';

/** Alarms whose custom sound is `soundId` (the server lets such a sound be deleted; those alarms then play the default). */
export function affectedAlarms(alarms, soundId) {
  if (!Array.isArray(alarms)) return [];
  return alarms.filter((a) => a && a.sound && a.sound.type === 'custom' && a.sound.id === soundId);
}

/** The delete confirmation text; alarm labels are plain strings for textContent (the dialog never parses HTML). */
export function deleteMessage(soundName, affected, shown = 8) {
  const head = `Delete "${soundName}"? This cannot be undone.`;
  if (!affected.length) return `${head} No alarm uses this sound.`;
  const names = affected.slice(0, shown).map((a) => `${a.label || 'Alarm'} (${a.time})`);
  const more = affected.length > shown ? ` and ${affected.length - shown} more` : '';
  const many = affected.length === 1 ? 'This alarm uses' : 'These alarms use';
  return `${head} ${many} it and will play the default sound instead: ${names.join(', ')}${more}.`;
}

/** Bytes taken by uploaded sounds (the built-in default does not count against the quota). */
export function usedBytes(sounds) {
  if (!Array.isArray(sounds)) return 0;
  return sounds.reduce((sum, s) => sum + (s && !s.builtin && Number.isFinite(s.size) ? s.size : 0), 0);
}

export function quotaText(sounds) {
  return `Used ${formatBytes(usedBytes(sounds))} of ${megabytes(SOUND_LIMITS.totalBytes)}`;
}

/** A message when the file would not fit in what is left of the quota, else ''. */
export function quotaProblem(sounds, file) {
  const left = SOUND_LIMITS.totalBytes - usedBytes(sounds);
  if (file && file.size > left) return `There is only ${formatBytes(Math.max(0, left))} of storage left and this file is ${formatBytes(file.size)}. Delete a sound you no longer need first.`;
  return '';
}

/** {ok, name} or {ok: false, message} for a typed new name (whitespace collapsed like the server does). */
export function checkRename(text) {
  const name = String(text ?? '').split(/\s+/).filter(Boolean).join(' ');
  if (!name) return { ok: false, message: 'Type a name.' };
  if (name.length > NAME_MAX) return { ok: false, message: `The name can be at most ${NAME_MAX} characters.` };
  return { ok: true, name };
}
