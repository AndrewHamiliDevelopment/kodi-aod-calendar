// Pure layout of the sample Claude strip in the Display preview, in 1920x1080 stage pixels (`scale` turns it into CSS pixels
// of the preview box like every other preview control). The position is an assumption: one line along the bottom edge,
// below the music band (which ends at y 1018). Align it, and the wording in claude_strip_text.js, with the TV skin later.
import { controlToCss } from './preview.js';
import { STRIP_SAMPLES } from './claude_strip_text.js';

export const STRIP = Object.freeze({ x: 96, y: 1024, w: 1728, h: 40, font: 'font37' });

const TONE = Object.freeze({
  attention: Object.freeze({ color: '#FFB000', opacity: 1 }),
  problem: Object.freeze({ color: '#F28B82', opacity: 1 }),
  normal: Object.freeze({ color: '#FFFFFF', opacity: 1 }),
  quiet: Object.freeze({ color: '#FFFFFF', opacity: 0.75 }),
});

/** {visible, text, tone} for a sample id; hidden for null or an unknown id. */
export function planStrip(sampleId) {
  const sample = STRIP_SAMPLES.find((entry) => entry.id === sampleId);
  return sample ? { visible: true, text: sample.text, tone: sample.tone } : { visible: false, text: '', tone: 'normal' };
}

/** The label control of a plan (the shape of the planned server controls), or null while hidden. */
export function stripControl(plan) {
  if (!plan || !plan.visible) return null;
  const tone = TONE[plan.tone] || TONE.normal;
  return { kind: 'label', x: STRIP.x, y: STRIP.y, w: STRIP.w, h: STRIP.h, font: STRIP.font, color: tone.color, align: 'left', opacity: tone.opacity, text: plan.text };
}

/** {text, css} for a plan at `scale`, or null while hidden. */
export function stripCss(plan, scale) {
  const control = stripControl(plan);
  return control ? { text: control.text, css: controlToCss(control, scale) } : null;
}
