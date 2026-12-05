// The live preview box: a 16:9 stage drawn from the 1920x1080 skin space, scaled to the box width.
//  - digital and custom: the controls planned by the server (POST /api/aod/controls), re-fetched every second, so
//    layout and digit metrics live only in Python;
//  - analog and calendar: drawn here from handAngles (preview.js) and the Month / Day layouts (calendar_preview.js), the way the
//    device draws them; the calendar's events are samples in the feeds' colours (a caption under the box says so).
// Background and dim are drawn like on the device: the background fills the box under everything, the black dim overlay
// goes on top. The sample music band sits above the stage, except in Custom mode when a picture covers its corner: the TV
// draws the band in XML under the layer controls, so there it goes between the background and the stage (bandPlacement).
import { h, applyStyle } from './dom.js';
import { createMusicSample } from './music_sample.js';
import { SAMPLE_CAPTION, bandPlacement } from './music_preview.js';
import { createClaudeSample } from './claude_sample.js';
import { STRIP_CAPTION } from './claude_strip_text.js';
import {
  scaleFor, controlToCss, cssUrl, mediaUrl, normColor, localNaiveIso, nowParts, analogControls,
} from './preview.js';
import { calendarViewControls, hasSamples, SAMPLE_CAPTION as EVENTS_CAPTION } from './calendar_preview.js';

export const TICK_MS = 1000;
export const SMOOTH_TICK_MS = 100;

// `clock` is the browser's clock on purpose: the preview shows the viewer's local time (what a Kodi device in the same
// zone shows); the server is sent the same naive local time so digital/custom previews agree with analog/calendar.
export function createPreviewView({ fetchControls, getAlarms = () => [], getNextAlarm = () => null, getSnoozeUntil = () => null,
  onProblem = () => {}, clock = () => new Date() }) {
  const bg = h('div', { class: 'preview-bg' });          // the background colour or picture, under the band and the stage
  const stage = h('div', { class: 'preview-stage' });
  const dim = h('div', { class: 'preview-dim' });
  const band = createMusicSample();          // the sample music band: above the clock (or under a covering picture), below the dim
  const strip = createClaudeSample();         // the sample Claude status line: bottom edge, above the stage, below the dim
  const box = h('div', { class: 'preview-box', role: 'img', 'aria-label': 'Preview of the display' }, bg, stage, band.el, dim);
  box.insertBefore(strip.el, band.el);
  const caption = h('p', { class: 'hint music-caption', hidden: true }, SAMPLE_CAPTION);   // under the box, never over it
  const coveredCaption = h('p', { class: 'hint music-caption', hidden: true });
  const eventsCaption = h('p', { class: 'hint music-caption', hidden: true }, EVENTS_CAPTION);   // the calendar's sample events
  const claudeCaption = h('p', { class: 'hint music-caption', hidden: true }, STRIP_CAPTION);
  const el = h('div', { class: 'preview-wrap' }, box, caption, coveredCaption, eventsCaption, claudeCaption);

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

  function dimLevel() {
    const level = section('common').dim_level;
    return typeof level === 'number' && Number.isFinite(level) ? Math.min(1, Math.max(0, level)) : 0;
  }

  function paintBackground() {
    const common = section('common');
    const back = common.background && typeof common.background === 'object' ? common.background : {};
    const props = { backgroundColor: '#000000', backgroundImage: 'none' };
    if (back.type === 'image') {
      const url = cssUrl(mediaUrl(back.value));
      if (url) Object.assign(props, { backgroundImage: url, backgroundSize: 'cover', backgroundPosition: 'center', backgroundRepeat: 'no-repeat' });
    } else {
      props.backgroundColor = normColor(back.value) || '#000000';
    }
    applyStyle(bg, props);
    applyStyle(dim, { opacity: dimLevel() });
  }

  function describeBox() {                     // the box's name says which samples it holds
    const parts = [band.el.hidden ? '' : 'a sample of the music band', strip.el.hidden ? '' : 'a sample of the Claude status line'].filter(Boolean);
    box.setAttribute('aria-label', parts.length ? `Preview of the display, with ${parts.join(' and ')}` : 'Preview of the display');
  }

  /** Puts the sample band above or under the stage and shows the "a picture covers it" caption when it is under. */
  function placeBand() {
    const { under, caption: text } = bandPlacement(mode(), controls, { visible: !band.el.hidden });
    const wanted = under ? stage : dim;
    if (band.el.nextSibling !== wanted) box.insertBefore(band.el, wanted);
    coveredCaption.hidden = !text;
    if (coveredCaption.textContent !== text) coveredCaption.textContent = text;
  }

  function render() {
    scale = scaleFor(box.clientWidth);
    band.render(scale);
    strip.render(scale);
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
    placeBand();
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
      controls = calendarViewControls(section('calendar'), now, getAlarms(), getNextAlarm(), getSnoozeUntil(), dimLevel());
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
      placeBand();
      describeBox();
    },
    /** The sample id of the Claude status line (or null): shows or hides the sample line; no request is made. */
    setClaude(sampleId) {
      strip.set(sampleId, scaleFor(box.clientWidth));
      claudeCaption.hidden = strip.el.hidden;
      describeBox();
    },
    /** A new draft (a private copy): redraws at once, and refetches the planned controls for digital and custom. */
    setDraft(next) {
      draft = next;
      version += 1;
      onProblem(null);
      paintBackground();
      eventsCaption.hidden = !(mode() === 'calendar' && hasSamples(section('calendar')));
      if (mode() === 'digital' || mode() === 'custom') {
        // keep the last frame while the next one loads; analog and calendar replace it synchronously
        if (inFlight) again = true;
      }
      tick();
      placeBand();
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
