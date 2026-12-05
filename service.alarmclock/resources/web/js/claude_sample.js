// The sample Claude strip drawn inside the preview box, between the content and the dim overlay (like the music band).
// It is a sample: the caption that says so lives under the box (preview_view.js). createClaudeSample() -> {el, set, render}.
import { h, applyStyle } from './dom.js';
import { planStrip, stripCss } from './claude_preview.js';

export function createClaudeSample() {
  const el = h('div', { class: 'claude-band', 'aria-hidden': 'true', hidden: true });
  const line = h('div', { class: 'claude-text', hidden: true });
  el.append(line);
  let plan = planStrip(null);
  let scale = 0;

  function paint() {
    const item = stripCss(plan, scale);
    el.hidden = !item;
    line.hidden = !item;
    if (!item) return;
    applyStyle(line, item.css);
    if (line.textContent !== item.text) line.textContent = item.text;
  }

  return {
    el,
    /** The sample id (or null to hide it): redraws at once, with `nextScale` when given. */
    set(sampleId, nextScale) {
      plan = planStrip(sampleId);
      if (typeof nextScale === 'number' && nextScale > 0) scale = nextScale;
      paint();
    },
    render(nextScale) {
      scale = nextScale;
      paint();
    },
  };
}
