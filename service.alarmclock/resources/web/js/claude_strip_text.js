// WORDING OF THE SAMPLE CLAUDE STRIP IN THE DISPLAY PREVIEW. This one table is the only place that decides what the preview
// says; it is an ASSUMPTION about the strip the TV skin draws (the TV side is built separately) and has to be aligned with
// the real wording (the TV strings of the skin) when that lands. Nothing else in the web UI depends on these texts.
//
// What the TV is told (docs/SPEC.md 16.6): `ok` shows the counts, `source` shows "status unknown" (never "idle"), `offline`
// shows the reason. The preview cannot know the real counts, so each sample is a fixed, plausible example.
export const SEP = ' · ';

// tone: how the preview colours the line (claude_preview.js): attention (amber), problem (red), normal (white), quiet (dimmed white)
export const STRIP_SAMPLES = Object.freeze([
  Object.freeze({ id: 'needs_you', label: 'One needs you, two working', tone: 'attention', text: `Claude: 1 needs you${SEP}2 working` }),
  Object.freeze({ id: 'failed', label: 'One failed, one working', tone: 'problem', text: `Claude: 1 failed${SEP}1 working` }),
  Object.freeze({ id: 'working', label: 'Three working', tone: 'normal', text: 'Claude: 3 working' }),
  Object.freeze({ id: 'idle', label: 'All idle', tone: 'quiet', text: 'Claude: all idle' }),
  Object.freeze({ id: 'unknown', label: 'Status unknown (the bridge has no usable data)', tone: 'quiet', text: 'Claude: status unknown' }),
  Object.freeze({ id: 'offline', label: 'Offline (the bridge cannot be reached)', tone: 'problem', text: `Claude: offline${SEP}check bridge settings` }),
]);

export const DEFAULT_SAMPLE = 'needs_you';

// Shown under the preview box (never over it), like the music band's caption.
export const STRIP_CAPTION = 'The Claude line in the preview is a sample: the TV shows the real counts.';
