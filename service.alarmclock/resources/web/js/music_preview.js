// Pure layout of the sample music band in the Display preview. It mirrors resources/lib/aod/music_band.py (plan_band,
// _clip and the geometry) and group 9400 of skins/Default/1080i/aod.xml, in 1920x1080 stage pixels; `scale` turns it into
// CSS pixels of the preview box exactly like the other preview controls. The browser cannot know what is playing, so
// the text is a fixed sample; only the layout rules are the device's.
import { controlToCss } from './preview.js';

export const BAND = Object.freeze({
  cover: Object.freeze({ x: 96, y: 930, size: 80 }),
  textLeftWithCover: 196,
  textLeft: 96,
  textWidth: 460,
  lineHeight: 44,
  titleTop: 930,
  lineTop: 974,
});

export const TEXT_MAX_CHARS = 200;     // safety cap on a text line the device hands to Kodi; the TV label scrolls text wider than the band
export const SEPARATOR = ' - ';        // between artist and album on the second line
// Shown under the preview box (never over it) while the sample band is drawn: the browser cannot know what is playing.
export const SAMPLE_CAPTION = 'The music band in the preview is a sample: the TV shows the real track.';
// On the TV the band is drawn by the skin XML, UNDER the layer renderer's controls (digital and custom mode add their
// controls on top of the XML). So in Custom mode a picture over the bottom-left corner hides the band there. In the other
// modes the XML groups (analog, calendar) are drawn together with the band in XML order, band above, as the preview does.
export const COVERED_CAPTION = 'In this layout a picture covers the music band on the TV.';
export const COVER_MIN_OPACITY = 0.05;                 // a picture fainter than this is taken as not covering anything
// cover + text area of group 9400, in stage pixels: x 96..656, y 930..1018
export const BAND_RECT = Object.freeze({
  x: BAND.textLeft,
  y: BAND.titleTop,
  w: BAND.textLeftWithCover + BAND.textWidth - BAND.textLeft,
  h: BAND.lineTop + BAND.lineHeight - BAND.titleTop,
});

export const SAMPLE = Object.freeze({ title: 'Song title', artist: 'Artist', album: 'Album' });

const COVER_COLOR = '#5A6573';
const str = (value) => (typeof value === 'string' ? value : '');

/** One line for the band: brackets become parentheses; only an absurdly long text is cut, with "..." (music_band._clip). */
export function clip(text, limit = TEXT_MAX_CHARS) {
  const clean = str(text).replace(/\[/g, '(').replace(/\]/g, ')');
  return clean.length <= limit ? clean : `${clean.slice(0, limit - 3).trimEnd()}...`;
}

const HIDDEN = Object.freeze({ visible: false, cover: false, lines: Object.freeze([]), left: BAND.textLeft });

/**
 * What the sample band shows for the (draft) music options: {visible, cover, lines: [title, second line], left}.
 * Hidden while the main switch is off, or when neither text nor cover is wanted, or when there is nothing to show.
 */
export function planBand(options, sample = SAMPLE) {
  const o = options && typeof options === 'object' ? options : {};
  const now = o.music_show_now_playing === true;
  const cover = o.music_show_cover_art === true;
  if (o.aod_during_music !== true || !(now || cover)) return { ...HIDDEN, lines: [] };
  let lines = [];
  if (now) {
    const s = sample && typeof sample === 'object' ? sample : SAMPLE;
    const title = str(s.title);
    const artist = str(s.artist);
    const album = str(s.album);
    if (title) {
      lines = [clip(title), clip([artist, album].filter(Boolean).join(SEPARATOR))];
    } else {                                            // no title: artist (else album) leads, the album follows
      const [first = '', second = ''] = [artist, album].filter(Boolean);
      lines = [clip(first), clip(second)];
    }
  }
  if (!cover && !lines.some(Boolean)) return { ...HIDDEN, lines: [] };
  return { visible: true, cover, lines, left: cover ? BAND.textLeftWithCover : BAND.textLeft };
}

/** The controls of a plan in stage pixels (the same shape the preview draws for server controls) plus a `role`. */
export function bandControls(plan) {
  if (!plan || !plan.visible) return [];
  const out = [];
  if (plan.cover) {
    out.push({ role: 'cover', kind: 'rect', x: BAND.cover.x, y: BAND.cover.y, w: BAND.cover.size, h: BAND.cover.size, color: COVER_COLOR, opacity: 1 });
  }
  const [title = '', line = ''] = plan.lines || [];
  if (title) {
    out.push({ role: 'title', kind: 'label', x: plan.left, y: BAND.titleTop, w: BAND.textWidth, h: BAND.lineHeight, font: 'font37', color: '#FFFFFF', align: 'left', opacity: 1, text: title });
  }
  if (line) {
    out.push({ role: 'line', kind: 'label', x: plan.left, y: BAND.lineTop, w: BAND.textWidth, h: BAND.lineHeight, font: 'font37', color: '#FFFFFF', align: 'left', opacity: 0.8, text: line });
  }
  return out;
}

/** [{role, text, css}] for a plan at `scale` (CSSOM property names). The title is bold, as on the device. */
export function bandCss(plan, scale) {
  return bandControls(plan).map((control) => {
    const css = controlToCss(control, scale);
    if (control.role === 'title') css.fontWeight = '700';
    return { role: control.role, text: control.text || '', css };
  });
}

/**
 * True when a planned `image` control (a picture, an ASCII art image, a digit sprite) overlaps the band area with an
 * opacity above COVER_MIN_OPACITY. Labels are text and never counted; rectangles that only touch the band's edge do not
 * overlap it. `controls` are the stage-pixel controls of POST /api/aod/controls.
 */
export function bandCovered(controls) {
  if (!Array.isArray(controls)) return false;
  const finite = (value) => typeof value === 'number' && Number.isFinite(value);
  return controls.some((c) => {
    if (!c || typeof c !== 'object' || c.kind !== 'image') return false;
    if (!(finite(c.x) && finite(c.y) && finite(c.w) && finite(c.h)) || c.w <= 0 || c.h <= 0) return false;
    const opacity = finite(c.opacity) ? c.opacity : 1;
    if (!(opacity > COVER_MIN_OPACITY)) return false;
    return c.x < BAND_RECT.x + BAND_RECT.w && c.x + c.w > BAND_RECT.x
      && c.y < BAND_RECT.y + BAND_RECT.h && c.y + c.h > BAND_RECT.y;
  });
}

/**
 * Where the sample band goes in the preview and what to say: {under, caption}. `under` (the band below the stage's
 * controls, as the TV draws a covering picture over it) only in Custom mode with a covering picture and a visible band;
 * `caption` is then COVERED_CAPTION, else ''.
 */
export function bandPlacement(mode, controls, plan) {
  const under = mode === 'custom' && Boolean(plan && plan.visible) && bandCovered(controls);
  return { under, caption: under ? COVERED_CAPTION : '' };
}
