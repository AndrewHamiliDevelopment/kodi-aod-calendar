// The live preview box: a 16:9 stage drawn from the 1920x1080 skin space, scaled to the box width.
//  - digital and custom: the controls planned by the server (POST /api/aod/controls), re-fetched every second, so
//    layout and digit metrics live only in Python;
//  - analog and calendar: drawn here from handAngles / monthGrid (preview.js), the way the device draws them.
// Background and dim are drawn like on the device: the background fills the stage, the black dim overlay goes on top.
import { h, applyStyle } from './dom.js';
import { createMusicSample } from './music_sample.js';
import { SAMPLE_CAPTION } from './music_preview.js';
import {
  scaleFor, controlToCss, cssUrl, mediaUrl, normColor, localNaiveIso, nowParts, analogControls, calendarControls,
} from './preview.js';

export const TICK_MS = 1000;
export const SMOOTH_TICK_MS = 100;

// `clock` is the browser's clock on purpose: the preview shows the viewer's local time (what a Kodi device in the same
// zone shows); the server is sent the same naive local time so digital/custom previews agree with analog/calendar.
export function createPreviewView({ fetchControls, getAlarms = () => [], getNextAlarm = () => null, getSnoozeUntil = () => null,
  onProblem = () => {}, clock = () => new Date() }) {
  const stage = h('div', { class: 'preview-stage' });
  const dim = h('div', { class: 'preview-dim' });
  const band = createMusicSample();          // the sample music band: above the clock, below the dim overlay
  const box = h('div', { class: 'preview-box', role: 'img', 'aria-label': 'Preview of the display' }, stage, band.el, dim);
  const caption = h('p', { class: 'hint music-caption', hidden: true }, SAMPLE_CAPTION);   // under the box, never over it
  const el = h('div', { class: 'preview-wrap' }, box, caption);

  let draft = null;
  let controls = [];
  let scale = 0;
  let version = 0;
  let inFlight = false;
  let again = false;
  let timer = null;
  let running = false;
  let observer = null;
  const nodes = [];

  const mode = () => (draft && typeof draft.mode === 'string' ? draft.mode : 'digital');
  const section = (name) => (draft && draft[name] && typeof draft[name] === 'object' ? draft[name] : {});

  function paintBackground() {
    const common = section('common');
    const bg = common.background && typeof common.background === 'object' ? common.background : {};
    const props = { backgroundColor: '#000000', backgroundImage: 'none' };
    if (bg.type === 'image') {
      const url = cssUrl(mediaUrl(bg.value));
      if (url) Object.assign(props, { backgroundImage: url, backgroundSize: 'cover', backgroundPosition: 'center', backgroundRepeat: 'no-repeat' });
    } else {
      props.backgroundColor = normColor(bg.value) || '#000000';
    }
    applyStyle(stage, props);
    const level = typeof common.dim_level === 'number' && Number.isFinite(common.dim_level) ? Math.min(1, Math.max(0, common.dim_level)) : 0;
    applyStyle(dim, { opacity: level });
  }

  function render() {
    scale = scaleFor(box.clientWidth);
    band.render(scale);
    controls.forEach((control, index) => {
      let node = nodes[index];
      if (!node) {
        node = h('div', { class: 'pc', 'aria-hidden': 'true' });
        nodes[index] = node;
        stage.append(node);
      }
      applyStyle(node, controlToCss(control, scale));
      node.classList.toggle('pc-label', control.kind === 'label');
      const text = control.kind === 'label' && typeof control.text === 'string' ? control.text : '';
      if (node.textContent !== text) node.textContent = text;
    });
    while (nodes.length > controls.length) nodes.pop().remove();
  }

  async function refetch() {
    if (!draft || (mode() !== 'digital' && mode() !== 'custom')) return;   // the other modes are drawn here
    if (inFlight) {
      again = true;
      return;
    }
    inFlight = true;
    const mine = version;
    try {
      const result = await fetchControls({ aod: draft, now: localNaiveIso(clock()) });
      if (!running) return;
      if (mine === version) {
        controls = Array.isArray(result && result.controls) ? result.controls : [];
        render();
        onProblem(null);
      } else {
        again = true;
      }
    } catch (err) {
      if (running) onProblem(err);
    } finally {
      inFlight = false;
      if (again && running) {
        again = false;
        refetch();
      }
    }
  }

  function tick() {
    if (!draft) return;
    const now = nowParts(clock());
    const current = mode();
    if (current === 'analog') {
      controls = analogControls(section('analog'), now);
      render();
    } else if (current === 'calendar') {
      controls = calendarControls(section('calendar'), now, getAlarms(), getNextAlarm(), getSnoozeUntil());
      render();
    } else if (!document.hidden) {
      refetch();
    }
  }

  function interval() {
    const analog = section('analog');
    return mode() === 'analog' && analog.show_seconds && analog.smooth_seconds ? SMOOTH_TICK_MS : TICK_MS;
  }

  function schedule() {
    if (timer !== null) clearTimeout(timer);
    timer = null;
    if (!running) return;
    timer = setTimeout(() => {
      timer = null;
      if (!document.hidden) tick();
      schedule();
    }, interval());
  }

  const onVisibility = () => {
    if (running && !document.hidden) tick();
  };

  return {
    el,
    /** The draft music options of the Music section (or null): shows or hides the sample band; no request is made. */
    setMusic(options) {
      band.set(options, scaleFor(box.clientWidth));
      caption.hidden = band.el.hidden;
      box.setAttribute('aria-label', band.el.hidden ? 'Preview of the display' : 'Preview of the display, with a sample of the music band');
    },
    /** A new draft (a private copy): redraws at once, and refetches the planned controls for digital and custom. */
    setDraft(next) {
      draft = next;
      version += 1;
      onProblem(null);
      paintBackground();
      if (mode() === 'digital' || mode() === 'custom') {
        // keep the last frame while the next one loads; analog and calendar replace it synchronously
        if (inFlight) again = true;
      }
      tick();
      schedule();
    },
    start() {
      if (running) return;
      running = true;
      if (typeof ResizeObserver === 'function') {
        observer = new ResizeObserver(() => render());
        observer.observe(box);
      }
      document.addEventListener('visibilitychange', onVisibility);
      tick();
      schedule();
    },
    stop() {
      running = false;
      if (timer !== null) clearTimeout(timer);
      timer = null;
      if (observer) observer.disconnect();
      observer = null;
      document.removeEventListener('visibilitychange', onVisibility);
    },
  };
}
