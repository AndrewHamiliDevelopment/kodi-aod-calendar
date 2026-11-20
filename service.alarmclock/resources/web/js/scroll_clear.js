// Keeps a focused field clear of the bars that cover the page edges: the sticky preview at the top of the Display tab
// (single column) and the fixed action bar at the bottom of the tabs that have one. The browser scrolls a focused
// element into view, but not out from under a bar, unless the page has scroll padding. The padding follows the
// measured bar heights through two custom properties on <html> (see `html` in app.css), set only while a tab is mounted.

export const GAP = 8;                       // extra pixels between a bar and the focused field

const px = (value) => (typeof value === 'number' && Number.isFinite(value) && value > 0 ? value : 0);

/**
 * Pure: the scroll padding {top, bottom} in pixels for measured bars. The preview only hides fields when it is sticky
 * and as wide as the page (one column; side by side with the form it hides nothing); the action bar only when fixed.
 */
export function clearance({ previewHeight = 0, previewTop = 0, previewSticky = false, previewWidth = 0, panelWidth = 0, barHeight = 0, barFixed = false } = {}) {
  const covers = Boolean(previewSticky) && px(previewHeight) > 0 && px(previewWidth) >= px(panelWidth) * 0.75;
  return {
    top: covers ? Math.ceil(px(previewTop) + px(previewHeight)) + GAP : 0,
    bottom: Boolean(barFixed) && px(barHeight) > 0 ? Math.ceil(px(barHeight)) + GAP : 0,
  };
}

/**
 * Measures `.display-preview` and `.action-bar` inside `panel` now and whenever they resize or the panel's content changes,
 * and sets --scroll-pad-top / --scroll-pad-bottom on `root`. Returns stop(): removes the observers and the properties.
 */
export function trackClearance(panel, root = document.documentElement) {
  let resize = null;
  let mutate = null;
  let stopped = false;
  let observed = [];

  function measure() {
    if (stopped) return;
    const preview = panel.querySelector('.display-preview');
    const bar = panel.querySelector('.action-bar');
    const previewStyle = preview ? getComputedStyle(preview) : null;
    const barStyle = bar ? getComputedStyle(bar) : null;
    const previewBox = preview ? preview.getBoundingClientRect() : null;
    const pad = clearance({
      previewHeight: previewBox ? previewBox.height : 0,
      previewTop: previewStyle ? parseFloat(previewStyle.top) : 0,
      previewSticky: Boolean(previewStyle) && previewStyle.position === 'sticky',
      previewWidth: previewBox ? previewBox.width : 0,
      panelWidth: panel.getBoundingClientRect().width,
      barHeight: bar ? bar.getBoundingClientRect().height : 0,
      barFixed: Boolean(barStyle) && barStyle.position === 'fixed',
    });
    root.style.setProperty('--scroll-pad-top', `${pad.top}px`);
    root.style.setProperty('--scroll-pad-bottom', `${pad.bottom}px`);
    const targets = [panel, preview, bar].filter(Boolean);
    if (resize && (targets.length !== observed.length || targets.some((el, i) => el !== observed[i]))) {
      resize.disconnect();                                    // only when the bars changed: observing fires the callback again
      for (const el of targets) resize.observe(el);
      observed = targets;
    }
  }

  if (typeof ResizeObserver === 'function') resize = new ResizeObserver(measure);
  if (typeof MutationObserver === 'function') {
    mutate = new MutationObserver(measure);
    mutate.observe(panel, { childList: true, subtree: true });
  }
  measure();

  return function stop() {
    stopped = true;
    if (resize) resize.disconnect();
    if (mutate) mutate.disconnect();
    root.style.removeProperty('--scroll-pad-top');
    root.style.removeProperty('--scroll-pad-bottom');
  };
}
