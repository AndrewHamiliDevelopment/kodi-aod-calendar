import test from 'node:test';
import assert from 'node:assert/strict';
import {
  asciiMetrics, normalizeLines, cellSize, asciiLayout, measureGlyphWidth, renderAscii, canvasToBlob, makeEnv,
  CELL_HEIGHT_RATIO, FALLBACK_CELL_WIDTH_RATIO, TAB_WIDTH, MAX_CHARS, FONT_SIZES, DEFAULT_FONT_PX, normalizeColor,
} from '../resources/web/js/ascii.js';
import { IMAGE_LIMITS } from '../resources/web/js/limits.js';

// A fake canvas that records every drawing call, so the exact grid can be checked without a browser.
function fakeEnv({ glyphWidth = 19.2 } = {}) {
  const log = { measured: [], texts: [], fills: [], canvases: [] };
  const createCanvas = () => {
    const ctx = {
      font: '', fillStyle: '', textBaseline: '', textAlign: '',
      measureText(text) { log.measured.push({ text, font: this.font }); return { width: glyphWidth }; },
      fillText(ch, x, y) { log.texts.push({ ch, x, y, fillStyle: this.fillStyle, font: this.font, baseline: this.textBaseline }); },
      fillRect(...args) { log.fills.push(args); },
      clearRect() {},
    };
    const canvas = { width: 0, height: 0, getContext: () => ctx, toBlob: (cb, type) => cb({ type, size: 10 }) };
    log.canvases.push(canvas);
    return canvas;
  };
  return { env: { createCanvas }, log };
}

test('asciiMetrics counts the widest line and the lines, ignoring trailing newlines', () => {
  assert.deepEqual(asciiMetrics('ab\nabcd\n'), { cols: 4, rows: 2 });
  assert.deepEqual(asciiMetrics(''), { cols: 0, rows: 0 });
  assert.deepEqual(asciiMetrics('\n\n'), { cols: 0, rows: 0 });
  assert.deepEqual(asciiMetrics('x'), { cols: 1, rows: 1 });
  assert.deepEqual(asciiMetrics('\nx'), { cols: 1, rows: 2 });               // leading blank lines are part of the art
  assert.deepEqual(asciiMetrics('a\n\nb'), { cols: 1, rows: 3 });
  assert.deepEqual(asciiMetrics('ab\n   \n  \n'), { cols: 2, rows: 1 });     // trailing blank (whitespace-only) lines go
  assert.deepEqual(asciiMetrics('ab   \nabc'), { cols: 3, rows: 2 });        // trailing spaces do not widen the art
  assert.deepEqual(asciiMetrics(null), { cols: 0, rows: 0 });
  assert.deepEqual(asciiMetrics(undefined), { cols: 0, rows: 0 });
  assert.deepEqual(asciiMetrics(42), { cols: 2, rows: 1 });
});

test('CRLF and lone CR are line breaks', () => {
  assert.deepEqual(asciiMetrics('ab\r\nabcd\r\n'), { cols: 4, rows: 2 });
  assert.deepEqual(asciiMetrics('a\rbcd'), { cols: 3, rows: 2 });
  assert.deepEqual(normalizeLines('a\r\n\r\nb\r\n'), ['a', '', 'b']);
});

test('tabs advance to the next multiple of TAB_WIDTH columns', () => {
  assert.equal(TAB_WIDTH, 4);
  assert.deepEqual(normalizeLines('\tx'), ['    x']);
  assert.deepEqual(normalizeLines('ab\tx'), ['ab  x']);
  assert.deepEqual(normalizeLines('abcd\tx'), ['abcd    x']);
  assert.deepEqual(asciiMetrics('\t\tx'), { cols: 9, rows: 1 });
});

test('columns are counted in code points (wide glyphs are not special-cased)', () => {
  assert.deepEqual(asciiMetrics('\u{1F600}\u{1F600}'), { cols: 2, rows: 1 });   // emoji: one code point each (one cell)
  assert.deepEqual(asciiMetrics('█▓░'), { cols: 3, rows: 1 });  // block elements
  assert.deepEqual(asciiMetrics('日本'), { cols: 2, rows: 1 });        // full-width CJK still one cell each
  assert.deepEqual(asciiMetrics('é'), { cols: 2, rows: 1 });             // a combining mark takes its own cell
});

test('other control characters are dropped', () => {
  assert.deepEqual(normalizeLines('a\u0000b\u0007c\u001b[0m'), ['abc[0m']);
  assert.deepEqual(normalizeLines('a\u000bb\u000cc'), ['abc']);
});

test('a very long line is measured, not truncated', () => {
  assert.deepEqual(asciiMetrics('x'.repeat(10000)), { cols: 10000, rows: 1 });
});

test('cellSize derives an integer grid cell from the measured glyph width', () => {
  assert.deepEqual(cellSize(32, 19.2), { cellW: 20, cellH: Math.ceil(32 * CELL_HEIGHT_RATIO) });
  assert.deepEqual(cellSize(10, 6), { cellW: 6, cellH: 12 });
  // a missing or silly measurement falls back to the documented ratio
  assert.equal(cellSize(10, NaN).cellW, Math.ceil(10 * FALLBACK_CELL_WIDTH_RATIO));
  assert.equal(cellSize(10, 0).cellW, Math.ceil(10 * FALLBACK_CELL_WIDTH_RATIO));
  assert.equal(cellSize(10, -3).cellW, Math.ceil(10 * FALLBACK_CELL_WIDTH_RATIO));
  assert.equal(cellSize(10, Infinity).cellW, Math.ceil(10 * FALLBACK_CELL_WIDTH_RATIO));
  assert.equal(CELL_HEIGHT_RATIO, 1.2);
  assert.equal(FALLBACK_CELL_WIDTH_RATIO, 0.6);
});

test('asciiLayout gives the pixel size and refuses what the server would refuse', () => {
  const ok = asciiLayout('ab\nabcd', 20, 12);
  assert.deepEqual(ok, { cols: 4, rows: 2, cellW: 12, cellH: 24, width: 48, height: 48, ok: true, problem: '' });

  const empty = asciiLayout('  \n', 20, 12);
  assert.equal(empty.ok, false);
  assert.match(empty.problem, /Type or paste/);

  const wide = asciiLayout('x'.repeat(400), 20, 12);        // 4800 px wide
  assert.equal(wide.ok, false);
  assert.equal(wide.width, 4800);
  assert.match(wide.problem, /too wide/i);

  const tall = asciiLayout('x\n'.repeat(200) + 'x', 20, 12); // 201 rows * 24 = 4824 px tall
  assert.equal(tall.ok, false);
  assert.match(tall.problem, /too tall/i);

  const exactSide = asciiLayout('x'.repeat(IMAGE_LIMITS.maxSide / 16), 20, 16);   // exactly 4096 wide
  assert.equal(exactSide.width, 4096);
  assert.equal(exactSide.ok, true);
  const oneOver = asciiLayout('x'.repeat(IMAGE_LIMITS.maxSide / 16 + 1), 20, 16);
  assert.equal(oneOver.ok, false);

  // within each side limit but over 16 million pixels
  const heavier = asciiLayout(('x'.repeat(250) + '\n').repeat(166), 20, 16);      // 4000 x 3984 = 15.9 MP
  assert.equal(heavier.ok, true);
  const tooMany = asciiLayout(('x'.repeat(256) + '\n').repeat(167), 20, 16);      // 4096 x 4008 = 16.4 MP
  assert.equal(tooMany.ok, false);
  assert.match(tooMany.problem, /million pixels/i);
});

test('asciiLayout survives junk sizes', () => {
  for (const fontPx of [0, -5, NaN, Infinity]) {
    const layout = asciiLayout('abc', fontPx, 10);
    assert.equal(layout.ok, false, String(fontPx));
  }
  assert.equal(asciiLayout('x'.repeat(MAX_CHARS + 1), 16, 10).ok, false);
});

test('measureGlyphWidth measures a generic monospace glyph once per size', () => {
  const { env, log } = fakeEnv({ glyphWidth: 19.2 });
  const e = makeEnv(env);
  assert.equal(measureGlyphWidth(32, e), 19.2);
  assert.equal(measureGlyphWidth(32, e), 19.2);
  assert.equal(log.measured.length, 1);
  assert.match(log.measured[0].font, /^32px monospace$/);
  measureGlyphWidth(16, e);
  assert.equal(log.measured.length, 2);
});

test('renderAscii draws every non-blank character on an exact grid, transparent background', () => {
  const { env, log } = fakeEnv({ glyphWidth: 19.2 });
  const canvas = renderAscii('ab\n c', { fontPx: 32, color: '#ff8800' }, env);
  // cell: 20 x 39 (ceil(32*1.2)), 2 columns, 2 rows
  assert.equal(canvas.width, 2 * 20);
  assert.equal(canvas.height, 2 * 39);
  assert.equal(log.fills.length, 0);                       // no background fill: transparent PNG
  assert.deepEqual(log.texts.map((t) => [t.ch, t.x, t.y]), [
    ['a', 0, 19.5], ['b', 20, 19.5], ['c', 20, 39 + 19.5],
  ]);
  assert.ok(log.texts.every((t) => t.fillStyle === '#FF8800' && t.baseline === 'middle'));
  assert.ok(log.texts.every((t) => t.font === '32px monospace'));
});

test('renderAscii draws emoji as one cell and expands tabs', () => {
  const { env, log } = fakeEnv({ glyphWidth: 10 });
  const canvas = renderAscii('\u{1F600}\tx', { fontPx: 16, color: '#FFFFFF' }, env);
  assert.equal(canvas.width, 5 * 10);                      // the emoji, three spaces up to the tab stop, x
  assert.deepEqual(log.texts.map((t) => [t.ch, t.x]), [['\u{1F600}', 0], ['x', 40]]);
});

test('renderAscii rejects an empty or oversized drawing and a bad colour falls back to white', () => {
  const { env, log } = fakeEnv();
  assert.throws(() => renderAscii('   ', { fontPx: 16, color: '#FFFFFF' }, env), RangeError);
  assert.throws(() => renderAscii('x'.repeat(1000), { fontPx: 48, color: '#FFFFFF' }, env), RangeError);
  renderAscii('x', { fontPx: 16, color: 'red; background: url(x)' }, env);
  assert.equal(log.texts[0].fillStyle, '#FFFFFF');
  assert.equal(normalizeColor('#abcdef'), '#ABCDEF');
  assert.equal(normalizeColor('#abc'), '#FFFFFF');
  assert.equal(normalizeColor(null), '#FFFFFF');
});

test('font sizes offered are within the limits for a modest drawing', () => {
  assert.ok(FONT_SIZES.includes(DEFAULT_FONT_PX));
  for (const px of FONT_SIZES) {
    const layout = asciiLayout(('x'.repeat(80) + '\n').repeat(24), px, px * 0.62);
    assert.equal(layout.ok, true, `80x24 at ${px}px`);
  }
});

test('canvasToBlob resolves a PNG blob and rejects when the browser gives none', async () => {
  let asked = null;
  const canvas = { toBlob: (cb, type) => { asked = type; cb({ type, size: 5 }); } };
  assert.equal((await canvasToBlob(canvas)).type, 'image/png');
  assert.equal(asked, 'image/png');
  await assert.rejects(canvasToBlob({ toBlob: (cb) => cb(null) }), /could not/i);
  await assert.rejects(canvasToBlob({ toBlob: () => { throw new Error('boom'); } }), /could not/i);
});
