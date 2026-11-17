// Pure model of the Playback options panel (the "playback" section of the config, SPEC section 4).
import { BOUNDS } from './limits.js';

export const PLAYBACK_KEYS = Object.freeze(['resume_after_alarm', 'restore_volume', 'override_mute', 'yield_aod_to_playback', 'grace_minutes']);

// Plain-English text for each option; what is stopped, what is restored and when the TV is left alone.
export const OPTIONS = Object.freeze([
  { key: 'resume_after_alarm', type: 'bool', label: 'Resume what was playing afterwards',
    hint: 'An alarm always stops whatever is playing on the TV. When it ends, the music or video that was playing starts again where it left off (live TV and streams carry on live).' },
  { key: 'restore_volume', type: 'bool', label: 'Put the volume back afterwards',
    hint: 'The alarm sets its own volume while it rings. When it ends, the TV volume goes back to what it was before.' },
  { key: 'override_mute', type: 'bool', label: 'Unmute the TV for the alarm',
    hint: 'If the TV is muted when an alarm rings, it is unmuted so you can hear it, and muted again afterwards.' },
  { key: 'yield_aod_to_playback', type: 'bool', label: 'Close the clock display when something starts playing',
    hint: 'The always-on clock display steps aside when you start music or a video, and never interrupts anything that is already playing.' },
  { key: 'grace_minutes', type: 'number', label: 'Late alarm grace period (minutes)',
    hint: 'If the device was off or busy at the alarm time, the alarm still rings when it comes back within this many minutes. After that the alarm is skipped.' },
]);

/** Only the five known keys of a server object, or null. */
export function readPlayback(data) {
  if (!data || typeof data !== 'object') return null;
  const out = {};
  for (const key of PLAYBACK_KEYS) out[key] = data[key];
  return out;
}

function toInt(value) {
  if (typeof value === 'number') return Number.isInteger(value) ? value : NaN;
  if (typeof value === 'string' && /^-?\d+$/.test(value.trim())) return Number(value.trim());
  return NaN;
}

/** The PUT body: exactly the five keys (the server answers 422 for any other key). */
export function toBody(draft) {
  return {
    resume_after_alarm: Boolean(draft.resume_after_alarm),
    restore_volume: Boolean(draft.restore_volume),
    override_mute: Boolean(draft.override_mute),
    yield_aod_to_playback: Boolean(draft.yield_aod_to_playback),
    grace_minutes: toInt(draft.grace_minutes),
  };
}

export function validatePlayback(draft) {
  const b = BOUNDS.grace_minutes;
  const n = toInt(draft.grace_minutes);
  if (Number.isNaN(n)) return [{ field: 'grace_minutes', message: `The grace period must be a whole number of minutes between ${b.min} and ${b.max}.` }];
  if (n < b.min || n > b.max) return [{ field: 'grace_minutes', message: `The grace period must be between ${b.min} and ${b.max} minutes.` }];
  return [];
}
