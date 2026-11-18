import test from 'node:test';
import assert from 'node:assert/strict';
import { BAND, SAMPLE, TEXT_CHARS, clip, planBand, bandControls, bandCss, SAMPLE_CAPTION } from '../resources/web/js/music_preview.js';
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
  assert.equal(TEXT_CHARS, 24);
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

test('lines are clipped to 24 characters with an ellipsis, like the device', () => {
  const long = 'x'.repeat(40);
  const plan = planBand(opts(true, true, false), { title: long, artist: long, album: long });
  for (const line of plan.lines) {
    assert.equal(line.length, TEXT_CHARS);
    assert.ok(line.endsWith('...'));
  }
  assert.equal(clip('x'.repeat(24)), 'x'.repeat(24));
  assert.equal(clip('x'.repeat(25)), `${'x'.repeat(21)}...`);
  assert.equal(clip('abcdefghij klmnopqrstuvwxyz extra'), 'abcdefghij klmnopqrst...');
  assert.equal(clip('ab cd ef gh ij kl mn op qr  stuvw'), 'ab cd ef gh ij kl mn...');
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
