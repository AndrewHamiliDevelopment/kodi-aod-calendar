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

/**
 * [id, label] pairs for the editor's picker. Sounds that share a name get their size appended ("beep (120 KB)"), and a
 * counter when the size is the same too ("twin (4.9 KB, 1)"), so two entries never read the same.
 */
export function soundOptionLabels(sounds) {
  const list = Array.isArray(sounds) ? sounds : [];
  const byName = new Map();
  for (const s of list) byName.set(s.name, (byName.get(s.name) || 0) + 1);
  const withSize = list.map((s) => (byName.get(s.name) > 1 ? `${s.name} (${formatBytes(s.size)})` : s.name));
  const bySized = new Map();
  for (const label of withSize) bySized.set(label, (bySized.get(label) || 0) + 1);
  const seen = new Map();
  return list.map((s, i) => {
    let label = withSize[i];
    if (bySized.get(label) > 1) {
      const n = (seen.get(label) || 0) + 1;
      seen.set(label, n);
      label = `${label.slice(0, -1)}, ${n})`;
    }
    return [s.id, label];
  });
}

/** True when the form chose a custom sound that the (fresh) sound list no longer has. */
export function chosenSoundMissing(form, sounds) {
  if (!form || form.sound_type !== 'custom' || !Array.isArray(sounds)) return false;
  return !sounds.some((s) => s.id === form.sound_id);
}
