// The sample music band drawn inside the preview box, between the preview content and the dim overlay (on the device the
// band group comes before the dim image too). It is a sample: the text is fixed; the caption that says so lives
// under the preview box (preview_view.js), because nothing may be drawn over the preview that the TV does not show.
// createMusicSample() -> {el, set(options), render(scale)}; no network, nothing is stored.
import { h, applyStyle } from './dom.js';
import { planBand, bandCss } from './music_preview.js';

export function createMusicSample() {
  const el = h('div', { class: 'music-band', 'aria-hidden': 'true', hidden: true });
  const nodes = {};                       // role -> element, created on first use and kept
  let plan = planBand(null);
  let scale = 0;

  function paint() {
    el.hidden = !plan.visible;
    const items = bandCss(plan, scale);
    for (const item of items) {
      let node = nodes[item.role];
      if (!node) {
        node = h('div', { class: item.role === 'cover' ? 'music-cover' : 'music-text' });
        nodes[item.role] = node;
        el.append(node);
      }
      node.hidden = false;
      applyStyle(node, item.css);
      if (node.textContent !== item.text) node.textContent = item.text;
    }
    for (const [role, node] of Object.entries(nodes)) {
      if (!items.some((item) => item.role === role)) node.hidden = true;
    }
  }

  return {
    el,
    /** The (draft) music options: redraws at once, with `nextScale` when given, else the scale of the last render. */
    set(options, nextScale) {
      plan = planBand(options);
      if (typeof nextScale === 'number' && nextScale > 0) scale = nextScale;
      paint();
    },
    render(nextScale) {
      scale = nextScale;
      paint();
    },
  };
}
