import test from 'node:test';
import assert from 'node:assert/strict';
import { BAND, BAND_RECT, SAMPLE, TEXT_MAX_CHARS, clip, planBand, bandControls, bandCss, bandCovered, bandPlacement, SAMPLE_CAPTION, COVERED_CAPTION } from '../resources/web/js/music_preview.js';
import { STAGE, scaleFor } from '../resources/web/js/preview.js';

const opts = (aod, now, cover) => ({ aod_during_music: aod, music_show_now_playing: now, music_show_cover_art: cover });

test('geometry mirrors group 9400 of aod.xml (1920x1080 stage pixels)', () => {
  assert.deepEqual(BAND.cover, { x: 96, y: 930, size: 80 });
  assert.equal(BAND.textLeftWithCover, 196);
  assert.equal(BAND.textLeft, 96);
  assert.equal(BAND.textWidth, 460);
  assert.equal(BAND.lineHeight, 44);
  assert.equal(BAND.titleTop, 930);
  assert.equal(BAND.lineTop, 974);
  assert.equal(TEXT_MAX_CHARS, 200);
  assert.ok(BAND.textLeft + BAND.textWidth <= 656 && BAND.lineTop + BAND.lineHeight <= STAGE.h);
});

test('the band is hidden while the main toggle is off, whatever the sub-toggles say', () => {
  for (const now of [true, false]) for (const cover of [true, false]) assert.equal(planBand(opts(false, now, cover)).visible, false);
  assert.deepEqual(planBand(opts(false, true, true)), { visible: false, cover: false, lines: [], left: BAND.textLeft });
});

test('the band is hidden when neither text nor cover is wanted', () => {
  assert.equal(planBand(opts(true, false, false)).visible, false);
});

test('title first, artist and album second, like the device', () => {
  const plan = planBand(opts(true, true, false));
  assert.equal(plan.visible, true);
  assert.equal(plan.cover, false);
  assert.deepEqual(plan.lines, ['Song title', 'Artist - Album']);
  assert.equal(plan.left, BAND.textLeft);
});

test('cover on: the text moves right of the cover', () => {
  const plan = planBand(opts(true, true, true));
  assert.equal(plan.cover, true);
  assert.deepEqual(plan.lines, ['Song title', 'Artist - Album']);
  assert.equal(plan.left, BAND.textLeftWithCover);
});

test('cover only: no text lines', () => {
  const plan = planBand(opts(true, false, true));
  assert.deepEqual(plan, { visible: true, cover: true, lines: [], left: BAND.textLeftWithCover });
});

test('text only: no cover', () => {
  assert.equal(planBand(opts(true, true, false)).cover, false);
});

test('an empty title promotes the artist (else the album) and the album follows', () => {
  assert.deepEqual(planBand(opts(true, true, false), { title: '', artist: 'Band', album: 'Record' }).lines, ['Band', 'Record']);
  assert.deepEqual(planBand(opts(true, true, false), { title: '', artist: '', album: 'Record' }).lines, ['Record', '']);
  assert.deepEqual(planBand(opts(true, true, false), { title: '', artist: 'Band', album: '' }).lines, ['Band', '']);
});

test('missing artist or album leaves out the separator', () => {
  assert.deepEqual(planBand(opts(true, true, false), { title: 'T', artist: 'A', album: '' }).lines, ['T', 'A']);
  assert.deepEqual(planBand(opts(true, true, false), { title: 'T', artist: '', album: 'B' }).lines, ['T', 'B']);
  assert.deepEqual(planBand(opts(true, true, false), { title: 'T', artist: '', album: '' }).lines, ['T', '']);
});

test('nothing to show: text wanted but the sample is empty and there is no cover', () => {
  assert.equal(planBand(opts(true, true, false), { title: '', artist: '', album: '' }).visible, false);
  const withCover = planBand(opts(true, true, true), { title: '', artist: '', album: '' });
  assert.equal(withCover.visible, true);
  assert.deepEqual(withCover.lines, ['', '']);
});

test('normal lines are kept whole (the TV label scrolls them); only an absurdly long one is capped with an ellipsis', () => {
  const title = 'Everybody Wants To Rule The World (Extended Remix)';
  const second = 'Tears For Fears - Songs From The Big Chair (Deluxe Edition)';
  const plan = planBand(opts(true, true, false), { title, artist: 'Tears For Fears', album: 'Songs From The Big Chair (Deluxe Edition)' });
  assert.deepEqual(plan.lines, [title, second]);
  assert.equal(clip('x'.repeat(TEXT_MAX_CHARS)), 'x'.repeat(TEXT_MAX_CHARS));
  const capped = clip('x'.repeat(TEXT_MAX_CHARS + 1));
  assert.equal(capped.length, TEXT_MAX_CHARS);
  assert.ok(capped.endsWith('...'));
  assert.equal(clip(''), '');
});

test('brackets become parentheses like the device', () => {
  assert.equal(clip('[B]hi[/B]'), '(B)hi(/B)');
});

test('planBand is total on junk input and never throws', () => {
  for (const bad of [null, undefined, {}, 5, 'x']) assert.equal(planBand(bad).visible, false);
  assert.equal(planBand(opts(true, true, false), null).visible, true);
  assert.deepEqual(planBand(opts(true, true, false), null).lines, [SAMPLE.title, `${SAMPLE.artist} - ${SAMPLE.album}`]);
  assert.deepEqual(planBand(opts(true, true, true), { title: 5, artist: null }).lines, ['', '']);
  assert.equal(planBand({ aod_during_music: 'true', music_show_now_playing: 1 }).visible, false);
});

test('bandControls: nothing when hidden; cover, title and line positions when shown', () => {
  assert.deepEqual(bandControls(planBand(opts(false, true, true))), []);
  const controls = bandControls(planBand(opts(true, true, true)));
  assert.deepEqual(controls.map((c) => c.role), ['cover', 'title', 'line']);
  const [cover, title, line] = controls;
  assert.deepEqual([cover.x, cover.y, cover.w, cover.h], [96, 930, 80, 80]);
  assert.deepEqual([title.x, title.y, title.w, title.h], [196, 930, 460, 44]);
  assert.deepEqual([line.x, line.y, line.w, line.h], [196, 974, 460, 44]);
  assert.equal(title.text, 'Song title');
  assert.equal(line.text, 'Artist - Album');
  assert.equal(title.kind, 'label');
  assert.equal(title.font, 'font37');
  assert.equal(cover.kind, 'rect');
  assert.ok(line.opacity < title.opacity, 'the second line is the dimmer one (CCFFFFFF)');
});

test('bandControls without a cover puts the text at x 96, without text only the cover remains', () => {
  const noCover = bandControls(planBand(opts(true, true, false)));
  assert.deepEqual(noCover.map((c) => c.role), ['title', 'line']);
  assert.equal(noCover[0].x, 96);
  assert.equal(noCover[1].x, 96);
  const coverOnly = bandControls(planBand(opts(true, false, true)));
  assert.deepEqual(coverOnly.map((c) => c.role), ['cover']);
});

test('an empty second line is not drawn', () => {
  const controls = bandControls(planBand(opts(true, true, false), { title: 'T', artist: '', album: '' }));
  assert.deepEqual(controls.map((c) => c.role), ['title']);
});

test('bandCss scales every control with the stage scale', () => {
  const scale = scaleFor(390 - 32);
  const items = bandCss(planBand(opts(true, true, true)), scale);
  assert.deepEqual(items.map((i) => i.role), ['cover', 'title', 'line']);
  const cover = items[0];
  assert.equal(cover.css.left, `${Math.round(96 * scale * 100) / 100}px`);
  assert.equal(cover.css.top, `${Math.round(930 * scale * 100) / 100}px`);
  assert.equal(cover.css.width, cover.css.height);
  assert.equal(items[1].css.fontWeight, '700');
  assert.equal(items[2].css.fontWeight, undefined);
  assert.equal(items[1].css.fontSize, `${Math.round(37 * scale * 100) / 100}px`);
  assert.equal(items[1].text, 'Song title');
  // all of it stays inside the preview box
  for (const item of items) {
    assert.ok(parseFloat(item.css.left) + parseFloat(item.css.width) <= STAGE.w * scale + 0.01, item.role);
    assert.ok(parseFloat(item.css.top) + parseFloat(item.css.height) <= STAGE.h * scale + 0.01, item.role);
  }
});

test('bandCss at scale 0 or junk gives zero sizes and never throws', () => {
  for (const bad of [0, NaN, null, undefined, -1]) {
    const items = bandCss(planBand(opts(true, true, true)), bad);
    for (const item of items) assert.equal(item.css.width, '0px');
  }
  assert.deepEqual(bandCss({ visible: false, cover: false, lines: [], left: 96 }, 0.2), []);
});

test('the sample is marked by a caption outside the preview box, not by an overlay', () => {
  assert.equal(SAMPLE_CAPTION, 'The music band in the preview is a sample: the TV shows the real track.');
});

// --- a picture over the band (R3-I3): on the TV the XML band is under the layer controls --------------------------------

const picture = (x, y, w, h, extra = {}) => ({ kind: 'image', x, y, w, h, texture: '/api/media/abc', color: null, align: 'fill', opacity: 1, ...extra });

test('the band area is the cover plus the text: x 96..656, y 930..1018', () => {
  assert.deepEqual(BAND_RECT, { x: 96, y: 930, w: 560, h: 88 });
});

test('bandCovered: no controls, junk and pictures elsewhere do not cover the band', () => {
  assert.equal(bandCovered([]), false);
  for (const bad of [null, undefined, 'x', 5, {}, [null, 3, 'x', {}]]) assert.equal(bandCovered(bad), false);
  assert.equal(bandCovered([picture(1000, 100, 400, 300)]), false);        // top right
  assert.equal(bandCovered([picture(96, 0, 560, 900)]), false);            // directly above the band
  assert.equal(bandCovered([picture(700, 930, 400, 88)]), false);          // right of the band
});

test('bandCovered: a partial overlap counts, whichever corner it touches', () => {
  assert.equal(bandCovered([picture(0, 0, 1920, 1080)]), true);            // full screen
  assert.equal(bandCovered([picture(0, 0, 960, 1080)]), true);             // left half
  assert.equal(bandCovered([picture(600, 1000, 200, 200)]), true);         // a 56 x 18 px corner of the band
  assert.equal(bandCovered([picture(0, 900, 100, 40)]), true);             // 4 x 10 px at the top left
  assert.equal(bandCovered([picture(300, 960, 10, 10)]), true);            // inside
});

test('bandCovered: rectangles that only touch an edge do not overlap', () => {
  assert.equal(bandCovered([picture(0, 930, 96, 88)]), false);             // right edge meets x = 96
  assert.equal(bandCovered([picture(656, 930, 100, 88)]), false);          // left edge meets x = 656
  assert.equal(bandCovered([picture(96, 830, 560, 100)]), false);          // bottom edge meets y = 930
  assert.equal(bandCovered([picture(96, 1018, 560, 62)]), false);          // top edge meets y = 1018
  assert.equal(bandCovered([picture(95, 930, 2, 88)]), true);              // one pixel in
});

test('bandCovered: labels and rectangles are not pictures', () => {
  const label = { kind: 'label', x: 0, y: 900, w: 1920, h: 180, text: 'Hello', font: 'font37', color: '#FFFFFF', align: 'left', opacity: 1 };
  const rect = { kind: 'rect', x: 0, y: 900, w: 1920, h: 180, color: '#FFFFFF', opacity: 1 };
  assert.equal(bandCovered([label, rect]), false);
  assert.equal(bandCovered([label, picture(0, 900, 200, 180)]), true);
});

test('bandCovered: transparent pictures cover nothing, faint ones above 5 percent do', () => {
  assert.equal(bandCovered([picture(0, 0, 1920, 1080, { opacity: 0 })]), false);
  assert.equal(bandCovered([picture(0, 0, 1920, 1080, { opacity: 0.05 })]), false);
  assert.equal(bandCovered([picture(0, 0, 1920, 1080, { opacity: 0.06 })]), true);
  assert.equal(bandCovered([picture(0, 0, 1920, 1080, { opacity: undefined })]), true);   // no opacity means opaque
  assert.equal(bandCovered([picture(0, 0, 1920, 1080, { opacity: 'x' })]), true);
});

test('bandCovered: pictures with no usable size cover nothing', () => {
  assert.equal(bandCovered([picture(0, 0, 0, 1080)]), false);
  assert.equal(bandCovered([picture(0, 0, 1920, -5)]), false);
  assert.equal(bandCovered([picture(NaN, 0, 1920, 1080)]), false);
  assert.equal(bandCovered([picture(0, 0, '1920', 1080)]), false);
});

test('bandPlacement: under the stage only in Custom mode, with a covering picture and a visible band', () => {
  const visible = { visible: true };
  const covering = [picture(0, 0, 1920, 1080)];
  assert.deepEqual(bandPlacement('custom', covering, visible), { under: true, caption: 'In this layout a picture covers the music band on the TV.' });
  assert.equal(COVERED_CAPTION, 'In this layout a picture covers the music band on the TV.');
  for (const mode of ['analog', 'calendar', 'digital', undefined]) {
    assert.deepEqual(bandPlacement(mode, covering, visible), { under: false, caption: '' }, String(mode));
  }
  assert.deepEqual(bandPlacement('custom', [picture(1000, 0, 400, 400)], visible), { under: false, caption: '' });
  assert.deepEqual(bandPlacement('custom', covering, { visible: false }), { under: false, caption: '' });
  assert.deepEqual(bandPlacement('custom', covering, null), { under: false, caption: '' });
  assert.deepEqual(bandPlacement('custom', null, visible), { under: false, caption: '' });
});
