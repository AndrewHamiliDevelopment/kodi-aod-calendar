// ASCII art -> PNG, drawn in the browser so the TV needs no monospace font and the columns line up exactly.
//
// The device shows an `ascii` layer as an ordinary picture (a media id, see aod/modes_custom.py), so what matters is the
// PNG: a transparent background, one character per grid cell, cells of a fixed integer size.
//
// The grid:
//  - cell width  = the measured advance of one glyph of the generic `monospace` family at `fontPx`, rounded UP to a whole
//                  pixel (measured once per size with measureText, so the columns line up whatever font the browser maps
//                  `monospace` to). If the measurement is unusable the fallback is FALLBACK_CELL_WIDTH_RATIO * fontPx.
//  - cell height = ceil(fontPx * CELL_HEIGHT_RATIO). Every character is drawn on its own cell, vertically centred
//                  (textBaseline 'middle'), so the rows are evenly spaced and nothing depends on font metrics.
// Text policy: line breaks are CRLF, CR or LF; a tab moves to the next multiple of TAB_WIDTH columns; other control
// characters are dropped; columns are counted in code points, so a wide glyph (emoji, CJK) takes ONE cell and is not
// special-cased (it may overlap its neighbour). Trailing spaces and trailing blank lines are not part of the art.
// Pure except for renderAscii / canvasToBlob, which take a canvas factory so tests can run without a browser.
import { IMAGE_LIMITS } from './limits.js';

export const CELL_HEIGHT_RATIO = 1.2;
export const FALLBACK_CELL_WIDTH_RATIO = 0.6;
export const TAB_WIDTH = 4;
export const MAX_CHARS = 60000;                 // a typing guard: far above any art that fits the pixel limits at the smallest size
export const FONT_SIZES = Object.freeze([16, 24, 32, 48]);   // CSS px per character: more means a sharper picture
export const DEFAULT_FONT_PX = 32;

/** The state of the editor: what the textarea, colour and size hold. */
export const newAsciiDraft = () => ({ text: '', color: '#FFFFFF', fontPx: DEFAULT_FONT_PX });

const COLOR_RE = /^#[0-9a-fA-F]{6}$/;

/** "#aabbcc" -> "#AABBCC"; anything else (including CSS injection attempts) -> white. */
export function normalizeColor(value) {
  return typeof value === 'string' && COLOR_RE.test(value) ? value.toUpperCase() : '#FFFFFF';
}

/** The lines of the art after the text policy above: an array of strings, no trailing blank lines, no trailing spaces. */
export function normalizeLines(text) {
  if (text === null || text === undefined) return [];
  const lines = String(text).replace(/\r\n?/g, '\n').split('\n').map((raw) => {
    let line = '';
    let column = 0;
    for (const ch of raw) {
      if (ch === '\t') {
        const stop = TAB_WIDTH - (column % TAB_WIDTH);
        line += ' '.repeat(stop);
        column += stop;
      } else if (/[\u0000-\u001f\u007f]/.test(ch)) {
        continue;
      } else {
        line += ch;
        column += 1;
      }
    }
    return line.replace(/ +$/, '');
  });
  while (lines.length && lines[lines.length - 1] === '') lines.pop();
  return lines;
}

/** {cols, rows}: the widest line (code points) and the number of lines. */
export function asciiMetrics(text) {
  const lines = normalizeLines(text);
  let cols = 0;
  for (const line of lines) cols = Math.max(cols, [...line].length);
  return { cols, rows: lines.length };
}

/** The integer cell for a font size and a measured glyph width. */
export function cellSize(fontPx, glyphWidth) {
  const usable = typeof glyphWidth === 'number' && Number.isFinite(glyphWidth) && glyphWidth > 0;
  return {
    cellW: Math.max(1, Math.ceil(usable ? glyphWidth : fontPx * FALLBACK_CELL_WIDTH_RATIO)),
    cellH: Math.max(1, Math.ceil(fontPx * CELL_HEIGHT_RATIO)),
  };
}

/** Size of the PNG and whether the server would take it: {cols, rows, cellW, cellH, width, height, ok, problem}. */
export function asciiLayout(text, fontPx, glyphWidth) {
  const { cols, rows } = asciiMetrics(text);
  const px = typeof fontPx === 'number' && Number.isFinite(fontPx) && fontPx > 0 ? fontPx : 0;
  const { cellW, cellH } = px ? cellSize(px, glyphWidth) : { cellW: 0, cellH: 0 };
  const width = cols * cellW;
  const height = rows * cellH;
  const out = { cols, rows, cellW, cellH, width, height, ok: false, problem: '' };
  if (!px) out.problem = 'Choose a text size.';
  else if (String(text ?? '').length > MAX_CHARS) out.problem = `That is too much text (at most ${MAX_CHARS} characters).`;
  else if (cols === 0 || rows === 0) out.problem = 'Type or paste some art first.';
  else if (width > IMAGE_LIMITS.maxSide) out.problem = `The art is too wide (${width} pixels; the limit is ${IMAGE_LIMITS.maxSide}). Use fewer columns or a smaller text size.`;
  else if (height > IMAGE_LIMITS.maxSide) out.problem = `The art is too tall (${height} pixels; the limit is ${IMAGE_LIMITS.maxSide}). Use fewer lines or a smaller text size.`;
  else if (width * height > IMAGE_LIMITS.maxPixels) out.problem = 'The art is too large (over 16 million pixels). Use fewer lines or columns, or a smaller text size.';
  else out.ok = true;
  return out;
}

// --- the browser parts -------------------------------------------------------------------------------------------

/** The canvas factory plus the glyph-width cache. makeEnv(env) wraps a test double; the default uses the document. */
export function makeEnv(base) {
  const createCanvas = base && typeof base.createCanvas === 'function' ? base.createCanvas : () => document.createElement('canvas');
  return { createCanvas, widths: new Map() };
}

const defaultEnv = { current: null };
const envOf = (env) => (env && env.widths instanceof Map ? env : env ? makeEnv(env) : (defaultEnv.current ||= makeEnv(null)));

/** The advance width of one `monospace` glyph at fontPx, measured once per size (NaN if the browser cannot say). */
export function measureGlyphWidth(fontPx, env) {
  const e = envOf(env);
  if (e.widths.has(fontPx)) return e.widths.get(fontPx);
  let width = NaN;
  try {
    const ctx = e.createCanvas().getContext('2d');
    ctx.font = `${fontPx}px monospace`;
    width = ctx.measureText('M').width;
  } catch (err) {
    width = NaN;
  }
  e.widths.set(fontPx, width);
  return width;
}

/** A canvas with the art drawn on the grid (transparent background). RangeError when it is empty or too big. */
export function renderAscii(text, { fontPx = DEFAULT_FONT_PX, color = '#FFFFFF' } = {}, env) {
  const e = envOf(env);
  const layout = asciiLayout(text, fontPx, measureGlyphWidth(fontPx, e));
  if (!layout.ok) throw new RangeError(layout.problem);
  const canvas = e.createCanvas();
  canvas.width = layout.width;
  canvas.height = layout.height;
  const ctx = canvas.getContext('2d');
  ctx.font = `${fontPx}px monospace`;
  ctx.fillStyle = normalizeColor(color);
  ctx.textBaseline = 'middle';
  ctx.textAlign = 'left';
  normalizeLines(text).forEach((line, row) => {
    const y = row * layout.cellH + layout.cellH / 2;
    let col = 0;
    for (const ch of line) {
      if (ch !== ' ') ctx.fillText(ch, col * layout.cellW, y);
      col += 1;
    }
  });
  return canvas;
}

/** The canvas as a PNG Blob. */
export function canvasToBlob(canvas) {
  return new Promise((resolve, reject) => {
    const fail = () => reject(new Error('The browser could not make a picture from the art.'));
    try {
      canvas.toBlob((blob) => (blob ? resolve(blob) : fail()), 'image/png');
    } catch (err) {
      fail();
    }
  });
}
